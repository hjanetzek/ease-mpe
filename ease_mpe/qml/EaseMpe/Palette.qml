// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The colours of the cell roles (EigenD's light roles as an idea: a role per cell, mixed with
// the playing state) and of the chrome.

import QtQuick

QtObject {
    readonly property color background: "#121316"
    readonly property color tonic: "#2f63c8"
    readonly property color inScale: "#3a3d47"
    readonly property color outside: "#1d1e23"
    readonly property color held: "#f2c14e"
    readonly property color sounding: "#9c7f32"
    readonly property color text: "#e4e4ea"
    readonly property color textDim: "#7c7d86"
    readonly property color touch: "#ffffff"
    readonly property color bendUp: "#f28c4e"
    readonly property color bendDown: "#4ec2f2"
    readonly property color bar: "#1b1c20"

    function cellColor(role, lit) {
        if (lit === "held") return held
        if (lit === "sounding") return sounding
        if (role === "tonic") return tonic
        if (role === "scale") return inScale
        return outside
    }
}
