"""Benchmark of the voice's compressor, de-esser and limiter (ktvibes/dynamics.c) against the chain before them.

    python bench/dynamics.py [--json] [take.wav ...]

Runs the compiled plugins block by block, as PipeWire does, with the settings voice.py gives PipeWire. The old
chain had no dynamics at all, so its numbers are those of the input. Synthetic signals make it reproducible;
recordings of real singing (mono, 48 kHz) can be added as arguments.
"""
import json
from pathlib import Path
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ktvibes import dynamics, voice  # noqa: E402
from ktvibes.queue import State  # noqa: E402

RATE = 48000
FRAME = RATE // 100  # 10 ms

def settings():
    """Each plugin's controls, exactly as voice.config writes them for a fresh room."""
    graph = json.loads(voice.config(State(), Path("room.wav"), Path("plugin.so")))["context.modules"][-1]["args"]["filter.graph"]
    return {n["label"]: n["control"] for n in graph["nodes"] if n["type"] == "ladspa"}

def db(x):
    return 20 * np.log10(np.maximum(x, 1e-9))

def frames(x):
    n = len(x) // FRAME * FRAME
    return x[:n].reshape(-1, FRAME)

def level(x):
    return db(np.sqrt((frames(x) ** 2).mean(1)))

def bands(x):
    """Per 10 ms: power above 5 kHz, below 3 kHz and in all, in dB."""
    spectrum = np.abs(np.fft.rfft(frames(x) * np.hanning(FRAME), axis=1)) ** 2
    freq = np.fft.rfftfreq(FRAME, 1 / RATE)
    power = lambda mask: 10 * np.log10(spectrum[:, mask].sum(1) + 1e-20)
    return power(freq >= 5000), power(freq < 3000), power(freq >= 0)

def vowel(seconds, f0=150.0, rms=0.05, seed=1):
    """A buzzy voice: harmonics falling 6 dB an octave, a little vibrato and breath."""
    t = np.arange(int(seconds * RATE)) / RATE
    phase = 2 * np.pi * np.cumsum(f0 * (1 + .01 * np.sin(2 * np.pi * 5.5 * t))) / RATE
    x = sum(np.sin(k * phase) / k for k in range(1, int(9000 / f0)))
    x += .01 * np.random.default_rng(seed).standard_normal(len(t))
    return (x * rms / np.sqrt((x ** 2).mean())).astype("float32")

def hiss(seconds, rms=0.05, seed=2):
    """An "s": noise from about 4 to 12 kHz."""
    noise = np.random.default_rng(seed).standard_normal(int(seconds * RATE))
    spectrum = np.fft.rfft(noise)
    freq = np.fft.rfftfreq(len(noise), 1 / RATE)
    spectrum *= np.exp(-0.5 * (np.log2(np.maximum(freq, 1) / 7000) / .6) ** 2)
    x = np.fft.irfft(spectrum, len(noise))
    return (x * rms / np.sqrt((x ** 2).mean())).astype("float32")

def fade(x, ms=10):
    ramp = np.minimum(1, np.minimum(np.arange(len(x)), np.arange(len(x))[::-1]) / (ms * RATE / 1000))
    return (x * ramp).astype("float32")

class Chain:
    """Compressor, then de-esser; the limiter runs on stereo after them (in the app, after reverb and echo)."""
    def __init__(self, library, **override):
        given = settings()
        make = lambda label: dynamics.Plugin(library, label, {**given[label], **override.get(label, {})})
        self.compressor, self.deesser, self.limiter = make("compressor"), make("deesser"), make("limiter")

    def __call__(self, mono):
        voice_out = self.deesser(self.compressor(mono))
        left, right = self.limiter(voice_out, voice_out)
        return left

def phrases(chain):
    """Soft and loud phrases a singer might alternate: how far apart they end up, and how much comes off the loud."""
    soft, loud = vowel(1.5, rms=10 ** (-38 / 20), seed=3), vowel(1.5, 196, rms=10 ** (-22 / 20), seed=4)
    x = np.concatenate([fade(soft), fade(loud), fade(soft), fade(loud)])
    y = chain(x)
    a, b = level(x), level(y)
    middle = lambda k: slice(int((k * 1.5 + .5) * 100), int((k * 1.5 + 1.4) * 100))  # skip each phrase's edges
    loud_in, loud_out = np.median(np.r_[a[middle(1)], a[middle(3)]]), np.median(np.r_[b[middle(1)], b[middle(3)]])
    soft_in, soft_out = np.median(np.r_[a[middle(0)], a[middle(2)]]), np.median(np.r_[b[middle(0)], b[middle(2)]])
    makeup = settings()["compressor"]["Makeup"]  # gain reduction is counted before it, as compressors show it
    return {"loud_cut": float(loud_in - loud_out + makeup), "gap_in": float(loud_in - soft_in), "gap_out": float(loud_out - soft_out)}

def sibilance(library):
    """Vowel, "s", vowel through the de-esser: how much comes off the "s" above 5 kHz, and how much the vowels change."""
    parts = [vowel(.4, rms=.03), hiss(.15, rms=.03), vowel(.4, 220, rms=.03, seed=5)]
    x = np.concatenate([fade(p) for p in parts])
    y = dynamics.Plugin(library, "deesser", settings()["deesser"])(x)
    (hi, lo, _), (hi2, lo2, _) = bands(x), bands(y)
    s = slice(42, 53)  # inside the "s"
    vowels = np.r_[2:38, 70:93]  # away from the "s", after the release
    return {"s_cut": float(np.median(hi[s] - hi2[s])), "vowel_highs": float(np.abs(hi[vowels] - hi2[vowels]).max()),
            "vowel_lows": float(np.abs(lo[vowels] - lo2[vowels]).max())}

def peaks(library):
    """A shout 6 dB over full scale into the limiter: the highest sample that comes out."""
    x = fade(vowel(1, 330, rms=1.0))
    x *= 2 / np.abs(x).max()
    left, right = dynamics.Plugin(library, "limiter", settings()["limiter"])(x, -x * .7)
    return {"peak_in": float(db(np.abs(x).max())), "peak_out": float(db(max(np.abs(left).max(), np.abs(right).max())))}

def latency(library):
    """Samples from an impulse in to its peak out, for each plugin (0 is none)."""
    impulse = np.zeros(4800, "float32")
    impulse[1000] = .5
    out = {}
    for label, control in settings().items():
        plugin = dynamics.Plugin(library, label, control)
        y = plugin(impulse, impulse)[0] if label == "limiter" else plugin(impulse)
        out[label] = int(np.argmax(np.abs(y))) - 1000
    return out

def cpu(library, seconds=20):
    """Share of one core for all three, measured in big blocks so Python's own overhead stays out of it."""
    x = vowel(seconds, rms=.1)
    chain = Chain(library)
    start = time.perf_counter()
    for at in range(0, len(x), 8192):
        piece = x[at:at + 8192]
        out = chain.deesser(chain.compressor(piece, block=8192), block=8192)
        chain.limiter(out, out, block=8192)
    return {"cpu_percent": 100 * (time.perf_counter() - start) / seconds}

def take(library, path):
    """A real recording: reduction on loud passages, spread of levels, and the "s" sounds."""
    import soundfile as sf
    x, rate = sf.read(path, dtype="float32", always_2d=True)
    assert rate == RATE, "recordings must be 48 kHz"
    x = x[:, 0]
    y = Chain(library)(x)
    makeup = settings()["compressor"]["Makeup"]
    a, b = level(x), level(y) - makeup
    voiced = a > a.max() - 30
    loud = voiced & (a > np.percentile(a[voiced], 75))
    (hi, lo, al), (hi2, lo2, _) = bands(x), bands(y * 10 ** (-makeup / 20))
    s = voiced & (hi - al > -3)
    return {"file": Path(path).name, "loud_cut_median": float(np.median(a[loud] - b[loud])), "loud_cut_p90": float(np.percentile(a[loud] - b[loud], 90)),
            "spread_in": float(np.percentile(a[voiced], 95) - np.percentile(a[voiced], 20)),
            "spread_out": float(np.percentile(b[voiced], 95) - np.percentile(b[voiced], 20)),
            "s_cut": float(np.median(hi[s] - hi2[s])) if s.any() else None,
            "peak_in": float(db(np.abs(x).max())), "peak_out": float(db(np.abs(y).max())), "makeup": makeup}

def main(argv):
    as_json = "--json" in argv
    takes = [a for a in argv if a != "--json"]
    with tempfile.TemporaryDirectory() as folder:
        library = dynamics.build(folder)
        if library is None:
            sys.exit("needs a C compiler (cc, gcc or clang)")
        results = {"settings": settings(), "phrases": phrases(Chain(library)), "sibilance": sibilance(library),
                   "peaks": peaks(library), "latency": latency(library), **cpu(library),
                   "takes": [take(library, t) for t in takes]}
    if as_json:
        print(json.dumps(results, indent=1))
        return
    p, s, k = results["phrases"], results["sibilance"], results["peaks"]
    print("                                         before   after")
    print(f"gain reduction on loud phrases (dB)      {0:6.1f}  {p['loud_cut']:6.1f}")
    print(f"gap between loud and soft phrases (dB)   {p['gap_in']:6.1f}  {p['gap_out']:6.1f}")
    print(f"'s' above 5 kHz (dB)                     {0:6.1f}  {-s['s_cut']:6.1f}")
    print(f"vowels: largest change, highs/lows (dB)  {0:6.1f}  {s['vowel_highs']:5.2f}/{s['vowel_lows']:.2f}")
    print(f"highest sample of a shout (dBFS)         {k['peak_in']:6.1f}  {k['peak_out']:6.1f}")
    print(f"latency (samples)                        {0:6d}  {max(results['latency'].values()):6d}")
    print(f"CPU, one core (%)                        {0:6.2f}  {results['cpu_percent']:6.2f}")
    for t in results["takes"]:
        print(f"\n{t['file']}: gain reduction on loud passages {t['loud_cut_median']:.1f} dB (90th pct {t['loud_cut_p90']:.1f}), "
              f"loud-soft spread {t['spread_in']:.1f} -> {t['spread_out']:.1f} dB, 's' above 5 kHz -{t['s_cut'] or 0:.1f} dB, "
              f"peak {t['peak_in']:.1f} -> {t['peak_out']:.1f} dBFS (after +{t['makeup']:.1f} dB makeup)")

if __name__ == "__main__":
    main(sys.argv[1:])
