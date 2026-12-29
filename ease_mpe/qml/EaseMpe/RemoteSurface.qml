// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// A client's whole surface on one screen (doc/CONTROL_SURFACE_PLAN.md §2 "Both on one screen", §10):
// what it offers by its features, placed by the host's layout (ease_mpe/surface_layout.py,
// surface.layout): the grid (RemoteGrid), the display (norns' screen, SurfaceDisplay), the buttons
// (K1-K3) and knobs (E1-E3) in norns' order beside the screen, the arc's rings (RingLevels). With
// only a grid it is RemoteGrid as before.
//
// One MultiPointTouchArea over everything: each touch goes to surface.touchDown/touchMove/touchUp
// normalised to the key area (surface.layout.key, the native transform's grid rect); the host
// (grid_host.GridHost) gives one landing on the keys to the grid and the others to the parts
// (surface_parts.py: a tap on a button, a circular drag on a knob or a ring, a vertical one in a
// knob's centre or on a small ring, a ring's centre its key, a second finger resting on the
// controls' strip or the arc's area for fine turning). The parts draw what the host says (the held
// buttons and ring keys, the knobs' steps), so the native engine's touches show the same.
//
// While the client starts (client_state STARTING) the screen is dimmed and the controls greyed:
// they may not respond yet (the events still go).
//
// Properties:
//   surface          required: a ease_mpe.qt_surface.SurfaceBridge (the app's ease.grid); it may
//                    change (a host switching clients: the new one laid out for this size)
//   theme            an EaseTheme
//   inputEnabled, multitouch, maximumTouchPoints, mouseEnabled   as RemoteGrid's
//   keyArea          (read only) the item of the keys (the whole view without a grid): its rect
//                    is what the touches are normalised to
//   keyRect          (read only) the key area in this item (layout.key)

import QtQuick
import EaseMpeSurface

Item {
    id: root
    required property QtObject surface
    property QtObject theme: EaseTheme {}
    property bool inputEnabled: true
    property bool multitouch: true
    property int maximumTouchPoints: 10
    property bool mouseEnabled: true
    readonly property var lay: surface.layout
    readonly property bool laidOut: lay.key !== undefined
    readonly property var keyRect: laidOut ? lay.key : ({"x": 0, "y": 0, "width": width, "height": height})
    readonly property var gridRect: laidOut && lay.grid ? lay.grid : null
    readonly property var screenRect: laidOut && lay.screen ? lay.screen : null
    readonly property Item keyArea: gridRect ? grid.keyArea : root
    readonly property bool starting: surface.starting
    readonly property real dim: starting ? theme.surfaceStartingOpacity : 1

    function mix(a, b, f) {
        return Qt.rgba(a.r + (b.r - a.r) * f, a.g + (b.g - a.g) * f, a.b + (b.b - a.b) * f, a.a + (b.a - a.a) * f)
    }

    onWidthChanged: surface.setViewSize(width, height)
    onHeightChanged: surface.setViewSize(width, height)
    onSurfaceChanged: surface.setViewSize(width, height)  // another client's surface (a host's switch)
    Component.onCompleted: surface.setViewSize(width, height)

    Rectangle {
        anchors.fill: parent
        color: root.theme.background
    }

    RemoteGrid {
        id: grid
        objectName: "remoteGrid"
        visible: !root.laidOut || root.gridRect !== null
        x: root.gridRect ? root.gridRect.x : 0
        y: root.gridRect ? root.gridRect.y : 0
        width: root.gridRect ? root.gridRect.width : root.width
        height: root.gridRect ? root.gridRect.height : root.height
        surface: root.surface
        theme: root.theme
        inputEnabled: false  // this item's touch area takes them all
    }

    // The display: norns' screen, sharp at its size; dimmed while the client starts
    Rectangle {
        id: screenFrame
        objectName: "surfaceScreen"
        visible: root.screenRect !== null
        x: root.screenRect ? root.screenRect.x : 0
        y: root.screenRect ? root.screenRect.y : 0
        width: root.screenRect ? root.screenRect.width : 0
        height: root.screenRect ? root.screenRect.height : 0
        color: "black"
        border.color: root.theme.surfaceScreenEdge
        border.width: 1
        SurfaceDisplay {
            id: display
            objectName: "surfaceDisplay"
            anchors.fill: parent
            anchors.margins: 1
            surface: root.surface
            revision: root.surface.displayRevision
            opacity: root.starting ? 0.45 : 1
        }
        Text {
            objectName: "surfaceDisplayText"
            visible: root.surface.displayError !== "" || !root.surface.displayFrame
            anchors.centerIn: parent
            text: root.surface.displayError !== "" ? root.surface.displayError : "no screen yet"
            color: root.theme.textDim
            font.family: root.theme.fontFamily
            font.pixelSize: Math.max(10, Math.min(root.theme.fontSize, parent.height / 6))
        }
    }

    // The buttons (K1-K3): round keys, pressed while held here, their light (if any) inside
    Repeater {
        model: root.laidOut && root.lay.buttons ? root.lay.buttons : []
        delegate: Item {
            required property var modelData
            required property int index
            readonly property var info: index < root.surface.buttons.length ? root.surface.buttons[index] : null
            readonly property bool held: (root.surface.heldButtons >> index) & 1
            objectName: "surfaceButton" + index
            x: modelData.x
            y: modelData.y
            width: modelData.size
            height: modelData.size
            opacity: root.dim
            Rectangle {
                anchors.fill: parent
                radius: width / 2
                antialiasing: !root.theme.simple
                color: parent.held ? root.theme.surfaceButtonPressed : root.theme.surfaceButton
                border.color: root.theme.surfaceKnobRim
                border.width: 2
            }
            Rectangle {  // the light
                visible: parent.info !== null && parent.info.led >= 0
                anchors.centerIn: parent
                width: parent.width * 0.3
                height: width
                radius: width / 2
                antialiasing: !root.theme.simple
                color: root.mix(root.theme.gridKeyOff, root.theme.gridLed,
                                parent.info !== null ? Math.pow(Math.max(0, parent.info.led) / 15, root.theme.gridCurve) : 0)
            }
            Text {
                anchors.top: parent.bottom
                anchors.horizontalCenter: parent.horizontalCenter
                text: parent.info !== null ? parent.info.name : ""
                color: root.theme.textDim
                font.family: root.theme.fontFamily
                font.pixelSize: Math.max(9, parent.width * 0.24)
            }
        }
    }

    // The knobs (E1-E3): endless, the pointer at the steps sent
    Repeater {
        model: root.laidOut && root.lay.knobs ? root.lay.knobs : []
        delegate: Item {
            required property var modelData
            required property int index
            readonly property var info: index < root.surface.knobs.length ? root.surface.knobs[index] : null
            readonly property int position: index < root.surface.knobPositions.length ? root.surface.knobPositions[index] : 0
            objectName: "surfaceKnob" + index
            x: modelData.x
            y: modelData.y
            width: modelData.size
            height: modelData.size
            opacity: root.dim
            Rectangle {
                anchors.fill: parent
                radius: width / 2
                antialiasing: !root.theme.simple
                color: root.theme.surfaceKnob
                border.color: root.theme.surfaceKnobRim
                border.width: Math.max(2, parent.width * 0.05)
            }
            Item {  // the pointer
                anchors.fill: parent
                rotation: parent.info !== null ? parent.position / parent.info.steps * 360 : 0
                Rectangle {
                    x: parent.width / 2 - width / 2
                    y: parent.height * 0.1
                    width: Math.max(3, parent.width * 0.07)
                    height: parent.height * 0.28
                    radius: root.theme.simple ? 0 : width / 2
                    color: root.theme.surfaceKnobPointer
                }
            }
            Text {
                anchors.centerIn: parent
                text: parent.info !== null ? parent.info.name : ""
                color: root.theme.textDim
                font.family: root.theme.fontFamily
                font.pixelSize: Math.max(9, parent.width * 0.2)
            }
        }
    }

    // The arc's rings: the LEDs, the dot, the centre key (pressed while held), the name under it
    Repeater {
        model: root.laidOut && root.lay.rings ? root.lay.rings : []
        delegate: Item {
            required property var modelData
            required property int index
            objectName: "surfaceRing" + index
            x: modelData.x
            y: modelData.y
            width: modelData.size
            height: modelData.size
            RingLevels {
                objectName: "ringLevels" + parent.index
                anchors.fill: parent
                surface: root.surface
                ring: parent.index
                revision: root.surface.arcRevision
                ledColor: root.theme.gridLed
                offColor: root.theme.gridKeyOff
                dotColor: root.theme.surfaceRingDot
                curve: root.theme.gridCurve
                antialiased: !root.theme.simple
            }
            Rectangle {  // the key: the centre disc
                anchors.centerIn: parent
                width: parent.width * 0.45
                height: width
                radius: width / 2
                antialiasing: !root.theme.simple
                color: (root.surface.heldRingKeys >> parent.index) & 1 ? root.theme.surfaceRingKey : "transparent"
                border.color: root.theme.gridKeyEdge
                border.width: 1
            }
            Text {
                anchors.top: parent.bottom
                anchors.horizontalCenter: parent.horizontalCenter
                text: parent.index < root.surface.ringNames.length ? root.surface.ringNames[parent.index] : ""
                color: root.theme.textDim
                font.family: root.theme.fontFamily
                font.pixelSize: Math.max(9, root.theme.fontSize * 0.85)
            }
        }
    }

    MultiPointTouchArea {
        objectName: "surfaceTouch"
        anchors.fill: parent
        enabled: root.inputEnabled
        mouseEnabled: root.mouseEnabled
        maximumTouchPoints: root.multitouch ? root.maximumTouchPoints : 1
        function each(points, fn) {
            var k = root.keyRect
            for (var i = 0; i < points.length; i++)
                fn(points[i].pointId, (points[i].x - k.x) / k.width, (points[i].y - k.y) / k.height)
        }
        onPressed: (points) => each(points, (id, x, y) => root.surface.touchDown(id, x, y))
        onUpdated: (points) => each(points, (id, x, y) => root.surface.touchMove(id, x, y))
        onReleased: (points) => each(points, (id, x, y) => root.surface.touchUp(id, x, y))
        onCanceled: (points) => each(points, (id, x, y) => root.surface.touchUp(id, x, y))
    }
}
