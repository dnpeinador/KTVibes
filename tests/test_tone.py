import unittest
import unittest.mock
import numpy as np
from ktvibes import tone

def phrase(slope, midi=52, seconds=4):
    """A buzzing voice whose harmonics fall by `slope` dB per octave."""
    t = np.arange(tone.RATE * seconds) / tone.RATE
    hz = 440 * 2 ** ((midi - 69) / 12)
    x = sum(10 ** (-slope * np.log2(k) / 20) * np.sin(2 * np.pi * hz * k * t + k * k) for k in range(1, int(10000 / hz)))
    return .1 * x / np.abs(x).max()

class ToneTests(unittest.TestCase):
    def test_thin_voice_gets_body_and_dark_voice_gets_air(self):
        thin, dark = tone.suggest(phrase(2)), tone.suggest(phrase(14))
        self.assertGreaterEqual(thin["bass"], 2)
        self.assertLess(thin["treble"], 0)
        self.assertLess(dark["bass"], 0)
        self.assertGreater(dark["treble"], 2)
        self.assertTrue(all(abs(v) <= tone.LIMIT for v in (*thin.values(), *dark.values())))

    def test_an_ordinary_voice_is_left_alone(self):
        with unittest.mock.patch.object(tone, 'balance', return_value={'bass': -4, 'mid': -4.7, 'treble': -14.8}):
            self.assertEqual(tone.suggest(phrase(6)), {'bass': 0, 'mid': 0, 'treble': 0})

    def test_silence_is_refused(self):
        with self.assertRaises(ValueError):
            tone.suggest(np.zeros(tone.RATE * 4))
