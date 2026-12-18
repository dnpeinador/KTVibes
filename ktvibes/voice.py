"""Live microphone effects through PipeWire (Linux): a few milliseconds, where a browser takes about 90.
Elsewhere the TV page does it instead (static/mic.js). Nothing is recorded.

The chain: high-pass, equaliser, compressor, de-esser, level, reverb and echo, limiter. The three dynamics
processors are KTVibes' own (dynamics.c), and look nothing ahead, so they add no latency."""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from . import dynamics

RATE = 48000
QUANTUM = 128  # samples per audio cycle: 2.7 ms
PRESETS = {  # reverb seconds and level; echo seconds, feedback and level (as in static/mic.js)
    "natural": (.5, .25, .1, 0, 0), "room": (1.1, .7, .1, 0, 0), "hall": (2.8, .9, .12, .1, .15),
    "echo": (.9, .3, .28, .38, .75), "stage": (1.8, .6, .19, .25, .45)}
NODE = "ktvibes_mic"

def available() -> bool:
    return sys.platform == "linux" and all(map(shutil.which, ("pipewire", "pw-cli", "pactl")))

def impulse(preset, path: Path):
    """Reverb and echo as one stereo impulse response, so the graph needs no feedback loop."""
    import numpy as np
    import soundfile as sf
    decay, reverb, gap, feedback, echo = PRESETS[preset]
    random = np.random.default_rng(7)
    out = np.zeros((int(RATE * 4), 2), "float32")
    count = int(RATE * decay)
    fade = np.arange(count) / count
    for channel in range(2):
        noise, smooth, tail = random.standard_normal(count), 0.0, np.zeros(count)
        for i, keep in enumerate(.75 - .55 * fade):  # darkens as it fades, like a real room
            smooth += (noise[i] - smooth) * keep
            tail[i] = smooth
        tail *= 10 ** (-3 * fade)
        out[:count, channel] = reverb * tail / np.sqrt((tail ** 2).sum())
    damp = np.exp(-np.arange(64) * 2 * np.pi * 3200 / RATE)
    tap, at = damp / damp.sum(), int(RATE * gap)
    level = echo
    while level > .001 and at + 400 < len(out):
        out[at:at + len(tap)] += level * tap[:, None]
        tap = np.convolve(tap, damp / damp.sum())[:400]  # each repeat is duller
        level, at = level * feedback, at + int(RATE * gap)
    last = np.flatnonzero(np.abs(out).max(1) > 1e-6)[-1] + 1
    sf.write(path, out[:last], RATE, subtype="FLOAT")

def controls(state, plugin=True) -> dict:
    direct = state.mic_monitor == "direct"
    squeeze = state.mic_compress
    return {"vol:Mult": state.mic_level, "bass:Gain": state.mic_bass, "mid:Gain": state.mic_mid, "treble:Gain": state.mic_treble,
            **{f"{side}:Gain {n}": value for side in ("ml", "mr") for n, value in ((1, 0.0 if direct else 1.0), (2, state.mic_effect))},
            # Measured on a Scarlett 2i2 with a condenser: loud phrases at about -25 dBFS (RMS), so the default
            # threshold of -30 takes 3-5 dB off them. Ratio 1 turns the compressor off without a gap in the sound.
            **({"comp:Threshold": -12.0 - 36 * squeeze, "comp:Ratio": 3.0 if squeeze else 1.0, "comp:Makeup": 3.0 * squeeze,
                "deess:Range": 6.0 if state.mic_deess == "on" else 0.0} if plugin else {})}

def config(state, response: Path, plugin: Path | None = None) -> str:
    """A pipewire.conf (JSON is valid SPA-JSON) for one filter-chain; `plugin` is the built dynamics.c, if any.
    Keep the indent: PipeWire 1.6 rejects the module list as "malformed" when it is all on one long line."""
    now = controls(state, plugin is not None)
    node = lambda name, label, control=None, kind="builtin", **extra: {"type": kind, "name": name, "label": label, "control": {
        **(control or {}), **{k.split(":")[1]: v for k, v in now.items() if k.split(":")[0] == name}}, **extra}
    own = lambda name, label, control: node(name, label, control, "ladspa", plugin=str(plugin))
    link = lambda a, b: {"output": a, "input": b}
    nodes = [node("cut", "bq_highpass", {"Freq": 80.0, "Q": .7}), node("bass", "bq_lowshelf", {"Freq": 250.0, "Q": .7}),
             node("mid", "bq_peaking", {"Freq": 1200.0, "Q": .8}), node("treble", "bq_highshelf", {"Freq": 4000.0, "Q": .7}),
             node("vol", "linear", {"Add": 0.0}), node("split", "copy"),
             *(node(f"r{s}", "convolver", config={"filename": str(response), "channel": c}) for c, s in enumerate("lr")),
             *(node(f"m{s}", "mixer") for s in "lr")]
    chain = ["cut", "bass", "mid", "treble", "vol", "split"]
    outputs = ["ml:Out", "mr:Out"]
    if plugin:
        # Compress before the level, so the voice volume doesn't change how hard it squeezes; limit last,
        # after reverb and echo, a little under full scale.
        nodes += [own("comp", "compressor", {"Knee": 6.0, "Attack": 5.0, "Release": 100.0}),
                  own("deess", "deesser", {"Frequency": 6000.0, "Threshold": -8.0, "Attack": 2.0, "Release": 60.0}),
                  own("limit", "limiter", {"Ceiling": -1.0, "Release": 50.0})]
        chain[4:4] = ["comp", "deess"]
        outputs = ["limit:Out L", "limit:Out R"]
    links = [link(f"{a}:Out", f"{b}:In") for a, b in zip(chain, chain[1:])]
    for s in "lr":
        links += [link("split:Out", f"r{s}:In"), link("split:Out", f"m{s}:In 1"), link(f"r{s}:Out", f"m{s}:In 2")]
    if plugin:
        links += [link("ml:Out", "limit:In L"), link("mr:Out", "limit:In R")]
    # Without a target, PipeWire uses the system's default device and follows it when it changes.
    target = lambda name: {"target.object": name} if name else {}
    stream = {"node.latency": f"{QUANTUM}/{RATE}"}
    return json.dumps({
        "context.properties": {"log.level": 1},
        "context.spa-libs": {"audio.convert.*": "audioconvert/libspa-audioconvert", "support.*": "support/libspa-support"},
        "context.modules": [
            {"name": "libpipewire-module-rt", "flags": ["ifexists", "nofail"]}, {"name": "libpipewire-module-protocol-native"},
            {"name": "libpipewire-module-client-node"}, {"name": "libpipewire-module-adapter"},
            {"name": "libpipewire-module-filter-chain", "args": {
                "node.description": "KTVibes microphone",
                "filter.graph": {"nodes": nodes, "links": links, "inputs": ["cut:In"], "outputs": outputs},
                "capture.props": {"node.name": NODE, "audio.position": ["MONO"], **stream, **target(state.mic_input)},
                "playback.props": {"node.name": f"{NODE}_out", "audio.position": ["FL", "FR"], **stream, **target(os.environ.get("KTVIBES_MIC_OUTPUT"))}}}]}, indent=1)

async def microphones() -> list[dict]:
    if not available():
        return []
    process = await asyncio.create_subprocess_exec("pactl", "-f", "json", "list", "sources", stdout=asyncio.subprocess.PIPE,
                                                   stderr=asyncio.subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C.UTF-8"})
    out, _ = await process.communicate()
    try:
        return [{"id": s["name"], "name": s.get("description") or s["name"]} for s in json.loads(out) if not s.get("monitor_source")]
    except ValueError:
        return []

async def adjust(values: dict):
    """Change levels on the running graph, without a gap in the sound."""
    params = json.dumps({"params": [x for pair in values.items() for x in pair]})
    process = await asyncio.create_subprocess_exec("pw-cli", "set-param", NODE, "Props", params,
                                                   stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    await process.wait()

async def stop(process):
    if process and process.returncode is None:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), 2)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()

async def run(state):
    """Keep one filter-chain matching the room's settings while a TV is connected."""
    process, running, sent, watcher = None, None, None, None
    async def watch(child):
        await child.wait()
        state.voice_wake.set()
    with tempfile.TemporaryDirectory(prefix="ktvibes-mic-") as folder:
        plugin = False  # not built yet
        try:
            while True:
                state.voice_wake.clear()
                wanted = (state.mic, state.mic_input) if state.mic in PRESETS and state.player is not None else None
                if process and process.returncode is not None and wanted == running:
                    process = running = None
                    state.mic, state.mic_error = "off", "The microphone stopped. Check that it is plugged in, then turn it on again."
                    await state.broadcast()
                    continue
                if wanted != running:
                    await stop(process)
                    process, running = None, wanted
                    if wanted:
                        response, conf = Path(folder, f"{state.mic}.wav"), Path(folder, "mic.conf")
                        if not response.exists():
                            await asyncio.to_thread(impulse, state.mic, response)
                        if plugin is False:
                            plugin = await asyncio.to_thread(dynamics.build, folder)
                            if plugin is None:
                                print("KTVibes: no C compiler, so the microphone goes without compressor, de-esser and limiter")
                        sent = controls(state, plugin is not None)
                        conf.write_text(config(state, response, plugin), encoding="utf-8")
                        # setpriv: if KTVibes is killed outright, the microphone closes with it.
                        guard = ["setpriv", "--pdeathsig", "TERM"] if shutil.which("setpriv") else []
                        process = await asyncio.create_subprocess_exec(*guard, "pipewire", "-c", str(conf))
                        watcher = asyncio.create_task(watch(process))
                        await asyncio.sleep(.3)  # until its node exists, level changes would be lost
                        continue
                elif process and controls(state, plugin is not None) != sent:
                    sent = controls(state, plugin is not None)
                    await adjust(sent)
                    await asyncio.sleep(.05)
                    continue
                await state.voice_wake.wait()
        finally:
            if watcher:
                watcher.cancel()
            with suppress(ProcessLookupError):
                await stop(process)
