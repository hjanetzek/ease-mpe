// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The settings bar above the grid, kept small and off the playing surface: scale, tonic, layout,
// row offset (and its unit), the Y mode, the octave, out-of-scale cells shown or hidden, snap.
// The gear button (or key S) folds it to a thin strip so the grid gets the window.

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: bar
    required property QtObject engine
    property QtObject colors: Palette {}
    readonly property var s: engine.settings
    readonly property bool open: engine.settingsVisible
    height: open ? 44 : 14
    color: colors.bar
    clip: true

    component Label: Text {
        color: bar.colors.textDim
        font.pixelSize: 12
        Layout.alignment: Qt.AlignVCenter
    }

    // Folded: a strip with the handle
    MouseArea {
        anchors.fill: parent
        visible: !bar.open
        onClicked: bar.engine.settingsVisible = true
        Rectangle {
            anchors.centerIn: parent
            width: 60
            height: 4
            radius: 2
            color: bar.colors.textDim
        }
    }

    RowLayout {
        visible: bar.open
        anchors.fill: parent
        anchors.leftMargin: 8
        anchors.rightMargin: 8
        spacing: 6

        Label { text: "Scale" }
        ComboBox {
            id: scaleBox
            model: bar.engine.scaleNames
            currentIndex: model.indexOf(bar.s.scale)
            onActivated: (i) => bar.engine.set("scale", model[i])
            Layout.preferredWidth: 140
        }
        Label { text: "Tonic" }
        ComboBox {
            model: bar.engine.tonicNames
            currentIndex: Math.round(bar.s.tonic) % 12
            onActivated: (i) => bar.engine.set("tonic", i)
            Layout.preferredWidth: 62
        }
        Label { text: "Layout" }
        ComboBox {
            model: bar.engine.layoutNames
            currentIndex: model.indexOf(bar.s.layout)
            onActivated: (i) => bar.engine.set("layout", model[i])
            Layout.preferredWidth: 100
        }
        Label { text: "Rows +" }
        SpinBox {
            from: -12
            to: 12
            value: Math.round(bar.s.row_offset)
            editable: true
            onValueModified: bar.engine.set("row_offset", value)
            Layout.preferredWidth: 84
        }
        ComboBox {
            model: ["semitones", "steps"]
            currentIndex: model.indexOf(bar.s.row_unit)
            onActivated: (i) => bar.engine.set("row_unit", model[i])
            Layout.preferredWidth: 100
        }
        Label { text: "Y" }
        ComboBox {
            model: bar.engine.yModeNames
            currentIndex: model.indexOf(bar.s.y_mode)
            onActivated: (i) => bar.engine.set("y_mode", model[i])
            Layout.preferredWidth: 92
        }
        Label { text: "Octave" }
        Button { text: "−"; onClicked: bar.engine.set("octave", bar.s.octave - 1); Layout.preferredWidth: 32 }
        Text { text: bar.s.octave; color: bar.colors.text; font.pixelSize: 14 }
        Button { text: "+"; onClicked: bar.engine.set("octave", bar.s.octave + 1); Layout.preferredWidth: 32 }
        CheckBox {
            text: "Outside"
            checked: bar.s.show_outside
            onToggled: bar.engine.set("show_outside", checked)
            palette.windowText: bar.colors.text
        }
        CheckBox {
            text: "Snap"
            checked: bar.s.snap
            onToggled: bar.engine.set("snap", checked)
            palette.windowText: bar.colors.text
        }
        Item { Layout.fillWidth: true }
        Button {
            text: "MIDI"
            Layout.preferredWidth: 52
            checkable: true
            checked: bar.engine.monitorVisible
            onToggled: bar.engine.monitorVisible = checked
        }
        Button {
            text: "⚙"
            Layout.preferredWidth: 36
            onClicked: bar.engine.settingsVisible = false
        }
    }
}
