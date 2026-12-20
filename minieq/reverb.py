"""Causal stereo concert-hall reverb.

A compact Schroeder-style network: six parallel damped comb filters per
channel followed by three series allpass diffusers, with different delay
lengths for left and right so a centred source produces a wide, decorrelated
tail.  The wet signal is returned separately and added to the untouched dry
signal, so the effect adds no pipeline latency.

Processing is block-vectorised: every delay line is longer than the largest
processing chunk (at 48 kHz the shortest is ~12 ms, while a block is 10 ms), so
all delay reads fall in past history and each chunk reduces to numpy arithmetic.
"""

import numpy as np

from .config import RATE, CHANNELS


def _ms_to_samples(ms):
    return max(1, int(round(ms * RATE / 1000.0)))


class ConcertHall:
    """Stereo concert-hall reverberator (fixed size, zero added latency)."""

    RT60 = 2.4                    # decay time to -60 dB in seconds
    DAMP = 0.35                   # feedback high-frequency damping
    DIFFUSION = 0.62              # allpass coefficient
    CROSS = 0.22                  # cross-feed between channels for width
    OUTPUT_GAIN = 0.75            # wet amplitude relative to dry input

    COMB_MS = (
        (29.7, 37.1, 41.1, 43.7, 47.3, 53.9),
        (31.3, 39.7, 43.3, 46.1, 49.9, 56.3),
    )
    ALLPASS_MS = (
        (12.1, 17.9, 24.7),
        (13.3, 19.3, 26.9),
    )

    def __init__(self):
        self._comb_delays = [
            (tuple(_ms_to_samples(ms) for ms in self.COMB_MS[ch]),
             tuple(10.0 ** (-3.0 * (d / float(RATE)) / self.RT60)
                   for d in (_ms_to_samples(ms) for ms in self.COMB_MS[ch])))
            for ch in range(CHANNELS)
        ]
        self._allpass_delays = [
            tuple(_ms_to_samples(ms) for ms in self.ALLPASS_MS[ch])
            for ch in range(CHANNELS)
        ]
        self._max_chunk = min(
            min(d for d in self._comb_delays[ch][0])
            for ch in range(CHANNELS)
        )
        self._max_chunk = min(
            self._max_chunk,
            min(min(ds) for ds in self._allpass_delays),
        )
        self.reset()

    def reset(self):
        """Clear all delay-line history."""
        self._comb_hist = [
            [np.zeros(d + 1, dtype=np.float64) for d in self._comb_delays[ch][0]]
            for ch in range(CHANNELS)
        ]
        self._ap_x = [
            [np.zeros(d, dtype=np.float64) for d in self._allpass_delays[ch]]
            for ch in range(CHANNELS)
        ]
        self._ap_y = [
            [np.zeros(d, dtype=np.float64) for d in self._allpass_delays[ch]]
            for ch in range(CHANNELS)
        ]

    def process(self, x):
        """Return the stereo wet signal for a block (n, channels) of audio."""
        x = np.asarray(x, dtype=np.float64)
        if x.ndim == 1:
            x = x[:, None]
        n = x.shape[0]
        if n == 0:
            return np.zeros((0, CHANNELS), dtype=np.float32)
        if x.shape[1] == 1:
            x = np.repeat(x, CHANNELS, axis=1)

        out = np.empty((n, CHANNELS), dtype=np.float64)
        pos = 0
        while pos < n:
            m = min(self._max_chunk, n - pos)
            out[pos:pos + m] = self._process_chunk(x[pos:pos + m])
            pos += m
        return (out * self.OUTPUT_GAIN).astype(np.float32)

    def _process_chunk(self, x):
        m = x.shape[0]
        dry = np.empty((m, CHANNELS), dtype=np.float64)
        # Cross-feed a little of each channel into the other so even a
        # dead-centre mono source excites both decorrelated tails.
        dry[:, 0] = x[:, 0] + self.CROSS * x[:, 1]
        dry[:, 1] = x[:, 1] + self.CROSS * x[:, 0]

        out = np.empty((m, CHANNELS), dtype=np.float64)
        for ch in range(CHANNELS):
            total = np.zeros(m, dtype=np.float64)
            comb_sig = dry[:, ch]
            for i, (d, g) in enumerate(zip(*self._comb_delays[ch])):
                hist = self._comb_hist[ch][i]
                # y[t] = x[t] + g * lowpass(y[t-d]) using a 2-tap FIR
                feedback = ((1.0 - self.DAMP) * hist[1:m + 1]
                            + self.DAMP * hist[0:m])
                y = comb_sig + g * feedback
                # Keep only the delayed part in the wet path so the direct
                # signal stays untouched and the reverb starts after the
                # shortest reflection.
                total += g * feedback
                hist[:-m] = hist[m:]
                hist[-m:] = y
            total /= np.sqrt(float(len(self._comb_delays[ch][0])))

            sig = total
            for i, d in enumerate(self._allpass_delays[ch]):
                g = self.DIFFUSION
                xh = self._ap_x[ch][i]
                yh = self._ap_y[ch][i]
                y = -g * sig + xh[0:m] + g * yh[0:m]
                xh[:-m] = xh[m:]
                xh[-m:] = sig
                yh[:-m] = yh[m:]
                yh[-m:] = y
                sig = y
            out[:, ch] = sig
        return out
