# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The remote surface in Qt (doc/CONTROL_SURFACE_PLAN.md, phases 2 and 4, §10): ``SurfaceBridge``,
the QObject ``RemoteGrid.qml`` and ``RemoteSurface.qml`` draw (the standalone window's
``ease.grid``; a host may make its own); ``GridLevels``, the QML item that shows the LED levels as
one small texture; ``SurfaceDisplay``, the client's display (norns' screen) as a texture rendered
only on a new frame or a resize; ``RingLevels``, an arc ring's 64 LEDs, painted only when they
change.

Rendering (the Thunder lessons, doc/STATUS.md "Rendering on weak GPUs"): nothing is converted per
frame. ``tick()`` (16 ms) loads the blocks' seq words and copies a block only when its seq moved;
the LED levels then go to ``GridLevels`` as raw bytes, which makes a cols x rows texture of them
(an indexed image, the 16 levels' colours as its colour table: the varibright ramp and the
intensity cost nothing per key) drawn scaled with nearest filtering under a static mask of the
key shapes (RemoteGrid.qml). So a change of all 256 keys is one 512-byte copy, one tiny texture
upload and one redraw, at most once per tick; no change, no redraw (``levelRevision``,
``GridLevels.paints``). The labels and groups are lists for Repeaters, rebuilt only when the
labels block changes.

The combined view (RemoteSurface.qml): the grid, the display, the buttons and knobs, the arc's
rings, placed by the host's layout (``layout``: surface_layout.Layout.dict(), for the view's size
``setViewSize``). One touch area over the whole view gives every touch normalised to the key area
(``layout.key``); the host sends one landing on the keys to the grid and the others to the parts
(grid_host, surface_parts), so the native engine's samples, the mouse and scripts take the same
way. The display is drawn by norns-ease's renderer (``norns_host.display``, imported when a frame
in its format comes: ease-mpe doesn't depend on it; without it the screen says so) at the item's
pixel size, so it is sharp at any scale; GRAY8 and ARGB32 frames are textures of their pixels,
scaled nearest. ``SurfaceDisplay.renders`` and ``lastRenderMs`` count and time the renders.

Touches: RemoteGrid's touch area calls ``touchDown/touchMove/touchUp(id, x, y)`` (normalised to
the key area, y from the top). In the standalone app they go through the instrument
(``Instrument.touch`` → ``Instrument.grid_sink``: also the control socket's scripted touches and
the native engine's device touches come that way, and nothing plays); a host without an
instrument gets them straight to the ``GridHost``. The client is woken once per event-loop pass
after the touches (a zero timer), not per touch point.
"""

import math
from collections import deque
import time

from PySide6.QtCore import Property, QObject, QPointF, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPolygonF
from PySide6.QtQuick import QQuickItem, QQuickPaintedItem, QSGSimpleTextureNode, QSGTexture

from . import surface_shm as shm
from .grid_host import GridHost
from .settings import GRID_SIZES
from .touch import DOWN, MOVE, UP, TouchEvent

TICK_MS = 16
_NO_PEN = Qt.PenStyle.NoPen


NO_NORNS_HOST = "norns_host not installed"


class SurfaceBridge(QObject):
    infoChanged = Signal()
    levelsChanged = Signal()
    labelsChanged = Signal()
    touchesChanged = Signal()
    optionsChanged = Signal()
    layoutChanged = Signal()
    controlsChanged = Signal()
    partsChanged = Signal()
    arcChanged = Signal()
    displayChanged = Signal()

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
        self._layout: dict = {}
        self._layout_revision = -1
        self._buttons: list[dict] = []
        self._knobs: list[dict] = []
        self._parts_revision = -1
        self._arc_revision = 0
        self.arc_data = (0, 15, bytes(shm.RINGS * shm.RING_LEDS), (-1.0,) * shm.RINGS)
        """(rings, intensity, levels [ring][led], dots): RingLevels reads it."""
        self._ring_names: list[str] = [""] * shm.RINGS
        self._display_revision = 0
        self._display_error = ""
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
                self._set_arc(None)
                self._set_controls()
                self._display_revision += 1
                self.displayChanged.emit()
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
        parts = host.frame_parts()
        if "arc" in parts:
            self._set_arc(host.arc)
        if "controls" in parts:
            self._set_controls()
        if parts & {"display", "display_info"}:
            self._display_revision += 1
            self._check_display()
            self.displayChanged.emit()
        if host.layout_revision != self._layout_revision:
            self._layout_revision = host.layout_revision
            self._layout = host.layout.dict() if host.layout is not None else {}
            self.layoutChanged.emit()
        if host.parts.revision != self._parts_revision:
            self._parts_revision = host.parts.revision
            self.partsChanged.emit()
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

    def _set_arc(self, a) -> None:
        if a is None:
            self.arc_data = (0, 15, bytes(shm.RINGS * shm.RING_LEDS), (-1.0,) * shm.RINGS)
        else:
            self.arc_data = (min(shm.RINGS, a.rings), min(15, a.intensity), a.level, a.dot)
        self._arc_revision += 1
        self.arcChanged.emit()

    def _set_controls(self) -> None:
        c = self.host.controls
        self._buttons = [{"name": b.name, "led": -1 if b.led is None else b.led, "modifier": b.modifier}
                         for b in (c.buttons if c is not None else [])]
        self._knobs = [{"name": k.name, "steps": k.steps or 24} for k in (c.knobs if c is not None else [])]
        self.controlsChanged.emit()

    def _check_display(self) -> None:
        """The display's error text: norns' format without norns_host (an import at use time)."""
        info = self.host.display_info
        error = ""
        if info is not None and info.format == shm.DISPLAY_NORNS_ND:
            try:
                import norns_host.display  # noqa: F401 - only whether it is there
            except ImportError:
                error = NO_NORNS_HOST
        self._display_error = error

    def render_display(self, width: int, height: int):
        """The latest frame as a QImage: norns' display list rendered at width x height device
        pixels (sharp at any size), the pixel formats at their own size (the texture scales them
        nearest). None: nothing to draw (no frame, an error: ``displayError``)."""
        info, frame = self.host.display_info, self.host.display
        if info is None or frame is None:
            return None
        data = frame[1]
        if info.format == shm.DISPLAY_NORNS_ND:
            try:
                from norns_host import display as nd
            except ImportError:
                self._display_error = NO_NORNS_HOST
                return None
            try:
                image = nd.render(data, width, height, 1.0, fonts_dir=info.resources or None)
            except nd.DisplayListError as e:
                self._display_error = f"display: {e}"
                return None
            self._display_error = ""
            return image
        w, h = info.width, info.height
        if info.format == shm.DISPLAY_GRAY8 and w > 0 and h > 0 and len(data) >= w * h:
            return QImage(data, w, h, w, QImage.Format_Grayscale8).copy()
        if info.format == shm.DISPLAY_ARGB32 and w > 0 and h > 0 and len(data) >= 4 * w * h:
            return QImage(data, w, h, 4 * w, QImage.Format_ARGB32_Premultiplied).copy()
        return None

    def save_display(self, path: str, scale: float = 4) -> dict:
        """The control socket's ``screenshot_display``: the current frame rendered at scale x the
        display's size (norns' display list by norns_host.display, the pixel formats scaled
        nearest) to a PNG; path, frame, width, height. grid_host.SurfaceError: no display, hidden,
        no frame yet, not drawable (``displayError``), not written."""
        from .grid_host import SurfaceError
        host = self.host
        if host.host is None:
            raise SurfaceError(f"no client ({host.status_text()})")
        if not host.offered()["display"]:
            raise SurfaceError(f"{host.info()['label']} has no display")
        if not host.show["display"]:
            raise SurfaceError("the display is hidden (grid_screen off)")
        info, frame = host.display_info, host.display
        if info is None or frame is None:
            raise SurfaceError("no display frame yet")
        w, h = max(1, round(info.width * scale)), max(1, round(info.height * scale))
        image = self.render_display(w, h)
        if image is None:
            raise SurfaceError(self._display_error or "the frame can't be drawn")
        if (image.width(), image.height()) != (w, h):
            image = image.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
        if not image.save(path, "PNG"):
            raise SurfaceError(f"can't write {path}")
        return {"path": path, "frame": frame[0], "width": w, "height": h}

    def _set_labels(self, lb) -> None:
        if lb is None:
            labels, groups, title, script = [], [], "", ""
            self._ring_names = [""] * shm.RINGS
        else:
            self._ring_names = list(lb.rings)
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
        """The settings (grid_client, grid_slide, grid_labels, grid_size; grid_screen,
        grid_controls, grid_arc from settings) and whether the grid is the surface (claimed while
        it is)."""
        host = self.host
        host.settings = settings
        host.set_slide(slide)
        host.set_choice(choice)
        host.set_size(size)
        if settings is not None:
            host.set_show(settings.grid_screen, settings.grid_controls, settings.grid_arc)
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

    # QML: the combined view

    @Slot(float, float)
    def setViewSize(self, width, height):
        """The combined view's size: the layout (``layout``)."""
        self.host.set_view(width, height)
        if self.host.layout_revision != self._layout_revision:
            self._layout_revision = self.host.layout_revision
            self._layout = self.host.layout.dict() if self.host.layout is not None else {}
            self.layoutChanged.emit()

    @Property("QVariantMap", notify=layoutChanged)
    def layout(self):
        """surface_layout.Layout.dict(): key, grid, screen, controls, buttons, knobs, arc, rings
        (rects {x, y, width, height}, circles {cx, cy, r, x, y, size}); {} before a size."""
        return self._layout

    @Property(bool, notify=infoChanged)
    def starting(self):
        """The client runs but is not ready (client_state STARTING): its controls may not
        respond yet (drawn greyed, the screen dimmed; the events still go)."""
        return self.host.host is not None and self._info.get("state") == shm.STARTING

    def _offer(self, part):
        return self.host.host is not None and self.host.offered()[part]

    @Property(bool, notify=infoChanged)
    def hasGrid(self):
        return self.host.offered()["grid"]

    @Property(bool, notify=layoutChanged)
    def hasDisplay(self):
        return self._offer("display")

    @Property(bool, notify=layoutChanged)
    def hasControls(self):
        return self._offer("buttons") or self._offer("knobs")

    @Property(bool, notify=layoutChanged)
    def hasArc(self):
        return self._offer("arc")

    @Property(bool, notify=optionsChanged)
    def showDisplay(self):
        return self.host.show["display"]

    @Property(bool, notify=optionsChanged)
    def showControls(self):
        return self.host.show["controls"]

    @Property(bool, notify=optionsChanged)
    def showArc(self):
        return self.host.show["arc"]

    @Property("QVariantList", notify=controlsChanged)
    def buttons(self):
        """The client's buttons: name, led (0-15, -1: none), modifier."""
        return self._buttons

    @Property("QVariantList", notify=controlsChanged)
    def knobs(self):
        """The client's knobs: name, steps (per turn, for the drawing)."""
        return self._knobs

    @Property(int, notify=partsChanged)
    def heldButtons(self):
        """Bit n while button n is held here (by a finger, the control socket or a post)."""
        with self.host.lock:  # the parts change under it (posts come from other threads)
            return self.host.parts.held_buttons()

    @Property(int, notify=partsChanged)
    def heldRingKeys(self):
        with self.host.lock:
            return self.host.parts.held_ring_keys()

    @Property("QVariantList", notify=partsChanged)
    def knobPositions(self):
        """The steps sent per knob (the drawing's angle)."""
        with self.host.lock:
            pos = dict(self.host.parts.knob_position)
        return [pos.get(i, 0) for i in range(len(self._knobs))]

    @Property("QVariantList", notify=partsChanged)
    def touchedParts(self):
        """The fingers on the parts: target ("button", "knob", "ring", "ring_key", "rest"), index."""
        with self.host.lock:
            return self.host.parts.touching()

    @Property(int, notify=arcChanged)
    def arcRevision(self):
        return self._arc_revision

    @Property(int, notify=arcChanged)
    def ringCount(self):
        return self.arc_data[0] if self.arc_data[0] else self.host.rings()

    @Property("QStringList", notify=labelsChanged)
    def ringNames(self):
        return self._ring_names

    @Property(int, notify=displayChanged)
    def displayRevision(self):
        """Bumped on a new frame or descriptor: SurfaceDisplay renders again."""
        return self._display_revision

    @Property(str, notify=displayChanged)
    def displayError(self):
        """Why the display isn't drawn ("norns_host not installed"), "" when it is."""
        return self._display_error

    @Property(bool, notify=displayChanged)
    def displayFrame(self):
        """A frame has come."""
        return self.host.display is not None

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
            node.setOwnsTexture(True)  # PySide doesn't own createTextureFromImage's texture: the node does
            node.setFiltering(QSGTexture.Nearest)
        node.setTexture(self.window().createTextureFromImage(image))  # deletes the previous one
        node.setRect(QRectF(0, 0, w, h))
        self._paints += 1
        return node

    def geometryChange(self, new, old):
        super().geometryChange(new, old)
        if new.size() != old.size():
            self.update()


def varibright(off: QColor, led: QColor, curve: float, level: int, intensity: int) -> QColor:
    """A LED's colour: off mixed towards led by (level / 15 * intensity / 15) ** curve (GridLevels'
    ramp)."""
    level = min(15, level)
    f = (level / 15 * intensity / 15) ** curve if level else 0.0
    return QColor.fromRgbF(off.redF() + (led.redF() - off.redF()) * f,
                           off.greenF() + (led.greenF() - off.greenF()) * f,
                           off.blueF() + (led.blueF() - off.blueF()) * f,
                           off.alphaF() + (led.alphaF() - off.alphaF()) * f)


class SurfaceDisplay(QQuickItem):
    """The client's display (a SurfaceBridge's): one texture, rendered again only when
    ``revision`` (bind surface.displayRevision) or the size changes: norns' display list at the
    item's device pixels (letterboxed 2:1 in black), GRAY8 / ARGB32 frames at their own pixels,
    scaled nearest and letterboxed. ``paints`` counts the redraws, ``renders`` the renders,
    ``lastRenderMs`` the last render's time (ms) and ``renderMs`` all of them (the cost per
    frame)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFlag(QQuickItem.ItemHasContents, True)
        self._surface = None
        self._revision = 0
        self._paints = 0
        self._renders = 0
        self._last_ms = 0.0
        self.render_ms: deque[float] = deque(maxlen=600)  # the last renders' times
        self._key = None
        self._image_size = (0, 0)

    def _get_surface(self):
        return self._surface

    def _set_surface(self, surface):
        self._surface = surface
        self._key = None
        self.update()

    surface = Property(QObject, _get_surface, _set_surface)

    def _get_revision(self):
        return self._revision

    def _set_revision(self, value):
        if value != self._revision:
            self._revision = value
            self.update()

    revision = Property(int, _get_revision, _set_revision)
    paints = Property(int, lambda self: self._paints)
    renders = Property(int, lambda self: self._renders)
    lastRenderMs = Property(float, lambda self: self._last_ms)

    def updatePaintNode(self, node, _data):
        s = self._surface
        w, h = self.width(), self.height()
        win = self.window()
        if s is None or w <= 0 or h <= 0 or win is None:
            return None
        dpr = win.effectiveDevicePixelRatio()
        pw, ph = max(1, math.ceil(w * dpr)), max(1, math.ceil(h * dpr))
        info = s.host.display_info
        pixels = info is not None and info.format in (shm.DISPLAY_GRAY8, shm.DISPLAY_ARGB32)
        key = (self._revision, None if pixels else (pw, ph))
        if node is None:
            self._key = None  # a new node needs a texture (a node returned None went with its own)
        if key != self._key:
            self._key = key
            t0 = time.perf_counter()
            image = s.render_display(pw, ph)
            if image is None:
                return None
            texture = win.createTextureFromImage(image)
            self._last_ms = (time.perf_counter() - t0) * 1000
            self.render_ms.append(self._last_ms)
            self._renders += 1
            if node is None:
                node = QSGSimpleTextureNode()
                node.setOwnsTexture(True)  # PySide doesn't own createTextureFromImage's texture: the node does
            node.setTexture(texture)  # deletes the previous one
            self._image_size = (image.width(), image.height())
        node.setFiltering(QSGTexture.Nearest)
        iw, ih = self._image_size
        if pixels and iw > 0 and ih > 0:
            f = min(w / iw, h / ih)
            node.setRect(QRectF((w - iw * f) / 2, (h - ih * f) / 2, iw * f, ih * f))
        else:
            node.setRect(QRectF(0, 0, w, h))
        self._paints += 1
        return node

    def geometryChange(self, new, old):
        super().geometryChange(new, old)
        if new.size() != old.size():
            self.update()


class RingLevels(QQuickPaintedItem):
    """An arc ring of a SurfaceBridge: its 64 LEDs (0 at the top, clockwise) as segments in the
    varibright colours, the dot where the knob points; painted again only when ``revision`` (bind
    surface.arcRevision) changed this ring's LEDs or dot, a colour or the size changes (``paints``
    counts). The segments are polygons built once per size and filled (stroking 64 arcs took
    2.3 ms a ring on the Duet's CPU, the polygons 0.6 ms). ``antialiased`` (default true):
    smoothed edges (false: the theme's simple look, a little cheaper)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._surface = None
        self._ring = 0
        self._revision = 0
        self._led = QColor("#fff1d6")
        self._off = QColor("#26272d")
        self._dot = QColor("#ff9a3c")
        self._curve = 0.8
        self._paints = 0
        self._antialiased = True
        self._segments: list[QPolygonF] = []
        self._segments_size = None
        self._painted = None  # this ring's (intensity, levels, dot) at the last paint
        self.setAntialiasing(True)

    def _prop(name, kind, convert=lambda v: v):  # noqa: N805 - a property factory
        def get(self):
            return getattr(self, name)

        def set_(self, value):
            value = convert(value)
            if value != getattr(self, name):
                setattr(self, name, value)
                self.update()
        return Property(kind, get, set_)

    surface = _prop("_surface", QObject)
    ring = _prop("_ring", int, int)

    def _ring_state(self):
        rings, intensity, level, dots = self._surface.arc_data
        base = self._ring * shm.RING_LEDS
        return intensity, bytes(level[base:base + shm.RING_LEDS]), dots[self._ring] if self._ring < len(dots) else -1.0

    def _get_revision(self):
        return self._revision

    def _set_revision(self, value):
        value = int(value)
        if value != self._revision:
            self._revision = value
            # another ring's change (one revision for the arc): nothing to paint
            if self._surface is None or self._ring_state() != self._painted:
                self.update()

    revision = Property(int, _get_revision, _set_revision)
    ledColor = _prop("_led", QColor, QColor)
    offColor = _prop("_off", QColor, QColor)
    dotColor = _prop("_dot", QColor, QColor)
    curve = _prop("_curve", float, float)
    paints = Property(int, lambda self: self._paints)

    def _get_antialiased(self):
        return self._antialiased

    def _set_antialiased(self, value):
        value = bool(value)
        if value != self._antialiased:
            self._antialiased = value
            self.setAntialiasing(value)
            self.update()

    antialiased = Property(bool, _get_antialiased, _set_antialiased)

    def paint(self, painter: QPainter):
        s = self._surface
        if s is None:
            return
        rings, intensity, level, dots = s.arc_data
        w, h = self.width(), self.height()
        d = min(w, h)
        if d <= 4:
            return
        thick = max(2.0, d * 0.11)
        radius = d / 2 - thick / 2 - 1
        if self._segments_size != (w, h):
            self._segments_size = (w, h)
            self._segments = ring_segments(w / 2, h / 2, radius - thick / 2, radius + thick / 2)
        painter.setRenderHint(QPainter.Antialiasing, self._antialiased)
        painter.setPen(_NO_PEN)
        ramp = [varibright(self._off, self._led, self._curve, v, intensity) for v in range(16)]
        base = self._ring * shm.RING_LEDS
        for i, segment in enumerate(self._segments):
            painter.setBrush(ramp[min(15, level[base + i])])
            painter.drawPolygon(segment)
        dot = dots[self._ring] if self._ring < len(dots) else -1.0
        if dot is not None and dot >= 0:
            a = math.radians(dot * 360 - 90)
            r = radius - thick * 1.3
            painter.setBrush(self._dot)
            painter.drawEllipse(QPointF(w / 2 + r * math.cos(a), h / 2 + r * math.sin(a)), thick * 0.35, thick * 0.35)
        self._painted = self._ring_state()
        self._paints += 1


def ring_segments(cx: float, cy: float, inner: float, outer: float) -> list[QPolygonF]:
    """An arc ring's 64 LED segments (0 at the top, clockwise), each 72 % of its step: quads
    between the inner and the outer radius (a segment's 4 degrees are straight enough)."""
    step = 2 * math.pi / shm.RING_LEDS
    half = step * 0.72 / 2
    out = []
    for i in range(shm.RING_LEDS):
        a0, a1 = i * step - half - math.pi / 2, i * step + half - math.pi / 2
        out.append(QPolygonF([QPointF(cx + r * math.cos(a), cy + r * math.sin(a))
                              for r, a in ((outer, a0), (outer, a1), (inner, a1), (inner, a0))]))
    return out


def register_types() -> None:
    """The QML types RemoteGrid.qml and RemoteSurface.qml need (``import EaseMpeSurface``:
    GridLevels, SurfaceDisplay, RingLevels). Call once before loading QML that shows the remote
    surface (EaseBridge does)."""
    from PySide6.QtQml import qmlRegisterType
    global _registered
    if not _registered:
        qmlRegisterType(GridLevels, "EaseMpeSurface", 1, 0, "GridLevels")
        qmlRegisterType(SurfaceDisplay, "EaseMpeSurface", 1, 0, "SurfaceDisplay")
        qmlRegisterType(RingLevels, "EaseMpeSurface", 1, 0, "RingLevels")
        _registered = True


_registered = False
