import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parent.parent

@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class KeyChangeTests(unittest.TestCase):
    """Runs the real worklets in Node on signals whose right answer is known (bench/key.mjs)."""
    @classmethod
    def setUpClass(cls):
        done = subprocess.run(["node", "bench/key.mjs", "--json"], cwd=ROOT, capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, done.stderr
        cls.results = json.loads(done.stdout)
        cls.new, cls.old = cls.results["stretch"], cls.results["granular"]

    def test_steady_tones_stay_steady_and_in_tune(self):
        self.assertLess(self.new["wobble"], 1.5)
        self.assertLess(self.new["wobble"], self.old["wobble"] / 4)
        self.assertLess(self.new["cents"], 5)

    def test_drum_hits_stay_single(self):
        self.assertLess(self.new["early"], self.results["original"]["early"] + 2)

    def test_tempo_and_reported_delay_are_right(self):
        self.assertLess(self.new["burstError"], .02)
        for engine in (self.new, self.old):  # lyrics and video rely on this number
            self.assertAlmostEqual(engine["middle"], engine["latency"], delta=.01)
        self.assertLessEqual(self.new["latency"], .15)

    def test_the_switch_between_paths(self):
        done = subprocess.run(["node", "bench/switch.mjs"], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
