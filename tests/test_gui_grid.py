# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The remote grid in the window, offscreen: a client in this process, the window's RemoteGrid
showing its LEDs, labels and groups without QML errors; mouse and touch presses become key
events (sliding or not), no MIDI; the LEDs redrawn only when the grid block's seq moves; the
"waiting" state; an offscreen run of the app with grid_demo as the client writes a screenshot."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")

try:
    from PySide6.QtCore import QPoint, Qt, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication, QImage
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipUnless(HAVE_QT, "PySide6 missing")
class RemoteGridTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        from ease_mpe.qt_bridge import EaseBridge
        self.dir = tempfile.mkdtemp(prefix="ease-grid-gui-")
        self._env = os.environ.get("EASEMPE_SURFACE_DIR")
        os.environ["EASEMPE_SURFACE_DIR"] = self.dir
        self.messages = []
        self._previous = qInstallMessageHandler(lambda mode, context, text: self.messages.append(text))
        self.client = shm.Client.create(os.path.join(self.dir, "surface-demo-0.shm"), "demo", 0, title="demo")
        self.client.want(grid=(16, 8))
        self.client.set_state(shm.READY)
        self.sent: list[bytes] = []
        self.instrument = Instrument(self.sent.append, Settings().updated(surface="grid"))
        self.bridge = EaseBridge(self.instrument)
        self.engine = QQmlApplicationEngine()
        self.engine.addImportPath(qml_import_path())
        self.engine.rootContext().setContextProperty("ease", self.bridge)
        self.engine.load(QUrl.fromLocalFile(os.path.join(qml_import_path(), "Main.qml")))
        self.assertTrue(self.engine.rootObjects(), "the QML did not load")
        self.window = self.engine.rootObjects()[0]
        self.window.setWidth(1280)
        self.window.setHeight(800)
        QTest.qWaitForWindowExposed(self.window)
        self.grid = self.bridge.grid
        self.wait_for(lambda: self.grid.status == "ready")
        self.keys = self.window.findChild(QtQuick.QQuickItem, "keyArea")
        self.levels = self.window.findChild(QtQuick.QQuickItem, "gridLevels")
        self.client.pop_all()

    def tearDown(self):
        self.window.close()
        self.engine.deleteLater()
        self.bridge.detach()
        QTest.qWait(10)
        qInstallMessageHandler(self._previous)
        if self.client.s is not None:
            self.client.remove()
        if self._env is None:
            os.environ.pop("EASEMPE_SURFACE_DIR", None)
        else:
            os.environ["EASEMPE_SURFACE_DIR"] = self._env
        shutil.rmtree(self.dir, ignore_errors=True)

    def wait_for(self, cond, ms=2000):
        deadline = time.monotonic() + ms / 1000
        while not cond() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(cond())

    def key_point(self, kx, ky, fx=0.5, fy=0.5) -> QPoint:
        k = self.keys
        size = k.width() / self.grid.columns
        p = k.mapToScene(k.boundingRect().topLeft())
        return QPoint(round(p.x() + (kx + fx) * size), round(p.y() + (ky + fy) * size))

    def key_events(self):
        return [(e.x, e.y, e.value) for e in self.client.pop_all() if e.kind == shm.EV_KEY]

    def texts(self, item=None) -> set:
        """The visible texts drawn in the key area (the items' tree)."""
        out = set()
        for child in (item or self.keys).childItems():
            if not child.isVisible():
                continue
            text = child.property("text")
            if text:
                out.add(text)
            out |= self.texts(child)
        return out

    def qml_errors(self):
        return [m for m in self.messages if "qml" in m.lower() or "error" in m.lower() or "warning" in m.lower()]

    def test_shown_and_visible(self):
        self.assertTrue(self.keys.isVisible())
        self.assertAlmostEqual(self.keys.width() / self.keys.height(), 2.0, delta=0.01)  # square keys
        self.assertEqual(self.client.host_flags, shm.GRID_PLUGGED | shm.GRID_VISIBLE)
        self.assertIn("demo-0", self.bridge.statusText)
        self.assertEqual(self.qml_errors(), [])

    def test_mouse_slide_and_no_midi(self):
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.key_point(2, 1))
        QTest.qWait(20)
        self.assertEqual(self.key_events(), [(2, 1, 1)])
        QTest.mouseMove(self.window, self.key_point(3, 1))
        QTest.qWait(20)
        self.assertEqual(self.key_events(), [(2, 1, 0), (3, 1, 1)])
        self.assertEqual(self.client.read_held()[1], {(3, 1)})
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.key_point(3, 1))
        QTest.qWait(20)
        self.assertEqual(self.key_events(), [(3, 1, 0)])
        self.assertEqual(self.sent, [])  # no MIDI
        # Without sliding (the settings bar's "Slide")
        self.assertTrue(self.bridge.set("grid_slide", False))
        QTest.qWait(30)
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.key_point(5, 5))
        QTest.mouseMove(self.window, self.key_point(7, 6))
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.key_point(7, 6))
        QTest.qWait(20)
        self.assertEqual(self.key_events(), [(5, 5, 1), (5, 5, 0)])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.qml_errors(), [])

    def test_multitouch(self):
        device = QTest.createTouchDevice()
        QTest.touchEvent(self.window, device).press(0, self.key_point(0, 0)).press(1, self.key_point(9, 4)).commit()
        QTest.qWait(20)
        self.assertEqual(sorted(self.key_events()), [(0, 0, 1), (9, 4, 1)])
        QTest.qWait(30)
        self.assertEqual(len(self.grid.touches), 2)
        QTest.touchEvent(self.window, device).release(0, self.key_point(0, 0)).release(1, self.key_point(9, 4)).commit()
        QTest.qWait(30)
        self.assertEqual(sorted(self.key_events()), [(0, 0, 0), (9, 4, 0)])
        self.assertEqual(self.grid.touches, [])

    def test_redraw_only_on_change(self):
        self.client.set_grid([[x % 16 for x in range(16)] for _ in range(8)], 16, 8)
        self.wait_for(lambda: self.levels.property("paints") > 0 and self.grid.levelRevision > 0)
        QTest.qWait(50)
        paints, revision = self.levels.property("paints"), self.grid.levelRevision
        QTest.qWait(200)  # nothing changes: no copy, no redraw
        self.assertEqual((self.levels.property("paints"), self.grid.levelRevision), (paints, revision))
        self.client.set_grid([[x % 16 for x in range(16)] for _ in range(8)], 16, 8)  # the same levels
        QTest.qWait(100)
        self.assertEqual((self.levels.property("paints"), self.grid.levelRevision), (paints, revision))
        # 256 keys of a 16 x 16 grid changing at about 60 Hz: one redraw per change at most
        self.client.want(grid=(16, 16))
        for i in range(30):
            self.client.set_grid([[(x + y + i) % 16 for x in range(16)] for y in range(16)], 16, 16)
            QTest.qWait(16)
        QTest.qWait(50)
        self.assertEqual((self.grid.columns, self.grid.rows), (16, 16))
        changes = self.grid.levelRevision - revision
        self.assertGreater(changes, 10)
        self.assertLessEqual(self.levels.property("paints") - paints, changes + 2)  # + the resize
        image = self.window.grabWindow()
        self.assertFalse(image.isNull())
        self.assertEqual(self.qml_errors(), [])

    def test_labels_and_groups(self):
        self.client.set_labels(16, 8, {(0, 0): "kick", (3, 2): "snare"}, title="page one",
                               groups=[(0, 0, 15, 5, "pattern"), (0, 6, 15, 7, "controls", shm.GROUP_REGION)])
        self.wait_for(lambda: self.grid.title == "page one")
        QTest.qWait(30)
        texts = self.texts()
        self.assertTrue({"kick", "snare", "pattern", "controls"} <= texts, texts)
        title = self.window.findChild(QtQuick.QQuickItem, "gridTitle")
        self.assertIn("page one", title.property("text"))
        self.assertTrue(self.bridge.set("grid_labels", False))
        QTest.qWait(30)
        texts = self.texts()
        self.assertNotIn("kick", texts)
        self.assertEqual(self.qml_errors(), [])

    def test_waiting_and_back(self):
        hd = self.client.s.header
        hd.client_heartbeat_ms = shm.beat(shm.now_ms() - shm.LAPSE_MS - 10)
        self.wait_for(lambda: self.grid.status == "waiting")
        waiting = self.window.findChild(QtQuick.QQuickItem, "gridWaiting")
        self.assertTrue(waiting.isVisible())
        self.assertEqual(waiting.property("text"), "waiting for demo-0…")
        self.client.heartbeat()
        self.wait_for(lambda: self.grid.status == "ready")
        self.assertFalse(waiting.isVisible())
        # Another surface: the claim is released
        self.assertTrue(self.bridge.set("surface", "keygrid"))
        QTest.qWait(30)
        self.assertFalse(self.client.host_alive())
        self.assertTrue(self.bridge.set("surface", "grid"))
        self.wait_for(lambda: self.client.host_alive() and self.grid.status == "ready")
        self.assertEqual(self.qml_errors(), [])


@unittest.skipUnless(HAVE_QT, "PySide6 missing")
class DemoScreenshotRunTest(unittest.TestCase):
    def test_app_with_demo(self):
        d = tempfile.mkdtemp(prefix="ease-grid-run-")
        env = dict(os.environ, EASEMPE_SURFACE_DIR=d, QT_QPA_PLATFORM="offscreen", PYTHONPATH=ROOT)
        demo = subprocess.Popen([sys.executable, "-m", "ease_mpe.grid_demo", "--duration", "15", "--quiet"],
                                cwd=ROOT, env=env, stdout=subprocess.DEVNULL)
        try:
            png = os.path.join(d, "grid.png")
            deadline = time.monotonic() + 5
            while not os.path.exists(os.path.join(d, "surface-demo-0.shm")) and time.monotonic() < deadline:
                time.sleep(0.02)
            run = subprocess.run([sys.executable, "-m", "ease_mpe", "--mode", "grid", "--no-alsa", "--no-save",
                                  "--settings", os.path.join(d, "s.json"), "--size", "1280x800", "--touch-delay",
                                  "0.5", "--touch", "tap x=0.40 y=0.2", "--quit-when-done", "--screenshot", png],
                                 cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertNotIn("qml", run.stderr.lower())
            image = QImage(png)
            self.assertEqual((image.width(), image.height()), (1280, 800))
        finally:
            demo.terminate()
            demo.wait(10)
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
