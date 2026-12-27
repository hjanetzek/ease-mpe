# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The command line and the run: ``python3 -m ease_mpe`` or ``run.sh`` (see ``--help``).

The run scaffolding (the ALSA client with ``--connect``, the QML engine, ``--quit-after`` /
``--screenshot`` for offscreen runs, ``--no-gui`` on a plain loop, the session with the scripted
touches, ``--dump`` and ``--control``) is adapted from drivenbymoss-rust
support/controller_simulator/sim_common/app.py and midi_simulator/main.py.

The settings: the saved ones (app_settings.py, README "Saved settings"), then the options given
on the command line on top (only those given: ``explicit_options``); saved again when changed.
"""

import argparse
import os
import signal
import sys
import time

from . import app_settings, qml_import_path
from .control import Controller, Session
from .expression import MapError, parse_map
from .instrument import Instrument
from . import tunings as tn
from .scaler import SCALES
from .pads import HANDPAN_SCALES
from .settings import (DRUM_SHAPES, GRID_SIZES, HANDS_ASSIGNS, LAYOUTS, MODES, PAD_BENDS, PAD_VELOCITIES,
                       SURFACES, Settings, SettingsError, Y_MODES, parse_channels)
from .touch import ScriptError, parse_touch

DEFAULT_CLIENT = "ease-mpe"
DEFAULT_PORT = "MPE out"


class _AppendTouch(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        try:
            action = parse_touch(values)
        except ScriptError as ex:
            raise argparse.ArgumentError(self, str(ex)) from None
        touches = list(getattr(namespace, "touches", None) or [])
        touches.append(action)
        setattr(namespace, "touches", touches)


class _Formatter(argparse.ArgumentDefaultsHelpFormatter):
    """The defaults in the help, except for flags and empty ones."""

    def _get_help_string(self, action):
        if action.default is None or isinstance(action.default, bool) or action.default == [] \
                or action.default is argparse.SUPPRESS:
            return action.help
        return super()._get_help_string(action)


SETTING_ARGS = ("scale", "tonic", "octave", "layout", "row_offset", "row_unit", "columns", "rows", "y_mode",
                "y_drag_range", "in_tune", "velocity", "velocity_source", "velocity_in_min", "velocity_in_max", "mode",
                "member_count", "bend_range", "master_bend_range", "channel_bend_range", "surface", "drum_columns",
                "drum_rows", "drum_gap", "drum_shape", "drum_base", "drum_notes", "handpan_scale", "handpan_transpose",
                "handpan_slap", "pad_velocity", "pad_velocity_centre", "pad_velocity_edge", "pad_timbre_centre",
                "pad_timbre_edge", "pad_curve", "pad_angle_cc", "pad_bend", "pad_bend_range", "drum_hit_scale",
                "handpan_hit_scale", "handpan_hit_max", "pad_timbre_margin", "touch_rings", "touch_ring_labels",
                "hands_assign", "hands_row_offset", "hands_rows", "hands_size", "hands_spread", "hands_arc",
                "hands_thumb", "hands_hit_scale", "hands_show_degrees", "hands_rotate", "hands_row_fan",
                "thunder_preset", "thunder_hex_cc", "thunder_button_cc", "thunder_feather_bend", "thunder_hit_scale",
                "tuning", "tuning_root", "tuning_reference_hz", "glide_quantize", "glide_magnet", "glide_slew_ms",
                "grid_client", "grid_slide", "grid_labels", "grid_size", "grid_screen", "grid_controls", "grid_arc")


NO_CHANNEL = -1


def channel_arg(text: str) -> int:
    """A channel on the command line: 1..16 as 0-based, or "none" as NO_CHANNEL."""
    if text.strip().lower() == "none":
        return NO_CHANNEL
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("a MIDI channel 1..16 or none") from None
    if not 1 <= value <= 16:
        raise argparse.ArgumentTypeError("a MIDI channel 1..16")
    return value - 1


def channels_arg(text: str) -> tuple[int, ...]:
    """Channels on the command line, 1-based: "2-9,11"."""
    try:
        channels = parse_channels(text)
    except ValueError:
        raise argparse.ArgumentTypeError("channels 1..16 as a list: 2-9,11") from None
    if any(not 1 <= ch <= 16 for ch in channels):
        raise argparse.ArgumentTypeError("channels 1..16")
    return tuple(ch - 1 for ch in channels)


def parse_args(argv=None):
    """The options; ``args.explicit``: the destinations given on the command line."""
    args = build_parser().parse_args(argv)
    args.explicit = explicit_options(argv)
    return args


def explicit_options(argv=None) -> set[str]:
    """The destinations of the options given in argv (not left at their defaults)."""
    p = build_parser()
    for action in p._actions:
        action.default = argparse.SUPPRESS
    return set(vars(p.parse_args(argv)))


def build_parser() -> argparse.ArgumentParser:
    d = Settings()
    p = argparse.ArgumentParser(
        prog="ease-mpe", description="A touchscreen MPE instrument: an isomorphic keygrid, drum pads or a handpan "
        "that send MPE (or plain notes on one channel) through the ALSA sequencer. On the keygrid X bends (glide) "
        "and Y sends CC74; on the pads the distance from the pad centre sends CC74.",
        formatter_class=_Formatter)
    sf = p.add_argument_group("what is played: the keygrid, drum pads or a handpan")
    sf.add_argument("--mode", dest="surface", default=d.surface, choices=SURFACES,
                    help="keygrid: the isomorphic grid; drums: a grid of pads, CC74 from the distance to the pad "
                         "centre; handpan: a ding and a ring of tone fields; hands: rows of two five-finger "
                         "clusters in key (--scale, --tonic, --octave); thunder: the layout after the Buchla Thunder "
                         "overlay for the Sensel Morph (README \"Thunder layout\"); grid: the remote grid, a "
                         "client's keys and LEDs (ease-mpe-grid-demo, norns; README \"Remote grid\"), no MIDI")
    sf.add_argument("--grid-client", default=d.grid_client, metavar="NAME[-N]",
                    help="grid: the client (its file surface-NAME-N.shm in $EASEMPE_SURFACE_DIR or "
                         "$XDG_RUNTIME_DIR/ease-mpe); auto: the first alive")
    sf.add_argument("--grid-slide", action=argparse.BooleanOptionalAction, default=d.grid_slide,
                    help="grid: a finger sliding onto another key releases the old one and presses the new one "
                         "(step painting, runs); --no-grid-slide: a finger keeps its key until it lifts (may suit "
                         "small screens)")
    sf.add_argument("--grid-labels", action=argparse.BooleanOptionalAction, default=d.grid_labels,
                    help="grid: the client's key labels on the keys (where there is room)")
    sf.add_argument("--grid-size", default=d.grid_size, choices=GRID_SIZES,
                    help="grid: the size asked of the client (auto: what it wants)")
    sf.add_argument("--grid-screen", action=argparse.BooleanOptionalAction, default=d.grid_screen,
                    help="grid: the client's display (norns' screen) next to the grid, when it has one")
    sf.add_argument("--grid-controls", action=argparse.BooleanOptionalAction, default=d.grid_controls,
                    help="grid: the client's buttons and knobs (norns' K1-K3, E1-E3), when it has them")
    sf.add_argument("--grid-arc", action=argparse.BooleanOptionalAction, default=d.grid_arc,
                    help="grid: the client's arc rings, when it has them")
    sf.add_argument("--drum-columns", type=int, default=d.drum_columns, help="drums: pads per row")
    sf.add_argument("--drum-rows", type=int, default=d.drum_rows, help="drums: rows of pads")
    sf.add_argument("--drum-gap", type=float, default=d.drum_gap, help="drums: the gap, a part of a pad cell's side")
    sf.add_argument("--drum-shape", default=d.drum_shape, choices=DRUM_SHAPES, help="drums: the pads' shape")
    sf.add_argument("--drum-base", default=str(d.drum_base), metavar="NOTE",
                    help="drums: the bottom-left pad's note (a number or a name such as C1); the others count up")
    sf.add_argument("--drum-notes", default="", metavar="LIST",
                    help="drums: the pads' notes, bottom left first, rows upwards (e.g. \"36 38 42 46\")")
    sf.add_argument("--handpan-scale", default=d.handpan_scale, metavar="SCALE",
                    help="handpan: a preset (" + ", ".join(HANDPAN_SCALES) + ") or notes \"D3 | A3 Bb3 C4 ... "
                         "[| bottom notes]\" (the ding | the ring from low to high)")
    sf.add_argument("--handpan-transpose", type=int, default=d.handpan_transpose, help="handpan: semitones")
    sf.add_argument("--handpan-hit-scale", type=float, default=d.handpan_hit_scale,
                    help="handpan: the fields' active areas in their drawn radii (1..3; overlaps go to the nearest)")
    sf.add_argument("--handpan-hit-max", type=float, default=d.handpan_hit_max,
                    help="handpan: beyond the active areas and the shoulder, the nearest field within this many "
                         "radii (at most --handpan-hit-scale: off)")
    sf.add_argument("--handpan-show-hit", action="store_true", help="handpan: outline the fields' active areas")
    sf.add_argument("--handpan-fill", action="store_true",
                    help="handpan: a slightly elliptical pan filling more of a wide or tall window")
    sf.add_argument("--hands-assign", default=d.hands_assign, choices=HANDS_ASSIGNS,
                    help="hands: consecutive (left little..thumb degrees 1-5, right thumb..little 6-10), mirror "
                         "(two five-finger positions, the left an octave lower), mirror-symmetric (each hand from "
                         "the thumb outwards 1-5, the left an octave lower)")
    sf.add_argument("--hands-row-offset", default=d.hands_row_offset, metavar="OFFSET",
                    help="hands: from row to row: octave (the scale's period), fifth, fourth or N scale degrees")
    sf.add_argument("--hands-rows", type=int, default=d.hands_rows, help="hands: rows of hand pairs (1..4)")
    sf.add_argument("--hands-size", type=float, default=d.hands_size,
                    help="hands: the fingertips' distance, a part of the shorter side (shrunk to fit)")
    sf.add_argument("--hands-spread", type=float, default=d.hands_spread,
                    help="hands: the gap between the hands' innermost fields (the thumbs) in the highest row, in "
                         "fingertip distances (0..6)")
    sf.add_argument("--hands-rotate", type=float, default=d.hands_rotate,
                    help="hands: the hands turned towards each other, degrees (-15..60; the right anticlockwise)")
    sf.add_argument("--hands-row-fan", type=float, default=d.hands_row_fan,
                    help="hands: each lower row this many fingertip distances wider between the hands (0..3; a V)")
    sf.add_argument("--hands-arc", type=float, default=d.hands_arc,
                    help="hands: the fingertips' curvature (0 a line, 1 a relaxed hand, 2)")
    sf.add_argument("--hands-thumb", type=float, default=d.hands_thumb,
                    help="hands: the thumb's offset, lower and further in (0.5..2)")
    sf.add_argument("--hands-hit-scale", type=float, default=d.hands_hit_scale,
                    help="hands: the fields' active areas in their drawn radii (1..3; overlaps go to the nearest)")
    sf.add_argument("--hands-show-degrees", action=argparse.BooleanOptionalAction, default=d.hands_show_degrees,
                    help="hands: the scale degree under each note name")
    sf.add_argument("--thunder-preset", type=int, default=d.thunder_preset, choices=range(1, 10), metavar="1..9",
                    help="thunder: the preset (1-4 scales with MPE, 5 controllers, 6-9 as 1-4 on one channel); sets "
                         "--midi-mode to the preset's unless given")
    sf.add_argument("--thunder-hex-cc", default=",".join(map(str, d.thunder_hex_cc)), metavar="LIST",
                    help="thunder: the hexagons' controllers, A's x,y,z then B's (z from --z-source)")
    sf.add_argument("--thunder-button-cc", default=",".join(map(str, d.thunder_button_cc)), metavar="LIST",
                    help="thunder: the function buttons' controllers (momentary 127/0): back, forward, punch, wave, "
                         "play, stop, record, loop")
    sf.add_argument("--thunder-feather-bend", type=float, nargs="?", const=1.0, default=d.thunder_feather_bend,
                    metavar="SEMITONES",
                    help="thunder: pitch bend across the feathers, semitones per half width (alone: 1; default off)")
    sf.add_argument("--thunder-cc-channel", type=channel_arg, default=None, metavar="CH",
                    help="thunder: the controllers' channel 1..16 (default: the MPE master, or the channel)")
    sf.add_argument("--thunder-hit-scale", type=float, default=d.thunder_hit_scale,
                    help="thunder: the keys' active areas, their shapes scaled about their centres (1..2)")
    sf.add_argument("--touch-rings", action=argparse.BooleanOptionalAction, default=d.touch_rings,
                    help="around each touch a ring per expression dimension it sends (Z, CC74, the extra CC, the "
                         "bend as an arc, the velocity's flash); the settings bar's \"Rings\"")
    sf.add_argument("--touch-ring-labels", action=argparse.BooleanOptionalAction, default=d.touch_ring_labels,
                    help="the rings' values next to them (\"Z 87\", \"CC74 64\")")
    sf.add_argument("--handpan-slap", default=None, metavar="NOTE",
                    help="handpan: the note of the shoulder (the pan outside the fields; default: silent)")
    sf.add_argument("--drum-hit-scale", type=float, default=d.drum_hit_scale,
                    help="drums: the pads' active areas in their drawn half axes (1..3; gaps go to the nearest)")
    sf.add_argument("--pad-timbre-margin", type=float, default=d.pad_timbre_margin,
                    help="pads: the edge's CC74 and velocity this far outside the drawn fields, a part of the "
                         "shorter window side (0..0.2; 0: at the drawn edge; 0.025: about 3 mm on a 10\" screen)")
    sf.add_argument("--pad-velocity", default=d.pad_velocity, choices=PAD_VELOCITIES,
                    help="pads: the velocity fixed (--velocity) or from the strike's distance to the centre")
    sf.add_argument("--pad-velocity-centre", type=int, default=d.pad_velocity_centre, help="pads: at the centre")
    sf.add_argument("--pad-velocity-edge", type=int, default=d.pad_velocity_edge, help="pads: at the edge")
    sf.add_argument("--pad-timbre-centre", type=int, default=d.pad_timbre_centre, help="pads: CC74 at the centre")
    sf.add_argument("--pad-timbre-edge", type=int, default=d.pad_timbre_edge, help="pads: CC74 at the edge")
    sf.add_argument("--pad-curve", type=float, default=d.pad_curve, help="pads: the distance's curve (distance ** curve)")
    sf.add_argument("--pad-angle-cc", default=None, metavar="CC",
                    help="pads: send the strike's angle around the centre on this CC (default: off)")
    sf.add_argument("--pad-bend", default=d.pad_bend, choices=PAD_BENDS,
                    help="pads: pitch bend by moving from the touch-down point (default off)")
    sf.add_argument("--pad-bend-range", type=float, default=d.pad_bend_range,
                    help="pads: semitones for a move of one pad radius")
    g = p.add_argument_group("the grid")
    g.add_argument("--scale", default=d.scale, metavar="NAME",
                   help="the scale: " + ", ".join(SCALES) + "; or a tuning of any step count as a scale: its name "
                        "(--list-tunings) or a Scala file (PATH.scl)")
    g.add_argument("--tonic", default="C", help="the tonic: a note name (C, F#, Bb) or semitones above C")
    g.add_argument("--octave", type=int, default=d.octave, help="the octave of the bottom-left cell (3: C3 = 48)")
    g.add_argument("--layout", default=d.layout, choices=LAYOUTS,
                   help="chromatic: a column is a semitone; in-key: a column is a scale degree")
    g.add_argument("--row-offset", type=float, default=d.row_offset, help="the interval from row to row")
    g.add_argument("--row-unit", default=d.row_unit, choices=("semitones", "steps"),
                   help="the unit of --row-offset (steps: scale degrees)")
    g.add_argument("--columns", type=int, default=d.columns, help="cells per row")
    g.add_argument("--rows", type=int, default=d.rows, help="rows (row 0 at the bottom)")
    g.add_argument("--hide-outside", action="store_true", help="hide out-of-scale cells (else dimmed)")
    tg = p.add_argument_group("tunings (README \"Tunings\"; through each note's initial bend: MPE)")
    tg.add_argument("--tuning", default=d.tuning, metavar="NAME|FILE",
                    help="retune the 12 keys on every surface: " + ", ".join(tn.BUILTIN) + ", a tuning of "
                         f"{tn.user_dir()}, or a Scala file with 12 pitches (PATH.scl)")
    tg.add_argument("--tuning-root", default=None, metavar="NOTE",
                    help="the key of the tuning's 1/1 (a note: D4, 62), or tonic (default: the surface's tonic)")
    tg.add_argument("--tuning-reference-hz", type=float, default=None, metavar="HZ",
                    help="the concert pitch, A4 in Hz (default 440)")
    tg.add_argument("--tuning-cents", action="store_true",
                    help="show the tuned pitches' deviation from 12-TET on the cells and pads (\"E4 −14¢\")")
    tg.add_argument("--glide-quantize", default=d.glide_quantize, metavar="MODE",
                    help="glide steps (README \"Glide steps\"): a slide's pitch (the keygrid's glide, the pads' "
                         "bends, the feathers) snaps to off, scale, semitone, quarter, sixth, edo:N (from the "
                         "touch-down pitch), tuning or tuning:NAME (e.g. \"tuning:shruti 22\")")
    tg.add_argument("--glide-magnet", type=float, default=d.glide_magnet,
                    help="glide steps: the pull, 1 hard steps .. 0 continuous (softer: a small vibrato on a step "
                         "passes)")
    tg.add_argument("--glide-slew-ms", type=float, default=d.glide_slew_ms,
                    help="glide steps: ms from step to step (0..50)")
    tg.add_argument("--list-tunings", action="store_true",
                    help="list the tunings and the scales (built-in, the user's .scl files) and quit")
    e = p.add_argument_group("expression")
    e.add_argument("--y-mode", default=d.y_mode, choices=Y_MODES,
                   help="Y -> CC74: drag (64 at touch-down, up/down from there) or absolute (in the cell)")
    e.add_argument("--y-drag-range", type=float, default=d.y_drag_range, help="drag: cell heights for 64 steps of CC74")
    e.add_argument("--no-snap", action="store_true",
                   help="the pitch follows the absolute X from the start (default: the note starts in tune, X relative "
                        "to the touch-down point)")
    e.add_argument("--in-tune", type=float, default=d.in_tune,
                   help="the in-tune band around each cell centre (fraction of the cell width, 0..0.9)")
    e.add_argument("--velocity", type=int, default=d.velocity, help="the fixed Note On velocity")
    e.add_argument("--velocity-source", default=d.velocity_source,
                   choices=("fixed", "pressure", "size", "minor", "area"),
                   help="the velocity from the landing's raw pressure, contact size (touch major), minor axis or "
                        "area (evdev, --native-device); see --map")
    e.add_argument("--velocity-in-min", type=float, default=d.velocity_in_min, help="the raw value for velocity 1")
    e.add_argument("--velocity-in-max", type=float, default=d.velocity_in_max, help="the raw value for velocity 127")
    e.add_argument("--map", action="append", default=[], metavar="SPEC",
                   help="map a contact value to an expression (README \"Touch debug and expression mapping\"): "
                        "SOURCE:TARGET[:MIN-MAX][:curve=C][:out=MIN-MAX][:smooth=MS][:strike]; SOURCE pressure, "
                        "size, minor, area or off; TARGET velocity, z (channel pressure), timbre (CC74) or ccN; "
                        "e.g. \"pressure:z:0-80:curve=0.7\", \"size:velocity:2-12\"; repeatable")
    e.add_argument("--touch-debug", nargs="?", const="overlay", default=None, choices=("overlay", "panel"),
                   help="show the touch debug view at the start (key D) over the surface or as a panel: the raw "
                        "contact values over time, their ranges and the mapping")
    e.add_argument("--touch-debug-replay", default=None, metavar="CSV",
                   help="play a recording of ease-mpe-touch-probe --csv through the debug view")
    m = p.add_argument_group("MIDI")
    m.add_argument("--midi-mode", dest="mode", default=d.mode, choices=MODES,
                   help="mpe: a member channel per note; channel: plain notes on --channel, the latest touch's "
                        "expression channel-wide (synths without MPE)")
    m.add_argument("--zone", default="lower", choices=("lower", "upper"),
                   help="the MPE zone: lower (master 1, members above) or upper (master 16, members below)")
    m.add_argument("--master", type=channel_arg, default=None, metavar="CH",
                   help="the MPE master channel, 1..16, or none (nothing sent on a master channel; default: the zone's)")
    m.add_argument("--members", dest="member_count", type=int, default=d.member_count,
                   help="member channels next to the master")
    m.add_argument("--member-channels", type=channels_arg, default=(), metavar="LIST",
                   help="explicit member channels, 1-based (e.g. 2-9,11), instead of the zone's")
    m.add_argument("--exclude-channels", type=channels_arg, default=(), metavar="LIST",
                   help="channels never used as members, 1-based (e.g. 16)")
    m.add_argument("--channel", type=channel_arg, default=None, metavar="CH",
                   help="the channel of --midi-mode channel, 1..16, or none (nothing playable; default 1)")
    m.add_argument("--no-config", action="store_true",
                   help="don't send the MPE configuration and bend ranges (the synth is set up otherwise)")
    m.add_argument("--bend-range", type=int, default=d.bend_range, help="member pitch bend range in semitones")
    m.add_argument("--master-bend-range", type=int, default=d.master_bend_range,
                   help="the master channel's pitch bend range")
    m.add_argument("--channel-bend-range", type=int, default=d.channel_bend_range,
                   help="the pitch bend range of --midi-mode channel")
    m.add_argument("--client-name", default=DEFAULT_CLIENT, help="the ALSA client name")
    m.add_argument("--port-name", default=DEFAULT_PORT, help="the ALSA output port's name")
    m.add_argument("--connect", action="append", default=[], metavar="PORT",
                   help="connect the output to this ALSA port (client:port or a name, e.g. \"Surge XT\"); repeatable")
    m.add_argument("--no-alsa", action="store_true", help="no ALSA client")
    m.add_argument("--midi-out-file", default=None, metavar="PATH",
                   help="also write every message sent as a hex line to PATH (for tests)")
    n = p.add_argument_group("the native realtime path (libeasempe, doc/NATIVE.md)")
    n.add_argument("--native", action="store_true",
                   help="play through libeasempe (its own thread; the MIDI through ALSA unless --jack)")
    n.add_argument("--native-device", default=None, metavar="PATH",
                   help="read this evdev touchscreen (or auto: the first direct multitouch device); implies "
                        "--native; run fullscreen on the touch output")
    n.add_argument("--jack", action="store_true",
                   help="MIDI out on the JACK port ease-mpe:mpe_out (frame-stamped) instead of ALSA; implies --native")
    n.add_argument("--jack-suffix", default=None, metavar="S", help="the JACK client ease-mpe-S")
    n.add_argument("--jack-connect", action="append", default=[], metavar="PORT",
                   help="connect the JACK port to PORT (repeatable)")
    n.add_argument("--rotation", type=int, default=0, choices=(0, 90, 180, 270),
                   help="the touch panel's rotation relative to the screen, clockwise")
    n.add_argument("--flip-x", action="store_true", help="mirror the touch X")
    n.add_argument("--flip-y", action="store_true", help="mirror the touch Y")
    n.add_argument("--no-input-gate", action="store_true",
                   help="the touch device plays also while the window isn't active or its niri workspace isn't "
                        "shown (a kiosk where the app is the only window; doc/NATIVE.md \"The input gate\")")
    n.add_argument("--calibration", default=None, metavar="'A B C D E F'",
                   help="a libinput calibration matrix (LIBINPUT_CALIBRATION_MATRIX)")
    r = p.add_argument_group("runs and tests")
    r.add_argument("--no-gui", action="store_true", help="no window and no Qt: the MIDI, --touch, --dump and --control")
    r.add_argument("--fullscreen", action="store_true", help="start fullscreen (F11 toggles)")
    r.add_argument("--size", default=None, help="window size WxH")
    r.add_argument("--monitor", action="store_true", help="show the MIDI monitor (with --no-gui: print the messages)")
    r.add_argument("--hide-settings", action="store_true", help="start with the settings bar folded (key S)")
    r.add_argument("--touch", action=_AppendTouch, metavar="ACTION", dest="touches", default=[],
                   help="a scripted touch, repeatable, run in order: \"down id=1 x=0.3 y=0.5\", \"move id=1 cell=3,2 "
                        "fx=0.7\", \"glide id=1 x=0.5 y=0.5 ms=300 steps=10\", \"up id=1\", \"tap cell=0,0\", "
                        "\"wait 200\" (x/y normalised, y from the top; cell=C,R 0-based, row 0 at the bottom; "
                        "the handpan and the hands: cell=I,0 field I, the hands' I = row * 10 + hand * 5 + finger, "
                        "hand 0 left, finger 0 the thumb)")
    r.add_argument("--touch-delay", type=float, default=0.5, help="seconds before the first --touch")
    r.add_argument("--touch-gap", type=float, default=0.05, help="seconds between the --touch actions")
    r.add_argument("--quit-when-done", action="store_true",
                   help="quit (after --screenshot) once the --touch actions have run")
    r.add_argument("--quit-after", type=float, default=0.0, help="quit after this many seconds")
    r.add_argument("--screenshot", default=None, metavar="PNG", help="grab the window to this PNG before quitting")
    r.add_argument("--dump", default=None, metavar="PATH",
                   help="write the state as JSON to PATH at the end and on SIGUSR1 (README \"State dump\")")
    r.add_argument("--control", default=None, metavar="SOCKET",
                   help="listen for commands (JSON lines) on this Unix socket, or auto: "
                        "$XDG_RUNTIME_DIR/ease-mpe.sock, ease-mpe-ctl's default (README \"Control socket\")")
    st = p.add_argument_group("saved settings (README \"Saved settings\")")
    st.add_argument("--settings", dest="settings_file", default=None, metavar="PATH",
                    help="the settings file (default $XDG_CONFIG_HOME/ease-mpe/settings.json): loaded at the start, "
                         "the options given here on top for this run; saved after every change")
    st.add_argument("--no-save", action="store_true",
                    help="don't write the settings file (tests, scripted runs); it is still read")
    st.add_argument("--reset-settings", action="store_true",
                    help="delete the settings file and start from the defaults (and the options given)")
    return p


def settings_from_args(args, base: Settings | None = None) -> Settings:
    """The settings of the options: all of them on the defaults (``base`` None), or only those
    given on the command line (``args.explicit``) on top of ``base`` (the saved settings)."""
    values = setting_values(args)
    if base is None:
        if "thunder_preset" in getattr(args, "explicit", set()) and "mode" not in getattr(args, "explicit", set()):
            del values["mode"]  # the preset's (Settings.updated)
        return Settings().updated(**values)
    explicit = getattr(args, "explicit", set())
    given = {key for key in SETTING_ARGS if key in explicit}
    for dest, keys in (("hide_outside", ("show_outside",)), ("no_snap", ("snap",)),
                       ("handpan_show_hit", ("handpan_show_hit",)), ("handpan_fill", ("handpan_fill",)),
                       ("tuning_cents", ("tuning_show_cents",)),
                       ("no_config", ("send_config",)), ("zone", ("master",)), ("master", ("master",)),
                       ("member_channels", ("member_channels",)), ("exclude_channels", ("exclude_channels",)),
                       ("channel", ("channel",)), ("thunder_cc_channel", ("thunder_cc_channel",))):
        if dest in explicit:
            given.update(keys)
    if "map" in explicit:
        given.update(k for spec in args.map for k in parse_map(spec))
    return base.updated(**{k: v for k, v in values.items() if k in given})


def setting_values(args) -> dict:
    values = {key: getattr(args, key) for key in SETTING_ARGS}
    values["show_outside"] = not args.hide_outside
    values["snap"] = not args.no_snap
    values["handpan_show_hit"] = args.handpan_show_hit
    values["handpan_fill"] = args.handpan_fill
    values["tuning_show_cents"] = args.tuning_cents
    values["send_config"] = not args.no_config
    if args.master is None:
        values["master"] = 15 if args.zone == "upper" else 0
    else:
        values["master"] = None if args.master == NO_CHANNEL else args.master
    values["member_channels"] = args.member_channels
    values["exclude_channels"] = args.exclude_channels
    if args.channel is not None:
        values["channel"] = None if args.channel == NO_CHANNEL else args.channel
    if args.thunder_cc_channel is not None:
        values["thunder_cc_channel"] = None if args.thunder_cc_channel == NO_CHANNEL else args.thunder_cc_channel
    for spec in args.map:
        try:
            values.update(parse_map(spec))
        except MapError as ex:
            raise SettingsError(str(ex)) from None
    return values


def open_alsa(args, log):
    """The ALSA client with the output port, connected to the --connect targets: (seq, port) or
    (None, None)."""
    from . import alsa_seq
    if args.no_alsa:
        return None, None
    try:
        seq = alsa_seq.AlsaSeq(args.client_name, [args.port_name])
    except alsa_seq.AlsaError as ex:
        log(f"MIDI: no ALSA sequencer ({ex})")
        return None, None
    port = seq.ports[args.port_name]
    log(f"MIDI: ALSA {seq.client_id}:{port} '{args.client_name}' / '{args.port_name}'")
    for name in args.connect:
        target = seq.resolve(name)
        if target is None:
            log(f"MIDI: port {name!r} not found")
            continue
        try:
            seq.connect_to(port, target)
            log(f"MIDI: connected to {target[0]}:{target[1]} ({name})")
        except alsa_seq.AlsaError as ex:
            log(f"MIDI: {ex}")
    return seq, port


def list_tunings() -> str:
    """--list-tunings: the tunings (12 pitches: retunings of the 12 keys) and the scales."""
    lines = ["Tunings (--tuning; 12 pitches per period, retune the 12 keys on every surface):"]
    others = []
    for t in tn.library():
        cents = " ".join(f"{c:+.1f}" for c in t.deviations()) if t.retuning else ""
        where = "" if t.source == "built-in" else f"  [{t.source}]"
        if t.retuning:
            lines.append(f"  {t.name:18s} {cents}{where}")
            if t.description:
                lines.append(f"  {'':18s} {t.description}")
        else:
            others.append(f"  {t.name:18s} {t.size} pitches in {t.period:.2f} cents{where}")
    lines.append("Scales (--scale; their own steps per period on the keygrid and the hands):")
    for name, scale in SCALES.items():
        lines.append(f"  {name:18s} {scale.degrees} degrees in {scale.period * 100:.2f} cents")
    lines += others
    lines.append(f"User tunings: {tn.user_dir()}/*.scl; any Scala file: --tuning PATH.scl / --scale PATH.scl")
    return "\n".join(lines)


def load_settings(args) -> Settings:
    """The saved settings (unless --reset-settings) with the options given on top
    (SettingsError)."""
    path = args.settings_file or app_settings.default_path()
    args.settings_file = path

    def warn(text: str) -> None:
        print(f"ease-mpe: {text}", file=sys.stderr)
    if args.reset_settings:
        if app_settings.remove(path):
            warn(f"settings: {path} deleted, starting from the defaults")
        saved = None
    else:
        saved = app_settings.load(path, warn)
    if saved is None:
        return settings_from_args(args)
    try:
        return settings_from_args(args, saved)
    except SettingsError as ex:
        raise SettingsError(f"{ex} (with the saved settings {path}; --reset-settings starts from the "
                            f"defaults)") from None


def main(argv=None) -> int:
    # Until the session takes it (Session.start): SIGUSR1 must not end the program
    signal.signal(signal.SIGUSR1, signal.SIG_IGN)
    args = parse_args(argv)
    if args.list_tunings:
        print(list_tunings())
        return 0
    try:
        settings = load_settings(args)
    except SettingsError as ex:
        print(f"ease-mpe: {ex}", file=sys.stderr)
        return 2

    seq = None
    port = None
    out_file = open(args.midi_out_file, "w", encoding="ascii") if args.midi_out_file else None

    def send(data: bytes) -> None:
        if out_file is not None:
            out_file.write(data.hex(" ").upper() + "\n")
            out_file.flush()
        if seq is not None:
            try:
                seq.send(data, port)
            except Exception as ex:  # noqa: BLE001 - logged, the instrument goes on
                log(f"MIDI send failed: {ex}")

    instrument = Instrument(send, settings)
    start = time.monotonic()
    engine = None
    if args.native or args.native_device or args.jack:
        from . import native
        if not native.available():
            print(f"ease-mpe: --native: libeasempe not available ({native.load_error()})", file=sys.stderr)
            return 2
        if args.jack:
            args.no_alsa = True

            def native_sink(time_us, data):
                if out_file is not None:
                    out_file.write(data.hex(" ").upper() + "\n")
                    out_file.flush()
        else:
            def native_sink(time_us, data):
                send(data)
        engine = native.NativeEngine(jack=args.jack, jack_suffix=args.jack_suffix, device=args.native_device,
                                     sink=native_sink)
        transform = {"rotation": args.rotation, "flip_x": args.flip_x, "flip_y": args.flip_y,
                     "matrix": [float(v) for v in args.calibration.split()] if args.calibration else None}
        engine.set_transform(**transform)

    if args.no_gui:
        from .loop import PlainLoop
        loop = PlainLoop()
        bridge = None

        def log(line: str) -> None:
            if args.monitor or not line.startswith("control:"):
                print(f"{time.monotonic() - start:8.3f}  {line}", flush=True)
        if args.monitor:
            instrument.monitor = lambda data, text: log(f"-> {data.hex(' ').upper():24s} {text}")
    else:
        os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")
        from PySide6.QtGui import QGuiApplication

        from .loop import QtLoop
        from .qt_bridge import EaseBridge
        app = QGuiApplication(sys.argv[:1])
        app.setApplicationName("ease-mpe")
        app.setDesktopFileName("ease-mpe")
        loop = QtLoop(app)
        bridge = EaseBridge(instrument)
        if engine is not None:
            bridge.native_transform = transform
        bridge.monitorVisible = args.monitor
        bridge.settingsVisible = not args.hide_settings
        if args.touch_debug or args.touch_debug_replay:
            bridge.debug.panel = args.touch_debug == "panel"
            bridge.debug.visible = True
        if args.touch_debug_replay and not bridge.debug.loadReplay(args.touch_debug_replay):
            print(f"ease-mpe: {bridge.debug.replayText}", file=sys.stderr)
            return 2
        log = bridge.log

    controller = Controller(instrument, loop, log=log, quit=loop.quit)
    autosave = None if args.no_save else app_settings.AutoSave(instrument, loop, args.settings_file, log)
    session = Session(controller, args)
    try:
        session.check()
    except ScriptError as ex:
        print(f"ease-mpe: {ex}", file=sys.stderr)
        return 2

    seq, port = open_alsa(args, bridge.post_status if bridge is not None else log)
    if engine is not None:
        engine.start()
        instrument.attach_native(engine, send_config=False)
        post = bridge.post_status if bridge is not None else log
        if args.jack:
            watch_jack(engine, args, loop, post)
        else:
            post(native_status(engine, args))
        if args.no_gui:
            instrument.set_native_enabled(True)
    grid = None
    if args.no_gui:
        grid = HeadlessGrid(instrument, log)
        controller.surface = grid.host

        # The native engine's touches and MIDI, the hands' calibration, the remote grid's presence
        # (the GUI's bridge polls there)
        def poll() -> None:
            instrument.poll()
            grid.tick()
            loop.call_later(0.016, poll)
        loop.call_later(0.016, poll)
    instrument.start()

    def cleanup() -> None:
        if grid is not None:
            grid.close()
        if autosave is not None:
            autosave.close()
        instrument.stop()
        if engine is not None:
            instrument.detach_native()
            engine.close()
        if seq is not None:
            seq.close()
        if out_file is not None:
            out_file.close()

    if args.no_gui:
        return run_headless(loop, args, session, cleanup)
    return run_gui(app, loop, bridge, controller, session, args, cleanup)


class HeadlessGrid:
    """The remote grid without a window (--no-gui --mode grid): claimed and plugged but not
    visible; the scripted touches (--touch, the control socket) press its keys and reach its
    other parts, laid out as in a window of grid_host.HEADLESS_VIEW."""

    def __init__(self, instrument, log):
        from .grid_host import HEADLESS_VIEW, GridHost
        self.instrument = instrument
        self.log = log
        self.host = GridHost()
        self.host.set_view(*HEADLESS_VIEW)
        self._status = None
        self._dirty = True
        instrument.grid_sink = self.sink
        instrument.grid_samples = self.host.samples
        instrument.grid_native = self.host.set_native
        self.host.set_native(instrument.grid_engine)
        instrument.add_listener(self._changed)

    def _changed(self, what: str) -> None:
        if what == "settings":
            self._dirty = True

    def sink(self, event) -> None:
        self.host.touch(event.kind, event.id, event.x, event.y, event.time, event.pressure, event.size, event.minor)
        self.host.flush()

    def tick(self) -> None:
        if self._dirty:
            self._dirty = False
            s = self.instrument.settings
            self.host.settings = s
            self.host.set_slide(s.grid_slide)
            self.host.set_choice(s.grid_client)
            self.host.set_size(s.grid_size)
            self.host.set_show(s.grid_screen, s.grid_controls, s.grid_arc)
            self.host.set_active(s.surface == "grid")
        self.host.tick()
        self.host.frame()
        self.host.frame_parts()
        self.host.flush()
        status = self.host.status_text()
        if status != self._status and self.host.active:
            self._status = status
            self.log(status)

    def close(self) -> None:
        self.instrument.remove_listener(self._changed)
        for hook in ("grid_sink", "grid_samples", "grid_native"):
            setattr(self.instrument, hook, None)
        self.host.close()
        self.host.set_native(None)


def native_status(engine, args, connected: str = "") -> str:
    """The status line of the native engine: the library, the threads, the device, the JACK
    output; without a JACK client its warning comes first ("JACK: no output: <reason>")."""
    from . import native
    stats = engine.stats()
    sched = f"{stats['sched']} {stats['sched_priority']}" if stats["realtime"] else \
        f"{stats['sched']} (SCHED_FIFO refused: {stats['rt_error_text']})" if stats["rt_error"] else stats["sched"]
    status = f"native: libeasempe {native.library_path()}, thread {sched}, device {args.native_device or 'none'}"
    jack = engine.jack_info()
    if jack is None:
        return status
    if not jack["active"]:
        return f"{jack['text']} (retrying)   |   {status}"
    status += f", {jack['text']}"
    status += f" ({stats['jack_sched']} {stats['jack_sched_priority']})" if stats["jack_realtime"] else \
        (" (WARNING: JACK callback not realtime: xruns likely; start it from the session, e.g. "
         "ease-mpe-session, or raise RLIMIT_RTPRIO)")
    return status + connected


JACK_WATCH_S = 1.0


def watch_jack(engine, args, loop, post) -> None:
    """Every second: the JACK output's state to the status line when it changes; a new client
    (the library reopens it every 5 s while it is missing: jackd started later or restarted)
    gets the --jack-connect connections again."""
    from . import native
    last = {"key": None}

    def check() -> None:
        if engine.closed:
            return
        jack = engine.jack_info()
        key = (jack["active"], jack["client"], jack["error_text"])
        if key != last["key"]:
            connected = ""
            if jack["active"]:
                for target in args.jack_connect:
                    try:
                        engine.connect(target)
                    except native.NativeError as ex:
                        connected += f" ({ex})"
            last["key"] = key
            post(native_status(engine, args, connected))
        loop.call_later(JACK_WATCH_S, check)
    check()


def run_headless(loop, args, session, cleanup) -> int:
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: loop.quit())
    if args.screenshot:
        print("--screenshot: no window with --no-gui", file=sys.stderr)
    if args.quit_after > 0:
        loop.call_later(args.quit_after, loop.quit)
    if args.quit_when_done:
        session.on_script_done = lambda: loop.call_later(0.05, loop.quit)
    try:
        session.start()
        return loop.run()
    finally:
        session.finish()
        cleanup()


def start_screen_fit(app, window, bridge, loop):
    """With the native engine reading a touch device: watch that the window covers its screen
    (screenfit.py; niri's IPC, else the window's geometry or Qt's touches). None otherwise."""
    engine = bridge.instrument.native
    if engine is None or not engine.device:
        return None
    from .screenfit import Geometry, NiriIpc, ScreenFit
    position_known = app.platformName() not in ("wayland", "wayland-egl")
    fit = ScreenFit(bridge.set_fit, loop.call_later, niri=NiriIpc.from_env(), app_id=app.desktopFileName(),
                    want_fullscreen=lambda: bridge.wantFullscreen, log=bridge.log)

    def changed(*_):
        screen = window.screen()
        if screen is None or not window.isVisible():
            return
        sg = screen.geometry()
        fit.update(Geometry((window.x(), window.y(), window.width(), window.height()),
                            (sg.x(), sg.y(), sg.width(), sg.height()), position_known))

    for signal_ in (window.widthChanged, window.heightChanged, window.xChanged, window.yChanged,
                    window.visibilityChanged, window.screenChanged):
        signal_.connect(changed)
    watched = []

    def watch_screen(*_):
        screen = window.screen()
        if screen is not None and screen not in watched:
            watched.append(screen)
            screen.geometryChanged.connect(changed)
        changed()
    window.screenChanged.connect(watch_screen)
    watch_screen()
    return fit


def start_input_gate(app, window, bridge, loop, enabled: bool = True):
    """With the native engine reading a touch device: its touches play only while the window is
    shown and active (inputgate.py; Qt's window state, and niri's event stream under niri). The
    gate (InputGate, with ``close()``), None without a device."""
    engine = bridge.instrument.native
    if engine is None or not engine.device:
        return None
    from PySide6.QtGui import QWindow

    from .inputgate import InputGate, NiriFocusWatcher
    from .screenfit import niri_socket
    gate = InputGate(bridge.instrument.set_input_active, loop.call_later, enabled=enabled)

    def qt_changed(*_):
        try:
            hidden = not window.isVisible() or window.visibility() in (QWindow.Hidden, QWindow.Minimized)
            active = window.isActive()
        except RuntimeError:  # the window is going away (the end)
            return
        gate.set_qt(active, hidden)

    window.activeChanged.connect(qt_changed)
    window.visibilityChanged.connect(qt_changed)
    qt_changed()
    path = niri_socket()
    if enabled and path:
        gate.watcher = NiriFocusWatcher(path, lambda active, reason: loop.post(lambda: gate.set_niri(active, reason)),
                                        app_id=app.desktopFileName(), log=bridge.log).start()
    return gate


def run_gui(app, loop, bridge, controller, session, args, cleanup) -> int:
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtQml import QQmlApplicationEngine
    # Imported so that the root object comes as a QQuickWindow (with grabWindow)
    from PySide6 import QtQuick  # noqa: F401

    engine = QQmlApplicationEngine()
    engine.addImportPath(qml_import_path())
    engine.rootContext().setContextProperty("ease", bridge)
    engine.load(QUrl.fromLocalFile(os.path.join(qml_import_path(), "Main.qml")))
    if not engine.rootObjects():
        print("ease-mpe: can't load the QML", file=sys.stderr)
        cleanup()
        return 1
    window = engine.rootObjects()[0]
    if args.size:
        w, h = (int(v) for v in args.size.lower().split("x"))
        window.setWidth(w)
        window.setHeight(h)
    bridge.wantFullscreen = args.fullscreen
    if args.fullscreen:
        window.showFullScreen()
    fit = start_screen_fit(app, window, bridge, loop)
    gate = start_input_gate(app, window, bridge, loop, enabled=not args.no_input_gate)

    def grab(path: str) -> None:
        window.grabWindow().save(path)

    controller.screenshot = grab
    controller.surface = bridge.grid.host
    controller.render_display = bridge.grid.save_display
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    # Let Python handle signals while Qt runs
    keepalive = QTimer()
    keepalive.start(200)
    keepalive.timeout.connect(lambda: None)

    def finish() -> None:
        if args.screenshot:
            grab(args.screenshot)
            print(f"screenshot: {args.screenshot}")
        if args.dump:
            # Now, while the window still shows (the native engine releases when it hides)
            session.finish()
            session.dump_written = True
        app.quit()

    if args.quit_after > 0:
        QTimer.singleShot(int(args.quit_after * 1000), finish)
    if args.quit_when_done:
        # A few frames later, so that the last touch is drawn
        session.on_script_done = lambda: QTimer.singleShot(150, finish)
    try:
        session.start()
        return app.exec()
    finally:
        session.finish()
        if gate is not None:
            gate.close()
        cleanup()


if __name__ == "__main__":
    sys.exit(main())
