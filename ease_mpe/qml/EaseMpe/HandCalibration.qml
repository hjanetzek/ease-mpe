// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The hands' calibration over the playing surface (README "Hands", ease_mpe/calibration.py):
// shown while engine.calibration.active. It asks for the little finger, the middle finger and the
// thumb of one hand, shows the three touches with the finger each was taken for, the hand derived
// from them (five dashed fields, surface units: pixels = units * height) and a progress ring
// while they hold still; the hand (auto, right, left) and Cancel at the top. The touches don't
// stop here: they reach the surface below (or the native engine reads them), which plays nothing
// while the calibration runs.

import QtQuick
import QtQuick.Controls
import QtQuick.Shapes

Item {
    id: overlay
    required property QtObject engine
    property QtObject theme: EaseTheme {}
    readonly property var cal: engine.calibration
    readonly property real unit: height
    readonly property var fingers: cal.fingers || []
    readonly property var fields: cal.fields || []
    visible: cal.active === true

    function fingerName(f) {
        return f === "little" ? "Little" : f === "middle" ? "Middle" : f === "thumb" ? "Thumb" : ""
    }

    Rectangle {
        anchors.fill: parent
        color: "#c0121316"
    }

    // The derived hand: its five fields, dashed
    Repeater {
        model: overlay.fields
        delegate: Shape {
            id: field
            required property var modelData
            x: modelData.cx * overlay.unit
            y: modelData.cy * overlay.unit
            rotation: modelData.angle * 180 / Math.PI
            transformOrigin: Item.TopLeft
            preferredRendererType: Shape.CurveRenderer
            ShapePath {
                strokeWidth: 2
                strokeColor: overlay.theme.held
                strokeStyle: ShapePath.DashLine
                dashPattern: [4, 3]
                fillColor: "#18f2c14e"
                PathAngleArc {
                    radiusX: field.modelData.rx * overlay.unit
                    radiusY: field.modelData.ry * overlay.unit
                    startAngle: 0; sweepAngle: 360
                }
            }
        }
    }

    // The touches, named by the finger each was taken for
    Repeater {
        model: overlay.fingers
        delegate: Item {
            id: finger
            required property var modelData
            readonly property real r: Math.max(overlay.theme.markerMin, overlay.unit * 0.05)
            x: modelData.x * overlay.width
            y: modelData.y * overlay.height
            Rectangle {
                x: -finger.r / 2
                y: -finger.r / 2
                width: finger.r
                height: finger.r
                radius: width / 2
                color: "transparent"
                border.width: 3
                border.color: overlay.theme.marker
            }
            Text {
                x: finger.r / 2 + 4
                y: -finger.r / 2 - height
                text: overlay.fingerName(finger.modelData.finger)
                color: overlay.theme.text
                font.family: overlay.theme.fontFamily
                font.pixelSize: overlay.theme.fontSize
                style: Text.Outline
                styleColor: "#000000"
            }
        }
    }

    // The hold's progress: a ring around the three touches' centre
    Shape {
        id: ring
        objectName: "calibrationRing"
        visible: overlay.fingers.length === 3 && overlay.cal.phase === "holding"
        readonly property real cx: overlay.fingers.length === 3
                                   ? (overlay.fingers[0].x + overlay.fingers[1].x + overlay.fingers[2].x) / 3 * overlay.width : 0
        readonly property real cy: overlay.fingers.length === 3
                                   ? (overlay.fingers[0].y + overlay.fingers[1].y + overlay.fingers[2].y) / 3 * overlay.height : 0
        readonly property real r: Math.max(30, overlay.unit * 0.06)
        anchors.fill: parent
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeWidth: 8
            strokeColor: overlay.theme.ringScale
            fillColor: "transparent"
            PathAngleArc { centerX: ring.cx; centerY: ring.cy; radiusX: ring.r; radiusY: ring.r; startAngle: 0; sweepAngle: 360 }
        }
        ShapePath {
            strokeWidth: 8
            strokeColor: overlay.theme.held
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            PathAngleArc {
                centerX: ring.cx; centerY: ring.cy; radiusX: ring.r; radiusY: ring.r
                startAngle: -90; sweepAngle: 360 * (overlay.cal.progress || 0)
            }
        }
    }

    // The instructions, the hand and Cancel
    Rectangle {
        id: panel
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        anchors.topMargin: 8
        width: Math.min(parent.width - 16, column.implicitWidth + 24)
        height: column.implicitHeight + 16
        radius: 8
        color: overlay.theme.bar
        border.color: overlay.theme.padEdge
        Column {
            id: column
            anchors.centerIn: parent
            spacing: 6
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                width: Math.min(implicitWidth, overlay.width - 40)
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                text: "Calibrate: place the little finger, the middle finger and the thumb of "
                      + (overlay.cal.choice === "left" ? "your left hand" : overlay.cal.choice === "right"
                         ? "your right hand" : "one hand") + " on the screen and hold still"
                color: overlay.theme.text
                font.family: overlay.theme.fontFamily
                font.pixelSize: overlay.theme.fontSize + 2
            }
            Text {
                objectName: "calibrationStatus"
                anchors.horizontalCenter: parent.horizontalCenter
                text: {
                    var c = overlay.cal
                    if (c.phase === "holding")
                        return "Hold still … " + Math.round(100 * (c.progress || 0)) + " %   " + (c.hand || "")
                               + " hand, fingertips " + Number(c.pitch_mm || 0).toFixed(1) + " mm apart, turned "
                               + Number(c.rotate || 0).toFixed(0) + "°"
                    return (c.touches || 0) + " of 3 fingers down"
                }
                color: overlay.theme.textDim
                font.family: overlay.theme.fontFamily
                font.pixelSize: overlay.theme.fontSize
            }
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 6
                Repeater {
                    model: ["auto", "right", "left"]
                    delegate: Button {
                        required property string modelData
                        objectName: "calibrationHand_" + modelData
                        height: overlay.theme.touchTarget
                        text: modelData === "auto" ? "Either hand" : modelData === "right" ? "Right hand" : "Left hand"
                        checkable: true
                        checked: overlay.cal.choice === modelData
                        font.pixelSize: overlay.theme.fontSize
                        onClicked: overlay.engine.startCalibration(modelData)
                    }
                }
                Button {
                    objectName: "calibrationCancel"
                    height: overlay.theme.touchTarget
                    text: "Cancel"
                    font.pixelSize: overlay.theme.fontSize
                    onClicked: overlay.engine.cancelCalibration()
                }
            }
        }
    }
}
