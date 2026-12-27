# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The instrument: touches in, MPE out (MEC's pipeline as an idea: touch -> mapper -> scaler ->
voices -> MPE). Qt-free; the Qt bridge, the headless run and the tests drive the same object.

Expression (doc/ARCHITECTURE.md "Expression"):

- **X -> pitch bend with glide.** A touch plays the note of the cell it lands on. Its pitch then
  follows X along the landing cell's row: the "virtual column" v runs over the column centres
  (centre of column c at c) and the pitch is the row's notes interpolated between neighbouring
  centres, so a glide of one cell width ends exactly on the neighbour's note (also in in-key
  layouts with uneven steps, and beyond the grid's edges).
- **Snap** (default): v starts at the landing cell's centre wherever the finger lands, and moves
  with the finger relative to its touch-down point, so a note starts in tune and vibrato is centred
  on the touch-down point. Without snap, v is the absolute X position from the start.
- **In-tune band:** around every column centre a band of ``in_tune`` cell widths is flat (the
  exact note); between the bands the pitch ramps linearly. A resting finger, its landing jitter
  and the jump when a touch panel releases its touch-down lock (the Duet holds the position for
  about 0.7 s after landing, then jumps by the finger's drift) stay in tune; a glide that stops
  near a cell centre lands in tune. Vibrato wider than the half band comes through, steepened
  by 1 / (1 - in_tune); 0 turns the band off.
- **Y -> CC74:** "drag" starts at 64 and moves 64 steps per ``y_drag_range`` cell heights from the
  touch-down point; "absolute" is the position inside the landing cell's row (0 at the bottom,
  127 at the top, clamped).
- Velocity is fixed (``velocity``), or mapped from the landing's raw contact value
  (``velocity_source``, expression.py); ``Instrument.velocity_curve`` is a hook for a curve.
- **Z** (``z_source``, off by default): a contact value (pressure, size, area) mapped to channel
  pressure, CC74 or another CC, at the strike and while the touch is down (expression.py).

The host's API (doc/EMBEDDING.md): ``Instrument(output, settings)``; ``touch(event)`` (or a
``TouchSource`` connected to it); ``apply_settings(**changes)``, ``apply_channel_mode(dict)``;
``output`` (swappable at runtime); ``to_dict()`` / ``from_dict()``; ``add_listener(fn)`` for
change notifications ("cells", "touches", "settings", "midi", "output", "playable", "calibration",
"input");
``playable``
(False: no engine takes the notes, the grid plays silently); ``attach_native(engine)``: the native
realtime path (native.py, doc/NATIVE.md) plays instead, fed with this instrument's table;
``set_input_active(active, reason)``: the input gate (the device's touches play only while the
surface is shown and has the focus, doc/NATIVE.md "The input gate"). Every
public method takes
the instrument's lock, so the instrument may be driven from the UI thread or another one; the
listeners and the output are called on the thread that made the change, with the lock held.
"""

import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from . import calibration as cal
from . import expression as ex
from . import glide as gl
from . import pads as pd
from . import scaler as sc
from . import tunings as tn
from .mapper import Cell, Keygrid
from .midi import describe
from .mpe_out import bend_semitones, bend_value, make_out
from .output import MidiOut, TapOut, as_output
from .settings import (IN_KEY, MODE_CHANNEL, PAD_VELOCITY_DISTANCE, SURFACE_GRID, SURFACE_KEYGRID, Settings,
                       SettingsError, Y_ABSOLUTE)
from .touch import CANCEL, DOWN, MOVE, UP, TouchEvent

MIDI_LOG = 64
# The touch samples kept for the debug view (set_sampling) in the Python path
SAMPLES = 4096
# A cell counts as sounding (lit) while a touch's pitch is this close to its note (semitones)
LIT_TOLERANCE = 0.05
# The settings of the MIDI channels: a change sends the configuration again
DISPLAY_KEYS = ("touch_rings", "touch_ring_labels", "hands_show_degrees", "tuning_show_cents", "grid_client",
                "grid_slide", "grid_labels", "grid_size", "grid_screen", "grid_controls", "grid_arc")
"""Settings only the surfaces' drawing (and the remote grid's host) reads: changing them keeps
the held notes."""
CHANNEL_KEYS = ("mode", "master", "member_count", "member_channels", "exclude_channels", "channel",
                "send_config", "bend_range", "master_bend_range", "channel_bend_range")

Listener = Callable[[str], None]
VelocityCurve = Callable[[TouchEvent, int], int]


def glide_curve(v: float, note_of: Callable[[int], float], in_tune: float) -> float:
    """The pitch at virtual column v (centre of column c at c): flat within ±in_tune/2 of each
    centre, linear in between."""
    base = math.floor(v)
    t = v - base
    low = note_of(base)
    half = in_tune / 2
    if t <= half:
        return low
    high = note_of(base + 1)
    if t >= 1 - half:
        return high
    return low + (high - low) * (t - half) / (1 - in_tune)


@dataclass
class ActiveTouch:
    id: int
    cell: Cell
    channel: int | None
    """The MIDI channel of the note, 0-based (None: nothing playable, no MIDI)."""
    note: int
    """The MIDI note of the Note On."""
    u0: float
    """The touch-down X in column units (centre of column c at c)."""
    r0: float
    """The touch-down Y in row units from the bottom."""
    x0: float
    y0: float
    x: float
    y: float
    pitch: float
    bend: int
    timbre: int
    pressure: int = 0
    velocity: int = 0
    stolen: bool = False
    pad: int = -1
    """A pad surface: the landing pad's index (cell is (pad, 0)); u0 / r0 are then the
    touch-down position in the pad's frame (lx0, ly0)."""
    distance0: float = 0.0
    """Pads: the distance from the pad centre in its drawn radii (pads.py d), at the strike and
    now."""
    distance: float = 0.0
    angle: float = 0.0
    extra: int | None = None
    expression0: float = 0.0
    """Pads: the expression's distance at the strike (pads.py e0)."""
    expression: float = 0.0
    """Pads: the expression's distance now (pads.py e)."""
    zf: ex.ZFollower = field(default_factory=ex.ZFollower)
    """Z (expression.py): the smoothed level and the value sent."""
    glide: gl.Follower | None = None
    """The glide steps (glide.py) of a slide, None: continuous."""
    sent: list = field(default_factory=list)
    """A controller pad (pads.py ACTION_XYZ / BUTTON / SLIDER; note -1): the values it sent last
    ([x, y, z], [value]), None: none."""


class Instrument:
    def __init__(self, output: "MidiOut | Callable[[bytes], None] | None" = None,
                 settings: Settings | None = None):
        """``output``: a MidiOut (output.py), a function of the bytes, or None (nothing is sent
        until ``output`` is set)."""
        self.lock = threading.RLock()
        self.settings = settings or Settings()
        self.listeners: list[Listener] = []
        """Called with what changed: "cells" (the layout), "touches", "settings", "midi",
        "output", "playable" (playable changed), "calibration" (the hands' calibration), "input"
        (the input gate or the device input: input_paused, input_reason)."""
        self.monitor: Callable[[bytes, str], None] | None = None
        """Called with every message sent and its description (the MIDI monitor)."""
        self.velocity_curve: VelocityCurve | None = None
        """A hook: (the touch-down event, the fixed velocity) -> the Note On velocity."""
        self.midi_log: deque[tuple[str, str]] = deque(maxlen=MIDI_LOG)
        self.touches: dict[int, ActiveTouch] = {}
        self.native = None
        """The native engine (native.NativeEngine) while attached: it plays, this computes its
        table and shows its touches."""
        self._native_seq = -1
        self._sampling = False
        self._samples: deque[dict] = deque(maxlen=SAMPLES)
        self.aspect = 1.0
        """The playing surface's width / height in pixels (set_aspect): the pads' geometry."""
        self.surface_mm: float | None = None
        """The playing surface's height in mm (set_surface_mm; None: unknown, pads.DEFAULT_SURFACE_MM):
        the hands' calibration in surface units."""
        self.mm_source = "default"
        """Where surface_mm comes from: "evdev", "screen" or "default"."""
        self.calibration: cal.HandCalibration | None = None
        """The hands' calibration while it runs (start_calibration): nothing plays meanwhile."""
        self.calibration_note = ""
        """The last calibration's outcome for the status line ("" none)."""
        self._native_enabled = True
        self._device_input = True
        self._input_active = True
        self.input_reason = ""
        """Why the input is paused (set_input_active), "" while active."""
        self._device_down: set = set()
        self._gate_ignored: set = set()
        self.clock: Callable[[], float] = time.monotonic
        """The calibration's clock (seconds; tests replace it)."""
        self._output = as_output(output)
        self._tap = TapOut(self._output, self._sent)
        self._pending_preset = 0
        self._native_selects: set[int] = set()
        self.grid_sink: Callable[[TouchEvent], None] | None = None
        """On the remote grid (settings.surface "grid"): the touches go here and nothing plays
        (no MIDI; grid_host.GridHost.touch)."""
        self.grid_samples: Callable[[list[dict]], None] | None = None
        """On the remote grid with the native engine: its touch samples (``poll``;
        grid_host.GridHost.samples)."""
        self.grid_native: Callable[[object], None] | None = None
        """Told the engine the remote grid's events go to (``grid_engine``) whenever it changes
        (grid_host.GridHost.set_native): before it is detached, it's None."""
        self._grid_host = None
        self._engine_quiet = False
        self._build()

    # Setup

    def _build(self) -> None:
        s = self.settings
        in_key = s.layout == IN_KEY
        scale = tn.find_scale(s.scale, s)
        scaler = sc.Scaler(scale, s.tonic, s.octave, s.row_offset, s.row_unit,
                           sc.STEPS if in_key else sc.SEMITONES)
        retuning = tn.retuning(s, s.tonic)
        # A scale with its own pitches (17-TET, a Scala scale) isn't retuned; the fixed notes of
        # the drums, the handpan and the thunder always are
        applied = retuning is not None and (s.surface not in (SURFACE_KEYGRID, "hands") or tn.twelve_tone(scale))
        self.tuning_note = tn.status_note(s, applied)
        """Why the tuning doesn't play as set ("" when it does or there is none): the status line."""
        self.grid = Keygrid(s.columns, s.rows, scaler, s.show_outside,
                            retuning.pitch if applied and s.surface == SURFACE_KEYGRID else None)
        self.pads = pd.build_surface(s, self.aspect, self.surface_mm)
        """The pads (pads.PadSurface) on the drums, handpan and hands surfaces, None on the keygrid."""
        tonic = pd.tuning_tonic(s, self.pads)
        self.glide = gl.grid(s, scale, tn.retuning(s, tonic), tonic)
        """The glide steps' grid (glide.py), None: off."""
        self.midi = make_out(self._tap, s)
        if self.native is not None:
            self.native.set_table(self.grid, s, self.pads, self.glide)
            self._engine_state()

    @property
    def remote_grid(self) -> bool:
        """The remote grid is shown: the touches go to grid_sink, nothing plays."""
        return self.settings.surface == SURFACE_GRID

    def _engine_state(self, force: bool = False) -> None:
        """The native engine is quiet while a calibration runs or the remote grid is shown (it
        only records its touches, for those; on the remote grid it writes the key events itself,
        ``grid_engine``) and while the input gate pauses it (input_paused); after that, or with
        ``force`` (set_native_enabled), it plays as the screen says. The device's touches play
        while the host wants them (set_device_input) and the gate is open: closing, the engine is
        disabled first (its held notes end with the rest values, new touches are ignored), then
        the device input goes off (the remote grid's device touches go up); opening, the other
        way round (fingers already down are ignored until they lift)."""
        quiet = self.calibration is not None or self.remote_grid
        off = quiet or self.input_paused
        device = self._device_input and self._input_active
        self.native.set_sampling(self._sampling or quiet)

        def enable():
            if off:
                self.native.enable(False)
            elif force or self._engine_quiet:
                self.native.enable(self._native_enabled)
        if device:
            if not self.native.device_input:
                self.native.set_device_input(True)
            enable()
        else:
            enable()
            if self.native.device_input:
                self.native.set_device_input(False)
        self._engine_quiet = off
        self._grid_native()

    @property
    def grid_engine(self):
        """The native engine the remote grid's key events go to (its host hands the writing to
        it), None: the Python host writes them."""
        return self.native if self.remote_grid and self.calibration is None else None

    def _grid_native(self) -> None:
        if self.grid_native is not None:
            self.grid_native(self.grid_engine)

    @property
    def grid_host(self):
        """The remote grid's host shown (set_grid_host), None: none."""
        return self._grid_host

    def set_grid_host(self, host, sink: Callable[[TouchEvent], None] | None = None) -> None:
        """The remote grid's host shown (a grid_host.GridHost; None: none): the touches on the
        remote grid go to it (``sink``, default ``host.sink``; a Qt host may wake the client once
        per event loop pass: qt_surface.SurfaceBridge.sink), the native engine's touch samples
        too, and the engine writes its key events while the remote grid is shown
        (``grid_engine``). With several hosts in one process (one per client) the one engine
        writes for one at a time: switching hands it over, the old host takes the ring back (the
        engine lets go of its memory, its keys up) and lets go of its own touches and posts
        (keys, buttons and ring keys up), then the new one gets the engine (if it has a live
        client). Sets ``grid_sink``, ``grid_samples`` and ``grid_native``."""
        with self.lock:
            old = self._grid_host
            if host is not old:
                if old is not None:
                    if self.native is not None and self.remote_grid and self.calibration is None:
                        self.native.sync()
                        self._drain_native()  # the samples of its touches still to the old one
                    old.set_native(None)
                    old.release_all()
                    old.flush()
                self._grid_host = host
            self.grid_sink = (sink or host.sink) if host is not None else None
            self.grid_samples = host.samples if host is not None else None
            self.grid_native = host.set_native if host is not None else None
            if host is not None:
                host.set_native(self.grid_engine)

    def set_aspect(self, aspect: float) -> None:
        """The surface's width / height in pixels (the bridge gives it when the surface's size
        changes): the pads are laid out again (the held notes end) where the surface has pads
        and it changed by more than 0.1 %."""
        with self.lock:
            if not aspect > 0 or abs(aspect - self.aspect) <= 1e-3 * self.aspect:
                return
            self.aspect = float(aspect)
            if self.settings.surface in (SURFACE_KEYGRID, SURFACE_GRID):
                return
            self.release_all()
            self._build()
            self._changed("cells")

    def set_surface_mm(self, height_mm: float | None, source: str = "screen") -> None:
        """The surface's height in mm (the bridge gives it from the touch device's resolution or
        the screen's DPI): a calibrated hands layout is laid out again (held notes end) when it
        changed by more than 0.5 %."""
        with self.lock:
            if height_mm is not None and not height_mm > 0:
                height_mm = None
            self.mm_source = source if height_mm is not None else "default"
            old = self.surface_mm
            if old == height_mm or (old is not None and height_mm is not None
                                    and abs(height_mm - old) <= 5e-3 * old):
                return
            self.surface_mm = height_mm
            if self.settings.surface == "hands" and self.settings.hands_calibration is not None:
                self.release_all()
                self._build()
                self._changed("cells")

    @property
    def surface(self) -> str:
        return self.settings.surface

    # The hands' calibration (calibration.py)

    @property
    def calibrating(self) -> bool:
        return self.calibration is not None

    def start_calibration(self, hand: str = "auto", timeout: float = cal.TIMEOUT) -> None:
        """Start the hands' calibration: held notes end, nothing plays until it ends (the native
        engine disabled, its touches read from its sample ring); the touches go to it. ``hand``:
        "auto", "right" or "left". SettingsError off the hands surface."""
        with self.lock:
            if self.settings.surface != "hands":
                raise SettingsError("calibrate: on the hands surface (--mode hands)")
            if hand not in pd.CALIBRATION_HANDS:
                raise SettingsError(f"calibrate: hand {', '.join(pd.CALIBRATION_HANDS)}")
            self.release_all()
            height = self.surface_mm or pd.DEFAULT_SURFACE_MM
            self.calibration = cal.HandCalibration((self.aspect * height, height), hand,
                                                   self.clock(), timeout,
                                                   mm_source=self.mm_source)
            self.calibration_note = ""
            if self.native is not None:
                self._engine_state()
                self.native.read_samples()  # what came before
            self._changed("calibration")

    def cancel_calibration(self) -> None:
        """End the calibration without a result."""
        with self.lock:
            if self.calibration is not None:
                self.calibration.cancel()
                self._end_calibration()

    def reset_calibration(self) -> Settings:
        """Back to the manual geometry (hands_size, hands_rotate, hands_thumb)."""
        with self.lock:
            self.calibration_note = ""
            self._changed("calibration")
            return self.apply_settings(hands_calibration=None)

    def calibration_info(self) -> dict:
        """The calibration's state (calibration.HandCalibration.info; {"active": False, "note"} when
        none runs)."""
        with self.lock:
            if self.calibration is None:
                return {"active": False, "phase": "", "note": self.calibration_note,
                        "calibrated": self.settings.hands_calibration is not None}
            info = self.calibration.info(self.aspect, self.settings.hands_arc)
            info["note"] = self.calibration_note
            info["calibrated"] = self.settings.hands_calibration is not None
            return info

    def _calibration_touch(self, kind: str, key, x, y) -> None:
        self.calibration.touch(kind, key, x, y, self.clock())
        self._changed("calibration")

    def _calibration_tick(self) -> None:
        c = self.calibration
        if c is None:
            return
        if self.native is not None:
            self._drain_native()
        if c.tick(self.clock()):
            self._changed("calibration")
        if c.finished:
            self._end_calibration()

    def _end_calibration(self) -> None:
        c = self.calibration
        self.calibration = None
        if self.native is not None:
            self._drain_native()
            self._engine_state()
        if c.phase == cal.DONE and c.result is not None:
            hand, values = c.result
            g = pd.calibration_geometry(values, self.settings.hands_arc)
            self.apply_settings(hands_calibration=tuple(round(v, 2) for v in values))
            self.calibration_note = (f"Hands calibrated ({hand} hand, {c.mm_source}): fingertips {g.pitch:.1f} mm "
                                     f"apart, turned {g.rotate:.0f}°")
        elif c.phase == cal.TIMED_OUT:
            self.calibration_note = "Hands calibration: timed out (three fingers held still for a second)"
        else:
            self.calibration_note = ""
        self._changed("calibration")
        self._changed("settings")

    # The input gate (doc/NATIVE.md "The input gate")

    def set_device_input(self, on: bool) -> None:
        """Whether the native engine's touch device plays (default on; off: the Qt touch
        fallback, screenfit.py), as far as the input gate lets it."""
        with self.lock:
            if bool(on) == self._device_input:
                return
            self._device_input = bool(on)
            if self.native is not None:
                self._engine_state(force=True)
            self._changed("input")

    @property
    def device_input(self) -> bool:
        """The host wants the device's touches (set_device_input), whatever the gate says."""
        return self._device_input

    def set_input_active(self, active: bool, reason: str = "") -> None:
        """The input gate: the surface is shown and has the focus (True), or not (False, with
        the reason for the status line, e.g. "window not active"). The native engine reads its
        touch device past the compositor, so while inactive the device's touches must not play:
        its held notes end (Note Offs, then the rest values), the remote grid's device touches go
        up, the calibration and the touch samples (the debug view) get no device touches, and
        nothing new plays until active again; then fingers already down are ignored until they
        lift. While paused (input_paused: the native engine attached and its device wanted,
        set_device_input) the engine plays nothing, also not the touches given to ``touch``; in
        the Qt touch fallback (set_device_input(False)) and on the Python path the gate changes
        nothing (the compositor routes Qt's touches to the shown window only)."""
        with self.lock:
            active = bool(active)
            reason = "" if active else (reason or "inactive")
            if active == self._input_active and reason == self.input_reason:
                return
            closing = self._input_active and not active
            self._input_active = active
            self.input_reason = reason
            if closing:
                self._gate_ignored |= self._device_down
                if self.calibration is not None:
                    for key in [k for k in self.calibration.touches if isinstance(k, tuple) and k[0]]:
                        self._calibration_touch(CANCEL, key, None, None)
            if self.native is not None:
                self._engine_state(force=True)
            self._changed("input")

    @property
    def input_active(self) -> bool:
        return self._input_active

    @property
    def input_paused(self) -> bool:
        """The gate holds the native engine back now: attached, its device's touches wanted
        (set_device_input) and the gate closed (set_input_active)."""
        return not self._input_active and self.native is not None and self._device_input

    def _gate(self, samples: list[dict]) -> list[dict]:
        """The native engine's samples through the gate: while closed, the device's downs and
        moves are left out (its ups pass: the engine's own release of the device touches), and
        a device touch down while closed stays left out until it lifts."""
        out = []
        for smp in samples:
            if not smp["device"]:
                out.append(smp)
                continue
            key = (True, smp["id"])
            if smp["kind"] in (UP, CANCEL):
                self._device_down.discard(key)
                self._gate_ignored.discard(key)
                out.append(smp)
                continue
            self._device_down.add(key)
            if not self._input_active:
                self._gate_ignored.add(key)
            if key not in self._gate_ignored:
                out.append(smp)
        return out

    def set_native_enabled(self, enabled: bool) -> None:
        """The native engine plays (the screen is shown and on top); while calibrating it stays off
        and takes this when the calibration ends."""
        with self.lock:
            self._native_enabled = bool(enabled)
            if self.native is not None:
                self._engine_state(force=True)

    def _drain_native(self) -> None:
        """The native engine's samples: to the calibration (while it runs) and, while sampling, kept
        for read_samples (one reader of the engine's ring: this)."""
        samples = self._gate(self.native.read_samples())
        if self.remote_grid:
            self._grid_samples(samples)
        if self.calibration is not None:
            for smp in samples:
                if smp["kind"] in (UP, CANCEL) or smp["x"] is not None:
                    self.calibration.touch(smp["kind"], (smp["device"], smp["id"]), smp["x"], smp["y"],
                                           self.clock())
        if self._sampling:
            self._samples.extend(samples)

    def _grid_samples(self, samples: list[dict]) -> None:
        """The native engine's touches to the remote grid's host (grid_samples)."""
        if self.grid_samples is not None and samples:
            self.grid_samples(samples)

    def start(self) -> None:
        """The MPE zone configuration (at the start, after the zone changed, and for a synth
        connected later); nothing if ``send_config`` is off or on the remote grid (no MIDI there).
        With the native engine attached it goes out there."""
        with self.lock:
            if self.remote_grid:
                return
            if self.native is not None:
                self.native.send_config()
                self.native.sync()
                self.poll()
            else:
                self.midi.start()

    # The native realtime path (native.py, doc/NATIVE.md)

    def attach_native(self, engine, send_config: bool = True) -> None:
        """Play through a native engine: held notes end here first, the engine gets the table
        (and on every settings change again), touches given to ``touch`` go to it, its touches
        come back through ``poll`` (``touches_info``, ``lit``, the MIDI log). ``send_config``:
        the configuration on the engine's output now (as ``start``)."""
        with self.lock:
            self.detach_native()
            self.release_all()
            self.native = engine
            self._native_seq = -1
            self._engine_quiet = False
            self._device_down.clear()
            self._gate_ignored.clear()
            engine.set_table(self.grid, self.settings, self.pads, self.glide)
            self._engine_state()
            if send_config:
                self.start()
            engine.sync()
            self._changed("output")

    def detach_native(self):
        """Back to the Python path; the engine's held notes are released. Returns the engine."""
        with self.lock:
            engine = self.native
            if engine is None:
                return None
            engine.release_all()
            engine.sync()
            self.poll()
            self.native = None
            self._grid_native()  # the remote grid's host writes again
            self._changed("touches")
            self._changed("output")
            return engine

    def poll(self) -> bool:
        """With the native engine: take its changes (the touches, the MIDI log); listeners get
        "touches" / "midi". Call it at the frame rate (the bridge's timer does). True if the
        touches changed."""
        with self.lock:
            self._calibration_tick()
            if self.native is None:
                return False
            if self.remote_grid and self.calibration is None:
                self._drain_native()
            for _, data in self.native.read_monitor():
                self._sent(data)
            seq = self.native.seq
            if seq == self._native_seq:
                return False
            self._native_seq = seq
            self._changed("touches")
            self._native_preset()
            return True

    def _native_preset(self) -> None:
        """The native engine holds a select touch (a preset key struck with the modifier held:
        model.c, silent: note -1, timbre -1): select that preset, once per touch."""
        if self.pads is None:
            return
        touches = self.native.state()["touches"]
        ids = set()
        preset = 0
        for t in touches:
            pad = self.pads.pads[t["pad"]] if 0 <= t["pad"] < len(self.pads.pads) else None
            # Silent (timbre -1) on a preset key: not a modifier, not the CC preset's button
            if pad is not None and pad.preset and t["note"] < 0 and t["timbre"] < 0 \
                    and pad.action != pd.ACTION_MODIFIER:
                ids.add(t["id"])
                if t["id"] not in self._native_selects:
                    preset = pad.preset
        self._native_selects = ids
        if preset:
            self.select_preset(preset)

    def stop(self) -> None:
        """Note Offs for everything that sounds."""
        self.release_all()

    @property
    def output(self) -> MidiOut:
        return self._output

    @output.setter
    def output(self, output) -> None:
        """Swap the output: the held notes end on the old one, the new one gets the configuration
        (if send_config)."""
        with self.lock:
            self.release_all()
            old = self._output
            self._output = as_output(output)
            self._tap = TapOut(self._output, self._sent)
            self._build()
            if old is not self._output:
                old.close()
            if self.native is None:
                self.midi.start()
            self._changed("output")

    def add_listener(self, listener: Listener) -> None:
        with self.lock:
            self.listeners.append(listener)

    def remove_listener(self, listener: Listener) -> None:
        with self.lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def apply_settings(self, **changes) -> Settings:
        """Change settings, several at once (SettingsError on a bad one: then nothing changes).
        Held notes are released first; a change of the MIDI channels or bend ranges sends the
        configuration again (if send_config)."""
        with self.lock:
            new = self.settings.updated(**changes)
            if new == self.settings:
                return new
            if self.calibration is not None and new.surface != "hands":
                self.cancel_calibration()
            old = self.settings
            if all(getattr(old, k) == getattr(new, k) for k in old.as_dict() if k not in DISPLAY_KEYS):
                # Only how the touches are drawn: the notes play on
                self.settings = new
                self._changed("settings")
                return new
            self.release_all()
            self.settings = new
            self._build()
            if any(getattr(old, k) != getattr(new, k) for k in CHANNEL_KEYS) or \
                    (old.surface == SURFACE_GRID) != (new.surface == SURFACE_GRID) and not self.remote_grid:
                self.start()
            self._changed("cells")
            self._changed("settings")
            if old.playable != new.playable:
                self._changed("playable")
            return new

    @property
    def playable(self) -> bool:
        """False when no MIDI goes out (channel mode without a channel: no engine takes the notes;
        zynthian's mpe_input_mode gives channel None). The grid still lights; a host shows a hint.
        Listeners get "playable" when it changes."""
        return self.settings.playable

    def apply_channel_mode(self, info: dict, avoid_shared: bool = True, **more) -> Settings:
        """The MIDI channels as zynthian's ``chain_manager.mpe_input_mode(chain)`` gives them,
        0-based (zynthian-ui docs/modulation.md "Screens that send MPE"):

        - ``{"mode": "mpe", "master": 0 | None, "members": [ch, ...], "channel": None,
          "shared": {ch: [chain_id, ...]}}``: ``master`` None is no master channel (nothing is
          sent on one); the members exactly as given; with ``avoid_shared`` the members other
          chains would hear too (``shared``'s keys) are left out, unless that leaves none;
        - ``{"mode": "channel", "master": None, "members": [], "channel": ch | None,
          "shared": {}}``: ``channel`` None is nothing playable (``playable`` False).

        Missing keys stay as they are (in mpe mode ``channel`` None is not applied); ``more``:
        other settings in the same change (e.g. send_config=False)."""
        changes: dict = {}
        mode = info.get("mode", self.settings.mode)
        if "mode" in info:
            changes["mode"] = mode
        if "master" in info and (mode != MODE_CHANNEL or info["master"] is not None):
            changes["master"] = info["master"]
        if "channel" in info and (mode == MODE_CHANNEL or info["channel"] is not None):
            changes["channel"] = info["channel"]
        if "members" in info:
            members = info["members"]
            if isinstance(members, int):
                changes["member_count"] = members
                changes["member_channels"] = ()
            else:
                members = [int(ch) for ch in members or ()]
                shared = {int(ch) for ch, chains in (info.get("shared") or {}).items() if chains}
                if avoid_shared and shared:
                    kept = [ch for ch in members if ch not in shared]
                    members = kept or members
                changes["member_channels"] = tuple(members)
        changes.update(more)
        return self.apply_settings(**changes)

    def set_tuning(self, name: str | None = None, cents=None, period_cents: float = 1200.0,
                   root: int | str | None = None, reference_hz: float | None = None, scl: str | None = None,
                   use: str = "auto") -> Settings:
        """A host's own tuning, as data (doc/EMBEDDING.md "Tunings"): ``cents`` the pitches of a
        period from the 1/1 in cents (the first 0 may be left out; ascending), ``period_cents``
        the period; or ``scl`` the text of a Scala file. ``name`` names it (default: the Scala
        file's description, else "host"). ``use``: "tuning" (12 pitches: retune the 12 keys),
        "scale" (the keygrid's and the hands' scale), "auto" (a tuning with 12 pitches, else a
        scale). ``root``: the MIDI note of the 1/1 (None: the tonic); ``reference_hz``: A4.
        Saved in the state (host_tuning, host_tuning_name). Without data: select a tuning by
        name (``set_tuning("pythagorean")``); ``set_tuning()``: back to 12-TET, the host's tuning
        dropped. SettingsError for bad data."""
        with self.lock:
            if cents is None and scl is None:
                if name is None or name == tn.EQUAL:
                    changes = {"tuning": tn.EQUAL, "tuning_root": root, "tuning_reference_hz": reference_hz,
                               "host_tuning": (), "host_tuning_name": ""}
                    if self.settings.host_tuning and self.settings.scale == self.settings.host_tuning_name:
                        changes["scale"] = Settings().scale
                    return self.apply_settings(**changes)
                return self.apply_settings(tuning=name, tuning_root=root, tuning_reference_hz=reference_hz)
            try:
                if scl is not None:
                    tuning = tn.parse_scl(scl, name or "host", "host")
                    if name is None and tuning.description:
                        tuning = tn.Tuning(" ".join(tuning.description.split())[:60], tuning.steps)
                else:
                    values = [float(c) for c in cents]
                    if values and abs(values[0]) < 1e-9:
                        values = values[1:]
                    tuning = tn.Tuning(name or "host", tuple(values) + (float(period_cents),))
            except (tn.TuningError, TypeError, ValueError) as ex:
                raise SettingsError(f"set_tuning: {ex}") from None
            if use not in ("auto", "tuning", "scale"):
                raise SettingsError("set_tuning: use auto, tuning or scale")
            as_tuning = use == "tuning" or (use == "auto" and tuning.retuning)
            changes = {"host_tuning": tuning.steps, "host_tuning_name": tuning.name, "tuning_root": root,
                       "tuning_reference_hz": reference_hz}
            if as_tuning:
                changes["tuning"] = tuning.name
            else:
                changes["scale"] = tuning.name
                if self.settings.tuning == self.settings.host_tuning_name:
                    changes["tuning"] = tn.EQUAL
            return self.apply_settings(**changes)

    def tuning_info(self) -> dict:
        """The tuning for the dump and a host: its pitches (tunings.Tuning.info), the root, the
        reference, whether it is applied, the status note."""
        with self.lock:
            s = self.settings
            try:
                t = tn.find(s.tuning, s)
            except tn.TuningError as ex:
                return {"name": s.tuning, "error": str(ex)}
            return dict(t.info(), root=s.tuning_root, reference_hz=s.tuning_reference_hz,
                        applied=": not applied" not in self.tuning_note, note=self.tuning_note)

    def to_dict(self) -> dict:
        """The whole state, versioned (Settings.state), JSON-safe: for snapshots."""
        with self.lock:
            return self.settings.state()

    def from_dict(self, state: dict) -> Settings:
        """A state of to_dict (also of another version: unknown keys are left out, missing ones
        get the defaults)."""
        with self.lock:
            new = Settings.from_state(state)
            return self.apply_settings(**new.as_dict())

    def _sent(self, data: bytes) -> None:
        text = describe(data)
        self.midi_log.append((data.hex(" ").upper(), text))
        if self.monitor:
            self.monitor(data, text)
        self._changed("midi")

    def _changed(self, what: str) -> None:
        for listener in list(self.listeners):
            listener(what)

    # Touches

    def touch(self, event: TouchEvent) -> None:
        with self.lock:
            if self.remote_grid:
                # The remote grid: its host takes the touches (key events), nothing plays
                if self.grid_sink is not None:
                    if event.time is None:
                        event = TouchEvent(event.kind, event.id, event.x, event.y, event.pressure, event.size,
                                           event.minor, time.monotonic_ns() // 1000)
                    self.grid_sink(event)
                if self._sampling:
                    self._samples.append(self._sample(event))
                return
            if self.calibration is not None and self.native is None:
                # Calibrating: the touches go to it, nothing plays
                self._calibration_touch(event.kind, event.id, event.x, event.y)
                if self._sampling:
                    self._samples.append(self._sample(event))
                return
            if self.native is not None:
                self.native.touch(event.kind, event.id, event.x, event.y, event.pressure, event.size, event.minor,
                                  event.time)
                if event.kind == DOWN and self.pads is not None and any(p.preset for p in self.pads.pads):
                    # A preset may have been selected (the device's touches: poll)
                    self.native.sync()
                    self._native_preset()
                return
            if event.time is None:
                event = TouchEvent(event.kind, event.id, event.x, event.y, event.pressure, event.size, event.minor,
                                   time.monotonic_ns() // 1000)
            if event.kind == DOWN:
                self._down(event)
            elif event.kind == MOVE:
                self._move(event)
            elif event.kind in (UP, CANCEL):
                self._up(event)
            if self._sampling:
                self._samples.append(self._sample(event))
            if self._pending_preset:
                preset, self._pending_preset = self._pending_preset, 0
                self.select_preset(preset)

    def select_preset(self, preset: int) -> Settings:
        """The thunder's preset 1..9 (with its MIDI mode; Settings.thunder_preset): the
        programmer's bar held and a key 1..9 struck, the settings bar, the control socket."""
        with self.lock:
            return self.apply_settings(thunder_preset=preset)

    # The touch samples (the debug view, touchdebug.py)

    def set_sampling(self, on: bool) -> None:
        """Record every touch event with its raw values and the expression it gave (read_samples);
        off by default. With the native engine it records there (easempe_set_sampling)."""
        with self.lock:
            self._sampling = bool(on)
            if not on:
                self._samples.clear()
            if self.native is not None:
                self._engine_state()

    @property
    def sampling(self) -> bool:
        return self._sampling

    def read_samples(self) -> list[dict]:
        """The samples since the last call (dicts: time, kind, id, slot, device, the raw values
        pressure, touch_major, touch_minor, width_major, width_minor, orientation, raw_x, raw_y,
        the position x, y, playing, and the model's touch after the event: pad, col, row, channel,
        note, velocity, bend, timbre, channel_pressure, z, extra, distance, expression, z_level;
        None where unknown), the native engine's or the Python path's, oldest first."""
        with self.lock:
            if self.native is not None:
                self._drain_native()
            out = list(self._samples)
            self._samples.clear()
            return out

    def _sample(self, event: TouchEvent) -> dict:
        t = self.touches.get(event.id) if event.kind in (DOWN, MOVE) else None
        sample = {"time": event.time, "kind": event.kind, "id": event.id, "slot": -1, "device": False,
                  "pressure": event.pressure, "touch_major": event.size, "touch_minor": event.minor,
                  "width_major": None, "width_minor": None, "orientation": None, "raw_x": None, "raw_y": None,
                  "x": event.x, "y": event.y, "playing": t is not None}
        sample.update(touch_sample(t))
        return sample

    def _down(self, event: TouchEvent) -> None:
        if event.id in self.touches:
            # A down for a held id (a lost up): end the old one first
            self._up(TouchEvent(UP, event.id, event.x, event.y))
        if self.pads is not None:
            self._pad_down(event)
            return
        hit = self.grid.hit(event.x, event.y)
        if hit is None or not hit.cell.playable:
            return
        s = self.settings
        cell = hit.cell
        u0 = self.grid.column_position(event.x)
        r0 = self.grid.row_position(event.y)
        note = round(cell.note)
        # Snap: the cell centre's note; else the pitch at the absolute X
        pitch = self._pitch(cell, u0, u0)
        timbre = self._timbre(cell, r0, r0)
        bend = bend_value(pitch - note, self.midi.bend_range)
        velocity = self._velocity(event)
        if self.velocity_curve is not None:
            velocity = max(1, min(127, int(self.velocity_curve(event, velocity))))
        zf = ex.ZFollower()
        timbre, pressure, extra = self._z(zf, event, True, timbre, None)
        channel, stolen = self.midi.note_on(event.id, note, velocity, bend, timbre, pressure or 0, extra)
        if stolen is not None and stolen in self.touches:
            self.touches[stolen].stolen = True
        self.touches[event.id] = ActiveTouch(event.id, cell, channel, note, u0, r0, event.x, event.y,
                                             event.x, event.y, pitch, bend, timbre, pressure or 0, velocity,
                                             extra=extra, zf=zf,
                                             glide=gl.Follower(self.glide, pitch, event.time)
                                             if self.glide is not None else None)
        self._changed("touches")

    def _pad_down(self, event: TouchEvent) -> None:
        """A strike on a pad (pads.py "Expression"; model.c pad_down)."""
        hit = self.pads.hit(event.x, event.y)
        if hit is None:
            return
        pad, lx, ly = hit
        if pad.preset and any(t.pad >= 0 and self.pads.pads[t.pad].action == pd.ACTION_MODIFIER
                              for t in self.touches.values()):
            # The modifier held: this key selects its preset (silently)
            self._control_down(event, pad, lx, ly, True)
            self._pending_preset = pad.preset
            return
        if pad.action != pd.ACTION_NOTE:
            self._control_down(event, pad, lx, ly, pad.action == pd.ACTION_MODIFIER)
            return
        if pad.note is None:
            return
        s = self.settings
        d = pd.distance(pad, lx, ly)
        e = pd.expression_distance(pad, self.pads.timbre_margin, lx, ly)
        a = pd.angle(pad, lx, ly)
        timbre = pd.timbre(s, e)
        extra = pd.angle_value(a) if s.pad_angle_cc is not None else None
        note = pad.note
        detune = pad.detune / 10000  # the hands' microtonal fields start bent (model.c pad_down)
        bend = bend_value(detune, self.midi.bend_range)
        velocity = pd.distance_velocity(s, e) if s.pad_velocity == PAD_VELOCITY_DISTANCE else self._velocity(event)
        if self.velocity_curve is not None:
            velocity = max(1, min(127, int(self.velocity_curve(event, velocity))))
        zf = ex.ZFollower()
        timbre, pressure, extra = self._z(zf, event, True, timbre, extra)
        channel, stolen = self.midi.note_on(event.id, note, velocity, bend, timbre, pressure or 0, extra)
        if stolen is not None and stolen in self.touches:
            self.touches[stolen].stolen = True
        self.touches[event.id] = ActiveTouch(event.id, Cell(pad.index, 0, float(note), pad.role), channel, note, lx,
                                             ly, event.x, event.y, event.x, event.y, float(note) + detune, bend, timbre,
                                             pressure or 0, velocity, pad=pad.index, distance0=d, distance=d, angle=a,
                                             extra=extra, expression0=e, expression=e, zf=zf,
                                             glide=gl.Follower(self.glide, float(note) + detune, event.time)
                                             if self.glide is not None and self._pad_bends(pad) else None)
        self._changed("touches")

    def _control_down(self, event: TouchEvent, pad: "pd.Pad", lx: float, ly: float, silent: bool) -> None:
        """A touch on a pad that plays no note (model.c control_down): silent (the modifier, a
        preset's selection) or its controllers (xyz: X, Y, Z; button: 127; slider: the position
        along it) on the pad's channel. Its touch: note -1, timbre the controller's value (xyz:
        Y; silent: -1), extra xyz's X."""
        s = self.settings
        d = pd.distance(pad, lx, ly)
        e = pd.expression_distance(pad, self.pads.timbre_margin, lx, ly)
        a = pd.angle(pad, lx, ly)
        channel = pad.cc_channel if s.playable and not silent else None
        t = ActiveTouch(event.id, Cell(pad.index, 0, 0.0, pad.role), channel, -1, lx, ly, event.x, event.y,
                        event.x, event.y, 0.0, 8192, -1, 0, 0, pad=pad.index, distance0=d, distance=d, angle=a,
                        expression0=e, expression=e)
        if not silent:
            t.sent = [None, None, None] if pad.action == pd.ACTION_XYZ else [None]
            self._control_values(t, pad, event, lx, ly, e, True)
        self.touches[event.id] = t
        self._changed("touches")

    def _control_values(self, t: ActiveTouch, pad: "pd.Pad", event: TouchEvent, lx: float, ly: float, e: float,
                        strike: bool) -> None:
        """A controller pad's values at the strike or a move: each sent when it changed (model.c
        control_values)."""
        s = self.settings
        if pad.action == pd.ACTION_XYZ:
            x, y = pd.xy_values(pad, lx, ly)
            if s.z_source != ex.SOURCE_OFF and (strike or s.z_continuous):
                t.zf.follow(s, event.pressure, event.size, event.minor, event.time)
            values = [x, y, t.zf.value]
            t.timbre, t.extra = y, x
        elif pad.action == pd.ACTION_BUTTON:
            values = [127]
            t.timbre = 127
        else:
            values = [pd.unit_value(e)]
            t.timbre = values[0]
        for i, value in enumerate(values):
            if value is not None and value != t.sent[i]:
                t.sent[i] = value
                if t.channel is not None and pad.ccs[i] is not None:
                    self._tap.cc(t.channel, pad.ccs[i], value)

    def _control_up(self, t: ActiveTouch) -> None:
        """A controller pad's touch lifts: a button sends 0, an xyz pad's Z 0 (if it sent one)."""
        pad = self.pads.pads[t.pad]
        if t.channel is None or not t.sent:
            return
        if pad.action == pd.ACTION_BUTTON:
            self._tap.cc(t.channel, pad.ccs[0], 0)
        elif pad.action == pd.ACTION_XYZ and t.sent[2] is not None and t.sent[2] != 0 and pad.ccs[2] is not None:
            self._tap.cc(t.channel, pad.ccs[2], 0)

    def _pad_move(self, t: ActiveTouch, event: TouchEvent) -> None:
        s = self.settings
        pad = self.pads.pads[t.pad]
        if t.note < 0:
            lx, ly = self.pads.local(pad, event.x, event.y)
            t.distance = pd.distance(pad, lx, ly)
            t.expression = e = pd.expression_distance(pad, self.pads.timbre_margin, lx, ly)
            t.angle = pd.angle(pad, lx, ly)
            if t.sent:
                self._control_values(t, pad, event, lx, ly, e, False)
            self._changed("touches")
            return
        lx, ly = self.pads.local(pad, event.x, event.y)
        d = pd.distance(pad, lx, ly)
        e = pd.expression_distance(pad, self.pads.timbre_margin, lx, ly)
        t.distance = d
        t.expression = e
        t.angle = pd.angle(pad, lx, ly)
        timbre = pd.timbre(s, e)
        semitones = pad.detune / 10000 + pd.bend_semitones(s, pad, t.u0, t.r0, t.expression0, lx, ly, e,
                                                           s.thunder_feather_bend)
        if t.glide is not None:
            t.pitch = t.glide.follow(self.glide, t.note + semitones, event.time)
            t.bend = bend_value(t.pitch - t.note, self.midi.bend_range)
        else:
            t.pitch = t.note + semitones
            t.bend = bend_value(semitones, self.midi.bend_range)
        extra = pd.angle_value(t.angle) if s.pad_angle_cc is not None else None
        t.timbre, pressure, t.extra = self._z(t.zf, event, False, timbre, extra)
        if pressure is not None:
            t.pressure = pressure
        self.midi.update(t.id, t.bend, t.timbre, pressure, t.extra)
        self._changed("touches")

    def _pad_bends(self, pad: "pd.Pad") -> bool:
        """The pad's pitch follows the slide (a feather's bend across it, pad_bend on the others):
        the glide steps apply (model.c pad_bends)."""
        s = self.settings
        return s.thunder_feather_bend != 0 if pad.axis is not None else s.pad_bend != "off"

    def _velocity(self, event: TouchEvent) -> int:
        """The Note On velocity: fixed, or the event's raw contact value mapped (expression.py)."""
        return ex.velocity(self.settings, event.pressure, event.size, event.minor)

    def _z(self, zf: ex.ZFollower, event: TouchEvent, strike: bool, timbre: int, extra):
        """Z (expression.py) at the strike or a move: follows the event's contact value (at the
        strike, and on moves if z_continuous); (timbre, pressure, extra) with Z's value in its
        target (pressure None: not sent; model.c z_apply)."""
        s = self.settings
        if s.z_source == ex.SOURCE_OFF:
            return timbre, None, extra
        if strike or s.z_continuous:
            zf.follow(s, event.pressure, event.size, event.minor, event.time)
        z = zf.value
        if z is None:
            return timbre, None, extra
        if s.z_target == ex.Z_TIMBRE:
            return z, None, extra
        if s.z_target == ex.Z_CC:
            return timbre, None, z
        return timbre, z, extra

    def _pitch(self, cell: Cell, u0: float, u: float) -> float:
        v = cell.col + (u - u0) if self.settings.snap else u
        return glide_curve(v, lambda col: self.grid.note_at(cell.row, col), self.settings.in_tune)

    def _timbre(self, cell: Cell, r0: float, r: float) -> int:
        s = self.settings
        if s.y_mode == Y_ABSOLUTE:
            value = (r - cell.row) * 127
        else:
            value = 64 + (r - r0) * 64 / s.y_drag_range
        return max(0, min(127, round(value)))

    def _move(self, event: TouchEvent) -> None:
        t = self.touches.get(event.id)
        if t is None:
            return
        t.x, t.y = event.x, event.y
        if t.stolen:
            self._changed("touches")
            return
        if t.pad >= 0:
            self._pad_move(t, event)
            return
        t.pitch = self._pitch(t.cell, t.u0, self.grid.column_position(event.x))
        if t.glide is not None:
            t.pitch = t.glide.follow(self.glide, t.pitch, event.time)
        t.bend = bend_value(t.pitch - t.note, self.midi.bend_range)
        timbre = self._timbre(t.cell, t.r0, self.grid.row_position(event.y))
        t.timbre, pressure, t.extra = self._z(t.zf, event, False, timbre, None)
        if pressure is not None:
            t.pressure = pressure
        self.midi.update(t.id, t.bend, t.timbre, pressure, t.extra)
        self._changed("touches")

    def _up(self, event: TouchEvent) -> None:
        t = self.touches.pop(event.id, None)
        if t is None:
            return
        if t.note < 0:
            self._control_up(t)
        elif not t.stolen:
            self.midi.note_off(t.id)
        self._changed("touches")

    def release_all(self) -> None:
        """A Note Off per held note (in touch-down order), then the rest values (bend 8192, CC74
        64, pressure 0) on the channels that had notes, each only if it differs from the last
        value sent there. Used when the screen hides, on settings changes, an output swap and
        stop (doc/NATIVE.md "What is sent")."""
        with self.lock:
            if self.native is not None:
                self.native.release_all()
                self.native.sync()
                self.poll()
                return
            channels = self.midi.sounding_channels()
            for touch_id in list(self.touches):
                t = self.touches[touch_id]
                self._up(TouchEvent(UP, touch_id, t.x, t.y))
            self.midi.all_off()
            self.midi.rest(channels)

    def reset(self) -> None:
        """release_all, then CC123 (All Notes Off) on every channel notes play on (the MPE
        members, or the channel); on the remote grid (no MIDI there) only release_all."""
        with self.lock:
            if self.remote_grid:
                self.release_all()
                return
            if self.native is not None:
                self.native.reset()
                self.native.sync()
                self.poll()
                return
            self.release_all()
            self.midi.notes_off()

    # State

    def lit(self) -> dict[tuple[int, int], str]:
        """The cells lit by the touches: "held" (a touch landed there), "sounding" (a touch's
        pitch is on the cell's note, in any row)."""
        with self.lock:
            result: dict[tuple[int, int], str] = {}
            if self.native is not None:
                touches = [((t["cell"][0], t["cell"][1]), t["pitch"], t["note"]) for t in self.touches_info()
                           if not t["stolen"]]
            else:
                touches = [((t.cell.col, t.cell.row), t.pitch, t.note) for t in self.touches.values()
                           if not t.stolen]
            pitches = [p for _, p, note in touches if note >= 0]  # not the controller pads' touches
            touches = [(cell, p) for cell, p, _ in touches]
            if self.pads is not None:
                for pad in self.pads.pads:
                    if pad.note is not None and any(abs(pad.pitch - p) <= LIT_TOLERANCE for p in pitches):
                        result[(pad.index, 0)] = "sounding"
                for cell, _ in touches:
                    result[cell] = "held"
                return result
            if pitches:
                for cell in self.grid.cells:
                    if cell.visible and any(abs(cell.note - p) <= LIT_TOLERANCE for p in pitches):
                        result[(cell.col, cell.row)] = "sounding"
            for cell, _ in touches:
                result[cell] = "held"
            return result

    def touch_info(self, t: ActiveTouch) -> dict:
        return {"id": t.id, "cell": [t.cell.col, t.cell.row], "channel": t.channel, "note": t.note,
                "pitch": round(t.pitch, 3), "bend": t.bend,
                "bend_semitones": round(bend_semitones(t.bend, self.midi.bend_range), 3),
                "timbre": t.timbre, "pressure": t.pressure, "velocity": t.velocity,
                "x": round(t.x, 4), "y": round(t.y, 4), "x0": round(t.x0, 4),
                "y0": round(t.y0, 4), "stolen": t.stolen, "pad": t.pad, "distance": round(t.distance, 4),
                "distance0": round(t.distance0, 4), "angle": round(t.angle, 4),
                "expression": round(self._expression(t.pad, t.x, t.y), 4), "z": t.zf.value, "extra": t.extra}

    def touches_info(self) -> list[dict]:
        with self.lock:
            if self.native is not None:
                return [self._native_touch_info(t) for t in self.native.state()["touches"]]
            return [self.touch_info(t) for t in self.touches.values()]

    def _native_touch_info(self, t: dict) -> dict:
        """A touch of the native engine's state as touch_info gives it."""
        return {"id": t["id"], "cell": [t["col"], t["row"]],
                "channel": None if t["channel"] < 0 else t["channel"], "note": t["note"],
                "pitch": round(t["pitch"], 3), "bend": t["bend"],
                "bend_semitones": round(bend_semitones(t["bend"], self.midi.bend_range), 3),
                "timbre": t["timbre"], "pressure": t["pressure"], "velocity": t["velocity"],
                "x": round(t["x"], 4), "y": round(t["y"], 4), "x0": round(t["x0"], 4),
                "y0": round(t["y0"], 4), "stolen": bool(t["stolen"]), "pad": t["pad"],
                "distance": round(t["distance"], 4), "distance0": round(t["distance0"], 4),
                "angle": round(t["angle"], 4), "expression": round(self._expression(t["pad"], t["x"], t["y"]), 4),
                "z": None if t["z"] < 0 else t["z"], "extra": None if t["extra"] < 0 else t["extra"]}

    def _expression(self, index: int, x: float, y: float) -> float:
        """The expression's distance (pads.py e) of a touch on pad index at (x, y) (0 off the pads)."""
        if self.pads is None or not 0 <= index < len(self.pads.pads):
            return 0.0
        pad = self.pads.pads[index]
        lx, ly = self.pads.local(pad, x, y)
        return pd.expression_distance(pad, self.pads.timbre_margin, lx, ly)  # a slide pad: along it

    def zone(self) -> dict:
        """The MIDI channels in use (0-based): mode "mpe" with master and members, or "channel"
        with the channel."""
        with self.lock:
            return self.midi.zone()

    def dump_state(self) -> dict:
        """The state for --dump and the control socket: the settings, the zone, the cells (rows
        top first, "NAME:role" with "*" for held and "+" for sounding, "" for a hidden cell), the
        touches and the last MIDI messages; with the native engine's JACK output its state
        ("jack": native.NativeEngine.jack_info: active, client, the error if it has no client)."""
        with self.lock:
            state = self._dump_state()
            jack = self.jack_info()
            if jack is not None:
                state["jack"] = jack
            return state

    def jack_info(self) -> dict | None:
        """The native engine's JACK output (native.NativeEngine.jack_info), None without one
        (the Python path, or the native engine without JACK)."""
        engine = self.native
        return engine.jack_info() if engine is not None else None

    def _dump_state(self) -> dict:
        with self.lock:
            if self.native is not None:
                self.native.sync()
                self.poll()
            lit = self.lit()
            marks = {"held": "*", "sounding": "+"}
            if self.pads is not None:
                cells = [[f"{p.label or p.kind}:{p.info()['name'] or '-'}:{p.role}"
                          + marks.get(lit.get((p.index, 0), ""), "") for p in self.pads.pads]]
                state = {"settings": self.settings.as_dict(), "zone": self.midi.zone(), "surface": self.surface,
                         "aspect": self.aspect, "cells": cells, "touches": self.touches_info(),
                         "tuning": self.tuning_info(),
                         "midi": [f"{h}  {d}" for h, d in self.midi_log]}
                if self.pads.kind == "hands":
                    state["hands"] = dict(self.pads.fit, surface_mm=self.surface_mm, mm_source=self.mm_source,
                                          calibrating=self.calibration is not None)
                if self.pads.kind == "thunder":
                    state["thunder"] = dict(self.pads.fit)
                return state
            rows = []
            for row in reversed(range(self.grid.rows)):
                line = []
                for col in range(self.grid.columns):
                    cell = self.grid.cell(col, row)
                    text = f"{cell.name}:{cell.role}" if cell.visible else ""
                    line.append(text + marks.get(lit.get((col, row), ""), ""))
                rows.append(line)
            return {"settings": self.settings.as_dict(),
                    "zone": self.midi.zone(), "surface": self.surface,
                    "cells": rows, "tuning": self.tuning_info(),
                    "touches": self.touches_info(),
                    "midi": [f"{h}  {d}" for h, d in self.midi_log]}


def touch_sample(t: "ActiveTouch | None") -> dict:
    """The model's side of a touch sample (Instrument.read_samples): the touch after the event,
    None values when it doesn't play."""
    if t is None:
        return {"pad": -1, "col": -1, "row": -1, "channel": None, "note": None, "velocity": None, "bend": None,
                "timbre": None, "channel_pressure": None, "z": None, "extra": None, "distance": None,
                "expression": None, "z_level": None}
    return {"pad": t.pad, "col": t.cell.col, "row": t.cell.row, "channel": t.channel, "note": t.note,
            "velocity": t.velocity, "bend": t.bend, "timbre": t.timbre, "channel_pressure": t.pressure,
            "z": t.zf.value, "extra": t.extra, "distance": t.distance if t.pad >= 0 else None,
            "expression": t.expression if t.pad >= 0 else None, "z_level": t.zf.level}
