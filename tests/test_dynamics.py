import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

import numpy as np

from ktvibes import dynamics, voice
from ktvibes.queue import State

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
import dynamics as bench  # noqa: E402  bench/dynamics.py

COMPILER = any(map(shutil.which, ("cc", "gcc", "clang")))

@unittest.skipUnless(COMPILER, "needs a C compiler")
class DynamicsTests(unittest.TestCase):
    """The compiled plugins, run block by block as PipeWire runs them, with the settings voice.py gives it."""
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.library = dynamics.build(cls.folder.name)
        cls.settings = bench.settings()

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def plugin(self, label, **change):
        return dynamics.Plugin(self.library, label, {**self.settings[label], **change})

    def test_built_once_per_source(self):
        self.assertEqual(dynamics.build(self.folder.name), self.library)

    def test_compressor_follows_its_curve(self):
        for rms, expected in ((-45, -45), (-10, -30 + 20 / 3)):  # below the knee: untouched; above: 3:1
            out = self.plugin("compressor", Threshold=-30, Ratio=3, Makeup=0)(bench.vowel(1, rms=10 ** (rms / 20)))
            self.assertAlmostEqual(bench.level(out)[50:].mean(), expected, delta=.5)

    def test_compressor_at_zero_lets_the_voice_through(self):
        x = bench.vowel(1, rms=.3)
        on = State()
        on.mic_compress = 0
        settings = voice.controls(on)
        out = self.plugin("compressor", Threshold=settings["comp:Threshold"], Ratio=settings["comp:Ratio"], Makeup=settings["comp:Makeup"])(x)
        np.testing.assert_allclose(out, x, atol=1e-6)

    def test_compressor_attack_and_release_take_their_time(self):
        x = np.concatenate([bench.vowel(.5, rms=.003), bench.vowel(.5, rms=.3, seed=6), bench.vowel(.5, rms=.003, seed=7)])
        out = self.plugin("compressor", Threshold=-30, Ratio=3, Makeup=0)(x)
        cut = bench.level(x) - bench.level(out)
        final = cut[90:99].mean()
        self.assertGreater(cut[50], 1)  # reacting within the first 10 ms
        self.assertAlmostEqual(cut[54], final, delta=1)  # settled after 5 attack times
        self.assertGreater(cut[105], 2)  # still letting go 50 ms after the loud part
        self.assertLess(cut[140], .5)

    def test_moderate_compression_on_loud_phrases(self):
        phrases = bench.phrases(bench.Chain(self.library))
        self.assertTrue(2 <= phrases["loud_cut"] <= 6, phrases)
        self.assertLess(phrases["gap_out"], phrases["gap_in"] - 3)

    def test_deesser_softens_s_and_leaves_vowels(self):
        s = bench.sibilance(self.library)
        self.assertTrue(3 <= s["s_cut"] <= 6.5, s)
        self.assertLess(s["vowel_highs"], .5)
        self.assertLess(s["vowel_lows"], .1)

    def test_deesser_off_is_transparent(self):
        x = np.concatenate([bench.vowel(.3), bench.hiss(.2)])
        np.testing.assert_allclose(self.plugin("deesser", Range=0)(x), x, atol=1e-5)

    def test_deesser_ignores_microphone_gain(self):
        x = np.concatenate([bench.vowel(.3, rms=.03), bench.hiss(.15, rms=.03), bench.vowel(.3, rms=.03)])
        cuts = []
        for gain in (.05, 1, 10):
            plugin = self.plugin("deesser")
            plugin(x * gain)
            cuts.append(plugin.most)
        self.assertLess(max(cuts) - min(cuts), .1)

    def test_limiter_holds_its_ceiling_and_leaves_the_rest(self):
        peaks = bench.peaks(self.library)
        self.assertGreater(peaks["peak_in"], 5)
        self.assertLessEqual(peaks["peak_out"], -1 + 1e-3)
        quiet = bench.vowel(1, rms=.1)
        left, right = self.plugin("limiter")(quiet, quiet)
        np.testing.assert_array_equal(left, quiet)

    def test_no_latency(self):
        self.assertEqual(set(bench.latency(self.library).values()), {0})

    def test_silence_and_odd_input_stay_finite(self):
        x = np.concatenate([np.zeros(48000), np.full(4800, 1e-30), bench.vowel(.2), np.zeros(4800)]).astype("float32")
        for label in ("compressor", "deesser"):
            self.assertTrue(np.isfinite(self.plugin(label)(x)).all())
        self.assertTrue(np.isfinite(self.plugin("limiter")(x, x)[0]).all())

@unittest.skipUnless(COMPILER, "needs a C compiler")
class GraphTests(unittest.TestCase):
    def test_chain_order_with_the_plugins(self):
        args = json.loads(voice.config(State(), Path("/tmp/room.wav"), Path("/tmp/d.so")))["context.modules"][-1]["args"]
        graph = args["filter.graph"]
        nodes = {n["name"]: n for n in graph["nodes"]}
        links = {(l["output"].split(":")[0], l["input"].split(":")[0]) for l in graph["links"]}
        for pair in (("treble", "comp"), ("comp", "deess"), ("deess", "vol"), ("ml", "limit"), ("mr", "limit")):
            self.assertIn(pair, links)
        self.assertEqual(graph["outputs"], ["limit:Out L", "limit:Out R"])
        self.assertEqual((nodes["comp"]["type"], nodes["comp"]["plugin"]), ("ladspa", "/tmp/d.so"))
        self.assertEqual(nodes["comp"]["control"]["Threshold"], -30)
        self.assertEqual(nodes["deess"]["control"]["Range"], 6)

    def test_settings_reach_the_running_chain(self):
        state = State()
        state.mic_compress, state.mic_deess = 0, "off"
        now = voice.controls(state)
        self.assertEqual((now["comp:Ratio"], now["deess:Range"]), (1, 0))
        self.assertNotIn("comp:Ratio", voice.controls(state, plugin=False))  # nothing to set without the plugins

    def test_without_a_compiler_the_chain_is_as_before(self):
        graph = json.loads(voice.config(State(), Path("/tmp/room.wav")))["context.modules"][-1]["args"]["filter.graph"]
        self.assertEqual(graph["outputs"], ["ml:Out", "mr:Out"])
        self.assertFalse(any(n["type"] == "ladspa" for n in graph["nodes"]))
