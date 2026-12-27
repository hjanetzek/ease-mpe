// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The standalone settings bar above the grid, off the playing surface: what is played (keygrid,
// drums, handpan, hands, thunder, the remote grid: its client, state, title, slide, labels,
// size, and its screen, controls and arc shown when it has them;
// per surface its own settings, the thunder's preset, feather bend
// and hit areas, the handpan's and the hands' hit areas, the
// hands' notes, rows, row spacing, size, rotation, gap and fan, their calibration, the pads'
// curve and timbre margin); the
// keygrid's scale, tonic, layout, row offset (and its unit), the Y mode, the octave, the MIDI mode,
// out-of-scale cells shown or hidden, snap; the tuning (every surface: the retuning of the 12 keys,
// its root, the cents on the labels); the glide steps (the grid, the magnet, the slew); the
// touches' expression rings and their values. The
// controls wrap into more rows on narrow windows; every one is at least theme.touchTarget high. The
// gear (or key S) folds it to a thin strip (tap it to open); a window too small for the bar and the
// grid lays it over the grid (Main.qml). "Debug" (key D) shows the touch debug view. A host can
// leave the bar out and set the same settings through engine.set / engine.apply.

import QtQuick
import QtQuick.Controls

Rectangle {
    id: bar
    required property QtObject engine
    property QtObject theme: EaseTheme {}
    readonly property var s: engine.settings
    readonly property bool keygrid: s.surface === "keygrid"
    readonly property bool drums: s.surface === "drums"
    readonly property bool handpan: s.surface === "handpan"
    readonly property bool hands: s.surface === "hands"
    readonly property bool thunder: s.surface === "thunder"
    readonly property bool grid: s.surface === "grid"
    readonly property bool open: engine.settingsVisible
    readonly property real target: theme.touchTarget
    readonly property real openHeight: flow.implicitHeight + 8
    readonly property real foldedHeight: Math.round(target / 2)
    height: open ? openHeight : foldedHeight
    color: theme.bar
    clip: true

    component Label: Text {
        color: bar.theme.textDim
        font.family: bar.theme.fontFamily
        font.pixelSize: bar.theme.fontSize
        height: bar.target
        verticalAlignment: Text.AlignVCenter
    }
    component Group: Row {
        spacing: 6
        height: bar.target
    }
    component Box: ComboBox {
        height: bar.target
        font.pixelSize: bar.theme.fontSize
    }
    component Btn: Button {
        height: bar.target
        width: Math.max(bar.target, contentItem.implicitWidth + 24)
        font.pixelSize: bar.theme.fontSize
    }

    // Folded: a strip with the handle, the whole width is the target
    MouseArea {
        anchors.fill: parent
        visible: !bar.open
        onClicked: bar.engine.settingsVisible = true
        Rectangle {
            anchors.centerIn: parent
            width: 60
            height: 4
            radius: 2
            color: bar.theme.textDim
        }
    }

    Flow {
        id: flow
        visible: bar.open
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 4
        anchors.leftMargin: 8
        anchors.rightMargin: 8
        spacing: 6

        Group {
            Label { text: "Play" }
            Box {
                objectName: "surfaceBox"
                model: bar.engine.surfaceNames
                currentIndex: model.indexOf(bar.s.surface)
                onActivated: (i) => bar.engine.set("surface", model[i])
                width: 120
            }
        }
        // The remote grid: the client (auto: the first alive; the ones found), its state and
        // title, sliding (a finger moving onto another key presses it), the labels, the size
        // asked of the client
        Group {
            visible: bar.grid
            Label { text: "Client" }
            Box {
                objectName: "gridClientBox"
                model: ["auto"].concat(bar.engine.grid.clients.filter((c) => c !== "auto"))
                currentIndex: model.indexOf(bar.s.grid_client)
                displayText: bar.s.grid_client
                onActivated: (i) => bar.engine.set("grid_client", model[i])
                width: 140
            }
            Label {
                objectName: "gridStatus"
                text: bar.engine.grid.status === "ready"
                      ? bar.engine.grid.clientLabel + (bar.engine.grid.clientTitle !== "" ? " (" + bar.engine.grid.clientTitle + ")" : "")
                      : bar.engine.grid.statusText
                color: bar.engine.grid.status === "ready" ? bar.theme.text : bar.theme.textDim
            }
            Label {
                objectName: "gridTitle"
                visible: bar.engine.grid.title !== ""
                text: "· " + bar.engine.grid.title
                color: bar.theme.text
            }
        }
        Group {
            visible: bar.grid
            CheckBox {
                objectName: "gridSlideBox"
                text: "Slide"
                height: bar.target
                checked: bar.s.grid_slide
                onToggled: bar.engine.set("grid_slide", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
            CheckBox {
                objectName: "gridLabelsBox"
                text: "Labels"
                height: bar.target
                checked: bar.s.grid_labels
                onToggled: bar.engine.set("grid_labels", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
            Label { text: "Size" }
            Box {
                objectName: "gridSizeBox"
                model: bar.engine.grid.sizes
                currentIndex: model.indexOf(bar.s.grid_size)
                onActivated: (i) => bar.engine.set("grid_size", model[i])
                width: 100
            }
        }
        // The client's other parts, each when it has them: its screen, its buttons and knobs,
        // its arc (a part hidden lets go of what it holds)
        Group {
            visible: bar.grid && (bar.engine.grid.hasDisplay || bar.engine.grid.hasControls || bar.engine.grid.hasArc)
            CheckBox {
                objectName: "gridScreenBox"
                visible: bar.engine.grid.hasDisplay
                text: "Screen"
                height: bar.target
                checked: bar.s.grid_screen
                onToggled: bar.engine.set("grid_screen", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
            CheckBox {
                objectName: "gridControlsBox"
                visible: bar.engine.grid.hasControls
                text: "Controls"
                height: bar.target
                checked: bar.s.grid_controls
                onToggled: bar.engine.set("grid_controls", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
            CheckBox {
                objectName: "gridArcBox"
                visible: bar.engine.grid.hasArc
                text: "Arc"
                height: bar.target
                checked: bar.s.grid_arc
                onToggled: bar.engine.set("grid_arc", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
        }
        // The drums: the grid's size and the pads' shape
        Group {
            visible: bar.drums
            Label { text: "Pads" }
            SpinBox {
                from: 1; to: 16
                value: bar.s.drum_columns
                onValueModified: bar.engine.set("drum_columns", value)
                width: 110; height: bar.target
                font.pixelSize: bar.theme.fontSize
            }
            Label { text: "×" }
            SpinBox {
                from: 1; to: 16
                value: bar.s.drum_rows
                onValueModified: bar.engine.set("drum_rows", value)
                width: 110; height: bar.target
                font.pixelSize: bar.theme.fontSize
            }
            Box {
                model: bar.engine.drumShapes
                currentIndex: model.indexOf(bar.s.drum_shape)
                onActivated: (i) => bar.engine.set("drum_shape", model[i])
                width: 112
            }
        }
        // The handpan: the scale and a transposition
        Group {
            visible: bar.handpan
            Label { text: "Scale" }
            Box {
                model: bar.engine.handpanScales
                currentIndex: model.indexOf(bar.s.handpan_scale)
                displayText: currentIndex < 0 ? bar.s.handpan_scale : currentText
                onActivated: (i) => bar.engine.set("handpan_scale", model[i])
                width: 170
            }
            Label { text: "Transpose" }
            SpinBox {
                from: -12; to: 12
                value: bar.s.handpan_transpose
                onValueModified: bar.engine.set("handpan_transpose", value)
                width: 120; height: bar.target
                font.pixelSize: bar.theme.fontSize
            }
        }
        // The handpan's hit areas: their size (in the fields' radii), outlined; the pan filled
        Group {
            visible: bar.handpan
            Label { text: "Hit" }
            Box {
                readonly property var values: [1.0, 1.2, 1.35, 1.5, 1.75, 2.0]
                model: values.map((v) => "×" + v.toFixed(2))
                currentIndex: values.indexOf(bar.s.handpan_hit_scale)
                displayText: "×" + Number(bar.s.handpan_hit_scale).toFixed(2)
                onActivated: (i) => bar.engine.set("handpan_hit_scale", values[i])
                width: 100
            }
            CheckBox {
                text: "Areas"
                height: bar.target
                checked: bar.s.handpan_show_hit
                onToggled: bar.engine.set("handpan_show_hit", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
            CheckBox {
                text: "Fill"
                height: bar.target
                checked: bar.s.handpan_fill
                onToggled: bar.engine.set("handpan_fill", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
        }
        // The hands: the notes' assignment, the rows and their spacing
        Group {
            visible: bar.hands
            Label { text: "Notes" }
            Box {
                objectName: "handsAssignBox"
                model: bar.engine.handsAssigns
                currentIndex: model.indexOf(bar.s.hands_assign)
                onActivated: (i) => bar.engine.set("hands_assign", model[i])
                width: 170
            }
            Label { text: "Rows" }
            SpinBox {
                objectName: "handsRowsBox"
                from: 1; to: 4
                value: bar.s.hands_rows
                onValueModified: bar.engine.set("hands_rows", value)
                width: 110; height: bar.target
                font.pixelSize: bar.theme.fontSize
            }
            Label { text: "+" }
            Box {
                objectName: "handsRowOffsetBox"
                model: bar.engine.handsRowOffsets
                currentIndex: model.indexOf(bar.s.hands_row_offset)
                displayText: currentIndex < 0 ? bar.s.hands_row_offset : currentText
                onActivated: (i) => bar.engine.set("hands_row_offset", model[i])
                width: 104
            }
        }
        // The hands' geometry: the size (the fingertips' distance, of the shorter side; shrunk to
        // fit) and the rotation, or the calibration instead; the gap between the hands, the rows'
        // fan
        Group {
            visible: bar.hands
            readonly property bool calibrated: bar.s.hands_calibration !== null && bar.s.hands_calibration !== undefined
            Btn {
                objectName: "handsCalibrateButton"
                text: "Calibrate"
                onClicked: bar.engine.startCalibration("auto")
            }
            Label {
                objectName: "handsCalibratedLabel"
                visible: parent.calibrated
                text: "✓ calibrated"
                color: bar.theme.held
            }
            Btn {
                objectName: "handsResetCalibrationButton"
                visible: parent.calibrated
                text: "Reset"
                onClicked: bar.engine.resetCalibration()
            }
            Label { text: "Size"; visible: !parent.calibrated }
            Box {
                objectName: "handsSizeBox"
                visible: !parent.calibrated
                readonly property var values: [0.1, 0.12, 0.15, 0.18, 0.21, 0.25]
                model: values.map((v) => (v * 100).toFixed(0) + "%")
                currentIndex: values.indexOf(bar.s.hands_size)
                displayText: (bar.s.hands_size * 100).toFixed(0) + "%"
                onActivated: (i) => bar.engine.set("hands_size", values[i])
                width: 92
            }
            Label { text: "Rotate"; visible: !parent.calibrated }
            Box {
                objectName: "handsRotateBox"
                visible: !parent.calibrated
                readonly property var values: [0, 10, 15, 20, 25, 30, 40]
                model: values.map((v) => v + "°")
                currentIndex: values.indexOf(bar.s.hands_rotate)
                displayText: Number(bar.s.hands_rotate).toFixed(0) + "°"
                onActivated: (i) => bar.engine.set("hands_rotate", values[i])
                width: 86
            }
            Label { text: "Gap" }
            Box {
                objectName: "handsSpreadBox"
                readonly property var values: [0.0, 0.2, 0.3, 0.5, 1.0, 1.5, 2.0, 3.0]
                model: values.map((v) => v.toFixed(1))
                currentIndex: values.indexOf(bar.s.hands_spread)
                displayText: Number(bar.s.hands_spread).toFixed(1)
                onActivated: (i) => bar.engine.set("hands_spread", values[i])
                width: 86
            }
            Label { text: "Fan" }
            Box {
                objectName: "handsFanBox"
                readonly property var values: [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
                model: values.map((v) => v.toFixed(1))
                currentIndex: values.indexOf(bar.s.hands_row_fan)
                displayText: Number(bar.s.hands_row_fan).toFixed(1)
                onActivated: (i) => bar.engine.set("hands_row_fan", values[i])
                width: 86
            }
        }
        // The hit areas, the degrees on the fields
        Group {
            visible: bar.hands
            Label { text: "Hit" }
            Box {
                readonly property var values: [1.0, 1.2, 1.35, 1.5, 1.75, 2.0]
                model: values.map((v) => "×" + v.toFixed(2))
                currentIndex: values.indexOf(bar.s.hands_hit_scale)
                displayText: "×" + Number(bar.s.hands_hit_scale).toFixed(2)
                onActivated: (i) => bar.engine.set("hands_hit_scale", values[i])
                width: 100
            }
            CheckBox {
                text: "Areas"
                height: bar.target
                checked: bar.s.handpan_show_hit
                onToggled: bar.engine.set("handpan_show_hit", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
            CheckBox {
                text: "Degrees"
                height: bar.target
                checked: bar.s.hands_show_degrees
                onToggled: bar.engine.set("hands_show_degrees", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
        }
        // The thunder layout: the preset (as the programmer's bar and a key 1..9), the feathers'
        // bend across them, the hit areas
        Group {
            visible: bar.thunder
            Label { text: "Preset" }
            Box {
                objectName: "thunderPresetBox"
                model: bar.engine.thunderPresetNames
                currentIndex: bar.s.thunder_preset - 1
                onActivated: (i) => bar.engine.selectPreset(i + 1)
                width: 230
            }
            Label { text: "Feather bend" }
            Box {
                objectName: "thunderFeatherBendBox"
                readonly property var values: [0.0, 0.5, 1.0, 2.0, 12.0]
                model: values.map((v) => v === 0 ? "off" : "±" + v)
                currentIndex: values.indexOf(bar.s.thunder_feather_bend)
                displayText: bar.s.thunder_feather_bend === 0 ? "off" : "±" + bar.s.thunder_feather_bend
                onActivated: (i) => bar.engine.set("thunder_feather_bend", values[i])
                width: 96
            }
            Label { text: "Hit" }
            Box {
                readonly property var values: [1.0, 1.1, 1.25, 1.5]
                model: values.map((v) => "×" + v.toFixed(2))
                currentIndex: values.indexOf(bar.s.thunder_hit_scale)
                displayText: "×" + Number(bar.s.thunder_hit_scale).toFixed(2)
                onActivated: (i) => bar.engine.set("thunder_hit_scale", values[i])
                width: 100
            }
            CheckBox {
                text: "Areas"
                height: bar.target
                checked: bar.s.handpan_show_hit
                onToggled: bar.engine.set("handpan_show_hit", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
        }
        // The pad surfaces: the velocity from the distance, the bend
        Group {
            visible: !bar.keygrid && !bar.grid
            Label { text: "Velocity" }
            Box {
                model: bar.engine.padVelocityNames
                currentIndex: model.indexOf(bar.s.pad_velocity)
                onActivated: (i) => bar.engine.set("pad_velocity", model[i])
                width: 112
            }
            Label { text: "Bend" }
            Box {
                model: bar.engine.padBendNames
                currentIndex: model.indexOf(bar.s.pad_bend)
                onActivated: (i) => bar.engine.set("pad_bend", model[i])
                width: 124
            }
        }
        // Both pad surfaces: CC74's (and the velocity's) curve from the centre to the edge, and the
        // margin outside the drawn fields where the edge's value is reached (of the shorter side)
        Group {
            visible: !bar.keygrid && !bar.grid
            Label { text: "Curve" }
            Box {
                readonly property var values: [0.5, 0.75, 1.0, 1.5, 2.0]
                model: values.map((v) => v.toFixed(2))
                currentIndex: values.indexOf(bar.s.pad_curve)
                displayText: Number(bar.s.pad_curve).toFixed(2)
                onActivated: (i) => bar.engine.set("pad_curve", values[i])
                width: 96
            }
            Label { text: "Margin" }
            Box {
                readonly property var values: [0.0, 0.0125, 0.025, 0.05, 0.075, 0.1]
                model: values.map((v) => "+" + (v * 100).toFixed(1) + "%")
                currentIndex: values.indexOf(bar.s.pad_timbre_margin)
                displayText: "+" + (bar.s.pad_timbre_margin * 100).toFixed(1) + "%"
                onActivated: (i) => bar.engine.set("pad_timbre_margin", values[i])
                width: 106
            }
        }
        Group {
            visible: bar.keygrid || bar.hands
            Label { text: "Scale" }
            Box {
                model: bar.engine.scaleNames
                currentIndex: model.indexOf(bar.s.scale)
                displayText: currentIndex < 0 ? bar.s.scale : currentText
                onActivated: (i) => bar.engine.set("scale", model[i])
                width: 150
            }
            Box {
                model: bar.engine.tonicNames
                currentIndex: Math.round(bar.s.tonic) % 12
                onActivated: (i) => bar.engine.set("tonic", i)
                width: 70
            }
        }
        // The tuning (all surfaces): the retuning of the 12 keys, its 1/1 (the tonic or a key),
        // the cents on the labels
        Group {
            visible: !bar.grid
            Label { text: "Tuning" }
            Box {
                objectName: "tuningBox"
                model: bar.engine.tuningNames
                currentIndex: model.indexOf(bar.s.tuning)
                displayText: currentIndex < 0 ? bar.s.tuning : currentText
                onActivated: (i) => bar.engine.set("tuning", model[i])
                width: 170
            }
            Box {
                objectName: "tuningRootBox"
                visible: bar.s.tuning !== "12-TET"
                model: ["tonic"].concat(bar.engine.tonicNames)
                currentIndex: bar.s.tuning_root === null || bar.s.tuning_root === undefined ? 0
                              : 1 + bar.s.tuning_root % 12
                onActivated: (i) => bar.engine.set("tuning_root", i === 0 ? "tonic" : 60 + i - 1)
                width: 86
            }
            CheckBox {
                objectName: "tuningCentsBox"
                visible: bar.s.tuning !== "12-TET" || bar.s.tuning_reference_hz !== null
                text: "¢"
                height: bar.target
                checked: bar.s.tuning_show_cents
                onToggled: bar.engine.set("tuning_show_cents", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
        }
        // Glide steps (all surfaces; on the pads while a bend is on): the grid a slide snaps to,
        // the magnet (1 hard .. 0 continuous) and the slew between steps
        Group {
            visible: !bar.grid
            Label { text: "Glide steps" }
            Box {
                objectName: "glideBox"
                model: bar.engine.glideModes
                currentIndex: model.indexOf(bar.s.glide_quantize)
                displayText: currentIndex < 0 ? bar.s.glide_quantize : currentText
                onActivated: (i) => bar.engine.set("glide_quantize", model[i])
                width: 150
            }
            Label { text: "Magnet"; visible: bar.s.glide_quantize !== "off" }
            Box {
                objectName: "glideMagnetBox"
                visible: bar.s.glide_quantize !== "off"
                readonly property var values: [0.0, 0.25, 0.5, 0.7, 0.85, 1.0]
                model: values.map((v) => v.toFixed(2))
                currentIndex: values.indexOf(bar.s.glide_magnet)
                displayText: Number(bar.s.glide_magnet).toFixed(2)
                onActivated: (i) => bar.engine.set("glide_magnet", values[i])
                width: 90
            }
            Box {
                objectName: "glideSlewBox"
                visible: bar.s.glide_quantize !== "off"
                readonly property var values: [0, 5, 10, 20, 35, 50]
                model: values.map((v) => v + " ms")
                currentIndex: values.indexOf(bar.s.glide_slew_ms)
                displayText: Number(bar.s.glide_slew_ms).toFixed(0) + " ms"
                onActivated: (i) => bar.engine.set("glide_slew_ms", values[i])
                width: 96
            }
        }
        Group {
            visible: bar.keygrid
            Label { text: "Layout" }
            Box {
                model: bar.engine.layoutNames
                currentIndex: model.indexOf(bar.s.layout)
                onActivated: (i) => bar.engine.set("layout", model[i])
                width: 112
            }
        }
        Group {
            visible: bar.keygrid
            Label { text: "Rows +" }
            SpinBox {
                from: -12
                to: 12
                value: Math.round(bar.s.row_offset)
                editable: true
                onValueModified: bar.engine.set("row_offset", value)
                width: 120
                height: bar.target
                font.pixelSize: bar.theme.fontSize
            }
            Box {
                model: ["semitones", "steps"]
                currentIndex: model.indexOf(bar.s.row_unit)
                onActivated: (i) => bar.engine.set("row_unit", model[i])
                width: 112
            }
        }
        Group {
            visible: bar.keygrid
            Label { text: "Y" }
            Box {
                model: bar.engine.yModeNames
                currentIndex: model.indexOf(bar.s.y_mode)
                onActivated: (i) => bar.engine.set("y_mode", model[i])
                width: 104
            }
        }
        Group {
            visible: bar.keygrid || bar.hands
            Label { text: "Octave" }
            Btn { text: "−"; onClicked: bar.engine.set("octave", bar.s.octave - 1) }
            Label { text: bar.s.octave; color: bar.theme.text; width: 16; horizontalAlignment: Text.AlignHCenter }
            Btn { text: "+"; onClicked: bar.engine.set("octave", bar.s.octave + 1) }
        }
        Group {
            visible: !bar.grid
            Label { text: "MIDI" }
            Box {
                model: bar.engine.modeNames
                currentIndex: model.indexOf(bar.s.mode)
                onActivated: (i) => bar.engine.set("mode", model[i])
                width: 104
            }
        }
        Group {
            CheckBox {
                visible: bar.keygrid
                text: "Outside"
                height: bar.target
                checked: bar.s.show_outside
                onToggled: bar.engine.set("show_outside", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
            CheckBox {
                visible: bar.keygrid
                text: "Snap"
                height: bar.target
                checked: bar.s.snap
                onToggled: bar.engine.set("snap", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
        }
        // The expression rings around the touches, their values
        Group {
            visible: !bar.grid
            CheckBox {
                objectName: "ringsBox"
                text: "Rings"
                height: bar.target
                checked: bar.s.touch_rings
                onToggled: bar.engine.set("touch_rings", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
            CheckBox {
                visible: bar.s.touch_rings
                text: "Values"
                height: bar.target
                checked: bar.s.touch_ring_labels
                onToggled: bar.engine.set("touch_ring_labels", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
        }
        Group {
            Btn {
                objectName: "debugButton"
                text: "Debug"
                checkable: true
                checked: bar.engine.debug ? bar.engine.debug.visible : false
                visible: bar.engine.debug !== undefined
                onToggled: bar.engine.debug.visible = checked
            }
            Btn {
                text: "Monitor"
                checkable: true
                checked: bar.engine.monitorVisible
                onToggled: bar.engine.monitorVisible = checked
            }
            Btn {
                text: "⚙"
                onClicked: bar.engine.settingsVisible = false
            }
        }
    }
}
