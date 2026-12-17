"""Lyrics for songs LRCLIB doesn't have: a speech model writes down the separated vocals. If any published
version of the song has the same words (a cover will do), its text corrects the mistakes and tells singing from speech."""
import asyncio
import difflib
import importlib.util
import logging
from pathlib import Path
import re
import tempfile
import threading
from . import lyrics

log = logging.getLogger(__name__)
MODEL = "large-v3"
RATE = 16000
_lock = threading.Lock()

def available() -> bool:
    if importlib.util.find_spec("whisper") is None:
        return False
    import torch
    return torch.cuda.is_available()  # minutes per song on a CPU

def plain(text: str) -> str:
    return re.sub(r"[\W_]", "", text).casefold()

def hear(vocals: Path, language: str | None = None, progress=None) -> list[list[list]]:
    """Phrases of [word, start, end] heard in a vocal track."""
    import numpy as np
    import torch
    import whisper
    with _lock:
        audio = whisper.load_audio(str(vocals))
        # 50 ms of loudness: where there is singing at all.
        level = np.sqrt((audio[:len(audio) // 800 * 800].reshape(-1, 800) ** 2).mean(1))
        if not len(level) or level.max() < 1e-3:
            return []
        voiced = level > .12 * np.percentile(level, 95)
        model = whisper.load_model(MODEL, device="cuda", download_root=str(Path(torch.hub.get_dir()) / "whisper"))
        try:
            if progress:
                progress(.2)
            if language is None:
                # An intro says nothing about the language; listen to the busiest half minute.
                busy = np.convolve(voiced, np.ones(min(600, len(voiced))), "valid")
                at = int(busy.argmax()) * 800
                mel = whisper.log_mel_spectrogram(whisper.pad_or_trim(audio[at:]), model.dims.n_mels).to("cuda")
                language = max((found := model.detect_language(mel.half())[1]), key=found.get)
            def listen(start: float, end: float) -> list[list[list]]:
                result = model.transcribe(audio[int(start * RATE):int(end * RATE)], language=language, word_timestamps=True, condition_on_previous_text=False)
                phrases = []
                for segment in result["segments"]:
                    words = [[w["word"], start + float(w["start"]), start + float(w["end"])] for w in segment["words"]]
                    # The model invents text over silence.
                    heard = words and voiced[int(words[0][1] * 20):int(words[-1][2] * 20) + 1]
                    if words and plain(segment["text"]) and segment["avg_logprob"] > -1 and len(heard) and heard.mean() > .25:
                        phrases.append(words)
                return phrases
            length = len(audio) / RATE
            phrases = listen(0, length)
            if progress:
                progress(.7)
            # It also skips stretches, often after speech or a long rest: listen to those again by themselves.
            edges = [0.0, *(t for p in phrases for t in (p[0][1], p[-1][2])), length]
            for start, end in zip(edges[::2], edges[1::2]):
                if end - start > 6 and voiced[int(start * 20):int(end * 20)].mean() > .3:
                    phrases += listen(start, end)
            return sorted(phrases, key=lambda p: p[0][1])
        finally:
            del model
            torch.cuda.empty_cache()

def window(phrase: str, text: str) -> tuple[float, int, int]:
    """How well a phrase matches its best place in the text, and where that is."""
    best = (0.0, 0, 0)
    matcher = difflib.SequenceMatcher(None, "", phrase, autojunk=False)
    size = len(phrase)
    for start in range(0, max(1, len(text) - size + 1)):
        matcher.set_seq1(text[start:start + size])
        if matcher.real_quick_ratio() > best[0] and matcher.quick_ratio() > best[0] and (score := matcher.ratio()) > best[0]:
            best = (score, start, start + size)
    return best

def coverage(phrases: list, published: list[str]) -> float:
    """Share of the published lyrics that was heard."""
    heard, lines = plain("".join(w[0] for p in phrases for w in p)), [plain(l) for l in published]
    total = sum(map(len, lines))
    return sum(len(l) for l in lines if l and window(l, heard)[0] >= .7) / total if total else 0

def correct(phrases: list, published: list[str]) -> list:
    """The published spelling with this recording's times. Phrases it lacks stay as heard; spoken ones (the
    actors in a music video) get a clapperboard so nobody sings them."""
    text, kept = "".join(map(plain, published)), []
    for words in phrases:
        heard = [plain(w[0]) for w in words]
        phrase = "".join(heard)
        score, start, end = window(phrase, text)
        if score < .55:
            kept.append([[f" 🎬{w[0]}", *w[1:]] if score < .45 and not n else list(w) for n, w in enumerate(words)])
            continue
        owner = [n for n, w in enumerate(heard) for _ in w]
        fixed = [w[0] for w in words]
        changes = difflib.SequenceMatcher(None, phrase, text[start:end], autojunk=False).get_opcodes()
        for tag, a, b, c, d in reversed(changes):
            # One misheard letter inside a word; anything bigger may be a real difference between versions.
            if tag == "replace" and b - a == d - c <= 2 and owner[a] == owner[b - 1] and a > 0 and b < len(phrase):
                word, n = fixed[owner[a]], a - owner.index(owner[a])
                at = [i for i, char in enumerate(word) if plain(char)]
                if len(at) == len(heard[owner[a]]):
                    letters = list(word)
                    for k in range(b - a):
                        letters[at[n + k]] = text[start + c + k]
                    fixed[owner[a]] = "".join(letters)
        kept.append([[f, *w[1:]] for f, w in zip(fixed, words)])
    return kept

def split(words: list, longest: int = 40) -> list:
    """A phrase short enough for the TV, cut at its longest breath."""
    if len("".join(w[0] for w in words).strip()) <= longest or len(words) < 4:
        return [words]
    at = max(range(1, len(words)), key=lambda i: (words[i][1] - words[i - 1][2], -abs(i - len(words) / 2)))
    return split(words[:at], longest) + split(words[at:], longest)

def write(phrases: list, exact=frozenset()) -> str:
    """LRC text; phrases in `exact` carry their own word times."""
    stamp = lambda t: f"{int(round(t, 2) // 60):02d}:{round(t, 2) % 60:05.2f}"
    lines = []
    for n, words in enumerate(phrases):
        spaced = any(w[0].startswith(" ") for w in words[1:])
        body = "".join(f"<{stamp(w[1])}>{w[0].strip()}{' ' if spaced else ''}" for w in words) + f"<{stamp(words[-1][2])}>" if n in exact else "".join(w[0] for w in words).strip()
        lines.append(f"[{stamp(words[0][1])}]{body}")
        if n + 1 == len(phrases) or phrases[n + 1][0][1] - words[-1][2] > 4:
            lines.append(f"[{stamp(words[-1][2] + .5)}]")  # clears the screen for a rest
    return "\n".join(lines) + "\n"

def settle(phrases: list, vocals: Path, timed) -> str:
    """LRC whose word timing holds up: where the aligner strays from what was heard, the heard times win."""
    exact = set()
    for _ in range(4):
        raw = write(phrases, exact)
        with tempfile.TemporaryDirectory() as folder:
            lines = [l for l in timed(Path(folder), raw, vocals, lyrics.parse_lrc(raw)) if l["text"]]
        if len(lines) != len(phrases):
            return raw
        spans = []
        for line in lines:
            units = [u for u in line.get("units") or [] if u[0].strip()]
            spans.append((units[0][1], units[-1][2]) if units else (line["t"], line["t"]))
        # The speech model hears a phrase a little before it starts, so one placed earlier still is wrong.
        wrong = {n for n, (start, end) in enumerate(spans) if n not in exact and (
            start < phrases[n][0][1] - .8 or start > phrases[n][0][1] + 2.2 or abs(end - phrases[n][-1][2]) > 1.8
            or n and start < spans[n - 1][1] - .15)}
        if not wrong:
            break
        exact |= wrong
    return write(phrases, exact)

async def published(artist: str, title: str, duration: float, heard) -> tuple[float, dict | None]:
    """The LRCLIB record, of any version of the song, whose words best match what was heard."""
    best, seen, asked = (0.0, None), set(), set()
    queries = [t for t in lyrics.variants(lyrics.clean_title(title)) if len(plain(t)) > 1]
    queries += [f"{artist} {queries[0]}"] if queries else []
    for _ in range(2):
        tracks = []
        for query in queries[:5]:
            if query in asked:
                continue
            asked.add(query)
            try:
                found = await lyrics.search(query, duration)
            except Exception as error:
                log.info("LRCLIB search failed while correcting %s: %s", title, error)
                continue
            for record in found:
                words = [l["text"] for l in lyrics.parse_lrc(record["syncedLyrics"]) if l["text"]]
                key = plain("".join(words))
                if not key or key in seen:
                    continue
                seen.add(key)
                score = await asyncio.to_thread(coverage, heard, words)
                tracks.append((score, record.get("trackName") or ""))
                if score > best[0]:
                    best = (score, record)
        if best[0] >= .9 or not tracks:
            break
        # The same song under its name in another script often leads to more versions.
        queries = [v for _, name in sorted(tracks, reverse=True)[:3] for v in lyrics.variants(lyrics.clean_title(name)) if lyrics.NATIVE.search(v)]
    return best

async def make(vocals: Path, artist: str, title: str, duration: float, timed, hint: str = "", current: str = "", progress=None) -> dict | None:
    """{"raw": LRC, "source": whose published words corrected it, or None}; None when nothing is sung."""
    language = lyrics.wanted_script(artist, title, hint)
    phrases = await asyncio.to_thread(hear, vocals, language, progress)
    if sum(len(p) for p in phrases) < 8:
        return None
    score, record = await published(artist, title, duration, phrases)
    words = [l["text"] for l in lyrics.parse_lrc(record["syncedLyrics"]) if l["text"]] if record else []
    source = record and f"{record.get('artistName')} – {record.get('trackName')}"
    mine = [l["text"] for l in lyrics.parse_lrc(current) if l["text"]]
    if mine and await asyncio.to_thread(coverage, phrases, mine) >= score:
        words, source, score = mine, "the lyrics it had", await asyncio.to_thread(coverage, phrases, mine)
    if score >= .6:
        phrases = await asyncio.to_thread(correct, phrases, words)
    else:
        source = None
    if progress:
        progress(.85)
    phrases = [part for phrase in phrases for part in split(phrase)]
    return {"raw": await asyncio.to_thread(settle, phrases, vocals, timed), "source": source}
