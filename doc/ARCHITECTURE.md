# ease-mpe: architecture

The pipeline (PLAN.md §3, MEC's shape):

```
touch source        Qt touch points (KeyGrid.qml: MultiPointTouchArea, the mouse as one touch)
                    | scripted touches (--touch, control socket)   | evdev reader (phase 4)
   │  TouchEvent(kind, id, x, y)   normalised to the grid, y from the top
   ▼
Instrument          instrument.py: per touch: hit test, expression; settings, state, lock
   ├─ Keygrid       mapper.py: cells (col, row) ↔ musical (row, key), roles, hit test
   │   └─ Scaler    scaler.py: (row, key) → float note (scale with period, tonic, octave, row offset)
   └─ MpeOut | ChannelOut   mpe_out.py: the output mode ("mpe": member channels by
        │                   VoiceAllocator (voices.py), MCM and bend ranges, note with initial
        │                   expression; "channel": one channel, the latest touch's expression)
        │  semantic calls (note_on, pitch_bend, cc, ..., 0-based channels)
        ▼
MidiOut             output.py: the host's output (raw bytes or semantic methods): AlsaSeqOut
                    (alsa_seq.py: client "ease-mpe", port "MPE out"), a lib_zyncore adapter
                    (examples/), RecordingOut in the tests, --midi-out-file
feedback:           Instrument.lit() / touch_info() → EaseBridge (qt_bridge.py) → KeyGrid, KeyCell,
                    TouchMarker (QML)
debug:              Instrument.read_samples() (the native engine's sample ring or the Python
                    path's) → touchdebug.TouchDebug → qt_debug.DebugBridge → TouchDebug.qml
```

**The native path** (doc/NATIVE.md): with `Instrument.attach_native(engine)` the touches, the
voices and the MIDI run in `libeasempe` (C, `native/`) on its own thread, fed with the table the
Python grid and settings compute (`native.build_table`); MIDI to a JACK port or a byte sink; the
instrument polls its touches and messages for the UI. The C model is a port of `instrument.py`,
`mpe_out.py` and `voices.py`; `tests/test_native.py` keeps them byte-identical.

Everything below the bridge is Qt-free (tests/test_no_qt.py imports it with PySide6 blocked):
`--no-gui`, the unit tests and an embedding host (EMBEDDING.md) drive the same `Instrument` the
window drives.

## Modules

| Module | What |
|---|---|
| `scaler.py` | `Scale` (float offsets, last = period; interpolated fractional degrees), `Scaler` (tonic, octave, row offset with an explicit unit: scale steps or semitones; key unit: steps = in-key layout, semitones = chromatic), roles TONIC / IN_SCALE / OUTSIDE, built-in scales incl. 17-TET, 19-TET, Bohlen-Pierce |
| `tunings.py` | tunings (README "Tunings"): `Tuning` (Scala-style cents, the period last), the Scala parser, the built-in retunings (just, Pythagorean, meantone, Werckmeister III, Kirnberger III, maqam Rast / Bayati), the library (built-in, `$XDG_DATA_HOME/ease-mpe/tunings/*.scl`, `file:PATH`, the host's), `Retuning` (a 12-TET pitch → the tuned pitch on a root, the concert pitch), `find_scale` (a scale setting naming a tuning), the status note |
| `glide.py` | glide steps (README "Glide steps"): the grid of a `glide_quantize` mode (`Grid`: the steps of a period, the origin or relative), `quantize` (the step's interval, the magnet's curve with the dead zone), `Follower` (a touch's origin, step and slew on the events' times); model.c `glide_quantize` / `glide_follow`, `easempe_table.glide` |
| `expression.py` | the expression mapping of the contact values: the source's raw value (pressure, touch major / minor, area), the input range, Z's low-pass, the curve, the output range; the velocity, `ZFollower`; `--map` specs (`parse_map`, `describe_map`) |
| `pads.py` | the pad surfaces: `Pad` (centre, half axes, rotation, shape: rect / ellipse / rounded; note, label, role), `PadSurface` (hit test, the scripted touches' points), the drum grid, the handpan (scales, zigzag, ding / ring / bottom / shoulder), the hands (`HandGeometry`, turned rows in a V, the calibration's geometry and point assignment, the notes per assignment and row offset), the expression (distance, angle, CC74, velocity, bend) |
| `calibration.py` | the hands' calibration: `HandCalibration` (three touches held still, averaged; the overlay's preview), Qt-free, clock-injected |
| `mapper.py` | `Keygrid`: cells with physical and musical coordinates, notes, roles, shown/hidden out-of-scale cells; `hit(x, y)` → cell and position in the cell (fx from the left, fy from the bottom) |
| `voices.py` | `VoiceAllocator`: over a given list of member channels; free channels by least recent release (never used first, in order); steals the oldest note |
| `mpe_out.py` | the output modes: `MpeOut` (RPN 6 (MCM) then RPN 0 on members (±48) and master (±2), each closed with the null RPN, if `send_config`; note on = bend, CC74, pressure, Note On; updates without repeats) and `ChannelOut` (one channel, the latest held touch's expression channel-wide, back to the previous one or the rest values); `bend_value` |
| `output.py` | `MidiOut`, the output interface (semantic methods with a raw-bytes default), `CallbackOut`, `RecordingOut`, `NullOut`, `TapOut` (the instrument's log of what goes out) |
| `settings.py` | `Settings` (frozen dataclass; MIDI channels 0-based) and its checked `updated(**changes)` for CLI, socket, QML and hosts; the members of a zone; the versioned state |
| `instrument.py` | `Instrument`: touches → notes; the expression (below); the output (swappable), settings, `apply_channel_mode`, `to_dict`/`from_dict`, listeners, the lock; `lit()`, `dump_state()` |
| `touch.py` | `TouchEvent`, `TouchSource` (sinks), the `--touch` script parser |
| `control.py` | `Controller` (commands; in `--mode grid` the remote surface's: keys, buttons, knobs, rings, its dump, `screenshot_display`), `ControlServer` (Unix socket, JSON lines), `Session` (scripted touches, `--dump` and SIGUSR1, `--control`, `auto` = `$XDG_RUNTIME_DIR/ease-mpe.sock`) |
| `loop.py` | `PlainLoop` (no Qt) / `QtLoop`: timers and posted calls on one thread |
| `alsa_seq.py` | ctypes ALSA sequencer client: output ports, direct sends, connect, port lookup; `AlsaSeqOut` |
| `qt_bridge.py` | `EaseBridge`, the QObject of the QML module (the standalone window's `ease`, a host's `KeyGrid.engine`): cells, lit cells, touches, settings, zone, status, monitor, touch slots |
| `native.py` | the ctypes binding of `libeasempe` (doc/NATIVE.md): loading, `NativeEngine`, `build_table`, the transform |
| `surface_shm.py` | the remote surfaces' shared memory (doc/CONTROL_SURFACE_PLAN.md): the ctypes mirror of `native/include/easempe_surface.h`, the reference client and host (sequence locks, the event ring, presence) |
| `grid_host.py` | the remote grid's host (Qt-free): `GridHost` scans the surface directory, claims a client's file, keeps the presence (heartbeats, the lapse, a restarted client), offers the size, copies the LED and label blocks when their seq moved, turns touches into key events (sliding or not; the held block first); `snapshot()` and the posts (`post_key`, `post_button`, ...) from any thread, every ring write under its producer lock |
| `qt_surface.py` | `SurfaceBridge` (RemoteGrid.qml's object: the client, its state, the LEDs, labels, groups, touches; the app's `ease.grid`), `GridLevels` (the LEDs as one texture), `register_types()` (QML `EaseMpeSurface`) |
| `grid_demo.py` | `ease-mpe-grid-demo`: the reference client of the remote grid (a step sequencer with a running playhead, labels, groups) |
| `main.py` | the command line, the GUI and headless runs; the saved settings with the options given on top |
| `app_settings.py` | the standalone app's saved settings (`~/.config/ease-mpe/settings.json`): load, the atomic write, `AutoSave` (debounced on the settings changes); not used by hosts |
| `ctl.py` | `ease-mpe-ctl`: one command to a running instance's control socket (`--control auto`); `cell X Y`, `button N`, `knob N STEPS`, `ring N TICKS` take their fields in order |
| `screenfit.py` | the window must cover the screen while evdev plays: niri's IPC client (`NiriIpc`), `ScreenFit` (ask niri for fullscreen, else map through the window or fall back to Qt's touches) |
| `inputgate.py` | the input gate: evdev plays only while the window is active and shown (`InputGate`: Qt's window state ANDed with niri's event stream, `NiriFocusWatcher`; debounced; `Instrument.set_input_active`) |
| `session.py` | `ease-mpe-session`: start in the running session (niri spawn, `systemd-run --user`, setsid), the pid file, `--status` |
| `touch_probe.py` | `ease-mpe-touch-probe`: what a touchscreen reports through evdev |
| `touchdebug.py` | the touch debug view's model (Qt-free): the history per finger (a column per value), statistics and histogram, the strike's and the settled value, the replay of a probe CSV through a silent copy of the instrument |
| `qt_debug.py` | `DebugBridge` (the bridge's `debug`), `TracePlot` (a QQuickPaintedItem: the plots), `register_types()` (QML `EaseMpeDebug`) |
| `__init__.py` | the public API, `qml_import_path()`, `__version__` |
| `qml/Main.qml` | the standalone play mode: TopBar, EaseView, TouchDebug, MidiMonitor, StatusBar |
| `native/` | `libeasempe` (C, meson): `include/easempe.h` (the API), `src/model.c` (the playing model), `src/evdev.c` (protocol B, devices), `src/transform.c`, `src/jack_out.c`, `src/engine.c` (threads, queue, state), `src/ring.h` (SPSC ring), `include/easempe_surface.h` (the remote surfaces' shared memory, header only), `tests/` |
| `qml/EaseMpe/` | the module: EaseView (the playing view: KeyGrid, PadSurface or RemoteSurface with the calibration, the debug view, the geometry), KeyGrid, KeyCell, TouchMarker, PadSurface (drums, handpan), RemoteGrid (a client's grid), ExpressionRings and VelocityFlash (what a touch sends), EaseTheme; TopBar, StatusBar, MidiMonitor, TouchDebug (the standalone chrome) |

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

**Glide steps** (glide.py, off by default): the glide's pitch, after the in-tune band, goes
through the touch's `glide.Follower`: snapped to the grid with the magnet's curve, slewed from
step to step on the events' times; the bend is the result minus the Note On's note. The pads do
the same with their pitch while a bend is on. C: the same functions on `easempe_table.glide`.

**Y → CC74.** `drag`: 64 at touch-down, ±64 per `y_drag_range` cell heights (clamped).
`absolute`: the position in the landing cell's row, 0 at the bottom, 127 at the top (clamped
when the finger leaves the row). X never changes the row: a glide stays in its row.

The bend range is the mode's: ±`bend_range` (48) on MPE members, ±`channel_bend_range` (2) in
channel mode, where a glide further than that is clamped.

**Velocity** is fixed (`Instrument.velocity_curve` is the hook), unless mapped from the landing's
contact value; channel pressure is 0 before the Note On unless Z goes there (below).

**Tunings** (tunings.py). The scaler gives the *nominal* note (12-TET); a 12-pitch tuning maps it
to the played pitch (`Retuning.pitch`: by the key's distance from the root, its pitch class's
cents and the period; fractional pitches interpolated between the neighbouring keys). The
keygrid's `Keygrid.tuning` applies it to every cell and to `note_at` (so the table's row notes,
the glide's interpolation and the lit cells all use tuned pitches; the cell's name and role stay
the nominal note's, `Cell.nominal`, `Cell.cents`); the hands retune each field's degree before
rounding it into note and detune; the drums, the handpan and the thunder (`pads.retune_pads`)
keep each pad's note and put the offset into `detune` (an offset beyond a semitone moves the
note by its whole semitones, so the detune stays in model.c's ±1 semitone). Only 12-tone scales
are retuned (`tunings.twelve_tone`); `Instrument.tuning_note` says why not. The C engine gets
the tuned values in the fields it already has: no tuning code in C, byte parity by construction
(tests/test_native.py's tuning variants).

## Expression mapping (expression.py)

Where a panel reports contact values (evdev: ABS_MT_PRESSURE, TOUCH_MAJOR / MINOR; Qt on X11 and
eglfs), two mappings play them, both off by default (README "Touch debug and expression
mapping", NATIVE.md "Expression mapping"):

- **velocity** (`velocity_source`, `velocity_in_min/max`, `velocity_curve`,
  `velocity_out_min/max`): the touch-down event's value;
- **Z** (`z_source`, `z_in_min/max`, `z_curve`, `z_out_min/max`, `z_smooth`, `z_continuous`,
  `z_target`, `z_cc`): the touch-down event's value with the initial expression, then (if
  continuous) every move's, through a one-pole low-pass on the events' times, to channel pressure,
  CC74 (instead of Y / the pad distance) or a CC (the extra expression value the pads' angle CC
  uses; one of the two).

The chain: the source's raw value (unknown: no value; the area is major × minor, or major²) →
the input range, clamped → (Z) the low-pass → `level ** curve` → the output range, rounded ties
to even. The same formulas in the same order in C (`model.c`, `z_follow` / `z_apply`), byte
parity tested. Events carry their time (`TouchEvent.time`, CLOCK_MONOTONIC µs: the evdev stamp,
a replay's, or now), so the smoothing is the same in both paths and in a replay.

## The touch debug view

A debug view for tuning the mapping (README): `Instrument.set_sampling(True)` records every touch
event as a sample (the raw values, the position, and the model's touch after it: the outputs,
the pads' distances, Z's level). With the native engine attached that is its lock-free sample
ring (NATIVE.md "Touch samples": every evdev frame, also the touches it ignores); else the Python
path keeps a deque. `touchdebug.TouchDebug` reads them at the frame rate into a history per finger
(a column per value, computed when the sample comes), prunes it to the window, and gives the
plots' ranges (the device's axes, else the data's, always holding a mapping's input range), the
statistics and the readouts; `ProbeReplay` plays a probe CSV through a silent `Instrument` with
the live settings. `qt_debug.TracePlot` draws a value per finger as a polygon in data
coordinates, extended and cut incrementally, mapped by a painter transform (a frame costs the
drawing, not the points), at about 30 fps while something changes. `TouchDebug.qml` lays out the
plots, the range handles (a drag applies the input range when let go) and the mapping editor,
as an overlay over the surface or as a panel.

## Pads (drums, handpan, hands, thunder)

`Settings.surface` chooses what the touches play: the keygrid, or a `pads.PadSurface` the
instrument builds (`Instrument.pads`) for "drums", "handpan", "hands" or "thunder". Pads live in surface units (x
`0..aspect`, y `0..1`), so the handpan stays round: the bridge gives the instrument the
surface's aspect (`set_aspect`, from `setGridGeometry`), which lays the pads out again (held
notes end) when it changes.

A touch lands on a pad by the hit test (pads.py "hit test"): every field (rect, ellipse or
rounded rect; rotated ellipses for the handpan's fields, the long axis radial) has an active area
larger than its drawn shape (`drum_hit_scale`, `handpan_hit_scale` times its half axes); where
those overlap, the field nearest in its own radii wins; else the background (the handpan's
shoulder); else the nearest field within `handpan_hit_max` radii. It plays that pad's note with the
expression of its position in the pad's frame (pads.py "Expression"): the expression's distance e
from the centre, normalised to the drawn half axes enlarged by a fixed margin
(`pad_timbre_margin`, a part of the surface's shorter side, the same for all pads; 0: the drawn
shape) and clamped to 1, gives CC74 (centre 0, edge 127 by default, the curve `pad_curve`:
e ** curve),
optionally the velocity (centre loud), the angle an extra CC; the move after the strike updates
CC74 (and the angle CC) on the note's channel; a pitch bend only if `pad_bend` is set (from the
move since the touch-down: radial, vertical, horizontal). The outputs carry the extra CC as a
fourth expression value (`mpe_out._Expression`: before the Note On, repeats left out, no rest
value; channel-wide in channel mode).

The handpan: the pan as large as the window's smaller side allows (`handpan_fill`: up to 1.22
times that along the longer side, an ellipse), the ding (0.29 of the pan's radius) in the
middle, the ring of 3..12 tone fields in the zigzag (`pads.zigzag`: the lowest nearest the
player, then alternating left / right upwards; sizes shrink by up to 22 % towards the high
notes, their outer edges on one circle at 0.89 of the radius), bottom notes beside the pan on an
arc close to its rim when the window is wide (or, in portrait, tall) enough (else an outer
ring), and with `handpan_slap` the shoulder: a background pad covering the whole pan, so it only
gets what the fields' active areas don't. Scales (`pads.HANDPAN_SCALES`) are "ding | ring |
bottom" note lists, parsed with the scaler's note names (`scaler.parse_note_name`); roles colour
the ding's pitch class like a tonic.

The hands (`pads.hands_surface`, pads.py "The hands"): per row a left and a right cluster of
five fingertip fields (rotated ellipses, the long axis along the finger, away from the palm
centre), the left the mirror image of the right. A `pads.HandGeometry` describes the right hand
in its own frame, in *pitches* (the fingertips' distance): the fingertips on a parabola through
the middle finger (`arc`), the little finger lower and out at 1.95, the thumb's offset
(`thumb`, at least 1.25 from the index finger), a `tilt` (the turn about the palm, clockwise on
the screen: minus `hands_rotate`, so the right hand turns anticlockwise, the left mirrored). The
settings give it (`hands_size`, `hands_rotate`, `hands_arc`, `hands_thumb`; `hand_geometry`), or
a calibration (`hands_calibration`, below). A row (`hand_row`) puts the right hand's innermost
field `hands_spread` / 2 pitches right of the middle and mirrors it; row r of R is `hands_spread +
hands_row_fan (R - 1 - r)` wide there (a V: the turned rows interlock, a row's thumbs between the
lower row's hands). `hands_layout` stacks the rows as close as their shapes allow with a gap of
0.32 pitches between neighbouring rows' fields (twice the fingers' gap; `_row_step`, from the
fields' vertical extents per x of the two rows); the pitch is `hands_size` of the shorter side,
shrunk until all rows fit. `PadSurface.fit` tells the rows laid out, those asked for, whether
calibrated or shrunk, the pitch and the turn. The defaults (turned 20°, gap 0.3, fan 2) give
1280×800 fields of 74 px with three rows (the upright rows of the first version: 70) and 63 px
with four (53). The notes come from the keygrid's scaler in scale steps (`hands_degrees` per assignment,
`row_offset_degrees`: the period, the degree count nearest a fifth / fourth, or N); a field's
pitch is its MIDI note and a `detune` in 1/10000 semitone (microtonal scales), which the note
starts with as a bend (in C `easempe_pad.detune`, the pad's former reserved field: ABI 2 stays).
Pads are ordered row, hand, finger (index = row × 10 + hand × 5 + finger); `PadSurface.groups`
lists each hand's fields for the drawing. `PadSurface.smallest_field` lets the bridge warn in
the status line below 44 px.

The calibration (`calibration.HandCalibration`, driven by `Instrument.start_calibration`): three
touches of one hand held still for a second (within 6 mm; averaged over the hold) give the
little finger, the middle finger and the thumb (`pads.assign_calibration`: the middle finger the
widest corner; "auto" takes the reading turned further inwards, a chosen hand the thumb's side),
mirrored into a right hand's, in mm; `calibration_geometry` derives the pitch, the turn and the
thumb (its inverse `calibration_touches`). `hands_calibration` stores the three points in mm, so
it survives window changes: the instrument's `surface_mm` (the surface's height; the bridge's
`mm_per_px`: the evdev device's resolution over the screen it covers, else Qt's DPI; unknown:
110 mm, a 10" 1280×800 surface) turns them into surface units. A calibrated hand keeps its size:
`hands_surface` lays out as many of the rows as fit (only a single row is shrunk), the bridge
says so in the status line. While it runs nothing plays: on the Python path `Instrument.touch`
hands the touches to it; with the native engine attached the engine is disabled (`enable(0)`:
nothing plays, the touches are still recorded) and sampling is on, and `poll` feeds the
calibration from the sample ring (`_drain_native`, which also keeps the samples for the debug
view: the instrument is the ring's one reader). `poll` (the bridge's timer, the headless loop's
16 ms timer) advances the hold; at the end the engine gets back the bridge's
`set_native_enabled` state. `HandCalibration.qml` draws the overlay from `engine.calibration`
(the fingers, the derived hand's fields, the progress), its touches go through to the surface.

**Polygon pads** (`SHAPE_POLYGON`, the thunder layout): a pad's corners (`Pad.vertices`, at
most 8) in its frame, convex, the centre (their average) inside; `rx` / `ry` are their bounding
box's half extents (the angle, the drawing's frame, `PadSurface.point`). One function
(`pads.polygon_distance`, model.c the same) gives every distance: over the edges with n the
outward normal and v a corner of it, the largest `(n · p) / (n · v + m |n|)`, the smallest factor
the polygon (each edge moved out by m along its normal) is scaled by about the centre to hold the
point, exact for convex polygons. With m 0 it is the hit distance h (1 on the drawn edge: the
weighted nearest rule and the enlarged areas `h <= hit_scale` work as for the ellipses) and the
distance d; with m = `timbre_margin` the expression's distance e (the margin added along the
normals, mitred corners; clamped to 1). A **slide pad** (`Pad.axis`: a unit direction, the two
ends' projections, the half width) has e = the position along the axis instead (0 at the near
end, 1 at the far end, clamped) and its bend from the move across it since the strike, in half
widths (`thunder_feather_bend` semitones per half width; `pad_bend` doesn't apply).

**Controller pads** (`Pad.action`): `note` (a note as before), `xyz` (X, Y over the bounding box
and Z from the Z mapping as three controllers, `Pad.ccs`, on `Pad.cc_channel`; no note), `button`
(127 / 0), `slider` (round(127 e) along its axis), `modifier` (silent). Their touches have note
-1 (`Instrument._control_down`, `_control_values`, `_control_up`; model.c `control_down`,
`control_values`, `control_up`): each value goes out when it differs from the touch's last, Z
goes to 0 when it lifts, nothing while nothing is playable; the touch's timbre is the main
controller's value (xyz: Y, silent: -1), its extra xyz's X. They have no voice and no expression
memory, so they are left out of the outputs' release and rest values, and of "sounding" in
`lit`. A pad with `preset` 1..9 struck while a modifier is held gives a **silent select touch**
(timbre -1): the Python path applies `Instrument.select_preset` after the touch event; with the
native engine the instrument finds it in the engine's state (`_native_preset`: after its own
touch-downs (sync) and in `poll` for the device's), once per touch. `select_preset` is
`apply_settings(thunder_preset=N)`, and `Settings.updated` adds the preset's MIDI mode on the
thunder surface (not when a mode is given, nor from a saved state).

The thunder layout (`pads.thunder_surface`, pads.py "The thunder layout"): 34 polygon pads in
`THUNDER_ORDER` (the function buttons, keys 1..9 with S, the feathers, H, J, A, B), measured from
the overlay's picture in its pixels (`THUNDER_LEFT`, the right half mirrored), letterboxed into
the surface (`thunder_panel`, `PadSurface.panel` for the drawing). The feathers' axes run from
their hatched lower ends along their long edges, their ends where the centre line leaves the
polygon. The preset (`parse_thunder_preset`: scale, tonic, mode, transpose) gives the notes
(`thunder_notes`: each key's C-major degree from P in the preset's scale from its tonic) or, for
mode "cc", buttons and sliders. `PadSurface.fit` holds the preset for the state dump.

`PadSurface.qml` draws them: the pan (a disc with a rim that lights for the slap), the hands'
patches (`engine.padGroups`: each field enlarged and a band through the hand's fields, thumb to
little, in one faint colour, so they merge into one shape per hand), the fields as dimples (a radial gradient in a Shape ellipse) or rounded rectangles, labels upright,
the thunder's panel (`engine.padPanel`) and polygons (a Shape polyline; a slide pad's gradient
from its near end, darker, with hatch marks there, to its far end; letter, note number and name;
theme colours `thunder*`), markers with the distance ellipse (a polygon: the polygon scaled
through the finger; a slide pad: a line across it) and a ripple per strike; with `handpan_show_hit` (handpan, hands and thunder) the active
areas' outlines (`PadSurface.hit_outline`: per ray from the field's centre the farthest point
still hitting it, computed in Python when the layout changes, against the pads within reach).

The touch markers (KeyGrid's TouchMarker, PadSurface's) are a fixed pool of `markerSlots`
items, slot i drawing `engine.touches[i]`: the list is replaced on every change, the items
stay and only their bound values change (a Repeater over the list itself would create the
markers again each frame). Each has `ExpressionRings`: per dimension the touch's channel sends a
Rectangle ring around the finger (Z, CC74, the extra CC; radius value / 127 × twice the distance
indicator's largest, i.e. two pad radii or a cell) and one Shape arc for the bend; which ones
from `engine.settings` (the Z mapping's target replaces the CC74 or CC ring) and the touch's
values (`touch_info`: z, extra; the native engine's `easempe_touch_state.extra`). A controller
pad's rings carry its controllers' names (`timbreLabel`, `ccLabel`, `zLabel`: "CC102", "X CC16"). The velocity is a `VelocityFlash` per strike, created like the ripple.
`touch_rings` / `touch_ring_labels` are display-only settings (`instrument.DISPLAY_KEYS`):
changing them keeps the held notes.

## Touch input

`KeyGrid.qml` uses one `MultiPointTouchArea` over the whole grid (cells take no input). It gives
each finger a `pointId` that stays for the touch, and x/y on every update, from Wayland and X11
touch events alike; `mouseEnabled` makes the mouse one more touch point. Qt's
PointHandler/TapHandler are per point and need one handler per finger, which suits single items
(buttons), not a surface with ten fingers. Qt drops pressure on Wayland anyway (research), so
nothing is lost; where Qt has real contact values (X11, eglfs: the bridge's `qtContact`), the
surfaces pass each point's pressure and ellipse through `touchContact` before its touch.

The positions go to the bridge's `touchDown/touchMove/touchUp` normalised to the grid, and from
there through a `TouchSource` into `Instrument.touch`, the same entry the scripted touches use.
The evdev reader is the native library's (doc/NATIVE.md): while it reads a device the QML
touch area is off over the playing surface (`KeyGrid.inputEnabled`, else every contact arrives
twice), and the window must be fullscreen on the touch output.

## The remote grid

`--mode grid` (`Settings.surface` "grid") hosts a client's monome-like grid
(doc/CONTROL_SURFACE_PLAN.md; README "Remote grid"). The instrument plays nothing there: its `touch`
hands every event to the shown host (`Instrument.set_grid_host`: `grid_sink`, the bridge's
`SurfaceBridge.sink`, or the headless run's `GridHost.sink`), `start` / `reset` send nothing, and
with the native engine attached the engine writes the key events itself on its thread
(`easempe_set_remote_grid`, `native/src/remote_grid.c`: the same rules): `Instrument.grid_native`
tells the host its engine, `GridHost.set_native` hands the ring over (one writer at a time, plan
§5), the host's own touches go to the engine, and `poll` passes the engine's samples
(`grid_samples`) for the markers.
Without the engine `grid_host.GridHost` maps
a touch (normalised to the key area) to a key (the gaps to the nearest; sliding: a finger entering
another key releases its key and presses the new one; else it keeps its key) and pushes EV_KEY
when a key's first finger lands and its last one leaves, after writing the held block; `flush`
wakes the client once per event-loop pass. The bridge's 16 ms tick runs the presence and copies
the blocks only when their seq moved; `RemoteGrid.qml` draws the LEDs as one texture
(`GridLevels`) under a static mask of the keys, the labels and groups from lists that change only
with the labels block (plan §5 "Drawing").

## Embedding

The core, the QML module and the bridge are a library as well: a host (the zynthian Qt6 UI)
creates an `Instrument` with its own `MidiOut`, adds `qml_import_path()` to its QML engine and
shows `KeyGrid` with its theme bound to an `EaseTheme`. The API, the output modes, the state, the
threading rules and the zynthian sketch: [EMBEDDING.md](EMBEDDING.md).

## Reuse for the touch controllers (phase 3)

`KeyGrid` only needs an engine object with `columns`, `rows`, `cells`, `revision`,
`cellLit(index)`, `touches` and the three touch slots, and an `EaseTheme`. A Push 3 or JAM touch
controller can give its pad matrix the same interface (cells with its own roles and colours) and
reuse KeyGrid, KeyCell and TouchMarker; the `Instrument`'s expression code can serve the Push 3's
MPE pads.
