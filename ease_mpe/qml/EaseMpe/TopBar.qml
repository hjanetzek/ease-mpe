// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The standalone settings bar above the grid, off the playing surface: scale, tonic, layout, row
// offset (and its unit), the Y mode, the octave, the MIDI mode, out-of-scale cells shown or
// hidden, snap. The controls wrap into more rows on narrow windows; every one is at least
// theme.touchTarget high. The gear (or key S) folds it to a thin strip (tap it to open); a window
// too small for the bar and the grid lays it over the grid (Main.qml). A host
// can leave the bar out and set the same settings through engine.set / engine.apply.

import QtQuick
import QtQuick.Controls

Rectangle {
    id: bar
    required property QtObject engine
    property QtObject theme: EaseTheme {}
    readonly property var s: engine.settings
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
            Label { text: "Scale" }
            Box {
                model: bar.engine.scaleNames
                currentIndex: model.indexOf(bar.s.scale)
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
        Group {
            Label { text: "Layout" }
            Box {
                model: bar.engine.layoutNames
                currentIndex: model.indexOf(bar.s.layout)
                onActivated: (i) => bar.engine.set("layout", model[i])
                width: 112
            }
        }
        Group {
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
            Label { text: "Y" }
            Box {
                model: bar.engine.yModeNames
                currentIndex: model.indexOf(bar.s.y_mode)
                onActivated: (i) => bar.engine.set("y_mode", model[i])
                width: 104
            }
        }
        Group {
            Label { text: "Octave" }
            Btn { text: "−"; onClicked: bar.engine.set("octave", bar.s.octave - 1) }
            Label { text: bar.s.octave; color: bar.theme.text; width: 16; horizontalAlignment: Text.AlignHCenter }
            Btn { text: "+"; onClicked: bar.engine.set("octave", bar.s.octave + 1) }
        }
        Group {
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
                text: "Outside"
                height: bar.target
                checked: bar.s.show_outside
                onToggled: bar.engine.set("show_outside", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
            CheckBox {
                text: "Snap"
                height: bar.target
                checked: bar.s.snap
                onToggled: bar.engine.set("snap", checked)
                palette.windowText: bar.theme.text
                font.pixelSize: bar.theme.fontSize
            }
        }
        Group {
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
