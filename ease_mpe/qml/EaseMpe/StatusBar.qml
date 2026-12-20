// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The status line (adapted from drivenbymoss-rust sim_common/qml/SimCommon/StatusBar.qml): the
// engine's statusText, without the help legend.

import QtQuick

Rectangle {
    id: bar
    required property QtObject engine
    property QtObject theme: EaseTheme {}
    height: Math.round(theme.fontSize * 1.6)
    color: theme.bar
    Text {
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: 8
        text: bar.engine.statusText
        color: bar.theme.textDim
        font.family: bar.theme.fontFamily
        font.pixelSize: Math.max(10, bar.theme.fontSize - 2)
        elide: Text.ElideRight
    }
}
