"""Sung pitch: a live reading of the microphone, the range a song asks for, and the key that suits a singer."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import numpy as np

RATE = 16000
WINDOW = 1536  # 96 ms: several periods of the lowest voices
HOP = 640  # 40 ms
STEP = HOP / RATE
CLEAR = .88  # how periodic a frame must be to count as a sung note
HELD = .4  # seconds on a note before it counts as reached

def track(frames):
    """(midi, clarity) of each row of samples, by the McLeod pitch method. midi is NaN without a pitch."""
    frames = np.atleast_2d(np.asarray(frames, "float64"))
    frames = frames - frames.mean(1, keepdims=True)
    n = frames.shape[1]
    low, high = RATE // 1100, RATE // 60
    spectrum = np.fft.rfft(frames, 2 * n)
    correlation = np.fft.irfft(np.abs(spectrum) ** 2)[:, :high + 2]
    power = np.cumsum(np.pad(frames ** 2, ((0, 0), (1, 0))), 1)
    lags = np.arange(high + 2)
    energy = power[:, n - lags] + power[:, [n]] - power[:, lags]
    score = 2 * correlation / np.maximum(energy, 1e-9)
    middle = score[:, low:high + 1]
    peaks = np.where((middle > score[:, low - 1:high]) & (middle >= score[:, low + 1:high + 2]), middle, 0)
    best = peaks.max(1)
    at = np.argmax(peaks >= .9 * np.maximum(best, 1e-9)[:, None], 1) + low  # the first strong peak, not its multiples
    rows = np.arange(len(frames))
    a, b, c = score[rows, at - 1], score[rows, at], score[rows, at + 1]
    curve = a - 2 * b + c
    lag = at + np.where(np.abs(curve) > 1e-9, .5 * (a - c) / np.where(np.abs(curve) > 1e-9, curve, 1), 0)
    midi = 69 + 12 * np.log2(RATE / np.clip(lag, 1, None) / 440)  # silent rows have no real lag
    loud = np.sqrt((frames ** 2).mean(1)) > .003
    return np.where((best > 0) & loud, midi, np.nan), np.where(loud, np.clip(best, 0, 1), 0)

class Reach:
    """The lowest and highest notes a singer has held, ignoring stray octave errors and squeaks."""
    def __init__(self):
        self.held = {}

    def add(self, midi, clarity):
        if clarity >= CLEAR and midi == midi:
            note = round(midi)
            self.held[note] = self.held.get(note, 0) + STEP

    def range(self):
        notes = sorted(n for n, seconds in self.held.items() if seconds >= HELD - 1e-9)
        if not notes:
            return None
        # A voice slides between notes, so a reading far from all the others is a detection error.
        groups = [[notes[0]]]
        for note in notes[1:]:
            groups[-1].append(note) if note - groups[-1][-1] <= 5 else groups.append([note])
        most = max(groups, key=lambda g: sum(self.held[n] for n in g))
        return most[0], most[-1]

def comfort(low, high):
    """The part of a range that is easy to sing for a whole song: its extremes tire the voice."""
    margin = max(0, min(1, (high - low - 7) / 12))
    return low + round(2 * margin), high - round(5 * margin)

def analyse(vocals: Path) -> dict:
    """Share of the singing on each note of a separated vocal track."""
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(vocals), "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
                         check=True, capture_output=True).stdout
    samples = np.frombuffer(raw, "<f4")
    notes = []
    if len(samples) >= WINDOW:
        frames = np.lib.stride_tricks.sliding_window_view(samples, WINDOW)[::HOP]
        floor = .1 * np.percentile(np.sqrt((frames ** 2).mean(1)), 95)  # quieter is what separation left behind
        for start in range(0, len(frames), 1000):
            part = frames[start:start + 1000]
            midi, clarity = track(part)
            notes.append(np.round(midi[(clarity >= CLEAR) & (np.sqrt((part ** 2).mean(1)) > floor)]))
    notes = np.concatenate(notes) if notes else np.array([])
    values, counts = np.unique(notes[~np.isnan(notes)].astype(int), return_counts=True)
    total = int(counts.sum())
    return {"version": 1, "seconds": round(total * STEP, 1), "notes": {str(int(v)): round(int(c) / total, 5) for v, c in zip(values, counts)}}

def song(folder: Path) -> dict:
    """analyse(), remembered beside the song."""
    saved = folder / "range.json"
    try:
        data = json.loads(saved.read_text(encoding="utf-8"))
        if data.get("version") == 1:
            return data
    except (OSError, ValueError):
        pass
    vocals = next((p for p in (folder / "vocals.opus", folder / "vocals.flac", folder / "vocals.wav") if p.is_file()), None)
    if vocals is None:
        raise FileNotFoundError("No separated vocals")
    data = analyse(vocals)
    temporary = saved.with_suffix(".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.replace(saved)
    return data

def span(notes: dict):
    """Lowest and highest note that matter: the outer 3% is ornament and detection error."""
    ordered, total, low, high = sorted((int(n), share) for n, share in notes.items()), 0, None, None
    for note, share in ordered:
        total += share
        if low is None and total >= .03:
            low = note
        if high is None and total >= .97 - 1e-6:
            high = note
    return low, high

def suggest(notes: dict, low: int, high: int) -> dict:
    """The key change (-6..6) that keeps most of a song inside a singer's range, singing it as recorded or an octave away."""
    easy_low, easy_high = comfort(low, high)
    def strain(shift):
        total = 0
        for note, share in notes.items():
            sung = int(note) + shift
            total += share * (max(0, easy_low - sung, sung - easy_high) + 3 * max(0, low - sung, sung - high))
        return total
    options = [(strain(key + octave) + .1 * abs(key) + (.8 if octave else 0), abs(key), key, octave)
               for key in range(-6, 7) for octave in (0, -12, 12)]
    _, _, key, octave = min(options)
    inside = lambda shift: sum(share for note, share in notes.items() if easy_low <= int(note) + shift <= easy_high)
    return {"key": key, "octave": octave // 12, "fit": round(inside(key + octave), 2),
            "fit_original": round(inside(0), 2)}

def can_listen() -> bool:
    return shutil.which("parec") is not None

async def listen(source: str):
    """Yield (midi, clarity) every 40 ms from a microphone. The sound is measured and dropped, never stored."""
    command = ["parec", "--format=float32le", f"--rate={RATE}", "--channels=1", "--latency-msec=30", "--client-name=KTVibes voice lab"]
    process = await asyncio.create_subprocess_exec(*command, *([f"--device={source}"] if source else []), stdout=asyncio.subprocess.PIPE,
                                                   stderr=asyncio.subprocess.DEVNULL)
    window = np.zeros(WINDOW, "float32")
    try:
        while True:
            window = np.concatenate([window[HOP:], np.frombuffer(await process.stdout.readexactly(HOP * 4), "<f4")])
            midi, clarity = track(window)
            yield float(midi[0]), float(clarity[0])
    except asyncio.IncompleteReadError:
        raise RuntimeError("The microphone stopped") from None
    finally:
        if process.returncode is None:
            process.terminate()
            await process.wait()
