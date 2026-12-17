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
