# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The QML surface offscreen: the window loads, real touch and mouse events on the KeyGrid's
MultiPointTouchArea reach the instrument, a scripted run writes a screenshot."""

import os
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")

try:
    from PySide6.QtCore import QPoint, Qt, QUrl
    from PySide6.QtGui import QGuiApplication, QImage
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtTest import QTest
    from PySide6 import QtQuick  # noqa: F401
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False

from ease_mpe import qml_import_path
from ease_mpe.instrument import Instrument
from ease_mpe.settings import Settings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipUnless(HAVE_QT, "PySide6 missing")
class SurfaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        from ease_mpe.qt_bridge import EaseBridge
        self.sent: list[bytes] = []
        self.instrument = Instrument(self.sent.append, Settings().updated(columns=8, rows=4))
        self.bridge = EaseBridge(self.instrument)
        self.engine = QQmlApplicationEngine()
        self.engine.addImportPath(qml_import_path())
        self.engine.rootContext().setContextProperty("ease", self.bridge)
        self.engine.load(QUrl.fromLocalFile(os.path.join(qml_import_path(), "Main.qml")))
        self.assertTrue(self.engine.rootObjects(), "the QML did not load")
        self.window = self.engine.rootObjects()[0]
        self.window.setWidth(1000)
        self.window.setHeight(600)
        QTest.qWaitForWindowExposed(self.window)
        QTest.qWait(50)
        self.grid = self.window.findChild(QtQuick.QQuickItem, "keyGrid")
        self.assertIsNotNone(self.grid)

    def tearDown(self):
        self.window.close()
        self.engine.deleteLater()
        QTest.qWait(10)

    def cell_point(self, col: int, row: int, fx=0.5, fy=0.5) -> QPoint:
        """The window position of a point in a cell (fy from the bottom)."""
        g = self.grid
        cw = g.width() / 8
        ch = g.height() / 4
        local = g.mapToScene(g.boundingRect().topLeft())
        return QPoint(round(local.x() + (col + fx) * cw), round(local.y() + (4 - 1 - row + 1 - fy) * ch))

    def notes_on(self):
        return [(m[0] & 0x0F, m[1]) for m in self.sent if m[0] & 0xF0 == 0x90]

    def test_cells(self):
        self.assertEqual(self.bridge.columns, 8)
        self.assertEqual(len(self.bridge.cells), 32)

    def test_mouse_plays(self):
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.cell_point(2, 0))
        QTest.qWait(20)
        self.assertEqual(self.notes_on(), [(1, 50)])
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.cell_point(2, 0))
        QTest.qWait(20)
        self.assertEqual(self.sent[-1], bytes.fromhex("81 32 40"))

    def test_two_touches(self):
        device = QTest.createTouchDevice()
        a, b = self.cell_point(0, 0), self.cell_point(4, 1)
        QTest.touchEvent(self.window, device).press(0, a).press(1, b).commit()
        QTest.qWait(20)
        self.assertEqual(sorted(n for _, n in self.notes_on()), [48, 57])
        self.assertEqual(len({ch for ch, _ in self.notes_on()}), 2)
        # The first finger slides one cell right: one semitone up on its channel
        moved = self.cell_point(1, 0)
        QTest.touchEvent(self.window, device).move(0, moved).stationary(1).commit()
        QTest.qWait(20)
        touch = next(t for t in self.instrument.touches.values() if t.note == 48)
        self.assertEqual(touch.bend, 8363)
        QTest.qWait(40)
        self.assertEqual(self.bridge.cellLit(0), "held")
        self.assertEqual(len(self.bridge.touches), 2)
        QTest.touchEvent(self.window, device).release(0, moved).release(1, b).commit()
        QTest.qWait(20)
        self.assertEqual(self.instrument.touches, {})
        self.assertEqual(len([m for m in self.sent if m[0] & 0xF0 == 0x80]), 2)

    def test_settings_from_qml(self):
        self.assertTrue(self.bridge.set("tonic", 2))
        self.assertFalse(self.bridge.set("in_tune", 3))
        QTest.qWait(40)
        self.assertEqual(self.bridge.cells[0]["name"], "D3")
        self.assertIn("in_tune", self.bridge.statusText)

    def test_zone_text_and_playable(self):
        self.assertIn("MPE lower zone: master 1, members 2-16", self.bridge.zoneText)
        self.assertTrue(self.bridge.apply({"master": None, "member_channels": [1, 2, 3]}))
        self.assertTrue(self.bridge.zoneText.startswith("MPE, no master, members 2-4"))
        self.assertTrue(self.bridge.apply({"mode": "channel", "channel": None}))
        self.assertFalse(self.bridge.playable)
        self.assertIn("nothing playable", self.bridge.zoneText)
        self.sent.clear()
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.cell_point(2, 0))
        QTest.qWait(40)
        self.assertEqual(self.bridge.cellLit(2), "held")
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.cell_point(2, 0))
        self.assertEqual(self.sent, [])


    def pad_point(self, index: int, fx=0.5, fy=0.5) -> QPoint:
        pads = self.window.findChild(QtQuick.QQuickItem, "padSurface")
        x, y = self.instrument.pads.point(index, fx, fy)
        local = pads.mapToScene(pads.boundingRect().topLeft())
        return QPoint(round(local.x() + x * pads.width()), round(local.y() + y * pads.height()))

    def test_pads(self):
        """Switching to the drums and the handpan: the pads take the surface's aspect, touches
        on them play, the pads light."""
        self.assertTrue(self.bridge.set("surface", "drums"))
        QTest.qWait(60)
        pads = self.window.findChild(QtQuick.QQuickItem, "padSurface")
        self.assertTrue(pads.isVisible())
        self.assertFalse(self.grid.isVisible())
        self.assertAlmostEqual(self.instrument.aspect, pads.width() / pads.height(), places=3)
        self.assertEqual(len(self.bridge.pads), 16)
        device = QTest.createTouchDevice()
        QTest.touchEvent(self.window, device).press(0, self.pad_point(5)).commit()
        QTest.qWait(40)
        self.assertEqual(self.notes_on(), [(1, 41)])
        self.assertEqual(self.bridge.padLit(5), "held")
        self.assertLess(self.instrument.touches[0].distance, 0.05)
        QTest.touchEvent(self.window, device).release(0, self.pad_point(5)).commit()
        QTest.qWait(20)
        self.assertTrue(self.bridge.set("surface", "handpan"))
        QTest.qWait(60)
        self.assertTrue(self.bridge.pan)
        self.sent.clear()
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.pad_point(0))
        QTest.qWait(20)
        self.assertEqual(self.notes_on(), [(1, 50)])  # the ding, D3
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.pad_point(0))
        # The hit areas' outlines (handpan_show_hit), the pan stretched (handpan_fill)
        self.assertEqual(self.bridge.pads[0]["hitOutline"], [])
        self.assertTrue(self.bridge.set("handpan_show_hit", True))
        self.assertTrue(self.bridge.set("handpan_fill", True))
        QTest.qWait(60)
        self.assertEqual(len(self.bridge.pads[0]["hitOutline"]), 72)
        self.assertNotEqual(self.bridge.pan["rx"], self.bridge.pan["ry"])
        # Hiding them again: empty outlines, without a QML error (an empty path)
        from PySide6.QtCore import qInstallMessageHandler
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        try:
            self.assertTrue(self.bridge.set("handpan_show_hit", False))
            QTest.qWait(60)
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual(self.bridge.pads[0]["hitOutline"], [])
        self.assertEqual([m for m in messages if "Error" in m], [])

    def test_pad_curve_and_margin(self):
        """The settings bar's pad curve and timbre margin: shown on the pads without a QML error."""
        from PySide6.QtCore import qInstallMessageHandler
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        try:
            self.assertTrue(self.bridge.set("surface", "drums"))
            QTest.qWait(30)
            self.assertTrue(self.bridge.set("pad_curve", 1.5))
            self.assertTrue(self.bridge.set("pad_timbre_margin", 0.05))
            QTest.qWait(30)
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual((self.instrument.settings.pad_curve, self.instrument.settings.pad_timbre_margin), (1.5, 0.05))
        self.assertEqual([m for m in messages if "TopBar" in m or "Error" in m], [])


@unittest.skipUnless(HAVE_QT, "PySide6 missing")
class ScreenshotRunTest(unittest.TestCase):
    def test_scripted_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = os.path.join(tmp, "shot.png")
            midi = os.path.join(tmp, "midi.txt")
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
            result = subprocess.run(
                [sys.executable, "-m", "ease_mpe", "--no-alsa", "--size", "800x500", "--touch-delay", "0.2",
                 "--quit-when-done", "--screenshot", png, "--midi-out-file", midi,
                 "--touch", "down id=1 cell=2,1", "--touch", "glide id=1 cell=3,1 ms=60 steps=3"],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            image = QImage(png)
            self.assertEqual((image.width(), image.height()), (800, 500))
            with open(midi) as f:
                lines = f.read().splitlines()
        self.assertIn("91 37 64", lines)  # G3 (row 1 = F3, column 2)
        self.assertIn("E1 2B 41", lines)


if __name__ == "__main__":
    unittest.main()
