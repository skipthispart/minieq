"""Real-time approximate source separation ("stem-ish" layers).

This is NOT an AI source-separation model.  It splits the stereo mix into four
perceptually useful layers using cheap, causal-ish spectral analysis:

  * center/side decomposition (panning)  -> vocals vs. wide instruments
  * frequency split (<160 Hz)            -> bass
  * per-bin transient (flux) detection   -> drums / percussive attacks
  * everything left (diffuse center)     -> instruments

The masks are built so that, at unity gain, their weights sum to exactly 1 per
bin and the layer spectra reconstruct the original stereo spectrum.  Turning
every layer to 100 % is therefore transparent apart from the fixed STFT
latency; turning a layer down really removes that part of the signal.

Internally this is a 40 ms / 75 %-overlap STFT (frame 1920, hop 480 at 48 kHz)
with sqrt-Hann analysis+synthesis windows.  Latency is FRAME - HOP = 30 ms.
"""

import numpy as np

from .config import RATE, CHANNELS, BLOCK


FRAME = 1920                  # 40 ms at 48 kHz
HOP = BLOCK                   # 10 ms
NLAYERS = 4                   # vocals, drums, bass, instruments
LATENCY = FRAME - HOP         # samples of added latency (30 ms)


def _sqrt_hann(n):
    """Periodic sqrt-Hann window (perfect COLA at 75 % overlap)."""
    return np.sqrt(0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(n) / n))


class LayerSeparator:
    """Streaming 4-layer approximate separator.

    `target` is a length-4 array of gains in 0..2 (1.0 = unity) ordered
    (vocals, drums, bass, instruments).  It is a plain attribute: the GUI
    writes it, the audio thread reads it.
    """

    def __init__(self, channels=CHANNELS):
        self.channels = channels
        self.frame = FRAME
        self.hop = HOP
        self._win = _sqrt_hann(self.frame)

        freqs = np.fft.rfftfreq(self.frame, 1.0 / RATE)
        self._low = freqs < 160.0
        self._air = freqs > 6000.0
        self._body = ~(self._low | self._air)

        # COLA normalisation of the sqrt-Hann windows at hop = frame/4
        acc = np.zeros(self.frame)
        for k in range(self.frame // self.hop):
            acc += np.roll(self._win * self._win, k * self.hop)
        self._norm = float(np.mean(acc))

        self.target = np.ones(NLAYERS, dtype=np.float64)
        self._gains = np.ones(NLAYERS, dtype=np.float64)
        self._buf = np.zeros((0, channels), dtype=np.float32)
        self._ola = np.zeros((self.frame, channels), dtype=np.float64)
        self._ready = np.zeros((0, channels), dtype=np.float32)
        self._ref = None

    # ------------------------------------------------------------------
    def reset(self):
        self._buf = np.zeros((0, self.channels), dtype=np.float32)
        self._ola = np.zeros((self.frame, self.channels), dtype=np.float64)
        self._ready = np.zeros((0, self.channels), dtype=np.float32)
        self._ref = None
        self._gains = np.clip(self.target, 0.0, 2.0).astype(np.float64)

    # ------------------------------------------------------------------
    def process(self, x):
        """Process a block of float32 audio; returns the same number of frames.

        The output is delayed by LATENCY samples relative to the input.
        """
        x = np.asarray(x, dtype=np.float32)
        if x.ndim == 1:
            x = x[:, None]
        if x.shape[1] == 1 and self.channels == 2:
            x = np.repeat(x, 2, axis=1)
        n = x.shape[0]
        if n == 0:
            return x

        self._buf = np.concatenate((self._buf, x), axis=0)
        while self._buf.shape[0] >= self.frame:
            frame = self._buf[:self.frame]
            self._ola += self._render(frame)
            ready = (self._ola[:self.hop] / self._norm).astype(np.float32)
            self._ready = np.concatenate((self._ready, ready), axis=0)
            self._ola = np.concatenate(
                (self._ola[self.hop:], np.zeros((self.hop, self.channels))), axis=0)
            self._buf = self._buf[self.hop:]

        if self._ready.shape[0] >= n:
            out = self._ready[:n].copy()
            self._ready = self._ready[n:]
            return out
        out = np.zeros_like(x)
        m = self._ready.shape[0]
        if m:
            out[:m] = self._ready
            self._ready = self._ready[:0]
        return out

    # ------------------------------------------------------------------
    def _render(self, frame):
        win = self._win[:, None]
        ZL = np.fft.rfft(frame[:, 0] * self._win)
        ZR = np.fft.rfft(frame[:, 1] * self._win)

        PL = ZL.real * ZL.real + ZL.imag * ZL.imag
        PR = ZR.real * ZR.real + ZR.imag * ZR.imag
        total = PL + PR

        ZM = 0.5 * (ZL + ZR)
        ZS = 0.5 * (ZL - ZR)

        # centre-pan confidence, sharpened
        c = 2.0 * (ZM.real * ZM.real + ZM.imag * ZM.imag) / (total + 1e-12)
        c = np.clip(c, 0.0, 1.0)
        c = c * c

        # transient (percussive) salience per bin: fast attack vs. smoothed floor
        mag = np.sqrt(total)
        if self._ref is None or self._ref.shape != mag.shape:
            self._ref = mag.copy()
            t = np.zeros_like(mag)
        else:
            t = np.clip((mag - self._ref) / (mag + 1e-9) * 3.0, 0.0, 1.0)
            self._ref = 0.75 * self._ref + 0.25 * mag

        # per-layer gain smoothing
        target = np.clip(np.asarray(self.target, dtype=np.float64), 0.0, 2.0)
        self._gains += (target - self._gains) * 0.3
        g = self._gains

        low, body, air = self._low, self._body, self._air
        w_bass = c * low
        w_drums = c * body * t
        w_vocals = c * (body * (1.0 - t) + air)

        # centre content (mid), split into layers; diffuse centre + side = instruments
        mid = ZM * (g[0] * w_vocals + g[1] * w_drums + g[2] * w_bass)
        amb = ZM * ((1.0 - c) * g[3])
        side = ZS * g[3]

        YL = mid + amb + side
        YR = mid + amb - side

        yl = np.fft.irfft(YL, n=self.frame) * self._win
        yr = np.fft.irfft(YR, n=self.frame) * self._win
        return np.stack((yl, yr), axis=1)
