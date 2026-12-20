"""Concert-hall reverb tests.

Run from the project root:  python3 -m unittest discover -s tests -v
"""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from minieq.config import RATE, CHANNELS, BLOCK, LOOKAHEAD, CEILING  # noqa: E402
from minieq.dsp import Engine                                     # noqa: E402
from minieq.reverb import ConcertHall                             # noqa: E402


def run(engine, signal):
    out = []
    for i in range(0, len(signal) - BLOCK + 1, BLOCK):
        out.append(engine.process_array(signal[i:i + BLOCK]))
    return np.concatenate(out, axis=0)


def rms(a):
    return float(np.sqrt(np.mean(np.asarray(a, dtype=np.float64) ** 2)))


class TestConcertHall(unittest.TestCase):

    def test_off_is_bitperfect(self):
        rng = np.random.default_rng(21)
        x = (rng.standard_normal((BLOCK * 20, CHANNELS)) * 0.2).astype(np.float32)
        eng = Engine()
        self.assertFalse(eng.hall_on)
        y = run(eng, x)
        self.assertTrue(eng.clean)
        np.testing.assert_array_equal(y[LOOKAHEAD:], x[:-LOOKAHEAD])

    def test_bypass_ignores_hall(self):
        rng = np.random.default_rng(22)
        x = (rng.standard_normal((BLOCK * 20, CHANNELS)) * 0.2).astype(np.float32)
        eng = Engine()
        eng.hall_on = True
        eng.hall_amount = 0.8
        eng.bypass = True
        y = run(eng, x)
        np.testing.assert_array_equal(y[LOOKAHEAD:], x[:-LOOKAHEAD])

    def test_zero_amount_is_unchanged_and_clean(self):
        rng = np.random.default_rng(23)
        x = (rng.standard_normal((BLOCK * 20, CHANNELS)) * 0.2).astype(np.float32)
        eng = Engine()
        eng.hall_on = True
        eng.hall_amount = 0.0
        y = run(eng, x)
        self.assertTrue(eng.clean)
        np.testing.assert_array_equal(y[LOOKAHEAD:], x[:-LOOKAHEAD])

    def test_hall_adds_tail_without_extra_latency(self):
        x = np.zeros((BLOCK * 120, CHANNELS), dtype=np.float32)
        x[0, :] = 0.5
        eng = Engine()
        eng.hall_on = True
        eng.hall_amount = 1.0
        y = run(eng, x)
        self.assertTrue(np.all(np.isfinite(y)))
        # Dry impulse stays exactly at the limiter's fixed lookahead delay.
        self.assertEqual(int(np.argmax(np.abs(y[:, 0]))), LOOKAHEAD)
        self.assertAlmostEqual(float(y[LOOKAHEAD, 0]), 0.5, delta=1e-4)
        # Reverb tail appears after the shortest reflection (~30 ms).
        early = np.abs(y[LOOKAHEAD + 1:LOOKAHEAD + 1400])
        self.assertLess(float(early.max()), 1e-5)
        tail = y[LOOKAHEAD + 2000:]
        self.assertGreater(rms(tail), 1e-4)
        self.assertLessEqual(float(np.abs(y).max()), CEILING * 1.02)
        self.assertEqual(eng.clip_count, 0)

    def test_reverb_is_stereo_and_decays(self):
        rng = np.random.default_rng(24)
        hall = ConcertHall()
        burst = (rng.standard_normal((BLOCK * 20, CHANNELS)) * 0.1).astype(np.float32)
        silence = np.zeros((BLOCK * 220, CHANNELS), dtype=np.float32)
        signal = np.concatenate((burst, silence), axis=0)
        out = np.concatenate(
            [hall.process(signal[i:i + BLOCK])
             for i in range(0, len(signal), BLOCK)], axis=0)
        self.assertTrue(np.all(np.isfinite(out)))
        tail = out[BLOCK * 20:]
        self.assertGreater(rms(tail), 1e-5)
        corr = float(np.corrcoef(tail[:, 0], tail[:, 1])[0, 1])
        self.assertLess(abs(corr), 0.5)
        early = rms(tail[:BLOCK * 40])
        late = rms(tail[BLOCK * 160:])
        self.assertGreater(early, 2.0 * late)
        hall.reset()
        zero = hall.process(np.zeros((BLOCK, CHANNELS), dtype=np.float32))
        self.assertEqual(float(np.abs(zero).max()), 0.0)

    def test_hall_fades_cleanly_when_toggled(self):
        rng = np.random.default_rng(25)
        x = (rng.standard_normal((BLOCK * 120, CHANNELS)) * 0.2).astype(np.float32)
        eng = Engine()
        eng.hall_on = True
        eng.hall_amount = 0.5
        out = []
        for i in range(0, len(x), BLOCK):
            if i == BLOCK * 40:
                eng.hall_on = False
            out.append(eng.process_array(x[i:i + BLOCK]))
        y = np.concatenate(out, axis=0)
        self.assertTrue(np.all(np.isfinite(y)))
        self.assertLessEqual(float(np.abs(y).max()), 1.0)
        # After the fade completes the engine is back to bit-perfect mode.
        self.assertEqual(eng._hall_mix, 0.0)
        self.assertTrue(eng.clean)
        np.testing.assert_array_equal(y[-BLOCK + LOOKAHEAD:], x[-BLOCK:-LOOKAHEAD])

    def test_hall_respects_limiter_ceiling_with_boost(self):
        rng = np.random.default_rng(26)
        x = (rng.standard_normal((BLOCK * 200, CHANNELS)) * 0.3).astype(np.float32)
        eng = Engine()
        eng.target_gain = 2.0
        eng.hall_on = True
        eng.hall_amount = 1.0
        y = run(eng, x)
        self.assertTrue(np.all(np.isfinite(y)))
        self.assertLessEqual(float(np.abs(y).max()), CEILING * 1.02)
        self.assertEqual(eng.clip_count, 0)

    def test_hall_reset_clears_state(self):
        rng = np.random.default_rng(27)
        hall = ConcertHall()
        x = (rng.standard_normal((BLOCK * 10, CHANNELS)) * 0.2).astype(np.float32)
        for i in range(0, len(x), BLOCK):
            hall.process(x[i:i + BLOCK])
        hall.reset()
        quiet = hall.process(np.zeros((BLOCK, CHANNELS), dtype=np.float32))
        self.assertEqual(float(np.abs(quiet).max()), 0.0)


if __name__ == "__main__":
    unittest.main()
