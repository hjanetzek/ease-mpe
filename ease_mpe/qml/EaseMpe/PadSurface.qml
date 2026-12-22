// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The pad surfaces (drums, handpan, hands): engine.pads drawn in surface units (pixels = units *
// height; ease_mpe/pads.py), the handpan's dark pan (engine.pan), the hands' clusters
// (engine.padGroups: a faint band through each hand's fields), the touches as rings with a
// strike ripple, and one MultiPointTouchArea over everything (as KeyGrid).
//
// Properties: engine (the bridge: pads, pan, padLit(index), revision, touches,
// touchDown/touchMove/touchUp, optionally qtContact / touchContact), theme, multitouch, maximumTouchPoints, mouseEnabled,
// inputEnabled, showNames, showMarkers, activeTouches (read only), as KeyGrid; showRings,
// showRingLabels: the expression rings (ExpressionRings, VelocityFlash; engine.settings gives
// the Z mapping and the bend), markerSlots: the touches drawn at most.
//
// A pad lights while it is held (a touch landed there) or its note sounds. A touch shows a ring
// at the finger and, around the pad's centre, the ellipse through the finger (its radius is the
// distance, the CC74 source), and around the finger the expression rings (what the touch sends:
// Z, CC74, the angle's CC, the bend; up to two pad radii); a strike sends a ripple out from the
// landing point, as wide as the distance was, and flashes its velocity. Tone fields light while
// they sound.

import QtQuick
import QtQuick.Shapes

Item {
    id: surface
    required property QtObject engine
    property QtObject theme: EaseTheme {}
    property bool multitouch: true
    property int maximumTouchPoints: 10
    property bool mouseEnabled: true
    property bool inputEnabled: true
    property bool showNames: true
    property bool showMarkers: true
    readonly property int activeTouches: touchArea.down
    readonly property real unit: height
    readonly property bool handpan: engine.pan.rx !== undefined
    readonly property bool hands: engine.surface === "hands"
    readonly property var groups: engine.padGroups !== undefined ? engine.padGroups : []
    property bool showRings: true
    property bool showRingLabels: true
    property int markerSlots: Math.max(10, maximumTouchPoints)
    readonly property var touchList: showMarkers ? engine.touches : []
    readonly property var ringSettings: engine.settings !== undefined ? engine.settings : ({})

    // The expression rings' largest radius: twice the pad's drawn radius (its larger half axis)
    function ringRadius(pad) { return pad ? 2 * Math.max(pad.rx, pad.ry) * unit : 0 }

    signal touchPressed(int id, real x, real y)
    signal touchReleased(int id, real x, real y)

    function padLit(i) { engine.revision; return engine.padLit(i) }
    function fieldColor(pad, lit) {
        if (lit === "held") return theme.held
        if (lit === "sounding") return theme.sounding
        if (pad.role === "silent") return theme.outside
        if (handpan) return pad.role === "tonic" ? theme.panTonic : theme.panField
        if (hands) return pad.role === "tonic" ? theme.tonic : theme.inScale
        return theme.pad
    }

    Rectangle {
        anchors.fill: parent
        color: surface.theme.background
    }

    // The pan: a dark disc with a lighter rim (it lights while the shoulder's slap sounds); with
    // handpan_fill a disc stretched to the pan's ellipse
    Rectangle {
        id: pan
        visible: surface.handpan
        readonly property real rx: (surface.engine.pan.rx || 0) * surface.unit
        readonly property real ry: (surface.engine.pan.ry || 0) * surface.unit
        readonly property real r: Math.min(rx, ry)
        readonly property bool slapLit: {
            surface.engine.revision
            for (var i = 0; i < surface.engine.pads.length; i++)
                if (surface.engine.pads[i].kind === "slap" && surface.engine.padLit(i) !== "") return true
            return false
        }
        x: (surface.engine.pan.cx || 0) * surface.unit - r
        y: (surface.engine.pan.cy || 0) * surface.unit - r
        width: 2 * r
        height: width
        radius: width / 2
        transform: Scale {
            origin.x: pan.r; origin.y: pan.r
            xScale: pan.r > 0 ? pan.rx / pan.r : 1
            yScale: pan.r > 0 ? pan.ry / pan.r : 1
        }
        gradient: Gradient {
            GradientStop { position: 0.0; color: surface.theme.panLight }
            GradientStop { position: 1.0; color: surface.theme.panDark }
        }
        border.width: Math.max(3, width * 0.012)
        border.color: slapLit ? surface.theme.held : surface.theme.panRim
    }

    // The hands: each hand's fields on one faint patch (the fields enlarged and a band through
    // them, thumb to little, in one colour: they merge), so the two hands read as hands
    Repeater {
        model: surface.groups
        delegate: Item {
            id: group
            required property var modelData
            anchors.fill: parent
            Shape {
                anchors.fill: parent
                preferredRendererType: Shape.CurveRenderer
                ShapePath {
                    strokeWidth: group.modelData.band * surface.unit
                    strokeColor: surface.theme.handGroup
                    fillColor: "transparent"
                    capStyle: ShapePath.RoundCap
                    joinStyle: ShapePath.RoundJoin
                    PathPolyline {
                        path: group.modelData.points.map((p) => Qt.point(p.x * surface.unit, p.y * surface.unit))
                    }
                }
            }
            Repeater {
                model: group.modelData.fields
                delegate: Shape {
                    id: patch
                    required property int modelData
                    readonly property var pad: surface.engine.pads[modelData]
                    readonly property real m: group.modelData.margin
                    x: pad.cx * surface.unit
                    y: pad.cy * surface.unit
                    rotation: pad.angle * 180 / Math.PI
                    transformOrigin: Item.TopLeft
                    preferredRendererType: Shape.CurveRenderer
                    ShapePath {
                        strokeColor: "transparent"
                        fillColor: surface.theme.handGroup
                        PathAngleArc {
                            radiusX: (patch.pad.rx + patch.m) * surface.unit
                            radiusY: (patch.pad.ry + patch.m) * surface.unit
                            startAngle: 0; sweepAngle: 360
                        }
                    }
                }
            }
        }
    }

    // The fields' active areas (handpan_show_hit): faint dashed outlines, larger than the drawn
    // fields, split between neighbours
    Repeater {
        model: surface.engine.pads
        delegate: Shape {
            id: area
            required property var modelData
            visible: modelData.hitOutline.length > 2
            anchors.fill: parent
            preferredRendererType: Shape.CurveRenderer
            ShapePath {
                strokeWidth: 1.5
                strokeColor: surface.theme.hitOutline
                strokeStyle: ShapePath.DashLine
                dashPattern: [3, 3]
                fillColor: surface.theme.hitFill
                PathPolyline {
                    path: {
                        var points = []
                        var outline = area.modelData.hitOutline
                        // No outline (the areas hidden): an empty path
                        if (!outline || outline.length === 0)
                            return points
                        for (var i = 0; i <= outline.length; i++) {
                            var p = outline[i % outline.length]
                            points.push(Qt.point(p.x * surface.unit, p.y * surface.unit))
                        }
                        return points
                    }
                }
            }
        }
    }

    Repeater {
        model: surface.engine.pads
        delegate: Item {
            id: padItem
            required property var modelData
            required property int index
            readonly property string lit: surface.padLit(index)
            readonly property bool elliptic: modelData.shape === "ellipse"
            visible: modelData.drawn
            x: (modelData.cx - modelData.rx) * surface.unit
            y: (modelData.cy - modelData.ry) * surface.unit
            width: 2 * modelData.rx * surface.unit
            height: 2 * modelData.ry * surface.unit
            rotation: modelData.angle * 180 / Math.PI

            // Ellipses (round drum pads, the handpan's fields): a dimple, lighter in the middle
            Shape {
                anchors.fill: parent
                visible: padItem.elliptic
                preferredRendererType: Shape.CurveRenderer
                ShapePath {
                    strokeWidth: padItem.lit === "held" ? 3 : 1.5
                    strokeColor: padItem.lit === "held" ? surface.theme.marker : surface.theme.padEdge
                    fillGradient: RadialGradient {
                        centerX: padItem.width / 2; centerY: padItem.height / 2
                        focalX: padItem.width / 2; focalY: padItem.height * 0.42
                        centerRadius: Math.max(padItem.width, padItem.height) / 2
                        focalRadius: 0
                        GradientStop { position: 0.0; color: Qt.lighter(surface.fieldColor(padItem.modelData, padItem.lit), 1.35) }
                        GradientStop { position: 1.0; color: Qt.darker(surface.fieldColor(padItem.modelData, padItem.lit), 1.25) }
                    }
                    PathAngleArc {
                        centerX: padItem.width / 2; centerY: padItem.height / 2
                        radiusX: padItem.width / 2 - 1; radiusY: padItem.height / 2 - 1
                        startAngle: 0; sweepAngle: 360
                    }
                }
            }
            // Rectangles and rounded rectangles (drum pads)
            Rectangle {
                anchors.fill: parent
                visible: !padItem.elliptic
                radius: padItem.modelData.corner * surface.unit
                color: surface.fieldColor(padItem.modelData, padItem.lit)
                border.width: padItem.lit === "held" ? 3 : 1
                border.color: padItem.lit === "held" ? surface.theme.marker : surface.theme.padEdge
                Behavior on color { ColorAnimation { duration: 60 } }
            }
            // The label upright, whatever the field's rotation
            Column {
                visible: surface.showNames
                anchors.centerIn: parent
                rotation: -padItem.rotation
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: surface.handpan || surface.hands ? padItem.modelData.name : padItem.modelData.label
                    color: padItem.lit !== "" ? surface.theme.textOnLit : surface.theme.text
                    font.family: surface.theme.fontFamily
                    font.bold: padItem.modelData.role === "tonic"
                    font.pixelSize: Math.max(surface.theme.cellLabelMin,
                                             Math.min(padItem.width, padItem.height)
                                             * (surface.handpan || surface.hands ? 0.26 : 0.14))
                }
                Text {
                    visible: !surface.handpan && padItem.modelData.note !== null
                             && (!surface.hands || surface.ringSettings.hands_show_degrees === true)
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: surface.hands ? String(padItem.modelData.degree + 1) : padItem.modelData.name
                    color: padItem.lit !== "" ? surface.theme.textOnLit
                                              : surface.hands ? surface.theme.text : surface.theme.textDim
                    opacity: surface.hands ? 0.75 : 1
                    font.family: surface.theme.fontFamily
                    font.pixelSize: Math.max(surface.theme.cellLabelMin, Math.min(padItem.width, padItem.height) * 0.1)
                }
            }
        }
    }

    // The touches: a fixed pool of markers (markerSlots), slot i drawing touchList[i]: the list
    // is replaced every frame, the items stay (only their values change)
    Repeater {
        model: surface.markerSlots
        delegate: Item {
            id: mark
            required property int index
            readonly property var info: mark.index < surface.touchList.length ? surface.touchList[mark.index] : null
            readonly property var pad: info && info.pad >= 0 && info.pad < surface.engine.pads.length
                                       ? surface.engine.pads[info.pad] : null
            readonly property real distance: info ? info.distance : 0
            readonly property real px: info ? info.x * surface.width : 0
            readonly property real py: info ? info.y * surface.height : 0
            readonly property real ring: Math.max(surface.theme.markerMin, surface.unit * 0.05)
            visible: info !== null
            anchors.fill: parent

            // The ellipse through the finger around the pad's centre: the distance
            Shape {
                visible: mark.pad !== null && mark.pad.kind !== "slap"
                x: mark.pad ? mark.pad.cx * surface.unit : 0
                y: mark.pad ? mark.pad.cy * surface.unit : 0
                rotation: mark.pad ? mark.pad.angle * 180 / Math.PI : 0
                transformOrigin: Item.TopLeft
                preferredRendererType: Shape.CurveRenderer
                ShapePath {
                    strokeWidth: 2
                    strokeColor: surface.theme.marker
                    strokeStyle: ShapePath.DashLine
                    fillColor: "transparent"
                    PathAngleArc {
                        radiusX: mark.pad ? Math.max(1, Math.min(1.2, mark.distance) * mark.pad.rx * surface.unit) : 1
                        radiusY: mark.pad ? Math.max(1, Math.min(1.2, mark.distance) * mark.pad.ry * surface.unit) : 1
                        startAngle: 0; sweepAngle: 360
                    }
                }
            }
            // The expression sent, around the finger (twice the pad's drawn radius at most)
            ExpressionRings {
                objectName: "expressionRings"
                anchors.fill: parent
                visible: surface.showRings && mark.info !== null && mark.pad !== null
                info: mark.info
                settings: surface.ringSettings
                theme: surface.theme
                cx: mark.px
                cy: mark.py
                maxRadius: surface.ringRadius(mark.pad)
                inner: mark.ring / 2
                bendOn: surface.ringSettings.pad_bend !== undefined && surface.ringSettings.pad_bend !== "off"
                bendSpan: surface.ringSettings.pad_bend_range || 1
                labels: surface.showRingLabels
            }
            // The ring at the finger
            Rectangle {
                x: mark.px - width / 2
                y: mark.py - height / 2
                width: mark.ring
                height: mark.ring
                radius: width / 2
                color: "transparent"
                border.width: 3
                border.color: mark.info && mark.info.stolen ? surface.theme.markerStolen : surface.theme.marker
            }
            // The values (with the rings' labels only the distance)
            Text {
                x: mark.px + mark.ring / 2 + 4
                y: mark.py - mark.ring / 2 - height
                text: !mark.info ? "" : surface.showRings && surface.showRingLabels
                      ? "d " + mark.distance.toFixed(2)
                      : "d " + mark.distance.toFixed(2) + "  CC74 " + mark.info.timbre
                        + (Math.abs(mark.info.bend_semitones) > 0.005 ? "  " + mark.info.bend_semitones.toFixed(2) + " st" : "")
                color: surface.theme.text
                font.family: surface.theme.fontFamily
                font.pixelSize: surface.theme.markerTextSize
                style: Text.Outline
                styleColor: "#000000"
            }
        }
    }

    // The strike ripples and the velocity's flash: one per new touch (the touch list is replaced
    // every frame, so they live apart from the markers), from the landing point; the ripple as
    // wide as the strike's distance from the pad centre
    property var knownTouches: ({})
    onTouchListChanged: {
        var now = {}
        for (var i = 0; i < touchList.length; i++) {
            var t = touchList[i]
            now[t.id] = true
            if (!knownTouches[t.id] && t.pad >= 0 && t.pad < engine.pads.length) {
                var pad = engine.pads[t.pad]
                rippleComponent.createObject(surface, {
                    cx: t.x0 * width, cy: t.y0 * height,
                    reach: Math.max(0.2, Math.min(1, t.distance0)) * Math.min(pad.rx, pad.ry, 0.12) * unit * 1.8})
                if (showRings && t.velocity > 0)
                    flashComponent.createObject(surface, {
                        cx: t.x0 * width, cy: t.y0 * height, velocity: t.velocity,
                        maxRadius: ringRadius(pad), labels: showRingLabels})
            }
        }
        knownTouches = now
    }
    Component {
        id: flashComponent
        VelocityFlash { anchors.fill: parent; theme: surface.theme }
    }
    Component {
        id: rippleComponent
        Rectangle {
            id: ripple
            property real cx: 0
            property real cy: 0
            property real reach: 40
            property real grow: 0
            x: cx - width / 2
            y: cy - height / 2
            width: surface.theme.markerMin + grow * reach
            height: width
            radius: width / 2
            color: "transparent"
            border.width: 3
            border.color: surface.theme.ripple
            opacity: 1 - grow
            NumberAnimation on grow {
                from: 0; to: 1; duration: 500; easing.type: Easing.OutCubic
                onFinished: ripple.destroy()
            }
        }
    }

    MultiPointTouchArea {
        id: touchArea
        property int down: 0
        anchors.fill: parent
        enabled: surface.inputEnabled
        mouseEnabled: surface.mouseEnabled
        maximumTouchPoints: surface.multitouch ? surface.maximumTouchPoints : 1

        // Qt's contact values where they are real (engine.qtContact: X11, eglfs; not Wayland)
        readonly property bool contact: surface.engine.qtContact === true
        function each(points, fn) {
            for (var i = 0; i < points.length; i++) {
                var p = points[i]
                if (contact)
                    surface.engine.touchContact(p.pointId, p.pressure, p.ellipseDiameters.width, p.ellipseDiameters.height)
                fn(p.pointId, p.x / surface.width, p.y / surface.height)
            }
        }
        onPressed: (points) => { down += points.length; each(points, (id, x, y) => { surface.engine.touchDown(id, x, y); surface.touchPressed(id, x, y) }) }
        onUpdated: (points) => each(points, (id, x, y) => surface.engine.touchMove(id, x, y))
        onReleased: (points) => { down = Math.max(0, down - points.length); each(points, (id, x, y) => { surface.engine.touchUp(id, x, y); surface.touchReleased(id, x, y) }) }
        onCanceled: (points) => { down = Math.max(0, down - points.length); each(points, (id, x, y) => { surface.engine.touchUp(id, x, y); surface.touchReleased(id, x, y) }) }
    }
}
