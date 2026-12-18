import asyncio
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest

import numpy as np

from ktvibes import perform
from ktvibes.queue import State

RATE = perform.RATE

def reports(begin, end, at, rate=1.0, key=0, every=perform.REPORT, jitter=0.0):
    """The TV's reports while the song plays from `at` at time `begin` until `end`, a little rough as real ones are."""
    rng = np.random.default_rng(int(begin * 10) + 1)
    out, t = [], begin
    while t < end:
        out.append((t, at + rate * (t - begin) + rng.uniform(-jitter, jitter), rate, key))
        t += every
    return out

class TimelineTests(unittest.TestCase):
    def test_a_song_sung_straight_through(self):
        start = 1000.0
        segments = perform.timeline(reports(1002.0, 1180, 0.0, jitter=.01), [], start, RATE, latency=.05)
        self.assertEqual(len(segments), 2)
        first, end = segments
        self.assertAlmostEqual(first["voice"], 2.05, delta=.01)  # the song's beginning, heard 50 ms after it was reported
        self.assertAlmostEqual(first["song"], 0, delta=.01)
        self.assertEqual((first["rate"], end["rate"], end["song"]), (1, 0, None))

    def test_pause_seek_key_and_speed_each_start_a_segment(self):
        start, marks = 0.0, [(30.0, "pause"), (40.0, "play"), (60.0, "seek"), (80.0, "key"), (100.0, "speed")]
        samples = (reports(5, 30, 0) + reports(40, 60, 25) + reports(60.1, 80, 120.1) + reports(80.1, 100, 140.1, key=2)
                   + reports(100.1, 120, 160.075, rate=.75, key=2))
        segments = perform.timeline(samples, marks, start, RATE, latency=0)
        shape = [(round(s["voice"], 1), None if s["song"] is None else round(s["song"], 1), s["rate"], s["key"]) for s in segments]
        self.assertEqual(shape, [(5.0, 0.0, 1, 0), (30.0, None, 0, 0), (40.0, 25.0, 1, 0), (60.0, 120.0, 1, 0),
                                 (80.0, 140.0, 1, 2), (100.0, 160.0, .75, 2), (120.1, None, 0, 2)])

    def test_the_microphone_clock(self):
        # Reads arrive late by 5 to 30 ms; the device runs 40 ppm fast.
        rng = np.random.default_rng(3)
        reads = [(500 + n / (RATE * 1.00004) + rng.uniform(.005, .03), n) for n in range(1920, RATE * 120, 1920 * 13)]
        start, speed = perform.clock(reads)
        self.assertAlmostEqual(start, 500.005, delta=.002)
        self.assertAlmostEqual(speed / RATE, 1.00004, delta=2e-5)

    def test_singing_needs_a_voice(self):
        with tempfile.TemporaryDirectory() as folder:
            raw = Path(folder, "voice.f32")
            noise = np.random.default_rng(1).standard_normal(RATE * 30).astype("<f4") * 1e-4
            noise.tofile(raw)
            self.assertLess(perform.singing(raw), 1)
            sung = noise.copy()
            sung[RATE * 5:RATE * 25] += .1 * np.sin(np.arange(RATE * 20) * 2 * np.pi * 220 / RATE)
            sung.tofile(raw)
            self.assertAlmostEqual(perform.singing(raw), 20, delta=.2)

class RecorderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.recorder = perform.Recorder(Path(self.folder.name))
        self.state = State()
        song = await self.state.add("abcdefghijk", "IU", "좋은 날", singer="Diego")
        song["status"], song["duration"] = "ready", 200
        self.state.promote()
        self.state.player, self.state.mic, self.state.mic_engine = object(), "hall", "native"

    async def asyncTearDown(self):
        self.folder.cleanup()

    def test_records_only_a_sung_song_with_the_native_microphone(self):
        self.assertEqual(self.recorder.wanted(self.state), self.state.current["key"])
        for change in ({"mic": "off"}, {"mic_engine": "browser"}, {"player": None}):
            state = State()
            state.__dict__.update({**self.state.__dict__, **change})
            self.assertIsNone(self.recorder.wanted(state))

    async def test_the_tv_reports_feed_the_take(self):
        take = perform.Take(self.state, self.recorder.waiting)
        self.state.on_control = lambda action, message: take.note(action, message, self.state)
        key = self.state.current["key"]
        now = time.time() * 1000
        await self.state.control({"action": "progress", "key": key, "position": 10, "heard": 9.9, "rate": 1, "at": now}, self.state.player)
        await self.state.control({"action": "progress", "key": key, "position": 10, "heard": 9.9, "rate": 1, "at": 5}, self.state.player)  # another clock
        await self.state.control({"action": "progress", "key": key, "position": 10, "heard": float("nan"), "rate": 1, "at": now}, self.state.player)
        await self.state.control({"action": "pause"})
        self.assertEqual([round(s[0] - now / 1000, 1) for s in take.samples], [0, 0])
        self.assertEqual([a for _, a in take.marks], ["pause"])

    async def test_frequent_reports_do_not_flood_the_remotes(self):
        self.state.player = object()
        sent = []
        async def counting(persist=True):
            sent.append(persist)
        self.state.broadcast = counting
        for n in range(8):
            await self.state.control({"action": "progress", "key": self.state.current["key"], "position": n / 4}, self.state.player)
        self.assertEqual(len(sent), 1)
        self.assertEqual(self.state.position, 1.75)  # each still moves the position

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    async def test_keep_nudge_and_forget(self):
        take = perform.Take(self.state, self.recorder.waiting)
        take.folder.mkdir(parents=True)
        voice = (.1 * np.sin(np.arange(RATE * 30) * 2 * np.pi * 220 / RATE)).astype("<f4")
        voice.tofile(take.folder / "voice.f32")
        take.reads = [(100 + n / RATE + .01, n) for n in range(0, RATE * 30, RATE // 2)]
        take.samples = reports(103.0, 129, 0)
        self.recorder.take = take
        await self.recorder.finish(self.state)
        self.assertEqual([t["title"] for t in self.state.takes], ["좋은 날"])
        kept = await self.recorder.keep(take.id, self.state)
        self.assertEqual((kept["singer"], kept["song"]["id"], self.state.takes), ("Diego", "abcdefghijk", []))
        self.assertAlmostEqual(kept["timeline"][0]["voice"], 1, delta=.01)  # all but a second before the song is cut
        self.assertAlmostEqual(kept["length"], 28, delta=.1)
        self.assertTrue((self.recorder.root / take.id / "voice.opus").stat().st_size > 1000)
        self.assertFalse((self.recorder.waiting / take.id).exists())
        self.assertEqual(self.recorder.nudge(take.id, 2)["nudge"], .5)
        self.assertEqual([t["id"] for t in self.recorder.saved()], [take.id])
        self.assertTrue(self.recorder.forget(take.id, self.state))
        self.assertEqual(self.recorder.saved(), [])

    async def test_silence_and_old_takes_are_dropped(self):
        take = perform.Take(self.state, self.recorder.waiting)
        take.folder.mkdir(parents=True)
        np.zeros(RATE * 30, "<f4").tofile(take.folder / "voice.f32")
        take.samples = reports(1, 29, 0)
        self.recorder.take = take
        await self.recorder.finish(self.state)
        self.assertEqual((self.state.takes, take.folder.exists()), ([], False))
        self.recorder.pending["x" * 32] = {"id": "x" * 32, "until": time.time() - 1, "song": {}, "singer": "", "seconds": 0}
        self.recorder.expire(self.state)
        self.assertEqual(self.recorder.pending, {})

@unittest.skipUnless(all(importlib.util.find_spec(n) for n in ("fastapi", "httpx")), "needs the API dependencies")
class PerformanceAPITests(unittest.TestCase):
    def test_routes(self):
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from ktvibes import main
        with tempfile.TemporaryDirectory() as folder:
            recorder = perform.Recorder(Path(folder))
            saved = recorder.root / ("a" * 32)
            saved.mkdir(parents=True)
            (saved / "take.json").write_text(json.dumps({"id": "a" * 32, "at": 1, "song": {"id": "abcdefghijk"}, "nudge": 0}))
            (saved / "voice.opus").write_bytes(b"OggS")
            async def idle(*args):
                await asyncio.Event().wait()
            with patch.object(main, "recorder", recorder), patch.object(main, "CACHE", Path(folder)), patch.object(main.worker, "run", idle), \
                    patch.object(main, "state", State()), TestClient(main.app) as client:
                listing = client.get("/api/performances").json()
                self.assertEqual(([t["id"] for t in listing["saved"]], listing["saved"][0]["music"], listing["waiting"]), (["a" * 32], False, []))
                self.assertEqual(client.get(f"/api/performances/{'a' * 32}/voice.opus").content, b"OggS")
                self.assertEqual(client.patch(f"/api/performances/{'a' * 32}", params={"nudge": .02}).json()["nudge"], .02)
                self.assertEqual(client.post(f"/api/performances/{'b' * 32}").status_code, 404)
                self.assertEqual(client.get("/api/performances/..%2Funsaved/voice.opus").status_code, 404)
                self.assertEqual(client.delete(f"/api/performances/{'a' * 32}").status_code, 200)
                self.assertEqual(client.delete(f"/api/performances/{'a' * 32}").status_code, 404)
                self.assertEqual(client.get("/recordings").status_code, 200)
