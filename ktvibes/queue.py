"""All state mutations run on the event loop; queue entries have unique identities."""
import asyncio
import json
import math
from pathlib import Path
import re
import time
import uuid
from . import songbook
from .lyrics import GUIDE_SLOTS, cantonese

DISPLAY = {"video_mode": ("show", "blur", "hide"), "lyric_mode": ("two", "scroll", "off"), "theme": ("default", "classic"),
           "mic": ("off", "natural", "room", "hall", "echo", "stage"), "mic_monitor": ("app", "direct"),
           "mic_deess": ("on", "off")}
def following(options, current):
    """The option after `current`, wrapping round: what a "cycle" control switches to."""
    return options[(options.index(current) + 1) % len(options)]

MIC_RANGES = {"mic_level": (0, 1.5), "mic_effect": (0, 1), "mic_compress": (0, 1), "mic_bass": (-12, 12), "mic_mid": (-12, 12), "mic_treble": (-12, 12)}
MIC_SAVED = (*MIC_RANGES, "mic_monitor", "mic_deess", "mic_input")  # kept across restarts; the microphone itself starts off

GUIDES = ("off", *GUIDE_SLOTS)
REACTIONS = ("👏", "🔥", "🎉", "❤️")  # cheers a remote can float up on the TV
HISTORY = 200  # remembered plays, for the remote's "Recent" list
QUEUE_LIMIT = 100  # songs waiting at once
UNDO_SECONDS = 15  # how long a removal can be taken back
SAVE_EVERY = 10  # seconds between queue.json writes for position reports alone
BREATHER = 4  # seconds between one song ending and the next starting
SCORE_HOLD = 5  # Classic: the score shows this long when a song is sung to the end, before the 예약곡 board
ROOM_MINUTES = 30  # a Classic room starts with this much singing time
KEYS_KEPT = 2000  # songs whose keys are remembered; the least recently changed go first
SINGER_NAME = 30  # characters, as in the voice lab

def number(value) -> float:
    """Control values arrive as JSON; reject text and NaN/inf before clamping."""
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Expected a finite number")
    return result


class State:
    def __init__(self):
        self.current = None
        self.upcoming = []
        self.clients = {}
        self.player = None
        self.playing = True
        self.offset = 0.0
        self.vocal = 0.1
        self.music = 1.0  # instrumental (backing track) volume
        self.guide = "latin"  # one of GUIDES, shown above the lyrics
        self.lyric_scale = 1.5
        self.video_mode = "show"  # show | blur | hide: blur suits lyric videos, whose own lyrics clash
        self.lyric_mode = "two"  # two (classic two-line KTV) | scroll | off
        self.theme = "default"  # default | classic (Korean noraebang look, with a room timer)
        self.room_ends = None  # unix time a Classic room's singing time runs out
        self.speed = 1.0  # playback tempo, 0.5-1.5; pitch is kept
        self.key = 0  # pitch shift in semitones, -6..+6
        self.singer = ""  # who sings the song on stage: a voice lab name, or "" for nobody in particular
        self.keys = {}  # video id -> {singer, casefolded: the key they last chose for it}; 0 is not stored
        self.mic = "off"  # microphone effect preset; the microphone is closed when "off"
        self.mic_level = 0.8  # voice volume at the speakers, 0-1.5
        self.mic_effect = 0.5  # how much reverb and echo, 0-1
        self.mic_monitor = "direct"  # app | direct: direct plays only the effects, as a late copy of your own voice is hard to sing over
        self.mic_bass, self.mic_mid, self.mic_treble = 3.0, 0.0, -2.0  # voice equaliser, dB
        self.mic_compress = 0.5  # 0 off; 0.5 compresses a voice singing at about -25 dBFS by 3 dB (see voice.controls)
        self.mic_deess = "on"  # softens loud "s" sounds
        self.mic_input = ""  # PipeWire source name; empty for the system default
        self.mic_engine = "browser"  # browser (static/mic.js on the TV) | native (voice.py)
        self.mic_error = ""
        self.voice_wake = asyncio.Event()  # something voice.py may care about changed
        self.record_wake = asyncio.Event()  # the same, for perform.py
        self.recording = False  # a take is being recorded: the TV reports its position more often
        self.takes = []  # finished takes waiting for someone to save them (perform.Recorder.brief)
        self.on_control = None  # perform.py listens to the controls while recording
        self.progress_sent = 0.0  # last broadcast prompted by a position report
        self.seek_id = 0
        self.position = 0.0
        self.transition_until = 0.0
        self.wake = asyncio.Event()
        self.revision = 0
        self.broadcast_lock = asyncio.Lock()
        self.path = None  # queue.json; set by restore() so the queue survives restarts
        self.played = {}  # video id -> unix time the song last went on stage
        self.audio = False  # the TV has enabled sound, so playback can actually start
        self.undo = None  # the last removal, for the remote's Undo toast
        self.saved_at = 0.0
        self.build = ""  # fingerprint of the web app files; open pages reload when it changes
        self.lyrics_sent = {}  # TV socket -> key of the song whose lyrics it already has

    def guides(self):
        """Guide modes with something to show for the current song (all of them when idle)."""
        units = [u for line in (self.current or {}).get("lyrics", []) for u in line.get("units") or []]
        if not self.current:
            return list(GUIDES)
        return ["off"] + [mode for mode, slot in GUIDE_SLOTS.items() if any(len(u) > slot and u[slot] for u in units)]

    def time_up(self):
        return self.room_ends is not None and time.time() >= self.room_ends

    def snapshot(self, lyrics=True):
        """Lyrics are large and only the TV draws them, so broadcasts leave them out (see broadcast)."""
        brief = lambda item: item if lyrics or item is None else {k: v for k, v in item.items() if k != "lyrics"}
        return {"current": brief(self.current), "upcoming": [brief(i) for i in self.upcoming], "playing": self.playing,
                "offset": self.offset, "vocal": self.vocal, "music": self.music, "guide": self.guide, "guides": self.guides(), "lyric_scale": self.lyric_scale, "video_mode": self.video_mode, "lyric_mode": self.lyric_mode, "theme": self.theme, "room_ends": self.room_ends, "time_up": self.time_up(), "speed": self.speed, "key": self.key,
                "singer": self.singer, "key_saved": bool(self.key) and self.saved_key() == self.key,
                "recording": self.recording, "takes": self.takes,
                "mic": self.mic, "mic_level": self.mic_level, "mic_effect": self.mic_effect, "mic_monitor": self.mic_monitor,
                "mic_bass": self.mic_bass, "mic_mid": self.mic_mid, "mic_treble": self.mic_treble, "mic_compress": self.mic_compress, "mic_deess": self.mic_deess, "mic_input": self.mic_input, "mic_engine": self.mic_engine, "mic_error": self.mic_error, "seek_id": self.seek_id, "position": self.position,
                "transition_until": self.transition_until, "server_time": time.time(),
                "player_connected": self.player is not None, "player_audio": self.player is not None and self.audio,
                "revision": self.revision, "build": self.build}

    def restore(self, path: Path, seed=lambda: {}):
        """Reload the saved queue; songs are prepared again (fast from cache) and the current one resumes."""
        self.path = path
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        # Before play history existed, fall back to whatever seed() knows (e.g. cache timestamps).
        self.played = saved["played"] if isinstance(saved.get("played"), dict) else seed()
        self.theme = saved.get("theme") if saved.get("theme") in DISPLAY["theme"] else "default"
        self.room_ends = float(saved["room_ends"]) if self.theme == "classic" and isinstance(saved.get("room_ends"), (int, float)) else None
        if isinstance(saved.get("keys"), dict):
            self.keys = {song: {who: int(max(-6, min(6, k))) for who, k in keys.items() if isinstance(k, int)}
                         for song, keys in saved["keys"].items() if isinstance(keys, dict)}
        if isinstance(saved.get("singer"), str):
            self.singer = saved["singer"][:SINGER_NAME]
        for name, value in (saved.get("mic") or {}).items():
            if name in MIC_SAVED and isinstance(value, type(getattr(self, name))):
                setattr(self, name, value)
        entries = saved.get("upcoming", [])
        if saved.get("current"):
            entries = [saved["current"], *entries]
        for entry in entries:
            item = self.entry(entry["id"], entry["artist"], entry["title"])
            if isinstance(entry.get("singer"), str) and entry["singer"]:
                item["singer"] = entry["singer"][:SINGER_NAME]
            if entry is saved.get("current"):
                item["resume"] = float(entry.get("position") or 0)
            self.upcoming.append(item)
        self.wake.set()

    def save(self):
        if self.path is None:
            return
        brief = lambda i: {"id": i["id"], "artist": i["artist"], "title": i["title"], **({"singer": i["singer"]} if i.get("singer") else {})}
        data = {"current": self.current and {**brief(self.current), "position": self.position},
                "upcoming": [brief(i) for i in self.upcoming if i["status"] != "error"], "played": self.played,
                "theme": self.theme, "room_ends": self.room_ends, "singer": self.singer, "keys": self.keys,
                "mic": {name: getattr(self, name) for name in MIC_SAVED}}
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)

    async def broadcast(self, persist=True):
        self.voice_wake.set()
        self.record_wake.set()
        async with self.broadcast_lock:
            self.revision += 1
            if persist:
                try:
                    self.save()
                    self.saved_at = time.monotonic()
                except OSError:
                    pass  # a full disk should not stop the party
            message = {"type": "state", **self.snapshot(lyrics=False)}
            key = self.current and self.current["key"]
            async def deliver(ws):
                # A TV gets the current song's lyrics once per song (and again after reconnecting).
                out = message
                if key and self.clients.get(ws) == "tv" and self.lyrics_sent.get(ws) != key:
                    out = {**message, "current": {**message["current"], "lyrics": self.current["lyrics"]}}
                if await self.send(ws, out):
                    self.lyrics_sent[ws] = key
            await asyncio.gather(*(deliver(ws) for ws in list(self.clients)))

    async def send(self, ws, message):
        """Send to one client; a socket that can't take it within 2 s is dropped."""
        try:
            await asyncio.wait_for(ws.send_json(message), timeout=2)
            return True
        except Exception:
            self.disconnect(ws)
            return False

    def disconnect(self, ws):
        self.clients.pop(ws, None)
        self.lyrics_sent.pop(ws, None)
        if self.player is ws:
            self.player = None
            self.audio = False

    def advance(self, scored=False):
        self.current = None
        self.position = 0
        self.offset = 0
        # Tempo suits one singer and one song, so each song starts as recorded, and in the key its
        # singer chose for it last time (promote).
        self.speed = 1.0
        self.key = 0
        # A short breather between songs shows who's up next; a song on an empty stage starts at once.
        self.transition_until = time.time() + BREATHER + (SCORE_HOLD if scored and self.theme == "classic" else 0)
        self.promote()

    def promote(self):
        if self.time_up():
            return  # the song on stage finishes; the next waits for more time
        if self.current is None:
            candidate = next((item for item in self.upcoming if item["status"] != "error"), None)
            if candidate and candidate["status"] == "ready":
                self.upcoming.remove(candidate)
                self.current = candidate
                if candidate.get("singer"):  # queued from a phone that knows who will sing it
                    self.singer = candidate["singer"]
                self.key = self.saved_key() or 0
                self.position = candidate.pop("resume", 0)
                self.played[candidate["id"]] = time.time()
                if len(self.played) > HISTORY:
                    self.played = dict(sorted(self.played.items(), key=lambda p: p[1])[-HISTORY:])
                self.offset = candidate.get("offset", 0)
                # Cantopop reads in jyutping, Mandarin in pinyin: follow the song when on either.
                # A guide the new song has nothing for (kana on a Korean song) goes back to romanization;
                # a song with no guides at all (no lyrics) leaves the room's choice alone.
                modes = self.guides()
                if self.guide in ("latin", "jyutping") or len(modes) > 1 and self.guide not in modes:
                    self.guide = "jyutping" if cantonese(candidate.get("lyrics") or []) and "jyutping" in modes else "latin"

    @staticmethod
    def entry(video_id, artist, title):
        return {"key": uuid.uuid4().hex, "id": video_id, "artist": artist, "title": title,
                "status": "queued", "lyrics": [], "duration": 0, "error": None}

    def saved_key(self):
        """The key the singer on stage last chose for the song on stage, or None."""
        return self.current and self.keys.get(self.current["id"], {}).get(self.singer.casefold())

    def remember_key(self):
        """Keep the key for this song and singer: the next time they sing it, it starts there."""
        if not self.current:
            return
        song = self.keys.pop(self.current["id"], {})  # popped and put back: the most recently changed go last
        song[self.singer.casefold()] = self.key
        song = {who: key for who, key in song.items() if key}
        if song:
            self.keys[self.current["id"]] = song
        while len(self.keys) > KEYS_KEPT:
            self.keys.pop(next(iter(self.keys)))

    def forget_singer(self, name):
        """A singer removed from the voice lab takes their keys along."""
        for song in list(self.keys):
            self.keys[song].pop(name.casefold(), None)
            if not self.keys[song]:
                del self.keys[song]

    def remember_offset(self):
        """Keep the lyric timing nudge in the song's meta.json, so it applies next time too."""
        if self.path is None or not self.current:
            return
        self.current["offset"] = self.offset
        meta_path = self.path.parent / self.current["id"] / "meta.json"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["lyric_offset"] = self.offset
            temporary = meta_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(meta_path)
        except (OSError, ValueError):
            pass

    def take_back(self):
        """Put the last removed song back where it was, while the removal is still recent."""
        undo, self.undo = self.undo, None
        if not undo or time.time() > undo["until"]:
            raise ValueError("Nothing to undo")
        if self.queued(undo["item"]["id"]):
            raise ValueError("That song is already in the queue")
        self.upcoming.insert(min(undo["index"], len(self.upcoming)), undo["item"])

    def waiting(self, video_id):
        """The queued entry for this song, unless it failed."""
        return next((i for i in self.upcoming if i["id"] == video_id and i["status"] != "error"), None)

    def queued(self, video_id):
        on_stage = self.current and self.current["id"] == video_id and self.current["status"] != "error"
        return bool(on_stage or self.waiting(video_id))

    async def add(self, video_id, artist, title, front=False, **details):
        """Queue a song at the end, or at the front to sing it next. `details` (a songbook number) go out with it."""
        if self.queued(video_id):
            raise ValueError("That song is already in the queue")
        if len(self.upcoming) >= QUEUE_LIMIT:
            raise ValueError("Queue is full")
        item = {**self.entry(video_id, artist, title), **details}
        self.upcoming.insert(0 if front else len(self.upcoming), item)
        self.wake.set()
        await self.broadcast()
        return item

    async def add_next(self, video_id, artist, title, **details):
        """우선예약: sing a song next. One already waiting moves to the front rather than being queued twice;
        the song on stage is refused, as add() refuses it."""
        waiting = self.waiting(video_id)
        if waiting is None:
            return await self.add(video_id, artist, title, front=True, **details)
        waiting.update(details)
        self.upcoming.remove(waiting)
        self.upcoming.insert(0, waiting)
        self.promote()  # a ready song moved ahead of one still downloading can start on an empty stage
        await self.broadcast()
        return waiting

    async def control(self, message, sender=None):
        action = message.get("action")
        if action in ("ended", "progress"):
            if sender is not self.player or not self.current or message.get("key") != self.current["key"]:
                return
        if self.on_control:
            self.on_control(action, message)
        if action == "react":
            # A cheer goes straight to the TV and changes nothing, so there is nothing to save or broadcast.
            if message.get("value") not in REACTIONS:
                raise ValueError("Unknown reaction")
            if self.player is not None:
                await self.send(self.player, {"type": "react", "value": message["value"]})
            return
        if action == "dial":
            # Keypad digits go straight to the TV to show and read out; nothing changes.
            digits = message.get("digits")
            if not isinstance(digits, str) or not re.fullmatch(r"\d{0,5}", digits):
                raise ValueError("Expected up to 5 digits")
            if self.player is not None:
                await self.send(self.player, {"type": "dial", "digits": digits})
            return
        if action == "reserve":
            wanted = int(number(message.get("number")))
            found = self.path and songbook.find(self.path.parent, wanted)
            if not found:
                raise ValueError(f"No song {wanted}")
            video_id, meta = found
            await (self.add_next if message.get("next") else self.add)(video_id, meta["artist"], meta["title"], number=wanted)
            if self.player is not None:
                await self.send(self.player, {"type": "reserved", "number": wanted})
            return
        if action == "play":
            self.playing = True
        elif action == "pause":
            self.playing = False
        elif action == "skip" or action == "ended":
            self.advance(scored=action == "ended")
        elif action == "undo":
            self.take_back()
        elif action == "audio":
            if sender is not self.player:
                return
            self.audio = message.get("value") is True
        elif action == "offset":
            self.offset = max(-30, min(30, self.offset + number(message.get("delta", 0))))
            self.remember_offset()
        elif action == "seek":
            if not self.current:
                raise ValueError("Nothing is playing")
            self.position = max(0, min(number(message["position"]), self.current["duration"]))
            self.seek_id += 1
        elif action == "restart":
            if not self.current:
                raise ValueError("Nothing is playing")
            self.position, self.playing = 0.0, True
            self.seek_id += 1
        elif action == "lyric_scale":
            self.lyric_scale = max(0.6, min(2.5, number(message["value"])))
        elif action in DISPLAY:
            options = DISPLAY[action]
            value = message.get("value")
            if value == "cycle":
                value = following(options, getattr(self, action))
            if value not in options:
                raise ValueError(f"Unknown {action.replace('_', ' ')}")
            if action == "lyric_mode" and self.theme == "classic":
                value = "two"  # Classic always shows two lines (a TV restoring its own setting must not fail)
            setattr(self, action, value)
            if action == "mic":
                self.mic_error = ""
            if action == "theme":
                if value == "classic":
                    self.lyric_mode = "two"
                # Switching to Classic opens a room; leaving it ends the room.
                self.room_ends = (self.room_ends or time.time() + ROOM_MINUTES * 60) if value == "classic" else None
        elif action == "add_time":
            if self.theme != "classic":
                raise ValueError("Room time is part of the Classic theme")
            minutes = int(number(message.get("minutes")))
            if not 1 <= minutes <= 120:
                raise ValueError("Add between 1 and 120 minutes")
            self.room_ends = max(time.time(), self.room_ends or 0) + minutes * 60
        elif action == "speed":
            self.speed = round(max(0.5, min(1.5, number(message["value"]))), 2)
        elif action == "key":
            self.key = int(max(-6, min(6, round(number(message["value"])))))
            self.remember_key()
        elif action == "singer":
            name = message.get("value")
            if not isinstance(name, str) or len(name) > SINGER_NAME:
                raise ValueError("Unknown singer")
            self.singer = " ".join(name.split())
            if self.current and self.saved_key() is not None:
                self.key = self.saved_key()  # their key for this song; with none saved, the key stays as it is
        elif action == "guide":
            modes = self.guides()
            if message.get("value") == "cycle":
                # From a mode this song lacks, jump to its first visible guide rather than "off".
                self.guide = following(modes, self.guide) if self.guide in modes else modes[min(1, len(modes) - 1)]
            elif message.get("value") in GUIDES:
                self.guide = message["value"]
            else:
                raise ValueError("Unknown guide")
        elif action == "music":
            self.music = max(0, min(1, number(message["value"])))
        elif action == "vocal":
            self.vocal = max(0, min(1, number(message["value"])))
        elif action in MIC_RANGES:
            low, high = MIC_RANGES[action]
            setattr(self, action, float(max(low, min(high, number(message["value"])))))
        elif action == "mic_input":
            # It ends up in PipeWire's configuration, so accept only what a device name can contain.
            if not isinstance(message.get("value"), str) or not re.fullmatch(r"[\w.:+-]{0,250}", message["value"]):
                raise ValueError("Unknown microphone")
            self.mic_input, self.mic_error = message["value"], ""
        elif action == "remove":
            index = next((n for n, i in enumerate(self.upcoming) if i["key"] == message.get("key")), None)
            if index is not None:
                self.undo = {"item": self.upcoming.pop(index), "index": index, "until": time.time() + UNDO_SECONDS}
        elif action == "retry":
            item = next((i for i in self.upcoming if i["key"] == message.get("key") and i["status"] == "error"), None)
            if item is None:
                return
            if self.queued(item["id"]):
                raise ValueError("That song is already in the queue")
            item.update(status="queued", error=None, step=None, progress=None)
        elif action == "reorder":
            keys = message.get("keys", [])
            if len(keys) != len(self.upcoming) or set(keys) != {i["key"] for i in self.upcoming}:
                raise ValueError("Queue changed; try reordering again")
            items = {i["key"]: i for i in self.upcoming}
            self.upcoming = [items[k] for k in keys]
        elif action == "progress":
            self.position = max(0, min(number(message["position"]), self.current["duration"]))
        else:
            raise ValueError("Unknown control")
        if action == "progress":
            # While recording they come four times a second; the others need them no more than every two.
            if time.monotonic() - self.progress_sent < 2:
                return
            self.progress_sent = time.monotonic()
        self.promote()
        self.wake.set()
        # Position reports arrive every two seconds; saving them occasionally is enough to resume after a restart.
        await self.broadcast(persist=action != "progress" or time.monotonic() - self.saved_at >= SAVE_EVERY)
