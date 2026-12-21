// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The touch debug view (README "Touch debug and expression mapping"): the raw contact values of
// every finger over the last seconds (pressure, touch major / minor, the area, ... and what they
// gave: Z, the velocity, CC74), the current values with the mapped output, the window's
// statistics and histogram, and the mapping's input range as two draggable lines on its source's
// plot, with a small editor of the mapping (source, target, range, curve, output, smoothing).
// The plots' y axes follow the values (auto; per plot also fixed or the device's full range).
//
// Two layouts: the overlay (panel false) lies semi-transparent over the lower part of the playing
// surface, which stays playable (its own controls take the touches they get; with the evdev
// reader those touches also reach the surface); the panel (panel true) covers the window.
//
// Properties: engine (the bridge: engine.debug is qt_debug.DebugBridge, engine.settings,
// engine.apply / set), theme. Needs the QML type EaseMpeDebug.TracePlot
// (qt_debug.register_types(); the bridge registers it).

import QtQuick
import QtQuick.Controls
import EaseMpeDebug

Item {
    id: root
    required property QtObject engine
    property QtObject theme: EaseTheme {}
    readonly property QtObject dbg: engine.debug
    readonly property var s: engine.settings
    readonly property bool panel: dbg.panel
    readonly property real target: theme.touchTarget
    property string editing: "z"          // the mapping in the editor: "velocity" or "z"
    property bool editorShown: panel
    property bool chooserShown: false
    visible: dbg.visible

    // A number for people: whole numbers as they are, else up to two decimals ("1.4", not "1.40")
    function num(v) { return Number(v) === Math.round(v) ? String(Math.round(v)) : String(Number(Number(v).toFixed(2))) }
    // A typed number: the decimal comma (a German keyboard, its keypad) as the point; NaN if not one
    function parseNum(text) {
        var t = String(text).trim().replace(",", ".")
        return /^[-+]?(\d+\.?\d*|\.\d+)$/.test(t) ? Number(t) : NaN
    }

    readonly property color velocityColour: "#f28c4e"
    readonly property color zColour: "#4ef2c3"

    component Label: Text {
        color: root.theme.textDim
        font.family: root.theme.fontFamily
        font.pixelSize: root.theme.fontSize
        verticalAlignment: Text.AlignVCenter
    }
    component Btn: Button {
        height: root.target
        width: Math.max(root.target, contentItem.implicitWidth + 20)
        font.pixelSize: root.theme.fontSize
    }
    component Field: TextField {
        height: root.target
        width: 84
        font.pixelSize: root.theme.fontSize
        inputMethodHints: Qt.ImhFormattedNumbersOnly
        selectByMouse: true
    }
    // A number entry of a setting: shows ``value`` (unless being typed in), takes "1.4" and "1,4";
    // applies (``committed``) a moment after the typing stops, on Enter and when it loses the
    // focus; a refused value shows the setting again when the entry is left
    component NumField: Field {
        id: nf
        property real value
        signal committed(real value)
        function apply() {
            var v = root.parseNum(text)
            if (!isNaN(v) && v !== value)
                committed(v)
        }
        function display() { text = root.num(value) }
        Component.onCompleted: display()
        onValueChanged: if (!activeFocus || root.parseNum(text) !== value) display()
        onTextEdited: typing.restart()
        onAccepted: { typing.stop(); apply(); focus = false }
        onActiveFocusChanged: if (!activeFocus) { typing.stop(); apply(); display() }
        Timer { id: typing; interval: 700; onTriggered: nf.apply() }
    }

    // The area of the view: the overlay's lower part of the surface, or everything
    Rectangle {
        id: area
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        height: root.panel ? parent.height : Math.max(root.target * 4, parent.height * 0.55)
        color: root.panel ? root.theme.background : Qt.rgba(0.05, 0.05, 0.07, 0.72)

        // The header: layout, values, window, the mapping editor, replay, close
        Flow {
            id: header
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 4
            spacing: 6
            Label { text: "Touch debug"; color: root.theme.text; height: root.target; font.bold: true }
            Btn {
                objectName: "debugPanelButton"
                text: root.panel ? "Overlay" : "Panel"
                onClicked: root.dbg.panel = !root.dbg.panel
            }
            Btn { text: "Values"; checkable: true; checked: root.chooserShown; onToggled: root.chooserShown = checked }
            ComboBox {
                readonly property var values: [3, 5, 8, 10, 20]
                model: values.map((v) => v + " s")
                currentIndex: Math.max(0, values.indexOf(Math.round(root.dbg.window)))
                onActivated: (i) => root.dbg.window = values[i]
                width: 90; height: root.target
                font.pixelSize: root.theme.fontSize
            }
            Btn {
                objectName: "debugMapButton"
                text: "Mapping"; checkable: true; checked: root.editorShown
                onToggled: root.editorShown = checked
            }
            Field {
                id: replayPath
                width: 220
                placeholderText: "probe.csv"
                onAccepted: root.dbg.loadReplay(text)
            }
            Btn { text: "Replay"; onClicked: root.dbg.loadReplay(replayPath.text) }
            Btn { text: "⟲"; visible: root.dbg.hasReplay; onClicked: root.dbg.restartReplay() }
            Btn { text: "■"; visible: root.dbg.replaying; onClicked: root.dbg.stopReplay() }
            Label { text: root.dbg.replayText; height: root.target; visible: text !== "" }
            Btn { text: "✕"; onClicked: root.dbg.visible = false }
        }

        // The values to plot
        Flow {
            id: chooser
            visible: root.chooserShown
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: header.bottom
            anchors.margins: 4
            spacing: 4
            Repeater {
                model: root.dbg.values
                delegate: Btn {
                    required property var modelData
                    text: modelData.label
                    checkable: true
                    checked: root.dbg.selection.indexOf(modelData.key) >= 0
                    onClicked: root.dbg.toggleValue(modelData.key)
                    height: root.target * 0.8
                }
            }
        }

        // The plots
        Column {
            id: plots
            anchors.left: parent.left
            anchors.right: editor.visible ? editor.left : parent.right
            anchors.top: chooser.visible ? chooser.bottom : header.bottom
            anchors.bottom: parent.bottom
            anchors.margins: 4
            spacing: 4
            readonly property int count: Math.max(1, root.dbg.selection.length)
            readonly property real rowHeight: (height - spacing * (count - 1)) / count

            Repeater {
                model: root.dbg.selection
                delegate: PlotRow {
                    required property string modelData
                    key: modelData
                    width: plots.width
                    height: plots.rowHeight
                }
            }
        }

        MappingEditor {
            id: editor
            visible: root.editorShown
            anchors.right: parent.right
            anchors.top: header.bottom
            anchors.bottom: parent.bottom
            anchors.margins: 4
            width: Math.min(360, parent.width * 0.4)
        }
    }

    // One value: its name, the fingers' values (and the mapped output), the window's statistics;
    // the plot with the mapping's range handles on its source
    component PlotRow: Item {
        id: row
        property string key
        readonly property var range: { root.dbg.revision; return root.dbg.plotRange(key) }
        readonly property real lo: range[0]
        readonly property real hi: range[1]
        clip: true

        Column {
            id: info
            width: Math.min(250, row.width * 0.3)
            spacing: 1
            Label {
                text: root.dbg.label(row.key)
                color: root.theme.text
                font.bold: true
                height: 18
            }
            Repeater {
                model: { root.dbg.revision; return root.dbg.readout(row.key) }
                delegate: Label {
                    required property var modelData
                    text: "● " + modelData.text
                    color: modelData.colour
                    height: 16
                    font.pixelSize: root.theme.fontSize - 2
                    width: info.width
                    elide: Text.ElideRight
                }
            }
            Label {
                text: { root.dbg.revision; return root.dbg.stats(row.key).text || "" }
                height: 16
                font.pixelSize: root.theme.fontSize - 3
                width: info.width
                wrapMode: Text.WordWrap
                visible: row.height > 70
            }
        }
        Rectangle {
            anchors.fill: plot
            color: Qt.rgba(1, 1, 1, 0.03)
            border.color: Qt.rgba(1, 1, 1, 0.12)
        }
        TracePlot {
            id: plot
            objectName: "tracePlot_" + row.key
            anchors.left: info.right
            anchors.leftMargin: 6
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            source: root.dbg
            key: row.key
            lo: row.lo
            hi: row.hi
            revision: root.dbg.revision
            function yOf(v) { return (height - 1) * (1 - (v - row.lo) / ((row.hi - row.lo) || 1)) }
            function valueAt(y) { return row.lo + (1 - y / Math.max(1, height - 1)) * (row.hi - row.lo) }
        }
        Label {
            anchors.left: plot.left
            anchors.top: plot.top
            anchors.leftMargin: 3
            text: root.num(row.hi)
            font.pixelSize: 10
        }
        Label {
            anchors.left: plot.left
            anchors.bottom: plot.bottom
            anchors.leftMargin: 3
            text: root.num(row.lo)
            font.pixelSize: 10
        }
        // The y scale: auto (the values in the window) -> fixed (as now) -> full (the device's range)
        Button {
            objectName: "scaleButton_" + row.key
            anchors.right: plot.right
            anchors.top: plot.top
            anchors.rightMargin: 52
            height: Math.min(row.height, Math.max(22, root.target * 0.5))
            width: 52
            z: 2
            text: { root.dbg.revision; return root.dbg.scaleMode(row.key) }
            font.pixelSize: 11
            opacity: 0.75
            onClicked: root.dbg.cycleScale(row.key)
        }
        Repeater {
            model: ["velocity", "z"]
            delegate: Item {
                id: pair
                required property string modelData
                readonly property string which: modelData
                readonly property bool shown: { root.s; return root.dbg.mappingValue(which) === row.key }
                readonly property color colour: which === "velocity" ? root.velocityColour : root.zColour
                visible: shown
                anchors.fill: plot
                RangeHandle { which: pair.which; isMax: false; colour: pair.colour; plotItem: plot }
                RangeHandle { which: pair.which; isMax: true; colour: pair.colour; plotItem: plot }
            }
        }
    }

    // A draggable line: a mapping's input minimum or maximum (applied when let go)
    component RangeHandle: Item {
        id: handle
        property string which
        property bool isMax
        property color colour
        property Item plotItem
        readonly property real value: Number(root.s[which + (isMax ? "_in_max" : "_in_min")])
        property real dragValue: value
        property bool dragging: false
        readonly property real shown: dragging ? dragValue : value
        objectName: "rangeHandle_" + which + (isMax ? "_max" : "_min")
        x: 0
        width: parent.width
        height: Math.max(24, root.target * 0.6)
        y: plotItem.yOf(shown) - height / 2
        Rectangle {
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width
            height: 2
            color: handle.colour
            opacity: 0.9
        }
        Rectangle {
            id: grip
            anchors.verticalCenter: parent.verticalCenter
            x: handle.isMax ? 4 : 64
            width: gripText.implicitWidth + 12
            height: Math.min(parent.height, 22)
            radius: 4
            color: handle.colour
            Text {
                id: gripText
                anchors.centerIn: parent
                font.pixelSize: 11
                color: "#111"
                text: (handle.which === "velocity" ? "vel " : "Z ") + (handle.isMax ? "max " : "min ")
                      + root.num(handle.shown) + "→" + root.dbg.mapped(handle.which, handle.shown)
            }
        }
        MouseArea {
            anchors.fill: parent
            preventStealing: true
            onPressed: (mouse) => { handle.dragValue = handle.value; handle.dragging = true }
            onPositionChanged: (mouse) => {
                var p = mapToItem(handle.plotItem, mouse.x, mouse.y)
                handle.dragValue = Math.round(handle.plotItem.valueAt(p.y) * 100) / 100
            }
            onReleased: {
                handle.dragging = false
                var lo = Number(root.s[handle.which + "_in_min"]), hi = Number(root.s[handle.which + "_in_max"])
                if (handle.isMax) hi = handle.dragValue; else lo = handle.dragValue
                root.dbg.setRange(handle.which, Math.min(lo, hi), Math.max(lo, hi))
            }
            onCanceled: handle.dragging = false
        }
    }

    // The mapping editor: the velocity's or Z's source, target, input range, curve, output range,
    // smoothing; the transfer curve with the fingers' values; the --map spec for the command line
    component MappingEditor: Rectangle {
        id: ed
        readonly property string which: root.editing
        readonly property bool isZ: which === "z"
        readonly property string prefix: isZ ? "z_" : "velocity_"
        color: Qt.rgba(0.1, 0.1, 0.12, 0.92)
        border.color: Qt.rgba(1, 1, 1, 0.15)
        radius: 4
        function set(key, value) { root.engine.set(ed.prefix + key, value) }
        Flickable {
            anchors.fill: parent
            anchors.margins: 6
            contentHeight: col.implicitHeight
            clip: true
            Column {
                id: col
                width: parent.width
                spacing: 4
                Row {
                    spacing: 6
                    Btn {
                        text: "Velocity"; checkable: true; checked: !ed.isZ
                        onClicked: root.editing = "velocity"
                    }
                    Btn {
                        objectName: "debugEditZ"
                        text: "Z"; checkable: true; checked: ed.isZ
                        onClicked: root.editing = "z"
                    }
                }
                Grid {
                    columns: 2
                    columnSpacing: 6
                    rowSpacing: 4
                    verticalItemAlignment: Grid.AlignVCenter
                    Label { text: "Source"; height: root.target }
                    ComboBox {
                        objectName: "debugSource"
                        model: root.dbg.sourceNames
                        readonly property string current: ed.isZ ? root.s.z_source
                                                                : (root.s.velocity_source === "fixed" ? "off" : root.s.velocity_source)
                        currentIndex: model.indexOf(current)
                        onActivated: (i) => root.engine.set(ed.isZ ? "z_source" : "velocity_source",
                                                            ed.isZ ? model[i] : (model[i] === "off" ? "fixed" : model[i]))
                        width: 150; height: root.target
                        font.pixelSize: root.theme.fontSize
                    }
                    Label { text: "Target"; height: root.target; visible: ed.isZ }
                    Row {
                        visible: ed.isZ
                        spacing: 4
                        ComboBox {
                            model: root.dbg.zTargets
                            currentIndex: model.indexOf(root.s.z_target)
                            onActivated: (i) => root.engine.set("z_target", model[i])
                            width: 120; height: root.target
                            font.pixelSize: root.theme.fontSize
                        }
                        SpinBox {
                            visible: root.s.z_target === "cc"
                            from: 1; to: 119
                            value: root.s.z_cc
                            editable: true
                            onValueModified: root.engine.set("z_cc", value)
                            width: 110; height: root.target
                            font.pixelSize: root.theme.fontSize
                        }
                    }
                    Label { text: "In"; height: root.target }
                    Row {
                        spacing: 4
                        NumField {
                            objectName: "debugInMin"
                            value: root.s[ed.prefix + "in_min"]
                            onCommitted: (v) => root.dbg.setRange(ed.which, v, Number(root.s[ed.prefix + "in_max"]))
                        }
                        Label { text: "–"; height: root.target }
                        NumField {
                            objectName: "debugInMax"
                            value: root.s[ed.prefix + "in_max"]
                            onCommitted: (v) => root.dbg.setRange(ed.which, Number(root.s[ed.prefix + "in_min"]), v)
                        }
                    }
                    Label { text: "Curve"; height: root.target }
                    Row {
                        spacing: 4
                        // Steps of 0.1 (0.1..10; from the setting now, not the binding of the last
                        // tick: quick taps add up); the entry takes any value in between
                        Btn {
                            objectName: "debugCurveDown"
                            text: "−"
                            onClicked: ed.set("curve", Math.max(0.1, Math.round(Number(root.engine.settings[ed.prefix + "curve"]) * 10 - 1) / 10))
                        }
                        NumField {
                            objectName: "debugCurve"
                            width: 64
                            value: root.s[ed.prefix + "curve"]
                            onCommitted: (v) => ed.set("curve", v)
                        }
                        Btn {
                            objectName: "debugCurveUp"
                            text: "+"
                            onClicked: ed.set("curve", Math.min(10, Math.round(Number(root.engine.settings[ed.prefix + "curve"]) * 10 + 1) / 10))
                        }
                    }
                    Label { text: "Out"; height: root.target }
                    Row {
                        spacing: 4
                        SpinBox {
                            from: ed.isZ ? 0 : 1; to: 127
                            value: root.s[ed.prefix + "out_min"]
                            editable: true
                            onValueModified: ed.set("out_min", value)
                            width: 110; height: root.target
                            font.pixelSize: root.theme.fontSize
                        }
                        SpinBox {
                            from: ed.isZ ? 0 : 1; to: 127
                            value: root.s[ed.prefix + "out_max"]
                            editable: true
                            onValueModified: ed.set("out_max", value)
                            width: 110; height: root.target
                            font.pixelSize: root.theme.fontSize
                        }
                    }
                    Label { text: "Smooth"; height: root.target; visible: ed.isZ }
                    Row {
                        visible: ed.isZ
                        spacing: 4
                        NumField {
                            objectName: "debugSmooth"
                            width: 64
                            value: root.s.z_smooth
                            onCommitted: (v) => root.engine.set("z_smooth", v)
                        }
                        Label { text: "ms"; height: root.target }
                        CheckBox {
                            text: "continuous"
                            height: root.target
                            checked: root.s.z_continuous
                            onToggled: root.engine.set("z_continuous", checked)
                            palette.windowText: root.theme.text
                            font.pixelSize: root.theme.fontSize
                        }
                    }
                }
                // The transfer curve over the source's plot range (x) to 0..127 (y): the input range
                // shaded, the curve (DebugBridge.curvePreview), the fingers' current values as dots
                Canvas {
                    id: curve
                    objectName: "debugCurvePreview"
                    width: col.width
                    height: 110
                    readonly property int rev: root.dbg.revision
                    property var sig: [root.s, ed.which]
                    onSigChanged: requestPaint()
                    onRevChanged: requestPaint()
                    onPaint: {
                        var c = getContext("2d")
                        c.reset()
                        c.fillStyle = "rgba(255,255,255,0.04)"
                        c.fillRect(0, 0, width, height)
                        var p = root.dbg.curvePreview(ed.which)
                        if (p.points === undefined) {
                            c.fillStyle = "#7c7d86"
                            c.font = "12px sans-serif"
                            c.fillText(ed.isZ ? "Z is off" : "velocity fixed", 8, 20)
                            return
                        }
                        var lo = p.lo, hi = p.hi
                        var sx = (width - 1) / ((hi - lo) || 1), sy = (height - 1) / 127
                        function px(raw) { return (raw - lo) * sx }
                        function py(out) { return height - 1 - out * sy }
                        var colour = ed.isZ ? root.zColour : root.velocityColour
                        // The input range
                        c.fillStyle = "rgba(255,255,255,0.07)"
                        c.fillRect(px(p.inMin), 0, px(p.inMax) - px(p.inMin), height)
                        c.strokeStyle = colour
                        c.globalAlpha = 0.5
                        c.lineWidth = 1
                        c.beginPath()
                        c.moveTo(px(p.inMin) + 0.5, 0); c.lineTo(px(p.inMin) + 0.5, height)
                        c.moveTo(px(p.inMax) - 0.5, 0); c.lineTo(px(p.inMax) - 0.5, height)
                        c.stroke()
                        c.globalAlpha = 1
                        c.fillStyle = "#7c7d86"
                        c.font = "10px sans-serif"
                        c.fillText(root.num(lo), 2, height - 3)
                        c.fillText(root.num(hi), width - 30, height - 3)
                        // The curve
                        c.lineWidth = 2
                        c.beginPath()
                        for (var i = 0; i < p.points.length; i++) {
                            var x = px(p.points[i][0]), y = py(p.points[i][1])
                            if (i === 0) c.moveTo(x, y); else c.lineTo(x, y)
                        }
                        c.stroke()
                        var fingers = root.dbg.readout(p.key)
                        for (var k = 0; k < fingers.length; k++) {
                            var v = fingers[k].value
                            if (v === null || v === undefined) continue
                            var o = root.dbg.mapped(ed.which, v)
                            c.fillStyle = fingers[k].colour
                            c.beginPath()
                            c.arc(px(Math.min(Math.max(v, lo), hi)), py(o), 5, 0, 2 * Math.PI)
                            c.fill()
                        }
                    }
                }
                Label {
                    width: col.width
                    wrapMode: Text.WrapAnywhere
                    font.pixelSize: root.theme.fontSize - 2
                    text: { root.s; var spec = root.dbg.mapSpec(ed.which); return spec ? "--map " + spec : "" }
                }
            }
        }
    }
}
