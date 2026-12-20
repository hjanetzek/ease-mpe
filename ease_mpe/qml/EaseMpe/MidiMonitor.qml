// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The MIDI monitor (adapted from drivenbymoss-rust sim_common/qml/SimCommon/MidiMonitor.qml):
// engine.logLines, sent messages yellow.

import QtQuick
import QtQuick.Controls

Rectangle {
    id: monitor
    required property QtObject engine
    property QtObject theme: EaseTheme {}
    visible: engine.monitorVisible
    color: Qt.darker(theme.background, 1.1)
    ListView {
        anchors.fill: parent
        anchors.margins: 4
        anchors.rightMargin: 90
        clip: true
        model: monitor.engine.logLines
        delegate: Text {
            required property string modelData
            text: modelData
            color: modelData.indexOf("->") >= 0 ? Qt.lighter(monitor.theme.sounding, 1.5) : monitor.theme.textDim
            font.family: "monospace"
            font.pixelSize: 11
        }
        onCountChanged: positionViewAtEnd()
    }
    Button {
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 4
        width: 80
        height: monitor.theme.touchTarget
        text: "Clear"
        onClicked: monitor.engine.clearLog()
    }
}
