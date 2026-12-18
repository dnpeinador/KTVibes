"""Recording performances (Linux with PipeWire): the singer's voice as the microphone gave it, before any effect, while
a song is on stage with the microphone on. Nothing stays unless someone asks: when the song ends the remote offers to
save it, and an unsaved take is gone after a quarter of an hour.

A saved one is performances/<id>/voice.opus and take.json: the song, who sang it, the microphone's settings, and a
timeline that puts each moment of the voice against the song, so /recordings can play both back in step. The voice is
kept dry so later work (scoring against the melody) can start from the voice itself; the page adds the effects."""
import asyncio
from contextlib import suppress
import json
import math
from pathlib import Path
import shutil
import subprocess
import time
import uuid

RATE = 48000
PENDING = 15 * 60  # seconds an unsaved take waits for an answer
SINGING = 15  # seconds of voice a take needs; less, and nobody really sang
REPORT = .25  # seconds between the TV's position reports while recording (static/tv.js)
# From the TV reporting a position to that moment leaving the speakers, plus from the microphone to KTVibes reading
# it, through Firefox and PipeWire on one machine: measured with the TV's own output as the microphone (27-29 ms,
# bench/README.md). Converters and headphones add a few milliseconds more, which /recordings lets the singer nudge.
LATENCY = .028
SETTINGS = ("mic", "mic_level", "mic_effect", "mic_bass", "mic_mid", "mic_treble", "mic_compress", "mic_deess", "music", "vocal")
MOVES = ("play", "pause", "seek", "restart", "key", "speed")  # controls after which the song may sound elsewhere

def median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2

def clock(reads):
    """When the voice's first sample was sung, and samples per second, from (time read, samples so far) pairs.
    A read can only be late, never early, so the earliest one sets the start; the slope follows the device's clock."""
    if len(reads) < 2 or reads[-1][0] - reads[0][0] < 1:
        return (reads[0][0] - reads[0][1] / RATE if reads else 0.0), float(RATE)
    times, counts = [t for t, _ in reads], [n for _, n in reads]
    mean_t, mean_n = sum(times) / len(times), sum(counts) / len(counts)
    slope = sum((t - mean_t) * (n - mean_n) for t, n in reads) / sum((t - mean_t) ** 2 for t in times)
    slope = slope if abs(slope / RATE - 1) < .01 else RATE  # a stall in the readings, not the clock
    return min(t - n / slope for t, n in reads), slope

def timeline(samples, marks, start, speed, latency=LATENCY):
    """Segments {"voice", "song", "rate", "key"}: from `voice` seconds into the recording, the singer heard the song
    from `song` seconds on, at `rate` (0 while it was stopped), until the next segment.

    samples: (time, position heard, rate, key) as the TV reported them; marks: (time, action) of controls that moved
    the song; start and speed: clock() of the voice."""
    seconds = lambda t: (t + latency - start) * speed / RATE  # a time as seconds into the recording
    groups = []
    for t, heard, rate, key in sorted(samples):
        last = groups[-1] if groups else None
        if (last and (rate, key) == (last["rate"], last["key"]) and t - last["last"] < 1.5
                and abs(heard - last["heard"] - rate * (t - last["last"])) < .1):
            last["points"].append((t, heard))
            last["last"], last["heard"] = t, heard
        else:
            groups.append({"rate": rate, "key": key, "last": t, "heard": heard, "points": [(t, heard)]})
    segments, previous = [], None
    for g in groups:
        first = g["points"][0][0]
        # Where the song was at `first`, from all of the group's reports: each alone is a little rough.
        at = median(h - g["rate"] * (t - first) for t, h in g["points"])
        floor = previous["last"] if previous else -math.inf
        moved = [m for m, _ in marks if floor < m <= first]
        begin = max(moved) if moved else max(first - REPORT, floor)
        if not previous:
            begin = max(begin, first - at / g["rate"])  # not before the song's own beginning
        if previous and begin - previous["last"] > 1.5:  # stopped in between: silence until it went on
            stopped = [m for m, a in marks if a == "pause" and previous["last"] < m < begin]
            segments.append({"voice": seconds(min(stopped) if stopped else previous["last"] + REPORT), "song": None, "rate": 0, "key": previous["key"]})
        segments.append({"voice": seconds(begin), "song": at - g["rate"] * (first - begin), "rate": g["rate"], "key": g["key"]})
        previous = g
    if previous:
        segments.append({"voice": seconds(previous["last"] + REPORT), "song": None, "rate": 0, "key": previous["key"]})
    return [{**s, "voice": round(s["voice"], 4), "song": None if s["song"] is None else round(s["song"], 4)} for s in segments]

def singing(raw: Path) -> float:
    """Seconds in which someone made a sound well above the room's own noise."""
    import numpy as np
    voice = np.fromfile(raw, "<f4")
    frame = RATE // 20
    if len(voice) < frame:
        return 0.0
    level = 10 * np.log10((voice[:len(voice) // frame * frame].reshape(-1, frame) ** 2).mean(1) + 1e-12)
    floor = np.percentile(level, 10)
    # Well above the room's noise, or loud enough to be a voice whatever the room.
    return float((level > max(-55, min(floor + 15, -40))).sum() / 20)

class Take:
    """One recording in progress: the voice going to disk, and every report of where the song was."""
    def __init__(self, state, folder: Path):
        self.id = uuid.uuid4().hex
        self.song = {k: state.current[k] for k in ("id", "artist", "title")}
        self.stage = state.current["key"]  # this song's turn on stage; a new turn is a new take
        self.singer = state.singer
        self.settings = {k: getattr(state, k) for k in SETTINGS}
        self.gain = state.current.get("gain") or 1
        self.at = time.time()
        self.folder = folder / self.id
        self.samples, self.marks, self.reads = [], [], []
        self.process = self.task = None

    async def start(self, source: str):
        self.folder.mkdir(parents=True)
        self.process = await asyncio.create_subprocess_exec(
            "parec", "--format=float32le", f"--rate={RATE}", "--channels=1", "--latency-msec=20", "--client-name=KTVibes recording",
            *([f"--device={source}"] if source else []), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        self.task = asyncio.create_task(self.save_voice())

    async def save_voice(self):
        count = 0
        with open(self.folder / "voice.f32", "wb") as out:
            while chunk := await self.process.stdout.read(RATE // 25 * 4):
                now = time.time()
                out.write(chunk)
                count += len(chunk) // 4
                if len(self.reads) < 2 or now - self.reads[-1][0] > .5:
                    self.reads.append((now, count))
                else:
                    self.reads[-1] = min(self.reads[-1], (now, count), key=lambda r: r[0] - r[1] / RATE)  # keep the least late

    def note(self, action, message, state):
        now = time.time()
        if action == "progress":
            numbers = [message.get(k) for k in ("heard", "rate", "at")]
            if not all(isinstance(n, (int, float)) and math.isfinite(n) for n in numbers):
                return
            heard, rate, at = numbers
            # The TV's own clock is more exact than when the report arrived, unless it is another machine's clock.
            when = at / 1000 if abs(at / 1000 - now) < 1 else now
            self.samples.append((when, float(heard), round(float(rate), 3), state.key))
        elif action in MOVES:
            self.marks.append((now, action))

    async def stop(self):
        if self.process and self.process.returncode is None:
            self.process.terminate()
            await self.process.wait()
        if self.task:
            with suppress(Exception):
                await self.task

    def summary(self):
        start, speed = clock(self.reads)
        segments = timeline(self.samples, self.marks, start, speed)
        # Drop what came before the song began, but for a second of breath.
        trim = max(0.0, segments[0]["voice"] - 1) if segments else 0.0
        return {"id": self.id, "song": self.song, "singer": self.singer, "at": self.at, "settings": self.settings, "gain": self.gain,
                "trim": round(trim, 4), "timeline": [{**s, "voice": round(s["voice"] - trim, 4)} for s in segments],
                "latency": LATENCY, "nudge": 0.0}

class Recorder:
    """Keeps a take going while the song on stage is sung, and the finished takes waiting for an answer."""
    def __init__(self, cache: Path):
        self.root = cache / "performances"
        self.waiting = self.root / "unsaved"
        self.take = None
        self.pending = {}  # id -> summary, with "until"

    def saved(self) -> list[dict]:
        found = []
        for meta in self.root.glob("*/take.json"):
            with suppress(OSError, ValueError):
                found.append(json.loads(meta.read_text(encoding="utf-8")))
        return sorted(found, key=lambda t: -t["at"])

    def brief(self):
        return [{"id": t["id"], "artist": t["song"]["artist"], "title": t["song"]["title"], "singer": t["singer"],
                 "seconds": t["seconds"], "until": t["until"]} for t in self.pending.values()]

    async def finish(self, state):
        take, self.take = self.take, None
        state.on_control, state.recording = None, False
        await take.stop()
        raw = take.folder / "voice.f32"
        seconds = await asyncio.to_thread(singing, raw) if raw.exists() else 0
        summary = take.summary()
        if seconds < SINGING or not summary["timeline"]:
            await asyncio.to_thread(shutil.rmtree, take.folder, True)
            return
        summary.update(seconds=round(seconds), until=time.time() + PENDING, length=round(raw.stat().st_size / 4 / RATE, 2))
        (take.folder / "take.json").write_text(json.dumps(summary), encoding="utf-8")
        self.pending[take.id] = summary
        state.takes = self.brief()

    def expire(self, state):
        for gone in [i for i, t in self.pending.items() if t["until"] < time.time()]:
            self.forget(gone, state)

    def forget(self, take_id, state):
        if take_id in self.pending:
            del self.pending[take_id]
            shutil.rmtree(self.waiting / take_id, ignore_errors=True)
            state.takes = self.brief()
            return True
        folder = self.root / take_id
        if take_id != "unsaved" and (folder / "take.json").exists():
            shutil.rmtree(folder, ignore_errors=True)
            return True
        return False

    async def keep(self, take_id, state) -> dict:
        """Save a waiting take: its voice as Opus beside take.json."""
        summary = self.pending.pop(take_id)
        state.takes = self.brief()
        source, folder = self.waiting / take_id, self.root / take_id
        folder.mkdir(parents=True, exist_ok=True)
        trim = summary["trim"]
        await asyncio.to_thread(subprocess.run, ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "1",
                                                "-ss", str(trim), "-i", str(source / "voice.f32"), "-c:a", "libopus", "-b:a", "128k",
                                                str(folder / "voice.opus")], check=True)
        kept = {k: v for k, v in summary.items() if k != "until"}
        kept["length"] = round(kept["length"] - trim, 2)
        (folder / "take.json").write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        await asyncio.to_thread(shutil.rmtree, source, True)
        return kept

    def nudge(self, take_id, seconds):
        meta = self.root / take_id / "take.json"
        data = json.loads(meta.read_text(encoding="utf-8"))
        data["nudge"] = round(max(-.5, min(.5, seconds)), 3)
        meta.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    def wanted(self, state):
        """The turn on stage to record, if any: a ready song with the PipeWire microphone on and a TV playing it."""
        from .voice import PRESETS
        on = state.current and state.current.get("status") == "ready" and state.mic in PRESETS
        return state.current["key"] if on and state.mic_engine == "native" and state.player is not None else None

    async def run(self, state):
        shutil.rmtree(self.waiting, ignore_errors=True)  # takes nobody answered before a restart
        try:
            while True:
                state.record_wake.clear()
                wanted = self.wanted(state)
                if self.take and self.take.stage != wanted:
                    await self.finish(state)
                    await state.broadcast(persist=False)
                    continue
                if wanted and not self.take:
                    self.take = Take(state, self.waiting)
                    await self.take.start(state.mic_input)
                    state.on_control = lambda action, message: self.take and self.take.note(action, message, state)
                    state.recording = True
                    await state.broadcast(persist=False)  # the TV reports its position more often while recording
                    continue
                before = len(self.pending)
                self.expire(state)
                if len(self.pending) != before:
                    await state.broadcast(persist=False)
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(state.record_wake.wait(), 30)
        finally:
            if self.take:
                await self.take.stop()
