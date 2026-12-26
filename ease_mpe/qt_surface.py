# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The remote grid in Qt (doc/CONTROL_SURFACE_PLAN.md, phase 2): ``SurfaceBridge``, the QObject
``RemoteGrid.qml`` draws (the standalone window's ``ease.grid``; a host may make its own), and
``GridLevels``, the QML item that shows the LED levels as one small texture.

Rendering (the Thunder lessons, doc/STATUS.md "Rendering on weak GPUs"): nothing is converted per
frame. ``tick()`` (16 ms) loads the blocks' seq words and copies a block only when its seq moved;
the LED levels then go to ``GridLevels`` as raw bytes, which makes a cols x rows texture of them
(an indexed image, the 16 levels' colours as its colour table: the varibright ramp and the
intensity cost nothing per key) drawn scaled with nearest filtering under a static mask of the
key shapes (RemoteGrid.qml). So a change of all 256 keys is one 512-byte copy, one tiny texture
upload and one redraw, at most once per tick; no change, no redraw (``levelRevision``,
``GridLevels.paints``). The labels and groups are lists for Repeaters, rebuilt only when the
labels block changes.

Touches: RemoteGrid's touch area calls ``touchDown/touchMove/touchUp(id, x, y)`` (normalised to
the key area, y from the top). In the standalone app they go through the instrument
(``Instrument.touch`` → ``Instrument.grid_sink``: also the control socket's scripted touches and
the native engine's device touches come that way, and nothing plays); a host without an
instrument gets them straight to the ``GridHost``. The client is woken once per event-loop pass
after the touches (a zero timer), not per touch point.
"""

from PySide6.QtCore import Property, QObject, QRectF, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QImage
from PySide6.QtQuick import QQuickItem, QSGSimpleTextureNode, QSGTexture

from . import surface_shm as shm
from .grid_host import GridHost
from .settings import GRID_SIZES
from .touch import DOWN, MOVE, UP, TouchEvent

TICK_MS = 16


class SurfaceBridge(QObject):
    infoChanged = Signal()
    levelsChanged = Signal()
    labelsChanged = Signal()
    touchesChanged = Signal()
    optionsChanged = Signal()

    def __init__(self, host: GridHost | None = None, route=None, timer: bool = False, parent=None):
        """``route``: a function of a TouchEvent the touch slots go through (the app: the
        instrument's touch source, whose grid_sink is ``sink``); None: straight to the host.
        ``timer``: tick on an own 16 ms timer (a host without EaseBridge)."""
        super().__init__(parent)
        self.host = host or GridHost()
        self.route = route
        self.level_data = bytes(shm.GRID_COLS * shm.GRID_ROWS)
        """The levels as the grid block has them ([y][x], GRID_COLS a row): GridLevels reads it."""
        self.intensity = 15
        self._level_revision = 0
        self._label_revision = 0
        self._labels: list[dict] = []
        self._groups: list[dict] = []
        self._title = ""
        self._script = ""
        self._touches: list[dict] = []
        self._touch_revision = -1
        self._info = self.host.info()
        self._status_text = self.host.status_text()
        self._show_labels = True
        self._flush_pending = False
        self._timer = None
        if timer:
            self._timer = QTimer(self)
            self._timer.setInterval(TICK_MS)
            self._timer.timeout.connect(self.tick)
            self._timer.start()

    # The host's side

    def sink(self, event: TouchEvent) -> None:
        """A touch event for the host (Instrument.grid_sink); the client is woken after the
        event loop's pass."""
        self.host.touch(event.kind, event.id, event.x, event.y, event.time, event.pressure, event.size, event.minor)
        if not self._flush_pending:
            self._flush_pending = True
            QTimer.singleShot(0, self._flush)

    def _flush(self) -> None:
        self._flush_pending = False
        self.host.flush()

    def tick(self) -> None:
        """Presence, discovery, the blocks (when their seq moved), the touch markers."""
        host = self.host
        if host.tick() or host.status_text() != self._status_text:
            self._info = host.info()
            self._status_text = host.status_text()
            if host.host is None:
                self._set_levels(None)
                self._set_labels(None)
            self.infoChanged.emit()
        grid, labels = host.frame()
        if grid:
            shape = (self._info["shape"])
            self._set_levels(host.grid)
            if host.shape != shape:
                self._info = host.info()
                self.infoChanged.emit()
        if labels:
            self._set_labels(host.labels)
        if host.touch_revision != self._touch_revision:
            self._touch_revision = host.touch_revision
            self._touches = host.touches()
            self.touchesChanged.emit()
        host.flush()

    def _set_levels(self, g) -> None:
        if g is None:
            data, intensity = bytes(shm.GRID_COLS * shm.GRID_ROWS), 15
        else:
            data, intensity = g.level, min(15, g.intensity)
        if data == self.level_data and intensity == self.intensity:
            return
        self.level_data, self.intensity = data, intensity
        self._level_revision += 1
        self.levelsChanged.emit()

    def _set_labels(self, lb) -> None:
        if lb is None:
            labels, groups, title, script = [], [], "", ""
        else:
            labels = [{"x": x, "y": y, "text": text} for (x, y), text in sorted(lb.keys.items())]
            groups = [{"x1": g.x1, "y1": g.y1, "x2": g.x2, "y2": g.y2, "style": g.style, "name": g.name,
                       "region": g.style == shm.GROUP_REGION} for g in lb.groups]
            title, script = lb.title, lb.script
        self._labels, self._groups, self._title, self._script = labels, groups, title, script
        self._label_revision += 1
        self.labelsChanged.emit()

    def close(self) -> None:
        if self._timer is not None:
            self._timer.stop()
        self.host.close()

    def set_options(self, active: bool, choice: str, slide: bool, labels: bool, size: str, settings=None) -> None:
        """The settings (grid_client, grid_slide, grid_labels, grid_size) and whether the grid is
        the surface (claimed while it is)."""
        host = self.host
        host.settings = settings
        host.set_slide(slide)
        host.set_choice(choice)
        host.set_size(size)
        changed = host.set_active(active)
        if labels != self._show_labels:
            self._show_labels = labels
            changed = True
        self.optionsChanged.emit()
        if changed:
            self.tick()

    # QML: the client and its state

    @Property(str, notify=infoChanged)
    def status(self):
        """off, searching, taken, waiting or ready (grid_host)."""
        return self._info["status"]

    @Property(str, notify=infoChanged)
    def statusText(self):
        return self._status_text

    @Property(str, notify=infoChanged)
    def clientLabel(self):
        """name-instance ("norns-0"), "" without a client."""
        return self._info["label"]

    @Property(str, notify=infoChanged)
    def clientName(self):
        return self._info["client"]

    @Property(int, notify=infoChanged)
    def clientInstance(self):
        return self._info["instance"]

    @Property(str, notify=infoChanged)
    def clientTitle(self):
        """The client's own title (its header: "norns", "demo")."""
        return self._info["title"]

    @Property("QStringList", notify=infoChanged)
    def clients(self):
        """The alive clients found (name-instance)."""
        return self._info["clients"]

    @Property("QStringList", constant=True)
    def sizes(self):
        return list(GRID_SIZES)

    @Property(int, notify=infoChanged)
    def columns(self):
        return self._info["shape"][0]

    @Property(int, notify=infoChanged)
    def rows(self):
        return self._info["shape"][1]

    @Property(bool, notify=optionsChanged)
    def slide(self):
        return self.host.slide

    @Property(bool, notify=optionsChanged)
    def showLabels(self):
        return self._show_labels

    def _get_visible(self):
        return self.host.visible

    def _set_visible(self, on):
        if bool(on) != self.host.visible:
            self.host.set_visible(on)
            self.visibleChanged.emit()

    visibleChanged = Signal()
    visible = Property(bool, _get_visible, _set_visible, notify=visibleChanged)
    """The grid is shown (GRID_VISIBLE; hidden: every key up)."""

    # QML: the LEDs, labels, groups

    @Property(int, notify=levelsChanged)
    def levelRevision(self):
        """Bumped when the LED levels (or the intensity) changed: one redraw each."""
        return self._level_revision

    @Property(int, notify=levelsChanged)
    def intensityLevel(self):
        return self.intensity

    @Property(int, notify=labelsChanged)
    def labelRevision(self):
        return self._label_revision

    @Property("QVariantList", notify=labelsChanged)
    def labels(self):
        """The keys with a label: x, y, text."""
        return self._labels

    @Property("QVariantList", notify=labelsChanged)
    def groups(self):
        """x1, y1, x2, y2 (inclusive), style, region (a tinted area, else an outline), name."""
        return self._groups

    @Property(str, notify=labelsChanged)
    def title(self):
        """The client's title line (the page, the focus, held modifiers)."""
        return self._title

    @Property(str, notify=labelsChanged)
    def script(self):
        return self._script

    @Property("QVariantList", notify=touchesChanged)
    def touches(self):
        """The fingers: id, x, y (the key area's, 0..1), kx, ky (the key held, -1 none)."""
        return self._touches

    # QML: touches

    @Slot(int, float, float)
    def touchDown(self, touch_id, x, y):
        self._touch(DOWN, touch_id, x, y)

    @Slot(int, float, float)
    def touchMove(self, touch_id, x, y):
        self._touch(MOVE, touch_id, x, y)

    @Slot(int, float, float)
    def touchUp(self, touch_id, x, y):
        self._touch(UP, touch_id, x, y)

    def _touch(self, kind, touch_id, x, y):
        event = TouchEvent(kind, touch_id, x, y)
        if self.route is not None:
            self.route(event)
        else:
            self.sink(event)


class GridLevels(QQuickItem):
    """The LED levels of a SurfaceBridge as one texture: a texel per key (nearest filtering), the
    colour of level l at intensity i ``offColor`` mixed towards ``ledColor`` by
    (l / 15 * i / 15) ** curve. Redrawn when ``revision`` (bind surface.levelRevision) or a colour
    changes; ``paints`` counts the redraws."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFlag(QQuickItem.ItemHasContents, True)
        self._surface = None
        self._revision = 0
        self._led = QColor("#fff1d6")
        self._off = QColor("#26272d")
        self._curve = 0.8
        self._paints = 0
        self._texture = None
        self._table = None

    def _get_surface(self):
        return self._surface

    def _set_surface(self, surface):
        self._surface = surface
        self.update()

    surface = Property(QObject, _get_surface, _set_surface)

    def _get_revision(self):
        return self._revision

    def _set_revision(self, value):
        if value != self._revision:
            self._revision = value
            self.update()

    revision = Property(int, _get_revision, _set_revision)

    def _color_property(name):  # noqa: N805 - a property factory
        def get(self):
            return getattr(self, name)

        def set_(self, value):
            value = QColor(value)
            if value != getattr(self, name):
                setattr(self, name, value)
                self._table = None
                self.update()
        return Property(QColor, get, set_)

    ledColor = _color_property("_led")
    offColor = _color_property("_off")

    def _get_curve(self):
        return self._curve

    def _set_curve(self, value):
        if value != self._curve:
            self._curve = float(value)
            self._table = None
            self.update()

    curve = Property(float, _get_curve, _set_curve)

    def _get_paints(self):
        return self._paints

    paints = Property(int, _get_paints)

    def _colors(self, intensity: int) -> list[int]:
        if self._table is None or self._table[0] != intensity:
            off, led = self._off, self._led
            table = []
            for level in range(16):
                f = (level / 15 * intensity / 15) ** self._curve if level else 0.0
                table.append(QColor.fromRgbF(off.redF() + (led.redF() - off.redF()) * f,
                                             off.greenF() + (led.greenF() - off.greenF()) * f,
                                             off.blueF() + (led.blueF() - off.blueF()) * f,
                                             off.alphaF() + (led.alphaF() - off.alphaF()) * f).rgba())
            table += [table[15]] * 240  # levels above 15 (the client's mistake) as 15
            self._table = (intensity, table)
        return self._table[1]

    def updatePaintNode(self, node, _data):
        # The render thread, while the UI thread waits: the surface's bytes are stable here
        s = self._surface
        w, h = self.width(), self.height()
        if s is None or w <= 0 or h <= 0 or self.window() is None:
            return None
        cols, rows = s.columns, s.rows
        image = QImage(s.level_data, shm.GRID_COLS, shm.GRID_ROWS, shm.GRID_COLS, QImage.Format_Indexed8)
        image.setColorTable(self._colors(s.intensity))
        image = image.copy(0, 0, cols, rows)
        if node is None:
            node = QSGSimpleTextureNode()
            node.setFiltering(QSGTexture.Nearest)
        texture = self.window().createTextureFromImage(image)
        node.setTexture(texture)
        self._texture = texture  # the previous one goes now (on this thread), the node holds this
        node.setRect(QRectF(0, 0, w, h))
        self._paints += 1
        return node

    def geometryChange(self, new, old):
        super().geometryChange(new, old)
        if new.size() != old.size():
            self.update()


def register_types() -> None:
    """The QML type RemoteGrid.qml needs (``import EaseMpeSurface``: GridLevels). Call once
    before loading QML that shows the remote grid (EaseBridge does)."""
    from PySide6.QtQml import qmlRegisterType
    global _registered
    if not _registered:
        qmlRegisterType(GridLevels, "EaseMpeSurface", 1, 0, "GridLevels")
        _registered = True


_registered = False
