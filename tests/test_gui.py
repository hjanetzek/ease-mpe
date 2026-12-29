# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The QML surface offscreen: the window loads, real touch and mouse events on the KeyGrid's
MultiPointTouchArea reach the instrument, a scripted run writes a screenshot."""

import os
import time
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
    def lit(self, pad, state, ms=1000):
        """Wait until the bridge's timer (16 ms, later on a busy machine) shows the pad's state."""
        deadline = time.monotonic() + ms / 1000
        while self.bridge.padLit(pad) != state and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertEqual(self.bridge.padLit(pad), state)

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
        # only the mode's surface exists (EaseView's Loaders)
        self.assertIsNone(self.window.findChild(QtQuick.QQuickItem, "keyGrid"))
        self.assertAlmostEqual(self.instrument.aspect, pads.width() / pads.height(), places=3)
        self.assertEqual(len(self.bridge.pads), 16)
        device = QTest.createTouchDevice()
        QTest.touchEvent(self.window, device).press(0, self.pad_point(5)).commit()
        QTest.qWait(40)
        self.assertEqual(self.notes_on(), [(1, 41)])
        self.lit(5, "held")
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

    def test_tuning(self):
        """The settings bar's tuning entries on every surface, the cents on the labels, the status
        note of a scale with its own pitches; no QML error."""
        from PySide6.QtCore import qInstallMessageHandler
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        try:
            self.assertIn("just 5-limit", self.bridge.tuningNames)
            self.assertIn("31-TET", self.bridge.scaleNames)
            for surface in ("keygrid", "drums", "handpan", "hands", "thunder"):
                self.assertTrue(self.bridge.apply({"surface": surface, "tuning": "just 5-limit",
                                                   "tuning_show_cents": True}))
                QTest.qWait(60)
                for name in ("tuningBox", "tuningRootBox", "tuningCentsBox"):
                    box = self.window.findChild(QtQuick.QQuickItem, name)
                    self.assertIsNotNone(box, name)
                    self.assertTrue(box.isVisible(), f"{name} on {surface}")
            self.assertTrue(self.bridge.set("surface", "keygrid"))
            QTest.qWait(60)
            e = next(c for c in self.bridge.cells if c["name"].startswith("E"))
            self.assertTrue(e["name"].endswith("\u221214\u00a2"), e["name"])
            self.assertTrue(self.bridge.set("tuning_show_cents", False))  # display only: the labels again
            QTest.qWait(60)
            self.assertFalse(any("\u00a2" in c["name"] for c in self.bridge.cells))
            self.assertTrue(self.bridge.set("tuning_root", "D4"))
            self.assertTrue(self.bridge.apply({"scale": "19-TET", "layout": "in-key"}))
            QTest.qWait(60)
            self.assertIn("not applied", self.bridge.statusText)
            self.assertTrue(self.bridge.set("tuning", "12-TET"))
            QTest.qWait(60)
            self.assertFalse(self.window.findChild(QtQuick.QQuickItem, "tuningRootBox").isVisible())
            # The glide steps: the grid's box always, the magnet and slew once it is on
            self.assertIn("tuning:shruti 22", self.bridge.glideModes)
            self.assertTrue(self.window.findChild(QtQuick.QQuickItem, "glideBox").isVisible())
            self.assertFalse(self.window.findChild(QtQuick.QQuickItem, "glideMagnetBox").isVisible())
            self.assertTrue(self.bridge.apply({"glide_quantize": "edo:7", "glide_magnet": 0.6, "glide_slew_ms": 15}))
            QTest.qWait(60)
            self.assertIn("edo:7", self.bridge.glideModes)
            for name in ("glideMagnetBox", "glideSlewBox"):
                self.assertTrue(self.window.findChild(QtQuick.QQuickItem, name).isVisible(), name)
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual([m for m in messages if "qml" in m.lower() or "Error" in m], [])

    def test_hands(self):
        """Switching to the hands: the clusters drawn without a QML error, a touch plays its
        field's note, the settings bar's hands entries; too small fields warn in the status."""
        from PySide6.QtCore import qInstallMessageHandler
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        try:
            self.window.setWidth(1280)
            self.window.setHeight(800)
            self.assertTrue(self.bridge.set("surface", "hands"))
            QTest.qWait(150)
            pads = self.window.findChild(QtQuick.QQuickItem, "padSurface")
            self.assertTrue(pads.isVisible())
            self.assertAlmostEqual(self.instrument.aspect, pads.width() / pads.height(), places=3)
            self.assertEqual(len(self.bridge.pads), 30)
            self.assertEqual(len(self.bridge.padGroups), 6)
            self.assertEqual(self.bridge.padGroups[1]["hand"], "right")
            self.assertEqual(self.bridge.target_note(), "")
            for name in ("handsAssignBox", "handsRowsBox", "handsRowOffsetBox", "handsSizeBox"):
                box = self.window.findChild(QtQuick.QQuickItem, name)
                self.assertIsNotNone(box, name)
                self.assertTrue(box.isVisible(), name)
            device = QTest.createTouchDevice()
            QTest.touchEvent(self.window, device).press(0, self.pad_point(7)).commit()  # the right middle finger
            QTest.qWait(40)
            self.assertEqual(self.notes_on(), [(1, 60)])
            self.lit(7, "held")
            QTest.touchEvent(self.window, device).release(0, self.pad_point(7)).commit()
            QTest.qWait(20)
            self.sent.clear()
            self.assertTrue(self.bridge.apply({"hands_assign": "mirror", "hands_show_degrees": True,
                                               "handpan_show_hit": True, "scale": "17-TET"}))
            QTest.qWait(80)
            self.assertEqual(len(self.bridge.pads[0]["hitOutline"]), 72)
            QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.pad_point(6))
            QTest.qWait(20)
            QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.pad_point(6))
            self.assertEqual(self.notes_on(), [(1, 61)])  # 17-TET step 1 above C4: C#4-29 cents
            # A small window with four rows: the fields get too small, the status line says so
            self.assertTrue(self.bridge.set("hands_rows", 4))
            self.window.setWidth(480)
            self.window.setHeight(320)
            QTest.qWait(80)
            self.assertIn("Hands: fields", self.bridge.statusText)
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual([m for m in messages if "qml" in m.lower() or "Error" in m], [])

    def test_thunder(self):
        """The thunder layout: drawn without a QML error (polygons, the panel letterboxed), a touch
        on a key plays its note, a hexagon sends its controllers, the bar held and key 6 struck
        selects preset 6 (channel mode); the settings bar's thunder entries."""
        from PySide6.QtCore import qInstallMessageHandler
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        try:
            self.window.setWidth(1280)
            self.window.setHeight(800)
            self.assertTrue(self.bridge.apply({"surface": "thunder", "handpan_show_hit": True}))
            QTest.qWait(150)
            pads = self.window.findChild(QtQuick.QQuickItem, "padSurface")
            self.assertTrue(pads.isVisible())
            self.assertEqual(len(self.bridge.pads), 34)
            panel = self.bridge.padPanel
            self.assertAlmostEqual(panel["width"] / panel["height"], 586 / 340, places=6)
            self.assertGreater(len(self.bridge.pads[19]["hitOutline"]), 3)
            for name in ("thunderPresetBox", "thunderFeatherBendBox"):
                box = self.window.findChild(QtQuick.QQuickItem, name)
                self.assertIsNotNone(box, name)
                self.assertTrue(box.isVisible(), name)
            device = QTest.createTouchDevice()
            QTest.touchEvent(self.window, device).press(0, self.pad_point(19)).commit()  # the feather D
            QTest.qWait(40)
            self.assertEqual(self.notes_on(), [(1, 50)])
            self.lit(19, "held")
            QTest.touchEvent(self.window, device).release(0, self.pad_point(19)).commit()
            QTest.qWait(20)
            self.sent.clear()
            QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.pad_point(32))  # the hexagon A
            QTest.qWait(20)
            QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.pad_point(32))
            self.assertEqual(self.notes_on(), [])
            self.assertEqual([(m[0], m[1]) for m in self.sent], [(0xB0, 16), (0xB0, 17)])
            QTest.touchEvent(self.window, device).press(0, self.pad_point(4)).commit()  # the programmer's bar
            QTest.qWait(20)
            QTest.touchEvent(self.window, device).stationary(0).press(1, self.pad_point(14)).commit()  # key 6
            QTest.qWait(60)
            QTest.touchEvent(self.window, device).release(0, self.pad_point(4)).release(1, self.pad_point(14)).commit()
            QTest.qWait(60)
            self.assertEqual((self.instrument.settings.thunder_preset, self.instrument.settings.mode), (6, "channel"))
            self.assertTrue(self.bridge.thunderPresetNames[5].startswith("6  C major, channel"))
            self.sent.clear()
            QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, self.pad_point(9))  # key 1: G3 (67)
            QTest.qWait(20)
            QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, self.pad_point(9))
            self.assertEqual(self.notes_on(), [(0, 67)])
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual([m for m in messages if "qml" in m.lower() or "Error" in m], [])

    def test_thunder_rendering(self):
        """What keeps the thunder cheap on a weak GPU: the pads in one cached layer, which a moving
        finger doesn't touch (litRevision, which the pads bind, unchanged); the panel off with
        showPanel."""
        from PySide6.QtCore import qInstallMessageHandler
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        try:
            self.window.setWidth(1280)
            self.window.setHeight(800)
            self.assertTrue(self.bridge.set("surface", "thunder"))
            QTest.qWait(100)
            surface = self.window.findChild(QtQuick.QQuickItem, "padSurface")
            layer = self.window.findChild(QtQuick.QQuickItem, "padLayer")
            self.assertTrue(layer.property("cached"))
            device = QTest.createTouchDevice()
            QTest.touchEvent(self.window, device).press(0, self.pad_point(19)).commit()
            QTest.qWait(40)
            lit_revision = self.bridge.litRevision
            revision = self.bridge.revision
            p = self.pad_point(19)
            for k in range(1, 6):
                QTest.touchEvent(self.window, device).move(0, p + QPoint(0, 2 * k)).commit()
                QTest.qWait(20)
            self.assertGreater(self.bridge.revision, revision)
            self.assertEqual(self.bridge.litRevision, lit_revision)
            QTest.touchEvent(self.window, device).release(0, p + QPoint(0, 10)).commit()
            QTest.qWait(40)
            self.lit(19, "")
            self.assertGreater(self.bridge.litRevision, lit_revision)
            panel = self.window.findChild(QtQuick.QQuickItem, "thunderPanel")
            self.assertTrue(panel.isVisible())
            surface.setProperty("showPanel", False)
            self.assertFalse(panel.isVisible())
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual([m for m in messages if "qml" in m.lower() or "Error" in m], [])

    def test_hands_calibration(self):
        """The calibration from the settings bar: the overlay shows, three touches held a second
        (real touch events on the surface) fill the progress ring, nothing plays, the layout takes
        the hand's size and turn; the calibrated label and Reset show, Reset goes back; Cancel ends
        a calibration. No QML errors."""
        import math
        from PySide6.QtCore import qInstallMessageHandler
        from ease_mpe import pads as pd
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        try:
            self.window.setWidth(1280)
            self.window.setHeight(800)
            self.assertTrue(self.bridge.apply({"surface": "hands", "hands_rows": 3}))
            QTest.qWait(150)
            before = [(p["cx"], p["cy"]) for p in self.bridge.pads]
            button = self.find_item("handsCalibrateButton")
            self.assertIsNotNone(button)
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, self.centre_of("handsCalibrateButton"))
            QTest.qWait(60)
            self.assertTrue(self.instrument.calibrating)
            overlay = self.window.findChild(QtQuick.QQuickItem, "handCalibration")
            self.assertTrue(overlay.isVisible())
            self.sent.clear()
            # A right hand, fingertips 70 px apart, turned 15 degrees, its middle finger at 700, 300
            pads = self.window.findChild(QtQuick.QQuickItem, "padSurface")
            origin = pads.mapToScene(pads.boundingRect().topLeft())
            g = pd.HandGeometry(70.0, 1.0, pd.thumb_offset(1.0), -math.radians(15))
            lx, ly, mx, my, tx, ty = pd.calibration_touches(g)
            points = [QPoint(round(origin.x() + 700 + dx), round(origin.y() + 300 + dy))
                      for dx, dy in ((lx, ly), (0, 0), (tx, ty))]
            device = QTest.createTouchDevice()
            QTest.touchEvent(self.window, device).press(0, points[0]).press(1, points[1]).press(2, points[2]).commit()
            QTest.qWait(400)
            self.assertEqual(self.bridge.calibration["phase"], "holding")
            self.assertEqual(sorted(f["finger"] for f in self.bridge.calibration["fingers"]),
                             ["little", "middle", "thumb"])
            self.assertEqual(len(self.bridge.calibration["fields"]), 5)
            self.assertIsNotNone(self.find_item("calibrationRing"))
            QTest.qWait(900)
            self.assertFalse(self.instrument.calibrating)
            QTest.touchEvent(self.window, device).release(0, points[0]).release(1, points[1]).release(2, points[2]).commit()
            QTest.qWait(80)
            self.assertEqual(self.notes_on(), [])
            # done: the overlay is gone (created only while a calibration runs)
            self.assertIsNone(self.window.findChild(QtQuick.QQuickItem, "handCalibration"))
            self.assertIsNotNone(self.instrument.settings.hands_calibration)
            fit = self.instrument.pads.fit
            self.assertTrue(fit["calibrated"])
            self.assertAlmostEqual(fit["rotate"], 15.0, delta=1.0)
            self.assertAlmostEqual(fit["pitch"] * pads.height(), 70.0, delta=1.5)
            self.assertNotEqual([(p["cx"], p["cy"]) for p in self.bridge.pads], before)
            self.assertIn("Hands calibrated (right hand", self.bridge.statusText)
            self.assertIsNotNone(self.find_item("handsCalibratedLabel"))
            # Playing again
            QTest.touchEvent(self.window, device).press(5, self.pad_point(7)).commit()
            QTest.qWait(40)
            self.assertEqual(len(self.notes_on()), 1)
            QTest.touchEvent(self.window, device).release(5, self.pad_point(7)).commit()
            QTest.qWait(40)
            # Reset: the manual geometry again
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, self.centre_of("handsResetCalibrationButton"))
            QTest.qWait(80)
            self.assertIsNone(self.instrument.settings.hands_calibration)
            self.assertEqual([(p["cx"], p["cy"]) for p in self.bridge.pads], before)
            # Cancel
            self.assertTrue(self.bridge.startCalibration("left"))
            QTest.qWait(60)
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, self.centre_of("calibrationCancel"))
            QTest.qWait(60)
            self.assertFalse(self.instrument.calibrating)
            self.assertIsNone(self.window.findChild(QtQuick.QQuickItem, "handCalibration"))
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual([m for m in messages if "qml" in m.lower() or "Error" in m], [])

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

    def test_qt_contact(self):
        """Qt's contact values (X11, eglfs) reach the instrument as raw values; not offscreen (as
        on Wayland, Qt's are fixed there)."""
        self.assertFalse(self.bridge.qtContact)
        self.assertTrue(self.bridge.apply({"z_source": "pressure", "velocity_source": "size", "velocity_in_max": 40}))
        self.bridge.touchContact(5, 0.5, 12, 30)
        self.bridge.touchDown(5, 0.05, 0.9)
        t = self.instrument.touches[5]
        self.assertEqual((t.pressure, t.velocity), (64, 1 + round(30 / 40 * 126)))
        self.bridge.touchContact(5, 1.0, 0, 0)  # Qt's defaults: unknown, Z stays
        self.bridge.touchMove(5, 0.05, 0.9)
        self.assertEqual(self.instrument.touches[5].pressure, 64)
        self.bridge.touchUp(5, 0.05, 0.9)

    def find_item(self, name: str):
        """A visible item by objectName in the visual tree (Repeater delegates included)."""
        todo = [self.window.contentItem()]
        while todo:
            item = todo.pop()
            if item.objectName() == name and item.isVisible():
                return item
            todo.extend(item.childItems())
        return None

    def ring_items(self):
        """The visible expression rings' items by objectName (one touch)."""
        rings = self.find_item("expressionRings")
        if rings is None:
            return None
        return {c.objectName(): c for c in rings.childItems() if c.objectName() and c.isVisible()}

    def test_rings_pads(self):
        """The pads' expression rings: with the Z mapping a Z ring and a CC74 ring, their radii the
        values up to twice the pad's radius; no Z ring without the mapping; "Rings" off hides
        them (the note plays on); no QML messages."""
        from PySide6.QtCore import qInstallMessageHandler
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        try:
            # Wide enough that the bar's rows stay when "Values" hides (else the surface's size
            # changes, which lays the pads out again and ends the note)
            self.window.setWidth(1600)
            self.assertTrue(self.bridge.apply({"surface": "drums", "z_source": "pressure"}))
            QTest.qWait(40)
            pads = self.window.findChild(QtQuick.QQuickItem, "padSurface")
            x, y = self.instrument.pads.point(5, 0.8, 0.5)
            self.bridge.touchContact(3, 0.5, 10, 10)
            self.bridge.touchDown(3, x, y)
            QTest.qWait(60)
            info = self.bridge.touches[0]
            self.assertEqual(info["z"], 64)
            pad = self.bridge.pads[5]
            big = 2 * max(pad["rx"], pad["ry"]) * pads.height()
            items = self.ring_items()
            self.assertEqual(sorted(items), ["timbreRing", "zRing"])
            self.assertAlmostEqual(items["zRing"].width(), 2 * 64 / 127 * big, delta=0.01)
            self.assertAlmostEqual(items["timbreRing"].width(), 2 * max(2, info["timbre"] / 127 * big), delta=0.01)
            # "Rings" off: gone, the note still held; on again: back
            self.assertTrue(self.bridge.set("touch_rings", False))
            QTest.qWait(60)
            self.assertIsNone(self.find_item("expressionRings"))
            self.assertIn(3, self.instrument.touches)
            self.assertTrue(self.bridge.set("touch_rings", True))
            QTest.qWait(60)
            self.assertIsNotNone(self.find_item("expressionRings"))
            self.bridge.touchUp(3, x, y)
            # Without the Z mapping: no Z ring; the angle's CC has one
            self.assertTrue(self.bridge.apply({"z_source": "off", "pad_angle_cc": 20}))
            QTest.qWait(40)
            self.bridge.touchDown(4, x, y)
            QTest.qWait(60)
            items = self.ring_items()
            self.assertEqual(sorted(items), ["ccRing", "timbreRing"])
            self.assertEqual(self.bridge.touches[0]["extra"], 0)  # at the right: angle 0
            self.bridge.touchUp(4, x, y)
            QTest.qWait(60)
            self.assertIsNone(self.find_item("expressionRings"))
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual([m for m in messages if "qml" in m.lower() or "Error" in m], [])

    def test_rings_keygrid(self):
        """The keygrid's rings: CC74 and the bend's arc while gliding (a cell's size at most), no Z
        ring without the mapping, Z with it; no QML messages."""
        from PySide6.QtCore import qInstallMessageHandler
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        try:
            self.bridge.touchDown(1, 0.3, 0.6)
            QTest.qWait(40)
            items = self.ring_items()
            self.assertEqual(sorted(items), ["timbreRing"])  # on the cell's centre: no bend
            self.bridge.touchMove(1, 0.37, 0.6)
            QTest.qWait(60)
            info = self.bridge.touches[0]
            self.assertGreater(info["bend_semitones"], 0.4)
            items = self.ring_items()
            self.assertEqual(sorted(items), ["bendArc", "timbreRing"])
            big = min(self.grid.width() / 8, self.grid.height() / 4)
            self.assertAlmostEqual(items["timbreRing"].width(), 2 * info["timbre"] / 127 * big, delta=0.01)
            self.bridge.touchUp(1, 0.37, 0.6)
            self.assertTrue(self.bridge.set("z_source", "pressure"))
            QTest.qWait(40)
            self.bridge.touchContact(2, 0.25, 10, 10)
            self.bridge.touchDown(2, 0.3, 0.6)
            QTest.qWait(60)
            items = self.ring_items()
            self.assertEqual(sorted(items), ["timbreRing", "zRing"])
            self.assertAlmostEqual(items["zRing"].width(), 2 * self.bridge.touches[0]["z"] / 127 * big, delta=0.01)
            # The values hidden: the rings stay
            self.assertTrue(self.bridge.set("touch_ring_labels", False))
            QTest.qWait(40)
            self.assertEqual(sorted(self.ring_items()), ["timbreRing", "zRing"])
            self.bridge.touchUp(2, 0.3, 0.6)
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual([m for m in messages if "qml" in m.lower() or "Error" in m], [])

    def test_touch_debug(self):
        """The touch debug view: loads and draws without QML messages, in the overlay and as the
        panel, on the keygrid and the handpan; the fingers' contact values reach its plots; a drag
        of a range handle and the numeric entry change the mapping."""
        from PySide6.QtCore import QPointF, qInstallMessageHandler
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        debug = self.bridge.debug
        try:
            self.assertTrue(self.bridge.apply({"z_source": "pressure", "z_in_min": 0, "z_in_max": 100}))
            debug.visible = True
            QTest.qWait(60)
            view = self.window.findChild(QtQuick.QQuickItem, "touchDebug")
            self.assertTrue(view.isVisible())
            # A finger with a pressure ramp (the Python path; the native one is test_native's)
            from ease_mpe.touch import TouchEvent
            self.instrument.touch(TouchEvent("down", 7, 0.3, 0.5, 20, 9, 7))
            for k in range(1, 8):
                self.instrument.touch(TouchEvent("move", 7, 0.3, 0.5, 20 + 10 * k, 9, 7))
            QTest.qWait(80)
            readout = debug.readout("pressure")
            self.assertEqual(len(readout), 1)
            self.assertTrue(readout[0]["text"].startswith("90 → Z 114"), readout[0]["text"])
            self.assertEqual(debug.stats("pressure")["max"], 90)
            plot = self.find_item("tracePlot_pressure")
            self.assertIsNotNone(plot)
            self.assertGreater(plot.width(), 100)
            image = self.window.grabWindow()
            self.assertFalse(image.isNull())
            # Drag the Z maximum's handle down to about half the plot's range: the mapping changes
            handle = self.find_item("rangeHandle_z_max")
            self.assertIsNotNone(handle)
            lo, hi = debug.plotRange("pressure")
            centre = handle.mapToScene(QPointF(handle.width() / 2, handle.height() / 2))
            target = plot.mapToScene(QPointF(handle.width() / 2, (plot.height() - 1) * (1 - (60 - lo) / (hi - lo))))
            start = QPoint(round(handle.mapToScene(QPointF(8, 0)).x()), round(centre.y()))
            end = QPoint(start.x(), round(target.y()))
            QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, start)
            for k in range(1, 6):
                QTest.mouseMove(self.window, QPoint(start.x(), start.y() + (end.y() - start.y()) * k // 5))
                QTest.qWait(10)
            QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, end)
            QTest.qWait(60)
            z_max = self.instrument.settings.z_in_max
            self.assertLess(abs(z_max - 60), (hi - lo) / 40 + 1, z_max)
            self.assertEqual(self.instrument.settings.z_in_min, 0)
            # The numeric entry (the panel's mapping editor) and a refused range
            self.assertTrue(debug.setRange("velocity", 5, 50))
            self.assertFalse(debug.setRange("z", 50, 50))
            self.assertEqual((self.instrument.settings.velocity_in_min, self.instrument.settings.velocity_in_max),
                             (5, 50))
            self.assertEqual(debug.mapSpec("z"), f"pressure:z:0-{z_max:g}")
            debug.panel = True
            QTest.qWait(60)
            self.assertFalse(self.window.property("playing"))  # the panel covers the surface
            self.assertTrue(self.bridge.set("surface", "handpan"))
            debug.toggleValue("distance")
            QTest.qWait(80)
            self.assertIsNotNone(self.find_item("tracePlot_distance"))
            debug.panel = False
            debug.visible = False
            QTest.qWait(40)
            self.assertFalse(self.instrument.sampling)
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual([m for m in messages if "qml" in m.lower() or "Error" in m], [])

    def type_into(self, item, text: str, enter: bool = True) -> None:
        """Focus a text field and type (keys as on a keyboard; "," and "." as typed)."""
        keys = {",": Qt.Key_Comma, ".": Qt.Key_Period, "-": Qt.Key_Minus}
        item.forceActiveFocus()
        QTest.qWait(20)
        QTest.keyClick(self.window, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClick(self.window, Qt.Key_Backspace)
        for ch in text:
            QTest.keyClick(self.window, keys.get(ch) or getattr(Qt, f"Key_{ch}"))
        if enter:
            QTest.keyClick(self.window, Qt.Key_Return)
        QTest.qWait(60)

    def test_touch_debug_curve_entry(self):
        """The mapping editor's curve: "1.4" and the decimal comma "1,4" are taken (Enter, or a
        moment after the typing stops), shown as typed, the -/+ steps are 0.1; the plots'
        scale buttons; the curve preview."""
        from PySide6.QtCore import qInstallMessageHandler
        messages = []
        previous = qInstallMessageHandler(lambda mode, context, text: messages.append(text))
        debug = self.bridge.debug
        try:
            self.assertTrue(self.bridge.apply({"z_source": "area", "z_in_min": 50, "z_in_max": 90, "z_smooth": 80}))
            debug.panel = True
            debug.visible = True
            QTest.qWait(80)
            field = self.find_item("debugCurve")
            self.assertIsNotNone(field)
            self.assertEqual(field.property("text"), "1")
            self.type_into(field, "1.4")
            self.assertEqual(self.instrument.settings.z_curve, 1.4)
            self.assertEqual(field.property("text"), "1.4")
            self.type_into(field, "2,5")
            self.assertEqual(self.instrument.settings.z_curve, 2.5)
            self.assertEqual(field.property("text"), "2.5")
            # Applied while typing, without Enter
            self.type_into(field, "1,4", enter=False)
            QTest.qWait(900)
            self.assertEqual(self.instrument.settings.z_curve, 1.4)
            # Not a number, out of range: refused, the setting shows again when the entry is left
            self.type_into(field, "0")
            self.assertEqual(self.instrument.settings.z_curve, 1.4)
            self.assertEqual(field.property("text"), "1.4")
            # The steps
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, self.centre_of("debugCurveUp"))
            QTest.qWait(60)
            self.assertEqual(self.instrument.settings.z_curve, 1.5)
            self.assertEqual(field.property("text"), "1.5")
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, self.centre_of("debugCurveDown"))
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, self.centre_of("debugCurveDown"))
            QTest.qWait(60)
            self.assertEqual(self.instrument.settings.z_curve, 1.3)
            # The smoothing and the input range take a comma too
            self.type_into(self.find_item("debugSmooth"), "42,5")
            self.assertEqual(self.instrument.settings.z_smooth, 42.5)
            self.type_into(self.find_item("debugInMax"), "95")
            self.assertEqual((self.instrument.settings.z_in_min, self.instrument.settings.z_in_max), (50, 95))
            self.type_into(self.find_item("debugInMin"), "120")  # above the max: refused
            self.assertEqual(self.instrument.settings.z_in_min, 50)
            self.assertEqual(self.find_item("debugInMin").property("text"), "50")
            # The curve preview and the area plot's scale with a finger down (areas 24..120)
            from ease_mpe.touch import TouchEvent
            self.instrument.touch(TouchEvent("down", 3, 0.3, 0.5, 40, 6, 4))
            self.instrument.touch(TouchEvent("move", 3, 0.3, 0.5, 60, 12, 10))
            QTest.qWait(80)
            preview = debug.curvePreview("z")
            self.assertEqual((preview["inMin"], preview["inMax"]), (50, 95))
            self.assertLess(preview["hi"], 200)
            self.assertEqual(debug.scaleMode("area"), "auto")
            button = self.find_item("scaleButton_area")
            self.assertIsNotNone(button)
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, self.centre_of("scaleButton_area"))
            QTest.qWait(40)
            self.assertEqual(debug.scaleMode("area"), "fixed")
            debug.setScaleMode("area", "full")
            self.assertEqual(button.property("text"), "full")
            debug.setScaleMode("area", "auto")
            self.instrument.touch(TouchEvent("up", 3, 0.3, 0.5, 60, 12, 10))
            debug.visible = False
        finally:
            qInstallMessageHandler(previous)
        self.assertEqual([m for m in messages if "qml" in m.lower() or "Error" in m], [])

    def centre_of(self, name: str) -> QPoint:
        from PySide6.QtCore import QPointF
        item = self.find_item(name)
        self.assertIsNotNone(item, name)
        p = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        return QPoint(round(p.x()), round(p.y()))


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

    def test_touch_debug_replay_run(self):
        """--touch-debug panel with a probe recording: the window loads, the screenshot is taken."""
        with tempfile.TemporaryDirectory() as tmp:
            png = os.path.join(tmp, "debug.png")
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
            result = subprocess.run(
                [sys.executable, "-m", "ease_mpe", "--no-alsa", "--size", "1280x800", "--mode", "handpan",
                 "--touch-debug", "panel", "--touch-debug-replay", os.path.join(ROOT, "tests", "data", "probe_duet.csv"),
                 "--map", "pressure:z:10-60:smooth=20", "--quit-after", "1.0", "--screenshot", png],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("qml", result.stderr.lower())
            self.assertEqual(QImage(png).width(), 1280)
            bad = subprocess.run([sys.executable, "-m", "ease_mpe", "--no-alsa", "--touch-debug-replay",
                                  os.path.join(tmp, "missing.csv"), "--quit-after", "0.5"],
                                 cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(bad.returncode, 2)
            self.assertIn("missing.csv", bad.stderr)


if __name__ == "__main__":
    unittest.main()
