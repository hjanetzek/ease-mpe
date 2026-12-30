# Embedding ease-mpe

ease-mpe is an app (`ease-mpe`, `python3 -m ease_mpe`) and a library: a host such as the zynthian
Qt6 UI creates an `Instrument`, gives it its own MIDI output, and shows the `EaseView` (the
playing view: the keygrid, the pads or a client's remote surface) or just the `KeyGrid` of the
QML module `EaseMpe` in its own QML engine, with its own theme and its own settings UI.

```
ease_mpe (pure Python, no Qt)                 ease_mpe.qt_bridge + qml/EaseMpe (PySide6, QML)
  Instrument ── MpeOut | ChannelOut ── MidiOut     EaseBridge (QObject) ── KeyGrid, EaseTheme, ...
     ▲  settings (Settings), state (to_dict)          │  touchDown/Move/Up ─▶ TouchSource ─▶ Instrument.touch
     └─ TouchSource (QML, scripted, evdev later)      └─ reads cells, lit cells, touches (16 ms timer)
```

A complete host in about 200 lines: [`examples/embed_minimal.py`](../examples/embed_minimal.py) (its
own `QQmlApplicationEngine`, a printing output, KeyGrid with host theme bindings; run offscreen
by `tests/test_embed_example.py`).

## Quick start

```python
import ease_mpe
from ease_mpe import Instrument, Settings, MidiOut
from ease_mpe.qt_bridge import EaseBridge

class MyOut(MidiOut):
    def raw(self, data: bytes):          # the simplest output: complete messages as bytes
        my_midi_port.send(data)

instrument = Instrument(MyOut(), Settings().updated(scale="dorian", tonic="D"))
instrument.start()                      # the MPE configuration, if send_config
bridge = EaseBridge(instrument)         # on the Qt thread, after the QGuiApplication

engine.addImportPath(ease_mpe.qml_import_path())
# QML:  import EaseMpe
#       KeyGrid { engine: bridge; anchors.fill: parent }
```

## Conventions

- **MIDI channels are 0-based** in the whole API: settings, `zone()`, the output interface, the
  dump: 0..15, as in the status byte and in zynthian's `lib_zyncore` and
  `chain_manager.mpe_input_mode()`. Only what people read is 1-based: the command line
  (`--channel 1`), the status text (`zoneText`), the MIDI monitor ("ch1").
- Touch positions are normalised to the grid: x 0..1 from the left, y 0..1 from the top.
- Note numbers are MIDI notes (C4 = 60); cell notes are floats (microtonal scales).

## The core (Qt-free)

Importable without PySide6; `tests/test_no_qt.py` imports every core module and plays a note with
PySide6 blocked. Modules: `scaler`, `mapper`, `voices`, `mpe_out`, `output`, `instrument`,
`settings`, `touch`, `control`, `loop`, `state`, `alsa_seq`, `main`, `touch_probe`, `screenfit`, `inputgate`. Only
`qt_bridge` needs Qt (and `loop.QtLoop`, which imports it when made).

### `Instrument`

| | |
|---|---|
| `Instrument(output=None, settings=None)` | `output`: a `MidiOut`, a function of the bytes, or None (nothing sent until set) |
| `touch(event)` | a `TouchEvent(kind, id, x, y, pressure=None, size=None, minor=None, time=None)`, kind `"down"`, `"move"`, `"up"`, `"cancel"`; the raw contact values (device units) feed the velocity and Z mapping, `time` (CLOCK_MONOTONIC µs, None: now) Z's smoothing |
| `start()` | the MPE configuration (RPN 6, RPN 0) if `send_config`; call after creating it and for a synth connected later |
| `stop()` / `release_all()` | Note Offs for everything that sounds, then the rest values where they differ (NATIVE.md "What is sent") |
| `reset()` | `release_all()`, then CC123 (All Notes Off) on every channel notes play on |
| `attach_native(engine)` / `detach_native()` / `poll()` | the native realtime path (below) |
| `set_grid_host(host, sink=None)`, `grid_host` | the remote grid's host shown (a `grid_host.GridHost`, None: none): the remote grid's touches go to it (`sink`, default `host.sink`), the native engine's samples too, and the engine writes its key events for this one ("Several hosts" below); switching hands the engine over (the old host's keys, buttons and ring keys up) |
| `output` | the current `MidiOut`; **assign to swap at runtime**: the held notes end on the old output, the old one's `close()` is called, the new one gets the configuration (if `send_config`) |
| `apply_settings(**changes)` | several settings at once, checked together (`SettingsError`: nothing changes); held notes are released first; a change of the channels or bend ranges sends the configuration again (if `send_config`) |
| `apply_channel_mode(info, avoid_shared=True, **more)` | zynthian's `mpe_input_mode(chain)` dict as it is ("zynthian's channel modes" below); `more`: other settings in the same change, e.g. `send_config=False` |
| `playable` | False when no MIDI goes out (channel mode with `channel` None: no engine takes the notes); the grid still plays and lights; listeners get `"playable"` when it changes |
| `to_dict()` / `from_dict(state)` | the versioned state (below) |
| `add_listener(fn)` / `remove_listener(fn)` | `fn(what)`, what: `"cells"` (the layout), `"settings"`, `"touches"`, `"midi"`, `"output"`, `"playable"`, `"calibration"`, `"input"` |
| `start_calibration(hand)`, `cancel_calibration()`, `reset_calibration()`, `calibration_info()` | the hands' calibration (README "Hands"): nothing plays while it runs; `poll()` advances it (call it at the frame rate); `set_surface_mm(height)` gives the surface's height in mm, `set_native_enabled(on)` the native engine's on state (kept off while calibrating) |
| `set_input_active(active, reason="")`, `input_active`, `input_paused`, `input_reason` | the input gate (NATIVE.md "The input gate"): False while the surface isn't shown or its window hasn't the focus (another window, another workspace), with the reason for the status line. The native engine reads its touch device past the compositor, so while paused (`input_paused`: an engine attached, its device wanted, the gate closed) it plays nothing: its held notes end (Note Offs, then the rest values), the remote grid's device touches go up, the calibration and the touch samples get no device touches; active again, fingers down meanwhile are ignored until they lift. Listeners get `"input"`. The standalone app drives it from Qt's window state and niri's event stream (`inputgate.py`); a host showing the grid in its own window calls it on its own focus and page changes |
| `set_device_input(on)`, `device_input` | the native engine's touch device plays (default on); off: the host's own touches (`touch`) play instead (the Qt touch fallback, `screenfit.py`); the gate changes nothing then |
| `select_preset(n)` | the thunder layout's preset 1..9 (`thunder_preset` with its MIDI mode; README "Thunder layout"); the programmer's bar and a key 1..9 do the same, also with the native engine (`poll()` picks it up) |
| `velocity_curve` | hook: `fn(touch_down_event, fixed_velocity) -> velocity` (clamped 1..127); None: the fixed `velocity` (or the mapped one, `velocity_source`) |
| `set_sampling(on)` / `read_samples()` | the touch samples for a debug view (README "Touch debug and expression mapping"): every event's raw values and the expression it gave, as dicts; the native engine's ring while attached |
| `monitor` | `fn(bytes, text)` for every message sent (the bridge uses it for its MIDI monitor) |
| `zone()` | the channels in use: `{"mode": "mpe", "master", "members", "bend_range", "send_config", "playable"}` or `{"mode": "channel", "channel", "bend_range", "send_config", "playable"}` (`master` / `channel` may be None) |
| `settings`, `grid` (`mapper.Keygrid`: `cells`, `columns`, `rows`, `hit(x, y)`), `touches_info()`, `lit()`, `dump_state()` | read-only views |
| `lock` | the instrument's `RLock` (every method above takes it) |

### `Settings` (frozen dataclass; `Settings().updated(**changes)` checks and converts)

| key | default | |
|---|---|---|
| `scale` | `"major"` | a name of `scaler.SCALES` (major, minor, modes, pentatonics, blues, whole tone, chromatic, 17-TET, 19-TET, Bohlen-Pierce) |
| `tonic` | `0.0` | semitones above C; also a name: "D#", "Bb" |
| `octave` | `3` | the octave of the bottom-left cell (C3 = 48 with tonic C) |
| `layout` | `"chromatic"` | or `"in-key"` (a column per scale degree) |
| `row_offset`, `row_unit` | `5.0`, `"semitones"` | the row interval; unit `"semitones"` or `"steps"` (scale degrees) |
| `columns`, `rows` | `12`, `6` | 1..64, 1..32 |
| `show_outside` | `True` | out-of-scale cells dimmed (True) or hidden and not playable |
| `y_mode`, `y_drag_range` | `"drag"`, `1.0` | Y -> CC74: drag (64 at touch-down, ±64 per range cell heights) or `"absolute"` (in the cell) |
| `snap` | `True` | the note starts in tune; X relative to the touch-down point |
| `in_tune` | `0.3` | the in-tune band around each cell centre (fraction of the cell width, 0..0.9) |
| `velocity` | `100` | the fixed velocity (see `velocity_curve`) |
| `velocity_source`, `velocity_in_min`, `velocity_in_max` | `"fixed"`, `0.0`, `127.0` | or `"pressure"` / `"size"` / `"minor"` / `"area"`: the landing's raw `TouchEvent.pressure` / `size` / `minor` / their product mapped from [min, max] (`expression.py`) |
| `velocity_curve`, `velocity_out_min`, `velocity_out_max` | `1.0`, `1`, `127` | the mapped velocity: `out_min + round(level ** curve * (out_max - out_min))` |
| `z_source` | `"off"` | Z, a continuous contact value: `"pressure"`, `"size"`, `"minor"`, `"area"` |
| `z_target`, `z_cc` | `"pressure"`, `2` | Z to channel pressure, `"timbre"` (CC74 instead of Y / the pad distance) or `"cc"` (`z_cc`; on the pads not with `pad_angle_cc`) |
| `z_in_min`, `z_in_max`, `z_curve`, `z_out_min`, `z_out_max` | `0`, `127`, `1.0`, `0`, `127` | Z's mapping, as the velocity's |
| `z_smooth`, `z_continuous` | `0.0`, `True` | a low-pass's time constant in ms (0 off); False: only the strike's value |
| `mode` | `"mpe"` | `"mpe"` or `"channel"` (below) |
| `master` | `0` | MPE master channel: 0 (lower zone, members upwards), 15 (upper zone, members downwards), another (members upwards, no MCM), or **None: no master channel**, nothing is ever sent on one (members as for 0) |
| `member_count` | `15` | members next to the master (as many as fit) |
| `member_channels` | `()` | explicit members in allocation order (used as given; replaces master / count) |
| `exclude_channels` | `()` | never used as members |
| `channel` | `0` | the channel of `"channel"` mode; **None: nothing playable** (`playable` False, no MIDI) |
| `send_config` | `True` | send the MCM and bend ranges (MPE) or the channel's bend range (channel mode) |
| `bend_range`, `master_bend_range`, `channel_bend_range` | `48`, `2`, `2` | semitones |

Lists come as tuples (`as_dict()` gives lists); `member_channels` / `exclude_channels` also take a
text such as `"1,2,5-9"` (0-based).

### Tunings

A tuning retunes the 12 keys through each note's initial bend (README "Tunings"; tunings.py).
The settings `tuning` (a name of `tunings.tuning_names()`, "file:PATH"), `tuning_root` (the MIDI
note of the 1/1, None: the tonic), `tuning_reference_hz` (A4, None: 440) and `tuning_show_cents`
(display only) select one; a host gives its own as data:

```python
inst.set_tuning("zyn just", cents=[0, 111.73, 203.91, 315.64, 386.31, 498.04, 590.22, 701.96,
                                   813.69, 884.36, 1017.6, 1088.27], period_cents=1200, root=60)
inst.set_tuning(scl=open("slendro.scl").read(), use="scale")  # a Scala file's text
inst.set_tuning("pythagorean")   # select a known one
inst.set_tuning()                # back to 12-TET (the host's tuning dropped)
inst.tuning_info()               # name, cents, root, reference_hz, applied, note (status)
```

`cents`: the pitches of a period from the 1/1 (the leading 0 may be left out), ascending;
`use`: "auto" (12 pitches: the tuning; else the keygrid's and the hands' scale), "tuning",
"scale". It is stored in the settings (`host_tuning`: the pitches above the 1/1 with the period
last, as in a Scala file; `host_tuning_name`), so `to_dict` carries it (state version 9) and
`tuning` / `scale` name it. One host tuning at a time; SettingsError for bad data. The
instrument's `tuning_note` (also in the bridge's `statusText`) says when it isn't applied (a
scale with its own pitches) or can't be (channel mode: one bend). The native engine needs nothing:
the table carries the tuned pitches (the cells' and rows' float notes, the pads' detune).

Glide steps (`glide_quantize`, `glide_magnet`, `glide_slew_ms`; README "Glide steps") are plain
settings; `tuning:NAME` may name the host's tuning (`host_tuning_name`), so a host's 22-step
scale can be both the glide's grid and (with `use="scale"`) the keygrid's scale.

## Output modes

**`mpe`**: a member channel per note (MPE v1.0).

- The members: `member_channels` if given, else `member_count` channels next to the master (up
  from 0 or from None, down from 15); `exclude_channels` and the master are skipped. A new note gets the free member
  released longest ago (never used ones first, in order); with none free the oldest note is stolen
  (its Note Off first).
- Before every Note On, on the note's channel: pitch bend, CC74 and channel pressure with the
  note's initial values (at rest: bend 8192, CC74 64, pressure 0). Always sent, even when equal
  to the last values: zynthian's MPE expander relies on them.
- Then per-note pitch bend (±`bend_range`) and CC74 on moves, only when they change; the Note Off
  leaves the channel's bend (the release tail keeps its pitch).
- `start()` with `send_config`: the MCM (RPN 6 on the master: the zone's span from the master to
  the farthest member, excluded channels inside it count), RPN 0 = `bend_range` on every member
  and `master_bend_range` on the master, each closed with the null RPN. A zone that isn't
  standard (another master than 0 or 15, or members on the wrong side) gets no MCM, only the bend
  ranges. Without a master (`master` None) neither the MCM nor the master's bend range: only the
  members' bend ranges.

**`channel`**: plain notes on `channel`, for engines without MPE.

- The expression of the **most recently touched** held note goes out channel-wide (bend with
  ±`channel_bend_range`, CC74, pressure), like a normal keyboard's wheel and aftertouch. Moves of
  older notes change nothing audible until they are the latest again.
- When the latest note ends, the expression of the next most recent held note is sent; with no
  note left the rest values (bend 8192, CC74 64, pressure 0).
- The same MIDI note from two touches (the same note in two rows) sounds once: one Note On, the
  Note Off with the last release.
- `start()` with `send_config`: RPN 0 = `channel_bend_range` on the channel.
- `channel` None: nothing playable. Touches still light the grid and show their markers, no MIDI
  goes out (not even the configuration); `playable` is False and listeners get `"playable"`.

Changing the mode (or any channel setting) releases the held notes first, then switches. Poly
aftertouch is not a mode yet; `MidiOut.poly_pressure` exists for it.

### zynthian's channel modes

`chain_manager.mpe_input_mode(chain)` (zynthian-ui `docs/modulation.md` "Screens that send MPE")
gives one of these, 0-based, and `apply_channel_mode` takes it as it is:

| zynthian gives | ease-mpe does |
|---|---|
| `{"mode": "mpe", "master": 0, "members": [1, ..., 15], "channel": None, "shared": {...}}` | MPE, master 0, exactly these members (`member_channels`) |
| `"master": None` | no master channel: zynthian's global MIDI master channel is 0 and its router drops it, so nothing is sent there (no MCM, no master bend range); all 15 given members are used |
| `"shared": {ch: [chain_id, ...]}` | the members other chains would hear too (the UI input reaches every chain listening on that channel, also inactive ones) are left out with `avoid_shared=True` (the default), unless that leaves no member (then all are kept); keys may be ints or strings |
| `{"mode": "channel", "master": None, "members": [], "channel": ch, "shared": {}}` | channel mode on `ch` |
| `"channel": None` (channel mode) | nothing playable: `playable` False, no MIDI; the screen shows a hint (e.g. "no chain takes the notes") |

In MPE mode the dict's `channel` None is not applied (the channel-mode channel stays); in channel
mode its `master` None is not applied either. The router passes the UI input's member channels
unchanged (checked by the electra-engine session in a VM), so no translation is needed.

## The MIDI output (`ease_mpe.output`)

```python
class MidiOut:
    def raw(self, data: bytes): ...                    # one complete message (no running status)
    def note_on(self, chan, note, velocity): ...        # default: encodes and calls raw
    def note_off(self, chan, note, velocity=64): ...
    def pitch_bend(self, chan, value): ...              # 14 bit, 0..16383, centre 8192
    def cc(self, chan, controller, value): ...
    def channel_pressure(self, chan, value): ...
    def poly_pressure(self, chan, note, value): ...
    def rpn(self, chan, number, msb, lsb=None): ...     # default: CC101, CC100, CC6 (CC38), null RPN via cc()
    def close(self): ...                                # when the instrument lets go of it
```

Override `raw` for a byte sink, or the semantic methods your API has (and `raw` for the rest).
Ready-made: `CallbackOut(fn)`, `RecordingOut` (`.messages`, `.calls`, for tests), `NullOut`,
`alsa_seq.AlsaSeqOut(seq, port)` (the standalone default). The instrument wraps the output to
log every message for its monitor (encoded on the side; the output still gets the semantic
call).

[`examples/zyncore_midi_out.py`](../examples/zyncore_midi_out.py) is the zynthian adapter as a
stub (it takes the library object, it doesn't import zynthian; `tests/test_library.py` drives it
with a fake): `ui_send_note_on/off`, `ui_send_pitchbend_change`, `ui_send_ccontrol_change`,
`ui_send_chan_press`, and `ui_send_midi_event(buffer, len)` for poly pressure and anything else.

## State

`instrument.to_dict()`:

```json
{"format": "ease-mpe-settings", "version": 4,
 "settings": {"scale": "dorian", "tonic": 2.0, ..., "mode": "mpe", "member_channels": [], ...}}
```

JSON-safe, meant to be stored per chain (zynthian: in the chain's state for snapshots and ZS3).
`from_dict(state)` checks the format; keys it doesn't know (a state of a newer version) are left
out, missing keys get the defaults; a bad value raises `SettingsError` and changes nothing. The
version goes up when the meaning of a key changes; `from_dict` then converts.

A host that derives the channels from elsewhere (zynthian: from the chain's engine) calls
`apply_channel_mode(...)` after `from_dict`, so the stored channels don't win.

## The native realtime path

With `libeasempe` available (`ease_mpe.native.available()`), a host attaches a
`native.NativeEngine` to the instrument (`instrument.attach_native(engine)`): the touches come
from evdev on the library's thread, the MIDI goes to a JACK port, the instrument keeps computing
the table and shows the engine's touches (`instrument.poll()` at the frame rate; the bridge's
timer does it). Enable it only while the grid screen is on top (`set_native_enabled`), and gate
its device input by the window's focus (`set_input_active`, above). API, what is sent on
enable/disable/reset, the JACK names and the zynthian sketch: [NATIVE.md](NATIVE.md).

`release_all()` (also on settings changes, `stop()` and output swaps) sends the Note Offs, then
the rest values (bend 8192, CC74 64, pressure 0) on the channels that had notes, where they
differ from the last values sent; `reset()` adds CC123 on every channel notes play on.

## Threads

- Every `Instrument` method takes its `RLock`: touches can come from the UI thread (QML) or
  another thread (an evdev reader later), settings from the UI, all at once.
- The output and the listeners are called on the thread that made the change, with the lock
  held: keep them short and don't call back into another thread that waits for the instrument.
  An output that must send on a particular thread queues the messages itself.
- `EaseBridge` lives on the Qt thread. Its listener only marks what changed (under its own lock);
  a 16 ms timer reads the instrument and emits the Qt signals. So the instrument may be driven
  from any thread while the bridge shows it. MIDI goes out at once, not on the timer.
- A `GridHost` (the remote surface's host) has **one driving thread**: `tick()`, `frame()`,
  `frame_parts()`, the touches, the options (the Qt thread: its SurfaceBridge, or the host's own
  timer). From **any other thread** only two things: `snapshot()` (a plain-Python copy, read
  lock-free from the shared memory) and the posts `post_key`, `post_button`, `post_knob`,
  `post_ring`, `post_ring_key` (written at once). Every ring write (touches, parts, posts,
  EV_RESET, the hand-over) and every client change takes the host's producer lock (`host.lock`),
  so the ring keeps one producer; a post waits at most for one call of the driving thread.
  Details: "GridHost from other threads" below.

## The QML module `EaseMpe`

`engine.addImportPath(ease_mpe.qml_import_path())`, then `import EaseMpe`. Files:
`EaseView` (the playing view: one of the three below by the surface setting, with what belongs to
playing), `KeyGrid`, `KeyCell`, `TouchMarker` (the grid), `PadSurface` (the pads), `RemoteGrid` (a
client's grid: below), `RemoteSurface` (a client's grid, screen, buttons, knobs and arc), `ExpressionRings`,
`VelocityFlash` (the touches' expression), `EaseTheme` (the look), and the standalone app's
`TopBar` (settings), `StatusBar`, `MidiMonitor`. `qml_import_path()` also holds `Main.qml`, the
standalone window (one EaseView with the settings bar, the status line, the MIDI monitor and the
window's shortcuts around it).

### EaseView

The instrument's playing view, as the standalone shows it, without the window's chrome:

```qml
EaseView { engine: ease; surface: shownSurface; theme: EaseTheme { ... }; active: pageShown }
```

**The view owns its rect** (`blockInput`, default true): every touch, mouse and wheel event over it
stops there, also what it doesn't play (the native engine reading the device, `active` false, the
input gate closed, a gap or margin), so the host's items underneath (zynthian's screens under the
overlay) never get them. Global gestures the host keeps (an edge swipe) belong outside the view's
rect or in an item above it. `blockInput: false` lets what the surfaces don't take fall through.

It shows what `engine.surface` (the settings' `surface`) says: the keygrid (`KeyGrid`), the pads
(`PadSurface`: drums, handpan, hands, thunder) or the remote surface (`RemoteSurface`, grid mode);
the mode changes through the bridge (`ease.set("surface", "grid")`, `from_dict`). What belongs to
playing comes with it: the expression rings and the velocity flash (the surfaces'), the hands'
calibration over the surface (`showCalibration`), the touch debug view over the view (`showDebug`),
the key area's rect in the window for the native transform (`engine.setGridGeometry`, pushed when
the view, the mode, the remote surface's layout or the window's size changes), the native engine on
while it plays (`engine.setScreenActive`) and the remote surface shown to its client while it plays
in grid mode (`surface.visible`: GRID_VISIBLE and the parts' VISIBLE; hidden, the keys, buttons and
ring keys go up). Not in it: the settings bar (`TopBar`), the status line, the MIDI monitor, the
window's shortcuts: the host's own (Main.qml is one EaseView with them around it).

| property | default | |
|---|---|---|
| `engine` | required | the bridge (`EaseBridge`) |
| `surface` | `engine.grid` | the remote surface shown in grid mode (a `SurfaceBridge`; the bridge's own, or the host's given by `set_grid`; null: none, nothing shown in grid mode) |
| `theme` | `EaseTheme {}` | |
| `active` | `true` | it plays: the native engine on and the remote surface visible to its client while `active`, the item visible and the touch debug panel not over it (`playing`); false: shown only, its touch areas off. The standalone binds the window's visibility; a host binds whether its page is shown. The device's input gate is the instrument's (`Instrument.set_input_active`) |
| `multitouch`, `maximumTouchPoints`, `mouseEnabled`, `showNames`, `showMarkers` | as KeyGrid's | passed to the surface shown |
| `showRings`, `showRingLabels` | the settings' `touch_rings`, `touch_ring_labels` | |
| `showPanel` | `true` | the thunder's panel (PadSurface's) |
| `showDebug` | `true` | the touch debug view (`engine.debug.visible`) over the view: the overlay, or the panel covering it (Main.qml: false, its own covers the window); created only while shown |
| `showCalibration` | `true` | the hands' calibration over the view while it runs (Main.qml: false, its own lies over the settings bar too); created only while it runs |
| `mode` | read only | `"keygrid"`, `"pads"`, `"grid"` |
| `playing` | read only | `active && visible` and not under the debug panel |
| `playingSurface` | read only | the item the touches are normalised to (the keygrid, the pads, the remote surface's key area) |
| `surfaceRows` | read only | the rows shown (Main.qml sizes the settings bar's overlay by it) |
| `keyGrid`, `padSurface`, `remoteSurface` | read only | the items: only the mode's exists (created when the mode is entered, destroyed when it is left), the others null; `remoteSurface` null without a surface |

Only the mode's surface exists (a `Loader` each): creating one costs tens of ms on a weak device
(the Duet: the keygrid ~70 ms, the touch debug view ~75 ms), and a hidden one would still follow
every touch. A host holding one of the items keeps it only while its mode is shown.

`pushGeometry()`: the geometry again; EaseView sees its own moves and resizes, the mode's and
the window's size, not an ancestor's move: a host moving a parent calls it. The `surface` may
change while shown (a host switching clients): the one before is hidden, the new one shown and
laid out for the view. `tests/test_gui_view.py` embeds it in a plain `Item` without Main.qml.

### KeyGrid

| property | default | |
|---|---|---|
| `engine` | required | the bridge (or an object with the members below) |
| `theme` | `EaseTheme {}` | colours, type, sizes |
| `multitouch` | `true` | false: one finger at a time (single-touch screens; bind zynthian's `Theme.multitouch`) |
| `maximumTouchPoints` | `10` | with multitouch |
| `mouseEnabled` | `true` | the mouse plays as one finger |
| `inputEnabled` | `true` | false: show only (e.g. while an evdev reader plays) |
| `showNames` | `true` | note names on the cells |
| `showMarkers` | `true` | the touch markers (ring, trail, bend bar, values) |
| `showRings` | `true` | the expression rings around each touch (`ExpressionRings`: Z, CC74, the extra CC, the bend's arc; `VelocityFlash` at the strike); they read `engine.settings` (the Z mapping, the CC numbers) where the engine has it; Main.qml binds `Settings.touch_rings` |
| `showRingLabels` | `true` | the rings' values ("Z 87", "CC74 64"); `Settings.touch_ring_labels` |
| `markerSlots` | `max(10, maximumTouchPoints)` | the touches drawn at most (a fixed pool of markers, kept while the touch list changes) |
| `activeTouches` | read only | fingers down on the grid |

Signals (after the engine got the touch): `touchPressed(int id, real x, real y)`,
`touchReleased(int id, real x, real y)`.

It fills the size it gets (cells = width / columns × height / rows) and has no chrome of its
own: the settings bar is not part of it, a host shows its own settings UI and calls
`bridge.set(key, value)` / `bridge.apply({...})` or the instrument directly.

The engine interface KeyGrid uses: `columns`, `rows`, `cells` (list of maps: col, row, name,
role "tonic"/"scale"/"outside", visible, note), `revision` (bumped when lit cells or touches
change), `litRevision` (bumped only when the lit cells change: the cells bind it, so a moving
finger doesn't make every cell ask `cellLit` again), `cellLit(index)` ("", "held", "sounding"), `touches` (maps: id, x, y, x0, y0,
bend_semitones, timbre, stolen, velocity, z, extra, ...), `touchDown/touchMove/touchUp(id, x, y)`;
optionally `settings` (map: z_source, z_target, z_cc, pad_angle_cc, pad_bend, pad_bend_range)
for the rings.

### PadSurface

The drums, the handpan, the hands and the thunder layout (`Settings.surface`): the same properties and signals as KeyGrid
(`engine`, `theme`, `multitouch`, `maximumTouchPoints`, `mouseEnabled`, `inputEnabled`,
`showNames`, `showMarkers`, `showRings`, `showRingLabels`, `markerSlots`, `activeTouches`,
`touchPressed`, `touchReleased`; the rings at most two pad radii) and `showPanel` (default
`true`: the thunder's rounded panel behind its keys; `false`: nothing of its own behind the keys,
e.g. embedded in zynthian with `theme.background: "transparent"`, the keys straight on the
host's background: no rounded rect, no full-surface fill); the engine adds
`pads`, `pan`, `padLit(index)` (bound to `litRevision`) and `surface`, optionally `padGroups` (the hands' clusters),
`padPanel` (the thunder's panel) and
`settings.hands_show_degrees`; the theme's `handGroup` colours the hands' patches. A host shows KeyGrid or PadSurface by
`bridge.surface` and passes the shown one's geometry to `setGridGeometry` (its aspect lays out
the pads; without a bridge: `Instrument.set_aspect(width / height)`).

Rendering: the pads, their labels, the panel, the pan and the hands' patches are one cached layer
(a texture of the surface's size, 4x multisampled, drawn again only when a pad lights or goes
out); only the touches draw live on top. So a weak GPU (the Duet's Mali) draws a moving finger
as one textured quad plus the markers. An engine must not change `pads` per touch: each read of
a list property from QML converts the whole list (PadSurface reads it once per layout).

### RemoteGrid (the remote grid, doc/CONTROL_SURFACE_PLAN.md)

A client's keys and LEDs (norns, zynseq, `ease-mpe-grid-demo`), drawn from its shared memory
file; no MIDI. `RemoteGrid { surface: grid }` with `grid` a `ease_mpe.qt_surface.SurfaceBridge`
(the app's `ease.grid`). It needs the QML type `EaseMpeSurface.GridLevels`:
`qt_surface.register_types()` before loading the QML (EaseBridge calls it).

| property | default | |
|---|---|---|
| `surface` | required | the SurfaceBridge |
| `theme` | `EaseTheme {}` | `gridLed`, `gridKeyOff`, `gridKeyEdge`, `gridCurve`, `gridLabel`, `gridLabelOutline`, `gridGroup`, `gridRegion`, `gridGroupText`, `gridGap`, `gridGapScale`, `gridKeyRadius`, `gridLabelMinKey` |
| `showLabels` | `surface.showLabels` | the client's key labels (where a key is at least `theme.gridLabelMinKey` px) |
| `showGroups`, `showMarkers` | `true` | the groups (outline or region, with their names), the small touch markers |
| `inputEnabled`, `multitouch`, `maximumTouchPoints`, `mouseEnabled` | as KeyGrid's | |
| `keyArea` | read only | the item of the keys (square, letterboxed): its rect is what the touches are normalised to, and what a host gives `setGridGeometry` for the native transform |
| `keySize`, `columns`, `rows`, `ready` | read only | |

The key area is opaque (the gaps and the keys' corners are a mask over the LED texture, in
`theme.background`, or `theme.gridGap` where the background is transparent; with `theme.simple`
plain bars, square keys, no key edges; the rich look a multisampled layer with rounded keys and
`gridKeyEdge` outlines).

**SurfaceBridge** (`ease_mpe.qt_surface`, on the Qt thread): `SurfaceBridge(host=None,
route=None, timer=False)`. `host`: a `grid_host.GridHost` (default: one on the surface
directory); `route`: a function of a `TouchEvent` its touch slots go through (EaseBridge: the
instrument's touch source, whose `Instrument.grid_sink` is `bridge.sink`), None: straight to the
host; `timer`: tick on an own 16 ms timer (without EaseBridge, whose timer ticks it). Python:
`set_options(active, choice, slide, labels, size, settings=None)` (active: claim a client; the
settings for z), `tick()`, `sink(event)`, `close()`. QML: `status` (off, searching, taken,
waiting, ready), `statusText` ("grid: demo-0", "waiting for demo-0…"), `clientLabel`,
`clientName`, `clientInstance`, `clientTitle`, `clients` (the alive ones found), `sizes`,
`columns`, `rows`, `slide`, `showLabels`, `visible` (writable: the grid is shown, the client
sees `GRID_VISIBLE`; false: every key up), `levelRevision` (one per LED change),
`labelRevision`, `labels` ({x, y, text}), `groups` ({x1, y1, x2, y2, style, region, name}),
`title` (the client's title line), `script`, `touches` ({id, x, y, kx, ky}),
`touchDown/touchMove/touchUp(id, x, y)` (normalised to the key area).

### RemoteSurface (a client's whole surface: the combined view)

`RemoteSurface { surface: grid }` shows what the client offers by its features (version 1.1 of
the surface, CONTROL_SURFACE_PLAN.md §10): the grid (a `RemoteGrid` inside), the display (norns'
screen), the buttons and knobs (K1–K3, E1–E3) and the arc's rings, placed by
`ease_mpe.surface_layout` (Qt-free) for the item's size; with only a grid it is a `RemoteGrid`.
One touch area covers it all: the touches go to `surface.touchDown/...` normalised to the key
area (`keyRect`, the native transform's grid rect: give it to `setGridGeometry`), and the host
(`GridHost`) gives a touch landing on the keys to the grid and the others to the parts
(`ease_mpe.surface_parts`: the gestures in README "Remote grid"). It needs the QML types
`EaseMpeSurface.SurfaceDisplay` and `RingLevels` too (`qt_surface.register_types()`).

| property | default | |
|---|---|---|
| `surface`, `theme`, `inputEnabled`, `multitouch`, `maximumTouchPoints`, `mouseEnabled` | as RemoteGrid's | the theme's `surface*` colours: the screen's edge, the buttons, the knobs, the ring dot and key, `surfaceStartingOpacity` |
| `keyRect` | read only | the key area in the item ({x, y, width, height}: the whole item without a grid) |
| `keyArea` | read only | the item of the keys (the RemoteGrid's), else the RemoteSurface |

SurfaceBridge's additions: `setViewSize(w, h)` (RemoteSurface calls it), `layout` (the rects:
key, grid, screen, controls, arc; circles {cx, cy, r, x, y, size}: buttons, knobs, rings;
`arrangement`), `starting` (the client's `client_state` STARTING: the screen dimmed, the controls
greyed, the events still go), `hasGrid`, `hasDisplay`, `hasControls`, `hasArc` (what the client
offers), `showDisplay`, `showControls`, `showArc` (the settings `grid_screen`, `grid_controls`,
`grid_arc`, passed in `set_options`' settings), `buttons` ({name, led, modifier}), `knobs`
({name, steps}), `heldButtons`, `heldRingKeys` (bit masks), `knobPositions` (the steps sent),
`touchedParts`, `arcRevision`, `ringCount`, `ringNames`, `displayRevision`, `displayError`
("norns_host not installed": the display's renderer is norns-ease's `norns_host.display`,
imported when a frame in norns' format comes), `displayFrame`; Python `render_display(w, h)`.
`grid_host.GridHost` (Qt-free): `set_view(w, h)`, `set_show(display, controls, arc)`,
`frame_parts()` (the arc, controls and display blocks when they moved), `layout`,
`layout_revision`, `offered()`, `parts` (`surface_parts.Parts`), `display`, `display_info`,
`arc`, `controls`. The host flags: `*_PLUGGED` for every part the client offers while the host
is active, `*_VISIBLE` while it is shown (the surface visible, the part's switch on).

**GridHost** (`ease_mpe.grid_host`, Qt-free; one driving thread, and `snapshot` / `post_*` from
any: below): `GridHost(directory=None, choice="auto", slide=True, size="auto", name="ease-mpe")`;
`set_active(on)` (scan and claim / release), `set_visible(on)`, `set_choice(choice)`,
`set_slide(on)`, `set_size("16x8")`, `tick()` (the scan once a second, the heartbeats, a
restarted client), `frame()` (the blocks when their seq moved: `grid`, `labels`), `touch(kind,
id, x, y, time_us, pressure, size, minor)` (key events), `sink(event)` (a `TouchEvent`, the client
woken at once), `flush()` (wake the client), `release_all()`, `info()`, `status_text()`, `shape`,
`held()`, `touches()`, `close()`. `settings`: a `Settings` for z (the Z mapping).
`set_native(engine)` (a `native.NativeEngine`, None: none): while a client is claimed and
alive the engine's thread writes the key events and `touch` posts to it (the hand-over:
doc/CONTROL_SURFACE_PLAN.md §5); `native_writes` says whether it does; `samples(list)` takes the
engine's touch samples (its markers follow the engine's touches). With an Instrument:
`Instrument.set_grid_host(host)` wires it (`grid_sink`: the touches, `grid_samples`: the samples
from `poll`, `grid_native`: called with `Instrument.grid_engine` whenever it changes, before the
engine is detached).

#### GridHost from other threads

For a controller thread (zynthian's DBM controller showing a norns on a Maschine, say) next to
the driving one:

- **`snapshot(since=None) -> dict`**: the surface as plain Python, read from the shared memory
  with the blocks' sequence locks, without the producer lock (a poller never waits for `tick` nor
  holds it up): `status`, `status_text`, `writer` ("python" / "native"), `visible`, `attach`
  (counts the clients claimed), `client` (name, instance, label, title, state "STARTING" /
  "READY" / "STOPPED", features as names, alive; None without a client), `grid` (seq, cols, rows,
  intensity, levels: rows top first), `arc` (seq, rings, intensity, levels [ring][64]), `labels`
  (seq, title, script, keys {x, y, text}, groups {x1, y1, x2, y2, style, name}, rings: the
  names), `controls` (seq, buttons {name, led (None: none), modifier}, knobs {name, steps}),
  `held` (seq, keys [[x, y]], ring_keys, buttons_seq, buttons: indexes), `changed` (the parts
  read now). Given the last snapshot (`since`), a part whose seq didn't move (same `attach`) is
  taken over from it unread. A part is None without a client or while its writer held it through
  every try (it comes with the next one). Only the mapping's lifetime is guarded: a snapshot
  holds an internal lock while it reads, and `tick`'s detach (a client lost, restarted or another
  chosen) waits for it, so the memory isn't unmapped under it.
- **The posts**, written at once (not at the next tick; the held block or the held buttons
  before the event, then the client woken):
  - `post_key(x, y, down, time_ns=None) -> bool` (the client's key, 0-based, y from the top),
  - `post_button(index, down, time_ns=None) -> bool` (0-based: K1 is 0),
  - `post_ring_key(index, down, time_ns=None) -> bool`,
  - `post_knob(index, steps, fine=False, time_ns=None)` (detents, + clockwise: one EV_KNOB),
  - `post_ring(index, ticks, fine=False, time_ns=None)` (1024 a turn: one EV_ENC).

  The bools: False when nothing changed (held by a post already / not held by one). Errors as
  the control socket's (`grid_host.SurfaceError`): no client (or it lapsed), not offered ("has no
  knobs"), out of range ("no key 16,0", "no button 3: buttons 0..2"); the ranges are the
  client's (its grid shape, its controls block, its rings), not the view's: the posts work while
  the surface is hidden or has no layout, and a part's switch (`grid_controls`) doesn't let go
  of them. Letting go (`down` False) never raises. A post holds a key, button or ring key as one
  more finger would: down for the first holder, up for the last (a finger and a post on one key:
  up when both let go; the control socket's press and a post: two holders); its events carry no
  finger (`EV_NO_TOUCH`) and no position (flags 0). While the native engine has the ring they go
  to it (`easempe_remote_grid_post`, in order with its touches; a posted key needs libeasempe
  2.3). Anything that puts every key up lets go of the posts too: hiding the surface, losing the
  client, a hand-over (the engine taking the ring or giving it back, another shown host).

`tests/test_grid_threads.py`: the posts (Python and native writer, event for event), the snapshot
(also while tick attaches and detaches), and a stress run: tick at the frame rate with touches on
one thread, posts and snapshots on two others, the client popping on a fourth, with and without
the engine and with hand-overs: no key down twice or up without a down, nothing dropped, the held
blocks as the events say.

#### Several hosts, the shown host and the engine

A process may host several clients' surfaces at once (zynthian: one per norns chain), a
`GridHost` each, every one claimed from its client's start (the client plugs its grid and arc
while a host is there). The native engine (one per process: one touchscreen) writes the key
events for **one** of them: the one shown. `Instrument.set_grid_host(host)` (or, with an
`EaseBridge(own_grid=False)`, `bridge.set_grid(surface_bridge)`, which calls it) says which:
the instrument's touches, the engine's samples and the engine's key events go to it; switching
hands over: the old host takes the ring back (the engine lets go of its memory, its keys up;
then the old host lets go of its own touches and posts), and the new one gets the engine if it
has a live client (a finger down at the switch is ignored until it lifts). The others write
their own ring (the posts from a controller thread, say).

**Ticking:** one driver per host (two timers ticking one host is a must-not: the driving thread
is one). The shown host at the frame rate (16 ms: its touches, drawing); hidden hosts may tick at
~100 ms (the heartbeat every 250 ms, a client's lapse 2 s, a restart). The posts don't wait for a
tick (a hidden host's controller is as quick as the shown one's), nor does `snapshot`.

### EaseBridge (`ease_mpe.qt_bridge`)

**A host's mode picker** (zynthian's top bar): `bridge.surfaceModes` (Python
`settings.SURFACE_MODES`) lists the modes in order, each `{id, label, midi, setup}`: `keygrid`
"Keys", `drums` "Drums", `handpan` "Handpan", `hands` "Hands" (setup `calibration`: optional,
`startCalibration(hand)`; without it the default hand size), `thunder` "Thunder", `grid` "Grid"
(`midi` false: a remote surface's client, setup `client`: `grid_client`, e.g. `norns-2`). Pick one
with `bridge.set("surface", id)`; each mode's own settings (the drum rows, the handpan scale, the
thunder preset, …) are further settings, all in `to_dict()`. A synth chain offers the modes with
`midi`, a norns chain `grid`.

`EaseBridge(instrument, parent=None, own_grid=True)`; create it on the Qt thread. Besides the engine
interface:
`settings` (map, 0-based channels), `set(key, value) -> bool`, `apply(map) -> bool` (several
at once; refused: false and the reason in `statusText`), `zone` (map), `zoneText` ("MPE lower
zone: master 1, members 2-16, bend ±48", "MPE, no master, members 2-16, ...", "No channel:
nothing playable"; 1-based), `scaleNames`, `tonicNames`, `layoutNames`,
`yModeNames`, `modeNames`, `playable`, `statusText`, `settingsVisible`, `monitorVisible`,
`logLines`, `sendConfig()`, `clearLog()`, `debug` (the touch debug view's state,
`qt_debug.DebugBridge`; `TouchDebug { engine: bridge }` shows it, which needs the QML type
`EaseMpeDebug.TracePlot` that the bridge registers), `qtContact` / `touchContact(id, pressure,
width, height)` (Qt's contact values where they are real: X11, eglfs); Python: `source` (its
TouchSource), `log(text)`, `post_status(text)`, `detach()` (stop following the instrument).
`grid`: the remote grid's SurfaceBridge shown (`gridChanged`). `own_grid` True (the standalone):
the bridge's own, claimed while `Settings.surface` is "grid", its options from `grid_client`,
`grid_slide`, `grid_labels`, `grid_size`, ticked by the bridge's timer. `own_grid` False (a host
with one surface per client): none until `set_grid(surface)` gives the host's shown one (None:
none); the bridge neither sets its options nor ticks it, and `set_grid` makes it the instrument's
shown host (`Instrument.set_grid_host`: the engine follows).

### EaseTheme (every one a property with a default)

| property | default | |
|---|---|---|
| `simple` | `true` | the plain look, cheap on a weak GPU (doc/QML_PERFORMANCE.md): square cells and keys, no border on a held cell or pad, no antialiased edges, no gradients, no multisampled layers, no colour fades, solid distance lines; the states read by colour. `false`: the rich look (rounded, outlined, smoothed edges, gradients) |
| `background` | `#121316` | behind the cells and pads; `"transparent"`: nothing drawn (the host's own background shows) |
| `tonic`, `inScale`, `outside` | `#2f63c8`, `#3a3d47`, `#1d1e23` | cells by role |
| `held`, `sounding`, `echo` | `#f2c14e`, `#9c7f32`, `#3f8f6a` | a touched cell, cells of a sounding note (any row), incoming notes (phase 2) |
| `text`, `textDim`, `textOnLit` | `#e4e4ea`, `#7c7d86`, `#1a1a1a` | note names, outside cells' names and labels, names on lit cells |
| `marker`, `markerStolen` | `#ffffff`, `#808080` | the touch ring, its trail, a held cell's border (the rich look) |
| `bendUp`, `bendDown` | `#f28c4e`, `#4ec2f2` | the bend bar |
| `zRing`, `timbreRing`, `bendRing`, `ccRing`, `velocityRing` | `#ff6fd8`, `#5ee0a0`, `#f28c4e`, `#a08cff`, `#ff5c5c` | the expression rings: Z, CC74, the bend's arc, the extra CC, the velocity's flash |
| `ringScale` | `#33ffffff` | the rings' scale circle (the largest value) |
| `bar` | `#1b1c20` | the settings and status bars |
| `fontFamily` | `""` (Qt's) | |
| `fontSize` | `14` | the bars' text (px) |
| `cellLabelScale`, `cellLabelMin` | `0.2`, `9` | note names: part of the cell's smaller side, least px |
| `markerTextSize` | `12` | the marker's values |
| `cellGapScale`, `cellGapMin`, `cellRadius` | `0.03`, `1`, `0` (`0.08` with `simple: false`) | gap and corner radius as parts of the cell's smaller side |
| `touchTarget` | `44` | the bars' controls (px; bind zynthian's `Theme.fingerPx`) |
| `markerMin` | `28` | the least touch ring (px) |

```qml
KeyGrid {
    engine: screen.bridge
    multitouch: Theme.multitouch
    theme: EaseTheme {
        background: Theme.background; tonic: Theme.select; inScale: Theme.panel
        held: Theme.marker; marker: Theme.text; text: Theme.text; textDim: Theme.disabled
        fontFamily: Theme.textFamily; touchTarget: Theme.fingerPx
    }
}
```

### Sizes

Checked offscreen (screenshots) at 800×480 (zynthian V5), 1280×800 (the Duet at scale 1.5) and
480×320 (V4). The default grid, 12 × 6, filling the screen gives cells of 66 × 80 px at 800×480
and 40 × 53 px at 480×320 (both ≥ 40 px). A host with a small screen may want fewer columns (`columns=8`). The
standalone bar wraps its controls into rows (44 px each) and lies over the grid while open where
pushing the grid down would leave rows lower than `touchTarget`.

## zynthian integration (sketch)

As agreed with the qt6-port and electra-engine sessions; the names on zynthian's side are
theirs to choose.

```python
# zynqt/screens/keygrid.py
import ease_mpe
from ease_mpe import Instrument, MidiOut
from ease_mpe.qt_bridge import EaseBridge
from zyncoder.zyncore import lib_zyncore

class ZynCoreMidiOut(MidiOut):          # examples/zyncore_midi_out.py, copied or imported
    ...

class KeygridScreen(QObject):
    def __init__(self, zyngui):
        self.instrument = Instrument(ZynCoreMidiOut(lib_zyncore))
        self.bridge = EaseBridge(self.instrument, self)     # exposed as a property for QML

    def show(self, chain):
        state = chain.get_option("keygrid")                 # wherever zynthian keeps it
        if state:
            self.instrument.from_dict(state)
        # the channels come from the chain's engine, not from the stored state
        self.instrument.apply_channel_mode(self.chain_manager.mpe_input_mode(chain), send_config=False)

    def hide(self, chain):
        self.instrument.release_all()
        chain.set_option("keygrid", self.instrument.to_dict())
```

- **Import path:** once per QML engine, next to `anton_widget.setup(engine)` in
  `zynthian_qt_main.py`: `engine.addImportPath(ease_mpe.qml_import_path())` (with an
  `ImportError` guard: ease-mpe is an optional package).
- **QML:** a `KeygridScreen.qml` with `KeyGrid` filling the screen, the theme bound as above,
  `multitouch: Theme.multitouch`, and zynthian's own settings sheet (scale, tonic, layout, rows,
  octave, Y mode, snap, outside) calling `screen.bridge.set(...)`; no `TopBar`.
- **Channels:** `apply_channel_mode` with the helper's dict as it is (0-based; the table above).
  `send_config=False`: zynthian configures the synth itself (its MCM / RPN 0 might not reach the
  synth through the expander anyway). The global MIDI master channel is already left out of the
  helper's `members` (and `master` None when it is 0); `shared` members are avoided by default.
- **Nothing playable:** with `channel` None the screen shows a hint; follow
  `instrument.playable` (a listener on `"playable"`, called on the thread of the change) or the
  bridge's `playable` property in QML.
- **Output:** `ui_send_*` inject into zynthian's router as UI events, so the chain's MIDI path
  (the MPE expander, per-note modulation) sees them like a controller's.
- **Threads:** the screen drives the instrument on the Qt thread (touches from QML); zyncore's
  send functions are fine there.
- **Snapshots / ZS3:** `to_dict()` per chain; restore with `from_dict` then `apply_channel_mode`.
- **Single-touch screens:** `multitouch: Theme.multitouch` lets one finger play (no chords).

### The ease-mpe view of zynthian's chains (several norns)

What zynthian's Qt UI builds (zynthian-ui `zynqt/ease_view.py`, "the ease-mpe view of a chain,
switched with the zynthian view"): one `Instrument` and one `EaseBridge` for the whole UI, the
chain's own state in it while its view is shown, and a remote surface per norns chain. The names
are zynthian's to choose.

```python
from ease_mpe import Instrument
from ease_mpe.grid_host import GridHost
from ease_mpe.qt_bridge import EaseBridge
from ease_mpe.qt_surface import SurfaceBridge

class EaseView(QObject):
    def __init__(self, ui):
        self.instrument = Instrument(ZynCoreMidiOut(lib_zyncore))       # one for the whole UI
        self.bridge = EaseBridge(self.instrument, self, own_grid=False)  # QML: zyn.ease.bridge
        self.hosts = {}                         # norns instance -> SurfaceBridge (its GridHost)
        self.timer = QTimer(self, interval=16)  # the one tick driver of every host
        self.timer.timeout.connect(self.tick)
        self.ticks = 0

    def chain_started(self, n):                 # a norns chain's start: claimed from now on
        sb = SurfaceBridge(GridHost(choice=f"norns-{n}", name="zynthian"), parent=self)
        sb.set_options(True, f"norns-{n}", True, True, "auto", self.instrument.settings)
        self.hosts[n] = sb                      # set_options(True, ...): set_active(True)

    def chain_stopped(self, n):
        sb = self.hosts.pop(n)
        if self.bridge.grid is sb:
            self.bridge.set_grid(None)
        sb.close()
        sb.deleteLater()

    def show(self, chain):                      # the chain's ease-mpe view shown
        state = chain.ease.get("state")
        if state:
            self.instrument.from_dict(state)    # a norns chain's: surface "grid"
        if self.instrument.settings.surface != "grid":
            self.instrument.apply_channel_mode(self.chain_manager.mpe_input_mode(chain), send_config=False)
        self.bridge.set_grid(self.hosts.get(norns_instance(chain)))  # the shown host: the engine follows

    def hide(self, chain):
        self.instrument.release_all()
        chain.ease["state"] = self.instrument.to_dict()  # saved with the chain (snapshots, ZS3)

    def tick(self):                             # the shown host every 16 ms, the others ~100 ms
        self.ticks += 1
        for sb in self.hosts.values():
            if sb is self.bridge.grid or self.ticks % 6 == 0:
                sb.tick()
```

```qml
// over the chain's controllers while its ease-mpe view is shown
EaseView {
    engine: zyn.ease.bridge                // surface: engine.grid, the shown chain's
    active: zyn.ease.shown && visible      // plays: the engine on, the surface visible to norns
    multitouch: Theme.multitouch
    theme: EaseTheme { background: Theme.background; ... }
}
```

- **Visible:** `EaseView` sets the shown surface's `visible` while it plays (`active`) and clears
  the one before when the shown chain changes; the hidden chains' hosts stay claimed (PLUGGED)
  and not visible. A host showing a `RemoteSurface` without EaseView sets `surface.visible`
  itself while it is shown.
- **A controller thread** (the DBM controller showing a norns on a hardware controller) reads
  a host with `snapshot()` and presses with `post_key` / `post_button` / `post_knob` /
  `post_ring` / `post_ring_key` ("GridHost from other threads"), also for the chains not shown.
- **The native engine:** one, attached to the one Instrument (`attach_native`); it writes for
  the shown host only (`set_grid`); the input gate from zynthian's focus and page changes
  (`Instrument.set_input_active`).

Must-nots:

- **One host from two threads**, except `snapshot()` and the posts: `tick`, `frame`, the touches,
  `set_*` stay on the Qt thread (the controller thread never calls them).
- **Two tick drivers for one host**: one timer ticks them all (a `SurfaceBridge(timer=True)` or
  an `EaseBridge(own_grid=True)` ticking a host the common timer ticks too is two).
- **Two native engines on one touchscreen**: one engine (one evdev reader, one JACK client) per
  process, and not a second process's.
- **The standalone keeper on a zynthian device** (`ease-mpe-keeper`, the `ease-mpe` user
  service): a second ease-mpe would read the same touchscreen past the compositor and compete
  for the norns' surface files (its `--grid-client auto` claims any unclaimed one).

## Packaging

`pyproject.toml` (setuptools, no dependencies; PySide6 is the optional extra `gui`, a system
package in the distributions): the package `ease_mpe` with the QML as package data, console
scripts `ease-mpe` and `ease-mpe-touch-probe`; `data/ease-mpe.desktop` and `data/ease-mpe.svg`
for the distribution packages (not installed by the wheel). The tests run from a source tree
(`QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests -t .`) without an ALSA
sequencer, a config or a writable home.
