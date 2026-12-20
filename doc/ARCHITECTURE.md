# ease-mpe: architecture

The pipeline (PLAN.md §3, MEC's shape):

```
touch source        Qt touch points (KeyGrid.qml: MultiPointTouchArea, the mouse as one touch)
                    | scripted touches (--touch, control socket)   | evdev reader (phase 4)
   │  TouchEvent(kind, id, x, y)   normalised to the grid, y from the top
   ▼
Instrument          instrument.py: per touch: hit test, voice, expression, MPE
   ├─ Keygrid       mapper.py: cells (col, row) ↔ musical (row, key), roles, hit test
   │   └─ Scaler    scaler.py: (row, key) → float note (scale with period, tonic, octave, row offset)
   ├─ VoiceAllocator voices.py: member channel per note, LRU release, stealing
   └─ MpeOut        mpe_out.py: MCM, bend ranges, note with initial expression, updates
        │  bytes
        ▼
ALSA sequencer      alsa_seq.py: client "ease-mpe", port "MPE out" (or a list in the tests,
                    --midi-out-file)
feedback:           Instrument.lit() / touch_info() → EaseBridge (qt_bridge.py) → KeyGrid, KeyCell,
                    TouchMarker (QML)
```

Everything below the bridge is Qt-free: `--no-gui` and the unit tests drive the same
`Instrument` the window drives.

## Modules

| Module | What |
|---|---|
| `scaler.py` | `Scale` (float offsets, last = period; interpolated fractional degrees), `Scaler` (tonic, octave, row offset with an explicit unit: scale steps or semitones; key unit: steps = in-key layout, semitones = chromatic), roles TONIC / IN_SCALE / OUTSIDE, built-in scales incl. 17-TET, 19-TET, Bohlen-Pierce |
| `mapper.py` | `Keygrid`: cells with physical and musical coordinates, notes, roles, shown/hidden out-of-scale cells; `hit(x, y)` → cell and position in the cell (fx from the left, fy from the bottom) |
| `voices.py` | `VoiceAllocator`: lower zone (members 2..1+N) or upper; free channels by least recent release (never used first, in order); steals the oldest note |
| `mpe_out.py` | `MpeOut`: RPN 6 (MCM) then RPN 0 on members (±48) and master (±2), each closed with the null RPN; note on = bend, CC74, pressure 0, Note On; updates without repeats; `bend_value` |
| `settings.py` | `Settings` (frozen dataclass) and its checked `updated(**changes)` for CLI, socket and QML |
| `instrument.py` | `Instrument`: touches → notes; the expression (below); `lit()`, `dump_state()` |
| `touch.py` | `TouchEvent`, `TouchSource` (sinks), the `--touch` script parser |
| `control.py` | `Controller` (commands), `ControlServer` (Unix socket, JSON lines), `Session` (scripted touches, `--dump`, `--control`) |
| `loop.py` | `PlainLoop` (no Qt) / `QtLoop`: timers and posted calls on one thread |
| `alsa_seq.py` | ctypes ALSA sequencer client: output ports, direct sends, connect, port lookup |
| `qt_bridge.py` | `EaseBridge`, the `ease` object of the QML: cells, lit cells, touches, settings, status, monitor, touch slots |
| `main.py` | the command line, the GUI and headless runs |
| `qml/Main.qml` | the play mode: TopBar, KeyGrid, MidiMonitor, StatusBar |
| `qml/EaseMpe/` | KeyGrid, KeyCell, TouchMarker, TopBar, StatusBar, MidiMonitor, Palette |

Origins: `alsa_seq.py`, `loop.py`, `control.py`, `state.py`, `main.py`, `midi.py`,
`qt_bridge.py`, StatusBar and MidiMonitor are adapted from drivenbymoss-rust
`support/controller_simulator/sim_common` (noted in each file). The scaler, key model and light
roles follow EigenD's ideas, the pipeline MEC's (research/TOUCH_MPE_RESEARCH.md); no code of
either is used.

## Expression

**X → pitch bend (glide).** The touch plays the note of the cell it lands on (rounded; the
remainder of a microtonal note goes into the initial bend). Its pitch then follows X along the
landing cell's row:

- the *virtual column* v runs over the column centres (the centre of column c at v = c); the row's
  notes are interpolated between neighbouring centres, so one cell width of travel is exactly one
  cell's interval (also for the uneven steps of in-key layouts, and beyond the grid's edges);
- **snap** (default): v starts at the landing cell's centre wherever the finger lands, then moves
  with the finger relative to the touch-down point. The note starts in tune and vibrato is
  centred on the touch-down point. Without snap, v is the absolute X;
- the **in-tune band**: around every centre, `in_tune` cell widths (default 0.3) are flat (the
  exact note); between the bands the pitch ramps linearly, steeper by 1 / (1 − in_tune). This is
  the Erae's "In Tune Width".

Why this shape: a resting finger never drifts out of tune, nor does landing jitter. The Duet's
touch-down lock (the panel holds the position for about 0.7 s after landing, then jumps to where
the finger has drifted, research addendum) is a small jump; within the half band (0.15 of a cell,
about 2.7 mm of an 18 mm cell on the Duet in landscape) the release of the lock is inaudible. A glide
that stops near a centre lands in tune. The cost: vibrato narrower than the half band is
swallowed; `--in-tune 0` gives fully linear bends (and `--in-tune 0.1` a compromise).

The bend is 14-bit relative to the Note On's note with the zone's bend range (±48), clamped.

**Y → CC74.** `drag`: 64 at touch-down, ±64 per `y_drag_range` cell heights (clamped).
`absolute`: the position in the landing cell's row, 0 at the bottom, 127 at the top (clamped
when the finger leaves the row). X never changes the row: a glide stays in its row.

**Velocity** is fixed; channel pressure is 0 before the Note On and never sent otherwise
(phase 4 brings Z where a panel has it).

## Touch input

`KeyGrid.qml` uses one `MultiPointTouchArea` over the whole grid (cells take no input). It gives
each finger a `pointId` that stays for the touch, and x/y on every update, from Wayland and X11
touch events alike; `mouseEnabled` makes the mouse one more touch point. Qt's
PointHandler/TapHandler are per point and need one handler per finger, which suits single items
(buttons), not a surface with ten fingers. Qt drops pressure on Wayland anyway (research), so
nothing is lost.

The positions go to the bridge's `touchDown/touchMove/touchUp` normalised to the grid, and from
there through a `TouchSource` into `Instrument.touch`, the same entry the scripted touches use.
The evdev reader (phase 4) will be another `TouchSource`; the QML touch area must then be
switched off over the playing surface (else every contact arrives twice), and the window must be
fullscreen on the touch output.

## Reuse for the touch controllers (phase 3)

`KeyGrid` only needs an engine object with `columns`, `rows`, `cells`, `revision`,
`cellLit(index)`, `touches` and the three touch slots, and a `Palette`. A Push 3 or JAM touch
controller can give its pad matrix the same interface (cells with its own roles and colours) and
reuse KeyGrid, KeyCell and TouchMarker; the `Instrument`'s expression code can serve the Push 3's
MPE pads.
