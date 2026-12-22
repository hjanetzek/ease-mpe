// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The keygrid surface: the cells of engine.cells in engine.columns x engine.rows (row 0 at the
// bottom), the touch markers of engine.touches, and one MultiPointTouchArea over everything. It
// fills whatever size it is given (doc/EMBEDDING.md "QML").
//
// Properties:
//   engine            required: the bridge (ease_mpe.qt_bridge.EaseBridge, or an object with the
//                     same members: columns, rows, cells, revision, litRevision, cellLit(index), touches,
//                     touchDown/touchMove/touchUp(id, x, y); optionally qtContact and
//                     touchContact(id, pressure, width, height): Qt's contact values, called
//                     before touchDown / touchMove where qtContact is true)
//   theme             an EaseTheme (colours, type, sizes); bind its properties to the host's theme
//   multitouch        false: one finger at a time (a single-touch screen; zynthian's
//                     Theme.multitouch); true: up to maximumTouchPoints
//   maximumTouchPoints  10
//   mouseEnabled      the mouse plays as one finger (true)
//   inputEnabled      false: the grid only shows (e.g. while an evdev reader plays it)
//   showNames         note names on the cells (true)
//   showMarkers       the touch markers (true)
//   showRings         the expression rings around each touch (ExpressionRings: what it sends,
//                     up to a cell's size; the velocity's flash at the strike; true); they read
//                     engine.settings (the Z mapping) where the engine has it
//   showRingLabels    the rings' values next to them (true)
//   markerSlots       the touches drawn at most (max(10, maximumTouchPoints))
//   activeTouches     (read only) the fingers down on the grid
// Signals (after the engine got the touch; x/y normalised to the grid, y from the top):
//   touchPressed(int id, real x, real y), touchReleased(int id, real x, real y)
//
// Touch input: MultiPointTouchArea gives every finger its own pointId with x/y for the whole
// time it is down (Wayland and X11 touch events), and with mouseEnabled the mouse acts as one
// more touch point (desktop testing). The cells take no input of their own.

import QtQuick

Item {
    id: grid
    required property QtObject engine
    property QtObject theme: EaseTheme {}
    property bool multitouch: true
    property int maximumTouchPoints: 10
    property bool mouseEnabled: true
    property bool inputEnabled: true
    property bool showNames: true
    property bool showMarkers: true
    property bool showRings: true
    property bool showRingLabels: true
    property int markerSlots: Math.max(10, maximumTouchPoints)
    readonly property int activeTouches: touchArea.down
    readonly property var touchList: showMarkers ? engine.touches : []
    readonly property var ringSettings: engine.settings !== undefined ? engine.settings : ({})
    readonly property real cellWidth: width / Math.max(1, engine.columns)
    readonly property real cellHeight: height / Math.max(1, engine.rows)
    readonly property real gap: Math.max(theme.cellGapMin, Math.min(cellWidth, cellHeight) * theme.cellGapScale)

    signal touchPressed(int id, real x, real y)
    signal touchReleased(int id, real x, real y)

    Rectangle {
        anchors.fill: parent
        color: grid.theme.background
    }

    Repeater {
        model: grid.engine.cells
        delegate: KeyCell {
            required property var modelData
            required property int index
            info: modelData
            lit: { grid.engine.litRevision; return grid.engine.cellLit(index) }
            theme: grid.theme
            gap: grid.gap
            showName: grid.showNames
            x: modelData.col * grid.cellWidth
            y: (grid.engine.rows - 1 - modelData.row) * grid.cellHeight
            width: grid.cellWidth
            height: grid.cellHeight
        }
    }

    // The touch markers: a fixed pool (markerSlots), slot i drawing touchList[i] (the list is
    // replaced every frame, the items stay)
    Repeater {
        model: grid.markerSlots
        delegate: TouchMarker {
            required property int index
            info: index < grid.touchList.length ? grid.touchList[index] : null
            theme: grid.theme
            gridWidth: grid.width
            gridHeight: grid.height
            cellWidth: grid.cellWidth
            cellHeight: grid.cellHeight
            settings: grid.ringSettings
            showRings: grid.showRings
            showRingLabels: grid.showRingLabels
        }
    }

    // The velocity's flash: one per new touch, at its landing point
    property var knownTouches: ({})
    onTouchListChanged: {
        var now = {}
        for (var i = 0; i < touchList.length; i++) {
            var t = touchList[i]
            now[t.id] = true
            if (!knownTouches[t.id] && showRings && t.velocity > 0)
                flashComponent.createObject(grid, {cx: t.x0 * width, cy: t.y0 * height, velocity: t.velocity,
                                                   maxRadius: Math.min(cellWidth, cellHeight),
                                                   labels: showRingLabels})
        }
        knownTouches = now
    }
    Component {
        id: flashComponent
        VelocityFlash { anchors.fill: parent; theme: grid.theme }
    }

    MultiPointTouchArea {
        id: touchArea
        property int down: 0
        anchors.fill: parent
        enabled: grid.inputEnabled
        mouseEnabled: grid.mouseEnabled
        maximumTouchPoints: grid.multitouch ? grid.maximumTouchPoints : 1

        // Qt's contact values where they are real (engine.qtContact: X11, eglfs; not Wayland)
        readonly property bool contact: grid.engine.qtContact === true
        function each(points, fn) {
            for (var i = 0; i < points.length; i++) {
                var p = points[i]
                if (contact)
                    grid.engine.touchContact(p.pointId, p.pressure, p.ellipseDiameters.width, p.ellipseDiameters.height)
                fn(p.pointId, p.x / grid.width, p.y / grid.height)
            }
        }
        onPressed: (points) => { down += points.length; each(points, (id, x, y) => { grid.engine.touchDown(id, x, y); grid.touchPressed(id, x, y) }) }
        onUpdated: (points) => each(points, (id, x, y) => grid.engine.touchMove(id, x, y))
        onReleased: (points) => { down = Math.max(0, down - points.length); each(points, (id, x, y) => { grid.engine.touchUp(id, x, y); grid.touchReleased(id, x, y) }) }
        onCanceled: (points) => { down = Math.max(0, down - points.length); each(points, (id, x, y) => { grid.engine.touchUp(id, x, y); grid.touchReleased(id, x, y) }) }
    }
}
