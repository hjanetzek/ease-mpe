// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// The look of the EaseMpe pieces: colours, type and sizes, every one a property with a default, so
// a host binds them to its own theme (doc/EMBEDDING.md "Theme"):
//
//     KeyGrid { engine: bridge; theme: EaseTheme { tonic: Theme.select; text: Theme.text } }
//
// The cell colours follow EigenD's light roles as an idea: a role per cell (tonic, in scale,
// outside), mixed with the playing state (held, sounding; echo for notes coming in, phase 2).

import QtQuick

QtObject {
    // The look's weight: simple (the default) is plain and cheap to draw on a weak GPU (the Duet's
    // Mali on panfrost: doc/QML_PERFORMANCE.md): square cells and keys, no outline on a held cell, no
    // antialiased edges, no multisampled cached layers, no colour fades; the state still reads
    // by colour. false: the rich look (rounded, outlined, smoothed edges)
    property bool simple: true

    // Cells by role and state
    property color background: "#121316"
    property color tonic: "#2f63c8"
    property color inScale: "#3a3d47"
    property color outside: "#1d1e23"
    property color held: "#f2c14e"
    property color sounding: "#9c7f32"
    property color echo: "#3f8f6a"
    // Text: on cells, dimmed (outside cells, the chrome's labels), on a lit cell
    property color text: "#e4e4ea"
    property color textDim: "#7c7d86"
    property color textOnLit: "#1a1a1a"
    // Touch markers: the ring and its trail, a stolen note's ring, the bend bar up / down
    property color marker: "#ffffff"
    property color markerStolen: "#808080"
    property color bendUp: "#f28c4e"
    property color bendDown: "#4ec2f2"
    // The expression rings (ExpressionRings, VelocityFlash): Z, CC74, the bend's arc, the extra
    // CC, the velocity's flash, the scale circle (the largest value)
    property color zRing: "#ff6fd8"
    property color timbreRing: "#5ee0a0"
    property color bendRing: "#f28c4e"
    property color ccRing: "#a08cff"
    property color velocityRing: "#ff5c5c"
    property color ringScale: "#33ffffff"
    // Pads: a drum pad and its edge, the handpan's pan (light top, dark bottom, the rim), its
    // fields (the ding's pitch class, the others), the strike ripple
    property color pad: "#3a3d47"
    property color padEdge: "#5a5e6b"
    property color panLight: "#2b2d33"
    property color panDark: "#0f1013"
    property color panRim: "#5b4a33"
    property color hitOutline: "#80f2c14e"    // the fields' active areas (handpan_show_hit)
    property color hitFill: "#14f2c14e"
    property color panTonic: "#3c5f9e"
    property color panField: "#43464f"
    property color ripple: "#f2c14e"
    // The hands: the faint patch under each hand's fields
    property color handGroup: "#1f2229"
    // The thunder layout: the panel, its keys (and their edge, the slide's far end lighter), the
    // function buttons and the programmer's bar, the hatch marks at the feathers' near ends, the
    // keys' text
    property color thunderPanel: "#2a2b2d"
    property color thunderKey: "#00b2a2"
    property color thunderKeyEdge: "#007d72"
    property color thunderFunction: "#1c1d1f"
    property color thunderBar: "#00b2a2"
    property color thunderHatch: "#e6fffb"
    property color thunderText: "#ffffff"
    // The remote grid (RemoteGrid): the LED at full level (a warm white), a key at level 0, the
    // keys' faint edge, the brightness curve (level / 15 * intensity / 15) ** gridCurve, the
    // labels and their outline, a group's outline, a region's tint, a group's name
    property color gridLed: "#fff1d6"
    property color gridKeyOff: "#26272d"
    property color gridKeyEdge: "#3a3c45"
    property real gridCurve: 0.8
    property color gridLabel: "#f4f4f8"
    property color gridLabelOutline: "#000000"
    property color gridGroup: "#b0f2c14e"
    property color gridRegion: "#283f8fd8"
    property color gridGroupText: "#f2c14e"
    property color gridGap: "#121316"          // between the keys where background is transparent
    // The remote surface's other parts (RemoteSurface): the screen's frame, a button (norns' key)
    // and its pressed face, a button's light (its level mixes gridKeyOff towards gridLed), a
    // knob's face, rim and pointer, a ring's dot and its key pressed, the parts greyed while the
    // client starts (its controls may not respond yet: surfaceStartingOpacity)
    property color surfaceScreenEdge: "#3a3c45"
    property color surfaceButton: "#2c2e35"
    property color surfaceButtonPressed: "#f2c14e"
    property color surfaceKnob: "#24262c"
    property color surfaceKnobRim: "#4a4d58"
    property color surfaceKnobPointer: "#f4f4f8"
    property color surfaceRingDot: "#ff9a3c"
    property color surfaceRingKey: "#806f5a3c"
    property real surfaceStartingOpacity: 0.4
    // The bars around the grid (settings, status)
    property color bar: "#1b1c20"

    // Type: the family ("" Qt's default), the chrome's text size in px, the note names' size as
    // a part of the cell's smaller side (and their least px), the marker's value text size
    property string fontFamily: ""
    property real fontSize: 14
    property real cellLabelScale: 0.2
    property real cellLabelMin: 9
    property real markerTextSize: 12

    // Sizes: the gap around a cell as a part of its smaller side (and its least px), the
    // corner radius as a part of its smaller side (0 while simple), touch targets of the chrome (px, >= 40),
    // the least touch ring
    property real cellGapScale: 0.03
    property real cellGapMin: 1
    property real cellRadius: simple ? 0 : 0.08
    property real touchTarget: 44
    property real markerMin: 28
    // The remote grid: the gap between keys and the corner radius as parts of a key's pitch (0
    // while simple), the least key size (px) that shows labels
    property real gridGapScale: 0.08
    property real gridKeyRadius: simple ? 0 : 0.12
    property real gridLabelMinKey: 36

    function cellColor(role, lit) {
        if (lit === "held") return held
        if (lit === "sounding") return sounding
        if (lit === "echo") return echo
        if (role === "tonic") return tonic
        if (role === "scale") return inScale
        return outside
    }
}
