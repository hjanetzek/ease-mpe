# Landscape and prior art: touchscreen MPE instruments on Linux, and expressive grid/keyboard controllers

Research date: 2026-12-20. Repository metadata (license, last push, stars) was read from the GitHub API on that date (`gh api repos/<owner>/<repo>`); the "last push" date is given as an activity indicator.

## Which open-source or Linux-capable touchscreen MPE/isomorphic instruments exist, and do they read pressure/contact size or only position?

### Takeaway
No mature, open-source, Linux-native touchscreen MPE instrument turned up. The closest pieces are: Midi Poly Grid (Flutter, GPL-3, Android/iOS, MPE with Push-style pitch bend and slide); TouchOSC (closed, native Linux multitouch, MPE not confirmed); a few small web/Kivy experiments; and isomorphic layout engines for hardware grids (midimech). On Linux the toolkits are the weak point. JUCE has no merged Linux multitouch. The kernel does expose contact size (ABS_MT_TOUCH_MAJOR/WIDTH_MAJOR) and optionally ABS_MT_PRESSURE, so a "pressure from contact area" approach is possible at the evdev level.

### Cited Findings
**Open source, touch, MPE**
- **Midi Poly Grid (formerly "Beat Pads")** by anzbert: "USB / Bluetooth Midi MPE Pad Controller App for Android, iPad and iPhone. Made with Flutter." GPL-3.0, Dart, 82 stars, last push 2026-09-01. — [GitHub anzbert/beat_pads](https://github.com/anzbert/beat_pads)
  - Features from the README: "Various layouts and colors, inspired by the Ableton Push", "Innovative MPE and polyphonic Aftertouch modulation with graphical feedback", "Push Style MPE pitchbend and slide", "Latch mode for MPE drone type playing". Wifi works on iOS only ("limited due to platform restrictions"). — [beat_pads README](https://github.com/anzbert/beat_pads)
  - The author describes it as open source and GPL3, usable with Mac/PC via USB or Bluetooth MIDI. — [AudioBus forum thread](https://forum.audiob.us/discussion/54718/i-made-a-pad-based-midi-controller-app-with-mpe-support-open-source/p2); [awesome.ecosyste.ms entry](https://awesome.ecosyste.ms/projects/github.com%2Fanzbert%2Fbeat_pads)
  - Flutter has a Linux desktop target, but I did not find a statement that beat_pads ships or is tested on Linux (see Gaps).
- **Polyfield** (antiero): "browser-based polyphonic touch instrument built with Svelte + Web Audio + Web MIDI". The X position selects the scale degree for the upper voices and Y for the lower voices, with up to 4 voices. The repo description says "polyphonic MPE Touch field", but the README's pitch mapping is degree-quantized, with no stated pressure input. MIT, TypeScript, 0 stars, last push 2026-05-07. — [GitHub antiero/polyfield](https://github.com/antiero/polyfield)
- **MasterGrid**: "Multitouch MIDI Harmonic Table instrument powered by Python and Kivy". GPL-3.0, last push 2016-02-08, so abandoned. — [GitHub grmcom/MasterGrid](https://github.com/grmcom/MasterGrid)
- **mpe-modular** (euwbah): "A 100% modular synth for MPE controllers on the web". No license, last push 2016-12-16, abandoned. It is an MPE receiver, not a touch controller. — [GitHub euwbah/mpe-modular](https://github.com/euwbah/mpe-modular)
- **Glidepad** (cyberhirsch): "multi-touch expressive MIDI/MPE controller for iPad". Last push 2026-08-31. It is iOS, not Linux. — [GitHub cyberhirsch/Glidepad](https://github.com/cyberhirsch/Glidepad)

**Isomorphic layout engines and keyboards (mostly not touch, or not MPE)**
- **midimech** (flipcoder): "Isomorphic musical layout engine for LinnStrument and Launchpad X, with DAW/Synthesia visualizer". MIT, Python, 65 stars, last push 2026-03-24. — [GitHub flipcoder/midimech](https://github.com/flipcoder/midimech)
  - It defaults to MPE output. Touchscreen support is only a future plan. — [midimech README](https://github.com/flipcoder/midimech) (via search summary)
- **Hexiano**: a free/open-source isomorphic keyboard (Android). No touch-pressure or MPE support was found. — [Launchpad hexiano](https://launchpad.net/hexiano)
- **mawb isokbd.py**: maps a computer QWERTY keyboard to hexagonal isomorphic layouts, using ALSA/JACK on Linux. — [GitHub mindhog/mawb](https://github.com/mindhog/mawb)
- Other small isomorphic projects: CanvasKeyboard (web audio, last push 2018-05-05), Xenharmonic-Keyboard (GPL-3, last push 2020-06-09), hexmidi (GPL-3, a hardware hex MIDI controller, last push 2018-07-26), and gridstep and pitfalls (GPL-3, norns+grid isomorphic, last pushes 2022-08-08 and 2024-12-02). — [uber5001/CanvasKeyboard](https://github.com/uber5001/CanvasKeyboard); [petermoomaw/Xenharmonic-Keyboard](https://github.com/petermoomaw/Xenharmonic-Keyboard); [jwt27/hexmidi](https://github.com/jwt27/hexmidi); [Quixotic7/gridstep](https://github.com/Quixotic7/gridstep); [robmckinnon/pitfalls](https://github.com/robmckinnon/pitfalls)
- Tonnetz: a Pure Data patch (run in plugdata) that turns a computer keyboard into a "tonnetz midi instrument" (last push 2026-02-12), and the web-hexachord MIDI fork (last push 2026-08-19). — [IgorxOcarina/Tonnetz-keyboard](https://github.com/IgorxOcarina/Tonnetz-keyboard); [SolfaMode/web-hexachord-midi-only](https://github.com/SolfaMode/web-hexachord-midi-only)
- **xentool** (mcleinn, Rust): "Microtonal controller for Wooting analog gaming keyboards and Exquis MPE controllers". Last push 2026-12-09, no license file. — [GitHub mcleinn/xentool](https://github.com/mcleinn/xentool)

**Frameworks: the JUCE MPE and multitouch demos**
- JUCE is open source, "including VST, VST3, AU, AUv3, LV2 and AAX". The GitHub API reports the license as NOASSERTION (it is dual-licensed; see the repo). Last push 2026-12-19. — [GitHub juce-framework/JUCE](https://github.com/juce-framework/JUCE)
- JUCE MultiTouchDemo draws one trail per finger and scales the stroke by `MouseInputSource` pressure. Pressure is 0..1 and depends on the platform actually supplying it. One iOS thread reports pressure always 0 on an iPad. — [MultiTouchDemo.h (Debian)](https://sources.debian.org/src/juce/8.0.6%2Bds-2/examples/GUI/MultiTouchDemo.h); [juce_MouseInputSource.h](https://sources.debian.org/src/juce/8.0.6%2Bds-2/modules/juce_gui_basics/mouse/juce_MouseInputSource.h); [JUCE forum: pressure on iOS](https://forum.juce.com/t/mouseinputsource-pressure-on-ios-devices/29725)
- **Linux multitouch in JUCE is not merged.** A forum developer reported a WIP X11 XI2 branch (on JUCE 7.0.5) on which MultiTouchDemo works, but it is unfinished (no hot-plug). An older thread says "there is no standard X11 multitouch event system". — [JUCE forum: JUCE Linux multitouch](https://forum.juce.com/t/juce-linux-multitouch/58189); [JUCE forum: Linux and multitouch](https://forum.juce.com/t/linux-and-multitouch/46269)

**What Linux touch hardware can report (pressure/contact size)**
- Kernel MT protocol: `ABS_MT_TOUCH_MAJOR` is "The length of the major axis of the contact". `ABS_MT_WIDTH_MAJOR` is "the major axis of the approaching tool". `ABS_MT_PRESSURE` is "The pressure, in arbitrary units, on the contact area. May be used instead of TOUCH and WIDTH for pressure-based devices." The docs also say: "the ratio ABS_MT_TOUCH_MAJOR / ABS_MT_WIDTH_MAJOR, which is always smaller than unity, is related to the contact pressure." — [Linux kernel multi-touch protocol](https://www.kernel.org/doc/html/latest/input/multi-touch-protocol.html)

**Linux bridges**
- **touchosc2midi**: "a (linux compatible) TouchOSC Midi Bridge written in python". MIT, 129 stars, last push 2026-06-29. Its PyPI page says it works on ARM with virtual MIDI ports. — [GitHub velolala/touchosc2midi](https://github.com/velolala/touchosc2midi); [PyPI touchosc2midi](https://pypi.org/project/touchosc2midi)

### Inferences
- The gap the project wants to fill appears real. No open-source, Linux-native touchscreen MPE instrument combines an isomorphic/LinnStrument-style grid with per-note pitch bend, CC74 slide and pressure. Midi Poly Grid is the closest functional reference (Push-style layouts plus MPE), and its GPL-3 license is compatible with a GPL-3 project.
- On Linux, "pressure" from a capacitive panel will usually have to come from contact size (TOUCH_MAJOR, or TOUCH_MAJOR/WIDTH_MAJOR), and only where the panel driver reports it. Toolkits that hide evdev (X11 without XI2, current JUCE) lose this data, so reading evdev (or libinput touch events) directly is the most reliable route.

### Gaps
- Whether Midi Poly Grid builds or runs on Linux desktop (Flutter has a Linux target, but no source confirms it for this app), and exactly how it derives pressure (contact size or time) was not confirmed.
- I found no open-source web MIDI MPE touch keyboard with documented pressure-from-contact-area. The Web `Touch.force`/`radiusX` approach was not researched.
- I found no Pure Data or plugdata touchscreen MPE patch beyond the computer-keyboard Tonnetz patch.

## Commercial or closed touchscreen MPE apps: platforms, MPE support, how "pressure" is derived

### Takeaway
The strong commercial touch MPE instruments (GeoShred, Velocity Keyboard, Animoog, KB-1, ThumbJam, and the new LinnStrument and Glinster apps) are iOS/macOS. On Linux the only notable closed product is TouchOSC, which has native Linux multitouch, but MPE output is not confirmed. Pressure on iOS comes from 3D Touch (older iPhones) or not at all on iPad. Apps fall back to velocity from timing or position.

### Cited Findings
- **TouchOSC (Hexler)**, closed source:
  - Native multitouch input on Windows and Linux. It runs "from a Raspberry Pi to a Windows touch-screen workstation". — [hexler.net TouchOSC](https://hexler.net/touchosc)
  - CDM reports that native Linux touch support arrived, with a Steam Deck demo. — [CDM: TouchOSC native Linux](https://cdm.link/touchosc-native-linux/)
  - No source found confirms MPE output from TouchOSC.
- **LinnStrument app (Uwyn LLC / Geert Bevin)**, released around 2026-12-01 for iOS/iPadOS/macOS at $9.99:
  - It runs the same firmware as the hardware LinnStrument, with the "user interface redesigned and rethought for touch". — [Synthtopia 2026-11-30](https://synthtopia.com/content/2026/11/30/linnstrument-app-brings-expressive-instrument-to-ios-mac)
  - Requires iOS 17 or macOS 12 on an Apple Silicon Mac. — [App Store](https://apps.apple.com/app/id6829040906)
  - Released Dec 1. Version 1.2.0 (Dec 14) allows up to 8 instances. — [The Beat Community, release](https://thebeatcommunity.com/2026/12/01/uwyn-llc-release-linnstrument-for-ios-macos/); [The Beat Community, update](https://thebeatcommunity.com/2026/12/14/uwyn-llc-update-linnstrument-for-ios-macos/)
  - A developer "Virtual LinnStrument" runs the firmware in a desktop window with a virtual MIDI port. — [Synthtopia](https://synthtopia.com/content/2026/11/30/linnstrument-app-brings-expressive-instrument-to-ios-mac)
  - No Linux build is mentioned.
- **Glinster (Geert Bevin)**: an MPE controller and instrument for iPhone, iPad and Vision Pro, using hand tracking on Vision Pro (Nov 2026). — [Synthtopia](https://www.synthtopia.com/content/2026/11/03/mpe-pioneer-geert-bevin-intros-glinster-mpe-controller-instrument-for-iphone-ipad-vision-pro/); [Sonicstate](https://sonicstate.com/news/2026/11/03/glinster-hand-tracking-mpe-instrument-for-vision-pro-and-ios/)
- **Velocity Keyboard** (iOS):
  - Described as a "velocity-sensitive MPE compatible MIDI controller". Aftertouch can come from pressure and touch location after the note starts.
  - Touch force works only on devices with 3D Touch. — [App Store Velocity Keyboard](https://apps.apple.com/app/id1462605052)
- **Pressure on iOS**:
  - A KVR user says you cannot read pressure on an iPad, only on 3D Touch devices. — [KVR: Other layouts for GeoShred](https://www.kvraudio.com/forum/viewtopic.php?p=8614449)
  - A Loopy Pro forum user says GeoShred has no velocity on iPad. — [Loopy Pro forum](https://forum.loopypro.com/discussion/58245/comparisons-of-geo-and-naada-instruments-in-geoshred-with-swam-instruments/p3)
- **ThumbJam and similar apps**: cited as models of key-agnostic touch instruments mappable to custom scales. — [Synthtopia comment page](https://synthtopia.com/?p=77217)
- **Android touch MIDI**:
  - Android supports USB, BLE and virtual MIDI transports, and MIDI 2.0 over USB since Android 13.
  - The user must pick "USB for… MIDI" by hand. — [Android source: MIDI](https://source.android.com/docs/core/audio/midi)
  - One Play Store pad app notes that USB mode resets to charging after a reboot. — [Play Store midi.pad](https://play.google.com/store/apps/details?id=midi.pad)

### Inferences
- For a Linux design, the iOS apps are useful only as UX references: layouts, velocity from strike timing, and pitch-bend quantize/rounding. Their pressure source (3D Touch) has no Linux equivalent. On Linux, contact area is the analogue.

### Gaps
- I could not confirm current Android availability or MPE details for GeoShred, Animoog, KB-1, Lemur or ThumbJam within the tool budget. From general knowledge, Lemur and GeoShred have had Android builds and KB-1, ThumbJam and Animoog are iOS-centric, but these points are unverified and need checking.
- I found no primary source on how GeoShred or KB-1 derive pressure on non-3D-Touch devices.

## Hardware prior art, layouts and modes, and which open-source software/firmware can be reused (licenses)

### Takeaway
The best reusable references are:
- LinnStrument firmware: Apache-2.0, actively maintained, v2.4.0 released 2026-12-01.
- ROLI roli_blocks_basics: ISC-style permissive, with the LittleFoot language and the BLOCKS protocol; last push 2026-06.
- Madrona Soundplane client and soundplanelib: MIT; client last push 2021-09, so dormant.
- Sensel LibSensel: MIT; the vendor is defunct, but community Linux and macOS revivals exist in 2026.
- TouchKeys mapping software: GPL-3.0-or-later; hardware discontinued.
- KMI K-Board Pro 4 editor: MPL-2.0.

I found no open firmware for Joué or Osmose.

### Cited Findings
**LinnStrument (Roger Linn Design)**
- Firmware "The firmware of LinnStrument, an Open Revolutionary Expressive Musical Performance Controller" is **Apache-2.0**, 267 stars, last push 2026-12-19 (active). — [GitHub rogerlinndesign/linnstrument-firmware](https://github.com/rogerlinndesign/linnstrument-firmware)
- Current firmware release is 2.4.0 (December 1, 2026). The repo includes a `user_firmware_mode.md` document. — [RLD Update Software](https://www.rogerlinndesign.com/support/support-linnstrument-update-software)
- The updater is a separate repo with a custom license ("other"), last push 2026-10-28. — [GitHub rogerlinndesign/linnstrument-updater](https://github.com/rogerlinndesign/linnstrument-updater)
- RLD says the firmware is open source on GitHub. — [RLD Source Code page](https://www.rogerlinndesign.com/support/support-linnstrument-source-code)
- Related open projects: Bitwig extension for LinnStrument (Apache-2.0, last push 2019-08-18); LinnStrument Light Guide web app (MIT, last push 2026-09-22); LinnStrument layout on Monome (`neauoire/linn`). — [kurasu/linnstrument](https://github.com/kurasu/linnstrument); [Fannon/linnstrument-light-guide](https://github.com/Fannon/linnstrument-light-guide); [neauoire/linn](https://github.com/neauoire/linn)
- BespokeSynth (GPL-3.0, active, last push 2026-12-20) has a `LinnstrumentControl` module (LED feedback from the host). — [BespokeSynth GitHub](https://github.com/BespokeSynth/BespokeSynth); [LinnstrumentControl.cpp (Debian)](https://sources.debian.org/src/bespokesynth/1.3.0%2Bdfsg-3/Source/LinnstrumentControl.cpp)
- Community firmware mods exist, for example "vertical" playing and a channel pressure fix. — [KVR: vertical firmware mod](https://www.kvraudio.com/forum/viewtopic.php?p=8424651); [KVR: channel pressure custom firmware](https://www.kvraudio.com/forum/viewtopic.php?p=8594864)
- The panel-settings manual (row offset, per-split MIDI modes, X/Y/Z settings) is at the RLD "Panel Settings" page. — [RLD panel settings](https://www.rogerlinndesign.com/support/linnstrument-support-panel-settings) (not fetched; see Gaps)

**ROLI Seaboard / Lightpad Block**
- The "5D Touch" dimensions:
  - Strike → note-on velocity
  - Press → aftertouch/pressure
  - Glide → pitch bend (horizontal)
  - Slide → CC74 (vertical)
  - Lift → release velocity

  — [ROLI Learn: 5 Dimensions of Touch](https://roli.com/learn/how-to-browse-equator-sounds-in-garageband-with-the-songmaker-kit); [Wikipedia: ROLI Seaboard](https://en.wikipedia.org/wiki/ROLI_Seaboard)
- Lightpad Block M modes and features:
  - Mode switching between Single Channel and MPE (and other modes enabled in Dashboard).
  - Drum Block app with LED layouts and MIDI modes.
  - Grid layouts of 2x2, 4x4 and 5x5 (retailer listing).
  - The Touch Block can lock Strike or Glide or turn off Glide ("piano mode").

  — [MusicRadar review](https://musicradar.com/reviews/roli-lightpad-block-m); [B&H listing](https://www.bhphotovideo.com/c/product/1301706-REG/roli_rol_001141_lightpad_block.html); [Full Compass Touch Block](https://www.fullcompass.com/prod/532104-roli-block-touch-touch-block-midi-controller-accessory-for-lightpad-block-and-seaboard-block)
- **roli_blocks_basics**: "C++ API for applications which interact with ROLI BLOCKS", with `littlefoot/`, `protocol/`, `topology/` and `visualisers/` directories. LICENSE.txt is ISC-style permissive ("Copyright (c) 2020 - ROLI Ltd. Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee is hereby granted…"). Last push 2026-06-29. — [GitHub WeAreROLI/roli_blocks_basics](https://github.com/WeAreROLI/roli_blocks_basics)
- Community LittleFoot scripts:
  - axyz-gems: "multi high-res XY surface", last push 2026-11-22.
  - SWONIC Dynamic Controls: MIT.
  - LittlefootProjects: last push 2019.
  - A curated list.

  — [jorisroling/axyz-gems](https://github.com/jorisroling/axyz-gems); [anthonyalfimov/SWONIC-Dynamic-Controls](https://github.com/anthonyalfimov/SWONIC-Dynamic-Controls); [donya/LittlefootProjects](https://github.com/donya/LittlefootProjects); [anthonyalfimov/Lightpad-Block-List](https://github.com/anthonyalfimov/Lightpad-Block-List)

**Sensel Morph**
- Official sensel-api: MIT, last push 2022-05-12, dormant. — [GitHub sensel/sensel-api](https://github.com/sensel/sensel-api)
- **sensel-morph-linux**: "A Linux-native Python toolchain for the Sensel Morph, built on the vendored MIT LibSensel C source. No dependency on Sensel's (now-defunct) SenselApp or cloud services". It has udev rules and a uinput tablet bridge. MIT, last push 2026-04-16. — [GitHub davidroeca/sensel-morph-linux](https://github.com/davidroeca/sensel-morph-linux)
- **senseless**: "Modern macOS (Apple Silicon) support for the Sensel Morph: universal LibSensel with open force decompression, MPE controller, overlay-map fl[ashing]". Last push 2026-11-17. — [GitHub tymcode/senseless](https://github.com/tymcode/senseless)

**Madrona Labs Soundplane**
- Client app README: "Copyright (c) 2019 Madrona Labs LLC … Distributed under the MIT license". The Linux build section says "note: untested. CMake files may need work." Last push 2021-09-08 (dormant). It depends on madronalib and soundplanelib. — [GitHub madrona-labs/soundplane](https://github.com/madrona-labs/soundplane)
- soundplanelib (low-level communication): MIT, last push 2024-09-24. — [GitHub ngwese/soundplanelib](https://github.com/ngwese/soundplanelib)

**TouchKeys (Andrew McPherson)**
- Mapping software is GPL-3.0-or-later, hosted on SoundSoftware.ac.uk (Mercurial). It requires JUCE, liblo and boost. Commit history runs 2013–2014. — [SoundSoftware TouchKeys](https://code.soundsoftware.ac.uk/projects/touchkeys); [Mercurial log](https://code.soundsoftware.ac.uk/hg/touchkeys/shortlog/c8387e4f119f?revcount=8)
- Hardware production was discontinued. The open-source mapping software remains available. — [InstrumentsLab TouchKeys](https://instrumentslab.org/research/touchkeys.html)
- The MPE update had not materialised, per the mailing list. — [Google Group touchkeys](https://groups.google.com/g/touchkeys)

**KMI K-Board Pro 4**
- An MPE keyboard controller. — [Synthtopia launch](https://www.synthtopia.com/content/2016/11/16/keith-mcmillen-instruments-launches-k-board-pro-4-expressive-mpe-keyboard/); [Synthtopia: as MPE controller](https://synthtopia.com/content/2016/12/14/using-the-k-board-pro-4-as-an-mpe-controller)
- Editor "K-Board Pro 4 Editor — web + desktop MPE controller editor (MPL-2.0)", by Muse-Kinetics, last push 2026-08-18. — [GitHub Muse-Kinetics/kbp4-editor](https://github.com/Muse-Kinetics/kbp4-editor)

**Other 2026 open hardware**
- SENTIA TILES: "Firmware and hardware definitions for SENTIA TILES a haptic, expressive MIDI/MPE controller". C, last push 2026-12-17, no license detected. — [GitHub sentiainstruments/TILES](https://github.com/sentiainstruments/TILES)
- corteza MIDI MPE keyboard (Trill sensors and a mechanical keyboard): MIT, last push 2026-11-01. — [peranchu/corteza_MIDI_MPE_KEYBOARD](https://github.com/peranchu/corteza_MIDI_MPE_KEYBOARD)

### Inferences
- **For a GPL-3 Rust project:**
  - LinnStrument firmware (Apache-2.0) can be incorporated into GPL-3 code; Apache-2.0 is one-way compatible with GPLv3. It is the richest reference for row-offset grid layouts, per-split MIDI modes, pitch quantize/hold, Y→CC74, Z→pressure, and LED note-light feedback.
  - roli_blocks_basics (ISC), Soundplane (MIT), LibSensel (MIT) and TouchKeys (GPL-3+) are also all compatible.
  - The K-Board editor's MPL-2.0 is file-level copyleft and GPL-compatible.
- The LinnStrument app proves the "same firmware, touch UI" approach commercially: a touchscreen front end driving the LinnStrument firmware logic. No Linux version exists.

### Gaps
- The LinnStrument panel-settings details (row offset choices, per-split "Channel per Note/Row" modes, default pitch-bend range) were not fetched. The user-guide URL tried returned 404, so check the [panel settings page](https://www.rogerlinndesign.com/support/linnstrument-support-panel-settings) or the firmware source.
- I found no source on the license or open-source status of Joué, Osmose (Expressive E) or Exquis (Intuitive Instruments) software or firmware, or of the ROLI Seaboard firmware. Assume closed until verified.
- I did not verify that the TouchKeys SoundSoftware host is still online (SoundSoftware.ac.uk may have been retired).
- I found no specific Lightpad "glow" LED feedback mode documentation.

## Linux touchscreen instruments on Raspberry Pi or zynthian-like devices

### Takeaway
Zynthian (GPL-3, active) offers touch navigation and an on-screen V5 "touch keypad" that replaces the hardware buttons, but no MPE or isomorphic touch keyboard was found. On the Pi, the available pieces are TouchOSC (closed, multitouch) and touchosc2midi (MIT bridge), plus DIY Arduino/Teensy/ESP touchscreen MIDI controllers, none MPE.

### Cited Findings
- zynthian-ui: GPL-3.0, last push 2026-12-20 (very active). — [GitHub zynthian/zynthian-ui](https://github.com/zynthian/zynthian-ui)
- The V5 touch keypad can be switched on or off from the Admin menu and "works in any V5 / V5.1 / MINI". It was formerly enabled with `ZYNTHIAN_TOUCH_KEYPAD="V5"` in `zynthian_envars.sh`. A separate option gives "full navigation using just touch". — [Zynthian forum: New touch screen build](https://discourse.zynthian.org/t/new-touch-screen-build/9943?page=4); [Zynthian forum: DIY upgrading to V5](https://discourse.zynthian.org/t/diy-upgrading-to-v5-or-the-question-of-new-buttons/9707); [Zynthian UI User Guide V5](https://wiki.zynthian.org/index.php/Zynthian_UI_User_Guide_-_V5)
- TouchOSC runs on Raspberry Pi. Whether multitouch works on Pi is not stated. — [hexler.net TouchOSC](https://hexler.net/touchosc)
- touchosc2midi works on ARM. — [PyPI touchosc2midi](https://pypi.org/project/touchosc2midi)
- DIY touchscreen MIDI controllers on microcontrollers (none MPE):
  - TouchMIDI (Teensy, last push 2020-06-27)
  - Tab5-Launchpad (M5Stack Tab5, WTFPL, last push 2026-10-08)
  - Arduino TFT controllers
  - Synth-Controller ("Universal Touchscreen Midi Controller", GPL-3, last push 2022-11-10)

  — [Blackaddr/TouchMIDI](https://github.com/Blackaddr/TouchMIDI); [Retr0Kr0dy/Tab5-Launchpad](https://github.com/Retr0Kr0dy/Tab5-Launchpad); [tom-clayton/Synth-Controller](https://github.com/tom-clayton/Synth-Controller); [zaperox/Touch-Screen-MIDI-Controller](https://github.com/zaperox/Touch-Screen-MIDI-Controller)
- MPE receivers that run on Linux include Surge XT (GPL-3, active, last push 2026-12-16) and sfizz (BSD-2, active, JACK standalone). — [surge-synthesizer/surge](https://github.com/surge-synthesizer/surge); [sfztools/sfizz](https://github.com/sfztools/sfizz)
- A Teensy headless MPE synth exists (MIT, last push 2022-11-18). — [OliverLSanz/teensy-headless-mpe-synth](https://github.com/OliverLSanz/teensy-headless-mpe-synth)

### Inferences
- A touchscreen MPE grid running on a zynthian-class device (Pi plus DSI/HDMI touch panel) would be novel within that ecosystem. Zynthian's touch work so far is navigation and button emulation, not playing surfaces.

### Gaps
- No source confirmed whether common Pi touch panels (the official 7" DSI, Waveshare HDMI) report ABS_MT_TOUCH_MAJOR or ABS_MT_PRESSURE. This determines whether contact-area pressure is possible on such hardware, and needs a hands-on `evtest` check.
- Searches of linuxmusicians.com, llllllll.co and Reddit were not done within the tool budget. Community DIY projects there may be missing.
