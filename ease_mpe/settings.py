# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The instrument's settings: one dataclass, set from the command line, the control socket, the
QML top bar and a host (``Instrument.apply_settings``) through ``Settings.updated`` (checked
values, names accepted where a person types them: tonic "D#", layout "in-key").

**MIDI channels are 0-based** (0..15, as in the status byte and in zynthian's lib_zyncore); the
command line and the QML show them 1-based and convert at that edge.

The MIDI output modes (doc/EMBEDDING.md "Output modes"):

- ``mpe``: a member channel per note. ``master``: 0 (the lower zone, members upwards), 15 (the
  upper zone, members downwards), another channel (members upwards, no MCM), or None: **no master
  channel** (nothing is ever sent on one: zynthian drops its global MIDI master channel; the
  members as for master 0, channel 0 not used). The members: ``member_channels`` if given (as
  they are), else ``member_count`` channels next to the master; ``exclude_channels`` are skipped.
- ``channel``: plain notes on ``channel``; the most recently touched note's expression goes out
  channel-wide (for engines without MPE). ``channel`` None: **nothing playable** (no engine
  takes the notes): touches light the grid, no MIDI goes out.

``send_config``: the MPE Configuration Message and the pitch bend ranges (RPN 6, RPN 0) at the
start and after a zone change; off when the host configures the synth itself."""

import dataclasses
import math
import os
from dataclasses import dataclass

from . import tunings as tn
from .scaler import NOTE_NAMES, SEMITONES, STEPS, ScaleError, parse_note_name

CHROMATIC = "chromatic"
IN_KEY = "in-key"
LAYOUTS = (CHROMATIC, IN_KEY)
Y_DRAG = "drag"
Y_ABSOLUTE = "absolute"
Y_MODES = (Y_DRAG, Y_ABSOLUTE)
MODE_MPE = "mpe"
MODE_CHANNEL = "channel"
MODES = (MODE_MPE, MODE_CHANNEL)
VELOCITY_FIXED = "fixed"
VELOCITY_PRESSURE = "pressure"
VELOCITY_SIZE = "size"
VELOCITY_MINOR = "minor"
VELOCITY_AREA = "area"
VELOCITY_SOURCES = (VELOCITY_FIXED, VELOCITY_PRESSURE, VELOCITY_SIZE, VELOCITY_MINOR, VELOCITY_AREA)
Z_OFF = "off"
Z_SOURCES = (Z_OFF, VELOCITY_PRESSURE, VELOCITY_SIZE, VELOCITY_MINOR, VELOCITY_AREA)
Z_TARGETS = ("pressure", "timbre", "cc")
SURFACE_KEYGRID = "keygrid"
SURFACE_DRUMS = "drums"
SURFACE_HANDPAN = "handpan"
SURFACE_HANDS = "hands"
SURFACE_THUNDER = "thunder"
SURFACE_GRID = "grid"
SURFACES = (SURFACE_KEYGRID, SURFACE_DRUMS, SURFACE_HANDPAN, SURFACE_HANDS, SURFACE_THUNDER, SURFACE_GRID)
SURFACE_MODES = (
    # For a host's mode picker (zynthian's top bar): the ``surface`` setting's values, a short label,
    # whether it plays MIDI (grid: a remote surface's client, no MIDI), and the setup it offers
    # ("calibration": the hands' calibration, optional, startCalibration on the bridge; "client": a
    # surface client to attach, grid_client).
    {"id": SURFACE_KEYGRID, "label": "Keys", "midi": True, "setup": ""},
    {"id": SURFACE_DRUMS, "label": "Drums", "midi": True, "setup": ""},
    {"id": SURFACE_HANDPAN, "label": "Handpan", "midi": True, "setup": ""},
    {"id": SURFACE_HANDS, "label": "Hands", "midi": True, "setup": "calibration"},
    {"id": SURFACE_THUNDER, "label": "Thunder", "midi": True, "setup": ""},
    {"id": SURFACE_GRID, "label": "Grid", "midi": False, "setup": "client"},
)
GRID_SIZES = ("auto", "8x8", "16x8", "16x16")
HANDS_ASSIGNS = ("consecutive", "mirror", "mirror-symmetric")
HANDS_ROW_OFFSETS = ("octave", "fifth", "fourth")
DRUM_SHAPES = ("rounded", "round", "square")
PAD_VELOCITY_FIXED = "fixed"
PAD_VELOCITY_DISTANCE = "distance"
PAD_VELOCITIES = (PAD_VELOCITY_FIXED, PAD_VELOCITY_DISTANCE)
PAD_BENDS = ("off", "radial", "vertical", "horizontal")
STATE_FORMAT = "ease-mpe-settings"
STATE_VERSION = 12
"""2: the surfaces (surface, drum_*, pad_*, handpan_*); 3: the hit areas (drum_hit_scale,
handpan_hit_scale, handpan_hit_max, pad_timbre_margin, handpan_show_hit, handpan_fill); 4: the
expression mapping (velocity_curve, velocity_out_min/max, the velocity sources "minor" and
"area", z_*); 5: the touches' expression rings (touch_rings, touch_ring_labels); 6: the hands surface
(hands_*); 7: the hands turned and fanned (hands_rotate, hands_row_fan), hands_spread the gap
between the hands, the calibration in mm; 8: the thunder layout (thunder_*); 9: the tunings (tuning, tuning_root,
tuning_reference_hz, tuning_show_cents, host_tuning, host_tuning_name; scale may name a tuning); 10: the glide steps (glide_quantize, glide_magnet,
glide_slew_ms); 11: the remote grid (grid_client, grid_slide, grid_labels, grid_size); 12: the combined view's
parts (grid_screen, grid_controls, grid_arc). An older state gets the newer keys' defaults."""


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    scale: str = "major"
    """A scale of scaler.SCALES, or a tuning used as a scale (tunings.find: a Scala file's name in
    the user's directory, "file:PATH", the host's): its pitches per period are the scale's steps."""
    tonic: float = 0.0
    """Semitones above C."""
    octave: int = 3
    """The octave of the bottom-left cell (3: C3 = 48 with tonic C)."""
    layout: str = CHROMATIC
    """CHROMATIC: a column is a semitone; IN_KEY: a column is a scale degree."""
    row_offset: float = 5.0
    row_unit: str = SEMITONES
    """SEMITONES or STEPS (scale degrees)."""
    columns: int = 12
    rows: int = 6
    show_outside: bool = True
    """Out-of-scale cells (chromatic layout) dimmed, else hidden."""
    y_mode: str = Y_DRAG
    """Y -> CC74: Y_DRAG (64 at touch-down, up/down from there) or Y_ABSOLUTE (in the cell)."""
    y_drag_range: float = 1.0
    """Y_DRAG: cell heights for 64 steps of CC74."""
    snap: bool = True
    """The note starts at the cell centre's pitch wherever the finger lands; X moves relative to
    the touch-down point. Off: the pitch follows the absolute X position from the start."""
    in_tune: float = 0.3
    """The in-tune band around each cell centre, as a fraction of the cell width (0..0.9): a
    finger inside it plays the cell's exact note (Erae's "In Tune Width")."""
    velocity: int = 100
    """The fixed Note On velocity (Instrument.velocity_curve can shape it)."""
    velocity_source: str = VELOCITY_FIXED
    """VELOCITY_FIXED, or the touch-down event's raw ``pressure`` (VELOCITY_PRESSURE, evdev
    ABS_MT_PRESSURE), ``size`` (VELOCITY_SIZE, ABS_MT_TOUCH_MAJOR), ``minor``
    (ABS_MT_TOUCH_MINOR) or ``area`` (major x minor) mapped from [velocity_in_min,
    velocity_in_max] through ``velocity_curve`` to velocity_out_min..velocity_out_max
    (expression.py); a touch without that value gets ``velocity``."""
    velocity_in_min: float = 0.0
    velocity_in_max: float = 127.0
    velocity_curve: float = 1.0
    """The velocity mapping's curve: level ** curve (0.1..10; below 1 rises early)."""
    velocity_out_min: int = 1
    velocity_out_max: int = 127
    z_source: str = Z_OFF
    """Z, a continuous expression from the contact (expression.py): Z_OFF, "pressure", "size",
    "minor" or "area", mapped from [z_in_min, z_in_max] through z_curve to z_out_min..z_out_max,
    smoothed over z_smooth ms, sent to z_target at the strike and (z_continuous) as it changes."""
    z_target: str = "pressure"
    """"pressure" (channel pressure, MPE's Z), "timbre" (CC74 instead of Y / the pad distance) or
    "cc" (z_cc)."""
    z_cc: int = 2
    """The controller of z_target "cc" (1..119 but 74; not with pad_angle_cc on the pads)."""
    z_in_min: float = 0.0
    z_in_max: float = 127.0
    z_curve: float = 1.0
    z_out_min: int = 0
    z_out_max: int = 127
    z_smooth: float = 0.0
    """The low-pass's time constant in ms over the events' timestamps (0: off; 0..2000)."""
    z_continuous: bool = True
    """Z follows the contact while the touch is down; False: only the strike's value."""
    mode: str = MODE_MPE
    """MODE_MPE (a member channel per note) or MODE_CHANNEL (plain notes on ``channel``)."""
    master: int | None = 0
    """MPE: the master channel, 0-based: 0 lower zone, 15 upper zone; None: no master channel
    (nothing sent on one: no MCM, no master bend range)."""
    member_count: int = 15
    """MPE: member channels next to the master (as many as there are, without the excluded)."""
    member_channels: tuple[int, ...] = ()
    """MPE: explicit member channels, 0-based, in allocation order; empty: from the master and
    member_count."""
    exclude_channels: tuple[int, ...] = ()
    """Channels never used as members (e.g. zynthian's global MIDI master channel)."""
    channel: int | None = 0
    """MODE_CHANNEL: the channel of the notes, 0-based; None: nothing playable (no MIDI)."""
    send_config: bool = True
    """Send the MPE configuration (RPN 6) and the bend ranges (RPN 0) at the start and after a
    zone change; in channel mode the channel's bend range."""
    bend_range: int = 48
    """MPE: the member channels' pitch bend range in semitones."""
    master_bend_range: int = 2
    """MPE: the master channel's pitch bend range."""
    channel_bend_range: int = 2
    """MODE_CHANNEL: the channel's pitch bend range (a glide further than this is clamped)."""

    # The surfaces (pads.py, doc/ARCHITECTURE.md "Pads")
    surface: str = SURFACE_KEYGRID
    """What is played: SURFACE_KEYGRID, SURFACE_DRUMS (a grid of pads), SURFACE_HANDPAN,
    SURFACE_HANDS, SURFACE_THUNDER, or SURFACE_GRID (the remote grid: a client's keys and LEDs,
    no MIDI; grid_host.py)."""
    drum_columns: int = 4
    drum_rows: int = 4
    drum_gap: float = 0.08
    """The gap between the pads, as a part of a cell's smaller side (0..0.5)."""
    drum_shape: str = "rounded"
    """"rounded" (rounded rectangles), "round" (ellipses in the cells), "square"."""
    drum_base: int = 36
    """The note of the bottom-left pad; the others count up to the right, then upwards (GM drums
    from 36, the kick)."""
    drum_hit_scale: float = 1.25
    """The pads' active areas, in their drawn half axes (1..3): the gaps belong to the nearest
    pad (pads.py "hit test")."""
    drum_notes: tuple[int, ...] = ()
    """Explicit notes in pad order (bottom left first, rows upwards) instead of drum_base; pads
    beyond the list are silent."""
    pad_velocity: str = PAD_VELOCITY_FIXED
    """PAD_VELOCITY_FIXED (``velocity``, or velocity_source), or PAD_VELOCITY_DISTANCE: from the
    strike's distance to the pad centre (pad_velocity_centre .. pad_velocity_edge)."""
    pad_velocity_centre: int = 127
    pad_velocity_edge: int = 40
    pad_timbre_centre: int = 0
    """CC74 at the pad centre (distance 0)."""
    pad_timbre_edge: int = 127
    """CC74 at the pad edge (distance 1, and beyond)."""
    pad_curve: float = 1.0
    """The distance's curve for CC74 and the velocity: distance ** curve (0.1..10)."""
    pad_angle_cc: int | None = None
    """A CC for the strike's angle around the pad centre (0 at the right, counter-clockwise,
    0..127 for a turn), None: off."""
    pad_bend: str = "off"
    """Pitch bend on the pads by moving from the touch-down point: "off", "radial" (the change
    of the distance), "vertical" (up: up), "horizontal" (right: up)."""
    pad_bend_range: float = 1.0
    """Semitones for a move of one pad radius (half axis), clamped to that much."""
    pad_timbre_margin: float = 0.025
    """The edge's expression (pad_timbre_edge, pad_velocity_edge) is reached this far outside the
    drawn fields, a part of the surface's shorter side (0..0.2; 0: at the drawn edge; 0.025:
    about 3 mm on a 10" screen; pads.py "Expression")."""
    handpan_scale: str = "D Kurd"
    """A preset (pads.HANDPAN_SCALES) or notes: "D3 | A3 Bb3 C4 D4 E4 F4 G4 A4" (the ding, the
    ring from low to high, optionally "| bottom notes")."""
    handpan_transpose: int = 0
    handpan_slap: int | None = None
    """The note of the shoulder (in the pan, outside the fields' active areas), None: silent."""
    handpan_hit_scale: float = 1.35
    """The fields' active areas, in their drawn radii (1..3): where they overlap the nearest
    field (in radii) wins (pads.py "hit test")."""
    handpan_hit_max: float = 1.8
    """Outside the active areas and the shoulder the nearest field within this many of its
    radii (0..6; at most handpan_hit_scale: off)."""
    handpan_show_hit: bool = False
    """Outline the fields' active areas (a hint for tuning the hit areas)."""
    handpan_fill: bool = False
    """The pan a little elliptical, filling more of a wide (or tall) window."""
    hands_assign: str = "consecutive"
    """The hands' notes (pads.py "The hands"): "consecutive" (left little finger .. thumb degrees
    1..5, right thumb .. little 6..10), "mirror" (two piano five-finger positions: left little ..
    thumb 1..5, right thumb .. little 1..5 an octave up), "mirror-symmetric" (each hand from the
    thumb outwards 1..5, the left an octave lower). Scale, tonic and octave as the keygrid's
    (``octave``: the lowest row's degree 1)."""
    hands_row_offset: str = "octave"
    """From row to row: "octave" (the scale's period in degrees), "fifth", "fourth" (the degree
    count nearest 7 / 5 semitones) or a number of scale degrees 1..24."""
    hands_rows: int = 3
    """Rows of hand pairs, 1..4, the lowest at the bottom."""
    hands_size: float = 0.15
    """The distance between neighbouring fingertips, a part of the surface's shorter side
    (0.05..0.4; 0.15 about 18 mm on a 10" 1280x800 screen), shrunk until all rows fit."""
    hands_spread: float = 0.3
    """The gap between the two hands' innermost fields (the thumbs) in the highest row, in
    fingertip distances (0..6)."""
    hands_rotate: float = 20.0
    """The hands turned towards each other, degrees (-15..60): the right hand anticlockwise, the
    left clockwise, about the palm (the fingers point to the middle, the thumbs come closer)."""
    hands_row_fan: float = 2.0
    """Each row below the highest this many fingertip distances wider between the hands (0..3; a
    V: the turned hands of a row interlock with the row below, its thumbs between that row's
    hands; 0: all rows alike)."""
    hands_arc: float = 1.0
    """The fingertips' curvature (0: on a line, 1: a relaxed hand, up to 2)."""
    hands_thumb: float = 1.0
    """The thumb's offset from the fingers, lower and further in (0.5..2; 1: a relaxed hand)."""
    hands_hit_scale: float = 1.35
    """The fields' active areas, in their drawn radii (1..3; overlaps go to the nearest)."""
    hands_show_degrees: bool = False
    """Display only: the scale degree under the note name."""
    hands_calibration: tuple[float, ...] | None = None
    """The calibration (README "Hands"): three touches of one hand as a right hand's (a left
    hand's mirrored), the little finger, the middle finger and the thumb (lx, ly, mx, my, tx, ty
    in mm, y down); the hand's size, rotation and thumb come from them instead of hands_size,
    hands_rotate and hands_thumb (pads.calibration_geometry). None: off."""
    thunder_preset: int = 1
    """The thunder layout's preset, 1..9 (thunder_presets). Setting it (not from a saved state)
    also sets ``mode`` to the preset's "mpe" / "channel" on the thunder surface (README "Thunder
    layout")."""
    thunder_presets: tuple[str, ...] = ()
    """The nine presets (pads.parse_thunder_preset: "scale=dorian tonic=D mode=mpe transpose=0",
    mode "cc": the keys send controllers); empty: pads.THUNDER_PRESETS; fewer than nine: the
    rest from THUNDER_PRESETS."""
    thunder_hex_cc: tuple[int, ...] = (16, 17, 18, 19, 20, 21)
    """The hexagons' controllers: A's X, Y, Z, then B's (Z from the Z mapping, z_source)."""
    thunder_button_cc: tuple[int, ...] = (22, 23, 24, 25, 26, 27, 28, 29)
    """The function buttons' controllers (momentary 127 / 0): back, forward, punch, wave, play,
    stop, record, loop."""
    thunder_cc_channel: int | None = None
    """The thunder's controllers' channel (0-based); None: the MPE master (mode mpe) or the
    channel (mode channel)."""
    thunder_feather_bend: float = 0.0
    """The feathers' pitch bend across them: semitones for a move of half their width (-12..12;
    0: off)."""
    thunder_hit_scale: float = 1.25
    """The thunder's keys' active areas, their shapes scaled by this about their centres (1..2)."""
    tuning: str = tn.EQUAL
    """The retuning of the 12 keys (tunings.py, README "Tunings"): "12-TET" (none), a built-in or
    the user's tuning of 12 pitches per period, "file:PATH" (a Scala file), the host's
    (host_tuning_name). The notes start with the bend to their tuned pitch (MPE)."""
    tuning_root: int | None = None
    """The MIDI note of the tuning's 1/1 (its pitch class; the octave the period counts from);
    None: the surface's tonic (``tonic``; the handpan's ding, the thunder preset's tonic) in the
    octave of middle C."""
    tuning_reference_hz: float | None = None
    """The concert pitch, A4 in Hz (300..600): every note shifted by 12 log2(hz / 440)
    semitones; None: 440."""
    tuning_show_cents: bool = False
    """Display only: the tuned pitch's deviation from 12-TET on the cells and pads ("E4 −14¢")."""
    host_tuning: tuple[float, ...] = ()
    """A host's tuning (Instrument.set_tuning): the pitches above the 1/1 in cents, the last the
    period (as in a Scala file); empty: none. Named host_tuning_name, usable as ``tuning`` (12
    pitches) or ``scale``."""
    host_tuning_name: str = ""
    glide_quantize: str = "off"
    """Glide steps (glide.py, README "Glide steps"): a slide's pitch (the keygrid's glide, the
    pads' bends, the feathers' bend) snaps to a grid: "off" (continuous), "scale" (its degrees),
    "semitone", "quarter", "sixth", "edo:N" (from the touch-down pitch), "tuning" (the tuning's
    pitches), "tuning:NAME" (any tuning's, e.g. "tuning:shruti 22")."""
    glide_magnet: float = 1.0
    """The grid's pull, 0..1: 1 hard steps (fretted), lower softer (a dead zone around each step
    lets a small vibrato through), 0 continuous."""
    glide_slew_ms: float = 10.0
    """The move from step to step, ms (0..50; 0: a jump), on the events' times."""
    grid_client: str = "auto"
    """The remote grid's client (README "Remote grid"): auto (the first alive), NAME (any
    instance) or NAME-N (surface-NAME-N.shm)."""
    grid_slide: bool = True
    """The remote grid: a finger sliding onto another key releases the old one and presses the
    new one (step painting, runs); off: a finger keeps its key until it lifts (may suit small
    screens)."""
    grid_labels: bool = True
    """The remote grid: the client's key labels drawn on the keys (where there is room)."""
    grid_size: str = "auto"
    """The remote grid's size the host asks the client for (grid_request_*): auto (what the
    client wants), 8x8, 16x8 or 16x16."""
    grid_screen: bool = True
    """The remote surface's display (norns' screen) shown next to the grid, when the client has
    one (README "Remote grid")."""
    grid_controls: bool = True
    """The remote surface's buttons and knobs (norns' K1-K3, E1-E3) shown, when it has them."""
    grid_arc: bool = True
    """The remote surface's arc rings shown, when it has them."""
    touch_rings: bool = True
    """Display only: around each touch a ring per expression dimension it sends (Z, CC74, the
    extra CC, the bend as an arc, the velocity's flash at the strike)."""
    touch_ring_labels: bool = True
    """Display only: the rings' values next to them ("Z 87", "CC74 64")."""

    # The channels

    @property
    def playable(self) -> bool:
        """False when no MIDI can go out (channel mode without a channel)."""
        return not (self.mode == MODE_CHANNEL and self.channel is None)

    def members(self) -> list[int]:
        """The MPE member channels (0-based) in allocation order."""
        excluded = set(self.exclude_channels)
        if self.master is not None:
            excluded.add(self.master)
        if self.member_channels:
            return [ch for ch in self.member_channels if ch not in excluded]
        base = 0 if self.master is None else self.master
        step = -1 if base == 15 else 1
        result = []
        ch = base + step
        while 0 <= ch <= 15 and len(result) < self.member_count:
            if ch not in excluded:
                result.append(ch)
            ch += step
        return result

    def mcm_size(self) -> int | None:
        """The member count of the MPE Configuration Message: the zone's span from the master to
        the farthest member (excluded channels inside it count); None without a master or if the
        zone isn't a standard one (master 0 with members above, or 15 with members below)."""
        master = self.master
        members = self.members()
        if master == 0 and all(ch > 0 for ch in members):
            return max(members)
        if master == 15 and all(ch < 15 for ch in members):
            return 15 - min(members)
        return None

    def state(self) -> dict:
        """The versioned state (Instrument.to_dict)."""
        return {"format": STATE_FORMAT, "version": STATE_VERSION, "settings": self.as_dict()}

    @classmethod
    def from_state(cls, state: dict, base: "Settings | None" = None) -> "Settings":
        """Settings of a state from ``state()``; keys this version doesn't know are left out (a
        state saved by a newer ease-mpe), missing ones keep ``base``'s (default: the defaults)."""
        if not isinstance(state, dict):
            raise SettingsError("a state is a dict")
        if state.get("format") != STATE_FORMAT:
            raise SettingsError(f"not an ease-mpe state (format {state.get('format')!r})")
        version = state.get("version")
        if not isinstance(version, int) or version < 1:
            raise SettingsError(f"bad state version {version!r}")
        values = state.get("settings") or {}
        known = {f.name for f in dataclasses.fields(cls)}
        values = {k: v for k, v in values.items() if k in known}
        base = base or cls()
        for key in ("scale", "tuning"):
            # A tuning (file) that is gone: the rest of the state still loads, this keeps base's
            if key in values and not _resolves(key, values):
                del values[key]
        result = base.updated(**{k: v for k, v in values.items() if k != "mode"})
        # The saved mode as it was (thunder_preset alone would set its preset's)
        return result.updated(mode=values["mode"]) if "mode" in values else result

    def updated(self, **changes) -> "Settings":
        """A copy with checked changes (SettingsError for an unknown key or a bad value)."""
        known = {f.name for f in dataclasses.fields(self)}
        values = {}
        for key, value in changes.items():
            key = key.replace("-", "_")
            if key not in known:
                raise SettingsError(f"unknown setting {key!r}; settings: {', '.join(sorted(known))}")
            values[key] = _convert(key, value)
        if "thunder_preset" in values and "mode" not in values and \
                values.get("surface", self.surface) == SURFACE_THUNDER:
            # Selecting a thunder preset sets its MIDI mode (README "Thunder layout")
            from .pads import THUNDER_PRESETS, parse_thunder_preset
            texts = tuple(values.get("thunder_presets", self.thunder_presets))
            texts += THUNDER_PRESETS[len(texts):]
            preset = values["thunder_preset"]
            if 1 <= preset <= 9:
                mode = parse_thunder_preset(texts[preset - 1]).mode
                if mode in MODES:
                    values["mode"] = mode
        result = dataclasses.replace(self, **values)
        result.check()
        return result

    def check(self) -> None:
        try:
            tn.check_settings(self)
        except (tn.TuningError, ScaleError) as ex:
            raise SettingsError(str(ex)) from None
        from .glide import GlideError, check as check_glide
        try:
            check_glide(self.glide_quantize, self)
        except GlideError as ex:
            raise SettingsError(str(ex)) from None
        if not 0 <= self.glide_magnet <= 1:
            raise SettingsError("glide_magnet: 0..1")
        if not 0 <= self.glide_slew_ms <= 50:
            raise SettingsError("glide_slew_ms: 0..50 ms")
        if self.tuning_root is not None and not 0 <= self.tuning_root <= 127:
            raise SettingsError("tuning_root: a note 0..127, or none (the tonic)")
        if self.tuning_reference_hz is not None and not 300 <= self.tuning_reference_hz <= 600:
            raise SettingsError("tuning_reference_hz: 300..600 Hz (A4), or none (440)")
        if self.layout not in LAYOUTS:
            raise SettingsError(f"layout: {' or '.join(LAYOUTS)}")
        if self.row_unit not in (SEMITONES, STEPS):
            raise SettingsError(f"row_unit: {SEMITONES} or {STEPS}")
        if self.y_mode not in Y_MODES:
            raise SettingsError(f"y_mode: {' or '.join(Y_MODES)}")
        if not 1 <= self.columns <= 64 or not 1 <= self.rows <= 32:
            raise SettingsError("columns 1..64, rows 1..32")
        if not 0 <= self.in_tune <= 0.9:
            raise SettingsError("in_tune: 0..0.9 (of the cell width)")
        if not 1 <= self.velocity <= 127:
            raise SettingsError("velocity: 1..127")
        if self.velocity_source not in VELOCITY_SOURCES:
            raise SettingsError(f"velocity_source: {', '.join(VELOCITY_SOURCES)}")
        if not self.velocity_in_max > self.velocity_in_min:
            raise SettingsError("velocity_in_max > velocity_in_min")
        if not 0.1 <= self.velocity_curve <= 10 or not 0.1 <= self.z_curve <= 10:
            raise SettingsError("velocity_curve, z_curve: 0.1..10")
        if not 1 <= self.velocity_out_min <= 127 or not 1 <= self.velocity_out_max <= 127:
            raise SettingsError("velocity_out_min, velocity_out_max: 1..127")
        if self.z_source not in Z_SOURCES:
            raise SettingsError(f"z_source: {', '.join(Z_SOURCES)}")
        if self.z_target not in Z_TARGETS:
            raise SettingsError(f"z_target: {', '.join(Z_TARGETS)}")
        if not 1 <= self.z_cc <= 119 or self.z_cc == 74:
            raise SettingsError("z_cc: a controller 1..119 but 74 (z_target timbre is CC74)")
        if not self.z_in_max > self.z_in_min:
            raise SettingsError("z_in_max > z_in_min")
        if not 0 <= self.z_out_min <= 127 or not 0 <= self.z_out_max <= 127:
            raise SettingsError("z_out_min, z_out_max: 0..127")
        if not 0 <= self.z_smooth <= 2000:
            raise SettingsError("z_smooth: 0..2000 ms")
        if (self.z_source != Z_OFF and self.z_target == "cc" and self.surface != SURFACE_KEYGRID
                and self.pad_angle_cc is not None):
            raise SettingsError("z_target cc and pad_angle_cc: the pads have one extra controller, use one")
        if self.mode not in MODES:
            raise SettingsError(f"mode: {' or '.join(MODES)}")
        for name in ("master", "channel"):
            value = getattr(self, name)
            if value is not None and not 0 <= value <= 15:
                raise SettingsError(f"{name}: 0..15 (0-based)")
        for name in ("member_channels", "exclude_channels"):
            if any(not 0 <= ch <= 15 for ch in getattr(self, name)):
                raise SettingsError(f"{name}: channels 0..15 (0-based)")
        if len(set(self.member_channels)) != len(self.member_channels):
            raise SettingsError("member_channels: each channel once")
        if not 1 <= self.member_count <= 15:
            raise SettingsError("member_count: 1..15")
        if self.mode == MODE_MPE and not self.members():
            raise SettingsError("no MPE member channel left (master, exclude_channels)")
        for name in ("bend_range", "master_bend_range", "channel_bend_range"):
            if not 1 <= getattr(self, name) <= 96:
                raise SettingsError(f"{name}: 1..96")
        if not -1 <= self.octave <= 9:
            raise SettingsError("octave: -1..9")
        if self.y_drag_range <= 0:
            raise SettingsError("y_drag_range: > 0")
        if self.surface not in SURFACES:
            raise SettingsError(f"surface: {', '.join(SURFACES)}")
        if self.grid_size not in GRID_SIZES:
            raise SettingsError(f"grid_size: {', '.join(GRID_SIZES)}")
        if not self.grid_client or any(c.isspace() or c == "/" for c in self.grid_client):
            raise SettingsError("grid_client: auto, NAME or NAME-N")
        if not 1 <= self.drum_columns <= 16 or not 1 <= self.drum_rows <= 16:
            raise SettingsError("drum_columns, drum_rows: 1..16")
        if not 0 <= self.drum_gap <= 0.5:
            raise SettingsError("drum_gap: 0..0.5")
        if self.drum_shape not in DRUM_SHAPES:
            raise SettingsError(f"drum_shape: {', '.join(DRUM_SHAPES)}")
        if not 0 <= self.drum_base <= 127 or any(not 0 <= n <= 127 for n in self.drum_notes):
            raise SettingsError("drum_base, drum_notes: notes 0..127")
        if self.pad_velocity not in PAD_VELOCITIES:
            raise SettingsError(f"pad_velocity: {' or '.join(PAD_VELOCITIES)}")
        if not 1 <= self.pad_velocity_centre <= 127 or not 1 <= self.pad_velocity_edge <= 127:
            raise SettingsError("pad_velocity_centre, pad_velocity_edge: 1..127")
        if not 0 <= self.pad_timbre_centre <= 127 or not 0 <= self.pad_timbre_edge <= 127:
            raise SettingsError("pad_timbre_centre, pad_timbre_edge: 0..127")
        if not 0.1 <= self.pad_curve <= 10:
            raise SettingsError("pad_curve: 0.1..10")
        if self.pad_angle_cc is not None and (not 1 <= self.pad_angle_cc <= 119 or self.pad_angle_cc == 74):
            raise SettingsError("pad_angle_cc: a controller 1..119 but 74, or none")
        if self.pad_bend not in PAD_BENDS:
            raise SettingsError(f"pad_bend: {', '.join(PAD_BENDS)}")
        if not -24 <= self.pad_bend_range <= 24:
            raise SettingsError("pad_bend_range: -24..24 semitones")
        if not -48 <= self.handpan_transpose <= 48:
            raise SettingsError("handpan_transpose: -48..48")
        if not 1 <= self.drum_hit_scale <= 3 or not 1 <= self.handpan_hit_scale <= 3:
            raise SettingsError("drum_hit_scale, handpan_hit_scale: 1..3")
        if not 0 <= self.handpan_hit_max <= 6:
            raise SettingsError("handpan_hit_max: 0..6")
        if not 0 <= self.pad_timbre_margin <= 0.2:
            raise SettingsError("pad_timbre_margin: 0..0.2")
        if self.handpan_slap is not None and not 0 <= self.handpan_slap <= 127:
            raise SettingsError("handpan_slap: a note 0..127, or none")
        if self.hands_assign not in HANDS_ASSIGNS:
            raise SettingsError(f"hands_assign: {', '.join(HANDS_ASSIGNS)}")
        if self.hands_row_offset not in HANDS_ROW_OFFSETS and not (
                self.hands_row_offset.isdigit() and 1 <= int(self.hands_row_offset) <= 24):
            raise SettingsError(f"hands_row_offset: {', '.join(HANDS_ROW_OFFSETS)} or 1..24 scale degrees")
        if not 1 <= self.hands_rows <= 4:
            raise SettingsError("hands_rows: 1..4")
        if not 0.05 <= self.hands_size <= 0.4:
            raise SettingsError("hands_size: 0.05..0.4 (of the shorter side)")
        if not 0 <= self.hands_spread <= 6:
            raise SettingsError("hands_spread: 0..6 fingertip distances")
        if not -15 <= self.hands_rotate <= 60:
            raise SettingsError("hands_rotate: -15..60 degrees")
        if not 0 <= self.hands_row_fan <= 3:
            raise SettingsError("hands_row_fan: 0..3 fingertip distances")
        if not 0 <= self.hands_arc <= 2:
            raise SettingsError("hands_arc: 0..2")
        if not 0.5 <= self.hands_thumb <= 2:
            raise SettingsError("hands_thumb: 0.5..2")
        if not 1 <= self.hands_hit_scale <= 3:
            raise SettingsError("hands_hit_scale: 1..3")
        if not 1 <= self.thunder_preset <= 9:
            raise SettingsError("thunder_preset: 1..9")
        if len(self.thunder_presets) > 9:
            raise SettingsError("thunder_presets: at most nine")
        if len(self.thunder_hex_cc) != 6 or any(not 0 <= c <= 119 for c in self.thunder_hex_cc):
            raise SettingsError("thunder_hex_cc: six controllers 0..119 (A's x, y, z, B's x, y, z)")
        if len(self.thunder_button_cc) != 8 or any(not 0 <= c <= 119 for c in self.thunder_button_cc):
            raise SettingsError("thunder_button_cc: eight controllers 0..119")
        if self.thunder_cc_channel is not None and not 0 <= self.thunder_cc_channel <= 15:
            raise SettingsError("thunder_cc_channel: 0..15 (0-based), or none")
        if not -12 <= self.thunder_feather_bend <= 12:
            raise SettingsError("thunder_feather_bend: -12..12 semitones")
        if not 1 <= self.thunder_hit_scale <= 2:
            raise SettingsError("thunder_hit_scale: 1..2")
        if self.hands_calibration is not None:
            c = self.hands_calibration
            if len(c) != 6 or not all(math.isfinite(v) for v in c) or \
                    math.hypot(c[0] - c[2], c[1] - c[3]) < 1 or math.hypot(c[4] - c[2], c[5] - c[3]) < 1:
                raise SettingsError("hands_calibration: lx ly mx my tx ty in mm (the little finger, the middle "
                                    "finger, the thumb; apart), or none")
        from .pads import HandpanError, ThunderError, parse_handpan, parse_thunder_preset
        try:
            parse_handpan(self.handpan_scale)
            for text in self.thunder_presets:
                parse_thunder_preset(text)
        except (HandpanError, ThunderError) as ex:
            raise SettingsError(str(ex)) from None

    @property
    def thunder_preset_texts(self) -> tuple[str, ...]:
        """The nine presets: thunder_presets, the rest from pads.THUNDER_PRESETS."""
        from .pads import THUNDER_PRESETS
        return tuple(self.thunder_presets) + THUNDER_PRESETS[len(self.thunder_presets):]

    def as_dict(self) -> dict:
        """The settings as plain values (JSON: channel tuples as lists)."""
        return {k: list(v) if isinstance(v, tuple) else v for k, v in dataclasses.asdict(self).items()}


def _tuning_name(value) -> str:
    """A scale's or tuning's name; a path (from "/", "~" or ".", or ending in ".scl") as "file:"
    and the absolute path."""
    text = str(value).strip()
    if not text.startswith(tn.FILE_PREFIX) and (text.startswith(("/", "~", ".")) or text.lower().endswith(".scl")):
        return tn.FILE_PREFIX + os.path.abspath(os.path.expanduser(text))
    return text


def _resolves(key: str, values: dict) -> bool:
    """Whether a saved state's scale or tuning can be found (its file may be gone)."""
    name = _tuning_name(values[key])
    if key == "scale" and name in tn.SCALES:
        return True
    host = Settings(host_tuning=tuple(float(v) for v in values.get("host_tuning") or ()),
                    host_tuning_name=str(values.get("host_tuning_name", ""))) \
        if values.get("host_tuning") else None
    try:
        tn.find(name, host)
    except (tn.TuningError, ValueError, SettingsError):
        return False
    return True


def parse_tonic(value) -> float:
    """A tonic as semitones above C: a number or a name ("C", "F#", "Bb")."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) % 12
    text = str(value).strip()
    try:
        return float(text) % 12
    except ValueError:
        pass
    name = text[:1].upper() + text[1:]
    flats = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}
    name = flats.get(name, name)
    if name not in NOTE_NAMES:
        raise SettingsError(f"tonic {value!r}: a note name (C, F#, Bb) or semitones above C")
    return float(NOTE_NAMES.index(name))


def parse_channels(value) -> tuple[int, ...]:
    """0-based channels: a list or tuple of numbers, or a text "1,2,5-9" (also 0-based)."""
    if value is None or value == "":
        return ()
    if isinstance(value, str):
        result: list[int] = []
        for part in value.replace(" ", "").split(","):
            if not part:
                continue
            low, sep, high = part.partition("-")
            if sep:
                result.extend(range(int(low), int(high) + 1))
            else:
                result.append(int(part))
        return tuple(result)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (int(value),)
    return tuple(int(v) for v in value)


def _bool(value) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).lower()
    if text in ("1", "true", "on", "yes", "show"):
        return True
    if text in ("0", "false", "off", "no", "hide"):
        return False
    raise SettingsError(f"expected on/off, got {value!r}")


def _convert(key: str, value):
    try:
        if key == "tonic":
            return parse_tonic(value)
        if key in ("octave", "columns", "rows", "velocity", "member_count", "bend_range", "master_bend_range",
                   "channel_bend_range", "drum_columns", "drum_rows", "pad_velocity_centre", "pad_velocity_edge",
                   "pad_timbre_centre", "pad_timbre_edge", "handpan_transpose", "velocity_out_min",
                   "velocity_out_max", "z_cc", "z_out_min", "z_out_max", "hands_rows", "thunder_preset"):
            return int(value)
        if key in ("scale", "tuning"):
            return _tuning_name(value)
        if key == "glide_quantize":
            text = str(value).strip()
            head, sep, rest = text.partition(":")
            if sep and head.lower() == "tuning":
                return "tuning:" + _tuning_name(rest)
            return text.lower().replace(" ", "")
        if key in ("glide_magnet", "glide_slew_ms"):
            return float(value)
        if key == "host_tuning_name":
            return str(value).strip()
        if key == "host_tuning":
            if isinstance(value, str):
                value = value.replace(",", " ").split()
            return tuple(float(v) for v in value or ())
        if key in ("tuning_root", "tuning_reference_hz"):
            if value is None or str(value).strip().lower() in ("", "none", "off", "tonic"):
                return None
            return parse_note_name(value) if key == "tuning_root" else float(value)
        if key == "drum_base":
            return parse_note_name(value)
        if key in ("master", "channel", "pad_angle_cc", "thunder_cc_channel"):
            if value is None or str(value).strip().lower() in ("", "none", "off"):
                return None
            return int(value)
        if key == "handpan_slap":
            if value is None or str(value).strip().lower() in ("", "none", "off"):
                return None
            return parse_note_name(value)
        if key in ("member_channels", "exclude_channels"):
            return parse_channels(value)
        if key in ("thunder_hex_cc", "thunder_button_cc"):
            if isinstance(value, str):
                value = value.replace(",", " ").split()
            return tuple(int(v) for v in value)
        if key == "thunder_presets":
            if isinstance(value, str):
                value = [v for v in value.split(";")]
            return tuple(" ".join(str(v).split()) for v in value)
        if key == "drum_notes":
            if isinstance(value, str):
                return tuple(parse_note_name(v) for v in value.replace(",", " ").split())
            return tuple(parse_note_name(v) for v in value or ())
        if key in ("row_offset", "y_drag_range", "in_tune", "velocity_in_min", "velocity_in_max", "drum_gap",
                   "pad_curve", "pad_bend_range", "drum_hit_scale", "pad_timbre_margin", "handpan_hit_scale",
                   "handpan_hit_max", "velocity_curve", "z_in_min", "z_in_max", "z_curve", "z_smooth", "hands_size",
                   "hands_spread", "hands_arc", "hands_thumb", "hands_hit_scale", "hands_rotate", "hands_row_fan",
                   "thunder_feather_bend", "thunder_hit_scale"):
            return float(value)
        if key in ("show_outside", "snap", "send_config", "handpan_show_hit", "handpan_fill", "z_continuous",
                   "touch_rings", "touch_ring_labels", "hands_show_degrees", "tuning_show_cents", "grid_slide",
                   "grid_labels", "grid_screen", "grid_controls", "grid_arc"):
            return _bool(value)
        if key in ("grid_client", "grid_size"):
            text = str(value).strip()
            return (text.lower() or "auto") if key == "grid_size" or text.lower() == "auto" else text
        if key == "hands_row_offset":
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if value != int(value):
                    raise SettingsError(f"hands_row_offset: whole scale degrees, got {value!r}")
                return str(int(value))
            text = str(value).strip().lower()
            try:
                number = float(text)
            except ValueError:
                return text
            return str(int(number)) if number == int(number) else text
        if key == "hands_assign":
            text = str(value).strip().lower().replace("_", "-")
            return "mirror-symmetric" if text in ("symmetric", "mirror-symmetric") else text
        if key == "hands_calibration":
            if value is None or str(value).strip().lower() in ("", "none", "off"):
                return None
            if isinstance(value, str):
                value = value.replace(",", " ").split()
            return tuple(float(v) for v in value)
        if key in ("velocity_source", "z_source"):
            text = str(value).strip().lower()
            return "size" if text == "major" else ("off" if key == "z_source" and text in ("", "none") else text)
        if key == "layout":
            text = str(value).replace("_", "-").lower()
            return IN_KEY if text in ("in-key", "inkey", "key") else text
    except (TypeError, ValueError, ScaleError) as ex:
        if isinstance(ex, SettingsError):
            raise
        raise SettingsError(f"{key}: bad value {value!r}") from None
    return str(value)
