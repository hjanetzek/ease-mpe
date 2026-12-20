# EigenD (Eigenharp software), EigenLite and MEC as a base or design model for a Linux touchscreen MPE grid (PySide6)

Sources are mainly the local read-only checkout `/home/jeff/bastel/github/EigenD` (origin github.com/TheTechnobear/EigenD, HEAD `5d606bc`, 2026-11-05 "update to newer clang and handle issues, tidy up some build/docs that were outdated"), plus the GitHub API for EigenLite, MEC and upstream Eigenlabs. Local file paths are relative to that checkout and can be checked with `git show HEAD:<path>`. GitHub links point to the same paths on the fork: https://github.com/TheTechnobear/EigenD/blob/master/<path>

## 1. License, copyright, maintenance, build system, Linux status, dependencies

### Takeaway
EigenD is GPL-3.0 (Eigenlabs Ltd, 2009 onwards) and fits a GPL-3 project. The Eigenharp firmware and the Pico decoder are proprietary blobs, but a touchscreen app doesn't need them. TheTechnobear maintains the fork as a one-person effort; it had a burst of work in Nov 2025 (3.0.0 betas: Python 3.14, JUCE 8.0.10, C++17, SCons 4). The 3.0 betas so far ship only a macOS package. Linux builds exist in the build system, but the docs don't describe 3.0 on Linux as tested. The last Linux binary release was 2.1.7 in 2016.

### Cited Findings
- `COPYING` begins with an "Eigenlabs Licence Notice". Not everything is GPL: "EigenHarp firmware and certain patent associated algorthims are distributed in binary form and may only be used with hardware manufactured by Eigenlabs Ltd". Logos, graphics and documentation are not licensed for redistribution. The full GNU GPL v3 text follows. — [COPYING](https://github.com/TheTechnobear/EigenD/blob/master/COPYING)
- Source headers say "Copyright 2009 Eigenlabs Ltd. … GNU General Public License … either version 3 of the License, or (at your option) any later version" (e.g. `tools/linux_tools.py`). — [tools/linux_tools.py](https://github.com/TheTechnobear/EigenD/blob/master/tools/linux_tools.py)
- `resources/COPYING` covers the firmware (`*.mcs`, `*.ihx`, `alpha1.bin`) and the prebuilt `libpico_decoder_*` shared libraries (x86_64, i386, arm7 .so; arm64 .dylib). They are under the Eigenlabs EULA, "solely in association with Eigenlabs Hardware". — [resources/COPYING](https://github.com/TheTechnobear/EigenD/blob/master/resources/COPYING)
- GitHub reports the license as `NOASSERTION` for both the fork and upstream, because of the mixed notice. EigenLite and MEC are reported as `GPL-3.0`. — GitHub API `repos/{TheTechnobear/EigenD,Eigenlabs/EigenD,TheTechnobear/EigenLite,TheTechnobear/MEC}` (queried 2026-12-20)
- Commits per year (local `git log`): 2011: 466, 2012: 718, 2013: 36, 2014: 74, 2015: 72, 2016: 45, 2017: 9, 2018: 4, 2021: 9, 2022: 2, 2023: 2, 2025: 114, 2026: 7. Top authors: Geert Bevin 889, Jim Chapman 323, Mark Harris 142, TheTechnobear 122. Mark Harris and TheTechnobear appear to be the same person: both sign as "MSH" in code comments, and the first commit names "technobear agents".
- Upstream https://github.com/Eigenlabs/EigenD: last commit 2014-06-12 ("Update README"), last push 2020-04-30. It is effectively dormant. — GitHub API
- 2026 activity on the fork: 2026-02-19 Pico strip fix, 2026-06-17 Pico close code, 2026-06-21 "fix plg_illuminator, py2 issues", 2026-06-29 "linux libusb fix, thanks to amplogik", 2026-07-20 dev doc on embedding Python, 2026-09-28 Alpha mic wiring guide, 2026-11-05 clang update. — local `git log`
- Releases on the fork: `3.0.0-beta-1` (2025-11-13) and `3.0.0-beta-2` (2025-11-17) ship only `EigenD-gpl-3.0.0-beta-*.pkg` (macOS). The last Linux packages came with `community-2.1.7` (2016-12-01: `EigenD-gpl-2.1.7-community-x86_64.deb`, `…-arm.deb`). Earlier releases had Raspberry Pi 2 debs (2.1.1, 2.1.2). — [releases](https://github.com/TheTechnobear/EigenD/releases)
- `releasenotes.md`: "beta 1 for Apple Silicon only - other platforms will be released in future phases". Changes listed: Python 3.14, JUCE 8, C++17, SCons4, VST3 only "due to licensing". The Linux install path is `/usr/local/pi/release-<VERSION>/`, user data goes to `~/.belcanto/<VERSION>/`, and the package is uninstalled with `apt remove pi-eigend`. — [releasenotes.md](https://github.com/TheTechnobear/EigenD/blob/master/releasenotes.md)
- Build system: SCons 4.5.0 is embedded in `tools/packages/SCons4/`, with Make wrappers on top. CMake (`CMakeLists.txt`, `CMakePresets.json`, presets `default`, `verbose`, `quiet`, `stage`, `clean`) only wraps SCons: "Configure the SCons wrapper…", and Roadmap.md says "CMake is a wrapper - actual build system is SCons". — [Roadmap.md](https://github.com/TheTechnobear/EigenD/blob/master/Roadmap.md), [CMakePresets.json](https://github.com/TheTechnobear/EigenD/blob/master/CMakePresets.json)
- Linux toolchain (`tools/linux_tools.py`): hardwires `/usr/bin/python3.14`, `-std=c++17`, `-Werror`, `-O0 -g`, and calls `dpkg --print-architecture` (Debian-centric). 2025 Linux commits: "fix LD_LIBRARY_PATH for linux … - needs testing" (2025-11-11). — local file and `git log -- tools/linux_tools.py`
- There is no `NOTES_LINUX.md`, only `NOTES_MACOS.md` and `NOTES_WINDOWS.md`. The README build section still reads "(this is being updated for 3.0)". — local tree, [README](https://github.com/TheTechnobear/EigenD/blob/master/README)
- Python: 3.14 is required at build and run time (Roadmap.md: "Python: 3.14"). Python 2 has been removed, but some cleanup was still going on in 2026 (commit 2026-06-21 "fix plg_illuminator, py2 issues"). `dev_docs/embed_python.md` (2026-07-20) proposes embedding libpython; it is still at the "Analysis / Proposal" stage. — local files
- JUCE: the `lib_juce/juce` submodule is pinned to commit `3af3ce0` (commit 2025-11-10 "Add JUCE 8.0.10 as git submodule"). `Roadmap.md` still says "JUCE 6.0.8", which is stale. On Linux `lib_juce/AppConfig.h` sets `JUCE_ALSA 1` and `JUCE_JACK 0`. Roadmap.md also notes that `piw` depends on JUCE ("⚠️ tight coupling"). — local `git ls-tree`, AppConfig.h, Roadmap.md
- Other vendored dependencies: FFTW 3.3.10, liblo (`lib_lo`), libsamplerate, SQLite, VST3 SDK, STK (`plg_stk`). The GUIs `app_browser2` and `app_commander` use wxPython. — Roadmap.md
- Community support is at https://polyexpression.com, according to the README. — [README](https://github.com/TheTechnobear/EigenD/blob/master/README)
- Eigenlabs (Devon, UK) released the Alpha in 2009, the Pico in 2010 and the Tau in 2012. — [Wikipedia](https://en.wikipedia.org/wiki/Eigenharp). A user post says Eigenlabs has shut down. — [Elektronauts](https://www.elektronauts.com/t/eigenharp-tau/12506) (unconfirmed forum claim)

### Inferences
- The license fits a GPL-3 project, but reusing code means GPL-3 for the derived app. The binary blobs (firmware, pico decoder) aren't needed for a touchscreen.
- Building EigenD on Linux (Arch or CachyOS) in its 3.0 state would mean chasing Python 3.14 pinning, Debian-isms and an untested Linux path. Using all of EigenD as a runtime base for a touchscreen app is a poor fit.

### Gaps
- I didn't confirm that the 3.0 tree builds on current Linux; the brief said not to build it. No CI or docs claim it does.
- I found no official statement on when Eigenlabs ceased trading.

## 2. Architecture and where the relevant parts live

### Takeaway
EigenD is a runtime of "agents" (plugins, `plg_*`), written as Python front ends over C++ cores. The agents are wired into "rigs" and controlled through Belcanto, a word-based command language. Fast data travels between agents as timestamped, signal-numbered "bundles" (`piw`). The parts relevant to a grid instrument are the keygroup (layout, courses), the scaler (pitch), the scale illuminator (LEDs), `lib_midi` (MIDI/MPE) and `plg_osc` with `lib_lo` (OSC).

### Cited Findings
- Layers listed in Roadmap.md:
  - `picross`: platform abstraction
  - `piembedded`: message queue
  - `lib_alpha2`, `lib_pico`, `lib_micro`: USB drivers for Alpha/Tau, Pico and Micro
  - `pibelcanto`: language lexicon and protocol constants
  - `piagent`: agent hosting, routing and scheduling
  - `piw`: agent-side C++ data flow, wrapped for Python via `piw.pip`
  - `pi`: high-level Python agent utilities
  - `pisession`: SQLite-backed session storage
  - `pigui`: wxPython
  - `app_eigend2`: the `eigend` daemon, "C++ core with Python embedding"
  - `app_workbench` (JUCE GUI), `app_browser2`, `app_commander`, `app_stage`

  — [Roadmap.md](https://github.com/TheTechnobear/EigenD/blob/master/Roadmap.md)
- Agents are Python classes (`agent.Agent`) built from `atom.Atom` nodes. The nodes carry domains, policies and Belcanto verbs, e.g. `add_verb2(...,'set([],~a,role(None,[instance(~self)]),role(to,[ideal([None,note]),singular]))')`. — [plg_simple/scaler_plg.py](https://github.com/TheTechnobear/EigenD/blob/master/plg_simple/scaler_plg.py)
- Serialisation and RPC use Prolog-style terms. — `dev_docs/terms.md`
- The Belcanto lexicon lives in `pibelcanto/lexicon.py`; the status/LED constants in `pibelcanto/state.h`.
- Components relevant to a grid (paths):
  - Key model with physical vs musical coordinates: `piw/piw_keys.h`. "A key has two completely independent positioning schemes, the physical one and the musical one … column and row … course and key"; `makekey_physical(...)`.
  - Keygroup (splits, course layout, per-output key ranges): `plg_simple/keygroup_plg.py` (1293 lines). Holds `courseoffset`, `courselen`, `columnoffset` and `columnlen`, plus outputs with "key column", "key row" and "end relative".
  - Scaler agent: `plg_simple/scaler_plg.py` (Python front end). Core: `piw/piw_scaler.h` (286 lines) and `piw/src/piw_scaler.cpp` (922 lines).
  - Scale manager and user scales file: `plg_simple/scale_manager_plg.py`, `plg_simple/User Scales.txt`.
  - Scale illuminator: `plg_scale_illuminator/scale_illuminator_plg.py`, `plg_scale_illuminator/src/scale_illuminator.cpp`.
  - General illuminator (HTTP API for painting keys by `/column/N/row/M` or `/course/N/key/M`, bitmap strings of `RGO`): `plg_illuminator/illuminator_plg.py`.
  - LED status plumbing: `piw/src/piw_lights.cpp`, `piw_statusledconvertor.cpp`, `piw_statusmixer.cpp`, `piw_lightconvertor.cpp`.
  - MIDI/MPE output: `lib_midi/src/midi_from_belcanto.cpp`, `lib_midi/src/midi_converter.cpp`, `lib_midi/control_mapping.h`, agent `plg_midi/midi_converter_plg.py`.
  - OSC: `plg_osc/src/osc_output.cpp`, `osc_transport.cpp`, protocol notes `plg_osc/OSC`, library `lib_lo`.
  - Third-party grid and surface inputs: `plg_midi_device/ableton_push_plg.py`, `continuum_plg.py`, `keyboard_controller_plg.py`, core `plg_midi_device/src/midi_device.cpp`. Soundplane/T3D: `plg_t3d`. These were added 2014-12-11 by Mark Harris ("release to technobear agents into eigend").
  - Eigenharp hardware agents: `plg_keyboard` (Alpha/Tau), `plg_pkbd` (Pico), `plg_ukbd` (Micro).

### Inferences
- Every relevant algorithm is embedded in the agent/bundle framework (`piw::ufilter`, `data_nb_t`, clock domains), so none of it links standalone. The pieces are small, though, and easy to re-implement.

### Gaps
- I didn't trace how a rig (e.g. a factory setup) wires keyboard → keygroup → scaler → MIDI converter end to end. Setups live in binary/SQLite state.

## 3. The scaler: scales, tunings, tonic and octave, microtonality, course offsets, splits

### Takeaway
The scaler is compact. A scale is a float vector of semitone offsets whose last entry is the period (usually 12). This makes it microtonal and allows non-octave periods. Each course (row or string) has an offset, either in scale steps or in semitones (semitones are encoded as value+10000). Pitch = note_offset + tonic + 12·(octave+1) + period·ntave + interpolate(scale, step). The result is sent as a float note and as Hz. It ports to Python in about 50 lines.

### Cited Findings
- `scale_t` parses a string such as `"[0,2,4,5,7,9,11,12]"` into floats. `interpolate(i)` interpolates linearly between adjacent degrees (useful for fractional positions). — `piw/piw_scaler.h`
- Built-in scales (`piw/src/piw_scaler.cpp:100-107`, the same list as the selector hints in `scaler_plg.py`): major `[0,2,4,5,7,9,11,12]`, chromatic, whole-tone `[0,2,4,6,8,10,12]`, minor `[0,2,3,5,7,8,10,12]`, blues `[0,3,5,6,7,10,12]`, `[0,2,3,6,7,8,11,12]`, minor pentatonic `[0,3,5,7,10,12]` and major pentatonic `[0,2,4,7,9,12]`. The blues, minor-pentatonic and major-pentatonic names are my reading of the intervals; `[0,2,3,6,7,8,11,12]` is left unnamed.
- Pitch formula (`piw/src/piw_scaler.cpp` ~L737-794): `key_offset = course_key_offset + keynum + mode(base)`; `ntave = floor(key_offset/scale_size)`; `note = note_offset + tonic + 12*(roctave+octave+1) + period*ntave + scale.interpolate(offset)`; `hz = 440*2^((note-69)/12)`. Per-key bend, global bend and a modifier are added, and the output goes as `SCALER_SCALENOTE` (float note) and `SCALER_FREQUENCY` (Hz).
- Course layout (`layout_t` in `piw/piw_scaler.h`): each course offset is accumulated. If `adj > 5000`, `adj-10000` is added as semitones (`note += adj`); otherwise it is added as scale steps (`number += adj`). `keygroup_plg.py` writes these through `set_course_semis` (`val+10000`) and `set_course_steps`. Steps give scale-relative isomorphism (each row starts N scale degrees higher); semitones give a fixed chromatic interval per row, such as fourths (5) or fifths (7).
- Parameters on the scaler agent (`scaler_plg.py`): tonic 0-12, base note -20..20 ("mode" offset, i.e. rotating the start degree), octave -1..9 (default 3), relative octave -10..10, key bend range (default 1 semitone) with curves (linear, quadratic, cubic, step), global bend range (default 12), override, "fix/unfix" verbs.
- Microtonal: `plg_simple/User Scales.txt` holds user scales in INI format. The shipped example is `[17-tone equal temperament]` with `intervals=0 0.7059 1.4118 … 12`. `scale_manager_plg.py` reads it from the user resource dir and reloads it when the file's mtime changes.
- Splits/keygroups: `keygroup_plg.py` maps physical key ranges to multiple "keygroup output"s (enable, key column/row, end-relative flags), each with its own scaler parameters through the controller dict (tonic, scale, octave, courseoffset, courselen, columnoffset, columnlen). The scaler controller keeps per-keygroup overrides (`BTONIC`, `BBASE`, `BOCT`, `BSCALE`, `BLAYOUT` bits in `piw_scaler.h`).
- MEC has an equivalent, simpler `Scaler` (tonic, rowOffset, columnOffset, float `ScaleArray`, "consider ROW as a guitar string … columns as a position (like a fret) … fractional"). Its header says "NOT USED YET INTERFACE EXPERIMENT ONLY". — [MEC mec-api/mec_scaler.h](https://github.com/TheTechnobear/MEC/blob/master/mec-api/mec_scaler.h)

### Inferences
- For an Erae-like grid, the model maps cleanly: rows are courses, a per-row offset in scale steps or semitones, tonic, octave, a float-interval scale table with period, and fractional column position feeding pitch glide. Scala `.scl` support would be a small addition (EigenD only has its own INI format).
- Re-implement it in Python rather than linking it; the formula is shown above.

### Gaps
- I didn't check whether EigenD exposes non-linear "fretless" glides between keys beyond `interpolate` and the per-key bend input.

## 4. Per-key LED feedback

### Takeaway
Eigenharp keys have bi-colour LEDs (green, red, orange, off). EigenD expresses key lights as abstract status values (`BCTSTATUS_*`) per musical (course,key) or physical coordinate. The converters map them to colours, and a status mixer merges several light sources (orange = MIXED). In the scale illuminator, red marks the tonic and green marks keys in the reference scale; there is an inverted mode.

### Cited Findings
- `pibelcanto/state.h`: `BCTSTATUS_OFF 0`, `ACTIVE 1`, `INACTIVE 2`, `UNKNOWN 3`, `MIXED 4`, `BLINK 5`, `SELECTOR_ON 6`, `SELECTOR_OFF 7`, `CHOOSE_AVAILABLE 8`, `CHOOSE_USED 9`, `CHOOSE_ACTIVE 10`.
- `piw/src/piw_statusledconvertor.cpp` `status2color`: OFF→off, ACTIVE→green, INACTIVE→red, UNKNOWN, MIXED and BLINK→orange, SELECTOR_ON→green, SELECTOR_OFF→red.
- When several sources light the same key, `piw/src/piw_statusmixer.cpp` combines conflicting statuses into `BCTSTATUS_MIXED` (L102).
- Scale illuminator (`plg_scale_illuminator/src/scale_illuminator.cpp`, `updateLightBuffer` ~L488-600):
  - It walks courses and rows. Note numbers come from the playing scale, playing tonic, base note and accumulated semitone offset per course.
  - The tonic (playing tonic, or the reference tonic when a reference scale is set; option "root" on by default) gets `INACTIVE` (red), or `ACTIVE` in inverted mode.
  - Notes in the reference scale get `ACTIVE` (green), or off in inverted mode, where notes outside it are red.
  - Agent options: scale, tonic, inverted, root.
- The scaler controller also emits a simpler light buffer: every key where `(k+key_offset+mode) % scale_size == 0` (scale root per course) gets status 1 (`piw/src/piw_scaler.cpp` `update_lights`, ~L313-368).
- `devnotes.txt` names a known limitation: "there is no way to get course layout information from the control input, it only has length … we have to assume key nums in a course are consecutive". — `plg_scale_illuminator/src/devnotes.txt`
- Light sources for third-party grids: `midi_device.cpp` maps statuses to Push velocity colours (`colour_map_[CLR_RED]=4`, `CLR_ORANGE=124`, `CLR_GREEN=87`, `CLR_OFF=0`) and sends them as note-on/CC messages. The comment reads "the colours used at the moment, are just about acceptable for ableton push".
- `plg_illuminator` runs a small HTTP server that accepts per-key colour maps (`[[c,r],colour]`) or `RGO` bitmaps, addressed physically (`/column/N/row/M`) or musically (`/course/N/key/M`). — `plg_illuminator/illuminator_plg.py`

### Inferences
- Design model for the touchscreen: per-cell abstract roles (tonic, in-scale, out-of-scale, playing, selected/mode) computed in the scale layer, then a palette mapping, then layering with a mixer. EigenD's three-colour palette is too poor for a touchscreen; borrow the layering idea, not the colours.

### Gaps
- I didn't find where EigenD lights currently sounding notes ("active note" feedback) on the Eigenharp; it may come from talker/arranger agents or not exist for plain playing. That remains unverified.

## 5. Expression: pressure, roll, yaw to MIDI/MPE

### Takeaway
Each Eigenharp key produces pressure, roll and yaw. Pitch comes from the scaler as float note or Hz plus bends. The MIDI converter turns pitch into a note number plus per-channel pitch bend, and maps the expression signals through a user-editable control matrix. Defaults are channel pressure and CC74, set up in factory setups rather than hard-coded. MPE uses channel cycling with a global channel and MPE-a/MPE-b split zones, but follows the pre-standard 2015 draft: it announces MPE with CC127, not the RPN 6 MPE Configuration Message (MCM). There is no MIDI 2.0.

### Cited Findings
- Scaler and keygroup carry `pressure output`, `roll output` and `yaw output` next to `key output`, `scale note output` and `frequency output`. Pressure is bounded 0..1, roll and yaw -1..1. — `plg_simple/scaler_plg.py`, `plg_simple/keygroup_plg.py`
- Channel modes in `lib_midi/src/midi_from_belcanto.cpp` L75-83: `CHANNEL_POLY` (17, or legacy 0): channel cycling min..max; `CHANNEL_MPE` (18): "1 global, 2-max notes"; `CHANNEL_MPEa` (19): "splitA, 1 global"; `CHANNEL_MPEb` (20): "splitB, 16 global, min-15 notes". The agent exposes "midi channel" 0-20 and "minimum/maximum channel" 1-16. — `plg_midi/midi_converter_plg.py`
- MPE announcement: `#define MIDI_MPE_MODE_CC 127`; entering MPE sends `set_cc(..., mpe_global_, MIDI_MPE_MODE_CC, 0, num_voices << 7)`. `set_mpe_pb` sends RPN 0 (CC101/100 = 0, CC6 = semitones) for pitch bend range (~L1450-1509). Commits: "MPE: intial working version" (2015-05-03), "mpe final changes, prevent midi after note off, pressure =0, PB multiples of 12" (2015-06-05).
- Comment in the code: "user has to setup channel pressure and CC 74 … best the MPE is a default factory setup (its not bad, as a default matrix having CC 74/Channel pressure)". — `midi_from_belcanto.cpp` L88-90
- Pitch to MIDI: the note is rounded (`floorf(n + 0.5f)`), and the remainder becomes 14-bit pitch bend scaled by the up/down bend range (`note_pitchbend_ = 0.5+(offset/uprange)/2.0`). The converter also supports poly aftertouch, channel aftertouch and high-res velocity (CC 0x58). — `midi_from_belcanto.cpp` ~L620-660, L332-335, L64
- No MIDI 2.0 or UMP code shows up in `lib_midi` or `plg_midi` (grep for "midi 2", "midi2", "ump" finds nothing relevant).
- OSC (`plg_osc/OSC`, "EigenD OSC Protocol v0.1"): clients send `/register AGENT [port [address]]` and `/register-fast`. Streaming goes as `/AGENT/eigend-port/N <event-id> <timestamp> <data values>`; key messages carry column, row, course, key (floats) and hardness (int) (`plg_osc/src/osc_output.cpp` L321-325). The notes describe it as an "initial prototype": UDP port 9999 hard-coded, a single agent `keyboard_1`, no discovery.
- MEC's `MpeProcessor` (`mec-api/processors/mec_mpe_processor.cpp`) is a 142-line per-voice MPE sender: `TIMBRE_CC=74`, per-channel pitch bend `bipolar14bit(semis / pitchbendRange_)`, channel pressure, and a duplicate-note warning. — [MEC](https://github.com/TheTechnobear/MEC/blob/master/mec-api/processors/mec_mpe_processor.cpp)

### Inferences
- A new app should send MPE in the standard form (MCM via RPN 6 per zone, RPN 0 bend range, CC74 and channel pressure per member channel). Copy EigenD's ideas (channel cycling, split zones, note plus fractional bend for microtonal pitch), not its CC127 handshake.
- EigenD's OSC protocol is a prototype and not a de facto standard worth targeting.

### Gaps
- I didn't read the full voice/channel allocation code (`channelbucket.h`) to judge its stealing policy.

## 6. EigenLite and MEC

### Takeaway
EigenLite is a small GPL-3 C++ library that only talks to Eigenharp hardware (USB). It doesn't help a touchscreen. MEC (Micro Expression Control, GPL-3) is a lightweight C++ middleware that turns expressive surfaces (Eigenharp via EigenLite, Soundplane, Push 2, MIDI, OSC/T3D) into "touches" and then into MPE/MIDI/OSC. It runs on Linux x86, Raspberry Pi, BBB, Bela and Organelle. Its touch→surface→scaler→MPE pipeline is the closest structural model for a touchscreen grid. Activity on its default branch stopped in Feb 2024.

### Cited Findings
- EigenLite: "A lightweight interface for the Eigenharp", a "developer API", Status "Under development". Used by MEC and Kai Drange's ECMapper. License GPL-3.0. Last commit 2026-06-17 ("create a new lifecyle callback…", "fix race condition on device removal and callbacks" 2026-06-15). It uses a CMake build with presets and has its own `CLAUDE.md` and `docs/api-reference.md`. — [github.com/TheTechnobear/EigenLite](https://github.com/TheTechnobear/EigenLite), GitHub API
- MEC README: "lightweight (micro) environment for expressive controllers … light enough to be used on tiny microcomputers (like the raspberry PI) … allow controllers like the Eigenharp/Soundplane to operate without the need for a computer". Components: `mec-api` (C++ shared libs), `mec-app` (console, "main priority"), `mec-vst`, `mec-max`. Platforms: macOS 10.13, Linux x86-64, "Linux Arm - rPI, BBB, BBB+Bela, Organelle", experimental Windows. Status "Under Development". GPLv3. Credits Eigenlabs, Madrona Labs (Soundplane), oscpack, rtmidi, JUCE (VST only), cJSON, portaudio and libusb. — [github.com/TheTechnobear/MEC](https://github.com/TheTechnobear/MEC)
- MEC `mec-api` layout:
  - devices: `mec_eigenharp`, `mec_soundplane`, `mec_push2` (+ `push2lib`, play/param/preset modes), `mec_mididevice`, `mec_osct3d`, `mec_oscdisplay`, `mec_kontroldevice`, `mec_nui`
  - core: `mec_surface`, `mec_surfacemapper`, `mec_scaler`, `mec_voice`, `mec_msg_queue`
  - processors: `mec_midi_processor`, `mec_mpe_processor`
  - tests: `t_scale.cpp`, `t_surface.cpp`, `t_voice.cpp`

  — GitHub tree of TheTechnobear/MEC HEAD
- MEC activity: the last default-branch commits are dated 2024-02-12 (CI tweaks: "remove ubuntu build from github action as needs libusb"). The repo's `pushed_at` is 2026-07-06, which points to activity on other branches (`dev`, `electraone`, `morph`, `sb_test`). 65 stars. — GitHub API
- MEC's scaler header says "NOT USED YET INTERFACE EXPERIMENT ONLY". — `mec-api/mec_scaler.h`

### Inferences
- Both are much lighter than EigenD (no Python runtime, no agent framework, CMake). For a touchscreen grid, MEC's architecture (device → normalized Touch {id, x, y, z} → surface mapper → scaler → voice allocator → MPE/OSC) is the right pattern. It could even be used directly: a "touchscreen device" in MEC fed from evdev would reuse its voice and MPE layers. Its age and partially experimental scaler argue for borrowing the design and re-implementing in Python or Rust instead of depending on it.
- EigenLite only matters if real Eigenharps should also be supported.

### Gaps
- I didn't inspect MEC's `dev` and `morph` branches (the Morph branch probably relates to the Sensel Morph, which is unverified). I didn't check whether a touchscreen or multitouch device exists in MEC.

## 7. Reusability verdict and a minimal reuse for PySide6 + evdev helper

### Takeaway
Reuse EigenD as a design reference and data source, not as code. The scale, tuning and course-offset engine and the status-role/LED-mixing model are small and cleanly separable as algorithms. In code they are fused with the `piw` runtime, which is JUCE-coupled with an embedded Python 3.14. The Eigenharp drivers, the agent/Belcanto runtime, the wxPython and JUCE GUIs and the pre-standard MPE handshake aren't worth taking. A minimal reuse is a pure-Python port (~200-400 LOC), plus importing EigenD's scale file format, plus MEC's pipeline shape.

### Cited Findings
- `piw/piw_scaler.h` depends on `piw_exports.h`, `piw_bundle.h`, `pic::lckvector_t` and `piw::data_nb_t`, and runs inside `ufilterenv` (`piw/src/piw_scaler.cpp`). Roadmap.md says `piw` "Depends: … JUCE (⚠️ tight coupling)". So the scaler can't be linked without `picross` and `piw`, which pull in JUCE.
- `scale_illuminator.cpp` likewise builds on `piw::wire_ctl_t`, `piw::root_t` and `piw::statusset_t`.
- The hardware-bound parts are `lib_alpha2`, `lib_pico` and `lib_micro`, with proprietary firmware and the `libpico_decoder` blobs (`resources/COPYING`).
- `plg_midi_device` already treats Push, Continuum and generic MIDI keyboards as keygroup sources with `courselen`, `courseoffset`, `columnlen` and `columnoffset`. That shows the keygroup and scaler model is device-agnostic (`plg_midi_device/ableton_push_plg.py` L116).

### Inferences
Proposed minimal reuse for a PySide6 touchscreen grid with a native evdev helper:
1. evdev helper (Rust or C): reads `ABS_MT_*` slots and emits normalized touches `{id, x, y, pressure/area, phase}` over a socket or pipe. This plays the role of EigenD's `makekey_physical(column,row,…)` and of MEC's Touch.
2. Layout layer (Python): physical (col,row) maps to musical (course,key). It holds per-row offsets in steps or semitones (EigenD's `+10000` trick, or better an explicit enum), row lengths, and split zones = keygroups (each with its own tonic, scale and octave).
3. Scale engine (Python port of `piw_scaler.cpp` `recalculate_note`): float scale vector with period, tonic, octave and mode (base) offset, linear interpolation for fractional x (slides). It reads `User Scales.txt` INI and, as an extension, Scala `.scl`.
4. Feedback layer: compute per-cell roles (tonic, in-scale, out-of-scale, playing, held, selected) like `scale_illuminator.cpp` and merge sources like `piw_statusmixer`. Map them to a PySide6 palette and to Erae-style modes.
5. Output: a standard MPE sender (MCM RPN 6, RPN 0 bend range, per-note channel, PB + CC74 + channel pressure), modelled on MEC's `mec_mpe_processor.cpp` and EigenD's channel-cycling/split ideas, through ALSA sequencer or rtmidi. OSC (e.g. python-osc) is optional; EigenD's OSC v0.1 isn't worth emulating.
6. Licence: porting the algorithms closely makes the app a GPL-3 derivative, which is fine for this project. Reimplementing from the documented formula avoids even that question.

### Gaps
- I measured no real-world latency or performance figures (EigenD or MEC on a Pi); none are documented in the sources I read.
