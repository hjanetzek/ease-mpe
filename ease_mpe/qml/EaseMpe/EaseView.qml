// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The instrument's playing view (doc/EMBEDDING.md "EaseView"): what the settings' surface says,
// the keygrid (KeyGrid), the pads (PadSurface: drums, handpan, hands, thunder) or the remote
// surface (RemoteSurface: a client's grid, screen, buttons, knobs and arc), with what belongs to
// playing: the expression rings and the velocity flash (in KeyGrid and PadSurface), the hands'
// calibration over the surface, the touch debug view over the view (showDebug), the key area's
// rect on the screen for the native transform (engine.setGridGeometry), the native engine on
// while it plays (engine.setScreenActive) and the remote surface shown to its client while it
// plays in grid mode (surface.visible: GRID_VISIBLE and the parts' VISIBLE; hidden, every key,
// button and ring key up).
//
// No chrome: the settings bar, the status line, the MIDI monitor and the window's shortcuts are
// the host's (the standalone's Main.qml is one EaseView with them around it). The mode follows the
// bridge (engine.surface: engine.set("surface", "keygrid" | "drums" | ... | "grid")).
//
// Properties:
//   engine            required: the bridge (ease_mpe.qt_bridge.EaseBridge)
//   surface           the remote surface shown in grid mode (a ease_mpe.qt_surface.SurfaceBridge;
//                     default engine.grid, the bridge's own or the one set_grid gave; null: none)
//   theme             an EaseTheme
//   active            it plays (default true): the native engine on (setScreenActive) and the
//                     remote surface visible to its client while active, visible and not covered by
//                     the touch debug panel; false: shown only, no input. The standalone binds the
//                     window's visibility (the input gate stays the instrument's:
//                     Instrument.set_input_active)
//   multitouch, maximumTouchPoints, mouseEnabled, showNames, showMarkers, showRings,
//   showRingLabels    as KeyGrid's (showRings / showRingLabels default to the settings'
//                     touch_rings / touch_ring_labels)
//   showPanel         the thunder's panel (PadSurface's)
//   showDebug         the touch debug view (TouchDebug, engine.debug.visible) over the view (true);
//                     the standalone has its own over the window (false here); created while shown
//   showCalibration   the hands' calibration (HandCalibration) over the view (true); the standalone
//                     has its own over the window's settings bar too (false here); created while
//                     a calibration runs
//   mode              (read only) "keygrid", "pads" or "grid"
//   playing           (read only) active, visible and not covered by the debug panel
//   playingSurface    (read only) the item the touches are normalised to: the keygrid, the pads, or
//                     the remote surface's key area
//   surfaceRows       (read only) the rows shown (a host sizes its bars by it)
//   keyGrid, padSurface, remoteSurface   (read only) the items: only the mode's exists (created
//                     when the mode is entered, destroyed when it is left), the others null;
//                     remoteSurface null without surface
//   blockInput        the view takes every touch, mouse and wheel event over its rect, played or
//                     not (true): nothing reaches an embedder's items underneath (false: what the
//                     surfaces don't take falls through)
// Functions: pushGeometry() (the view moved by an ancestor the view doesn't see: call it then)

import QtQuick

Item {
    id: view
    required property QtObject engine
    property QtObject surface: engine.grid
    property QtObject theme: EaseTheme {}
    property bool active: true
    property bool multitouch: true
    property int maximumTouchPoints: 10
    property bool mouseEnabled: true
    property bool showNames: true
    property bool showMarkers: true
    property bool showRings: engine.settings.touch_rings !== false
    property bool showRingLabels: engine.settings.touch_ring_labels !== false
    property bool showPanel: true
    property bool showDebug: true
    property bool showCalibration: true
    property bool blockInput: true

    readonly property bool remote: engine.surface === "grid"
    readonly property bool pads: engine.surface !== "keygrid" && !remote
    readonly property string mode: remote ? "grid" : pads ? "pads" : "keygrid"
    readonly property bool playing: active && visible && !(engine.debug.visible && engine.debug.panel)
    readonly property Item keyGrid: keyGridLoader.item
    readonly property Item padSurface: padLoader.item
    readonly property Item remoteSurface: remoteLoader.item
    readonly property Item playingSurface: remote ? (remoteSurface ? remoteSurface.keyArea : null)
                                                  : pads ? padSurface : keyGrid
    readonly property int surfaceRows: remote ? (surface ? surface.rows : 1) : !pads ? engine.rows
                                       : engine.surface === "drums" ? engine.settings.drum_rows
                                       : engine.surface === "hands" ? 2 * engine.settings.hands_rows
                                       : engine.surface === "thunder" ? 6 : 3
    readonly property bool inputOn: active && !engine.nativeInput

    // The native engine: on while the view plays (its device's touches still pass the input gate)
    onPlayingChanged: engine.setScreenActive(playing)

    // The remote surface shown to its client (GRID_VISIBLE): while it plays in grid mode and the
    // input gate is open; another surface (the host switched) or none: the one before hidden
    readonly property bool surfaceShown: playing && remote && !engine.inputPaused
    property QtObject shownSurface: null
    function showSurface() {
        var want = surfaceShown ? surface : null
        if (shownSurface && shownSurface !== want)
            shownSurface.visible = false
        if (want)
            want.visible = true
        shownSurface = want
    }
    onSurfaceShownChanged: showSurface()
    onSurfaceChanged: showSurface()
    Component.onDestruction: if (shownSurface) shownSurface.visible = false

    // The key area's rect in the window (fullscreen: the screen) for the native transform
    readonly property real windowWidth: Window.width
    readonly property real windowHeight: Window.height
    function pushGeometry() {
        // a resize can come before the surface exists (startup): it pushes again when it's there
        if (remote ? !remoteSurface : !playingSurface)
            return
        if (remote) {  // the key area by the layout (the grid item may not have moved yet)
            var k = remoteSurface.keyRect
            var q = remoteSurface.mapToItem(null, k.x, k.y)
            engine.setGridGeometry(q.x, q.y, k.width, k.height, windowWidth, windowHeight)
            return
        }
        var item = playingSurface
        var p = item.mapToItem(null, 0, 0)
        engine.setGridGeometry(p.x, p.y, item.width, item.height, windowWidth, windowHeight)
    }
    onPlayingSurfaceChanged: pushGeometry()
    onPadsChanged: pushGeometry()
    onRemoteChanged: pushGeometry()
    onXChanged: pushGeometry()
    onYChanged: pushGeometry()
    onWidthChanged: pushGeometry()
    onHeightChanged: pushGeometry()
    onWindowWidthChanged: pushGeometry()
    onWindowHeightChanged: pushGeometry()
    Component.onCompleted: { engine.setScreenActive(playing); pushGeometry(); showSurface() }

    // The view owns its rect (blockInput): every touch and mouse event over it stops here, also
    // when the surfaces don't take it (the native engine reads the device, not playing, the input
    // gate closed, a gap or margin), so an embedder's items underneath never get them. Below the
    // surfaces: their own touch areas take theirs first
    MultiPointTouchArea {
        objectName: "easeViewInputBlock"
        anchors.fill: parent
        enabled: view.blockInput
        mouseEnabled: true
        maximumTouchPoints: 20
    }
    WheelHandler { enabled: view.blockInput }

    // Only the mode's surface exists (a Loader each: the others aren't created, nor kept bound to
    // the bridge while hidden; creating one costs tens of ms on a weak device)
    Loader {
        id: keyGridLoader
        anchors.fill: parent
        active: view.mode === "keygrid"
        sourceComponent: KeyGrid {
            objectName: "keyGrid"
            engine: view.engine
            theme: view.theme
            multitouch: view.multitouch
            maximumTouchPoints: view.maximumTouchPoints
            mouseEnabled: view.mouseEnabled
            showNames: view.showNames
            showMarkers: view.showMarkers
            showRings: view.showRings
            showRingLabels: view.showRingLabels
            inputEnabled: view.inputOn
        }
    }

    Loader {
        id: padLoader
        anchors.fill: parent
        active: view.pads
        sourceComponent: PadSurface {
            objectName: "padSurface"
            engine: view.engine
            theme: view.theme
            multitouch: view.multitouch
            maximumTouchPoints: view.maximumTouchPoints
            mouseEnabled: view.mouseEnabled
            showNames: view.showNames
            showMarkers: view.showMarkers
            showRings: view.showRings
            showRingLabels: view.showRingLabels
            showPanel: view.showPanel
            inputEnabled: view.inputOn
        }
    }

    // The remote surface: the client's grid, and its screen, buttons, knobs and arc when it has
    // them (the key area is the native transform's grid rect; the other parts' touches come back
    // from the engine as samples outside it)
    Loader {
        id: remoteLoader
        anchors.fill: parent
        active: view.remote && view.surface !== null
        sourceComponent: RemoteSurface {
            objectName: "remoteSurface"
            surface: view.surface
            theme: view.theme
            multitouch: view.multitouch
            maximumTouchPoints: view.maximumTouchPoints
            mouseEnabled: view.mouseEnabled
            inputEnabled: view.inputOn
            onKeyRectChanged: view.pushGeometry()
            onKeyAreaChanged: view.pushGeometry()
        }
        onLoaded: view.pushGeometry()
    }

    // The hands' calibration over the playing surface (while it runs; the touches go through)
    Loader {
        anchors.fill: parent
        z: 3
        active: view.showCalibration && view.engine.calibration.active === true
        sourceComponent: HandCalibration {
            objectName: "handCalibration"
            engine: view.engine
            theme: view.theme
        }
    }

    // The touch debug view over the view: the overlay (the surface plays on) or the panel (it
    // doesn't meanwhile: playing)
    Loader {
        anchors.fill: parent
        z: 2
        active: view.showDebug && view.engine.debug.visible
        sourceComponent: TouchDebug {
            objectName: "touchDebug"
            engine: view.engine
            theme: view.theme
        }
    }
}
