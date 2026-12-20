# MiniEQ

A system-wide 10-band equalizer + transparent loudness booster + stereo concert-hall reverb for Linux (PipeWire / PulseAudio), in a small always-on-top window.

## Install (one command)

```bash
curl -fsSL https://raw.githubusercontent.com/skipthispart/minieq/main/install.sh | bash
```

The installer downloads the latest version from GitHub, installs the missing Python/audio dependencies when needed, copies MiniEQ to `~/.local/share/minieq`, creates the `minieq` launcher in `~/.local/bin`, and adds a desktop shortcut. After installation, open MiniEQ from your application menu.

## Uninstall (one command)

```bash
curl -fsSL https://raw.githubusercontent.com/skipthispart/minieq/main/uninstall.sh | bash
```

The uninstaller stops MiniEQ if it is running, restores audio routing, removes the installed files, the launcher, and the desktop shortcut. It works even if MiniEQ was never installed and does not touch any source checkout.

## How "doubling the volume" actually works

The digital ceiling is `0 dBFS`. If we simply multiply the gain by 2 (`+6 dB`), peaks on loud mastered tracks hit the ceiling and the limiter gives back that 6 dB; the result is about `+5 dB` on RMS, which does not sound "twice as loud".

Mainstream streaming apps use a **loudness maximizer** instead of plain gain for 200%. MiniEQ does the same without any waveshaping, saturation or clipping:

1. **Clean gain:** the volume control itself gives up to `+6 dB` at 200%, and the booster adds another `+4 dB`, so the total at 200% is exactly **`+10 dB`** (2× perceived loudness).
2. **Level detection (slow RMS, 400 ms):** on quiet tracks with headroom, the same clean `+10 dB` is applied and the limiter never engages. On hot full-scale masters where the limiter would eat part of the gain, up to `+8 dB` of extra drive is fed into the limiter input so density and loudness rise as much as cleanly possible.
3. **Lookahead limiter** (1 ms, forward minimum window + 0.5 ms moving average): keeps peaks below `-0.2 dBFS` with a smooth gain envelope; the waveform is not altered.
4. **No tanh or clipping:** a steady sine output has THD around `-117 dB` (0.0001%) — effectively zero harmonic distortion.

Measurement on a sample master (peak `-0.5 dBFS`, RMS `-12.6 dBFS`): at 200%, LUFS rises by **`+8.3 dB`** (RMS from `-12.6` to `-4.2`), the peak lands exactly at `-0.2 dBFS` with zero clipped samples. On the same track at a quieter level (peak `-17.3 dBFS`) it gives exactly **`+10.0 dB`** without engaging the limiter. So typical content becomes exactly 2× louder, and a very compressed master rises to the cleanest achievable limit with no quality loss.

At intermediate volumes (on a loud master): 125% ≈ `+2.9 dB`, 150% ≈ `+5.1 dB`, 175% ≈ `+6.7 dB`, 200% ≈ `+8.3 dB`. On quiet tracks at 200% it is exactly `+10.0 dB`.

`VOL=100%` is still bit-perfect with no processing at all.

## User interface

| Control | Function |
| --- | --- |
| `VOL` 0..200 | 100% = unchanged, 200% = 2× perceived loudness (clean loudness maximizer) |
| `2x` button | Jump straight to 200% |
| 10 vertical sliders 0..100 | 50 = 0 dB, range -12..+12 dB |
| Right-click any band | Reset that band to 0 dB |
| `bypass` | Fully untouched passthrough |
| `layers` | Enable approximate layer separation (Center/Side) |
| `VOX` / `DRM` / `BASS` / `INST` | Independent gain per layer, 0..200% (100% = unchanged) |
| `concert hall` | Enable the stereo concert-hall reverb (off by default) |
| `HALL` slider 0..100 | Reverb amount (default 35%; right-click resets to 35%) |
| `on top` | Always on top |
| `route` | Re-route all currently playing apps to the EQ |
| `Ctrl+Q` | Quit and automatically restore audio routing |

The `bit-perfect (no DSP)` status means no processing is applied and samples pass through bit-for-bit.

## Layers (approximate separation, no model)

Tick `layers` (or just move any layer slider; separation turns on automatically on the first real change). The mix is split into four layers, each with its own gain slider:

| Layer | Source |
| --- | --- |
| `VOX` | Stereo center + mid/air band, sustained part |
| `DRM` | Stereo center, transient part (transient / spectral flux) |
| `BASS` | Stereo center, below 160 Hz |
| `INST` | Stereo sides (Side) + diffuse center part |

* Every slider is 0..200%; 100% = unchanged, 0 = remove that layer.
* Right-click any slider = reset to 100%; `reset` button = all layers back to 100%.
* The masks are built so their sum at 100% is 1, so the "all 100%" state reconstructs the mix transparently.
* Examples: `VOX=0` ≈ karaoke, `DRM=0` ≈ remove hits, `BASS+` ≈ boost bass, `INST=0` ≈ mono center.

**Important limitation:** this separation is approximate and DSP-based, not an AI model. The boundaries are not perfect (for example, a vocal spread wide in stereo cannot be fully isolated, and tonal drums may partly remain in VOX). For true stems (Vocals / Drums / Bass / Other), use an offline model such as Demucs on the file.

## Concert hall

Tick `concert hall` to add an algorithmic stereo concert-hall reverb (parallel damped comb filters followed by series allpass diffusers, about 2.4 s decay). The dry signal is left untouched and the wet tail starts after the shortest reflection (~30 ms), so the effect adds **no extra pipeline latency** and the dry impulse stays aligned. Different delay lengths for the left and right networks give a wide, decorrelated hall tail even from a centered mono source.

* The `HALL` slider controls the wet amount from 0 to 100%; default is 35%. Moving the slider automatically turns the effect on, and right-click resets it to 35%.
* The effect is off by default, so `VOL=100%` with flat EQ stays bit-perfect.
* When combined with EQ, layers or boost, the lookahead limiter sits after the reverb and keeps peaks under the ceiling.

## Notes

* The audio chain talks to the sound server directly via `libpulse-simple` with small, bounded buffers (no 64 KB pipes or default 4 MB buffers). The measured latency added by MiniEQ itself is about 25–30 ms (10 ms block + small round-trip buffer), and enabling `layers` adds another ~30 ms for the STFT (about 55–65 ms in total). Enabling `concert hall` adds no extra delay. If the system stalls briefly, the buffers fill by at most a few tens of milliseconds and stale audio is dropped instead of accumulating seconds of delay, so latency does not grow over time.
* For maximum loudness, set the system output volume to 100%.
* All processing is float32; a band at 0 dB is completely out of the circuit.
* Requirements: Linux with PipeWire or PulseAudio (`pactl`), Python 3, and `numpy`, `scipy`, `tkinter`. The install command installs missing system packages automatically.

---

<div align="center"><sub>Made with ❤ for Linux — skipthispart</sub></div>
