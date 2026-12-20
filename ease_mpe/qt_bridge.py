# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The Qt object QML sees as ``ease``: the grid's cells, the lit cells and touches, the settings,
the status and the MIDI monitor, and the touch slots of the surface.

The interface the QML pieces of ``EaseMpe`` use (so another engine, e.g. a touch controller of
phase 3, can drive the same KeyGrid): ``columns``, ``rows``, ``cells`` (dicts: col, row, name,
role, visible; ``layoutRevision``), ``revision`` (bumped when the lit cells or the touches change),
``cellLit(index)`` ("", "held", "sounding"), ``touches`` (dicts: id, x, y, x0, y0, bend_semitones,
timbre, ...), ``touchDown/touchMove/touchUp(id, x, y)`` (normalised: x from the left, y from the
top of the grid).

The base idea (a device model behind a QObject, changes collected and signalled on a timer, the
status text and the MIDI monitor's lines) is drivenbymoss-rust's
support/controller_simulator/sim_common/qt_base.py, reduced to what ease-mpe needs.
"""

import time
from collections import deque

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .scaler import NOTE_NAMES, SCALES
from .settings import LAYOUTS, SettingsError, Y_MODES
from .touch import TouchSource

LOG_LINES = 400
# The display refresh of lit cells and touch markers (the MIDI goes out at once)
TICK_MS = 16


class EaseBridge(QObject):
    layoutChanged = Signal()
    revisionChanged = Signal()
    settingsChanged = Signal()
    statusChanged = Signal()
    logChanged = Signal()
    monitorVisibleChanged = Signal()
    settingsVisibleChanged = Signal()

    def __init__(self, instrument, parent=None):
        super().__init__(parent)
        self.instrument = instrument
        self.source = TouchSource()
        self.source.connect(instrument.touch)
        self._revision = 0
        self._layout_revision = 0
        self._dirty: set[str] = set()
        self._cells: list[dict] = []
        self._lit: list[str] = []
        self._touches: list[dict] = []
        self._log: deque[str] = deque(maxlen=LOG_LINES)
        self._log_dirty = False
        self._start = time.monotonic()
        self._monitor_visible = False
        self._settings_visible = True
        self._midi_status = "MIDI: off"
        self._message = ""
        instrument.listeners.append(lambda what: self._dirty.add(what))
        instrument.monitor = lambda data, text: self.log(f"-> {data.hex(' ').upper():24s} {text}")
        self._rebuild_cells()
        self._update_lit()
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # Model

    def _rebuild_cells(self) -> None:
        self._cells = [{"col": c.col, "row": c.row, "name": c.name, "role": c.role, "visible": c.visible,
                        "note": c.note} for c in self.instrument.grid.cells]
        self._layout_revision += 1

    def _update_lit(self) -> None:
        lit = self.instrument.lit()
        self._lit = [lit.get((c["col"], c["row"]), "") for c in self._cells]
        self._touches = [self.instrument.touch_info(t) for t in self.instrument.touches.values()]

    def _tick(self) -> None:
        dirty, self._dirty = self._dirty, set()
        if "cells" in dirty:
            self._rebuild_cells()
            self.layoutChanged.emit()
        if "settings" in dirty:
            self.settingsChanged.emit()
            self.statusChanged.emit()
        if dirty & {"touches", "cells"}:
            self._update_lit()
            self._revision += 1
            self.revisionChanged.emit()
        if self._log_dirty and self._monitor_visible:
            self._log_dirty = False
            self.logChanged.emit()

    def log(self, line: str) -> None:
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

    @Property("QVariantList", notify=revisionChanged)
    def touches(self):
        return self._touches

    @Slot(int, result=str)
    def cellLit(self, index):
        return self._lit[index] if 0 <= index < len(self._lit) else ""

    # Touches (from KeyGrid.qml)

    @Slot(int, float, float)
    def touchDown(self, touch_id, x, y):
        self.source.down(touch_id, x, y)

    @Slot(int, float, float)
    def touchMove(self, touch_id, x, y):
        self.source.move(touch_id, x, y)

    @Slot(int, float, float)
    def touchUp(self, touch_id, x, y):
        self.source.up(touch_id, x, y)

    # Settings (TopBar.qml)

    @Property("QStringList", constant=True)
    def scaleNames(self):
        return list(SCALES)

    @Property("QStringList", constant=True)
    def tonicNames(self):
        return list(NOTE_NAMES)

    @Property("QStringList", constant=True)
    def layoutNames(self):
        return list(LAYOUTS)

    @Property("QStringList", constant=True)
    def yModeNames(self):
        return list(Y_MODES)

    @Property("QVariantMap", notify=settingsChanged)
    def settings(self):
        return self.instrument.settings.as_dict()

    @Slot(str, "QVariant", result=bool)
    def set(self, key, value):
        """Change a setting; False (and the reason in the status bar) if it's refused."""
        try:
            self.instrument.apply_settings(**{key: value})
        except SettingsError as ex:
            self._message = str(ex)
            self.statusChanged.emit()
            return False
        self._message = ""
        return True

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
        s = self.instrument.settings
        zone = f"MPE lower zone, {s.members} members, bend ±{s.bend_range}"
        parts = [self._midi_status, zone]
        if self._message:
            parts.append(self._message)
        return "   |   ".join(parts)

    @Property("QStringList", notify=logChanged)
    def logLines(self):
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
        self._log.clear()
        self.logChanged.emit()
