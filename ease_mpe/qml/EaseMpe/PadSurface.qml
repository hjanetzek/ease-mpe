// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The pad surfaces (drums, handpan, hands, thunder): engine.pads drawn in surface units (pixels =
// units * height; ease_mpe/pads.py), the handpan's dark pan (engine.pan), the hands' clusters
// (engine.padGroups: a faint band through each hand's fields), the thunder's panel
// (engine.padPanel, letterboxed) and its polygon keys (a feather's slide as a gradient from its
// hatched near end), the touches as rings with a strike ripple, and one MultiPointTouchArea over
// everything (as KeyGrid).
//
// Properties: engine (the bridge: pads, pan, padLit(index), revision, litRevision, touches,
// touchDown/touchMove/touchUp, optionally qtContact / touchContact), theme, multitouch, maximumTouchPoints, mouseEnabled,
// inputEnabled, showNames, showMarkers, activeTouches (read only), as KeyGrid; showRings,
// showRingLabels: the expression rings (ExpressionRings, VelocityFlash; engine.settings gives
// the Z mapping and the bend), markerSlots: the touches drawn at most; showPanel: the thunder's
// rounded panel behind its keys (false: the keys straight on theme.background, e.g. a host's own
// with background "transparent").
//
// A pad lights while it is held (a touch landed there) or its note sounds. A touch shows a ring
// at the finger and, around the pad's centre, the ellipse through the finger (its radius is the
// distance, the CC74 source), and around the finger the expression rings (what the touch sends:
// Z, CC74, the angle's CC, the bend; up to two pad radii); a strike sends a ripple out from the
// landing point, as wide as the distance was, and flashes its velocity. Tone fields light while
// they sound.
//
// Rendering (weak GPUs, e.g. a Mali on panfrost: doc/QML_PERFORMANCE.md): everything that changes only
// with the layout or a lit pad (the panel, the pan, the hands' patches, the areas, the pads and
// their labels) is one layer (padLayer: a texture of the surface's size, drawn again only when a
// pad lights or goes out), its shapes triangulated (Shape.GeometryRenderer: straight-edged); only
// the touches (markers, rings, ripples) draw live on top. theme.simple (the default): plain fills,
// no edges, square drum pads, no colour fades, the layer not multisampled; the rich look: the
// gradients, the edges, rounded drum pads, the layer 4x multisampled (it smooths the edges). Nothing in the layer reads per-touch state: the pads bind engine.litRevision (bumped when
// the lit pads change), not engine.revision (every finger move).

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
    readonly property bool thunder: engine.surface === "thunder"
    // engine.pads converted once per layout: each read of a bridge's list property converts the
    // whole list (the thunder's pads with their vertices: milliseconds), so nothing per touch reads it
    readonly property var pads: engine.pads
    // The slap fields' indices (the pan's rim lights while one sounds)
    readonly property var slapIndices: {
        var out = []
        for (var i = 0; i < pads.length; i++)
            if (pads[i].kind === "slap") out.push(i)
        return out
    }
    readonly property var panel: engine.padPanel !== undefined ? engine.padPanel : ({})
    readonly property var groups: engine.padGroups !== undefined ? engine.padGroups : []
    property bool showRings: true
    property bool showPanel: true
    property bool showRingLabels: true
    property int markerSlots: Math.max(10, maximumTouchPoints)
    readonly property var touchList: showMarkers ? engine.touches : []
    readonly property var ringSettings: engine.settings !== undefined ? engine.settings : ({})

    // The expression rings' largest radius: twice the pad's drawn radius (its larger half axis;
    // a polygon's at most 0.09 of the height: the long feathers)
    function ringRadius(pad) {
        if (!pad) return 0
        var r = Math.max(pad.rx, pad.ry)
        return 2 * (pad.shape === "polygon" ? Math.min(r, 0.09) : r) * unit
    }
    // A thunder key's colour: lit, the function buttons, the programmer's bar, silent, the keys
    function thunderColor(pad, lit) {
        if (lit === "held") return theme.held
        if (lit === "sounding") return theme.sounding
        if (pad.action === "modifier") return theme.thunderBar
        if (pad.kind === "function") return theme.thunderFunction
        if (pad.role === "silent") return theme.outside
        return theme.thunderKey
    }
    // The controller a control pad's ring shows: k 0 (x), 1 (y), 2 (z) of an xyz pad, else its one
    function ccLabel(pad, k) {
        if (!pad || pad.action === "note") return ""
        if (pad.action === "xyz") {
            var c = pad.ccs[k]
            return ["X", "Y", "Z"][k] + (c !== null && c !== undefined ? " CC" + c : "")
        }
        return pad.ccs.length > 0 ? "CC" + pad.ccs[0] : ""
    }
    function polygonPath(vertices, ox, oy, cx, cy, k) {
        var points = []
        if (!vertices) return points
        for (var i = 0; i <= vertices.length; i++) {
            var v = vertices[i % vertices.length]
            points.push(Qt.point((cx + (v.x - cx) * k - ox) * unit, (cy + (v.y - cy) * k - oy) * unit))
        }
        return points
    }

    signal touchPressed(int id, real x, real y)
    signal touchReleased(int id, real x, real y)

    function padLit(i) { engine.litRevision; return engine.padLit(i) }
    function fieldColor(pad, lit) {
        if (lit === "held") return theme.held
        if (lit === "sounding") return theme.sounding
        if (pad.role === "silent") return theme.outside
        if (handpan) return pad.role === "tonic" ? theme.panTonic : theme.panField
        if (hands) return pad.role === "tonic" ? theme.tonic : theme.inScale
        return theme.pad
    }

    // What changes only with the layout or a lit pad: one cached layer (see the top)
    Item {
        id: padLayer
        objectName: "padLayer"
        anchors.fill: parent
        readonly property bool cached: layer.enabled
        layer.enabled: surface.visible && surface.pads.length > 0
        // multisampled in the rich look only: re-rendering a 4x layer when a pad lights took ~20 ms
        // of the Duet's GPU (a missed frame), a plain one ~5 ms
        layer.samples: surface.theme.simple ? 0 : 4

        Rectangle {
            anchors.fill: parent
            color: surface.theme.background
        }

        // The thunder's panel (its aspect kept: letterboxed; showPanel)
        Rectangle {
            objectName: "thunderPanel"
            visible: surface.showPanel && surface.panel.width !== undefined
            x: (surface.panel.x || 0) * surface.unit
            y: (surface.panel.y || 0) * surface.unit
            width: (surface.panel.width || 0) * surface.unit
            height: (surface.panel.height || 0) * surface.unit
            radius: surface.theme.simple ? 0 : height * 0.04
            color: surface.theme.thunderPanel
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
                var slaps = surface.slapIndices
                for (var i = 0; i < slaps.length; i++)
                    if (surface.padLit(slaps[i]) !== "") return true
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
                    preferredRendererType: Shape.GeometryRenderer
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
                        readonly property var pad: surface.pads[modelData]
                        readonly property real m: group.modelData.margin
                        x: pad.cx * surface.unit
                        y: pad.cy * surface.unit
                        rotation: pad.angle * 180 / Math.PI
                        transformOrigin: Item.TopLeft
                        preferredRendererType: Shape.GeometryRenderer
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
            model: surface.pads
            delegate: Shape {
                id: area
                required property var modelData
                visible: modelData.hitOutline.length > 2
                anchors.fill: parent
                preferredRendererType: Shape.GeometryRenderer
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
            model: surface.pads
            delegate: Item {
                id: padItem
                required property var modelData
                required property int index
                readonly property string lit: surface.padLit(index)
                readonly property bool elliptic: modelData.shape === "ellipse"
                readonly property bool polygon: modelData.shape === "polygon"
                visible: modelData.drawn
                x: (modelData.cx - modelData.rx) * surface.unit
                y: (modelData.cy - modelData.ry) * surface.unit
                width: 2 * modelData.rx * surface.unit
                height: 2 * modelData.ry * surface.unit
                rotation: modelData.angle * 180 / Math.PI

                // Ellipses (round drum pads, the handpan's fields): a dimple, lighter in the middle
                Shape {
                    id: ellipseShape
                    anchors.fill: parent
                    visible: padItem.elliptic
                    preferredRendererType: Shape.GeometryRenderer
                    // the rich look's (theme.simple false; simple: the plain colour, no edge)
                    readonly property ShapeGradient dimple: RadialGradient {
                        centerX: padItem.width / 2; centerY: padItem.height / 2
                        focalX: padItem.width / 2; focalY: padItem.height * 0.42
                        centerRadius: Math.max(padItem.width, padItem.height) / 2
                        focalRadius: 0
                        GradientStop { position: 0.0; color: Qt.lighter(surface.fieldColor(padItem.modelData, padItem.lit), 1.35) }
                        GradientStop { position: 1.0; color: Qt.darker(surface.fieldColor(padItem.modelData, padItem.lit), 1.25) }
                    }
                    ShapePath {
                        strokeWidth: surface.theme.simple ? -1 : padItem.lit === "held" ? 3 : 1.5
                        strokeColor: padItem.lit === "held" ? surface.theme.marker : surface.theme.padEdge
                        fillColor: surface.fieldColor(padItem.modelData, padItem.lit)
                        fillGradient: surface.theme.simple ? null : ellipseShape.dimple
                        PathAngleArc {
                            centerX: padItem.width / 2; centerY: padItem.height / 2
                            radiusX: padItem.width / 2 - 1; radiusY: padItem.height / 2 - 1
                            startAngle: 0; sweepAngle: 360
                        }
                    }
                }
                // Polygons (the thunder's keys): a gradient along a feather's slide, from its near end
                // (darker, the hatch marks) to its far end; else a faint one from the top
                Shape {
                    id: polygonShape
                    anchors.fill: parent
                    visible: padItem.polygon
                    preferredRendererType: Shape.GeometryRenderer
                    readonly property var axis: padItem.modelData.axis
                    readonly property real ox: padItem.modelData.cx - padItem.modelData.rx
                    readonly property real oy: padItem.modelData.cy - padItem.modelData.ry
                    readonly property color fill: padItem.polygon ? surface.thunderColor(padItem.modelData, padItem.lit) : "black"
                    // the rich look's (theme.simple false; simple: the plain colour, no edge)
                    readonly property ShapeGradient slide: LinearGradient {
                        x1: polygonShape.axis ? (polygonShape.axis.x0 - polygonShape.ox) * surface.unit : padItem.width / 2
                        y1: polygonShape.axis ? (polygonShape.axis.y0 - polygonShape.oy) * surface.unit : 0
                        x2: polygonShape.axis ? (polygonShape.axis.x1 - polygonShape.ox) * surface.unit : padItem.width / 2
                        y2: polygonShape.axis ? (polygonShape.axis.y1 - polygonShape.oy) * surface.unit : padItem.height
                        GradientStop { position: 0.0; color: polygonShape.axis ? Qt.darker(polygonShape.fill, 1.25) : Qt.lighter(polygonShape.fill, 1.08) }
                        GradientStop { position: 1.0; color: polygonShape.axis ? Qt.lighter(polygonShape.fill, 1.1) : Qt.darker(polygonShape.fill, 1.08) }
                    }
                    ShapePath {
                        strokeWidth: surface.theme.simple ? -1 : padItem.lit === "held" ? 3 : 1
                        strokeColor: padItem.lit === "held" ? surface.theme.marker : surface.theme.thunderKeyEdge
                        joinStyle: ShapePath.RoundJoin
                        fillColor: polygonShape.fill
                        fillGradient: surface.theme.simple ? null : polygonShape.slide
                        PathPolyline {
                            path: padItem.polygon ? surface.polygonPath(padItem.modelData.vertices, polygonShape.ox,
                                                                         polygonShape.oy, 0, 0, 1) : []
                        }
                    }
                    // The hatch marks at a feather's near end: four short slanted strokes
                    ShapePath {
                        strokeWidth: Math.max(1.5, surface.unit * 0.004)
                        strokeColor: polygonShape.axis ? Qt.rgba(surface.theme.thunderHatch.r, surface.theme.thunderHatch.g,
                                                                 surface.theme.thunderHatch.b, 0.75) : "transparent"
                        fillColor: "transparent"
                        capStyle: ShapePath.RoundCap
                        PathMultiline {
                            paths: {
                                var a = polygonShape.axis
                                if (!a) return []
                                var u = surface.unit
                                var nx = (a.x0 - polygonShape.ox) * u, ny = (a.y0 - polygonShape.oy) * u
                                var dx = (a.x1 - a.x0) * u, dy = (a.y1 - a.y0) * u
                                var len = Math.sqrt(dx * dx + dy * dy)
                                // across: mirrored with the axis (the right half's marks the left's mirror image)
                                var ax = dx / len, ay = dy / len, side = ax >= 0 ? 1 : -1, rx = -ay * side, ry = ax * side
                                var w = a.across * u
                                var lines = []
                                for (var k = 0; k < 4; k++) {
                                    var o = (k - 1.5) * 0.17 * w
                                    var sx = nx + ax * 0.22 * w + rx * o, sy = ny + ay * 0.22 * w + ry * o
                                    lines.push([Qt.point(sx, sy), Qt.point(sx + ax * 0.3 * w + rx * 0.12 * w,
                                                                           sy + ay * 0.3 * w + ry * 0.12 * w)])
                                }
                                return lines
                            }
                        }
                    }
                }
                // Rectangles and rounded rectangles (drum pads)
                Rectangle {
                    anchors.fill: parent
                    visible: !padItem.elliptic && !padItem.polygon
                    radius: surface.theme.simple ? 0 : padItem.modelData.corner * surface.unit
                    color: surface.fieldColor(padItem.modelData, padItem.lit)
                    border.width: surface.theme.simple ? 0 : padItem.lit === "held" ? 3 : 1
                    border.color: padItem.lit === "held" ? surface.theme.marker : surface.theme.padEdge
                    Behavior on color { enabled: !surface.theme.simple; ColorAnimation { duration: 60 } }
                }
                // A thunder key's labels: its letter, the note number (or its controller) and name; on
                // a feather towards its far end (as on the overlay)
                Column {
                    visible: surface.showNames && padItem.polygon
                    anchors.centerIn: parent
                    readonly property var pad: padItem.modelData
                    readonly property var axis: pad.axis
                    anchors.horizontalCenterOffset: axis ? (axis.x0 + 0.68 * (axis.x1 - axis.x0) - pad.cx) * surface.unit : 0
                    anchors.verticalCenterOffset: axis ? (axis.y0 + 0.68 * (axis.y1 - axis.y0) - pad.cy) * surface.unit : 0
                    readonly property real size: surface.unit * 0.042
                    readonly property color ink: padItem.lit !== "" ? surface.theme.textOnLit
                                                 : padItem.modelData.action === "modifier" ? surface.theme.thunderFunction
                                                 : surface.theme.thunderText
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        visible: parent.pad.kind !== "function"
                        text: parent.pad.label
                        color: parent.ink
                        opacity: 0.7
                        font.family: surface.theme.fontFamily
                        font.pixelSize: Math.max(surface.theme.cellLabelMin, parent.size * 0.5)
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: {
                            var p = parent.pad
                            if (p.kind === "function") return p.action === "modifier" ? "1–9 preset" : p.label
                            if (p.action === "xyz") return "X Y Z"
                            if (p.action !== "note") return p.ccs.length > 0 ? "CC " + p.ccs[0] : ""
                            return p.note !== null ? String(p.note) : ""
                        }
                        color: parent.ink
                        font.family: surface.theme.fontFamily
                        font.bold: parent.pad.kind !== "function" || parent.pad.action === "modifier"
                        font.pixelSize: Math.max(surface.theme.cellLabelMin,
                                                 parent.pad.kind === "function" || parent.pad.role === "cc"
                                                 ? parent.size * 0.72 : parent.size)
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        visible: text !== ""
                        text: parent.pad.action === "xyz" ? "CC " + parent.pad.ccs.filter((c) => c !== null).join(" ")
                              : parent.pad.action === "note" ? parent.pad.name : ""
                        color: parent.ink
                        opacity: 0.85
                        font.family: surface.theme.fontFamily
                        font.pixelSize: Math.max(surface.theme.cellLabelMin, parent.size * 0.55)
                    }
                }
                // The label upright, whatever the field's rotation
                Column {
                    visible: surface.showNames && !padItem.polygon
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

    }

    // The touches: a fixed pool of markers (markerSlots), slot i drawing touchList[i]: the list
    // is replaced every frame, the items stay (only their values change)
    Repeater {
        model: surface.markerSlots
        delegate: Item {
            id: mark
            required property int index
            readonly property var info: mark.index < surface.touchList.length ? surface.touchList[mark.index] : null
            readonly property var pad: info && info.pad >= 0 && info.pad < surface.pads.length
                                       ? surface.pads[info.pad] : null
            readonly property real distance: info ? info.distance : 0
            readonly property real px: info ? info.x * surface.width : 0
            readonly property real py: info ? info.y * surface.height : 0
            readonly property real ring: Math.max(surface.theme.markerMin, surface.unit * 0.05)
            visible: info !== null
            anchors.fill: parent

            // A polygon's distance: the polygon through the finger, scaled about its centre; a
            // feather's slide: a line across it at the finger's position along it
            Shape {
                visible: mark.pad !== null && mark.pad.shape === "polygon"
                anchors.fill: parent
                // simple: triangulated, solid (the curve renderer's dashes rebuilt per frame cost
                // ~1 ms on the Duet)
                preferredRendererType: surface.theme.simple ? Shape.GeometryRenderer : Shape.CurveRenderer
                ShapePath {
                    strokeWidth: 2
                    strokeColor: surface.theme.marker
                    strokeStyle: surface.theme.simple ? ShapePath.SolidLine : ShapePath.DashLine
                    fillColor: "transparent"
                    PathPolyline {
                        path: {
                            var p = mark.pad
                            if (!p || p.shape !== "polygon") return []
                            if (p.axis) {
                                var a = p.axis, u = surface.unit
                                var dx = a.x1 - a.x0, dy = a.y1 - a.y0
                                var len = Math.sqrt(dx * dx + dy * dy)
                                var ax = dx / len, ay = dy / len
                                var fx = mark.px / u - a.x0, fy = mark.py / u - a.y0
                                var t = Math.max(0, Math.min(len, fx * ax + fy * ay))
                                var cx = a.x0 + ax * t, cy = a.y0 + ay * t
                                return [Qt.point((cx + ay * a.across) * u, (cy - ax * a.across) * u),
                                        Qt.point((cx - ay * a.across) * u, (cy + ax * a.across) * u)]
                            }
                            return surface.polygonPath(p.vertices, 0, 0, p.cx, p.cy, Math.max(0.02, Math.min(1.2, mark.distance)))
                        }
                    }
                }
            }
            // The ellipse through the finger around the pad's centre: the distance
            Shape {
                visible: mark.pad !== null && mark.pad.kind !== "slap" && mark.pad.shape !== "polygon"
                x: mark.pad ? mark.pad.cx * surface.unit : 0
                y: mark.pad ? mark.pad.cy * surface.unit : 0
                rotation: mark.pad ? mark.pad.angle * 180 / Math.PI : 0
                transformOrigin: Item.TopLeft
                // simple: triangulated, solid (the curve renderer's dashes rebuilt per frame cost
                // ~1 ms on the Duet)
                preferredRendererType: surface.theme.simple ? Shape.GeometryRenderer : Shape.CurveRenderer
                ShapePath {
                    strokeWidth: 2
                    strokeColor: surface.theme.marker
                    strokeStyle: surface.theme.simple ? ShapePath.SolidLine : ShapePath.DashLine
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
                info: surface.showRings ? mark.info : null  // hidden: its bindings don't follow the touch
                settings: surface.ringSettings
                theme: surface.theme
                cx: mark.px
                cy: mark.py
                maxRadius: surface.ringRadius(mark.pad)
                inner: mark.ring / 2
                bendOn: mark.pad && mark.pad.axis ? surface.ringSettings.thunder_feather_bend !== 0
                        : surface.ringSettings.pad_bend !== undefined && surface.ringSettings.pad_bend !== "off"
                bendSpan: mark.pad && mark.pad.axis ? Math.abs(surface.ringSettings.thunder_feather_bend || 1)
                          : surface.ringSettings.pad_bend_range || 1
                timbreLabel: mark.pad && mark.pad.action !== "note" ? surface.ccLabel(mark.pad, mark.pad.action === "xyz" ? 1 : 0) : "CC74"
                ccLabel: mark.pad && mark.pad.action === "xyz" ? surface.ccLabel(mark.pad, 0) : ""
                zLabel: mark.pad && mark.pad.action === "xyz" ? surface.ccLabel(mark.pad, 2) : ""
                labels: surface.showRingLabels
            }
            // The ring at the finger
            Rectangle {
                x: mark.px - width / 2
                y: mark.py - height / 2
                width: mark.ring
                height: mark.ring
                radius: width / 2
                antialiasing: !surface.theme.simple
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
            if (!knownTouches[t.id] && t.pad >= 0 && t.pad < pads.length) {
                var pad = pads[t.pad]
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
            antialiasing: !surface.theme.simple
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
