# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The touch debug view's Qt side (TouchDebug.qml): ``DebugBridge``, the QObject the QML reads
(the bridge's ``debug``), and ``TracePlot``, a QQuickPaintedItem drawing a value's time series
per finger and its histogram with QPainter (no per-point QML objects or JavaScript arrays: one
polyline per finger, painted when the samples changed; ``register_types`` makes it the QML type
``EaseMpeDebug.TracePlot``). The model is touchdebug.py (Qt-free)."""

import time
from collections import deque

from PySide6.QtCore import Property, QObject, QPointF, QRectF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF, QTransform
from PySide6.QtQuick import QQuickPaintedItem

from . import expression as ex
from .touchdebug import DEFAULT_SELECTION, SCALES, SETTLE_MS, SOURCE_VALUES, VALUES, ProbeError, TouchDebug

# Redraw at most every this many of the bridge's 16 ms ticks (about 30 frames per second)
TICK_DIVIDER = 2


def _fmt(value) -> str:
    if value is None:
        return "–"
    if isinstance(value, float) and abs(value) < 10 and value != int(value):
        return f"{value:.3f}".rstrip("0").rstrip(".")
    return f"{value:.0f}"


class DebugBridge(QObject):
    """The debug view's state for QML (README "Touch debug and expression mapping")."""

    visibleChanged = Signal()
    panelChanged = Signal()
    selectionChanged = Signal()
    windowChanged = Signal()
    revisionChanged = Signal()
    replayChanged = Signal()

    def __init__(self, bridge, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.instrument = bridge.instrument
        self.model = TouchDebug(self.instrument)
        self._visible = False
        self._panel = False
        self._selection = list(DEFAULT_SELECTION)
        self._revision = 0
        self._ticks = 0
        self._now = time.monotonic_ns() // 1000
        self._origin = self._now
        self._message = ""

    def tick(self) -> None:
        """The bridge's timer: new samples, a redraw at about 30 fps while something changes."""
        if not self._visible:
            return
        self._ticks += 1
        if self._ticks % TICK_DIVIDER:
            return
        self._now = time.monotonic_ns() // 1000
        replaying = self.model.replay is not None and self.model.replay.playing
        if self.model.tick(self._now):
            self._revision += 1
            self.revisionChanged.emit()
        if replaying and not self.model.replay.playing:
            self.replayChanged.emit()

    @property
    def now(self) -> int:
        """The time of the last tick, CLOCK_MONOTONIC microseconds (the plots' right edge)."""
        return self._now

    @property
    def origin(self) -> int:
        """A fixed time near the start (the plots' data coordinates count from it)."""
        return self._origin

    # Shown / layout

    def _get_visible(self):
        return self._visible

    def _set_visible(self, on):
        on = bool(on)
        if on == self._visible:
            return
        self._visible = on
        if on:
            native = self.instrument.native
            self.model.set_device_info(native.device_info() if native is not None else None)
        self.model.show(on)
        self.visibleChanged.emit()
        self._revision += 1
        self.revisionChanged.emit()

    visible = Property(bool, _get_visible, _set_visible, notify=visibleChanged)

    def _get_panel(self):
        return self._panel

    def _set_panel(self, on):
        if bool(on) != self._panel:
            self._panel = bool(on)
            self.panelChanged.emit()

    panel = Property(bool, _get_panel, _set_panel, notify=panelChanged)
    """True: the full panel (opaque, the mapping editor beside the plots); false: the overlay over
    the playing surface (semi-transparent, the surface stays playable)."""

    def _get_selection(self):
        return list(self._selection)

    def _set_selection(self, keys):
        keys = [k for k in keys if k in VALUES]
        if keys != self._selection:
            self._selection = keys
            self.selectionChanged.emit()

    selection = Property("QStringList", _get_selection, _set_selection, notify=selectionChanged)

    @Slot(str)
    def toggleValue(self, key):
        keys = list(self._selection)
        if key in keys:
            keys.remove(key)
        elif key in VALUES:
            keys.append(key)
        self._set_selection(keys)

    def _get_window(self):
        return self.model.history.window

    def _set_window(self, seconds):
        seconds = max(1.0, min(60.0, float(seconds)))
        if seconds != self.model.history.window:
            self.model.history.window = seconds
            self.windowChanged.emit()

    window = Property(float, _get_window, _set_window, notify=windowChanged)

    @Property("QVariantList", constant=True)
    def values(self):
        """The values to choose from: {key, label, group}."""
        return [{"key": v.key, "label": v.label, "group": v.group} for v in VALUES.values()]

    @Property(int, notify=revisionChanged)
    def revision(self):
        return self._revision

    # Per value (the plots)

    @Slot(str, result=str)
    def label(self, key):
        return VALUES[key].label if key in VALUES else key

    @Slot(str, result="QVariantList")
    def plotRange(self, key):
        lo, hi = self.model.plot_range(key) if key in VALUES else (0.0, 1.0)
        return [lo, hi]

    @Slot(str, result=str)
    def scaleMode(self, key):
        """The plot's y scale: "auto" (the values in the window), "fixed" or "full"."""
        return self.model.scale(key) if key in VALUES else "auto"

    @Slot(str, str)
    def setScaleMode(self, key, mode):
        if key in VALUES and mode in SCALES:
            self.model.set_scale(key, mode)
            self._revision += 1
            self.revisionChanged.emit()

    @Slot(str)
    def cycleScale(self, key):
        """auto -> fixed (the range shown now) -> full -> auto."""
        mode = self.scaleMode(key)
        self.setScaleMode(key, SCALES[(SCALES.index(mode) + 1) % len(SCALES)])

    @Slot(str, result="QVariantList")
    def readout(self, key):
        """The fingers down: {colour, value, text} with the mapped output where this is a
        mapping's source, and for the raw values the strike's and the settled value."""
        h = self.model.history
        out = []
        maps = [w for w in ("velocity", "z") if self.model.mapping_value(w) == key]
        for trace in h.active:
            last = trace.last
            v = h.value(key, last) if last is not None else None
            text = _fmt(v)
            for which in maps:
                text += f" → {'vel' if which == 'velocity' else 'Z'} {_fmt(self.model.mapped(which, v))}"
            if VALUES.get(key) is not None and VALUES[key].group == "raw" and key not in ("x", "y"):
                first, settled = h.strike(trace, key)
                if first is not None:
                    text += f"  (strike {_fmt(first)}, {SETTLE_MS} ms {_fmt(settled)})"
            out.append({"colour": trace.colour, "value": v, "text": text})
        return out

    @Slot(str, result="QVariantMap")
    def stats(self, key):
        if key not in VALUES:
            return {}
        st = self.model.stats(key)
        text = "no data" if not st["n"] else (f"min {_fmt(st['min'])}  p5 {_fmt(st['p5'])}  p50 {_fmt(st['p50'])}"
                                              f"  p95 {_fmt(st['p95'])}  max {_fmt(st['max'])}")
        return {"n": st["n"], "min": st["min"], "max": st["max"], "p5": st["p5"], "p50": st["p50"],
                "p95": st["p95"], "text": text}

    # The mapping (the editor and the range handles)

    @Slot(str, result=str)
    def mappingValue(self, which):
        """The value whose plot holds the mapping's range handles ("" when the mapping is off)."""
        return self.model.mapping_value(which) or ""

    @Slot(str, result=str)
    def mapSpec(self, which):
        """The mapping as a --map SPEC (for the command line), "" when off."""
        return ex.describe_map(self.instrument.settings, which)

    @Slot(str, float, float, result=bool)
    def setRange(self, which, lo, hi):
        """A mapping's input range (the handles, the numeric entry): False if refused."""
        if hi <= lo:
            return False
        prefix = "velocity_" if which == "velocity" else "z_"
        return self.bridge.apply({prefix + "in_min": float(lo), prefix + "in_max": float(hi)})

    @Slot(str, "QVariant", result="QVariant")
    def mapped(self, which, raw):
        """A raw value through the mapping now (no smoothing), None when off."""
        try:
            raw = float(raw)
        except (TypeError, ValueError):
            return None
        return self.model.mapped(which, raw)

    @Slot(str, result="QVariantMap")
    def curvePreview(self, which):
        """The transfer curve for the editor (TouchDebug.curve_preview): lo, hi, inMin, inMax,
        outMin, outMax, points [[raw, output], ...]; {} when the mapping is off."""
        p = self.model.curve_preview(which)
        if p is None:
            return {}
        return {"key": p["key"], "lo": p["lo"], "hi": p["hi"], "inMin": p["in_min"], "inMax": p["in_max"],
                "outMin": p["out_min"], "outMax": p["out_max"], "points": [[x, y] for x, y in p["points"]]}

    @Property("QStringList", constant=True)
    def sourceNames(self):
        return ["off"] + list(SOURCE_VALUES)

    @Property("QStringList", constant=True)
    def zTargets(self):
        return list(ex.Z_TARGETS)

    # The replay of a probe recording

    @Slot(str, result=bool)
    def loadReplay(self, path):
        """Play an ``ease-mpe-touch-probe --csv`` recording (a path or a file:// URL)."""
        if path.startswith("file://"):
            from urllib.parse import unquote, urlparse
            path = unquote(urlparse(path).path)
        try:
            self.model.load_replay(path, self.instrument.aspect)
        except (OSError, ProbeError) as error:
            self._message = f"replay: {error}"
            self.bridge.log(self._message)
            self.replayChanged.emit()
            return False
        self._message = ""
        self.replayChanged.emit()
        return True

    @Slot()
    def restartReplay(self):
        if self.model.replay is not None:
            self.model.history.clear()
            self.model.replay.start()
            self.replayChanged.emit()

    @Slot()
    def stopReplay(self):
        if self.model.replay is not None:
            self.model.replay.stop()
            self.replayChanged.emit()

    @Property(str, notify=replayChanged)
    def replayText(self):
        r = self.model.replay
        if self._message:
            return self._message
        if r is None:
            return ""
        state = "playing" if r.playing else "done"
        return f"{r.name}: {len(r.events)} events, {r.duration:.1f} s ({state})"

    @Property(bool, notify=replayChanged)
    def replaying(self):
        return self.model.replay is not None and self.model.replay.playing

    @Property(bool, notify=replayChanged)
    def hasReplay(self):
        return self.model.replay is not None


class TracePlot(QQuickPaintedItem):
    """A value's time series per finger over the debug view's window (newest at the right), the
    histogram of the window in a strip at the right. Set ``source`` (the DebugBridge), ``key``,
    ``lo`` / ``hi`` (the plot's range) and bind ``revision`` to the bridge's to repaint.

    Each finger's line is a QPolygonF in data coordinates (seconds, value), extended by the new
    samples and cut at the front as the window moves on; a painter transform maps it to the plot,
    so a frame costs the drawing, not the points (the Duet's CPU)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        self._key = ""
        self._lo = 0.0
        self._hi = 1.0
        self._revision = 0
        self._hist_width = 48.0
        self._grid = QColor(255, 255, 255, 28)
        self._hist = QColor(255, 255, 255, 110)
        self._lines: dict[int, tuple] = {}
        """id(trace) -> (the trace, its polygon, the samples' indices of its points, the next
        sample index to take)"""
        self.setRenderTarget(QQuickPaintedItem.FramebufferObject)
        self.setAntialiasing(False)

    def _prop(name, kind, default=None):  # noqa: N805 - a property factory in the class body
        attr = "_" + name

        def get(self):
            return getattr(self, attr)

        def set_(self, value):
            if getattr(self, attr) != value:
                setattr(self, attr, value)
                if name == "key":
                    self._lines.clear()
                self.update()
        return Property(kind, get, set_)

    source = _prop("source", QObject)
    key = _prop("key", str)
    lo = _prop("lo", float)
    hi = _prop("hi", float)
    revision = _prop("revision", int)
    histogramWidth = _prop("hist_width", float)
    del _prop

    def _line(self, trace, origin: int) -> QPolygonF:
        """The trace's polygon, brought up to date (data coordinates: seconds since origin)."""
        entry = self._lines.get(id(trace))
        if entry is None or entry[0] is not trace:
            entry = (trace, QPolygonF(), deque(), trace.dropped)
        trace_, poly, indices, taken = entry
        cut = 0
        while indices and indices[0] < trace.dropped:
            indices.popleft()
            cut += 1
        if cut:
            poly.remove(0, cut)
        column = trace.columns[self._key]
        start = max(taken, trace.dropped)
        for i in range(start - trace.dropped, len(column)):
            v = column[i]
            if v is not None:
                poly.append(QPointF((trace.times[i] - origin) / 1e6, v))
                indices.append(trace.dropped + i)
        self._lines[id(trace)] = (trace, poly, indices, trace.dropped + len(column))
        return poly

    def paint(self, painter: QPainter):
        w, h = self.width(), self.height()
        src = self._source
        if w <= 0 or h <= 0 or src is None or not self._key:
            return
        model = src.model
        hist_w = min(self._hist_width, w / 4)
        plot_w = w - hist_w - 4
        lo, hi = self._lo, self._hi
        span = (hi - lo) or 1.0
        window = model.history.window
        painter.setPen(QPen(self._grid, 1))
        for f in (0.0, 0.25, 0.5, 0.75, 1.0):
            y = round((h - 1) * (1 - f)) + 0.5
            painter.drawLine(QPointF(0, y), QPointF(plot_w, y))
        for sec in range(1, int(window)):
            x = round(plot_w * (1 - sec / window)) + 0.5
            painter.drawLine(QPointF(x, 0), QPointF(x, h))

        def ypos(v):
            return (h - 1) * (1 - (min(max(v, lo), hi) - lo) / span)
        origin = src.origin
        now_s = (src.now - origin) / 1e6
        # data (seconds since origin, value) -> pixels
        xs = plot_w / window
        to_plot = QTransform(xs, 0, 0, -(h - 1) / span, plot_w - now_s * xs, (h - 1) * (1 + lo / span))
        traces = model.history.all_traces()
        live = {id(t) for t in traces}
        for gone in [k for k in self._lines if k not in live]:
            del self._lines[gone]
        painter.save()
        painter.setClipRect(QRectF(0, 0, plot_w, h))
        for trace in traces:
            poly = self._line(trace, origin)
            if poly.isEmpty():
                continue
            colour = QColor(trace.colour)
            pen = QPen(colour, 1)
            pen.setCosmetic(True)
            painter.setTransform(to_plot)
            painter.setPen(pen)
            if poly.size() > 1:
                painter.drawPolyline(poly)
            last = to_plot.map(poly.at(poly.size() - 1))
            painter.resetTransform()
            if trace.end is None:  # held: its value runs on to now
                painter.drawLine(last, QPointF(plot_w, last.y()))
                painter.setBrush(colour)
                painter.drawEllipse(QPointF(plot_w, last.y()), 4, 4)
                painter.setBrush(Qt.NoBrush)
            elif poly.size() == 1:
                painter.drawLine(last, QPointF(last.x() + 2, last.y()))
        painter.restore()
        st = model.stats(self._key) if (lo, hi) == model.plot_range(self._key) else model.history.stats(self._key, lo, hi)
        if st["n"]:
            bins = len(st["hist"])
            bh = h / bins
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._hist)
            for i, f in enumerate(st["hist"]):
                if f > 0:
                    painter.drawRect(QRectF(w - hist_w, h - (i + 1) * bh, hist_w * f, max(1.0, bh - 1)))
            painter.setPen(QPen(QColor("#ffffff"), 1, Qt.DashLine))
            for p in (st["p5"], st["p50"], st["p95"]):
                y = ypos(p)
                painter.drawLine(QPointF(w - hist_w, y), QPointF(w, y))


def register_types() -> None:
    """The QML types of the debug view (``import EaseMpeDebug``); TouchDebug.qml needs them.
    Call once before loading QML that shows the debug view (EaseBridge does)."""
    from PySide6.QtQml import qmlRegisterType
    global _registered
    if not _registered:
        qmlRegisterType(TracePlot, "EaseMpeDebug", 1, 0, "TracePlot")
        _registered = True


_registered = False
