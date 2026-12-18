# Key change

`static/key.js` shifts a song's key with [Signalsmith Stretch](https://github.com/Signalsmith-Audio/signalsmith-stretch)
1.3.2 (MIT, `static/vendor/`, the unmodified `SignalsmithStretch.mjs` from npm). `static/pitch.js`, the granular
shifter used before, remains as the fallback when WASM can't load.

Measured with `node bench/key.mjs` over ±1, ±2, ±4 and ±6 semitones, on sines from 98 to 440 Hz:

| | Granular | Stretch |
|---|---|---|
| Loudness swing on a steady tone, worst | 11.5 dB | 0.8 dB |
| Pitch error, worst | 65 cents | 3.7 cents |
| Level just before a drum hit (original: -10.0) | -0.2 dB | -9.2 dB |
| Length error of a 1 s note | 25 ms | under 5 ms |
| Delay | 30 ms, only when shifted | 140 ms, always |
| CPU, one core | 0.3 % | 3.8 % |

**Settings.** 140 ms blocks every 10 ms. The library's default (120/30) strays up to 25 cents on low notes; denser
blocks fix that for a little more CPU. `splitComputation` adds delay and isn't needed: the slowest blocks take under
1 ms of the 2.67 available.

**Delay.** The original key passes through untouched but equally late, so changing key never jumps. Lyrics and video
subtract the same `latency` (`heard()` in `tv.js`). Pausing lets the last 140 ms play out. The microphone is not involved.

**Limits.** Drums shift with the rest, because only vocals and accompaniment are stored. Formants move with the key,
which is audible on the guide vocal at ±4 and beyond. On loud masters, shifted peaks can exceed full scale by under
1 dB and clip. Changing between two keys mid-note dips about 2 dB for a moment.

**Listen for yourself.** `/static/ab.html` plays 20 seconds of any song through both, in step and equally loud,
without saying which is which. `/tv?key-engine=granular` runs the whole stage on the old one.

# Voice dynamics

`ktvibes/dynamics.c` holds three small LADSPA plugins, written for KTVibes (MIT), that PipeWire's filter-chain runs
in the microphone chain: high-pass, equaliser, **compressor, de-esser**, level, reverb and echo, **limiter**.
`voice.py` compiles the file with the system's C compiler the first time the microphone opens (well under a
second); without a compiler the chain runs as before, without them. None of them looks ahead, so none adds delay.

Measured with `python bench/dynamics.py`, using the settings `voice.py` gives PipeWire. The chain before had no
dynamics, so its column is the input:

| | Before | After |
|---|---|---|
| Gain reduction on loud phrases (-22 dBFS RMS) | 0 dB | 5.5 dB |
| Gap between loud and soft phrases | 16.0 dB | 10.5 dB |
| An "s", above 5 kHz | 0 dB | -4.3 dB |
| Vowels, largest change (highs / below 3 kHz) | 0 dB | 0.27 / 0.00 dB |
| Highest sample of a shout 6 dB over full scale | +6.0 dBFS | -1.0 dBFS |
| Delay | 0 samples | 0 samples |
| CPU, one core | | 0.2 % |

On two takes sung into a Scarlett 2i2 with a Samson C01 (`python bench/dynamics.py take.wav ...`), loud passages
lose 2.6 to 3.2 dB (90th percentile 3.9 to 4.6) and "s" sounds 4.0 to 4.3 dB above 5 kHz.

In PipeWire itself, the old and new chains ran side by side on the same input: clicks came out of both on the same
sample, a shout left the old one at +5.6 dBFS and the new one under -1 dBFS, neither logged an xrun, and the new one
took 17 µs of each 2.7 ms cycle against 9 µs. Its output matched this benchmark's bit for bit.

**Compressor.** RMS over 10 ms, soft knee 6 dB, ratio 3:1, attack 5 ms, release 100 ms. The remote's "Even out
volume" sets the threshold: -12 dBFS minus 36 dB times the setting, so the default 50 % is -30 dBFS, with makeup of
3 dB times the setting (1.5 dB). -20 dBFS barely touched the takes above, whose loud phrases sit about -25 dBFS
RMS; a hotter preamp needs less. 0 % sets the ratio to 1:1, which is off, without a gap in the sound.

**De-esser.** It listens around 7 kHz and, while that band comes within 8 dB of the whole voice (vowels stay 12 to
30 dB below it; an "s" comes within 1 or 2), lowers a high shelf at 6 kHz by up to 6 dB, attack 2 ms, release 60 ms.
Comparing the band with the voice, not with a fixed level, makes it work at any preamp gain. At 0 dB the shelf is
transparent.

**Limiter.** Both channels share one gain that drops instantly to keep every sample under -1 dBFS and recovers over
50 ms. It acts only on peaks that would otherwise clip.

**Limits.** Without lookahead, the limiter bends the wave of the very sample it catches, and it caps samples, not
the true peak between them. Detection runs on the equalised voice, so a big treble boost makes the de-esser act a
little more. The browser microphone (other systems than Linux) has none of this. The threshold suits this
microphone and preamp; on a hotter setup, lower "Even out volume".

**Listen for yourself.** With a microphone effect on, open the remote's Sound settings and sing a phrase that goes
from soft to loud with some "s" in it. Move "Even out volume" between 0 % and 50 % and switch "Soften s sounds" off and
on: both change while you sing, without a gap. With 0 % and Off, the voice is as it was before this change, except for
the limiter, which never acts below -1 dBFS.

# Recordings

`ktvibes/perform.py` records the singer while a song is on stage with the PipeWire microphone on: the voice as the
microphone gave it, before any effect, read with `parec` beside the live chain (which keeps its 128-sample cycle: a
second reader adds nothing to it). When the song ends the remote offers to save the take; unanswered, it waits in
`/recordings` for 15 minutes, then goes. A take with less than 15 seconds of voice is dropped at once.

**Keeping it in step.** The voice is recorded by the server and the song is played by Firefox, so the take keeps both
clocks: when each chunk of voice arrived, and, four times a second while recording, where the TV says the song is
(`heard()`, in its own `performance` time). Runs of reports at one speed and key become segments; a pause, seek, key
or speed change starts a new one at the control that caused it. `/recordings` renders the music under each segment
through the same key change (`key.js`, offline) and plays the dry voice over it with the singer's equaliser,
compressor and reverb (`createVoice` in `mic.js`).

Measured with the TV's own output as the "microphone" (a virtual sink's monitor), on a click track whose clicks fall
on whole seconds, so each recorded click shows how far the timeline is off:

| Stretch of the take | Error |
|---|---|
| Normal speed, original key or ±2/−3, after a seek | -2.6 to +1.4 ms (spread under 0.5 ms) |
| After pause and play | about +13 ms |
| Speed 1.25 or 1.5 | -4 to -1 ms |
| Speed 0.75 | about -12 ms |
| Speed 0.5 | about +27 ms |

That needed two constants: 28 ms from a reported position to the sound reaching the recording (`perform.LATENCY`),
and 26 ms more whenever Firefox plays the media off normal speed, which it time-stretches itself (`STRETCHED` in
`tv.js`; this also brings the lyrics and video closer at those speeds). The page rendered 110 s of music for
playback in 4.3 s.

**Limits.** The loopback has no converters or headphones; those add a few milliseconds the page's "Sincronización"
buttons can take away (±10 ms steps, saved with the take). The de-esser is not applied on playback. If the song is
deleted from the library, its recordings play the voice alone. Recording needs the PipeWire microphone (Linux).
