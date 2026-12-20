# ease-mpe: plan

A touchscreen MPE instrument and touch controller for Linux: PySide6/QML on Wayland. It's played
with the fingers, gives visual feedback, and has Erae-like modes. It can also act as a touch version
of the controllers DrivenByMoss supports (Push 3, Maschine JAM, …).

Background: [research/TOUCH_MPE_RESEARCH.md](research/TOUCH_MPE_RESEARCH.md) and its notes in
`research/`.

## 1. Goals

1. **MPE instrument.** An isomorphic grid, keyboard and drum pads that send standard MPE (MPE
   Configuration Message RPN 6, pitch bend range RPN 0, per-note pitch bend, CC74, channel pressure)
   to any synth.
2. **Touch controllers for DrivenByMoss.** Touch versions of the DBM controller simulators (Push 3,
   JAM, …). They speak the device protocol, so DBM drives them as it drives the hardware. They are
   laid out for a medium-sized touch screen (10–14"): while playing, the pads take most of the
   screen and the other controls fold away. On the Push 3, the pads send MPE as the hardware does.
3. **Visual feedback.** Scale roles (tonic, in scale, out of scale), the notes being played, notes
   coming in from the host (echo, which the Erae lacks), and per-touch expression (bend and slide
   trails, glow).

## 2. Decisions so far

- **X/Y first** (2026-12-20). X drives per-note pitch bend (glide, vibrato). Y drives CC74 slide,
  either as a drag or as the absolute position inside the note's cell. Z/pressure is optional; the
  measured panels have none that is usable (see the research addendum).
- **Touch input.** Phase 1 uses Qt's touch points: X/Y work on Wayland. An evdev reader comes later
  for panels that report real pressure or contact size. Qt on Wayland drops those values (pressure
  is fixed at 1).
- **MIDI out.** The ALSA sequencer, through ctypes, as in the DBM simulators. MIDI 2.0 (UMP) later.
- **Base.** The DBM controller simulators (`drivenbymoss-rust/support/controller_simulator`,
  `support/push_simulator`) are the starting point: their QML (pads, buttons, encoders, faders,
  window, help layer), ALSA sequencer access and device models. Their code is copied in here and
  adapted; this repository does not depend on the DBM repository.
- **Musical model.** The ideas are ported from EigenD and MEC (GPL-3; see the research), not their
  code:
  - EigenD's scaler: a float scale with a period, rows offset in scale steps or semitones, splits;
  - the physical and musical coordinates of a cell;
  - light roles combined by a mixer;
  - MEC's pipeline: touch → mapper → scaler → voices → MPE.
- **License:** GPL-3.0-or-later (COPYING).
- **No new dependencies** beyond python3 and PySide6 unless decided otherwise.

## 3. Architecture

```
touch source (Qt touch points | evdev reader later)
  → surface mapper (cell hit test, physical → musical coordinates, layouts/elements)
  → scaler (scale, tonic, row offsets, splits)
  → voice allocator (MPE member channels, release, stealing)
  → MIDI out (ALSA seq: MPE, or a device protocol for the DBM controllers)
feedback: light roles (scale, playing, echo from MIDI in) → mixer → QML cell colours
```

- **Python packages:** `ease_mpe/` (model, scaler, mapper, voices, MIDI), `ease_mpe/qml/`
  (surfaces), `controllers/` (touch versions of the DBM simulators).
- **Elements (the Erae model):** a layout is a set of rectangular elements: keygrid (isomorphic),
  keyboard, drum pads, faders, XY pads, buttons. Each element has its own tune settings (channel,
  root, scale, offsets) and style (colours per scale degree). A project holds several layouts.
- **Modes:** play (the grid is maximized), edit (layout, scale and settings, kept off the playing
  surface), and a controller mode (DBM touch controllers).

## 4. Phases

1. **Base and MPE grid MVP.**
   - The repository layout, the copied simulator base (ALSA sequencer, QML pieces), and the
     scaler with tests.
   - An isomorphic keygrid filling the window, with Qt multi-touch.
   - MPE out: zone config, X bend with glide and snap, Y slide, release.
   - Scale feedback and highlighting of played cells.
   - A headless test path (offscreen, scripted touches, a state dump, like the DBM simulators).
2. **Elements and layouts:** keyboard, drum pads (done: `--mode drums`, also a handpan),
   faders and XY elements; several layouts; the edit
   mode; echo of incoming notes; Scala `.scl` scales.
3. **Touch controllers for DBM:** the Push 3 and JAM as touch versions, with the pads maximized while
   playing and MPE pads on the Push 3.
4. **evdev input:** a small native reader (C or Rust, through ctypes) for pressure and contact size
   (done as `libeasempe` for X/Y, with JACK output: [NATIVE.md](NATIVE.md); Z still to come),
   in fullscreen on the touch output. Then Z → channel pressure where real.
5. **Later:** MIDI 2.0 per-note controllers, the pen as a Z source, OSC.

## 5. Development style (as for drivenbymoss-rust)

- Agents work in git worktrees on branches; changes are checked, then main is fast-forwarded. The
  history stays linear, with no merge commits.
- Docs live in `doc/`: plans, STATUS.md ("Where to pick up"), and research.
- Every feature comes with tests. GUI checks run offscreen (`QT_QPA_PLATFORM=offscreen`, scripted
  touches, a state dump, screenshots).
- Test instances use their own ALSA port names, and processes are picked by PID.
