# ease-mpe: status

**Where to pick up (2026-12-27):**
- **Embedding in zynthian's Qt UI** (branch `embed-view`, 0.9.0, libeasempe 2.3.0;
  EMBEDDING.md "EaseView", "GridHost from other threads", "Several hosts"): `EaseView` (QML), the
  playing view split out of Main.qml (the keygrid, the pads or the remote surface with the rings,
  the calibration, the touch debug view, the geometry for the native transform, `active`); the
  standalone is one EaseView with its chrome. `GridHost.snapshot()` (lock-free, seqlocked, from
  any thread) and `post_key` / `post_button` / `post_knob` / `post_ring` / `post_ring_key`
  (thread-safe, written at once; a post is one more holder of a key as a finger is), every ring
  write under the host's producer lock; `easempe_remote_grid_post` takes EV_KEY (2.3).
  `Instrument.set_grid_host(host)` / `EaseBridge(own_grid=False).set_grid(surface)`: several
  hosts in one process, the native engine writing for the shown one (the hand-over on a switch).
  For zynthian's DBM controller (snapshot / posts from its thread) and its view per norns chain.
- **The control socket on the combined view** (branch `ctl-surface`): in `--mode grid` `cell`
  (and `tap` / `down` / `move` / `up` / `glide` with a cell, `x`/`y` or the view's `px`/`py`)
  press the client's keys the way a finger does; `button`, `ring_key` (tap with `ms` or hold with
  `down`), `knob`, `ring` press and turn the other parts (0-based; `surface_parts.Parts.press` /
  `turn`: the gestures' writer, the engine's post while it has the ring); clear errors (no
  client, not offered, hidden, out of range); `dump` has `remote_surface` (client, state,
  features, held, LED levels and rings read now, the display's frame, the layout, `now_ns`);
  `screenshot_display` (the window's, offscreen too); the replies' `time_ns` (the event's) for
  latency; `ease-mpe-ctl cell 3 4 --ms 100`, `button 1`, `knob 2 3`, `ring 0 128`. Headless, the
  view is laid out as 1280 × 800 so the parts are reachable. For automated runs against a real
  headless norns (norns-noodles' VM).
- **The combined surface view** (branch `norns-view`; CONTROL_SURFACE_PLAN.md §2, §10, phase 4):
  `--mode grid` shows what the client offers: the grid, norns' screen (norns_host.display,
  optional at runtime; GRAY8 / ARGB32 as textures), K1–K3 and E1–E3 in norns' order beside it, the
  arc's rings (phase 4: circular drag, 1024 ticks a turn, fine 1/8 with a resting finger, the
  centre key). `surface_layout.py` (a strip on top or at the side, the rings in the strip, right
  of the grid or under it; the arrangement with the largest grid keys), `surface_parts.py` (the
  gestures; knobs: circular, vertical in the centre, fine 1/4), `RemoteSurface.qml` (the display
  rendered only on a new frame or a resize: about 0.7 ms a frame at 390 × 195 on the development
  machine), the bar's Screen / Controls / Arc (state version 12), the host flags of every part,
  STARTING greys and dims. Native: libeasempe 2.2.0 `easempe_remote_grid_post` (the parts'
  events through the engine while it has the ring; the held buttons and ring keys kept by it;
  byte parity with the Python host), the samples of a touch outside the grid without
  `EASEMPE_SAMPLE_GRID` (the parts take them). **Not yet on the Duet, not yet with a real
  norns.**
- **Surface layout 1.1** (branch `surface-v1.1`; CONTROL_SURFACE_PLAN.md §10): buttons, knobs and
  a display appended to `easempe_surface.h` (280192 bytes; a 1.1 side refuses 1.0 files):
  EV_BUTTON / EV_KNOB, the held-buttons mask before every button event (cleared on RESET), the
  controls block (names, modifier, LED, steps per turn), the display's descriptor (ND, gray8,
  ARGB32; the resources path) and its double buffer (a lock per buffer, `which` and `frame`). The
  Python reference and the tests (a 200000-frame two-thread display test) follow. No UI yet;
  next the norns view.
- **Input gate** (branch `input-gate`; NATIVE.md "The input gate"): on the Duet under niri,
  ease-mpe fullscreen on another workspace kept playing from touches meant for zynthian (evdev
  past the compositor). Now the device plays only while the window is active (Qt) and, under
  niri, focused on its output's active workspace with the overview closed (niri's event stream
  in a thread; a niri restart falls back to Qt and reconnects); closing is debounced 50 ms,
  releases the held notes with the rest values, lifts the remote grid's keys and keeps the
  calibration and the debug view's samples free of device touches; fingers down across the
  reopening wait until they lift. Status line "Input paused (reason)", `--no-input-gate`, host
  API `Instrument.set_input_active(active, reason)`. No C change. **Not yet seen on the Duet.**
- **Remote grid** (branch `control-surface`, phase 2 of doc/CONTROL_SURFACE_PLAN.md):
  `--mode grid` hosts a client's monome-like grid through the shared memory of
  `easempe_surface.h`: discovery in `$EASEMPE_SURFACE_DIR` / `$XDG_RUNTIME_DIR/ease-mpe`, the
  claim (one host per client), heartbeats, "waiting for <client>…", a restarted client found
  again, the size offer; square varibright keys (the LEDs one texture, redrawn only on a change),
  labels, groups, the client's title; touches → key events with **sliding by default** (the
  user's decision; `--no-grid-slide` keeps a finger on its key, perhaps for small screens),
  several fingers, no MIDI (the native engine quiet, its device touches passed on from the
  sample ring). `ease-mpe-grid-demo` is a test client (a step sequencer, about 30 LED changes a
  second). Settings `grid_client`, `grid_slide`, `grid_labels`, `grid_size` (state version 11).
  Measured offscreen at 1920 × 1200, 16 × 16 keys changing at 30 Hz: 0.09 ms per UI tick, one
  redraw per change. **Phase 3** (branch `surface-native`): with the native engine its thread
  writes the key events (`easempe_set_remote_grid`; byte parity with the Python host, the
  hand-over with one writer at a time; a fed frame reaches a sleeping client in about 12 µs,
  median); a client whose process is gone lapses at once (`kill(pid, 0)`). **Not yet seen on
  the Duet** nor with norns (norns-ease's side is the norns-noodles session's, plan §7). Next:
  phase 4 (the arc).
- **Tunings** (branch `tunings`, not merged, not played yet; README "Tunings"): `--tuning`
  retunes the 12 keys on every surface through each note's initial bend (MPE): built-in just
  5-limit, Pythagorean, quarter-comma meantone, Werckmeister III, Kirnberger III, maqam Rast and
  Bayati; Scala `.scl` files (`--tuning FILE`, `~/.local/share/ease-mpe/tunings/`), the root
  (`--tuning-root`, default the tonic), the concert pitch, the cents on the labels; new scales
  24-TET, 31-TET, harmonics 8-16, any Scala file as a scale. Host API `Instrument.set_tuning`
  (raw cents or Scala text; saved, state version 9), ctl `tunings` / `tuning`. No C change (the
  tuned pitches go in the table's float notes and the pads' detune); parity variants on every
  surface. Open: playing it; `.kbm` keyboard mappings; zynthian pushing its scales.
- **Glide steps** (branch `tunings`, after the tunings; README "Glide steps"): `glide_quantize`
  off / scale / semitone / quarter / sixth / edo:N / tuning / tuning:NAME (built-in `shruti 22`),
  `glide_magnet` (1 hard .. 0 continuous, a dead zone for vibrato), `glide_slew_ms` (on the event
  times); the keygrid's glide, the pads' bends, the feathers. C: `easempe_table.glide` in the
  reserved space (ABI 2, sizes kept), byte parity with explicit times on every surface. State
  version 10. Open: playing it (which magnet / slew feel right on the Duet; whether a stopped
  finger mid-slew needs a timer).
- **Thunder layout** (branch `thunder`, not merged, not played yet): `--mode thunder`, the layout
  of the Buchla Thunder overlay for the Sensel Morph (README "Thunder layout"): 34 polygon keys
  measured from the overlay's "Default Note Numbers" picture, letterboxed (586:340); the feathers
  as slides (CC74 0 at the hatched end, 127 at the far end; `--thunder-feather-bend` across), the
  keys' distance → CC74, the hexagons A / B as XYZ controllers (CC 16-18 / 19-21, Z from the Z
  mapping), the function buttons as momentary CC 22-29, the programmer's bar + 1..9 selecting
  nine presets (1 default notes MPE, 2-4 C pentatonic / D dorian / C whole tone, 5 controllers, 6-9
  as 1-4 in channel mode; saved; state version 8). C: polygon pads and controller pads through
  `easempe_table.pad_extras` in the reserved space (ABI 2, sizes unchanged per data model);
  byte parity Python / C (scripted, presets, fuzz), clang size checks for 64/32-bit, a GUI test,
  offscreen screenshots. Open: playing it on the Duet; whether CC74 should run the other way along
  the feathers; the note names use C4 = 60 (the overlay's picture C3 = 60).
- **Rendering on weak GPUs** (the Duet: "super slow even with rings off" in thunder): the cost
  was not the GPU but the UI thread. Every touch tick (16 ms) the pan's slap check read
  `engine.pads` twice per pad, and each read converts the whole Python list (the thunder's 34
  pads with vertices) to JS: 37 ms per tick on the desktop (offscreen 22 fps; handpan 3 ms).
  Now PadSurface reads `engine.pads` once per layout, the pads and cells bind the new
  `litRevision` (only when lit cells change, not per finger move), and the static part (the
  panel, the pan, the hands' patches, the pads and their labels) is one cached layer (4x MSAA,
  `Shape.GeometryRenderer` instead of CurveRenderer), drawn again only when a pad lights; the
  touches draw live on top (their dashed outlines stay CurveRenderer: few, curved). Thunder, 3
  fingers moving: tick 37 → 1.4 ms, 22 → 125 fps offscreen; desktop GPU 28 → 119 fps (vsync).
  `PadSurface.showPanel` (default true): false drops the thunder's rounded panel (zynthian
  embedding; with `theme.background: "transparent"` nothing is drawn behind the keys).
  Open: confirm on the Duet.
- **Played on the Duet (2026-12-22):** hands, the rotation and the calibration work (calibration
  confirmed by the user). **Open, for later: the stacking of the rows.** With the default fan
  (2.0) the rows hang like branches of a V and leave a large empty triangle between the hands at
  the bottom (screenshot of the user's 3-row chromatic setup); the rows should interlock better.
  The expression rings could be a bit smaller (user: "can be tweaked later").
- **Hands** (branch `touch-debug`, the user's idea from the handpan): `--mode hands`, an
  ergonomic in-key layout of two mirrored five-finger clusters per row (fingertip fields:
  index, middle, ring on an arc, the little finger lower and out, the thumb lower and in), 1..4
  rows (default 3) stacked from the bottom. Options to try (settings bar and CLI, saved; state
  version 7): `--hands-assign consecutive|mirror|mirror-symmetric`, `--hands-row-offset
  octave|fifth|fourth|N`, `--hands-rows`, `--hands-size` (shrunk to fit), `--hands-rotate`,
  `--hands-spread` (the gap between the hands), `--hands-row-fan`, `--hands-arc`, `--hands-thumb`,
  `--hands-hit-scale`, `--hands-show-degrees`. Microtonal scales via a per-field detune
  (`easempe_pad.detune` in the former reserved field; ABI 2). **Played on the Duet
  (2026-12-22):** "looking good; the hands could be more rotated towards each other, much space
  between the thumbs". Since then: the hands turned towards each other (default 20°), the
  thumbs side by side in the highest row (gap 0.3 pitches), the rows in a V (fan 2) so they
  interlock (1280×800: 74 px fields with 3 rows, 63 px with 4; before 70 / 53), and the
  **calibration** ("Calibrate", `ease-mpe-ctl calibrate`): little finger, middle finger and thumb
  held still a second; the hand's size, turn and thumb in mm (evdev resolution or screen DPI),
  saved, "Reset"; a calibrated hand keeps its size, the rows that don't fit are left out (status
  line); nothing plays meanwhile (native: the engine disabled, the touches from its sample ring).
  Checked: layout (symmetry, gaps, no overlaps, fit), notes, hit tests, the calibration (roles
  in any order, either hand, turns, mm, persistence, reset, timeout, no MIDI on both paths), byte
  parity Python / C with the new geometry, a GUI test with real touch events, offscreen
  screenshots at 1280×800. **Not yet played on the Duet: the turned layout and the calibration.**
  The Duet's saved settings.json holds the first version's `hands_spread` 1.6 (then the thumbs'
  centre distance, now the gap): set it to 0.3 there.
- **Touch debug view and expression mapping** (branch `touch-debug`): key D / "Debug" /
  `--touch-debug [overlay|panel]`: the raw contact values per finger over the last seconds
  (pressure, touch major / minor, area, widths, orientation, position; the pads' distances, the
  cell position; Z, velocity, CC74, ...), statistics and a histogram, the strike's and the 300 ms
  value, the mapping's input range as draggable lines, a mapping editor; `--touch-debug-replay`
  plays an `ease-mpe-touch-probe --csv` recording. The mapping (`expression.py`, `--map
  SOURCE:TARGET[:MIN-MAX][:curve=][:out=][:smooth=][:strike]`): the velocity's curve and output
  range, the sources minor and area, and Z (continuous) to channel pressure, CC74 or a CC, with a
  low-pass; in Python and C, byte parity tested; state version 4 (defaults off). libeasempe still
  ABI 2: the expression in the table's reserved space, `easempe_touch_ex`, the sample ring
  (`easempe_set_sampling`, `easempe_read_samples`). Checked: C tests (also ASan/UBSan), all
  Python tests, parity of the mappings (fuzz, evdev replays with ramps, the app with the view
  shown), offscreen screenshots at 1280×800 (keygrid and handpan overlay, the panel). **Played
  on the Duet (2026-12-21):** pressure and area both continuous (the pressure smoother, lagging);
  the user's mapping `area:z:50-90:curve=1.4:out=0-127:smooth=80`; native SCHED_FIFO 60, JACK 75.
  After it: the plots' y axes follow the values (auto / fixed / full; the area ran 0..255²), the
  curve entry takes "1.4" and "1,4" and applies while typing, the preview over the plot's range;
  the app saves its settings (`~/.config/ease-mpe/settings.json`, `--settings`, `--no-save`,
  `--reset-settings`); SIGUSR1 never ends the app (without `--dump`: `$XDG_RUNTIME_DIR/
  ease-mpe-state.json`); `--control auto` (the keeper and ease-mpe-session pass it) and
  `ease-mpe-ctl settings|dump|set K=V` over SSH. Then the **expression rings** around each
  touch (Z, CC74, the extra CC, the bend's arc, the velocity's flash; up to two pad radii or a
  cell; "Rings" / "Values", `--[no-]touch-rings`, `--[no-]touch-ring-labels`, display-only:
  held notes stay; state version 5), the markers a fixed pool of items. Not yet seen on the
  Duet: these last changes, the X1 Yoga.
- **Handpan hit areas** (branch `handpan-hit`, after playing 0.4.0 on the Duet: edge hits got
  lost): active areas larger than the drawn fields (`--handpan-hit-scale 1.35`,
  `--drum-hit-scale 1.25`), overlaps to the nearest field in its radii, the shoulder, then the
  nearest within `--handpan-hit-max 1.8`; the edge's expression a fixed margin outside the drawn
  fields (`--pad-timbre-margin 0.025` of the shorter side, about 3 mm on the Duet), the curve
  and the margin in the settings bar; a larger pan and fields, bottom notes big on an arc beside the pan
  (portrait: below / above), `--handpan-fill`, `--handpan-show-hit`; still ABI 2 (reserved
  space), state version 3. **Not yet played on the Duet.**
- **Drums and handpan** (branch `drums-handpan`, 2026-12-21): `--mode keygrid|drums|handpan`
  (the MIDI mode is now `--midi-mode`), `pads.py`, `PadSurface.qml`, the settings bar's "Play";
  the distance from the pad centre → CC74 (optionally velocity, an angle CC, a bend); handpan
  scales (D Kurd, Celtic Minor, Integral, Hijaz, Pygmy, Amara, Equinox, Kurd 12, custom), the
  zigzag, bottom notes, the slap shoulder; libeasempe **ABI 2** (soname `libeasempe.so.2`) with
  the pads in C; the state version 2. Checked: C tests (also ASan/UBSan, warning_level 3), the
  Python tests, byte parity for the pads (scripts, fuzz, the app headless and offscreen),
  offscreen screenshots at 800×480 and 1280×800. **Not yet played on the Duet.**
- **The fullscreen fix and the start helper** (same branch): `screenfit.py` (niri IPC
  fullscreen, else window mapping or the Qt touch fallback), `ease-mpe-session`, the JACK
  callback's scheduling in the stats and the status bar (doc/NATIVE.md "Fullscreen", "Starting
  it from SSH").
- **First Duet run (2026-12-20, ease-mpe 0.3.0 from packages, zynthian's niri session):**
  - `--native-device auto --rotation 90` matched the touches under niri's output transform 90
    (scale 1.5, logical 1280 × 800) once the window was fullscreen;
  - niri left the window a 640 × 800 tile although the app asked for fullscreen (zynthian's
    window rule opens other apps floating, and its workspace helper toggles fullscreen on new
    windows, which can undo the app's own): the touches were mapped to the whole screen, the grid
    to half of it, until `niri msg action fullscreen-window --id N`; now the app does that itself;
  - started from SSH the process ended with the session unless started with `setsid`; and it got
    no realtime priority (the SSH login has RLIMIT_RTPRIO 0, the kiosk session and the user's
    systemd manager 95): JACK logged xruns "client = ease-mpe was not finished". The user was
    added to `input` after the kiosk session started, so only the SSH login can read
    `/dev/input` until the session restarts;
  - JACK MIDI to AMYX Modal Synth and Surge XT works (`--jack --jack-connect`).
- **Phase 1 (the MPE grid MVP) is done** (on main since 2026-12-20): the `ease_mpe` package
  (scaler, mapper, voices, MPE out, instrument, touch, ALSA, control socket), the QML play mode
  (KeyGrid filling the window, the settings bar, the MIDI monitor), the headless test path
  (`--no-gui`, offscreen screenshots, `--touch`, `--dump`, `--control`, `--midi-out-file`) and
  the unit tests (`python3 -m unittest discover -s tests -t .`). Pipeline and expression design:
  [ARCHITECTURE.md](ARCHITECTURE.md); usage: the README.
- Checked: unit tests, offscreen runs with scripted touches (screenshots looked at), a live ALSA
  run into `aseqdump` (MCM, bend ranges, note with initial expression, bends, CC74, note offs).
  **Not yet checked on a real touchscreen** (the Duet, the X1 Yoga) nor with a synth by ear.
- **The library split is done** (branch `library-split`, 2026-12-20): the Qt-free core with an
  injectable MIDI output (`MidiOut`, 0-based channels), the output modes `mpe` and `channel`
  (zynthian's MPE answer: `send_config`, explicit / excluded member channels, the rest values
  before every Note On), `apply_channel_mode` for zynthian's final `mpe_input_mode` dict (master
  None: no master channel; `shared` members avoided; channel None: `playable` False), the versioned
  state (`to_dict` / `from_dict`), listeners, the lock for other threads; the QML module with
  `EaseTheme` and KeyGrid's documented API; `pyproject.toml` with console scripts, the desktop
  file and icon; `examples/embed_minimal.py` (run offscreen by a test) and
  `examples/zyncore_midi_out.py`. API and the zynthian sketch: [EMBEDDING.md](EMBEDDING.md).
  Checked: unit tests (also in an unpacked sdist with a clean environment), the wheel unpacked
  into a scratch directory running from outside the checkout (finds its QML), offscreen
  screenshots at 800×480, 1280×800 and 480×320.
- **The native realtime path is done** (branch `native-lib`, 2026-12-20): `libeasempe` in C
  (`native/`, meson, soname `libeasempe.so.1`, `easempe.pc`): its own SCHED_FIFO thread reading
  the touchscreen through evdev (read-only, no grab; protocol B, kernel timestamps, SYN_DROPPED
  resync, hotplug retry, autodetection), the playing model ported from the Python one on a
  table Python computes, a JACK MIDI port `ease-mpe:mpe_out` with frame-stamped events (one
  period of constant latency) through a lock-free ring, a byte sink, a seqlock state for the UI;
  the ctypes binding `ease_mpe/native.py`, `Instrument.attach_native`, the bridge's
  `nativeInput` / `setGridGeometry` / `setScreenActive`, the app's `--native`,
  `--native-device`, `--jack`. Bulk releases now send the rest values after the Note Offs (both
  paths), and `reset()` CC123. Doc: [NATIVE.md](NATIVE.md). Checked: C unit tests (also under
  ASan/UBSan and TSan), the JACK test against PipeWire's JACK, the byte-for-byte parity tests,
  the app headless and offscreen with and without the library. **Not yet checked on the Duet**
  (the transform with the compositor's rotation, permissions, the feel).
- **Next:**
  - the zynthian screen (`zynqt/screens/keygrid.py`, the qt6-port session) on top of
    EMBEDDING.md; open there: where the per-chain state lives, the settings sheet, whether the
    expander takes the grid's notes as UI events as expected;
  - packages for Arch and Nura (device-testing session) from `pyproject.toml` and `data/`;
  - the native path on the Duet: `--native-device auto --fullscreen --rotation ...`, the
    rotation and calibration against the compositor's, SCHED_FIFO limits, the udev rule;
    zynthian: the screen attaches the engine, the electra-engine session routes `mpe_out`;
  - play it on the Duet / X1 Yoga (Wayland): touch ids and positions from MultiPointTouchArea, the
    feel of the in-tune band (default 0.3 of a cell) with the Duet's 0.7 s touch-down lock, the
    default grid size for 10" (12 × 6), the top bar's size for fingers;
  - with Surge XT / Vital: MPE pickup of the MCM and the ±48 range;
  - phase 2 (PLAN.md §4): elements and layouts (keyboard, drum pads, faders, XY), several layouts,
    the edit mode, the echo of incoming notes (brings back the ALSA reader), Scala `.scl`.
- Open ideas, not decided: a poly-aftertouch output mode for synths without MPE (the output's
  `poly_pressure` is there); "quantize hold" (LinnStrument: slew to the nearest centre when the
  finger rests, for narrow vibrato without a band); slide-in of a touch that lands outside the
  grid; a split (two zones).
- **Test devices:**
  - Lenovo Chromebook Duet (Goodix, 10.1" 1200×1920, X/Y fine at about 100 Hz; pressure and contact
    area continuous (pressure smoother and lagging, area direct; area as Z works); position held for about 0.7 s after touch-down);
  - ThinkPad X1 Yoga 2019/20 (Wacom, fingers X/Y only).
