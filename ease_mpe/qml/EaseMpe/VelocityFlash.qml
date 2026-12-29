// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The velocity of a strike (ExpressionRings): a ring around the landing point, its radius the
// Note On velocity (0..127 up to maxRadius), with the value, fading out in 700 ms and then gone.
// One object per strike (the surfaces create it as a new touch appears).

import QtQuick

Item {
    id: flash
    required property QtObject theme
    property real cx: 0
    property real cy: 0
    property real maxRadius: 100
    property int velocity: 0
    property bool labels: true
    readonly property real r: Math.max(2, velocity / 127 * maxRadius)

    Rectangle {
        x: flash.cx - flash.r
        y: flash.cy - flash.r
        width: 2 * flash.r
        height: width
        radius: flash.r
        antialiasing: !flash.theme.simple
        color: "transparent"
        border.width: 3
        border.color: flash.theme.velocityRing
    }
    Text {
        visible: flash.labels
        x: flash.cx - width / 2
        y: flash.cy + flash.r + 2
        text: "vel " + flash.velocity
        color: flash.theme.velocityRing
        font.family: flash.theme.fontFamily
        font.pixelSize: flash.theme.markerTextSize
        style: Text.Outline
        styleColor: "#000000"
    }
    NumberAnimation on opacity {
        from: 1; to: 0; duration: 700; easing.type: Easing.InQuad
        onFinished: flash.destroy()
    }
}
