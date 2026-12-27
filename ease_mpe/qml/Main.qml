// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The standalone window, built from the EaseMpe module's pieces as a host would use them.
// The play mode: the keygrid fills the window under a small settings bar (key S folds it), the
// status line at the bottom, the MIDI monitor (F2) under the grid when shown, the touch debug view
// (D) over the surface or as a panel. Ctrl+M sends the MPE configuration again, F11 toggles
// fullscreen. The window is
// adapted from drivenbymoss-rust sim_common/qml/SimCommon/SimWindow.qml, without the scaled
// surface: the grid takes all the room there is.

import QtQuick
import QtQuick.Controls
import EaseMpe

ApplicationWindow {
    id: window
    width: 1280
    height: 800
    visible: true
    color: easeTheme.background
    title: "ease-mpe"

    EaseTheme { id: easeTheme }

    // The native engine (doc/NATIVE.md): it plays while the window is shown and the touch debug
    // panel isn't, and needs the grid's rect on the screen (fullscreen: window coordinates are
    // screen coordinates). Its touch device plays only while the window is active and, under
    // niri, on the shown workspace: the input gate (ease_mpe/inputgate.py, ease.inputPaused)
    readonly property bool playing: visible && !(ease.debug.visible && ease.debug.panel)
    onPlayingChanged: ease.setScreenActive(playing)
    // The playing surface: the keygrid, the pads (drums, handpan, hands, thunder) or the remote
    // grid (a client's keys: its key area)
    readonly property bool remote: ease.surface === "grid"
    readonly property bool pads: ease.surface !== "keygrid" && !remote
    readonly property Item playing_surface: remote ? remoteSurface.keyArea : pads ? padSurface : keyGrid
    // The remote surface is shown (its client sees GRID_VISIBLE and its other parts' VISIBLE;
    // hidden, also while the input gate pauses the device: every key, button and ring key up)
    Binding { target: ease.grid; property: "visible"; value: window.playing && window.remote && !ease.inputPaused }
    function pushGeometry() {
        // a resize can come before the surface exists (startup): it pushes again when it's there
        if (remote ? !remoteSurface : !playing_surface)
            return
        if (remote) {  // the key area by the layout (the grid item may not have moved yet)
            var k = remoteSurface.keyRect
            var q = remoteSurface.mapToItem(null, k.x, k.y)
            ease.setGridGeometry(q.x, q.y, k.width, k.height, window.width, window.height)
            return
        }
        var item = playing_surface
        var p = item.mapToItem(null, 0, 0)
        ease.setGridGeometry(p.x, p.y, item.width, item.height, window.width, window.height)
    }
    onPlaying_surfaceChanged: pushGeometry()
    onPadsChanged: pushGeometry()
    onRemoteChanged: pushGeometry()
    onWidthChanged: pushGeometry()
    onHeightChanged: pushGeometry()
    Component.onCompleted: { ease.setScreenActive(playing); pushGeometry() }

    Shortcut { sequence: "F2"; onActivated: ease.monitorVisible = !ease.monitorVisible }
    Shortcut { sequence: "S"; onActivated: ease.settingsVisible = !ease.settingsVisible }
    Shortcut { sequence: "D"; onActivated: ease.debug.visible = !ease.debug.visible }
    Shortcut { sequence: "Ctrl+M"; onActivated: ease.sendConfig() }
    // F11: the wish is kept in the bridge (the screen fit asks the compositor only while it holds)
    Shortcut {
        sequence: "F11"
        onActivated: {
            ease.wantFullscreen = !ease.wantFullscreen
            window.visibility = ease.wantFullscreen ? Window.FullScreen : Window.Windowed
        }
    }

    // The settings bar lies over the grid while open when pushing the grid down would leave its
    // rows lower than a touch target (small windows, e.g. 480 x 320)
    readonly property int surfaceRows: remote ? ease.grid.rows : !pads ? ease.rows : ease.surface === "drums" ? ease.settings.drum_rows
                                       : ease.surface === "hands" ? 2 * ease.settings.hands_rows
                                       : ease.surface === "thunder" ? 6 : 3
    readonly property bool overlaySettings: (height - topBar.openHeight - statusBar.height) / Math.max(1, surfaceRows)
                                            < easeTheme.touchTarget

    TopBar {
        id: topBar
        z: 1
        engine: ease
        theme: easeTheme
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
    }

    KeyGrid {
        id: keyGrid
        objectName: "keyGrid"
        showRings: ease.settings.touch_rings !== false
        showRingLabels: ease.settings.touch_ring_labels !== false
        visible: !window.pads && !window.remote
        engine: ease
        theme: easeTheme
        inputEnabled: !ease.nativeInput && visible
        onXChanged: window.pushGeometry()
        onYChanged: window.pushGeometry()
        onWidthChanged: window.pushGeometry()
        onHeightChanged: window.pushGeometry()
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.topMargin: window.overlaySettings ? topBar.foldedHeight : topBar.height
        anchors.bottom: monitor.visible ? monitor.top : statusBar.top
    }

    PadSurface {
        id: padSurface
        objectName: "padSurface"
        showRings: ease.settings.touch_rings !== false
        showRingLabels: ease.settings.touch_ring_labels !== false
        visible: window.pads
        engine: ease
        theme: easeTheme
        inputEnabled: !ease.nativeInput && visible
        onXChanged: window.pushGeometry()
        onYChanged: window.pushGeometry()
        onWidthChanged: window.pushGeometry()
        onHeightChanged: window.pushGeometry()
        anchors.fill: keyGrid
    }

    // The remote surface: the client's grid, and its screen, buttons, knobs and arc when it has
    // them (the key area is the native transform's grid rect; the other parts' touches come back
    // from the engine as samples outside it)
    RemoteSurface {
        id: remoteSurface
        objectName: "remoteSurface"
        visible: window.remote
        surface: ease.grid
        theme: easeTheme
        inputEnabled: !ease.nativeInput && visible
        onKeyRectChanged: window.pushGeometry()
        onKeyAreaChanged: window.pushGeometry()
        onXChanged: window.pushGeometry()
        onYChanged: window.pushGeometry()
        onWidthChanged: window.pushGeometry()
        onHeightChanged: window.pushGeometry()
        anchors.fill: keyGrid
    }

    // The hands' calibration over the playing surface (while it runs; the touches go through)
    HandCalibration {
        id: handCalibration
        objectName: "handCalibration"
        z: 3
        engine: ease
        theme: easeTheme
        anchors.fill: padSurface
    }

    // The touch debug view: over the playing surface (the overlay) or over everything but the
    // status line (the panel; the surface doesn't play meanwhile)
    TouchDebug {
        id: touchDebug
        objectName: "touchDebug"
        z: 2
        engine: ease
        theme: easeTheme
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: ease.debug.panel ? parent.top : keyGrid.top
        anchors.bottom: ease.debug.panel ? statusBar.top : keyGrid.bottom
    }

    MidiMonitor {
        id: monitor
        engine: ease
        theme: easeTheme
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: statusBar.top
        height: Math.min(200, window.height / 3)
    }

    StatusBar {
        id: statusBar
        engine: ease
        theme: easeTheme
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
    }
}
