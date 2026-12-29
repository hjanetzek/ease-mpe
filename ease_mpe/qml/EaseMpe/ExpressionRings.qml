// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The expression a touch sends, as rings around the finger (PadSurface, TouchMarker): one per
// dimension that goes out on the touch's channel, its radius the value (0..127 up to maxRadius,
// twice the distance indicator's largest: two pad radii, a cell on the keygrid), on a faint
// circle at maxRadius (the scale):
//
//   Z (theme.zRing)          the expression mapping's value (expression.py; z_source on), in
//                            its target: channel pressure, CC74 or z_cc ("Z", "Z→CC74", "Z→CC2")
//   CC74 (theme.timbreRing)  the timbre (the pads' distance, the keygrid's Y), unless Z sends it
//   CC (theme.ccRing)        the extra controller: the pads' angle (pad_angle_cc), unless Z sends it
//   bend (theme.bendRing)    an arc on the scale circle from the top, clockwise up, a half turn
//                            for bendSpan semitones (clamped); only while bending and bendOn
//
// The velocity's flash at the strike is VelocityFlash (one object per strike, the surfaces).
// A label next to each ring's edge ("Z 87", "CC74 64", "+0.25 st") unless labels is false.
// Plain Rectangles (antialiased in the rich look only: theme.simple false) and one Shape for the
// arc; nothing is created per frame.
//
// Properties: info (a touch of engine.touches, or null: hidden), settings (engine.settings, for
// the Z mapping and the CC numbers), theme, cx / cy (the finger, px), maxRadius, inner (the
// finger ring's radius: labels stay outside it), bendOn, bendSpan, labels; timbreLabel, ccLabel,
// zLabel: the rings' names where a pad sends other controllers (the thunder's: "CC102", "X CC16";
// "" the defaults).

import QtQuick
import QtQuick.Shapes

Item {
    id: rings
    property var info: null
    property var settings: ({})
    required property QtObject theme
    property real cx: 0
    property real cy: 0
    property real maxRadius: 100
    property real inner: 14
    property bool bendOn: true
    property real bendSpan: 2
    property bool labels: true
    property string timbreLabel: "CC74"
    property string ccLabel: ""
    property string zLabel: ""

    readonly property bool zOn: settings.z_source !== undefined && settings.z_source !== "off"
    readonly property string zTarget: settings.z_target || "pressure"
    readonly property int zValue: info && info.z !== null && info.z !== undefined ? info.z : -1
    readonly property bool zShown: zOn && zValue >= 0
    readonly property int timbreValue: info && !(zShown && zTarget === "timbre" && zLabel === "") ? info.timbre : -1
    readonly property int ccValue: info && info.extra !== null && info.extra !== undefined
                                   && !(zShown && zTarget === "cc" && zLabel === "") ? info.extra : -1
    readonly property int ccNumber: settings.pad_angle_cc !== undefined && settings.pad_angle_cc !== null
                                    ? settings.pad_angle_cc : -1
    readonly property real bendSt: info ? info.bend_semitones : 0
    readonly property bool bendShown: info !== null && bendOn && Math.abs(bendSt) > 0.005
    readonly property bool stolen: info ? info.stolen === true : false
    readonly property string zName: zLabel !== "" ? zLabel
                                    : zTarget === "timbre" ? "Z→CC74" : zTarget === "cc" ? "Z→CC" + settings.z_cc : "Z"

    visible: info !== null
    opacity: stolen ? 0.4 : 1

    function radius(value) { return Math.max(2, value / 127 * maxRadius) }

    component Ring: Rectangle {
        property real value: -1
        property color tint: "white"
        visible: value >= 0
        width: 2 * rings.radius(Math.max(0, value))
        height: width
        x: rings.cx - width / 2
        y: rings.cy - height / 2
        radius: width / 2
        antialiasing: !rings.theme.simple
        color: "transparent"
        border.width: 2
        border.color: tint
    }
    // A value next to its ring: at the ring's edge (at least just outside the finger ring) in
    // the direction angle (degrees, clockwise from the right), on the outer side of the point
    component RingLabel: Text {
        property real r: 0
        property real angle: 0
        readonly property real at: Math.max(r, rings.inner) + 3
        readonly property real ax: Math.cos(angle * Math.PI / 180)
        readonly property real ay: Math.sin(angle * Math.PI / 180)
        visible: rings.labels && text !== ""
        x: rings.cx + ax * at + (ax >= -0.01 ? 0 : -width)
        y: rings.cy + ay * at - height / 2 + ay * height / 2
        color: rings.theme.text
        font.family: rings.theme.fontFamily
        font.pixelSize: rings.theme.markerTextSize
        style: Text.Outline
        styleColor: "#000000"
    }

    // The scale: the largest value's circle
    Rectangle {
        width: 2 * rings.maxRadius
        height: width
        x: rings.cx - rings.maxRadius
        y: rings.cy - rings.maxRadius
        radius: rings.maxRadius
        antialiasing: !rings.theme.simple
        color: "transparent"
        border.width: 1
        border.color: rings.theme.ringScale
    }
    Ring { objectName: "zRing"; value: rings.zShown ? rings.zValue : -1; tint: rings.theme.zRing }
    Ring { objectName: "timbreRing"; value: rings.timbreValue; tint: rings.theme.timbreRing }
    Ring { objectName: "ccRing"; value: rings.ccValue; tint: rings.theme.ccRing }

    // The bend: an arc on the scale circle from the top, clockwise for up
    Shape {
        id: bendArc
        objectName: "bendArc"
        visible: rings.bendShown
        readonly property real sweep: Math.max(-1, Math.min(1, rings.bendSt / Math.max(0.01, rings.bendSpan))) * 180
        ShapePath {
            strokeWidth: 5
            strokeColor: rings.theme.bendRing
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            PathAngleArc {
                centerX: rings.cx; centerY: rings.cy
                radiusX: rings.maxRadius; radiusY: rings.maxRadius
                startAngle: -90
                sweepAngle: bendArc.sweep
            }
        }
    }

    RingLabel {
        r: rings.radius(rings.zValue); angle: -50
        text: rings.zShown ? rings.zName + " " + rings.zValue : ""
        color: rings.theme.zRing
    }
    RingLabel {
        r: rings.radius(rings.timbreValue); angle: 0
        text: rings.timbreValue >= 0 ? rings.timbreLabel + " " + rings.timbreValue : ""
        color: rings.theme.timbreRing
    }
    RingLabel {
        r: rings.radius(rings.ccValue); angle: 50
        text: rings.ccValue >= 0 ? (rings.ccLabel !== "" ? rings.ccLabel : rings.ccNumber >= 0 ? "CC" + rings.ccNumber : "CC")
                                   + " " + rings.ccValue : ""
        color: rings.theme.ccRing
    }
    RingLabel {
        r: rings.maxRadius; angle: -90
        x: rings.cx - width / 2
        text: rings.bendShown ? (rings.bendSt >= 0 ? "+" : "") + rings.bendSt.toFixed(2) + " st" : ""
        color: rings.theme.bendRing
    }
}
