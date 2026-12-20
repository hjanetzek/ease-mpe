# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""A minimal host embedding ease-mpe (doc/EMBEDDING.md): its own QQmlApplicationEngine with the
EaseMpe module on the import path, an Instrument with its own MIDI output (printing the calls),
and the KeyGrid in the host's window with the host's theme bound to the grid's EaseTheme. No
settings bar: the host sets what it wants through the instrument.

    python3 examples/embed_minimal.py                  # play with the mouse or fingers
    QT_QPA_PLATFORM=offscreen python3 examples/embed_minimal.py --demo --screenshot /tmp/embed.png

(With ease_mpe installed, or PYTHONPATH pointing at the checkout.) --demo plays a few touches
through the grid's touch slots, prints what the output got and quits.
"""

import argparse
import json
import os
import sys

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6 import QtQuick  # noqa: F401 - the root object as a QQuickWindow (grabWindow)

import ease_mpe
from ease_mpe import Instrument, MidiOut, Settings
from ease_mpe.qt_bridge import EaseBridge

# The host's QML: its own theme object (zynthian has its Theme singleton), a header of its own,
# and the KeyGrid with the theme's values bound to the grid's EaseTheme.
HOST_QML = b"""
import QtQuick
import EaseMpe

Window {
    id: window
    width: 800
    height: 480
    visible: true
    color: hostTheme.background
    title: "embed_minimal"

    QtObject {
        id: hostTheme
        property color background: "#000000"
        property color panel: "#3a424d"
        property color select: "#ff0000"
        property color text: "#ffffff"
        property color marker: "#ffff00"
        property string textFamily: "sans"
        property real fingerPx: 44
        property bool multitouch: true
    }

    Rectangle {
        id: header
        anchors.left: parent.left
        anchors.right: parent.right
        height: hostTheme.fingerPx
        color: hostTheme.panel
        Text {
            anchors.verticalCenter: parent.verticalCenter
            x: 12
            text: "Host screen: " + host.zoneText
            color: hostTheme.text
            font.family: hostTheme.textFamily
            font.pixelSize: 16
        }
    }

    KeyGrid {
        objectName: "keyGrid"
        engine: host.bridge
        anchors.top: header.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        multitouch: hostTheme.multitouch
        theme: EaseTheme {
            background: hostTheme.background
            tonic: hostTheme.select
            inScale: hostTheme.panel
            held: hostTheme.marker
            marker: hostTheme.marker
            text: hostTheme.text
            fontFamily: hostTheme.textFamily
            touchTarget: hostTheme.fingerPx
        }
        onTouchPressed: (id, x, y) => host.pressed(id)
    }
}
"""


class PrintingOut(MidiOut):
    """A host's output: semantic calls printed (a real host calls its MIDI API here); raw messages
    (RPNs come as CCs, so only what has no method of its own) as hex."""

    def __init__(self):
        self.count = 0

    def _print(self, text):
        self.count += 1
        print(f"out: {text}", flush=True)

    def note_on(self, chan, note, velocity):
        self._print(f"note_on chan={chan} note={note} velocity={velocity}")

    def note_off(self, chan, note, velocity=64):
        self._print(f"note_off chan={chan} note={note}")

    def pitch_bend(self, chan, value):
        self._print(f"pitch_bend chan={chan} value={value}")

    def cc(self, chan, controller, value):
        self._print(f"cc chan={chan} cc={controller} value={value}")

    def channel_pressure(self, chan, value):
        self._print(f"channel_pressure chan={chan} value={value}")

    def raw(self, data):
        self._print(f"raw {data.hex(' ')}")


class Host(QObject):
    """What the host shows to its QML: the bridge and a text of its own."""

    zoneChanged = Signal()

    def __init__(self, instrument):
        super().__init__()
        self.instrument = instrument
        self._bridge = EaseBridge(instrument, self)
        self._bridge.settingsChanged.connect(self.zoneChanged)

    @Property(QObject, constant=True)
    def bridge(self):
        return self._bridge

    @Property(str, notify=zoneChanged)
    def zoneText(self):
        return self._bridge.zoneText

    @Slot(int)
    def pressed(self, touch_id):
        print(f"host: touch {touch_id} pressed", flush=True)


def demo(host, app, screenshot, window):
    """A few touches through the grid's slots (as KeyGrid calls them), then quit."""
    bridge = host.bridge
    inst = host.instrument
    g = inst.grid

    def at(col, row, fx=0.5):
        return (col + fx) / g.columns, 1 - (row + 0.5) / g.rows

    steps = [
        lambda: bridge.touchDown(1, *at(2, 1)),
        lambda: bridge.touchDown(2, *at(5, 2)),
        lambda: bridge.touchMove(1, *at(2, 1, 1.2)),
        lambda: inst.apply_channel_mode({"mode": "channel", "master": None, "members": [], "channel": 3, "shared": {}},
                                         send_config=False),
        lambda: bridge.touchDown(3, *at(4, 0)),
        lambda: None,
    ]

    def finish():
        if screenshot:
            window.grabWindow().save(screenshot)
            print(f"screenshot: {screenshot}", flush=True)
        bridge.touchUp(3, 0, 0)
        print("zone:", json.dumps(inst.zone()), flush=True)
        print("state:", json.dumps(inst.to_dict()), flush=True)
        app.quit()

    def run(i=0):
        if i < len(steps):
            steps[i]()
            QTimer.singleShot(60, lambda: run(i + 1))
        else:
            QTimer.singleShot(100, finish)

    QTimer.singleShot(200, run)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--demo", action="store_true", help="play a few touches, print, quit")
    p.add_argument("--screenshot", help="with --demo: grab the window to this PNG")
    p.add_argument("--size", default="800x480")
    args = p.parse_args(argv)

    app = QGuiApplication(sys.argv[:1])
    out = PrintingOut()
    instrument = Instrument(out, Settings().updated(columns=8, rows=5, scale="dorian", tonic="D"))
    instrument.start()
    host = Host(instrument)

    engine = QQmlApplicationEngine()
    engine.addImportPath(ease_mpe.qml_import_path())
    engine.rootContext().setContextProperty("host", host)
    engine.loadData(HOST_QML)
    if not engine.rootObjects():
        print("embed_minimal: the QML did not load", file=sys.stderr)
        return 1
    window = engine.rootObjects()[0]
    w, h = (int(v) for v in args.size.split("x"))
    window.setWidth(w)
    window.setHeight(h)
    if args.demo:
        demo(host, app, args.screenshot, window)
    code = app.exec()
    instrument.stop()
    print(f"messages: {out.count}", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
