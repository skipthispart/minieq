"""Float32 DSP chain: layer mixer (optional) -> 10-band peaking EQ ->
volume gain -> boost drive (clean loudness maximiser) -> lookahead limiter.

Design notes
-----------
* Everything runs in float32; no re-quantisation anywhere.
* A band sitting at 0 dB is removed from the circuit entirely.
* When gain == 1.0 and every band is flat, the chain is a pure delay:
  samples come out bit-identical ("bit-perfect" mode).
* The delay line is ALWAYS traversed, even in bypass, so pipeline latency
  is constant and switching modes never causes a timing jump.
* Boost ("2x" = loudness maximiser, zero waveshaping):
  - the linear volume knob itself gives up to +6 dB at 200 %; another
    +4 dB of clean make-up brings the target to +10 dB (2x perceived
    loudness);
  - if the resulting RMS would be near full scale, a slow (400 ms) level
    detector adds up to +8 dB of extra drive *before* the limiter, so hot
    full-scale masters reach the same density as quiet material;
  - quiet tracks stay on the plain +10 dB path (no compression, no
    limiting unless peaks actually hit the ceiling);
  - nothing shapes the waveform: only a smooth gain envelope, so steady
    tones come out as pure sines with no added harmonics.
* Limiter: forward sliding-min of the required gain over LIM_W+1 frames
  gives a hard constraint aligned with the delayed audio; a causal K-frame
  moving average turns the step into a smooth ramp that settles before the
  peak reaches the output.  Total latency is LIM_W + LIM_K - 1 frames.
"""

import numpy as np
from scipy.signal import lfilter

from .config import (
    RATE, CHANNELS, LOOKAHEAD, CEILING, LIM_W, LIM_K,
    BAND_FREQS, BAND_Q, NBANDS,
    BOOST_EXTRA_DB, BOOST_DRIVE_DB, BOOST_LEVEL_MS,
    BOOST_CLEAN_RMS_DB, BOOST_DRIVE_RANGE_DB,
    HALL_DEFAULT_PCT, HALL_FADE,
)
from .layers import LayerSeparator
from .reverb import ConcertHall


def peaking_biquad(f0, db, q=BAND_Q, fs=RATE):
    """RBJ audio-eq-cookbook peaking filter. Returns (b, a) normalised by a0."""
    A = 10.0 ** (db / 40.0)
    w0 = 2.0 * np.pi * float(f0) / float(fs)
    cw = np.cos(w0)
    alpha = np.sin(w0) / (2.0 * q)
    b = np.array([1.0 + alpha * A, -2.0 * cw, 1.0 - alpha * A], dtype=np.float64)
    a = np.array([1.0 + alpha / A, -2.0 * cw, 1.0 - alpha / A], dtype=np.float64)
    return b / a[0], a / a[0]


def sliding_max_forward(a, w):
    """out[i] = max(a[i : i+w]); edge-padded so len(out) == len(a)."""
    a = np.asarray(a)
    if w <= 1:
        return a.copy()
    pad = np.pad(a, (0, w - 1), mode="edge")
    view = np.lib.stride_tricks.sliding_window_view(pad, w)
    return view.max(axis=1)


class Engine:
    """Real-time processing engine. Parameters are plain attributes the GUI
    writes and the audio thread reads; each write is a single atomic store
    under the GIL and every parameter is slew-smoothed before use."""

    def __init__(self):
        # user targets
        self.target_db = np.zeros(NBANDS, dtype=np.float64)
        self.target_gain = 1.0
        self.bypass = False

        # smoothed state
        self._primed = False
        self._db = np.zeros(NBANDS, dtype=np.float64)
        self._gain = 1.0
        self._coef = [peaking_biquad(f, 0.0) for f in BAND_FREQS]
        self._zi = [np.zeros((2, CHANNELS), dtype=np.float64) for _ in range(NBANDS)]

        # approximate real-time layer separation (off by default, so the
        # plain EQ path stays bit-perfect at unity settings)
        self.layers = LayerSeparator()
        self.layer_target = self.layers.target
        self.layers_on = False

        # concert-hall reverb (off by default so the plain EQ path stays
        # bit-perfect and adds no latency)
        self.hall = ConcertHall()
        self.hall_on = False
        self.hall_amount = HALL_DEFAULT_PCT / 100.0
        self._hall_mix = 0.0

        # boost level detector / drive state (slow RMS, no waveshaping)
        self._boost_power = None
        self._boost_drive_db = None

        # constant-latency limiter state
        self._audio_delay = np.zeros((LOOKAHEAD, CHANNELS), dtype=np.float32)
        self._gr_hist = np.ones(LOOKAHEAD, dtype=np.float64)
        self._m_hist = np.ones(max(LIM_K - 1, 0), dtype=np.float64)

        # meters
        self.peak = 0.0
        self.gr = 0.0
        self.clean = True
        self.clip_count = 0

    # ------------------------------------------------------------------
    def reset_state(self):
        self._primed = False
        self._audio_delay[:] = 0.0
        self._gr_hist[:] = 1.0
        self._m_hist[:] = 1.0
        self._boost_power = None
        self._boost_drive_db = None
        self.layers.reset()
        self.hall.reset()
        self._hall_mix = 0.0
        self._zi = [np.zeros((2, CHANNELS), dtype=np.float64) for _ in range(NBANDS)]
        self.clip_count = 0

    # ------------------------------------------------------------------
    def process_array(self, x):
        x = np.asarray(x, dtype=np.float32)
        if x.ndim == 1:
            x = x[:, None]
        n = x.shape[0]
        if n == 0:
            self.peak = 0.0
            return x
        x = x.copy()

        # The very first block has no audible history to fade from: start
        # directly at the requested settings (no startup gain/EQ ramp).
        if not self._primed:
            self._gain = float(self.target_gain)
            self._db[:] = self.target_db
            for i in range(NBANDS):
                self._coef[i] = peaking_biquad(BAND_FREQS[i], float(self._db[i]))
            self._primed = True

        settled = (
            np.all(np.abs(self._db) < 1e-3)
            and np.all(np.abs(self.target_db) < 1e-3)
            and abs(self._gain - 1.0) < 1e-6
            and abs(self.target_gain - 1.0) < 1e-6
        )
        hall_target = self.hall_amount if self.hall_on else 0.0
        hall_engaged = (hall_target > 1e-6) or (self._hall_mix > 1e-4)
        active = (not self.bypass) and (
            self.layers_on or not settled or hall_engaged)
        self.clean = not active

        if self.bypass:
            if self._hall_mix != 0.0:
                self._hall_mix = 0.0
                self.hall.reset()

        if active:
            if self.layers_on:
                x = self.layers.process(x)
            self._apply_gain(x, n)
            self._apply_eq(x)
            self._apply_boost(x)
            self._apply_hall(x)

        # ---- constant latency + limiter ----
        out = self._run_limiter(x, n, active)
        self.peak = float(np.max(np.abs(out)))
        return out

    # ------------------------------------------------------------------
    def _apply_gain(self, x, n):
        g0 = self._gain
        g1 = float(self.target_gain)
        if abs(g1 - g0) > 1e-4:
            x *= np.linspace(g0, g1, n, dtype=np.float32)[:, None]
        elif abs(g1 - 1.0) > 1e-6:
            x *= np.float32(g1)
        self._gain = g1

    def _apply_eq(self, x):
        for i in range(NBANDS):
            tgt = float(self.target_db[i])
            cur = float(self._db[i])
            if abs(tgt - cur) > 0.005:
                cur += (tgt - cur) * 0.3
                self._db[i] = cur
                self._coef[i] = peaking_biquad(BAND_FREQS[i], cur)
            elif cur != tgt:
                cur = tgt
                self._db[i] = tgt
                self._coef[i] = peaking_biquad(BAND_FREQS[i], tgt)

            if abs(cur) < 0.01:
                self._zi[i][:] = 0.0      # unity band -> out of circuit
                continue

            b, a = self._coef[i]
            y, zf = lfilter(b, a, x, axis=0, zi=self._zi[i])
            x[:] = y
            self._zi[i] = zf

    def _apply_boost(self, x):
        """Transparent loudness maximiser: slow drive decision only.

        Engages smoothly above unity volume (k = gain-1 in 0..1).  At 100 %
        and for EQ-only use k == 0, so the stage is skipped completely.
        The waveform is only multiplied by a gain; there is no waveshaper.
        """
        k = min(max(float(self._gain) - 1.0, 0.0), 1.0)
        if k <= 1e-6:
            self._boost_power = None
            self._boost_drive_db = None
            return

        n = x.shape[0]
        # slow RMS of the (already volume-scaled + EQ'd) signal
        power = float(np.mean(x.astype(np.float64) ** 2))
        if self._boost_power is None:
            self._boost_power = power
        alpha = float(np.exp(-(n / float(RATE)) /
                            (BOOST_LEVEL_MS / 1000.0)))
        self._boost_power = alpha * self._boost_power + (1.0 - alpha) * power
        level_db = 10.0 * np.log10(max(self._boost_power, 1e-20))

        # +4 dB clean make-up at 200 % -> total +10 dB with the x2 volume.
        extra_db = BOOST_EXTRA_DB * k

        # Decide whether the material needs extra drive into the limiter.
        # Quiet sources stay on the plain +10 dB path (no limiting at all).
        desired_db = level_db + extra_db
        excess = desired_db - BOOST_CLEAN_RMS_DB
        u = min(max(excess / BOOST_DRIVE_RANGE_DB, 0.0), 1.0)
        s = u * u * (3.0 - 2.0 * u)            # smoothstep
        drive_target = BOOST_DRIVE_DB * k * s

        if self._boost_drive_db is None:
            drive_db = np.full(n, drive_target, dtype=np.float32)
        else:
            drive_db = np.linspace(self._boost_drive_db, drive_target, n,
                                   dtype=np.float32)
        self._boost_drive_db = drive_target

        total_db = extra_db + drive_db.astype(np.float64)
        gain = np.power(10.0, total_db / 20.0).astype(np.float32)
        x *= gain[:, None]

    def _apply_hall(self, x):
        """Mix the stereo concert-hall wet signal into the untouched dry path."""
        target = min(max(float(self.hall_amount), 0.0), 1.0) \
            if self.hall_on else 0.0
        cur = self._hall_mix
        if cur == 0.0 and target > 0.0:
            self.hall.reset()
        if abs(target - cur) < 1e-6:
            mix = target
        else:
            mix = cur + (target - cur) * HALL_FADE
            if abs(mix - target) < 0.002:
                mix = target
        self._hall_mix = mix
        if mix <= 1e-5:
            if cur != 0.0:
                self.hall.reset()
            return
        wet = self.hall.process(x)
        x += wet * np.float32(mix)

    def _run_limiter(self, x, n, active):
        """Constant-latency lookahead limiter (also the bypass delay line)."""
        D = LOOKAHEAD
        aud = np.concatenate((self._audio_delay, x), axis=0)   # D + n frames
        out = aud[:n].copy()
        self._audio_delay = aud[n:].copy()                     # last D frames

        if not active:
            self._gr_hist[:] = 1.0
            self._m_hist[:] = 1.0
            self.gr = 0.0
            return out

        # peak of each incoming frame -> required gain
        pk = np.max(np.abs(x), axis=1)
        gr_new = np.minimum(1.0, CEILING / np.maximum(pk, 1e-12))
        gr_seq = np.concatenate((self._gr_hist, gr_new))       # D + n frames

        # forward-looking constraint for the n frames that leave the delay
        m_new = np.lib.stride_tricks.sliding_window_view(gr_seq, D + 1).min(axis=1)
        m_seq = np.concatenate((self._m_hist, m_new))          # (K-1) + n

        # causal K-frame moving average -> smooth attack/release ramp
        csum = np.concatenate(([0.0], np.cumsum(m_seq)))
        gs = (csum[LIM_K:] - csum[:-LIM_K]) / LIM_K            # length n

        self._gr_hist = gr_seq[n:]                             # last D entries
        self._m_hist = m_seq[n:] if LIM_K > 1 else self._m_hist

        out *= gs[:, None].astype(np.float32)

        if np.max(np.abs(out)) > 1.0:
            self.clip_count += int(np.count_nonzero(np.abs(out) > 1.0))
            np.clip(out, -1.0, 1.0, out=out)

        self.gr = float(20.0 * np.log10(max(float(gs.min()), 1e-6)))
        return out

    # ------------------------------------------------------------------
    def process(self, raw):
        """bytes(float32le interleaved) -> bytes(float32le interleaved)."""
        x = np.frombuffer(raw, dtype="<f4").reshape(-1, CHANNELS)
        y = self.process_array(x)
        return y.astype("<f4", copy=False).tobytes()
