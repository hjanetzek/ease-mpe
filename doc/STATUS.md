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
  - Lenovo Chromebook Duet (Goodix, 10.1" 1200×1920, X/Y fine at about 100 Hz; pressure freezes
    after landing; position held for about 0.7 s after touch-down);
  - ThinkPad X1 Yoga 2019/20 (Wacom, fingers X/Y only).
