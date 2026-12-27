# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The Qt object the QML module drives (the standalone window's ``ease``; a host creates one per
Instrument and hands it to ``KeyGrid.engine``): the grid's cells, the lit cells and touches, the
settings, the status and the MIDI monitor, and the touch slots of the surface.

Threads: the bridge lives on the Qt (UI) thread. The instrument may change on another thread; its
notifications only mark what changed (under a lock), and a 16 ms timer on the UI thread reads the
instrument (through its lock) and emits the signals.

The interface the QML pieces of ``EaseMpe`` use (so another engine, e.g. a touch controller of
phase 3, can drive the same KeyGrid): ``columns``, ``rows``, ``cells`` (dicts: col, row, name,
role, visible; ``layoutRevision``), ``revision`` (bumped when the lit cells or the touches change),
``litRevision`` (bumped only when the lit cells change: what the cells bind, so a moving finger
doesn't make every cell ask again), ``cellLit(index)`` ("", "held", "sounding"), ``touches`` (dicts: id, x, y, x0, y0, bend_semitones,
timbre, ...), ``touchDown/touchMove/touchUp(id, x, y)`` (normalised: x from the left, y from the
top of the grid).

The hands' calibration (HandCalibration.qml, README "Hands"): ``calibration`` (the state),
``startCalibration(hand)``, ``cancelCalibration()``, ``resetCalibration()``; ``setGridGeometry``
also gives the instrument the surface's size in mm (``mm_per_px``).

The touch debug view (TouchDebug.qml, README "Touch debug and expression mapping") reads
``debug`` (qt_debug.DebugBridge). Where Qt delivers real contact values (X11, eglfs; not Wayland,
where Qt's pressure and ellipse are fixed), ``qtContact`` is true and the surfaces pass them
through ``touchContact(id, pressure, width, height)`` before the touch.

With the native engine attached to the instrument (doc/NATIVE.md), the timer polls it
(``Instrument.poll``); ``nativeInput`` is true while it reads a touch device (the QML touch area
must then be off over the grid), ``setGridGeometry`` gives it the grid's rect on the screen and
``setScreenActive`` enables it while the screen is shown and on top.

The base idea (a device model behind a QObject, changes collected and signalled on a timer, the
status text and the MIDI monitor's lines) is drivenbymoss-rust's
support/controller_simulator/sim_common/qt_base.py, reduced to what ease-mpe needs.
"""

import threading
import time
from collections import deque

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication

from . import tunings as tn
from .scaler import NOTE_NAMES
from .pads import HANDPAN_SCALES, thunder_preset_title
from .settings import (DRUM_SHAPES, HANDS_ASSIGNS, HANDS_ROW_OFFSETS, LAYOUTS, MODE_CHANNEL, MODES, PAD_BENDS,
                       PAD_VELOCITIES, SURFACE_MODES, SURFACES, SettingsError, Y_MODES)
from .touch import DOWN, MOVE, UP, TouchEvent, TouchSource

LOG_LINES = 400
# The display refresh of lit cells and touch markers (the MIDI goes out at once)
TICK_MS = 16
# The least field size across in px (the hands warn below it; EaseTheme.touchTarget)
TOUCH_TARGET = 44


def cents_text(cents: float) -> str:
    """A tuning's deviation for a label: " −14¢", " +8¢"; "" within half a cent."""
    value = round(cents)
    if value == 0:
        return ""
    sign = "+" if value > 0 else "\u2212"
    return f" {sign}{abs(value)}\u00a2"


def _ranges(channels: list[int]) -> list[str]:
    """[2, 3, 4, 6] as ["2-4", "6"] (in the given order's runs)."""
    out: list[str] = []
    run: list[int] = []
    for ch in channels:
        if run and abs(ch - run[-1]) == 1 and (len(run) == 1 or ch - run[-1] == run[-1] - run[-2]):
            run.append(ch)
            continue
        if run:
            out.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
        run = [ch]
    if run:
        out.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
    return out


class EaseBridge(QObject):
    layoutChanged = Signal()
    revisionChanged = Signal()
    litChanged = Signal()
    settingsChanged = Signal()
    statusChanged = Signal()
    logChanged = Signal()
    monitorVisibleChanged = Signal()
    settingsVisibleChanged = Signal()
    nativeChanged = Signal()
    calibrationChanged = Signal()
    gridChanged = Signal()

    def __init__(self, instrument, parent=None, own_grid: bool = True):
        """``own_grid``: the bridge has its own remote grid (``grid``: a SurfaceBridge claimed
        while the surface is "grid", its options from the settings, ticked by the bridge's
        timer: the standalone app); False: the host has its own (one per client) and gives the
        shown one to ``set_grid``, sets their options and ticks them."""
        super().__init__(parent)
        self.instrument = instrument
        self.source = TouchSource()
        self.source.connect(instrument.touch)
        self._revision = 0
        self._lit_revision = 0
        self._layout_revision = 0
        self._dirty: set[str] = set()
        self._dirty_lock = threading.Lock()
        self._cells: list[dict] = []
        self._lit: list[str] = []
        self._pads: list[dict] = []
        self._pan: dict = {}
        self._panel: dict = {}
        self._pad_groups: list[dict] = []
        self._pad_lit: list[str] = []
        self._touches: list[dict] = []
        self._log: deque[str] = deque(maxlen=LOG_LINES)
        self._log_dirty = False
        self._start = time.monotonic()
        self._monitor_visible = False
        self._settings_visible = True
        self._midi_status = "MIDI: off"
        self._message = ""
        self.native_transform: dict = {}
        """The native engine's transform settings besides the geometry (native.make_transform's
        rotation, flip_x, flip_y, matrix)."""
        self._geometry = None
        self._fit_mode = None
        self._fit_offset = (0.0, 0.0)
        self._fit_screen = None
        self._fit_note = ""
        self._want_fullscreen = False
        self._contact: dict[int, tuple] = {}
        self._calibration: dict = instrument.calibration_info()
        platform = QGuiApplication.platformName() if QGuiApplication.instance() is not None else ""
        self._qt_contact = platform not in ("wayland", "wayland-egl", "offscreen", "minimal", "")
        from .qt_debug import DebugBridge, register_types
        register_types()
        self._debug = DebugBridge(self, self)
        from .qt_surface import SurfaceBridge, register_types as register_surface_types
        register_surface_types()
        self._own_grid = bool(own_grid)
        self._grid = None
        if self._own_grid:
            self._show_grid(SurfaceBridge(route=self.source.emit, parent=self))
            self._grid_options()
        instrument.add_listener(self._on_change)
        instrument.monitor = self._on_midi
        self._rebuild_cells()
        self._update_lit()
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _on_change(self, what: str) -> None:
        with self._dirty_lock:
            self._dirty.add(what)

    def _on_midi(self, data: bytes, text: str) -> None:
        self.log(f"-> {data.hex(' ').upper():24s} {text}")

    def detach(self) -> None:
        """Stop following the instrument (a host dropping the bridge before the instrument)."""
        self._timer.stop()
        self._debug.visible = False
        grid = self._grid
        if grid is not None and self.instrument.grid_host is grid.host:
            self.instrument.set_grid_host(None)
        if grid is not None and self._own_grid:
            grid.close()
        self.instrument.remove_listener(self._on_change)
        if self.instrument.monitor == self._on_midi:
            self.instrument.monitor = None

    # Model

    def _rebuild_cells(self) -> None:
        cents = self.instrument.settings.tuning_show_cents
        self._show_cents = cents
        self._cells = [{"col": c.col, "row": c.row, "name": c.name + (cents_text(c.cents) if cents else ""),
                        "role": c.role, "visible": c.visible, "note": c.note, "cents": c.cents}
                       for c in self.instrument.grid.cells]
        pads = self.instrument.pads
        self._pads = [p.info() for p in pads.pads] if pads is not None else []
        if cents:
            for info in self._pads:
                if info["name"]:
                    info["name"] += cents_text(info["cents"])
        show_hit = pads is not None and pads.kind in ("handpan", "hands", "thunder") and \
            self.instrument.settings.handpan_show_hit
        for info in self._pads:
            info["hitOutline"] = [{"x": x, "y": y} for x, y in pads.hit_outline(info["index"])] if show_hit else []
        self._pan = {"cx": pads.pan[0], "cy": pads.pan[1], "rx": pads.pan[2], "ry": pads.pan[3]} \
            if pads is not None and pads.pan else {}
        self._pad_groups = [dict(g, points=[{"x": x, "y": y} for x, y in g["points"]])
                            for g in (pads.groups if pads is not None else [])]
        self._panel = dict(zip(("x", "y", "width", "height"), pads.panel)) \
            if pads is not None and pads.panel else {}
        self._layout_revision += 1

    def _update_lit(self) -> bool:
        """The lit cells and the touches read again; True when the lit cells changed."""
        lit = self.instrument.lit()
        before = (self._pad_lit, self._lit)
        if self._pads:
            self._pad_lit = [lit.get((p["index"], 0), "") for p in self._pads]
            self._lit = []
        else:
            self._pad_lit = []
            self._lit = [lit.get((c["col"], c["row"]), "") for c in self._cells]
        self._touches = self.instrument.touches_info()
        return (self._pad_lit, self._lit) != before

    def _tick(self) -> None:
        self.instrument.poll()  # the native engine's touches and MIDI (nothing without it)
        with self._dirty_lock:
            dirty, self._dirty = self._dirty, set()
        if "output" in dirty:
            self._push_transform()
            self.nativeChanged.emit()
        if "input" in dirty:
            self.nativeChanged.emit()
            self.statusChanged.emit()
        if "cells" in dirty:
            self._rebuild_cells()
            self.layoutChanged.emit()
            self.statusChanged.emit()  # the touch target note
        if "settings" in dirty and "cells" not in dirty and \
                self.instrument.settings.tuning_show_cents != self._show_cents:
            dirty.add("cells")  # the cents on the labels (a display setting: no "cells" from the instrument)
            self._rebuild_cells()
            self.layoutChanged.emit()
        if "settings" in dirty:
            self._grid_options()
            self.settingsChanged.emit()
            self.statusChanged.emit()
        if "calibration" in dirty:
            self._calibration = self.instrument.calibration_info()
            self.calibrationChanged.emit()
            self.statusChanged.emit()
        if dirty & {"touches", "cells"}:
            if self._update_lit() or "cells" in dirty:
                self._lit_revision += 1
                self.litChanged.emit()
            self._revision += 1
            self.revisionChanged.emit()
        if self._log_dirty and self._monitor_visible:
            self._log_dirty = False
            self.logChanged.emit()
        self._debug.tick()
        if self._own_grid:
            self._grid.tick()

    def _grid_options(self) -> None:
        if not self._own_grid:
            return
        s = self.instrument.settings
        self._grid.set_options(s.surface == "grid", s.grid_client, s.grid_slide, s.grid_labels, s.grid_size, s)

    def set_grid(self, surface) -> None:
        """The remote grid shown (a qt_surface.SurfaceBridge of the host's, None: none), on a
        bridge made with ``own_grid=False``: ``grid`` (EaseView's default surface), the status
        line, and the instrument's shown host (Instrument.set_grid_host: the touches, the native
        engine's key events; switching hands the engine over). The bridge neither ticks it nor
        sets its options: the host does (one tick driver per host)."""
        if self._own_grid:
            raise ValueError("this bridge has its own grid (EaseBridge(..., own_grid=True))")
        self._show_grid(surface)

    def _show_grid(self, surface) -> None:
        if surface is self._grid:
            return
        if self._grid is not None:
            self._grid.infoChanged.disconnect(self.statusChanged)
        self._grid = surface
        if surface is not None:
            self.instrument.set_grid_host(surface.host, sink=surface.sink)
            surface.infoChanged.connect(self.statusChanged)
        else:
            self.instrument.set_grid_host(None)
        self.gridChanged.emit()
        self.statusChanged.emit()

    def log(self, line: str) -> None:
        with self._dirty_lock:
            self._log.append(f"{time.monotonic() - self._start:8.3f}  {line}")
            self._log_dirty = True

    def post_status(self, text: str) -> None:
        self._midi_status = text
        self.log(text)
        self.statusChanged.emit()

    # Grid

    @Property(int, notify=layoutChanged)
    def columns(self):
        return self.instrument.grid.columns

    @Property(int, notify=layoutChanged)
    def rows(self):
        return self.instrument.grid.rows

    @Property("QVariantList", notify=layoutChanged)
    def cells(self):
        return self._cells

    @Property(int, notify=layoutChanged)
    def layoutRevision(self):
        return self._layout_revision

    @Property(int, notify=revisionChanged)
    def revision(self):
        return self._revision

    @Property(int, notify=litChanged)
    def litRevision(self):
        return self._lit_revision

    @Property("QVariantList", notify=revisionChanged)
    def touches(self):
        return self._touches

    @Slot(int, result=str)
    def cellLit(self, index):
        return self._lit[index] if 0 <= index < len(self._lit) else ""

    # Pads (PadSurface.qml)

    @Property(str, notify=layoutChanged)
    def surface(self):
        """"keygrid", "drums", "handpan", "hands" or "thunder"."""
        return self.instrument.settings.surface

    @Property("QVariantList", notify=layoutChanged)
    def pads(self):
        """The pads (pads.Pad.info(): index, note, cx, cy, rx, ry, angle, shape, corner, kind,
        label, name, role, drawn, background, the thunder's vertices {x, y}, action, ccs,
        ccChannel, preset, axis {x0, y0, x1, y1, across}; hitOutline: with handpan_show_hit the outline of
        the field's active area, points {x, y}) in surface units: pixels = units * the surface's
        height."""
        return self._pads

    @Property("QVariantList", notify=layoutChanged)
    def padGroups(self):
        """The hands' clusters (pads.PadSurface.groups: row, hand, fields, points {x, y}, margin,
        band; surface units), empty for the other surfaces."""
        return self._pad_groups

    def target_note(self) -> str:
        """The hands' notes: a calibrated hand's rows that don't fit (or its shrinking), a warning
        when the smallest field is below a touch target (44 px across) at the surface's size in
        pixels; else ""."""
        pads = self.instrument.pads
        if pads is None or pads.kind != "hands":
            return ""
        notes = []
        fit = pads.fit
        if fit.get("calibrated"):
            if fit["shrunk"]:
                notes.append("Hands: the calibrated hand doesn't fit even one row: shrunk")
            elif fit["rows"] < fit["requested"]:
                notes.append(f"Hands: calibrated, {fit['rows']} of {fit['requested']} rows fit")
        if self._geometry is not None:
            px = pads.smallest_field() * self._geometry[3]
            if px < TOUCH_TARGET:
                notes.append(f"Hands: fields {px:.0f} px across (< {TOUCH_TARGET}): fewer rows, a smaller gap "
                             "or fan, or a larger window")
        return "   |   ".join(notes)

    @Property("QVariantMap", notify=layoutChanged)
    def pan(self):
        """The handpan's pan (cx, cy and the half axes rx, ry in surface units; a disc unless
        handpan_fill), empty for the drums."""
        return self._pan

    @Property("QVariantMap", notify=layoutChanged)
    def padPanel(self):
        """The thunder's panel (x, y, width, height in surface units; letterboxed), empty for the
        other surfaces."""
        return self._panel

    @Property("QStringList", notify=settingsChanged)
    def thunderPresetNames(self):
        """The thunder's nine presets for people ("1  C major", ...)."""
        return [f"{i + 1}  {thunder_preset_title(text)}"
                for i, text in enumerate(self.instrument.settings.thunder_preset_texts)]

    @Slot(int)
    def selectPreset(self, preset):
        """The thunder's preset 1..9 (with its MIDI mode)."""
        try:
            self.instrument.select_preset(int(preset))
            self._message = ""
        except SettingsError as ex:
            self._message = str(ex)
        self.statusChanged.emit()

    @Slot(int, result=str)
    def padLit(self, index):
        return self._pad_lit[index] if 0 <= index < len(self._pad_lit) else ""

    # Touches (from KeyGrid.qml)

    @Slot(int, float, float)
    def touchDown(self, touch_id, x, y):
        self._touch(DOWN, touch_id, x, y)

    @Slot(int, float, float)
    def touchMove(self, touch_id, x, y):
        self._touch(MOVE, touch_id, x, y)

    @Slot(int, float, float)
    def touchUp(self, touch_id, x, y):
        self._touch(UP, touch_id, x, y)
        self._contact.pop(touch_id, None)

    def _touch(self, kind, touch_id, x, y):
        contact = self._contact.get(touch_id, (None, None, None))
        self.source.emit(TouchEvent(kind, touch_id, x, y, *contact))

    @Property(bool, constant=True)
    def qtContact(self):
        """Qt's touch points carry contact values here (not on Wayland): the surfaces pass them
        through touchContact."""
        return self._qt_contact

    @Slot(int, float, float, float)
    def touchContact(self, touch_id, pressure, width, height):
        """A touch point's contact before its touchDown / touchMove: Qt's pressure (0..1, as raw
        0..127; 0 and 1 are Qt's defaults without pressure: unknown) and ellipse (logical pixels;
        major, minor)."""
        p = round(pressure * 127) if 0 < pressure < 1 else None
        major, minor = max(width, height), min(width, height)
        self._contact[touch_id] = (p, round(major) if major > 0 else None, round(minor) if minor > 0 else None)

    @Property(QObject, notify=gridChanged)
    def grid(self):
        """The remote grid shown (qt_surface.SurfaceBridge; RemoteSurface.qml's surface): the
        bridge's own, claimed while the surface is "grid", or the host's (set_grid; null
        without one)."""
        return self._grid

    @Property(QObject, constant=True)
    def debug(self):
        """The touch debug view (qt_debug.DebugBridge)."""
        return self._debug

    # The native engine

    @Property(bool, notify=nativeChanged)
    def nativeInput(self):
        """True while the native engine reads a touch device and plays its touches: KeyGrid's own
        input goes off (false in the Qt touch fallback, screenfit.MODE_QT; the input gate
        doesn't change it: inputPaused)."""
        engine = self.instrument.native
        return engine is not None and bool(engine.device) and self.instrument.device_input

    @Property(bool, notify=nativeChanged)
    def inputPaused(self):
        """The input gate holds the touch device's touches back (the window isn't active or not
        shown: Instrument.input_paused); the status line says why."""
        return self.instrument.input_paused

    def set_fit(self, mode: str, geometry, note: str) -> None:
        """The screen fit's decision (screenfit.ScreenFit): MODE_DEVICE (the window covers the
        screen), MODE_MAPPED (the device plays through the window's geometry), MODE_QT (the
        device's touches off, Qt's play); the note goes to the status line."""
        from .screenfit import MODE_MAPPED, MODE_QT
        self._fit_mode = mode
        self._fit_note = note
        if mode == MODE_MAPPED and geometry is not None:
            self._fit_offset = geometry.offset()
            self._fit_screen = (geometry.screen[2], geometry.screen[3])
        else:
            self._fit_offset = (0.0, 0.0)
            self._fit_screen = None
        engine = self.instrument.native
        if engine is not None and engine.device:
            self.instrument.set_device_input(mode != MODE_QT)
        self._push_transform()
        if note:
            self.log(note)
        self.nativeChanged.emit()
        self.statusChanged.emit()

    def _get_want_fullscreen(self):
        return self._want_fullscreen

    def _set_want_fullscreen(self, on):
        if on != self._want_fullscreen:
            self._want_fullscreen = bool(on)
            self.wantFullscreenChanged.emit()

    wantFullscreenChanged = Signal()
    wantFullscreen = Property(bool, _get_want_fullscreen, _set_want_fullscreen, notify=wantFullscreenChanged)
    """The window should be fullscreen (--fullscreen, F11): the screen fit asks the compositor."""

    @Slot(float, float, float, float, float, float)
    def setGridGeometry(self, x, y, width, height, screen_width, screen_height):
        """The grid's rect on the screen (fullscreen: in the window), for the native transform; its
        aspect lays out the pads."""
        self._geometry = (x, y, width, height, screen_width, screen_height)
        if width > 0 and height > 0:
            self.instrument.set_aspect(width / height)
        self._push_transform()
        self.statusChanged.emit()  # the touch target note

    def _push_transform(self) -> None:
        """The geometry to the native engine, and the surface's size in mm to the instrument."""
        if self._geometry is not None and self._geometry[3] > 0:
            mm, source = self.mm_per_px()
            self.instrument.set_surface_mm(self._geometry[3] * mm if mm else None, source)
        engine = self.instrument.native
        if engine is None or self._geometry is None:
            return
        x, y, w, h, sw, sh = self._geometry
        if self._fit_screen is not None:  # the window's geometry on its screen (MODE_MAPPED)
            x, y = x + self._fit_offset[0], y + self._fit_offset[1]
            sw, sh = self._fit_screen
        if w > 0 and h > 0 and sw > 0 and sh > 0:
            engine.set_transform(screen=(sw, sh), grid_rect=(x, y, w, h), **self.native_transform)

    def mm_per_px(self) -> tuple[float | None, str]:
        """Millimetres per logical pixel and where they come from: the native engine's touch
        device (its resolution in units / mm over the screen it covers: "evdev"), else the
        screen's DPI ("screen": Qt's physical DPI where plausible, else its logical DPI); None,
        "default" without either."""
        engine = self.instrument.native
        geometry = self._geometry
        if engine is not None and engine.device and geometry is not None:
            info = engine.device_info()
            sw, sh = self._fit_screen if self._fit_screen is not None else geometry[4:6]
            if info and info.get("x_resolution", 0) > 0 and info.get("y_resolution", 0) > 0 and sw > 0 and sh > 0:
                w_mm = (info["x_max"] - info["x_min"]) / info["x_resolution"]
                h_mm = (info["y_max"] - info["y_min"]) / info["y_resolution"]
                if self.native_transform.get("rotation", 0) in (90, 270):
                    w_mm, h_mm = h_mm, w_mm
                return (w_mm / sw + h_mm / sh) / 2, "evdev"
        app = QGuiApplication.instance()
        screen = app.primaryScreen() if app is not None else None
        if screen is not None:
            dpi = screen.physicalDotsPerInch()
            if not 40 <= dpi <= 600:
                dpi = screen.logicalDotsPerInch()
            if dpi > 0:
                return 25.4 / dpi, "screen"
        return None, "default"

    # The hands' calibration (calibration.py, Instrument.start_calibration)

    @Property("QVariantMap", notify=calibrationChanged)
    def calibration(self):
        """The calibration's state (Instrument.calibration_info): active, phase (waiting,
        holding, done, timeout, cancelled), choice (auto, right, left), hand (detected), progress
        0..1, fingers ({x, y, finger}, normalised), fields (the derived hand, surface units), pitch_mm,
        rotate, mm_source, note (the last outcome), calibrated."""
        return self._calibration

    @Slot(str, result=bool)
    def startCalibration(self, hand):
        """Start the hands' calibration (hand: auto, right, left); False (and the reason in the
        status line) if refused."""
        try:
            self.instrument.start_calibration(hand or "auto")
        except SettingsError as ex:
            self._message = str(ex)
            self.statusChanged.emit()
            return False
        self._message = ""
        return True

    @Slot()
    def cancelCalibration(self):
        self.instrument.cancel_calibration()

    @Slot()
    def resetCalibration(self):
        self.instrument.reset_calibration()

    @Slot(bool)
    def setScreenActive(self, active):
        """The grid is shown and on top: the native engine plays (else it releases and ignores
        touches; evdev bypasses the compositor)."""
        self.instrument.set_native_enabled(active)

    # Settings (TopBar.qml)

    @Property("QStringList", notify=settingsChanged)
    def scaleNames(self):
        """scaler.SCALES and the tunings of other step counts (tunings.scale_names)."""
        return tn.scale_names(self.instrument.settings)

    @Property("QStringList", notify=settingsChanged)
    def glideModes(self):
        """The glide steps offered in the settings bar (glide_quantize): the named ones, some EDOs,
        the tunings' steps."""
        names = ["off", "scale", "semitone", "quarter", "sixth", "edo:5", "edo:19", "edo:22", "edo:31", "edo:53",
                 "tuning"]
        names += [f"tuning:{n}" for n in tn.scale_names(self.instrument.settings) if n not in tn.SCALES]
        current = self.instrument.settings.glide_quantize
        return names if current in names else names + [current]

    @Property("QStringList", notify=settingsChanged)
    def tuningNames(self):
        """The retunings of the 12 keys, 12-TET first (tunings.tuning_names)."""
        return tn.tuning_names(self.instrument.settings)

    @Property("QStringList", constant=True)
    def tonicNames(self):
        return list(NOTE_NAMES)

    @Property("QStringList", constant=True)
    def layoutNames(self):
        return list(LAYOUTS)

    @Property("QStringList", constant=True)
    def yModeNames(self):
        return list(Y_MODES)

    @Property("QStringList", constant=True)
    def modeNames(self):
        return list(MODES)

    @Property("QStringList", constant=True)
    def surfaceNames(self):
        return list(SURFACES)

    @Property("QVariantList", constant=True)
    def surfaceModes(self):
        """settings.SURFACE_MODES: id, label, midi, setup (a host's mode picker)."""
        return [dict(m) for m in SURFACE_MODES]

    @Property("QStringList", constant=True)
    def handpanScales(self):
        return list(HANDPAN_SCALES)

    @Property("QStringList", constant=True)
    def handsAssigns(self):
        return list(HANDS_ASSIGNS)

    @Property("QStringList", constant=True)
    def handsRowOffsets(self):
        """The row spacings offered in the settings bar: the named ones, then 1..14 degrees."""
        return list(HANDS_ROW_OFFSETS) + [str(n) for n in range(1, 15)]

    @Property("QStringList", constant=True)
    def drumShapes(self):
        return list(DRUM_SHAPES)

    @Property("QStringList", constant=True)
    def padBendNames(self):
        return list(PAD_BENDS)

    @Property("QStringList", constant=True)
    def padVelocityNames(self):
        return list(PAD_VELOCITIES)


    @Property("QVariantMap", notify=settingsChanged)
    def settings(self):
        """The settings (Settings fields; MIDI channels 0-based)."""
        return self.instrument.settings.as_dict()

    @Property("QVariantMap", notify=settingsChanged)
    def zone(self):
        """The channels in use (Instrument.zone(), 0-based)."""
        return self.instrument.zone()

    @Property(bool, notify=settingsChanged)
    def playable(self):
        """False: no MIDI goes out (channel mode without a channel); the grid still plays."""
        return self.instrument.playable

    @Slot("QVariantMap", result=bool)
    def apply(self, changes):
        """Change several settings at once; False (and the reason in statusText) if refused."""
        try:
            self.instrument.apply_settings(**dict(changes))
        except SettingsError as ex:
            self._message = str(ex)
            self.statusChanged.emit()
            return False
        self._message = ""
        return True

    @Slot(str, "QVariant", result=bool)
    def set(self, key, value):
        """Change a setting; False (and the reason in statusText) if it's refused."""
        return self.apply({key: value})

    def _get_settings_visible(self):
        return self._settings_visible

    def _set_settings_visible(self, visible):
        if visible != self._settings_visible:
            self._settings_visible = visible
            self.settingsVisibleChanged.emit()

    settingsVisible = Property(bool, _get_settings_visible, _set_settings_visible, notify=settingsVisibleChanged)

    # Status and monitor

    @Property(str, notify=statusChanged)
    def statusText(self):
        parts = [self._midi_status, self.zoneText]
        if self.instrument.settings.surface == "grid":
            parts = [self._midi_status,
                     f"Remote grid (no MIDI): {self._grid.statusText if self._grid is not None else 'none'}"]
        if self.instrument.input_paused:
            parts.append(f"Input paused ({self.instrument.input_reason})")
        if self._fit_note:
            parts.append(self._fit_note)
        note = self._calibration.get("note")
        if note:
            parts.append(note)
        if self.instrument.tuning_note:
            parts.append(self.instrument.tuning_note)
        target = self.target_note()
        if target:
            parts.append(target)
        if self._message:
            parts.append(self._message)
        return "   |   ".join(parts)

    @Property(str, notify=settingsChanged)
    def zoneText(self):
        """The channels for people (1-based): "MPE lower zone: master 1, members 2-16, bend ±48"."""
        z = self.instrument.zone()
        if not z["playable"]:
            return "No channel: nothing playable"
        if z["mode"] == MODE_CHANNEL:
            return f"Channel {z['channel'] + 1}, bend ±{z['bend_range']}"
        members = z["members"]
        span = ", ".join(_ranges([ch + 1 for ch in members]))
        master = z["master"]
        kind = {0: "lower zone", 15: "upper zone"}.get(master, "zone")
        head = f"MPE {kind}: master {master + 1}" if master is not None else "MPE, no master"
        config = "" if z["send_config"] else ", no config sent"
        return f"{head}, members {span}, bend ±{z['bend_range']}{config}"

    @Property("QStringList", notify=logChanged)
    def logLines(self):
        with self._dirty_lock:
            return list(self._log)

    def _get_monitor_visible(self):
        return self._monitor_visible

    def _set_monitor_visible(self, visible):
        if visible != self._monitor_visible:
            self._monitor_visible = visible
            self._log_dirty = True
            self.monitorVisibleChanged.emit()

    monitorVisible = Property(bool, _get_monitor_visible, _set_monitor_visible, notify=monitorVisibleChanged)

    @Slot()
    def sendConfig(self):
        """The MPE configuration again (a synth connected after the start missed it)."""
        self.instrument.start()
        self.log("MPE configuration sent")

    @Slot()
    def clearLog(self):
        with self._dirty_lock:
            self._log.clear()
        self.logChanged.emit()
