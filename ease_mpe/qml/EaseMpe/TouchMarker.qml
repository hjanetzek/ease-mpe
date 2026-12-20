// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// A touch on the keygrid: a ring at the finger, the line from its touch-down point (the slide),
// a bar for the bend (right: up, left: down) and the bend in semitones and the CC74 value.

import QtQuick

Item {
    id: marker
    required property var info
    required property QtObject theme
    property real gridWidth: 1
    property real gridHeight: 1
    property real cellWidth: 1
    readonly property real px: info.x * gridWidth
    readonly property real py: info.y * gridHeight
    readonly property real px0: info.x0 * gridWidth
    readonly property real py0: info.y0 * gridHeight
    readonly property real ring: Math.max(theme.markerMin, cellWidth * 0.45)

    // The trail from the touch-down point
    Rectangle {
        readonly property real dx: marker.px - marker.px0
        readonly property real dy: marker.py - marker.py0
        x: marker.px0
        y: marker.py0 - height / 2
        width: Math.sqrt(dx * dx + dy * dy)
        height: 3
        radius: 1.5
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
        color: "transparent"
        border.width: 3
        border.color: marker.info.stolen ? marker.theme.markerStolen : marker.theme.marker
    }
    // The bend bar under the ring: one cell width per semitone, clamped to ±1.5 cells
    Rectangle {
        readonly property real len: Math.max(-1.5, Math.min(1.5, marker.info.bend_semitones)) * marker.cellWidth
        x: len >= 0 ? marker.px : marker.px + len
        y: marker.py + marker.ring / 2 + 4
        width: Math.max(2, Math.abs(len))
        height: 6
        radius: 3
        color: marker.info.bend_semitones >= 0 ? marker.theme.bendUp : marker.theme.bendDown
    }
    Text {
        x: marker.px + marker.ring / 2 + 4
        y: marker.py - marker.ring / 2 - height
        text: (marker.info.bend_semitones >= 0 ? "+" : "") + marker.info.bend_semitones.toFixed(2) + " st  CC74 " + marker.info.timbre
        color: marker.theme.text
        font.family: marker.theme.fontFamily
        font.pixelSize: marker.theme.markerTextSize
        style: Text.Outline
        styleColor: "#000000"
    }
}
