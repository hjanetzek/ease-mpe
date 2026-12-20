// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The play mode: the keygrid fills the window under a small settings bar (key S folds it), the
// status line at the bottom, the MIDI monitor (F2) under the grid when shown. Ctrl+M sends the MPE
// configuration again, F11 toggles fullscreen. The window is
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
    color: colors.background
    title: "ease-mpe"

    Palette { id: colors }

    Shortcut { sequence: "F2"; onActivated: ease.monitorVisible = !ease.monitorVisible }
    Shortcut { sequence: "S"; onActivated: ease.settingsVisible = !ease.settingsVisible }
    Shortcut { sequence: "Ctrl+M"; onActivated: ease.sendConfig() }
    Shortcut { sequence: "F11"; onActivated: window.visibility = window.visibility === Window.FullScreen ? Window.Windowed : Window.FullScreen }

    TopBar {
        id: topBar
        engine: ease
        colors: colors
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
    }

    KeyGrid {
        id: keyGrid
        objectName: "keyGrid"
        engine: ease
        colors: colors
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: topBar.bottom
        anchors.bottom: monitor.visible ? monitor.top : statusBar.top
    }

    MidiMonitor {
        id: monitor
        engine: ease
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: statusBar.top
        height: 200
    }

    StatusBar {
        id: statusBar
        engine: ease
        colors: colors
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
    }
}
