// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The standalone window, built from the EaseMpe module's pieces as a host would use them: one
// EaseView (the playing view: the keygrid, the pads or the remote surface) under a small settings
// bar (key S folds it), the status line at the bottom, the MIDI monitor (F2) under the view when
// shown, the touch debug view (D) over the view or as a panel. Ctrl+M sends the MPE configuration
// again, F11 toggles fullscreen. The window is adapted from drivenbymoss-rust
// sim_common/qml/SimCommon/SimWindow.qml, without the scaled surface: the grid takes all the room
// there is.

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

    // The playing view (EaseView): the keygrid, the pads or the remote surface. The native engine
    // (doc/NATIVE.md) plays while the window is shown and the touch debug panel isn't; its touch
    // device plays only while the window is active and, under niri, on the shown workspace: the
    // input gate (ease_mpe/inputgate.py, ease.inputPaused)
    readonly property bool playing: easeView.playing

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
    readonly property bool overlaySettings: (height - topBar.openHeight - statusBar.height) / Math.max(1, easeView.surfaceRows)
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

    EaseView {
        id: easeView
        objectName: "easeView"
        engine: ease
        theme: easeTheme
        active: window.visible
        // the window's own, below: the debug panel covers the settings bar too, the calibration
        // lies over the settings bar where that overlays the view (small windows)
        showDebug: false
        showCalibration: false
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.topMargin: window.overlaySettings ? topBar.foldedHeight : topBar.height
        anchors.bottom: monitor.visible ? monitor.top : statusBar.top
    }

    // The hands' calibration over the playing surface (while it runs; the touches go through;
    // created only then)
    Loader {
        z: 3
        anchors.fill: easeView
        active: ease.calibration.active === true
        sourceComponent: HandCalibration {
            objectName: "handCalibration"
            engine: ease
            theme: easeTheme
        }
    }

    // The touch debug view: over the playing surface (the overlay) or over everything but the
    // status line (the panel; the surface doesn't play meanwhile); created only while shown
    Loader {
        z: 2
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: ease.debug.panel ? parent.top : easeView.top
        anchors.bottom: ease.debug.panel ? statusBar.top : easeView.bottom
        active: ease.debug.visible
        sourceComponent: TouchDebug {
            objectName: "touchDebug"
            engine: ease
            theme: easeTheme
        }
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
