"""Run from the project root:  python3 -m unittest discover -s tests -v"""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from minieq.config import (  # noqa: E402
    RATE, CHANNELS, BLOCK, LOOKAHEAD, CEILING, NBANDS,
)
from minieq.dsp import Engine, peaking_biquad, sliding_max_forward  # noqa: E402


def sine(freq, n, amp=0.5, phase0=0.0):
    t = (np.arange(n) + phase0) / RATE
    x = amp * np.sin(2 * np.pi * freq * t)
    return np.repeat(x[:, None], CHANNELS, axis=1).astype(np.float32)


def mastered_style(n):
    """Music-like test signal: 220 Hz body plus loud 70 Hz transients.

    Roughly a 12-16 dB crest factor, i.e. what a normal mastered track looks
    like: lots of peak headroom on top of a much lower RMS level.
    """
    t = np.arange(n) / RATE
    x = (0.18 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
    hits = (np.arange(n) % (RATE // 2)) < int(0.006 * RATE)
    x[hits] = (0.9 * np.sin(2 * np.pi * 70.0 * t[hits])).astype(np.float32)
    return np.repeat(x[:, None], CHANNELS, axis=1)


def run(engine, signal, block=BLOCK):
    out = []
    for i in range(0, len(signal) - block + 1, block):
        out.append(engine.process_array(signal[i:i + block]))
    return np.concatenate(out, axis=0)


class TestDSP(unittest.TestCase):

    def test_unity_biquad_is_identity(self):
        b, a = peaking_biquad(1000.0, 0.0)
        np.testing.assert_allclose(b, a, rtol=0, atol=0)

    def test_sliding_max_matches_bruteforce(self):
        rng = np.random.default_rng(7)
        a = rng.random(200).astype(np.float32)
        w = 17
        got = sliding_max_forward(a, w)
        pad = np.pad(a, (0, w - 1), mode="edge")
        want = np.array([pad[i:i + w].max() for i in range(len(a))])
        np.testing.assert_allclose(got, want, rtol=0, atol=0)

    def test_bitperfect_passthrough(self):
        rng = np.random.default_rng(1)
        x = (rng.standard_normal((BLOCK * 20, CHANNELS)) * 0.3).astype(np.float32)
        eng = Engine()
        y = run(eng, x)
        self.assertTrue(eng.clean)
        self.assertEqual(len(y), len(x))
        np.testing.assert_array_equal(y[LOOKAHEAD:], x[:-LOOKAHEAD])
        self.assertTrue(np.all(y[:LOOKAHEAD] == 0.0))

    def test_bypass_is_bitperfect(self):
        rng = np.random.default_rng(2)
        x = (rng.standard_normal((BLOCK * 10, CHANNELS)) * 0.4).astype(np.float32)
        eng = Engine()
        eng.target_gain = 2.0
        eng.target_db[0] = 9.0
        eng.bypass = True
        y = run(eng, x)
        np.testing.assert_array_equal(y[LOOKAHEAD:], x[:-LOOKAHEAD])

    def test_constant_latency_when_active(self):
        x = np.zeros((BLOCK * 6, CHANNELS), dtype=np.float32)
        x[0, :] = 0.1
        eng = Engine()
        eng.target_gain = 1.5
        y = run(eng, x)
        idx = int(np.argmax(np.abs(y[:, 0])))
        self.assertEqual(idx, LOOKAHEAD)
        self.assertGreater(float(y[idx, 0]), 0.1)

    def test_limiter_respects_ceiling(self):
        # Exercise the limiter through the EQ (not the boost path): a +12 dB
        # 1 kHz band boost on a 0.9 sine would reach ~3.6 without limiting.
        x = sine(1000.0, BLOCK * 200, amp=0.9)
        eng = Engine()
        eng.target_db[5] = 12.0                    # 1 kHz band
        y = run(eng, x)
        tail = np.abs(y[BLOCK * 40:])
        self.assertLessEqual(float(tail.max()), 1.0)
        self.assertLessEqual(float(tail.max()), CEILING * 1.02)
        self.assertLess(eng.gr, -6.0)

    def test_limiter_transparent_below_ceiling(self):
        # EQ-only +3 dB on the 1 kHz band, quiet sine: limiter must do nothing
        eng = Engine()
        eng.target_db[5] = 3.0
        x = sine(1000.0, BLOCK * 120, amp=0.1)
        y = run(eng, x)
        self.assertEqual(eng.clip_count, 0)
        self.assertAlmostEqual(eng.gr, 0.0, places=4)
        rms_in = float(np.sqrt(np.mean(x[-BLOCK * 20:, 0] ** 2)))
        rms_out = float(np.sqrt(np.mean(y[-BLOCK * 20:, 0] ** 2)))
        self.assertAlmostEqual(rms_out / rms_in, 10.0 ** (3.0 / 20.0), delta=0.05)

    def test_eq_boosts_target_band(self):
        eng = Engine()
        eng.target_db[1] = 12.0                    # 62 Hz band
        warm = sine(62.0, BLOCK * 80, amp=0.1)
        run(eng, warm)
        phase = BLOCK * 80
        x = sine(62.0, BLOCK * 40, amp=0.1, phase0=phase)
        y = run(eng, x)
        ratio = float(np.sqrt(np.mean(y[:, 0] ** 2)) / np.sqrt(np.mean(x[:, 0] ** 2)))
        self.assertGreater(ratio, 2.5)
        self.assertEqual(eng.clip_count, 0)

    def test_boost_is_clean_on_steady_tone(self):
        # A steady tone boosted to 200 % must stay a clean sine (gain envelope
        # constant in steady state) - no waveshaping / harmonic distortion.
        x = sine(1000.0, BLOCK * 300, amp=0.5)
        eng = Engine()
        eng.target_gain = 2.0
        y = run(eng, x)[BLOCK * 150:, 0].astype(np.float64)
        w = np.hanning(len(y))
        mag = np.abs(np.fft.rfft(y * w)) ** 2
        k0 = int(np.argmax(mag))
        fund = float(mag[k0 - 3:k0 + 4].sum())
        dist = float(mag.sum()) - fund
        thd_db = 10.0 * np.log10(max(dist, 1e-30) / fund)
        self.assertLess(thd_db, -80.0)
        self.assertEqual(eng.clip_count, 0)
        self.assertLessEqual(float(np.abs(y).max()), CEILING * 1.02)

    def test_boost_doubles_perceived_loudness(self):
        x = mastered_style(BLOCK * 800)             # 8 s
        rms_in = float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))

        eng = Engine()
        eng.target_gain = 2.0                       # the "2x" button
        y = run(eng, x)[LOOKAHEAD:]

        rms_out = float(np.sqrt(np.mean(y.astype(np.float64) ** 2)))
        gain_db = 20.0 * np.log10(rms_out / rms_in)

        # A pure +6 dB gain is capped by 0 dBFS on this signal (≈ +5 dB RMS).
        # The clean loudness maximiser must get close to the +10 dB that
        # reads as 2x, with zero clipped samples.
        self.assertGreater(gain_db, 9.0)
        self.assertLessEqual(float(np.abs(y).max()), CEILING * 1.02)
        self.assertEqual(eng.clip_count, 0)

    def test_boost_quiet_material_is_exactly_double_and_unlimited(self):
        # Quiet material has headroom: 200 % is a clean +10 dB (2x perceived)
        # with the limiter completely idle and the waveform untouched.
        x = sine(1000.0, BLOCK * 200, amp=0.05)
        rms_in = float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))
        eng = Engine()
        eng.target_gain = 2.0
        y = run(eng, x)[LOOKAHEAD:]
        rms_out = float(np.sqrt(np.mean(y.astype(np.float64) ** 2)))
        gain_db = 20.0 * np.log10(rms_out / rms_in)
        self.assertAlmostEqual(gain_db, 10.0, delta=0.3)
        self.assertEqual(eng.clip_count, 0)
        self.assertAlmostEqual(eng.gr, 0.0, places=4)
        ref = x[:-LOOKAHEAD] * np.float32(2.0 * 10.0 ** (4.0 / 20.0))
        np.testing.assert_allclose(y, ref, rtol=1e-4, atol=1e-5)

    def test_boost_grows_monotonically_with_volume(self):
        x = mastered_style(BLOCK * 400)
        rms_in = float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))
        deltas = []
        for pct in (125, 150, 200):
            eng = Engine()
            eng.target_gain = pct / 100.0
            y = run(eng, x)[LOOKAHEAD:]
            rms_out = float(np.sqrt(np.mean(y.astype(np.float64) ** 2)))
            deltas.append(20.0 * np.log10(rms_out / rms_in))
            self.assertLessEqual(float(np.abs(y).max()), CEILING * 1.02)
            self.assertEqual(eng.clip_count, 0)
        self.assertLess(deltas[0], deltas[1])
        self.assertLess(deltas[1], deltas[2])
        self.assertGreater(deltas[0], 1.0)

    def test_full_volume_is_bitperfect_on_hot_material(self):
        x = mastered_style(BLOCK * 40)
        eng = Engine()
        y = run(eng, x)
        np.testing.assert_array_equal(y[LOOKAHEAD:], x[:-LOOKAHEAD])

    def test_no_nan_or_inf(self):
        rng = np.random.default_rng(3)
        x = (rng.standard_normal((BLOCK * 100, CHANNELS)) * 0.8).astype(np.float32)
        eng = Engine()
        eng.target_gain = 2.0
        eng.target_db[:] = np.linspace(-12, 12, NBANDS)
        y = run(eng, x)
        self.assertTrue(np.all(np.isfinite(y)))
        self.assertLessEqual(float(np.abs(y).max()), 1.0)

    def test_bytes_roundtrip(self):
        rng = np.random.default_rng(4)
        x = (rng.standard_normal((BLOCK, CHANNELS)) * 0.2).astype("<f4")
        eng = Engine()
        raw = x.tobytes()
        out = eng.process(raw)
        self.assertEqual(len(out), len(raw))
        self.assertIsInstance(out, bytes)


if __name__ == "__main__":
    unittest.main()
