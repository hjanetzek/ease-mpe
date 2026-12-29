// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The remote grid (doc/CONTROL_SURFACE_PLAN.md): a client's keys as monome-like varibright pads,
// square, letterboxed in whatever size it is given; the client's labels on the keys (where there
// is room), its groups as outlines or tinted regions with their names, small touch markers; while
// there is no client, "waiting for <client>…". One MultiPointTouchArea over the key area: the
// touches go to surface.touchDown/touchMove/touchUp normalised to the key area (y from the top).
//
// Properties:
//   surface          required: a ease_mpe.qt_surface.SurfaceBridge (the app's ease.grid)
//   theme            an EaseTheme (gridLed, gridKeyOff, gridKeyEdge, gridCurve, gridKeyRadius, ...)
//   showLabels       the key labels (surface.showLabels: the grid_labels setting)
//   showGroups       the groups (true)
//   showMarkers      the touch markers (true)
//   inputEnabled     false: it only shows (e.g. while an evdev reader plays it)
//   multitouch, maximumTouchPoints, mouseEnabled   as KeyGrid's
//   keyArea          (read only) the item of the keys (its rect is what the touches are
//                    normalised to: the native transform's grid rect)
//   keySize          (read only) a key's pitch in px
//
// Rendering (qt_surface.py): the LEDs are one texture (GridLevels: a texel per key, the varibright
// ramp as its colour table), scaled with nearest filtering; over it a static mask: simple
// (theme.simple, the default) the gaps as plain bars; the rich look the gaps and the keys' rounded
// corners in the background colour and a faint outline per key, a multisampled layer drawn again
// only when the size changes. A change of the LEDs redraws the texture and nothing else. The key area
// is opaque (the mask in theme.background, or theme.gridGap where that is transparent); around
// it, the letterbox, only theme.background.

import QtQuick
import QtQuick.Shapes
import EaseMpeSurface

Item {
    id: root
    required property QtObject surface
    property QtObject theme: EaseTheme {}
    property bool showLabels: surface.showLabels
    property bool showGroups: true
    property bool showMarkers: true
    property bool inputEnabled: true
    property bool multitouch: true
    property int maximumTouchPoints: 10
    property bool mouseEnabled: true
    readonly property int columns: Math.max(1, surface.columns)
    readonly property int rows: Math.max(1, surface.rows)
    readonly property real keySize: Math.max(1, Math.floor(Math.min(width / columns, height / rows)))
    readonly property Item keyArea: keys
    readonly property bool ready: surface.status === "ready"
    readonly property real gap: Math.max(2, keySize * theme.gridGapScale)
    readonly property real labelSize: Math.max(theme.cellLabelMin, keySize * 0.2)
    readonly property bool roomForLabels: keySize >= theme.gridLabelMinKey
    // The mask between the keys must be opaque (the LED texture lies under it): the background,
    // or the theme's gridGap where the background is transparent (a host's own shows around)
    readonly property color maskColor: theme.background.a > 0 ? theme.background : theme.gridGap

    Rectangle {
        anchors.fill: parent
        color: root.theme.background
    }

    Item {
        id: keys
        objectName: "keyArea"
        width: root.keySize * root.columns
        height: root.keySize * root.rows
        anchors.centerIn: parent
        opacity: root.ready ? 1 : 0.35

        GridLevels {
            id: levels
            objectName: "gridLevels"
            anchors.fill: parent
            surface: root.surface
            revision: root.surface.levelRevision
            ledColor: root.theme.gridLed
            offColor: root.theme.gridKeyOff
            curve: root.theme.gridCurve
        }

        // The static mask, simple (theme.simple, the default): the gaps between the keys as plain
        // bars, one batch
        Repeater {
            model: root.theme.simple ? root.columns + 1 : 0
            delegate: Rectangle {
                required property int index
                x: index * root.keySize - root.gap / 2
                width: root.gap
                height: keys.height
                color: root.maskColor
            }
        }
        Repeater {
            model: root.theme.simple ? root.rows + 1 : 0
            delegate: Rectangle {
                required property int index
                y: index * root.keySize - root.gap / 2
                width: keys.width
                height: root.gap
                color: root.maskColor
            }
        }
        // The rich look's: the background with a rounded hole per key, a faint edge around each
        // (built when the size changes; a cached layer, multisampled)
        Shape {
            id: mask
            visible: !root.theme.simple
            anchors.fill: parent
            preferredRendererType: Shape.GeometryRenderer
            layer.enabled: visible
            layer.samples: 4
            readonly property string keysPath: {
                if (!visible)
                    return ""
                var k = root.keySize, g = root.gap / 2, r = Math.min(k * root.theme.gridKeyRadius, k / 2 - g)
                var s = ""
                for (var y = 0; y < root.rows; y++) {
                    for (var x = 0; x < root.columns; x++) {
                        var x0 = x * k + g, y0 = y * k + g, x1 = (x + 1) * k - g, y1 = (y + 1) * k - g
                        s += "M" + (x0 + r) + " " + y0 + "H" + (x1 - r) + "Q" + x1 + " " + y0 + " " + x1 + " " + (y0 + r)
                           + "V" + (y1 - r) + "Q" + x1 + " " + y1 + " " + (x1 - r) + " " + y1
                           + "H" + (x0 + r) + "Q" + x0 + " " + y1 + " " + x0 + " " + (y1 - r)
                           + "V" + (y0 + r) + "Q" + x0 + " " + y0 + " " + (x0 + r) + " " + y0 + "Z"
                    }
                }
                return s
            }
            ShapePath {
                fillColor: root.maskColor
                strokeColor: "transparent"
                fillRule: ShapePath.OddEvenFill
                PathSvg { path: "M0 0H" + keys.width + "V" + keys.height + "H0Z" + mask.keysPath }
            }
            ShapePath {
                fillColor: "transparent"
                strokeColor: root.theme.gridKeyEdge
                strokeWidth: 1
                PathSvg { path: mask.keysPath }
            }
        }

        // The groups: a tinted region (drawn over the keys, faint) or an outline, the name on its
        // top edge
        Repeater {
            model: root.showGroups ? root.surface.groups : []
            delegate: Item {
                required property var modelData
                readonly property real k: root.keySize
                x: modelData.x1 * k + 1
                y: modelData.y1 * k + 1
                width: (modelData.x2 - modelData.x1 + 1) * k - 2
                height: (modelData.y2 - modelData.y1 + 1) * k - 2
                Rectangle {
                    anchors.fill: parent
                    radius: root.keySize * root.theme.gridKeyRadius
                    color: modelData.region ? root.theme.gridRegion : "transparent"
                    border.width: modelData.region ? 0 : Math.max(1.5, root.gap * 0.45)
                    border.color: root.theme.gridGroup
                }
                Rectangle {
                    visible: modelData.name !== "" && root.roomForLabels
                    x: Math.min(parent.width - width, root.keySize * 0.25)
                    y: -height / 2
                    width: groupName.implicitWidth + 8
                    height: groupName.implicitHeight + 2
                    radius: root.theme.simple ? 0 : 3
                    color: root.maskColor
                    Text {
                        id: groupName
                        anchors.centerIn: parent
                        text: modelData.name
                        color: root.theme.gridGroupText
                        font.family: root.theme.fontFamily
                        font.pixelSize: Math.max(root.theme.cellLabelMin, root.labelSize * 0.9)
                    }
                }
            }
        }

        // The key labels (small, over the LED; outlined so they read on any level)
        Repeater {
            model: root.showLabels && root.roomForLabels ? root.surface.labels : []
            delegate: Text {
                required property var modelData
                x: modelData.x * root.keySize + root.gap
                y: modelData.y * root.keySize + root.gap
                width: root.keySize - 2 * root.gap
                height: root.keySize - 2 * root.gap
                text: modelData.text
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                color: root.theme.gridLabel
                style: Text.Outline
                styleColor: root.theme.gridLabelOutline
                font.family: root.theme.fontFamily
                font.pixelSize: root.labelSize
            }
        }

        // The touch markers: small rings at the fingers (a fixed pool, slot i drawing touches[i])
        Repeater {
            model: root.showMarkers ? 10 : 0
            delegate: Rectangle {
                required property int index
                readonly property var info: index < root.surface.touches.length ? root.surface.touches[index] : null
                readonly property real d: Math.max(12, root.keySize * 0.32)
                visible: info !== null
                x: info ? info.x * keys.width - d / 2 : 0
                y: info ? info.y * keys.height - d / 2 : 0
                width: d
                height: d
                radius: d / 2
                antialiasing: !root.theme.simple
                color: "transparent"
                border.width: 2
                border.color: root.theme.marker
                opacity: 0.8
            }
        }

        MultiPointTouchArea {
            anchors.fill: parent
            enabled: root.inputEnabled
            mouseEnabled: root.mouseEnabled
            maximumTouchPoints: root.multitouch ? root.maximumTouchPoints : 1
            function each(points, fn) {
                for (var i = 0; i < points.length; i++)
                    fn(points[i].pointId, points[i].x / keys.width, points[i].y / keys.height)
            }
            onPressed: (points) => each(points, (id, x, y) => root.surface.touchDown(id, x, y))
            onUpdated: (points) => each(points, (id, x, y) => root.surface.touchMove(id, x, y))
            onReleased: (points) => each(points, (id, x, y) => root.surface.touchUp(id, x, y))
            onCanceled: (points) => each(points, (id, x, y) => root.surface.touchUp(id, x, y))
        }
    }

    // No client (yet), or it stopped: what the grid waits for
    Rectangle {
        visible: !root.ready
        anchors.centerIn: parent
        width: waiting.implicitWidth + 40
        height: waiting.implicitHeight + 24
        radius: 8
        color: root.theme.bar
        border.color: root.theme.gridKeyEdge
        Text {
            id: waiting
            objectName: "gridWaiting"
            anchors.centerIn: parent
            text: root.surface.status === "off" ? "grid: off" : root.surface.statusText
            color: root.theme.text
            font.family: root.theme.fontFamily
            font.pixelSize: root.theme.fontSize * 1.4
        }
    }
}
