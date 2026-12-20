"""Approximate layer separation tests.

Run from the project root:  python3 -m unittest discover -s tests -v
"""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from minieq.config import RATE, CHANNELS, BLOCK, LOOKAHEAD  # noqa: E402
from minieq.dsp import Engine                            # noqa: E402
from minieq.layers import FRAME, LATENCY                 # noqa: E402

# vocals, drums, bass, instruments
VOCALS, DRUMS, BASS, INST = range(4)


def run(engine, signal):
    out = []
    for i in range(0, len(signal) - BLOCK + 1, BLOCK):
        out.append(engine.process_array(signal[i:i + BLOCK]))
    return np.concatenate(out, axis=0)


def rms(a):
    return float(np.sqrt(np.mean(np.asarray(a, dtype=np.float64) ** 2)))


def tone(freq, n, amp=0.1, pan=None):
    t = np.arange(n) / RATE
    s = (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    if pan == "left":
        return np.stack((s, np.zeros_like(s)), axis=1)
    if pan == "right":
        return np.stack((np.zeros_like(s), s), axis=1)
    return np.stack((s, s), axis=1)


def separate(signal, gains, warmup=40, measure=20):
    eng = Engine()
    eng.layers_on = True
    eng.layer_target[:] = gains
    y = run(eng, signal)
    d = LOOKAHEAD + LATENCY
    start = (warmup + 1) * BLOCK + d + FRAME
    return y[start:start + measure * BLOCK], signal[start - d:start - d + measure * BLOCK]


class TestLayers(unittest.TestCase):

    def test_unity_gains_reconstruct_input(self):
        rng = np.random.default_rng(11)
        x = (rng.standard_normal((BLOCK * 120, CHANNELS)) * 0.2).astype(np.float32)
        eng = Engine()
        eng.layers_on = True
        eng.layer_target[:] = 1.0
        y = run(eng, x)
        d = LATENCY + LOOKAHEAD
        np.testing.assert_allclose(y[d + FRAME:], x[FRAME:len(x) - d],
                                   atol=1e-5, rtol=1e-4)

    def test_bass_layer_keeps_low_and_drops_high(self):
        low = tone(70.0, BLOCK * 400)
        high = tone(1500.0, BLOCK * 400)

        yl, xl = separate(low, [0, 0, 1, 0])
        yh, xh = separate(high, [0, 0, 1, 0])

        kept = rms(yl) / rms(xl)
        rejected = rms(yh) / rms(xh)
        self.assertGreater(kept, 0.9)
        self.assertLess(rejected, 0.02)

    def test_instruments_layer_is_the_stereo_sides(self):
        wide = tone(1000.0, BLOCK * 400, pan="left")
        center = tone(1000.0, BLOCK * 400)

        yw, xw = separate(wide, [0, 0, 0, 1])
        yc, xc = separate(center, [0, 0, 0, 1])

        self.assertGreater(rms(yw) / rms(xw), 0.7)   # hard-panned -> sides
        self.assertLess(rms(yc) / rms(xc), 0.02)     # dead centre -> no sides

    def test_vocals_layer_is_the_centre(self):
        center = tone(1000.0, BLOCK * 400)
        wide = tone(1000.0, BLOCK * 400, pan="left")

        yc, xc = separate(center, [1, 0, 0, 0])
        yw, xw = separate(wide, [1, 0, 0, 0])

        self.assertGreater(rms(yc) / rms(xc), 0.9)
        self.assertLess(rms(yw) / rms(xw), 0.3)

    def test_drums_layer_prefers_transients(self):
        n = BLOCK * 400
        steady = tone(1000.0, n)
        hits = np.zeros(n, dtype=np.float32)
        hits[::BLOCK * 8] = 0.5
        perc = np.stack((hits, hits), axis=1)

        ys, xs = separate(steady, [0, 1, 0, 0])
        yp, xp = separate(perc, [0, 1, 0, 0])

        self.assertLess(rms(ys) / rms(xs), 0.05)
        self.assertGreater(rms(yp), 0.002)

    def test_all_layers_zero_is_silence(self):
        x = tone(440.0, BLOCK * 200)
        y, _ = separate(x, [0, 0, 0, 0])
        self.assertLess(rms(y), 1e-5)

    def test_gain_is_per_layer(self):
        x = tone(70.0, BLOCK * 300)
        y1, _ = separate(x, [0, 0, 1, 1])
        y2, _ = separate(x, [0, 0, 2, 1])
        self.assertGreater(rms(y2), 1.5 * rms(y1))


if __name__ == "__main__":
    unittest.main()
