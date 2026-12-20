# ease-mpe: status

**Where to pick up (2026-12-20):**
- **Phase 1 (the MPE grid MVP) is done** (on main since 2026-12-20): the `ease_mpe` package
  (scaler, mapper, voices, MPE out, instrument, touch, ALSA, control socket), the QML play mode
  (KeyGrid filling the window, the settings bar, the MIDI monitor), the headless test path
  (`--no-gui`, offscreen screenshots, `--touch`, `--dump`, `--control`, `--midi-out-file`) and
  the unit tests (`python3 -m unittest discover -s tests -t .`). Pipeline and expression design:
  [ARCHITECTURE.md](ARCHITECTURE.md); usage: the README.
- Checked: unit tests, offscreen runs with scripted touches (screenshots looked at), a live ALSA
  run into `aseqdump` (MCM, bend ranges, note with initial expression, bends, CC74, note offs).
  **Not yet checked on a real touchscreen** (the Duet, the X1 Yoga) nor with a synth by ear.
- **Next:**
  - packages for Arch and Nura (device-testing session), and the library split so the keygrid can be embedded in the zynthian Qt6 port (with the qt6-port session);
  - play it on the Duet / X1 Yoga (Wayland): touch ids and positions from MultiPointTouchArea, the
    feel of the in-tune band (default 0.3 of a cell) with the Duet's 0.7 s touch-down lock, the
    default grid size for 10" (12 × 6), the top bar's size for fingers;
  - with Surge XT / Vital: MPE pickup of the MCM and the ±48 range;
  - phase 2 (PLAN.md §4): elements and layouts (keyboard, drum pads, faders, XY), several layouts,
    the edit mode, the echo of incoming notes (brings back the ALSA reader), Scala `.scl`.
- Open ideas, not decided: "quantize hold" (LinnStrument: slew to the nearest centre when the
  finger rests, for narrow vibrato without a band); slide-in of a touch that lands outside the
  grid; a split (two zones); the upper zone in the settings (the code supports master 16).
- **Test devices:**
  - Lenovo Chromebook Duet (Goodix, 10.1" 1200×1920, X/Y fine at about 100 Hz; pressure freezes
    after landing; position held for about 0.7 s after touch-down);
  - ThinkPad X1 Yoga 2019/20 (Wacom, fingers X/Y only).
