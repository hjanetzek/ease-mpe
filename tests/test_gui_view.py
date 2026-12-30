# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""EaseView embedded in a host's own item, without Main.qml (doc/EMBEDDING.md "EaseView"),
offscreen: it loads without QML errors, shows the keygrid, the pads or the remote surface as the
bridge's surface setting says, plays by the mouse, gives the key area's rect in the window to the
native transform (setGridGeometry) when it or the mode changes, turns the native engine on and off
with ``active``; with the host's own surfaces (EaseBridge(own_grid=False), set_grid) the shown one
is visible to its client and the one before isn't, the instrument's shown host follows, and a
touch on the view reaches the shown client."""

import os
import shutil
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")

try:
    from PySide6.QtCore import QMetaObject, QPoint, Qt, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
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

HOST_QML = b"""
import QtQuick
import EaseMpe

Window {
    width: 800
    height: 480
    visible: true
    Item {
        objectName: "host"
        x: 40
        y: 30
        width: 600
        height: 400
        EaseView {
            objectName: "view"
            anchors.fill: parent
            engine: ease
        }
    }
}
"""


@unittest.skipUnless(HAVE_QT, "PySide6 missing")
class EaseViewCase(unittest.TestCase):
    own_grid = True
    host_qml = HOST_QML
    settings = Settings().updated(columns=8, rows=4)

    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        from ease_mpe.qt_bridge import EaseBridge
        self.messages = []
        self._previous = qInstallMessageHandler(lambda mode, context, text: self.messages.append(text))
        self.sent: list[bytes] = []
        self.instrument = Instrument(self.sent.append, self.settings)
        self.bridge = EaseBridge(self.instrument, own_grid=self.own_grid)
        self.prepare()
        self.engine = QQmlApplicationEngine()
        self.engine.addImportPath(qml_import_path())
        self.engine.rootContext().setContextProperty("ease", self.bridge)
        self.engine.loadData(self.host_qml)
        self.assertTrue(self.engine.rootObjects(), "the QML did not load")
        self.window = self.engine.rootObjects()[0]
        QTest.qWaitForWindowExposed(self.window)
        QTest.qWait(50)
        self.view = self.window.findChild(QtQuick.QQuickItem, "view")
        self.assertIsNotNone(self.view)

    def prepare(self):
        pass

    def tearDown(self):
        self.window.close()
        self.engine.deleteLater()
        self.bridge.detach()
        QTest.qWait(10)
        qInstallMessageHandler(self._previous)

    def qml_errors(self):
        return [m for m in self.messages if "qml" in m.lower() or "error" in m.lower() or "warning" in m.lower()]

    def wait_for(self, cond, ms=2000):
        deadline = time.monotonic() + ms / 1000
        while not cond() and time.monotonic() < deadline:
            QTest.qWait(10)
            self.heartbeat()
        self.assertTrue(cond())

    def heartbeat(self):
        pass

    def item(self, name):
        return self.window.findChild(QtQuick.QQuickItem, name)


class EaseViewTest(EaseViewCase):
    def test_surface_modes(self):
        """The modes a host's picker offers: every surface, by the bridge's set("surface", id)."""
        from ease_mpe.settings import SURFACES
        modes = self.bridge.surfaceModes
        self.assertEqual([m["id"] for m in modes], list(SURFACES))
        self.assertEqual({m["id"]: m["setup"] for m in modes if m["setup"]},
                         {"hands": "calibration", "grid": "client"})
        self.assertEqual([m["id"] for m in modes if not m["midi"]], ["grid"])
        for m in modes:
            self.assertTrue(m["label"])
            self.assertTrue(self.bridge.set("surface", m["id"]) or self.instrument.settings.surface == m["id"])
            self.assertEqual(self.instrument.settings.surface, m["id"])

    def test_keygrid_and_pads(self):
        self.assertEqual(self.qml_errors(), [])
        self.assertEqual(self.view.property("mode"), "keygrid")
        # Only the mode's surface exists (the others aren't created: EaseView's Loaders), and the
        # overlays only while shown
        grid = self.item("keyGrid")
        self.assertTrue(grid.isVisible())
        self.assertIsNone(self.item("padSurface"))
        self.assertIsNone(self.item("remoteSurface"))
        self.assertIsNone(self.item("touchDebug"))
        self.assertIsNone(self.item("handCalibration"))
        self.assertEqual(self.view.property("keyGrid"), grid)
        self.assertEqual((grid.width(), grid.height()), (600, 400))
        # The key area in the window, the window's size
        self.assertEqual(self.bridge._geometry, (40, 30, 600, 400, 800, 480))
        self.assertEqual(self.view.property("surfaceRows"), 4)
        # The mouse plays (column 2 of 8, the bottom row of 4)
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, QPoint(40 + round(2.5 * 75), 30 + 350))
        QTest.qWait(20)
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, QPoint(40 + round(2.5 * 75), 30 + 350))
        QTest.qWait(20)
        self.assertEqual([(m[0] & 0x0F, m[1]) for m in self.sent if m[0] & 0xF0 == 0x90], [(1, 50)])
        # The pads by the bridge's setting
        self.assertTrue(self.bridge.set("surface", "drums"))
        self.wait_for(lambda: self.view.property("mode") == "pads")
        pads = self.item("padSurface")
        self.assertTrue(pads.isVisible())
        self.assertIsNone(self.item("keyGrid"))
        self.assertIsNone(self.view.property("keyGrid"))
        self.assertEqual(self.view.property("surfaceRows"), self.instrument.settings.drum_rows)
        # Resized by the host: pushed again; moved by an ancestor: the host calls pushGeometry
        self.item("host").setWidth(500)
        QTest.qWait(30)
        self.assertEqual(self.bridge._geometry, (40, 30, 500, 400, 800, 480))
        self.item("host").setX(10)
        QMetaObject.invokeMethod(self.view, "pushGeometry")
        self.assertEqual(self.bridge._geometry[:2], (10, 30))
        self.assertEqual(self.qml_errors(), [])

    def test_looks(self):
        """Every surface in the simple look (the theme's default) and in the rich one
        (theme.simple false): no QML errors; the radii follow the switch."""
        from ease_mpe.settings import SURFACES
        theme = self.view.property("theme")
        self.assertTrue(theme.property("simple"))
        self.assertEqual((theme.property("cellRadius"), theme.property("gridKeyRadius")), (0, 0))
        for simple in (True, False):
            theme.setProperty("simple", simple)
            for surface in SURFACES:
                self.assertTrue(self.bridge.set("surface", surface) or self.instrument.settings.surface == surface)
                self.wait_for(lambda: self.view.property("playingSurface") is not None
                              or self.view.property("mode") == "grid")
                QTest.qWait(30)
        self.assertGreater(theme.property("cellRadius"), 0)
        self.assertGreater(theme.property("gridKeyRadius"), 0)
        self.assertEqual(self.qml_errors(), [])

    def test_active(self):
        """active: the native engine's on state (setScreenActive) and the input."""
        self.assertTrue(self.view.property("playing"))
        self.assertTrue(self.instrument._native_enabled)
        self.view.setProperty("active", False)
        QTest.qWait(10)
        self.assertFalse(self.view.property("playing"))
        self.assertFalse(self.instrument._native_enabled)
        self.assertFalse(self.item("keyGrid").property("inputEnabled"))
        self.view.setProperty("active", True)
        QTest.qWait(10)
        self.assertTrue(self.instrument._native_enabled)
        self.assertTrue(self.item("keyGrid").property("inputEnabled"))
        # The touch debug panel covers it: not playing
        self.bridge.debug.panel = True
        self.bridge.debug.visible = True
        QTest.qWait(30)
        self.assertFalse(self.view.property("playing"))
        self.assertTrue(self.item("touchDebug").isVisible())
        self.bridge.debug.visible = False
        QTest.qWait(30)
        self.assertTrue(self.view.property("playing"))
        self.assertEqual(self.qml_errors(), [])


class HostSurfacesTest(EaseViewCase):
    """The host's own surfaces (one per client): the shown one given by set_grid."""
    own_grid = False
    settings = Settings().updated(surface="grid")

    def prepare(self):
        from ease_mpe.grid_host import GridHost
        from ease_mpe.qt_surface import SurfaceBridge
        self.dir = tempfile.mkdtemp(prefix="ease-view-")
        self.clients = []
        self.surfaces = []
        for i in range(2):
            c = shm.Client.create(os.path.join(self.dir, f"surface-test-{i}.shm"), "test", i, features=shm.F_GRID)
            c.want(grid=(16, 8))
            c.set_state(shm.READY)
            self.clients.append(c)
            sb = SurfaceBridge(GridHost(self.dir, choice=f"test-{i}", name="host"), timer=True)
            sb.set_options(True, f"test-{i}", True, True, "auto")
            self.surfaces.append(sb)

    def heartbeat(self):
        for c in self.clients:
            c.heartbeat()

    def tearDown(self):
        super().tearDown()
        for sb in self.surfaces:
            sb.close()
        for c in self.clients:
            c.remove()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_switch(self):
        a, b = self.surfaces
        # No surface yet: grid mode shows nothing, without errors
        self.assertEqual(self.view.property("mode"), "grid")
        self.assertIsNone(self.view.property("remoteSurface"))
        self.assertEqual(self.qml_errors(), [])
        self.bridge.set_grid(a)
        self.wait_for(lambda: self.view.property("remoteSurface") is not None and a.status == "ready")
        self.assertIs(self.instrument.grid_host, a.host)
        self.assertTrue(a.visible)
        self.assertFalse(b.visible)
        self.assertTrue(self.clients[0].s.header.host_flags & shm.GRID_VISIBLE)
        # The key area (16 x 8, square keys, letterboxed in 600 x 400) given to the transform
        x, y, w, h, sw, sh = self.bridge._geometry
        self.assertEqual((sw, sh), (800, 480))
        self.assertAlmostEqual(w, 2 * h, delta=1)
        self.assertTrue(40 <= x and x + w <= 640 and 30 <= y and y + h <= 430, self.bridge._geometry)
        self.key = (x, y, w / 16)
        # B shown: A hidden (its keys up), B visible, the instrument's host B
        self.bridge.set_grid(b)
        self.wait_for(lambda: b.status == "ready")
        QTest.qWait(30)
        self.assertFalse(a.visible)
        self.assertTrue(b.visible)
        self.assertIs(self.instrument.grid_host, b.host)
        self.assertFalse(self.clients[0].s.header.host_flags & shm.GRID_VISIBLE)
        self.assertTrue(self.clients[1].s.header.host_flags & shm.GRID_VISIBLE)
        # A touch on the view reaches B's client: key (1, 0)
        self.clients[0].pop_all()
        self.clients[1].pop_all()
        x, y, w, h = self.bridge._geometry[:4]
        self.assertEqual((x, y, w / 16), self.key)  # B's layout as A's
        point = QPoint(round(x + 1.5 * w / 16), round(y + 0.5 * h / 8))
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(30)
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(30)
        got = [(e.kind, e.x, e.y, e.value) for e in self.clients[1].pop_all()]
        self.assertEqual(got, [(shm.EV_KEY, 1, 0, 1), (shm.EV_KEY, 1, 0, 0)])
        self.assertEqual(self.clients[0].pop_all(), [])
        # Not active: hidden from its client
        self.view.setProperty("active", False)
        QTest.qWait(10)
        self.assertFalse(b.visible)
        self.view.setProperty("active", True)
        QTest.qWait(10)
        self.assertTrue(b.visible)
        # None: the one before hidden
        self.bridge.set_grid(None)
        QTest.qWait(30)
        self.assertFalse(b.visible)
        self.assertIsNone(self.instrument.grid_host)
        self.assertEqual(self.qml_errors(), [])


if __name__ == "__main__":
    unittest.main()


UNDER_QML = b"""
import QtQuick
import EaseMpe
Window {
    width: 800
    height: 480
    visible: true
    property int touches: 0
    property int clicks: 0
    // The embedder's items underneath the view (zynthian's controllers)
    MouseArea {
        anchors.fill: parent
        onPressed: clicks++
    }
    MultiPointTouchArea {  // above the MouseArea: the touches here, the mouse passes on
        anchors.fill: parent
        mouseEnabled: false
        onPressed: (points) => touches += points.length
    }
    EaseView {
        objectName: "view"
        x: 40
        y: 30
        width: 600
        height: 400
        engine: ease
    }
}
"""


class InputBlockTest(EaseViewCase):
    """The view owns its rect: nothing it covers reaches the items underneath, played or not."""
    host_qml = UNDER_QML

    def press(self, x, y):
        device = QTest.createTouchDevice()
        QTest.touchEvent(self.window, device).press(0, QPoint(x, y)).commit()
        QTest.qWait(20)
        QTest.touchEvent(self.window, device).release(0, QPoint(x, y)).commit()
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
        QTest.qWait(20)

    def under(self):
        return self.window.property("touches"), self.window.property("clicks")

    def test_blocked(self):
        self.press(300, 200)  # on the keys, playing
        self.assertEqual(self.under(), (0, 0))
        self.view.setProperty("active", False)  # shown only: the keys' area is off
        QTest.qWait(30)
        self.press(300, 200)
        self.assertEqual(self.under(), (0, 0))
        self.press(700, 200)  # outside the view: the items underneath get it
        self.assertEqual(self.under(), (1, 1))
        for surface in ("drums", "grid"):  # the pads; the remote surface without a client
            self.assertTrue(self.bridge.set("surface", surface))
            QTest.qWait(80)
            self.press(300, 200)
            self.assertEqual(self.under(), (1, 1), surface)
        self.assertEqual(self.qml_errors(), [])

    def test_fall_through(self):
        self.view.setProperty("blockInput", False)
        self.view.setProperty("active", False)
        QTest.qWait(30)
        self.press(300, 200)
        self.assertEqual(self.under(), (1, 1))
