import unittest
import numpy as np
from ktvibes import pitch

def voice(midi, noise=.003):
    t = np.arange(pitch.WINDOW) / pitch.RATE
    hz = 440 * 2 ** ((midi - 69) / 12)
    rng = np.random.default_rng(1)
    # The second harmonic is louder than the first, as in a real voice: the classic way to read an octave high.
    return sum(a * np.sin(2 * np.pi * hz * k * t + k) for k, a in ((1, .05), (2, .1), (3, .06))) + noise * rng.standard_normal(len(t))

class PitchTests(unittest.TestCase):
    def test_reads_notes_without_octave_errors(self):
        for midi in range(38, 84, 3):
            read, clarity = pitch.track(voice(midi))
            self.assertAlmostEqual(read[0], midi, delta=.1)
            self.assertGreater(clarity[0], pitch.CLEAR)

    def test_noise_and_silence_are_not_notes(self):
        rng = np.random.default_rng(1)
        self.assertLess(pitch.track(.1 * rng.standard_normal(pitch.WINDOW))[1][0], pitch.CLEAR)
        self.assertEqual(pitch.track(np.zeros(pitch.WINDOW))[1][0], 0)

    def test_range_needs_held_notes_and_drops_strays(self):
        reach = pitch.Reach()
        self.assertIsNone(reach.range())
        for note in (48, 50, 53, 57, 60):
            for _ in range(15):
                reach.add(note, .95)
        for _ in range(12):
            reach.add(84, .95)  # an octave error
        for _ in range(3):
            reach.add(45, .95)  # only touched
        self.assertEqual(reach.range(), (48, 60))

    def test_suggested_key_fits_the_singer(self):
        high_song = {'64': .3, '67': .4, '71': .3}
        self.assertLess(pitch.suggest(high_song, 45, 70)['key'], 0)
        self.assertEqual(pitch.suggest({'55': .5, '60': .5}, 45, 70)['key'], 0)
        self.assertEqual(pitch.suggest({'67': .5, '72': .5}, 40, 64)['octave'], -1)
