# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The combined view in the window, offscreen, with a fake norns (tests/fake_norns.py): the parts
it offers shown where the layout puts them, without QML errors; the display rendered only on a
new frame or a resize (norns' display list through norns_host.display, skipped without it; a
GRAY8 frame always), "norns_host not installed" without it; the buttons by the mouse and by two
fingers (K1 held with K2), a knob and a ring turned by a drag, a ring's key; the client starting:
the screen dimmed and the controls greyed, the events still sent; the bar's switches; a
screenshot."""

import importlib.util
import math
import os
import shutil
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")

try:
    from PySide6.QtCore import QPoint, Qt, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QColor, QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtTest import QTest
    from PySide6 import QtQuick  # noqa: F401
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False

from ease_mpe import qml_import_path
from ease_mpe import surface_shm as shm
from ease_mpe.instrument import Instrument
from ease_mpe.settings import Settings

from tests.fake_norns import FEATURES, FakeNorns, fonts_dir

HAVE_NORNS_HOST = importlib.util.find_spec("norns_host") is not None


@unittest.skipUnless(HAVE_QT, "PySide6 missing")
class SurfaceViewCase(unittest.TestCase):
    features = FEATURES
    size = (1280, 800)
    arrangement = "top"

    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        from ease_mpe.qt_bridge import EaseBridge
        self.dir = tempfile.mkdtemp(prefix="ease-surface-gui-")
        self._env = os.environ.get("EASEMPE_SURFACE_DIR")
        os.environ["EASEMPE_SURFACE_DIR"] = self.dir
        self.messages = []
        self._previous = qInstallMessageHandler(lambda mode, context, text: self.messages.append(text))
        self.norns = FakeNorns(self.dir, features=self.features)
        self.c = self.norns.c
        self.c.set_arc([[i % 16 for i in range(64)]] * 4, dot=[0.0, 0.25, 0.5, 0.75])
        self.sent: list[bytes] = []
        self.instrument = Instrument(self.sent.append, Settings().updated(surface="grid"))
        self.bridge = EaseBridge(self.instrument)
        self.engine = QQmlApplicationEngine()
        self.engine.addImportPath(qml_import_path())
        self.engine.rootContext().setContextProperty("ease", self.bridge)
        self.engine.load(QUrl.fromLocalFile(os.path.join(qml_import_path(), "Main.qml")))
        self.assertTrue(self.engine.rootObjects(), "the QML did not load")
        self.window = self.engine.rootObjects()[0]
        self.window.setWidth(self.size[0])
        self.window.setHeight(self.size[1])
        QTest.qWaitForWindowExposed(self.window)
        self.grid = self.bridge.grid
        self.wait_for(lambda: self.grid.status == "ready" and self.grid.layout.get("arrangement") == self.arrangement)
        self.view = self.window.findChild(QtQuick.QQuickItem, "remoteSurface")
        self.display = self.window.findChild(QtQuick.QQuickItem, "surfaceDisplay")
        QTest.qWait(30)
        self.c.pop_all()

    def tearDown(self):
        self.window.close()
        self.engine.deleteLater()
        self.bridge.detach()
        QTest.qWait(10)
        qInstallMessageHandler(self._previous)
        self.norns.remove()
        if self._env is None:
            os.environ.pop("EASEMPE_SURFACE_DIR", None)
        else:
            os.environ["EASEMPE_SURFACE_DIR"] = self._env
        shutil.rmtree(self.dir, ignore_errors=True)

    def wait_for(self, cond, ms=2000):
        deadline = time.monotonic() + ms / 1000
        while not cond() and time.monotonic() < deadline:
            QTest.qWait(10)
            if self.c.s is not None:
                self.c.heartbeat()
        self.assertTrue(cond())

    def item(self, name, root=None):
        """An item by its objectName in the visual tree (a Repeater's delegates aren't QObject
        children: findChild doesn't see them)."""
        for child in (root or self.window.contentItem()).childItems():
            if child.objectName() == name:
                return child
            found = self.item(name, child)
            if found is not None:
                return found
        return None

    def point(self, x, y) -> QPoint:
        """A point of the view (layout coordinates) in the window."""
        p = self.view.mapToScene(self.view.boundingRect().topLeft())
        return QPoint(round(p.x() + x), round(p.y() + y))

    def circle_point(self, c, turns, radius=0.8) -> QPoint:
        a = turns * 2 * math.pi - math.pi / 2
        return self.point(c["cx"] + radius * c["r"] * math.cos(a), c["cy"] + radius * c["r"] * math.sin(a))

    def events(self):
        return [(e.kind, e.x, e.value, e.flags) for e in self.c.pop_all()]

    def qml_errors(self):
        return [m for m in self.messages if "qml" in m.lower() or "error" in m.lower() or "warning" in m.lower()]


class SurfaceViewTest(SurfaceViewCase):
    def test_parts_shown(self):
        lay = self.grid.layout
        self.assertEqual(lay["arrangement"], "top")
        for name, rect in [("surfaceScreen", lay["screen"]), ("remoteGrid", lay["grid"])] + \
                [(f"surfaceButton{i}", b) for i, b in enumerate(lay["buttons"])] + \
                [(f"surfaceKnob{i}", k) for i, k in enumerate(lay["knobs"])] + \
                [(f"surfaceRing{i}", r) for i, r in enumerate(lay["rings"])]:
            item = self.item(name)
            self.assertIsNotNone(item, name)
            self.assertTrue(item.isVisible(), name)
            self.assertAlmostEqual(item.x(), rect["x"], delta=0.5, msg=name)
            self.assertAlmostEqual(item.y(), rect["y"], delta=0.5, msg=name)
        self.assertEqual((len(lay["buttons"]), len(lay["knobs"]), len(lay["rings"])), (3, 3, 4))
        # the key area is the layout's (the native transform's grid rect)
        keys = self.item("keyArea")
        p = keys.mapToItem(self.view, 0, 0)
        self.assertEqual((p.x(), p.y(), keys.width(), keys.height()),
                         (lay["key"]["x"], lay["key"]["y"], lay["key"]["width"], lay["key"]["height"]))
        self.assertEqual(self.c.host_flags & shm.DISPLAY_VISIBLE, shm.DISPLAY_VISIBLE)
        self.assertEqual(self.c.host_flags & (shm.BUTTONS_VISIBLE | shm.KNOBS_VISIBLE | shm.ARC_VISIBLE),
                         shm.BUTTONS_VISIBLE | shm.KNOBS_VISIBLE | shm.ARC_VISIBLE)
        texts = {self.item(f"surfaceButton{i}").childItems()[-1].property("text") for i in range(3)}
        self.assertEqual(texts, {"K1", "K2", "K3"})
        self.assertGreater(self.item("ringLevels0").property("paints"), 0)
        self.assertEqual(self.qml_errors(), [])

    def test_bar_switches(self):
        for name in ("gridScreenBox", "gridControlsBox", "gridArcBox"):
            self.assertTrue(self.item(name).isVisible(), name)
        self.assertTrue(self.bridge.set("grid_controls", False))
        self.wait_for(lambda: not self.grid.layout["knobs"])
        self.assertFalse(self.item("surfaceKnob0") is not None and self.item("surfaceKnob0").isVisible())
        self.assertEqual(self.c.host_flags & (shm.BUTTONS_VISIBLE | shm.KNOBS_VISIBLE), 0)
        self.assertTrue(self.bridge.set("grid_screen", False))
        self.wait_for(lambda: self.grid.layout["screen"] is None)
        self.assertFalse(self.item("surfaceScreen").isVisible())
        self.assertTrue(self.bridge.set("grid_arc", False))
        self.wait_for(lambda: self.grid.layout["arrangement"] == "grid")
        visible = shm.ARC_VISIBLE | shm.BUTTONS_VISIBLE | shm.KNOBS_VISIBLE | shm.DISPLAY_VISIBLE
        self.assertEqual(self.c.host_flags & visible, 0)  # still plugged, none shown
        self.assertEqual(self.instrument.settings.grid_arc, False)
        self.assertEqual(self.qml_errors(), [])

    def test_mouse_button_and_starting(self):
        lay = self.grid.layout
        k2 = lay["buttons"][1]
        k2_item = self.item("surfaceButton1")
        self.assertTrue(self.grid.starting)
        self.assertAlmostEqual(k2_item.opacity(), 0.4, places=3)  # greyed while starting
        self.assertAlmostEqual(self.display.opacity(), 0.45, places=3)  # the screen dimmed
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.point(k2["cx"], k2["cy"]))
        QTest.qWait(30)
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.point(k2["cx"], k2["cy"]))
        QTest.qWait(30)
        self.assertEqual(self.events(), [(shm.EV_BUTTON, 1, 1, 0), (shm.EV_BUTTON, 1, 0, 0)])  # sent anyway
        self.norns.ready()
        self.wait_for(lambda: not self.grid.starting)
        QTest.qWait(30)
        self.assertEqual(k2_item.opacity(), 1)
        self.assertEqual(self.display.opacity(), 1)
        self.assertEqual(self.sent, [])  # no MIDI
        self.assertEqual(self.qml_errors(), [])

    def test_two_fingers_k1_k2(self):
        lay = self.grid.layout
        k1, k2 = lay["buttons"][0], lay["buttons"][1]
        p1, p2 = self.point(k1["cx"], k1["cy"]), self.point(k2["cx"], k2["cy"])
        device = QTest.createTouchDevice()
        QTest.touchEvent(self.window, device).press(0, p1).commit()
        QTest.qWait(20)
        QTest.touchEvent(self.window, device).stationary(0).press(1, p2).commit()
        QTest.qWait(30)
        self.assertEqual(self.grid.heldButtons, 0b11)
        self.assertEqual(self.c.read_buttons_held()[1], 0b11)
        QTest.touchEvent(self.window, device).stationary(0).release(1, p2).commit()
        QTest.qWait(20)
        QTest.touchEvent(self.window, device).release(0, p1).commit()
        QTest.qWait(30)
        self.assertEqual([(k, x, v) for k, x, v, f in self.events()],
                         [(shm.EV_BUTTON, 0, 1), (shm.EV_BUTTON, 1, 1), (shm.EV_BUTTON, 1, 0), (shm.EV_BUTTON, 0, 0)])
        self.assertEqual(self.grid.heldButtons, 0)

    def test_knob_and_ring_drags(self):
        self.norns.ready()
        lay = self.grid.layout
        e2 = lay["knobs"][1]
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.circle_point(e2, 0))
        for i in range(1, 25):
            QTest.mouseMove(self.window, self.circle_point(e2, 0.5 * i / 24))
            QTest.qWait(5)
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.circle_point(e2, 0.5))
        QTest.qWait(30)
        evs = self.events()
        self.assertTrue(evs and all(k == shm.EV_KNOB and x == 1 for k, x, v, f in evs), evs)
        self.assertAlmostEqual(sum(v for k, x, v, f in evs), 12, delta=1)  # half a turn of 24
        self.wait_for(lambda: self.grid.knobPositions[1] != 0)
        ring = lay["rings"][2]
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.circle_point(ring, 0))
        for i in range(1, 17):
            QTest.mouseMove(self.window, self.circle_point(ring, -0.25 * i / 16))
            QTest.qWait(5)
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.circle_point(ring, -0.25))
        QTest.qWait(30)
        evs = self.events()
        self.assertTrue(all(k == shm.EV_ENC and x == 2 for k, x, v, f in evs), evs)
        self.assertAlmostEqual(sum(v for k, x, v, f in evs), -256, delta=12)
        # the ring's key: a tap in its centre
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, self.point(ring["cx"], ring["cy"]))
        QTest.qWait(30)
        self.assertEqual(self.events(), [(shm.EV_ENC_KEY, 2, 1, 0), (shm.EV_ENC_KEY, 2, 0, 0)])
        self.assertEqual(self.qml_errors(), [])

    def test_grid_keys_still(self):
        g = self.grid.layout["grid"]
        k = g["width"] / 16
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, self.point(g["x"] + 2.5 * k, g["y"] + 1.5 * k))
        QTest.qWait(30)
        self.assertEqual([(kind, x, v) for kind, x, v, f in self.events()], [(shm.EV_KEY, 2, 1), (shm.EV_KEY, 2, 0)])

    def test_ring_redrawn_only_on_change(self):
        ring = self.item("ringLevels1")
        self.wait_for(lambda: ring.property("paints") > 0)
        QTest.qWait(50)
        paints = ring.property("paints")
        QTest.qWait(150)
        self.assertEqual(ring.property("paints"), paints)
        self.c.set_arc([[15 - i % 16 for i in range(64)]] * 4, dot=[0.5] * 4)
        self.wait_for(lambda: ring.property("paints") > paints)
        QTest.qWait(80)
        self.assertEqual(ring.property("paints"), paints + 1)


class DisplayTest(SurfaceViewCase):
    @unittest.skipUnless(HAVE_NORNS_HOST, "norns_host not on the path (norns-ease's linux/python): an optional import")
    def test_rendered_only_on_a_new_frame(self):
        self.assertEqual(self.display.property("renders"), 0)
        self.assertTrue(self.item("surfaceDisplayText").isVisible())  # "no screen yet"
        self.norns.publish(1)
        self.wait_for(lambda: self.display.property("renders") == 1)
        QTest.qWait(200)  # no new frame: no render, no redraw
        renders, paints = self.display.property("renders"), self.display.property("paints")
        self.assertEqual(renders, 1)
        self.assertFalse(self.item("surfaceDisplayText").isVisible())
        self.assertEqual(self.grid.displayError, "")
        for n in range(2, 6):
            self.norns.publish(n)
            self.wait_for(lambda n=n: self.display.property("renders") == n)
        self.assertLessEqual(self.display.property("paints") - paints, 4 + 1)
        self.window.setWidth(1000)  # a resize renders again (at the new size)
        self.wait_for(lambda: self.display.property("renders") == 6)
        self.assertGreater(self.display.property("lastRenderMs"), 0)
        image = self.window.grabWindow()
        s = self.grid.layout["screen"]
        p = self.point(s["x"] + s["width"] * 0.06, s["y"] + s["height"] * 0.1)
        self.assertGreater(max(image.pixelColor(p.x() + dx, p.y()).lightness() for dx in range(6)), 0)
        self.assertEqual(self.qml_errors(), [])

    def test_without_norns_host(self):
        saved = {k: v for k, v in sys.modules.items() if k == "norns_host" or k.startswith("norns_host.")}
        sys.modules["norns_host"] = None  # import fails
        try:
            self.norns.publish(1)
            self.wait_for(lambda: self.grid.displayError == "norns_host not installed")
            text = self.item("surfaceDisplayText")
            self.assertTrue(text.isVisible())
            self.assertEqual(text.property("text"), "norns_host not installed")
            self.assertEqual(self.display.property("renders"), 0)
        finally:
            del sys.modules["norns_host"]
            sys.modules.update(saved)

    def test_gray8_frames(self):
        self.c.set_display(shm.DISPLAY_GRAY8, 128, 64)
        self.c.publish_display(bytes((x * 2) & 0xFF for y in range(64) for x in range(128)))
        self.wait_for(lambda: self.display.property("renders") == 1)
        self.assertEqual(self.grid.displayError, "")
        self.window.setWidth(1100)  # pixels are scaled by the texture: no render on a resize
        QTest.qWait(150)
        self.assertEqual(self.display.property("renders"), 1)
        image = self.window.grabWindow()
        s = self.grid.layout["screen"]
        right = self.point(s["x"] + s["width"] * 0.95, s["y"] + s["height"] / 2)
        left = self.point(s["x"] + s["width"] * 0.05, s["y"] + s["height"] / 2)
        self.assertGreater(image.pixelColor(right).lightness(), image.pixelColor(left).lightness() + 100)
        self.assertEqual(self.qml_errors(), [])


    @unittest.skipUnless(HAVE_NORNS_HOST, "norns_host not on the path (norns-ease's linux/python): an optional import")
    def test_old_textures_freed(self):
        """Each new frame's texture replaces the last one (PySide doesn't own createTextureFromImage's
        textures: the node must; before, every frame's texture stayed, ~10 MB/s at 30 Hz)."""
        def rss_mb():
            with open("/proc/self/status") as f:
                return int(f.read().split("VmRSS:")[1].split()[0]) // 1024
        self.window.resize(2400, 1500)  # a large screen: about 1 MB a frame's texture
        self.norns.publish(1)
        self.wait_for(lambda: self.display.property("renders") >= 1)
        QTest.qWait(100)
        s = self.grid.layout["screen"]
        size_mb = s["width"] * s["height"] * 4 / 2 ** 20
        self.assertGreater(size_mb, 0.5)
        start = self.display.property("renders")
        before = rss_mb()
        for n in range(1, 121):
            self.norns.publish(n + 1)
            self.wait_for(lambda n=n: self.display.property("renders") == start + n)
        self.assertLess(rss_mb() - before, 120 * size_mb / 3)  # every texture kept: 120 x size_mb

class GridOnlyTest(SurfaceViewCase):
    features = shm.F_GRID | shm.F_LABELS
    arrangement = "grid"

    def test_as_before(self):
        lay = self.grid.layout
        self.assertEqual(lay["arrangement"], "grid")
        self.assertIsNone(lay["screen"])
        self.assertFalse(self.item("surfaceScreen").isVisible())
        for name in ("gridScreenBox", "gridControlsBox", "gridArcBox"):
            self.assertFalse(self.item(name).isVisible(), name)
        self.assertEqual(self.c.host_flags, shm.GRID_PLUGGED | shm.GRID_VISIBLE)


class ScreenshotTest(SurfaceViewCase):
    size = (800, 480)
    arrangement = "side"

    @unittest.skipUnless(HAVE_NORNS_HOST and fonts_dir(), "norns_host or norns' fonts not here")
    def test_screenshot(self):
        self.norns.ready()
        self.norns.publish(3)
        self.wait_for(lambda: self.display.property("renders") >= 1)
        QTest.qWait(50)
        image = self.window.grabWindow()
        self.assertEqual((image.width(), image.height()), self.size)
        out = os.environ.get("EASE_MPE_SCREENSHOTS")
        if out:
            image.save(os.path.join(out, "surface-norns-800x480.png"))


class ControlTest(SurfaceViewCase):
    """The control socket's commands in the window (as run_gui wires them): a cell through the
    instrument and the bridge's sink, a button, the dump, screenshot_display."""

    def setUp(self):
        super().setUp()
        from ease_mpe.control import Controller

        class Loop:
            def call_later(self, seconds, fn):
                fn()

            def post(self, fn):
                fn()
        self.ctl = Controller(self.instrument, Loop())
        self.ctl.surface = self.grid.host
        self.ctl.render_display = self.grid.save_display

    def ask(self, request):
        out = []
        self.ctl.handle(request, out.append)
        return out[0]

    def test_cell_button_dump(self):
        self.norns.ready()
        self.assertTrue(self.ask({"cmd": "cell", "x": 2, "y": 1, "ms": 0})["ok"])
        self.assertTrue(self.ask({"cmd": "button", "index": 2, "ms": 0})["ok"])
        QTest.qWait(20)
        self.assertEqual([(k, x, v) for k, x, v, f in self.events()],
                         [(shm.EV_KEY, 2, 1), (shm.EV_KEY, 2, 0), (shm.EV_BUTTON, 2, 1), (shm.EV_BUTTON, 2, 0)])
        s = self.ask({"cmd": "dump"})["state"]["remote_surface"]
        self.assertEqual((s["label"], s["visible"], s["layout"]["arrangement"]), ("norns-0", True, "top"))

    def test_screenshot_display(self):
        path = os.path.join(self.dir, "display.png")
        self.assertEqual(self.ask({"cmd": "screenshot_display", "path": path})["error"],
                         "screenshot_display: no display frame yet")
        self.c.set_display(shm.DISPLAY_GRAY8, 4, 2)
        self.c.publish_display(bytes([0, 64, 128, 255, 255, 128, 64, 0]))
        self.wait_for(lambda: self.grid.host.display is not None and self.grid.host.display_info.format ==
                      shm.DISPLAY_GRAY8)
        r = self.ask({"cmd": "screenshot_display", "path": path, "scale": 3})
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["width"], r["height"], r["frame"]), (12, 6, 1))
        from PySide6.QtGui import QImage
        image = QImage(path)
        self.assertEqual((image.width(), image.height()), (12, 6))
        self.assertEqual(QColor(image.pixel(11, 0)).red(), 255)
        self.grid.host.set_show(display=False)
        self.assertEqual(self.ask({"cmd": "screenshot_display", "path": path})["error"],
                         "screenshot_display: the display is hidden (grid_screen off)")

    @unittest.skipUnless(HAVE_NORNS_HOST and fonts_dir(), "norns_host or norns' fonts not here")
    def test_screenshot_norns_display(self):
        self.norns.ready()
        self.norns.publish(3)
        self.wait_for(lambda: self.grid.host.display is not None)
        path = os.path.join(self.dir, "norns.png")
        r = self.ask({"cmd": "screenshot_display", "path": path})
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["width"], r["height"]), (512, 256))
        self.assertTrue(os.path.getsize(path) > 0)


if __name__ == "__main__":
    unittest.main()
