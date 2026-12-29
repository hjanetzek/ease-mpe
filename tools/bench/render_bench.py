# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The QML surfaces' frame times on the GPU (doc/QML_PERFORMANCE.md): the real items with the real bridge
(EaseBridge, Instrument; a fake norns client, tests/fake_norns.py, for the remote surface), played
by fingers that move every frame and strike again now and then, at 60 Hz.

Two ways to render:

  offscreen (default)  no window: QQuickRenderControl into an FBO through the OpenGL ES backend,
                       on a QOffscreenSurface of the platform's EGL (on a Wayland session:
                       QT_QPA_PLATFORM=wayland with WAYLAND_DISPLAY set; nothing is mapped). Per
                       frame: the events (the bridge's timers, the bindings: Python and JS), polish,
                       sync, render (the commands) and glFinish (the GPU's work waited for).
  --window             a fullscreen QQuickWindow on the screen at the compositor's size (the basic
                       render loop: everything on the GUI thread), rendering continuously (an
                       update requested at every swap), the fingers moving once per frame: the
                       sync, the render up to the swap (it waits for the display), and the
                       intervals between the swaps: "missed" counts those over 1.5 refreshes.

Scenes (each EaseView, as a host embeds it, in the mode): keygrid[:COLSxROWS], drums, handpan,
hands, thunder, remote (16x8 with labels and groups, the screen, K/E, 4 rings; the client
publishing the screen, LEDs and rings at 30 Hz), prim:NAME (one primitive 128 times,
recoloured every frame: see PRIMITIVES), which tell what an element costs on the GPU, and
qml:PATH: any QML file whose root is an Item (another application's screen), with --import for
its import paths and --driver FILE.py for its context (setup(engine, size): context properties,
models, a fake backend) and its changes per frame (step(frame), timed as "touches"); a root
property `frame` (int), if it has one, is set every frame.

  python3 tools/bench/render_bench.py keygrid:12x6 thunder remote --frames 300
  python3 tools/bench/render_bench.py keygrid --theme simple=false     # the rich look
  python3 tools/bench/render_bench.py prim:rect prim:rect-radius prim:rect-border
  python3 tools/bench/render_bench.py --create                        # EaseView's creation times
  python3 tools/bench/render_bench.py qml:my/Screen.qml --import my/qml --driver my_driver.py

--theme NAME=VALUE (repeatable) sets an EaseTheme property (a QML literal: 0, false, "#fff").
--json prints one JSON object per scene. QSG_INFO=1 shows the GPU (panfrost, not llvmpipe).
"""

import argparse
import json
import math
import os
import re
import shutil
import statistics
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import tests  # noqa: E402,F401 - temporary config and data directories: the user's stay untouched

from PySide6.QtCore import QEventLoop, QSize, QUrl, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QOffscreenSurface, QOpenGLContext, QSurfaceFormat  # noqa: E402
from PySide6.QtOpenGL import QOpenGLFramebufferObject  # noqa: E402
from PySide6.QtQml import QQmlComponent, QQmlEngine  # noqa: E402
from PySide6.QtQuick import (QQuickGraphicsDevice, QQuickRenderControl, QQuickRenderTarget,  # noqa: E402
                             QQuickWindow, QSGRendererInterface)

FRAME_S = 1 / 60
GL_RENDERER = 0x1F01

# The primitives: one element 128 times (16 x 8 over the scene), its colour changing every frame
PRIMITIVES = {
    "rect": "Rectangle { color: c }",
    "rect-radius": "Rectangle { color: c; radius: 10 }",
    "rect-border": "Rectangle { color: c; border.width: 2; border.color: 'white' }",
    "rect-radius-border": "Rectangle { color: c; radius: 10; border.width: 2; border.color: 'white' }",
    "rect-aa": "Rectangle { color: c; antialiasing: true; rotation: 0.01 }",
    "rect-radius-aa": "Rectangle { color: c; radius: 10; antialiasing: true }",
    "rect-radius-noaa": "Rectangle { color: c; radius: 10; antialiasing: false }",
    "rect-gradient": "Rectangle { gradient: Gradient { GradientStop { position: 0; color: c }"
                     " GradientStop { position: 1; color: 'black' } } }",
    "circle-border": "Rectangle { color: 'transparent'; radius: width / 2; border.width: 3; border.color: c }",
    "circle-border-noaa": "Rectangle { color: 'transparent'; radius: width / 2; border.width: 3; border.color: c;"
                          " antialiasing: false }",
    "circle-small": "Rectangle { color: 'transparent'; width: 30; height: 30; radius: 15; border.width: 3;"
                    " border.color: c }",
    "text": "Rectangle { color: c; Text { anchors.centerIn: parent; text: 'C#4'; color: 'white';"
            " font.pixelSize: 16 } }",
    "text-outline": "Rectangle { color: c; Text { anchors.centerIn: parent; text: 'C#4'; color: 'white';"
                    " font.pixelSize: 16; style: Text.Outline; styleColor: 'black' } }",
    "text-changing": "Rectangle { color: c; Text { anchors.centerIn: parent; text: 'v ' + Math.round(c.r * 127);"
                     " color: 'white'; font.pixelSize: 16 } }",
    "shape-geometry": "Shape { preferredRendererType: Shape.GeometryRenderer; ShapePath { fillColor: c;"
                      " strokeColor: 'white'; strokeWidth: 2; PathAngleArc { centerX: 35; centerY: 35;"
                      " radiusX: 30; radiusY: 30; sweepAngle: 360 } } }",
    "shape-curve": "Shape { preferredRendererType: Shape.CurveRenderer; ShapePath { fillColor: c;"
                   " strokeColor: 'white'; strokeWidth: 2; PathAngleArc { centerX: 35; centerY: 35;"
                   " radiusX: 30; radiusY: 30; sweepAngle: 360 } } }",
    "layer": "Rectangle { color: c; layer.enabled: true }",
    "clip": "Rectangle { color: c; clip: true; Rectangle { width: 10; height: 10 } }",
    "opacity": "Rectangle { color: 'steelblue'; opacity: c.r }",
}


def literal(value: str) -> str:
    """A --theme value as QML: numbers and booleans as they are, else a string."""
    if value in ("true", "false") or value.replace(".", "", 1).lstrip("-").isdigit() or value.startswith('"'):
        return value
    return json.dumps(value)


def theme_qml(theme: dict) -> str:
    return "EaseTheme { " + "; ".join(f"{k}: {literal(v)}" for k, v in theme.items()) + " }"


def stats(values: list[float]) -> dict:
    if not values:
        return {"median": 0.0, "p95": 0.0}
    s = sorted(values)
    return {"median": round(statistics.median(s), 2), "p95": round(s[min(len(s) - 1, int(0.95 * len(s)))], 2)}


class Fingers:
    """Fingers on a surface: n of them circling at their spots, each lifted and struck again every
    `period` frames (staggered), so cells/pads light and go out, the rings and the flashes run."""

    def __init__(self, spots, down, move, up, period=40):
        self.spots, self.down, self.move, self.up, self.period = spots, down, move, up, period
        self.held = [False] * len(spots)

    def step(self, frame: int) -> None:
        for i, (x, y) in enumerate(self.spots):
            phase = (frame + i * self.period // max(1, len(self.spots))) % self.period
            a = frame * 0.15 + i
            px, py = x + 0.02 * math.cos(a), y + 0.02 * math.sin(a)
            if phase == 0 and self.held[i]:
                self.up(100 + i, px, py)
                self.held[i] = False
            elif phase == 2 or (phase > 2 and not self.held[i]):
                self.down(100 + i, px, py)
                self.held[i] = True
            elif self.held[i]:
                self.move(100 + i, px, py)

    def release(self) -> None:
        for i, held in enumerate(self.held):
            if held:
                self.up(100 + i, *self.spots[i])
        self.held = [False] * len(self.spots)


class Scene:
    """A scene's QML, the bridge behind it and what plays it per frame."""

    def __init__(self, name: str, theme: dict, size: QSize, client=("screen", "leds", "rings"), settings=None,
                 driver=None):
        self.name, self.theme, self.size, self.client = name, theme, size, client
        self.bridge = self.instrument = self.norns = self.dir = None
        self.fingers = None
        self.client_frame = 0
        self.driver = driver
        self.qml_path = None
        kind, _, arg = name.partition(":")
        self.kind = kind
        if kind == "qml":  # any QML file whose root is an Item; the driver sets it up and plays it
            self.qml_path = os.path.abspath(arg)
            self.qml = ""
            return
        if kind == "prim":
            self.qml = self.primitive_qml(arg)
            return
        from ease_mpe.instrument import Instrument
        from ease_mpe.qt_bridge import EaseBridge
        from ease_mpe.settings import Settings
        settings = Settings().updated(**(settings or {}))
        if kind == "keygrid":
            cols, rows = (int(v) for v in (arg or "12x6").split("x"))
            settings = settings.updated(surface="keygrid", columns=cols, rows=rows)
        elif kind in ("drums", "handpan", "hands", "thunder"):
            settings = settings.updated(surface=kind)
        elif kind == "remote":
            settings = settings.updated(surface="grid")
            self.start_norns()
        elif kind == "view":  # --create
            settings = settings.updated(surface=arg or "keygrid")
            if arg == "grid":
                self.start_norns()
        else:
            raise SystemExit(f"unknown scene {name}")
        self.instrument = Instrument(lambda data: None, settings)
        self.bridge = EaseBridge(self.instrument)
        # as a host embeds it: EaseView in the mode (the bridge's surface setting)
        self.qml = f"EaseView {{ anchors.fill: parent; engine: ease; theme: {theme_qml(theme)} }}"
        self.qml = "import QtQuick\nimport EaseMpe\nItem { " + self.qml + " }"

    def primitive_qml(self, prim: str) -> str:
        if prim not in PRIMITIVES:
            raise SystemExit(f"unknown primitive {prim}: {', '.join(PRIMITIVES)}")
        w, h = self.size.width() / 16, self.size.height() / 8
        element = PRIMITIVES[prim]
        if "height:" not in element:  # sized: as it says, else filling its slot
            element = element.replace("{", "{ anchors.fill: parent; ", 1)
        return ("import QtQuick\nimport QtQuick.Shapes\nItem { id: root; property int frame: 0\n"
                " Rectangle { anchors.fill: parent; color: '#121316' }\n"
                " Repeater { model: 128; delegate: Item { required property int index\n"
                f"  x: (index % 16) * {w} + 4; y: Math.floor(index / 16) * {h} + 4; width: {w - 8}; height: {h - 8}\n"
                "  readonly property color c: Qt.hsla(((index + root.frame) % 128) / 128, 0.6, 0.45, 1)\n"
                f"  {element} }} }}\n}}")

    def start_norns(self):
        from ease_mpe import surface_shm as shm
        from tests.fake_norns import FakeNorns
        self.dir = tempfile.mkdtemp(prefix="ease-bench-")
        os.environ["EASEMPE_SURFACE_DIR"] = self.dir
        self.norns = FakeNorns(self.dir)
        c = self.norns.c
        names = ["kick", "snare", "hat", "clap", "tom", "rim", "ride", "crash"]
        c.set_labels(16, 8, {(x, y): f"{names[x % 8]}{y}" for x in range(16) for y in range(8) if (x + y) % 3},
                     title="bench", groups=[(0, 0, 7, 3, "drums"), (8, 0, 15, 3, "synth", shm.GROUP_REGION),
                                            (0, 4, 15, 7, "notes")],
                     rings=["rate", "cut", "res", "mix"])
        self.norns.ready()

    def attach(self, engine):
        if self.bridge is not None:
            engine.rootContext().setContextProperty("ease", self.bridge)
        if self.driver is not None and hasattr(self.driver, "setup"):
            self.driver.setup(engine, self.size)

    def ready(self) -> bool:
        if self.kind != "remote":
            return True
        self.client_tick(0)
        return self.bridge.grid.status == "ready"

    def start_play(self):
        if self.kind in ("prim", "view", "qml"):
            return
        if self.kind == "remote":
            g = self.bridge.grid
            spots = [(0.2, 0.3), (0.55, 0.6), (0.8, 0.45)]
            self.fingers = Fingers(spots, g.touchDown, g.touchMove, g.touchUp)
            return
        b = self.bridge
        if self.kind == "keygrid":
            spots = [(0.2, 0.3), (0.45, 0.6), (0.7, 0.4)]
        else:  # on the pads' centres
            pads = [p for p in b.pads if p.get("action", "note") == "note"] or b.pads
            picks = [pads[i * len(pads) // 3] for i in range(3)] if pads else []
            w = self.size.width() / self.size.height()
            spots = [(p["cx"] / w, p["cy"]) for p in picks] if picks and "cx" in picks[0] else \
                [(0.3, 0.5), (0.5, 0.5), (0.7, 0.5)]
        self.fingers = Fingers(spots, b.touchDown, b.touchMove, b.touchUp)

    def client_tick(self, frame: int):
        """The client at 30 Hz: the screen, the LEDs (a moving bar, varibright), the rings."""
        if self.norns is None:
            return
        c = self.norns.c
        c.heartbeat()
        if frame % 2:
            return
        n = self.client_frame = self.client_frame + 1
        if "leds" in self.client:
            c.set_grid([[(x + y + n) % 16 if (x + n) % 16 < 4 or y == n % 8 else 2 for x in range(16)]
                        for y in range(8)], 16, 8)
        if "rings" in self.client:
            c.set_arc([[(i + n * (r + 1)) % 16 for i in range(64)] for r in range(4)],
                      dot=[((n * (r + 1)) % 64) / 64 for r in range(4)])
        if "screen" in self.client:
            self.norns.publish(n)

    def step(self, frame: int):
        if self.fingers is not None:
            self.fingers.step(frame)
        if self.driver is not None and hasattr(self.driver, "step"):
            self.driver.step(frame)

    def stop(self):
        if self.driver is not None and hasattr(self.driver, "stop"):
            self.driver.stop()
        if self.fingers is not None:
            self.fingers.release()
        if self.bridge is not None:
            self.bridge.detach()
        if self.norns is not None:
            self.norns.remove()
        if self.dir:
            shutil.rmtree(self.dir, ignore_errors=True)


class Offscreen:
    """QQuickRenderControl into an FBO on the platform's OpenGL ES context: no window."""

    def __init__(self, size: QSize):
        self.size = size
        self.ctx = QOpenGLContext()
        self.ctx.setFormat(QSurfaceFormat.defaultFormat())
        if not self.ctx.create():
            raise SystemExit("no OpenGL context")
        self.surface = QOffscreenSurface()
        self.surface.setFormat(self.ctx.format())
        self.surface.create()
        self.ctx.makeCurrent(self.surface)
        self.gl = self.ctx.functions()
        self.renderer = self.gl.glGetString(GL_RENDERER)
        self.fbo = QOpenGLFramebufferObject(size)
        self.control = QQuickRenderControl()
        self.window = QQuickWindow(self.control)
        self.window.setGraphicsDevice(QQuickGraphicsDevice.fromOpenGLContext(self.ctx))
        if not self.control.initialize():
            raise SystemExit("QQuickRenderControl.initialize failed")
        self.window.setRenderTarget(QQuickRenderTarget.fromOpenGLTexture(self.fbo.texture(), size))
        self.window.resize(size)
        self.window.contentItem().setSize(size)

    def show(self, item):
        item.setParentItem(self.window.contentItem())
        item.setSize(self.size)

    def grab(self):
        self.ctx.makeCurrent(self.surface)
        return self.fbo.toImage()

    def frame(self) -> dict:
        """One frame's parts in ms."""
        t0 = time.perf_counter()
        self.control.polishItems()
        t1 = time.perf_counter()
        self.control.beginFrame()
        self.control.sync()
        t2 = time.perf_counter()
        self.control.render()
        self.control.endFrame()
        t3 = time.perf_counter()
        self.gl.glFinish()
        t4 = time.perf_counter()
        return {"polish": (t1 - t0) * 1e3, "sync": (t2 - t1) * 1e3, "render": (t3 - t2) * 1e3,
                "gpu": (t4 - t3) * 1e3}


class OnScreen:
    """A fullscreen window (the basic render loop: the GUI thread renders, in the event loop's
    pass); per frame the sync and the rest up to the swap (the render, the GPU's submission, the
    swap: it waits for the display), and the swaps' intervals."""

    def __init__(self, size: QSize):
        self.size = size
        self.window = QQuickWindow()
        self.window.setColor(Qt.black)
        self.window.resize(size)
        self.parts = {}
        self.swaps = []
        self.renderer = ""
        self.window.beforeSynchronizing.connect(lambda: self.mark("sync0"), Qt.DirectConnection)
        self.window.afterSynchronizing.connect(lambda: self.mark("sync1"), Qt.DirectConnection)
        self.window.afterRendering.connect(self.rendered, Qt.DirectConnection)
        self.window.frameSwapped.connect(self.swapped, Qt.DirectConnection)
        self.window.showFullScreen()

    def mark(self, what):
        self.parts[what] = time.perf_counter()

    def rendered(self):
        if not self.renderer:
            ctx = QOpenGLContext.currentContext()
            self.renderer = ctx.functions().glGetString(GL_RENDERER) if ctx is not None else "?"

    def swapped(self):
        self.mark("swap1")
        self.swaps.append(self.parts["swap1"])

    def show(self, item):
        item.setParentItem(self.window.contentItem())
        item.setSize(QSize(self.window.width(), self.window.height()))
        self.window.contentItem().widthChanged.connect(lambda: item.setWidth(self.window.width()))
        self.window.contentItem().heightChanged.connect(lambda: item.setHeight(self.window.height()))

    def grab(self):
        return self.window.grabWindow()

    def frame(self) -> dict | None:
        """Takes what the render loop did since the last call (None: no frame)."""
        p, self.parts = self.parts, {}
        if "swap1" not in p or "sync0" not in p or "sync1" not in p:
            return None
        return {"sync": (p["sync1"] - p["sync0"]) * 1e3, "swap": (p["swap1"] - p["sync1"]) * 1e3}


IMPORTS: list[str] = []  # --import


def make_engine(scene: Scene):
    from ease_mpe import qml_import_path
    engine = QQmlEngine()
    engine.addImportPath(qml_import_path())
    for path in IMPORTS:
        engine.addImportPath(path)
    scene.attach(engine)
    return engine


def create(engine, scene: Scene):
    comp = QQmlComponent(engine)
    if scene.qml_path:
        comp.loadUrl(QUrl.fromLocalFile(scene.qml_path))
    else:
        comp.setData(scene.qml.encode(), QUrl.fromLocalFile(os.path.join(ROOT, "bench.qml")))
    item = comp.create()
    if item is None:
        raise SystemExit("\n".join(e.toString() for e in comp.errors()))
    return comp, item


def run_scene(app, target, name: str, theme: dict, frames: int, warmup: int, grab: str = "",
              client=("screen", "leds", "rings"), settings=None, driver=None) -> dict:
    scene = Scene(name, theme, target.size, client, settings, driver)
    engine = make_engine(scene)
    deadline = time.monotonic() + 5
    while not scene.ready() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    t0 = time.perf_counter()
    comp, item = create(engine, scene)
    created = (time.perf_counter() - t0) * 1e3
    target.show(item)
    has_frame = item.metaObject().indexOfProperty("frame") >= 0  # the root's own animation driver
    for _ in range(10):  # settled (the pads' layout follows the surface's size) before playing
        app.processEvents()
        target.frame()
        time.sleep(FRAME_S)
    scene.start_play()
    rows = []
    swaps0 = 0

    def grab_frame():
        if grab:
            label = re.sub(r"[^\w.=-]+", "-", name + "".join(f"-{k}={v}" for k, v in theme.items()))
            target.grab().save(os.path.join(grab, label.strip("-") + ".png"))

    if isinstance(target, OnScreen):
        # rendering continuously (an update requested at every swap, as while something animates):
        # a frame is missed when the GUI thread's work (the touches, the bridge's tick, the
        # bindings, the sync, the render) doesn't fit between two of the display's refreshes
        target.window.frameSwapped.connect(target.window.update, Qt.QueuedConnection)
        target.window.update()
        frame = 0
        touches = 0.0
        seen = len(target.swaps)
        while frame < warmup + frames:
            app.processEvents(QEventLoop.AllEvents | QEventLoop.WaitForMoreEvents, 50)
            if len(target.swaps) == seen:
                target.window.update()  # (a frame without changes may not swap: ask again)
                continue
            seen = len(target.swaps)
            parts = target.frame()
            if frame == warmup:
                swaps0 = len(target.swaps)
            if parts is not None and frame >= warmup:
                rows.append(dict(parts, touches=touches, total=sum(parts.values()) + touches))
            if frame == warmup + frames // 2:
                grab_frame()
            scene.client_tick(frame)
            if has_frame:
                item.setProperty("frame", frame)
            t1 = time.perf_counter()
            scene.step(frame)
            touches = (time.perf_counter() - t1) * 1e3
            frame += 1
        target.window.frameSwapped.disconnect(target.window.update)
    else:
        next_frame = time.perf_counter()
        for frame in range(warmup + frames):
            # 60 Hz: the bridge's 16 ms timers fire as they would in the app
            now = time.perf_counter()
            if next_frame > now:
                time.sleep(next_frame - now)
            next_frame = max(next_frame + FRAME_S, time.perf_counter() - FRAME_S)
            if has_frame:
                item.setProperty("frame", frame)
            scene.client_tick(frame)  # another process in a real setup: not timed
            t1 = time.perf_counter()
            scene.step(frame)  # the touches into the bridge (the Python path: the instrument)
            t2 = time.perf_counter()
            app.processEvents()  # the bridge's tick, the bindings
            t3 = time.perf_counter()
            parts = target.frame()
            if frame < warmup:
                continue
            parts["touches"] = (t2 - t1) * 1e3
            parts["events"] = (t3 - t2) * 1e3
            parts["total"] = sum(parts.values())
            rows.append(parts)
            if frame == warmup + frames // 2:
                grab_frame()
    result = {"scene": name, "theme": dict(theme, **(settings or {})), "created_ms": round(created, 1), "frames": len(rows)}
    for key in ("touches", "events", "polish", "sync", "render", "gpu", "swap", "total"):
        if rows and key in rows[0]:
            result[key] = stats([r[key] for r in rows])
    if isinstance(target, OnScreen):
        gaps = [(b - a) * 1e3 for a, b in zip(target.swaps[swaps0:], target.swaps[swaps0 + 1:])]
        result["swap_interval"] = stats(gaps)
        result["missed"] = sum(1 for g in gaps if g > 1.5 * FRAME_S * 1e3)
    scene.stop()
    item.setParentItem(None)
    item.deleteLater()
    app.processEvents()
    del comp
    engine.deleteLater()
    app.processEvents()
    return result


def run_create(app, target, theme: dict, repeat: int) -> list[dict]:
    """EaseView's creation per mode: the component's create() and the first frame (ms)."""
    out = []
    for mode in ("keygrid", "drums", "handpan", "hands", "thunder", "grid"):
        created, first = [], []
        for _ in range(repeat):
            scene = Scene("view:" + mode, theme, target.size)
            engine = make_engine(scene)
            t0 = time.perf_counter()
            comp, item = create(engine, scene)
            t1 = time.perf_counter()
            target.show(item)
            app.processEvents()
            target.frame()
            t2 = time.perf_counter()
            created.append((t1 - t0) * 1e3)
            first.append((t2 - t1) * 1e3)
            scene.stop()
            item.setParentItem(None)
            item.deleteLater()
            engine.deleteLater()
            app.processEvents()
        out.append({"scene": "create:" + mode, "theme": theme, "create": stats(created), "first_frame": stats(first)})
    return out


def show(result: dict, as_json: bool):
    if as_json:
        print(json.dumps(result), flush=True)
        return
    theme = " ".join(f"{k}={v}" for k, v in result["theme"].items())
    if "create" in result:
        print(f"{result['scene']:24s} {theme:24s} create {result['create']['median']:7.1f} ms   "
              f"first frame {result['first_frame']['median']:7.1f} ms", flush=True)
        return
    parts = "  ".join(f"{k} {result[k]['median']:5.2f}/{result[k]['p95']:5.2f}"
                      for k in ("touches", "events", "polish", "sync", "render", "gpu", "swap") if k in result)
    extra = f"  swap {result['swap_interval']['median']:5.1f}/{result['swap_interval']['p95']:5.1f} " \
            f"missed {result['missed']}" if "swap_interval" in result else ""
    print(f"{result['scene']:20s} {theme:24s} total {result['total']['median']:6.2f}/{result['total']['p95']:6.2f} ms"
          f"  ({parts}){extra}", flush=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("scenes", nargs="*", default=["keygrid:8x4", "keygrid:12x6", "drums", "handpan", "hands",
                                                  "thunder", "remote"])
    p.add_argument("--theme", action="append", default=[], metavar="NAME=VALUE")
    p.add_argument("--import", dest="imports", action="append", default=[], metavar="DIR",
                   help="a QML import path (for qml:PATH scenes)")
    p.add_argument("--driver", default="", metavar="FILE.py",
                   help="a Python file with setup(engine, size), step(frame), stop() (all optional): "
                        "sets up a qml:PATH scene's context and changes it every frame")
    p.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                   help="an instrument setting (a JSON value: touch_rings=false)")
    p.add_argument("--frames", type=int, default=300)
    p.add_argument("--warmup", type=int, default=30)
    p.add_argument("--size", default="1280x800")
    p.add_argument("--window", action="store_true", help="a fullscreen window on the screen")
    p.add_argument("--create", action="store_true", help="EaseView's creation times per mode")
    p.add_argument("--repeat", type=int, default=5)
    p.add_argument("--json", action="store_true")
    p.add_argument("--client", default="screen,leds,rings",
                   help="what the remote's client publishes at 30 Hz (screen, leds, rings; none)")
    p.add_argument("--grab", default="", metavar="DIR", help="save a frame of each scene as PNG")
    args = p.parse_args(argv)
    theme = dict(t.split("=", 1) for t in args.theme)
    settings = {k: json.loads(v) for k, v in (t.split("=", 1) for t in args.set)}
    IMPORTS.extend(os.path.abspath(p) for p in args.imports)
    driver = None
    if args.driver:
        import importlib.util
        spec = importlib.util.spec_from_file_location("bench_driver", args.driver)
        driver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(driver)
    w, h = (int(v) for v in args.size.split("x"))
    QQuickWindow.setGraphicsApi(QSGRendererInterface.OpenGL)
    if args.window:
        os.environ.setdefault("QSG_RENDER_LOOP", "basic")
    app = QGuiApplication(sys.argv[:1])
    target = OnScreen(QSize(w, h)) if args.window else Offscreen(QSize(w, h))
    if args.window:  # the compositor's size
        deadline = time.monotonic() + 3
        while not target.window.isExposed() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        target.size = QSize(target.window.width(), target.window.height())
    if not args.json:
        print(f"# {app.platformName()} {target.size.width()}x{target.size.height()}"
              f" {'window' if args.window else 'offscreen'}; ms median/p95", flush=True)
    if args.create:
        for result in run_create(app, target, theme, args.repeat):
            show(result, args.json)
    else:
        for name in args.scenes:
            show(run_scene(app, target, name, theme, args.frames, args.warmup, args.grab,
                                  tuple(args.client.split(",")), settings, driver), args.json)
    if not args.json:
        print(f"# renderer: {target.renderer}", flush=True)
    sys.stdout.flush()
    # Qt's teardown of a render control's context from Python can crash: leave without it (and
    # without atexit: the temporary config and data directories tests/__init__.py made go here)
    tests = sys.modules.get("tests")
    for path in (getattr(tests, "_CONFIG", None), getattr(tests, "_DATA", None)):
        if path:
            shutil.rmtree(path, ignore_errors=True)
    os._exit(0)


if __name__ == "__main__":
    main()
