// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The keygrid surface: the cells of engine.cells in engine.columns x engine.rows (row 0 at the
// bottom), the touch markers of engine.touches, and one MultiPointTouchArea over everything.
//
// Touch input: MultiPointTouchArea gives every finger its own pointId with x/y for the whole
// time it is down (Wayland and X11 touch events), and with mouseEnabled the mouse acts as one
// more touch point (desktop testing). The positions go to engine.touchDown/touchMove/touchUp
// normalised (x from the left, y from the top). The cells take no input of their own.
//
// The engine interface (qt_bridge.EaseBridge): columns, rows, cells, revision, cellLit(index),
// touches, touchDown/touchMove/touchUp(id, x, y). A touch controller (phase 3) can give its own
// object with the same members.

import QtQuick

Item {
    id: grid
    required property QtObject engine
    property QtObject colors: Palette {}
    property real gap: Math.max(1, Math.min(cellWidth, cellHeight) * 0.03)
    readonly property real cellWidth: width / Math.max(1, engine.columns)
    readonly property real cellHeight: height / Math.max(1, engine.rows)

    Rectangle {
        anchors.fill: parent
        color: grid.colors.background
    }

    Repeater {
        model: grid.engine.cells
        delegate: KeyCell {
            required property var modelData
            required property int index
            info: modelData
            lit: { grid.engine.revision; return grid.engine.cellLit(index) }
            colors: grid.colors
            gap: grid.gap
            x: modelData.col * grid.cellWidth
            y: (grid.engine.rows - 1 - modelData.row) * grid.cellHeight
            width: grid.cellWidth
            height: grid.cellHeight
        }
    }

    Repeater {
        model: grid.engine.touches
        delegate: TouchMarker {
            required property var modelData
            info: modelData
            colors: grid.colors
            gridWidth: grid.width
            gridHeight: grid.height
            cellWidth: grid.cellWidth
        }
    }

    MultiPointTouchArea {
        id: touchArea
        anchors.fill: parent
        mouseEnabled: true
        maximumTouchPoints: 10

        function each(points, fn) {
            for (var i = 0; i < points.length; i++) {
                var p = points[i]
                fn(p.pointId, p.x / grid.width, p.y / grid.height)
            }
        }
        onPressed: (points) => each(points, (id, x, y) => grid.engine.touchDown(id, x, y))
        onUpdated: (points) => each(points, (id, x, y) => grid.engine.touchMove(id, x, y))
        onReleased: (points) => each(points, (id, x, y) => grid.engine.touchUp(id, x, y))
        onCanceled: (points) => each(points, (id, x, y) => grid.engine.touchUp(id, x, y))
    }
}
