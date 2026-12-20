# Embodme Erae Touch / Erae 2 as a feature model for a touchscreen MPE grid

Researched 2026-12-20. This builds on the project's earlier research in
`doc/ERAE2_SIMULATOR_PLAN.md` (researched 2026-11-20; cited as [LOCAL]). That file already holds
a byte-level summary of the API from the Erae 2 manual's Appendix D. The new web research here
adds the element settings, the scales, the LED styles, the sequencer, the reviews and the Erae
Touch differences. Main primary sources:

- [M2] Erae 2 user manual (web, marked beta): https://www.embodme.com/manual/erae-2
- [LAB] Erae Lab manual: https://www.embodme.com/manual/erae-lab
- [API] "ERAE API V2" PDF, Rev 004, 2025-04-24: https://gitlab.com/embodme/erae_api_sysex/-/blob/main/Erae_API_V2.pdf
- [PY] Embodme's Python API example: https://gitlab.com/embodme/erae_api_sysex
- [LOCAL] `/home/jeff/bastel/github/drivenbymoss-rust/doc/ERAE2_SIMULATOR_PLAN.md`

Naming used below: **Erae Touch** is the first generation (announced April 2020, crowdfunded
2020, shipped 2021). **Erae 2** (also written "Erae II") is the successor, announced at NAMM in
January 2024 and shipping from December 2024.

## Hardware: surface, sensing, LEDs, and what the Erae 2 adds

### Takeaway
Both models share a 42 × 24 cell RGB LED surface (1,008 LEDs) over a force-sensor matrix of about
16,000 sensors, with up to 10 fingers, each reporting X, Y and Z. The Erae 2 adds a colour LCD,
an encoder, 18 RGB switches, 24 CV outputs, TRS MIDI in and out, a USB host port, an SD card,
standalone looper, sequencer and arpeggiator features, and much better XY sensing. Only the
surface can be reached from a computer. The LCD and the switches belong to the firmware.

### Cited Findings
- **Surface grid:** 42 columns × 24 rows, 1,008 RGB LEDs. Each LED cell sits over 16 sensing sites (more than 16,000 in total), scanned 1,600 times a second. Touch positions are finer than one cell. — [M2](https://www.embodme.com/manual/erae-2) ch. 3 and ch. 13; [LOCAL] §1.1
- **Touch data:** up to 10 fingers, each with X, Y, Z (pressure normalized to 0..1) and a motion speed of 0..100 cm/s. Two fingers closer than about 1.5 cells merge into one touch. Short pressure dips don't release a finger. — [M2](https://www.embodme.com/manual/erae-2); [LOCAL] §1.1
- **Sensor claims (Erae 2):** 16,000 force sensors ("Force Multi-Touch", patented). Responds to less than 20 g. Sub-millimetre XY accuracy in relative and absolute modes, and better linearity for sliding. — [Synth Anatomy](https://synthanatomy.com/2024/02/embodme-erae-ii-redesigned-mpe-touch-controller-for-the-modular-world.html)
- **Latency:** under 1 ms, per the manufacturer. — [Gearnews review](https://www.gearnews.com/?p=234351)
- **Erae Touch sensing:** the sensor reads Z only; X and Y are computed from the spread of pressure. — [M2](https://www.embodme.com/manual/erae-2) ch. 17 ("Feature Comparison: Erae Touch vs Erae 2")
- **Erae Touch resolution, user view:** one user found the Erae's resolution lower than a LinnStrument's but "perfect for drumming including finger drumming". Another sold a Sensel Morph and called the Erae "better in every way". — [KVR thread](https://www.kvraudio.com/forum/viewtopic.php?p=8518739)
- **Erae Touch size:** described as just over 40 cm wide, 24 cm tall and 16.5 mm thick, launched through crowdfunding in 2020, £730. — [Juno review, as quoted in search results](https://www.juno.co.uk/junodaily/2023/06/16/embodme-erae-touch-review) (the page itself returned 403, so the snippet could not be checked). MusicRadar (28 April 2020) called it 18 inches, a "larger version of ROLI's Lightpad Blocks", at €700 early bird and €800 regular. — [MusicRadar](https://www.musicradar.com/amp/news/the-erae-touch-mpe-midi-controller-will-give-you-another-way-to-express-yourself)
- **Erae 2 size:** 402 × 277 × 20 mm, 2.5 kg, brushed aluminium housing. — [Gearnews review](https://www.gearnews.com/?p=234351)
- **Erae 2 price and dates:** announced at NAMM 2024 (article of 26 January 2024). Kickstarter from 15 February 2024 at €549 early bird and €649 regular. Shipping began in early December 2024. MSRP €799 + VAT. — [Synth Anatomy](https://synthanatomy.com/2024/02/embodme-erae-ii-redesigned-mpe-touch-controller-for-the-modular-world.html). Gearnews lists $925 / £839 / €949 in the article text but $799 / £759 / €888 in its shop widgets. — [Gearnews](https://www.gearnews.com/?p=234351)
- **Erae 2 additions over the Touch:**
  - 18 panel switches with RGB LEDs: N1-N8 select a layout; the others are Play/Rec, Stop, Plus, Minus, Scale, Sequencer, Mapping, Arp, Settings and Return.
  - A rotary encoder with a push switch, and a 280 × 240 colour LCD.
  - 24 CV outputs on 12 TRS jacks, and two pedal inputs.
  - MIDI In and MIDI Out A and B on 3.5 mm TRS jacks.
  - Three USB-C ports: Power (65 W), Computer (device) and Synth (host).
  - An SD card for projects.
  - Standalone looper, step sequencer and arpeggiator.

  The Erae Touch has 5 buttons (Home, Alt, Scale, Plus, Minus), no LCD, no encoder, no CV, no TRS MIDI input, no looper, and a barrel-jack power supply. Its settings were edited on the LED surface itself (e.g. Alt + Scale for the velocity curve). — [M2](https://www.embodme.com/manual/erae-2) ch. 2, 11, 12 and 17; [LOCAL] §1.1
- **Settings moved off the surface:** on the Erae 2, menu settings and live mapping moved from the playing surface to a dedicated screen. — [Synth Anatomy](https://synthanatomy.com/2024/02/embodme-erae-ii-redesigned-mpe-touch-controller-for-the-modular-world.html)
- **Skins:** a fabric skin is included. An optional harder Drum Skin (silicone) is made for sticks. The fabric skin shows dust and fingerprints. — [Gearnews](https://www.gearnews.com/?p=234351); [Synth Anatomy](https://synthanatomy.com/2024/02/embodme-erae-ii-redesigned-mpe-touch-controller-for-the-modular-world.html)
- **CV details:** −5 V to +8 V, 1 V/oct, with middle C at 2 V. Gate is 0/5 V, with Gate, Trig or Retrig mode. Voices use consecutive outputs, and each voice can carry Velocity, Pressure and X/Y abs/rel. CV is disabled in Low Power mode (a source below 15 W). — [M2](https://www.embodme.com/manual/erae-2) (CV chapter)
- **Low Power mode** also dims the LEDs. A global brightness of 5-100 % applies to the surface and the switch panel. — [M2](https://www.embodme.com/manual/erae-2) ch. 13; [LOCAL] §1.1
- **Remote control:** the switches and the LCD can't be reached from the host. The API covers only the surface. — [LOCAL] §1.1, from [M2](https://www.embodme.com/manual/erae-2) Appendix D

### Inferences
- A touchscreen clone gets the 42 × 24 cell abstraction almost for free: a 1080p screen at about 45 px per cell is the same grid. The things it can't copy are force sensing, the less-than-20 g threshold and the under-1 ms latency. Z has to be emulated (stylus pressure, contact area, or velocity from touch-down timing).
- The Erae 2's move of settings from the surface to an LCD suggests that a clone should keep configuration UI off the playing grid (a side panel or overlay), not in on-surface menus like the Erae Touch.

### Gaps
- Physical cell pitch isn't published. With 402 mm housing width and 42 cells, it is roughly 9 mm per cell, but that is a guess from the housing size, not the active area.
- The Erae Touch's weight and exact dimensions couldn't be confirmed from a primary source (the Juno page returned 403).
- Synth Anatomy's page (as summarized) mentions "16 layouts" for the looper, while the manual says 8 layouts per project on the Erae 2. The manual is likely authoritative.

## Software concepts: layouts, elements, Erae Lab configuration, scales, MIDI/MPE per element, API zones, pages

### Takeaway
A **project** holds 8 **layouts** (on the Erae Touch, 4 projects of 8 layouts). A layout is a set of
non-overlapping rectangular **elements** on the 42 × 24 grid: Keygrid, Keyboard, Drumpad, Key,
Button, Fader 1D/2D, Spring 1D/2D, LivePad and API zone, plus pedals. Each element has a TUNE
panel (MIDI and CV) and a STYLE panel (colours and animation). Scales are per element or global,
with custom microtonal scales on MPE Keygrids. There are no "pages" inside a layout. Switching
layouts (N1-N8) is the paging mechanism.

### Cited Findings
- **Project structure:** 8 layout slots per project, up to 254 elements per layout, with one shared storage budget for the slots. The Erae Touch stores 4 projects (A-D) of 8 layouts each. The Erae 2 stores projects on its SD card and saves edits automatically. — [LAB](https://www.embodme.com/manual/erae-lab); [M2](https://www.embodme.com/manual/erae-2)
- **Element types ("Factory" palette):** Key, Keygrid, Keyboard, Drumpad, Button, Fader 1D, Fader 2D, Spring 1D, Spring 2D, LivePad and API zone. Pedal A/B inputs are configured below the canvas. User presets of elements are saved as `.eraebin`. — [LAB](https://www.embodme.com/manual/erae-lab)
- **Erae Lab canvas:**
  - Drag elements from the palette onto the 42 × 24 canvas. Elements can't overlap, and nothing is placed if there is no room.
  - Elements can be moved, resized, rotated, and copied with Alt-drag. Resizing a Keygrid, Keyboard or Drumpad adds or removes keys; Shift + resize changes the key size instead.
  - Lasso multi-select. "Mixed" is shown for values that differ across a selection.
  - A CC overlay shows each element's CC numbers. Duplicating an element in the same layout increments its CC and CV numbers.
  - Layouts are made on the computer in Erae Lab (macOS, Windows, Linux) and synced to the device over USB.

  — [LAB](https://www.embodme.com/manual/erae-lab)
- **TUNE panel:** MIDI output destinations (USB Device, MIDI A, MIDI B, USB Host), Channel, Root Note, Octave, Control Change and Control Voltage, varying by element type. **STYLE panel:** colour, orientation, style, key selection (for keyboards) and Finger Animation. — [LAB](https://www.embodme.com/manual/erae-lab)
- **Keygrid (isomorphic):**
  - Root and octave set the bottom-left pad (default C2, range C-2 to G8). Default scale Major, with 14 factory scales (no Chromatic). Key Width and Key Height default to 4 cells each.
  - Row offset: with "Show Offscale" on, it is in semitones (default 5, i.e. fourths); with it off, it is in scale degrees (default 3).
  - Each scale degree has its own style. Off-scale pads use an off-scale style, and the root uses the first degree's style.

  — [M2](https://www.embodme.com/manual/erae-2) (Keygrid section)
- **Keyboard ("Chroma Keyboard", piano style):** default octave 2, scale Chromatic (the scale only affects colouring), Key Width 4, PB range 12 (48 with MPE), Y-relative CC 74. — [M2](https://www.embodme.com/manual/erae-2)
- **Drumpad:** always chromatic, default root C1, key size 4, channel 1. Pads are coloured by chromatic position (C to B). — [M2](https://www.embodme.com/manual/erae-2)
- **Key:** a single expressive pad. Default note C3, with channel pressure, vibrato, PB range 12, and CC/CV outputs. — [M2](https://www.embodme.com/manual/erae-2)
- **Button:** sends a Note, Control Change, Program Change, CV or Tap Tempo message, momentary or latched (default off, note C2). — [M2](https://www.embodme.com/manual/erae-2)
- **Fader 1D:**
  - Absolute Y as a CC of 0-127.
  - Settings: Default Y 50 %, Center Y 0 %.
  - Optional Pressure and Motion CCs, and CV outputs.

  **Fader 2D:** independent X and Y CCs, with an "OffZone" style. **Spring 1D/2D:** glide back to the centre on release, with a Return time setting. Fader colours are Bar, Edge and Background. — [M2](https://www.embodme.com/manual/erae-2); [LAB](https://www.embodme.com/manual/erae-lab)
- **LivePad:** an Ableton session/mixer element. Embodme's "Erae2" Remote Script drives it with private messages, and clip colours follow Live. — [M2](https://www.embodme.com/manual/erae-2) Appendix C; [LOCAL] §1.2, §1.4
- **API zone:** a rectangle whose touches go to the host as SysEx and that the host draws into. Setup is in Appendix D of the Erae 2 manual. — [LAB](https://www.embodme.com/manual/erae-lab); [M2](https://www.embodme.com/manual/erae-2)
- **Custom scales (Scale Manager):**
  - A scale has a name (up to 31 characters), an octave ratio (default 2.0, range 0.5 to 4.0), and 1 to 128 degrees.
  - Modes: "Free ratio" or "Equal Division" (1 to 128 equal steps).
  - The root is set as a semitone offset (−24 to +24) or a frequency in Hz.
  - Scala `.scl` import and export. Up to 64 scales in Lab and 16 on the device. Templates include 24-TET and Carlos Alpha.
  - Custom scales play only on an **MPE Keygrid**: they are microtonal through pitch bend. "Use global scale" shares one scale across elements, while root and octave stay per element.
  - The Erae Touch has no custom scales (it falls back to Major).

  — [LAB](https://www.embodme.com/manual/erae-lab) (Custom Scales chapter)
- **Scale button (Erae 2):** opens the SCALE screen on the LCD for the selected keyboard. Hold it and touch another keyboard to select that one. A GLOBAL switch (Keygrid only) shares the scale. — [M2](https://www.embodme.com/manual/erae-2)
- **Glissando and tuning:** Tune Loc (Pad or Finger), In Tune Width 0-100 % (default 50 %) and Smoothing (default 3.5 ms), i.e. pitch snaps to the pad centre within a band. Vibrato is detected separately. — [M2](https://www.embodme.com/manual/erae-2)
- **Velocity curve (global):**
  - Four parameters: Threshold, Drive, Compand and Range, each in 20 steps.
  - The curve also shapes continuous pressure.
  - Sensitivity presets: XSensitive, Sensitive, Safe (default) and XSafe.

  — [M2](https://www.embodme.com/manual/erae-2)
- **Step sequencer (firmware 2.1.0, also on the Erae Touch):**
  - Surface split into a Live zone (left 7 columns), a Grid (32 columns) and a Launcher (right 3 columns, 8 pattern slots). "Swap Sides" mirrors it.
  - 8 patterns per layout, up to 256 steps, shown 32 at a time; Sequencer + drag scrolls, Sequencer + Plus/Minus zooms.
  - Keyboards show one semitone per row. A note is an amber head with a tail: the head brightness shows velocity, and notes brighten as the playhead crosses them.
  - In-scale keyboards store scale degrees.
  - Editing: drag to draw a note, tap a head to delete it, drag vertically for velocity, drag horizontally for the expression curve, and use a two-finger box selection.

  The Erae Touch's sequencer is keyboards only, with 4 patterns of up to 64 steps. — [M2](https://www.embodme.com/manual/erae-2); [Gearnews](https://www.gearnews.com/?p=234351)
- **Looper (Erae 2):** one looper per layout, recording polyphonic XYZ gestures with overdub. Mute, unmute and clear with Stop / Play-Rec / Return + N1-N8. A loop can be bounced to sequencer notes. **Arpeggiator:** rate 1/32 to 1/1 or "Pressure" (harder means faster); styles Up, Down, UpDown, UpAndDown and Random; octaves 0-8; quantized to the clock. — [M2](https://www.embodme.com/manual/erae-2); [Synth Anatomy](https://synthanatomy.com/2024/02/embodme-erae-ii-redesigned-mpe-touch-controller-for-the-modular-world.html)
- **File formats:**
  - Projects: `.erproj`, `.eraeproject` or a folder.
  - Layouts: `.eraebin` and legacy `.emk`.
  - On Linux, the projects are in `~/.local/share/Embodme/EraeLab/projects`.
  - The format is undocumented.

  — [LAB](https://www.embodme.com/manual/erae-lab); [LOCAL] §1.2
- **Typical user layouts:** an 8×8 drum grid, an 8-channel mixer, and an MPE keyboard with slide and pressure zones. — [Gearnews](https://www.gearnews.com/?p=234351). Users also build LinnStrument-style 2×2-cell grids, clip launchers and four XY pads. — [KVR](https://www.kvraudio.com/forum/viewtopic.php?p=8518739)
- **Erae Sound:** Embodme's synth engine, which runs inside Erae Lab with preset layouts that can be edited on the canvas. Bonedo rated it 4/5 but called it relevant mainly for the Erae 2. — [LAB](https://www.embodme.com/manual/erae-lab); [Bonedo](https://www.bonedo.de/artikel/embodme-erae-sound-test/)

### Inferences
- The element model maps directly onto a clone:
  - a layout is a list of `{kind, rect, tune, style}`;
  - keys are sub-rectangles of a keyboard element (key size in cells);
  - elements own a finger from touch-down to release.

  The most valuable elements to copy first are Keygrid (isomorphic, with semitone or degree row offsets), Drumpad, Fader 1D/2D with spring return, Button, and API zone (host-drawn).
- The Erae offers "row offset in degrees" when off-scale notes are hidden. That is the same idea as the Push's "in-key" layout, which DrivenByMoss's scale code already implements.
- The sequencer layout (Live | Grid 32 | Launcher 3 columns on 42 columns) shows how the 42-column width was chosen around a 32-step grid.

### Gaps
- The full list of the 14 factory scale names wasn't extracted.
- The exact animation parameters and the button styles weren't fully extracted.
- The Erae Lab file format is undocumented.
- There is no "pages" concept within a layout in either manual, as far as the fetched text shows.
- I found no documented support for keyboard splits beyond placing several elements side by side, each with its own channel.

## Visual feedback: notes, roots, pressed keys, other notes, LED feedback from the DAW

### Takeaway
Native elements draw themselves from the firmware's own state:
- keys are coloured by scale degree (the root uses degree 1's style) with selectable gradient styles;
- touches trigger an intensity shift and an animation (Glow, Ripple, Halo or Color Morph).

The Erae 2 **does not light native keys from incoming MIDI notes**: Note On, CC, Program Change and Pitch Bend are "not recognized". So there is no DAW note echo or "other channel's notes" display on native elements. All host-driven LED feedback goes through the SysEx API (API zones and plugin surface), apart from Ableton's private LivePad protocol.

### Cited Findings
- **Key styles:** Solid Color, Linear Gradient, Circular Gradient, Rectangular Gradient and Edge Color. Scale-aware keyboards colour keys by scale degree, so the root and in-scale notes stand out. Drumpads are coloured by chromatic note class. — [M2](https://www.embodme.com/manual/erae-2) ch. 13; [LAB](https://www.embodme.com/manual/erae-lab)
- **Colour picker:** a hue ring, a triangle, a Hex field and 8 swatches. — [LAB](https://www.embodme.com/manual/erae-lab)
- **Pressed keys:** a touch produces an intensity shift (set in Erae Lab) and fires any click animation. "Press feedback comes from touch detection, not from MIDI output." — [M2](https://www.embodme.com/manual/erae-2) ch. 13; [LOCAL] §1.2
- **Animations:** triggered on Click, Slide or Release. The shapes are Glow, Ripple, Halo (Slide only) and Color Morph. The colour is "From Element" or "Set", with Speed, and Amount for Color Morph. — [M2](https://www.embodme.com/manual/erae-2) ch. 13
- **Incoming MIDI:** the MIDI implementation chart (Appendix B) recognizes Clock, Start/Stop/Continue and SysEx. Note On/Off, CC, PC and Pitch Bend are not recognized. — [M2](https://www.embodme.com/manual/erae-2) Appendix B
- **Fader feedback:** native faders show their own touched value (Bar, Edge and Background colours). Because incoming CCs aren't recognized, they can't follow a DAW value. That is why the earlier research proposed API-drawn faders for DBM. — [M2](https://www.embodme.com/manual/erae-2); [LOCAL] §3.1
- **Sequencer and looper feedback:**
  - Notes brighten as the playhead crosses them.
  - The N1-N8 switches glow dim violet and brighten when their layout's loop or sequence plays notes. A muted loop shows red.
  - The active layout is lit white. Play/Rec is green while the clock runs and red while recording.

  — [M2](https://www.embodme.com/manual/erae-2)
- **User criticism (Erae Touch):** one user called the lack of touch-placement feedback (finding keys without looking) "a deal breaker" for live use. — [KVR](https://www.kvraudio.com/forum/viewtopic.php?p=8518739)
- **LivePad:** the only native element with DAW feedback (clip colours from Live), through private messages from the Ableton Remote Script. — [M2](https://www.embodme.com/manual/erae-2) Appendix C; [LOCAL] §1.2

### Inferences
- A touchscreen clone can do better than the Erae here. It should accept incoming notes (from the DAW or from other channels) and light the matching keys in a separate "echo" colour, as the Push and LinnStrument do. The Erae shows only local touches.
- The styles to replicate cheaply are per-degree colours, root and off-scale styles, a press intensity shift, and ripple/glow animations.

### Gaps
- I found no documentation that the Erae Touch ever lit keys from incoming MIDI. The Erae 2's chart rules it out for native elements.

## The Erae API / SysEx: drawing to the LEDs and receiving raw touches

### Takeaway
The API is publicly documented: Appendix D of the Erae 2 manual, the "ERAE API V2" PDF, and a Python example on GitLab. The host enables a "finger stream" (per-finger click, slide and release with float32 x/y/z, bitized into 7-bit SysEx) and draws into rectangular API zones with Clear, SetPixel, DrawRectangle and DrawImage. Newer (beta) firmware adds "plugin surface" sessions that take over the whole 42 × 24 surface without a layout.

### Cited Findings
- **Header:** `F0 00 21 50 00 01 00 02 01 01 04 <sub> … F7`. `00 01 00 02` is the Erae 2 and `00 01 00 01` the Erae Touch. — [M2](https://www.embodme.com/manual/erae-2) Appendix D; [API](https://gitlab.com/embodme/erae_api_sysex/-/blob/main/Erae_API_V2.pdf); [LOCAL] §1.3
- **Commands:**

  | Sub | Command |
  | --- | --- |
  | `01` | StartFingerDataStreaming (with a reply prefix of up to 16 bytes) |
  | `02` | End |
  | `10` | ZoneBoundaryRequest |
  | `20` | Clear zone |
  | `21` | SetPixel (7-bit RGB) |
  | `22` | DrawRectangle |
  | `23` | DrawImage (bitized 8-bit RGB with an XOR checksum) |
  | `7F` | VersionRequest |
  | `30`-`33` | Plugin surface Open / Show / Heartbeat / Close |
  | `40`-`43` | Session drawing |

  — [M2](https://www.embodme.com/manual/erae-2) Appendix D; [LOCAL] §1.3
- **Finger stream:**
  - Message: `F0 <prefix> act zone fid[10] xyz[14] chk F7`.
  - `act` is 0 click, 1 slide or 2 release; `fid` is a uint64 finger ID.
  - x and y are zone-local cells with the origin at the bottom left, and z is pressure ≈ 0..1, each a little-endian float32, bitized 7 → 8 bytes.
  - No velocity is sent; it has to be derived from z.

  — [M2](https://www.embodme.com/manual/erae-2) Appendix D; [LOCAL] §1.3, §3.1
- **Limits:**
  - Incoming SysEx is limited to 8 KB.
  - DrawImage is silently dropped on a size or checksum mismatch.
  - [API] recommends at most 32 pixels per image message, and a full-surface image is about 3.5 KB.

  — [LOCAL] §1.3
- **Plugin surface (beta):**
  - Up to 4 sessions with 42 × 24 buffers; only the visible one gets touches.
  - 2 s lease with a heartbeat every 500 ms.
  - A layout switch on the device takes the surface back (Focus off).
  - Detect support by sending Open and treating no answer within 500 ms as "not supported".

  — [M2](https://www.embodme.com/manual/erae-2) D.9; [LOCAL] §1.3
- **Transport:** the main USB MIDI port ("Erae 2 MIDI"). Older Erae Touch firmware used a third MIDI port. In MIDI 2.0 mode, Linux can corrupt SysEx longer than 6 bytes. — [M2](https://www.embodme.com/manual/erae-2) D.1; [LOCAL] §1.2-1.3
- **Code examples:**
  - Embodme's Python example (python-rtmidi, OpenCV) is at [GitLab erae_api_sysex](https://gitlab.com/embodme/erae_api_sysex). A forum user notes it also needs python-osc and uses it to bridge to Max. — [Embodme forum](https://embodme.freshdesk.com/support/discussions/topics/80000664838)
  - The Python example has a reply-offset bug. — [LOCAL] §1.3
  - A Cycling '74 poster said nothing in Max handles the Erae SysEx natively. — search summary of the Embodme and Cycling '74 forums
  - SP-Tools (Max) has Erae Touch support. — [Embodme forum](https://embodme.freshdesk.com/support/discussions/topics/80000658311)
  - A Bitwig developer found that the Erae 2's SysEx ID differs from the Touch's, and Embodme then updated the API doc in the manual. — [Embodme forum](https://embodme.freshdesk.com/support/discussions/topics/80000664838) (snippet only, behind a login)
- **Host load:** a Bitwig JS clip-launcher author reported that the high-rate finger SysEx floods the host ("hundreds of flush calls"). — [KVR](https://www.kvraudio.com/forum/viewtopic.php?p=9089558)
- **Existing DAW integrations:** the [BeneathClouds/erae-touch](https://github.com/BeneathClouds/erae-touch) Bitwig extension handles MPE note input only and doesn't use the API. DrivenByMoss has no Erae support. — [LOCAL] §1.4

### Inferences
- A touchscreen clone that speaks the plugin-surface subset of this protocol (over a socket or virtual MIDI) would let one host implementation drive a real Erae 2, the planned simulator and the tablet. [LOCAL] §4 already proposes this, with extensions for labels and zone declarations, which the Erae lacks.

### Gaps
- The finger-stream rate isn't documented.
- The plugin surface's firmware availability isn't documented (it appears only in the beta manual).
- Embodme's plugin-surface reference client isn't public.

## MPE handling: zones, pitch bend range, dimension mapping, MIDI 2.0

### Takeaway
Per keyboard element, MPE uses the lower zone (master on channel 1) or the upper zone (master on
channel 16), with 1-15 member channels and a pitch bend range of 48 (12 without MPE). X maps to
pitch bend (with glissando and in-tune snapping), Z to channel or poly pressure, and Y to CC74
(relative or absolute). No MPE Configuration Message is sent. MPE goes to a separate USB port. A
MIDI 2.0 USB mode exists but is off by default and not recommended for DAW use.

### Cited Findings
- **Zones:** MPE Master Channel 1 gives the lower zone (members from channel 2 upward); Channel 16 gives the upper zone (members from channel 15 downward). "Nb channel" sets 1-15 members. Turning MPE on sets PB range 48 and 8 members; turning it off sets PB 12 and channel 1. — [M2](https://www.embodme.com/manual/erae-2); [LAB](https://www.embodme.com/manual/erae-lab)
- **Dimension mapping:**
  - Pressure: Channel or Poly aftertouch, with Min and Max (0-127) and a Release time.
  - Slide: CC74 through the "Y rel" slot or "Sound Brightness (CC 74)", with Y Absolute or Y Relative gestures.
  - X: pitch bend, with glissando (Tune Loc Pad or Finger, In Tune Width, Smoothing) and vibrato.
  - Faders can add Pressure and Motion (speed) CCs.
  - Other options: 14-bit CC, RPN and NRPN.

  — [M2](https://www.embodme.com/manual/erae-2); [LOCAL] §1.2
- **Configuration messages:** no MPE Configuration Message and no pitch bend range RPN is sent. The synth's range must be set to match. — [M2](https://www.embodme.com/manual/erae-2) Appendix B (manual (de) p. 149-150); [LOCAL] §1.2
- **Ports:** MPE elements send only on "Erae 2 MIDI (MPE)" ("MIDIIN2 (Erae 2)" on Windows). Non-MPE elements and the API use "Erae 2 MIDI". The Erae Touch firmware 1.3 (Nov 2022) introduced separate MPE and non-MPE USB outputs. — [M2](https://www.embodme.com/manual/erae-2); [KVR](https://www.kvraudio.com/forum/viewtopic.php?p=8518739)
- **MIDI 2.0 (Erae 2):**
  - A Settings row reads "MIDI 2.0: OFF (reboot to enable)", and toggling it reboots the device.
  - High-resolution values need MIDI 2.0 support in the device, the OS and the software.
  - "Most DAW users should leave MIDI 2.0 off unless instructed by Embodme."
  - On Linux, MIDI 2.0 mode can corrupt API SysEx.

  — [M2](https://www.embodme.com/manual/erae-2); [LOCAL] §1.3
- **Erae Touch and MIDI 2.0:** a 2020 KVR thread was titled "All-around MIDI 2.0 controller?", but the fetched page contains no MIDI 2.0 confirmation. — [KVR](https://www.kvraudio.com/forum/viewtopic.php?p=8518739)
- **Polyphonic aftertouch** is listed as a feature in reviews (the Poly pressure option). — [Gearnews](https://www.gearnews.com/?p=234351)

### Inferences
- A clone should copy the per-element MPE settings:
  - lower or upper zone, member count, PB range 48;
  - Z mapped to channel or poly pressure, Y to CC74 (absolute or relative);
  - glissando with in-tune snapping.

  It should improve on the Erae by sending the MCM and the PB range RPN, which the Erae omits.
- "Y relative" (CC74 starting at 64 from the touch-down point) is the friendlier default for small touchscreen cells.

### Gaps
- I couldn't confirm whether the Erae Touch ever shipped any MIDI 2.0 mode.
- Which MIDI 2.0 messages (per-note pitch bend, 32-bit values) the Erae 2 sends in MIDI 2.0 mode isn't documented in the fetched text.
