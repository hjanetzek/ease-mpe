// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// A cell of the keygrid: coloured by its scale role (tonic, in scale, out of scale) and lit while
// it is held or its note sounds. A hidden cell (out of scale, hidden) is drawn empty. It takes no
// input: KeyGrid's touch area covers all cells.

import QtQuick

Rectangle {
    id: cell
    required property var info
    required property string lit
    property QtObject colors
    property real gap: 2
    readonly property bool shown: info.visible

    color: "transparent"

    Rectangle {
        anchors.fill: parent
        anchors.margins: cell.gap
        radius: Math.min(width, height) * 0.08
        visible: cell.shown
        color: cell.colors.cellColor(cell.info.role, cell.lit)
        border.width: cell.lit === "held" ? 2 : 0
        border.color: "#ffffff"
        Behavior on color { ColorAnimation { duration: 60 } }

        Text {
            anchors.left: parent.left
            anchors.bottom: parent.bottom
            anchors.margins: Math.max(3, parent.height * 0.06)
            text: cell.info.name
            color: cell.lit !== "" ? "#1a1a1a" : (cell.info.role === "outside" ? cell.colors.textDim : cell.colors.text)
            font.pixelSize: Math.max(9, Math.min(parent.width, parent.height) * 0.2)
            font.bold: cell.info.role === "tonic"
        }
    }
}
