// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// A cell of the keygrid: coloured by its scale role (tonic, in scale, out of scale) and lit while
// it is held or its note sounds (the rich look, theme.simple false: rounded, outlined while held,
// the colour fading). A hidden cell (out of scale, hidden) is drawn empty. It takes no
// input: KeyGrid's touch area covers all cells.

import QtQuick

Item {
    id: cell
    required property var info
    required property string lit
    required property QtObject theme
    property real gap: 2
    property bool showName: true
    readonly property bool shown: info.visible

    Rectangle {
        anchors.fill: parent
        anchors.margins: cell.gap
        radius: Math.min(width, height) * cell.theme.cellRadius
        visible: cell.shown
        color: cell.theme.cellColor(cell.info.role, cell.lit)
        border.width: cell.lit === "held" && !cell.theme.simple ? 2 : 0
        border.color: cell.theme.marker
        Behavior on color { enabled: !cell.theme.simple; ColorAnimation { duration: 60 } }

        Text {
            visible: cell.showName
            anchors.left: parent.left
            anchors.bottom: parent.bottom
            anchors.margins: Math.max(3, parent.height * 0.06)
            text: cell.info.name
            color: cell.lit !== "" ? cell.theme.textOnLit : (cell.info.role === "outside" ? cell.theme.textDim : cell.theme.text)
            font.family: cell.theme.fontFamily
            font.pixelSize: Math.max(cell.theme.cellLabelMin, Math.min(parent.width, parent.height) * cell.theme.cellLabelScale)
            font.bold: cell.info.role === "tonic"
        }
    }
}
