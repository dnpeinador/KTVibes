"""A starting equaliser for a voice: record one phrase, compare its balance with recorded singers'."""
import asyncio
import io
import numpy as np

RATE = 48000
SECONDS = 8
# The bands that the bass, mid and treble controls move (see voice.py), in Hz.
BANDS = {"bass": (90, 260), "mid": (800, 1800), "treble": (4500, 10000)}
BODY = (260, 4500)  # what the bands are compared with
LIMIT = 6  # dB; past this an equaliser sounds worse than the problem
NORMAL = 2.5  # dB; studio voices differ by more than this among themselves, so it needs no correction

def balance(samples, rate=RATE) -> dict:
    """Level of each band against the body of the voice, in dB, over the parts with singing."""
    size = 4096
    samples = np.asarray(samples, "float64")
    if len(samples) < size:
        return {}
    frames = np.lib.stride_tricks.sliding_window_view(samples, size)[::size // 2]
    loud = np.sqrt((frames ** 2).mean(1))
    frames = frames[loud > .25 * np.percentile(loud, 95)]
    power = (np.abs(np.fft.rfft(frames * np.hanning(size), axis=1)) ** 2).mean(0)
    hz = np.fft.rfftfreq(size, 1 / rate)
    level = lambda low, high: 10 * np.log10(power[(hz >= low) & (hz < high)].sum() + 1e-12)
    return {name: float(level(*band) - level(*BODY)) for name, band in BANDS.items()}

def suggest(samples) -> dict:
    """{"bass", "mid", "treble"} in whole dB. Targets are the usual balance of separated studio vocals; going
    only part of the way keeps the singer's own colour."""
    from . import pitch
    measured = balance(samples)
    slow = np.asarray(samples, "float64")[:len(samples) // 3 * 3].reshape(-1, 3).mean(1)  # 48 to 16 kHz
    frames = np.lib.stride_tricks.sliding_window_view(slow, pitch.WINDOW)[::pitch.HOP]
    midi, clarity = pitch.track(frames)
    sung = midi[clarity >= pitch.CLEAR]
    if len(sung) * pitch.STEP < 1.5:
        raise ValueError("No te escuché cantar. Acercate un poco al micrófono y probá de nuevo.")
    # A high voice has no notes down there: boosting its bass would only add rumble.
    target = {"bass": float(np.interp(np.median(sung), [55, 67], [-4.5, -15])), "mid": -5.5, "treble": -13.0}
    missing = {name: target[name] - measured[name] for name in BANDS}
    return {name: int(round(max(-LIMIT, min(LIMIT, .6 * gap)))) if abs(gap) > NORMAL else 0 for name, gap in missing.items()}

def wav(samples) -> bytes:
    import soundfile as sf
    out = io.BytesIO()
    sf.write(out, samples, RATE, format="WAV", subtype="PCM_16")
    return out.getvalue()

async def record(source: str, seconds=SECONDS):
    """A short take from the microphone, kept in memory only."""
    process = await asyncio.create_subprocess_exec(
        "parec", "--format=float32le", f"--rate={RATE}", "--channels=1", "--client-name=KTVibes voice lab",
        *([f"--device={source}"] if source else []), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        raw = await asyncio.wait_for(process.stdout.readexactly(RATE * seconds * 4), seconds + 5)
    except (asyncio.IncompleteReadError, asyncio.TimeoutError):
        raise ValueError("No pude oír el micrófono. Fijate que esté conectado y elegido en el control.") from None
    finally:
        if process.returncode is None:
            process.terminate()
            await process.wait()
    return np.frombuffer(raw, "<f4")
