// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// A touch on the keygrid: a ring at the finger, the line from its touch-down point (the slide),
// a bar for the bend (right: up, left: down) and the bend in semitones and the CC74 value; with
// showRings the expression rings around the finger (ExpressionRings: up to a cell's size, the
// bend's half turn 2 semitones). info null: hidden (KeyGrid's pool of markers).

import QtQuick

Item {
    id: marker
    property var info: null
    required property QtObject theme
    property real gridWidth: 1
    property real gridHeight: 1
    property real cellWidth: 1
    property real cellHeight: cellWidth
    property var settings: ({})
    property bool showRings: true
    property bool showRingLabels: true
    readonly property real px: info ? info.x * gridWidth : 0
    readonly property real py: info ? info.y * gridHeight : 0
    readonly property real px0: info ? info.x0 * gridWidth : 0
    readonly property real py0: info ? info.y0 * gridHeight : 0
    readonly property real bend: info ? info.bend_semitones : 0
    readonly property real ring: Math.max(theme.markerMin, cellWidth * 0.45)
    visible: info !== null

    // The expression sent, around the finger (a cell's size at most: twice its half)
    ExpressionRings {
        objectName: "expressionRings"
        visible: marker.showRings && marker.info !== null
        info: marker.showRings ? marker.info : null  // hidden: its bindings don't follow the touch
        settings: marker.settings
        theme: marker.theme
        cx: marker.px
        cy: marker.py
        maxRadius: Math.min(marker.cellWidth, marker.cellHeight)
        inner: marker.ring / 2
        bendSpan: 2
        labels: marker.showRingLabels
    }

    // The trail from the touch-down point
    Rectangle {
        readonly property real dx: marker.px - marker.px0
        readonly property real dy: marker.py - marker.py0
        x: marker.px0
        y: marker.py0 - height / 2
        width: Math.sqrt(dx * dx + dy * dy)
        height: 3
        radius: marker.theme.simple ? 0 : 1.5
        color: marker.theme.marker
        opacity: 0.5
        transformOrigin: Item.Left
        rotation: Math.atan2(dy, dx) * 180 / Math.PI
    }
    Rectangle {
        x: marker.px0 - 4
        y: marker.py0 - 4
        width: 8
        height: 8
        radius: 4
        antialiasing: !marker.theme.simple
        color: marker.theme.marker
        opacity: 0.6
    }
    // The ring at the finger
    Rectangle {
        x: marker.px - width / 2
        y: marker.py - height / 2
        width: marker.ring
        height: marker.ring
        radius: width / 2
        antialiasing: !marker.theme.simple
        color: "transparent"
        border.width: 3
        border.color: marker.info && marker.info.stolen ? marker.theme.markerStolen : marker.theme.marker
    }
    // The bend bar under the ring: one cell width per semitone, clamped to ±1.5 cells
    Rectangle {
        readonly property real len: Math.max(-1.5, Math.min(1.5, marker.bend)) * marker.cellWidth
        x: len >= 0 ? marker.px : marker.px + len
        y: marker.py + marker.ring / 2 + 4
        width: Math.max(2, Math.abs(len))
        height: 6
        radius: marker.theme.simple ? 0 : 3
        color: marker.bend >= 0 ? marker.theme.bendUp : marker.theme.bendDown
    }
    // The values (the rings' labels show them instead)
    Text {
        visible: !(marker.showRings && marker.showRingLabels)
        x: marker.px + marker.ring / 2 + 4
        y: marker.py - marker.ring / 2 - height
        text: !visible || !marker.info ? "" : (marker.bend >= 0 ? "+" : "") + marker.bend.toFixed(2) + " st  CC74 " + marker.info.timbre
        color: marker.theme.text
        font.family: marker.theme.fontFamily
        font.pixelSize: marker.theme.markerTextSize
        style: Text.Outline
        styleColor: "#000000"
    }
}
