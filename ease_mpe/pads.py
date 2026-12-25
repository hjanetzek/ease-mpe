# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The pad surfaces: drums (a grid of pads), the handpan (a ding and a ring of tone fields) and
the hands (two clusters of five fingertip fields per row, in key; "The hands" below), their
layout, hit test and the expression from the strike position (doc/ARCHITECTURE.md "Pads").
Qt-free; the C model (native/src/model.c) runs the same hit test and expression on the table
native.py builds from these pads (tests/test_native.py keeps them byte-identical).

**Coordinates.** Touches come normalised to the surface (x 0..1 from the left, y 0..1 from the
top). The pads live in *surface units*: x 0..aspect, y 0..1 (aspect = width / height in
pixels), so a circle is a circle on the screen. A pad has a centre (cx, cy), half axes (rx, ry)
in its own frame, a rotation ``angle`` (radians, clockwise on the screen) and a shape: a
rectangle, an ellipse, or a rounded rectangle (``corner`` radius). A point's pad-local position:

    dx, dy = px - cx, py - cy
    lx = cos(angle) dx + sin(angle) dy          ly = -sin(angle) dx + cos(angle) dy

(ly downwards, as on the screen).

**The hit test** (``PadSurface.hit``, model.c pad_hit). A pad is a *field* (a drum pad, the
handpan's ding, ring and bottom notes) or the *background* (the handpan's shoulder: the whole
pan, ``background``). A field's hit distance h is its normalised distance in its own frame: an
ellipse sqrt((lx / rx)^2 + (ly / ry)^2), a rectangle or rounded rectangle max(|lx| / rx, |ly| / ry)
(1 on the drawn edge). Its active area is its drawn shape and, with s = max(1, ``hit_scale``)
above 1, h <= s (at s = 1 the drawn shape alone: a rounded rectangle without its corners). In
order:

1. of the fields whose active area holds the point the one with the smallest h (the first in the
   list on a tie): where enlarged areas overlap, the space between the fields is split by the
   weighted distance (Voronoi-like, bigger fields reach further);
2. else the first background pad whose drawn shape holds the point (the slap);
3. else the field with the smallest h if h <= ``hit_max`` (larger than s, else off);
4. else nothing.

A field that is hit beyond its drawn edge goes on towards the edge's expression, which it
reaches ``pad_timbre_margin`` outside the drawn edge (the expression's distance e below).

**Expression** (per touch, the landing pad's frame, also after the finger left it):

- the distance d = sqrt((lx / rx)^2 + (ly / ry)^2): 0 at the centre, 1 on the drawn edge of an
  ellipse (and of a rectangle's inscribed ellipse), unclamped: the touch state's ``distance``
  (for tuning);
- the expression's distance e (``expression_distance``, model.c pad_expression_distance): the
  normalised distance to the drawn shape enlarged by the margin m on both half axes, clamped to
  1; an ellipse min(sqrt((lx / (rx + m))^2 + (ly / (ry + m))^2), 1), a (rounded) rectangle
  min(max(|lx| / (rx + m), |ly| / (ry + m)), 1). So 0 at the centre and 1 (the edge's
  expression) a fixed distance m outside every drawn field. m = ``pad_timbre_margin`` times the
  surface's shorter side (``timbre_margin``; the same absolute size for all fields: the default
  0.025 is about 3 mm on a 10" 1280x800 screen, about 2/3 of what a hit scale of 1.35 adds to a
  mid-sized ring field); 0: the edge's expression at the drawn edge;
- c = e ** pad_curve (the scaling curve: below 1 rises fast near the centre, above 1 late
  towards the edge); CC74 = round(timbre_centre + (timbre_edge - timbre_centre) c), on the
  landing and on every move;
- the velocity, with pad_velocity "distance": round(velocity_centre + (velocity_edge -
  velocity_centre) c) at the landing (1..127); else the fixed (or pressure / size) velocity;
- the angle a = atan2(-ly / ry, lx / rx) in [0, 2 pi) (0 at the right, counter-clockwise), as
  round(a / 2 pi * 127) on ``pad_angle_cc`` if set;
- pitch bend (``pad_bend``, off by default) from the move since the touch-down, in pad radii,
  clamped to [-1, 1], times ``pad_bend_range`` semitones: "radial" e - e0, "vertical"
  (ly0 - ly) / ry, "horizontal" (lx - lx0) / rx.
"""

import math
import re
from dataclasses import dataclass, field

from .scaler import ScaleError, note_name, parse_note_name

SHAPE_RECT = 0
SHAPE_ELLIPSE = 1
SHAPE_ROUNDED = 2
SHAPE_POLYGON = 3
DRUM_SHAPE = {"square": SHAPE_RECT, "round": SHAPE_ELLIPSE, "rounded": SHAPE_ROUNDED}
SHAPE_NAMES = {SHAPE_RECT: "rect", SHAPE_ELLIPSE: "ellipse", SHAPE_ROUNDED: "rounded", SHAPE_POLYGON: "polygon"}
MAX_VERTICES = 8
"""A polygon pad's most vertices (model.c EASEMPE_PAD_MAX_VERTICES)."""

# What a touch on a pad does (Pad.action; model.c enum easempe_pad_action)
ACTION_NOTE = "note"
ACTION_XYZ = "xyz"
"""X, Y and Z of the touch as three controllers (no note)."""
ACTION_BUTTON = "button"
"""A momentary controller: 127 at the touch-down, 0 when it lifts (no note)."""
ACTION_SLIDER = "slider"
"""A controller from the position along the pad's axis, 0..127 (no note)."""
ACTION_MODIFIER = "modifier"
"""Silent; while held, a touch on a pad with a ``preset`` selects that preset (the thunder's
programmer's bar)."""
ACTIONS = (ACTION_NOTE, ACTION_XYZ, ACTION_BUTTON, ACTION_SLIDER, ACTION_MODIFIER)

KIND_PAD = "pad"
KIND_DING = "ding"
KIND_TONE = "tone"
KIND_BOTTOM = "bottom"
KIND_SLAP = "slap"
KIND_FINGER = "finger"
KIND_KEY = "key"
KIND_FEATHER = "feather"
KIND_HEX = "hex"
KIND_FUNCTION = "function"

BEND_MODES = {"off": 0, "radial": 1, "vertical": 2, "horizontal": 3}
# The pan's radius as a part of the surface's smaller side's half
PAN_MARGIN = 0.985
# handpan_fill: the pan's long half axis at most this much of its short one
PAN_FILL_MAX = 1.22

GM_DRUMS = {
    35: "Kick 2", 36: "Kick", 37: "Side Stick", 38: "Snare", 39: "Clap", 40: "E-Snare", 41: "Low Floor Tom",
    42: "Closed HH", 43: "High Floor Tom", 44: "Pedal HH", 45: "Low Tom", 46: "Open HH", 47: "Low-Mid Tom",
    48: "Hi-Mid Tom", 49: "Crash", 50: "High Tom", 51: "Ride", 52: "China", 53: "Ride Bell", 54: "Tambourine",
    55: "Splash", 56: "Cowbell", 57: "Crash 2", 58: "Vibraslap", 59: "Ride 2", 60: "Hi Bongo", 61: "Low Bongo",
    62: "Mute Conga", 63: "Open Conga", 64: "Low Conga", 65: "High Timbale", 66: "Low Timbale", 67: "High Agogo",
    68: "Low Agogo", 69: "Cabasa", 70: "Maracas", 71: "Short Whistle", 72: "Long Whistle", 73: "Short Guiro",
    74: "Long Guiro", 75: "Claves", 76: "Hi Wood Block", 77: "Low Wood Block", 78: "Mute Cuica",
    79: "Open Cuica", 80: "Mute Triangle", 81: "Open Triangle",
}

# Handpan scales: the ding | the ring from low to high [| bottom notes]
HANDPAN_SCALES = {
    "D Kurd": "D3 | A3 Bb3 C4 D4 E4 F4 G4 A4",
    "D Celtic Minor": "D3 | A3 C4 D4 E4 F4 G4 A4 C5",
    "D Integral": "D3 | A3 Bb3 C4 D4 E4 F4 A4",
    "D Hijaz": "D3 | A3 Bb3 C#4 D4 E4 F4 G4 A4",
    "F Pygmy": "F3 | G3 Ab3 C4 Eb4 F4 G4 Ab4 C5",
    "D Amara": "D3 | A3 C4 D4 E4 F4 A4 C5",
    "F Equinox": "F3 | Ab3 C4 Db4 Eb4 F4 G4 Ab4 C5",
    "D Kurd 12": "D3 | A3 Bb3 C4 D4 E4 F4 G4 A4 | F3 G3 C5",
}
MAX_RING = 12
MAX_BOTTOM = 8


class HandpanError(ValueError):
    pass


@dataclass
class Pad:
    index: int
    note: int | None
    """The MIDI note, None: silent (a touch there plays nothing)."""
    cx: float
    cy: float
    rx: float
    ry: float
    angle: float = 0.0
    shape: int = SHAPE_ELLIPSE
    corner: float = 0.0
    kind: str = KIND_PAD
    label: str = ""
    role: str = "pad"
    """For the colours: "pad" (drums), "tonic" / "scale" (the handpan: the ding's pitch class or
    not), "slap", "silent"."""
    drawn: bool = True
    background: bool = False
    """The hit test's background (the handpan's shoulder): it only gets what no field's active
    area holds, with its drawn shape."""
    detune: int = 0
    """The pitch above ``note`` in 1/10000 semitone (-10000..10000; the hands' microtonal scales):
    the note starts with that bend (model.c easempe_pad.detune)."""
    degree: int | None = None
    """The hands: the scale degree (0 the tonic, within the period)."""
    group: int = -1
    """The hands: the hand cluster (PadSurface.groups) the field belongs to."""
    vertices: tuple[tuple[float, float], ...] = ()
    """SHAPE_POLYGON: the corners in the pad's frame (surface units, convex, the centre inside;
    3..MAX_VERTICES); rx / ry are then the half extents of their bounding box."""
    action: str = ACTION_NOTE
    """What a touch does (ACTIONS); anything but a note plays no note."""
    ccs: tuple[int | None, ...] = ()
    """The controllers of the action: xyz (x, y, z; None: not sent), button and slider (cc,)."""
    cc_channel: int | None = None
    """The controllers' channel (0-based), None: none sent."""
    preset: int = 0
    """1..9: with a modifier pad held, a touch here selects this preset (silently); 0: none."""
    axis: tuple[float, float, float, float, float] | None = None
    """The slide along the pad (a feather): (ax, ay, lo, hi, across): the unit direction in the
    pad's frame from the near end to the far end, the projections of the two ends (the thunder's:
    where the centre line through the pad's centre leaves it), and the half width across it. The
    expression's distance e is then the position along it (0 at the near end, 1 at the far end)
    and the bend comes from the move across it; None: from the centre."""
    cents: float = 0.0
    """The tuning's deviation from 12-TET in cents (tunings.py; the display), 0 without one."""

    @property
    def pitch(self) -> float:
        """The field's pitch: the note and its detune (as model.c computes it)."""
        return float(self.note) + self.detune / 10000 if self.note is not None else 0.0

    def local(self, px: float, py: float) -> tuple[float, float]:
        """A point in surface units in the pad's frame (model.c pad_local)."""
        dx = px - self.cx
        dy = py - self.cy
        c = math.cos(self.angle)
        s = math.sin(self.angle)
        return c * dx + s * dy, -s * dx + c * dy

    def contains(self, lx: float, ly: float) -> bool:
        """model.c pad_contains"""
        if self.shape == SHAPE_POLYGON:
            return polygon_distance(self.vertices, lx, ly, 0.0) <= 1.0
        if self.shape == SHAPE_ELLIPSE:
            u = lx / self.rx
            v = ly / self.ry
            return u * u + v * v <= 1.0
        ax = abs(lx)
        ay = abs(ly)
        if ax > self.rx or ay > self.ry:
            return False
        if self.shape == SHAPE_ROUNDED and self.corner > 0:
            ex = ax - (self.rx - self.corner)
            ey = ay - (self.ry - self.corner)
            if ex > 0 and ey > 0:
                return ex * ex + ey * ey <= self.corner * self.corner
        return True

    def hit_distance(self, lx: float, ly: float) -> float:
        """The hit test's normalised distance (model.c pad_hit_distance): an ellipse's
        sqrt((lx / rx)^2 + (ly / ry)^2), a (rounded) rectangle's max(|lx| / rx, |ly| / ry); 1 on
        the drawn edge; a polygon's polygon_distance."""
        if self.shape == SHAPE_POLYGON:
            return polygon_distance(self.vertices, lx, ly, 0.0)
        if self.shape == SHAPE_ELLIPSE:
            u = lx / self.rx
            v = ly / self.ry
            return math.sqrt(u * u + v * v)
        return max(abs(lx) / self.rx, abs(ly) / self.ry)

    def surface_point(self, lx: float, ly: float) -> tuple[float, float]:
        """The inverse of local: a pad-local point in surface units."""
        c = math.cos(self.angle)
        s = math.sin(self.angle)
        return self.cx + c * lx - s * ly, self.cy + s * lx + c * ly

    def info(self) -> dict:
        return {"index": self.index, "note": self.note, "cx": self.cx, "cy": self.cy, "rx": self.rx, "ry": self.ry,
                "angle": self.angle, "shape": SHAPE_NAMES[self.shape], "corner": self.corner, "kind": self.kind,
                "label": self.label,
                "name": (self.label if self.kind in (KIND_DING, KIND_TONE, KIND_BOTTOM, KIND_FINGER)
                         else note_name(self.note)) if self.note is not None else "",
                "role": self.role, "drawn": self.drawn, "background": self.background, "detune": self.detune,
                "degree": self.degree, "group": self.group,
                "vertices": [dict(zip("xy", self.surface_point(x, y))) for x, y in self.vertices],
                "action": self.action, "ccs": list(self.ccs), "ccChannel": self.cc_channel, "preset": self.preset,
                "axis": self._axis_ends(), "cents": round(self.cents, 2)}

    def _axis_ends(self) -> dict | None:
        """The slide's near and far ends in surface units (x0, y0, x1, y1; the drawing's gradient)
        and its half width (across)."""
        if self.axis is None:
            return None
        ax, ay, lo, hi, half = self.axis
        x0, y0 = self.surface_point(ax * lo, ay * lo)
        x1, y1 = self.surface_point(ax * hi, ay * hi)
        return {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "across": half}


@dataclass
class PadSurface:
    kind: str
    """"drums", "handpan", "hands" or "thunder"."""
    aspect: float
    pads: list[Pad] = field(default_factory=list)
    pan: tuple[float, float, float, float] | None = None
    """The handpan's pan (cx, cy, rx, ry) in surface units: a disc (rx = ry), with handpan_fill
    an ellipse."""
    hit_scale: float = 1.0
    """The fields' active areas: h <= hit_scale (below 1: 1, the drawn shapes)."""
    hit_max: float = 0.0
    """Beyond the active areas (and the background) the nearest field within h <= hit_max (off
    unless above hit_scale)."""
    timbre_margin: float = 0.0
    """The expression's margin m in surface units (``timbre_margin``)."""
    groups: list[dict] = field(default_factory=list)
    """The hands: per hand cluster {"row", "hand" ("left" / "right"), "fields" (pad indices,
    thumb to little), "points" (the fields' centres in that order), "margin" (the faint outline
    around the fields, surface units), "band" (the width of the band through the centres)}."""
    fit: dict = field(default_factory=dict)
    """The hands: {"rows" (laid out), "requested" (hands_rows), "calibrated", "shrunk" (the pitch
    below the wanted one), "pitch" (surface units), "rotate" (degrees)}; the thunder: its preset
    {"preset", "mode", "scale", "tonic", "transpose"}."""
    panel: tuple[float, float, float, float] | None = None
    """The thunder: its panel (x, y of the top left, width, height) in surface units."""

    def smallest_field(self) -> float:
        """The smallest drawn field's smaller diameter, surface units (the touch target check)."""
        sizes = [2 * min(p.rx, p.ry) for p in self.pads if p.drawn and not p.background]
        return min(sizes) if sizes else 0.0

    def hit(self, x: float, y: float) -> tuple[Pad, float, float] | None:
        """The pad under a normalised position and the position in its frame (the module's "hit
        test"; model.c pad_hit)."""
        px = x * self.aspect
        scale = max(1.0, self.hit_scale)
        best = None
        near = None
        for pad in self.pads:
            if pad.background:
                continue
            lx, ly = pad.local(px, y)
            h = pad.hit_distance(lx, ly)
            if (pad.contains(lx, ly) or (scale > 1.0 and h <= scale)) and (best is None or h < best[0]):
                best = (h, pad, lx, ly)
            if near is None or h < near[0]:
                near = (h, pad, lx, ly)
        if best is not None:
            return best[1:]
        for pad in self.pads:
            if pad.background:
                lx, ly = pad.local(px, y)
                if pad.contains(lx, ly):
                    return pad, lx, ly
        if near is not None and self.hit_max > scale and near[0] <= self.hit_max:
            return near[1:]
        return None

    def hit_outline(self, index: int, rays: int = 72) -> list[tuple[float, float]]:
        """The outline of a field's active area (for the --handpan-show-hit hint): per ray from
        its centre the farthest point still hitting it, reached without leaving it (surface
        units). Empty for a background pad. A polygon's rays run in its hit distance h (the drawn
        edge at h 1, which is its own)."""
        pad = self.pads[index]
        if pad.background:
            return []
        reach = max(1.0, self.hit_scale, self.hit_max) * 1.02
        polygon = pad.shape == SHAPE_POLYGON
        steps, halvings = (3, 8) if polygon else (24, 10)
        # Only the pads that can reach the rays' points take part (the same answers, faster)
        span = reach * (math.hypot(pad.rx, pad.ry) if polygon else max(pad.rx, pad.ry))
        near = PadSurface(self.kind, self.aspect, [p for p in self.pads if p.background or math.hypot(
            p.cx - pad.cx, p.cy - pad.cy) <= span + reach * (math.hypot(p.rx, p.ry) if p.shape == SHAPE_POLYGON
                                                             else max(p.rx, p.ry))],
            self.pan, self.hit_scale, self.hit_max, self.timbre_margin)

        def hits(lx, ly):
            px, py = pad.surface_point(lx, ly)
            got = near.hit(px / self.aspect, py)
            return got is not None and got[0] is pad

        points = []
        for k in range(rays):
            a = 2 * math.pi * k / rays
            if polygon:
                ux, uy = math.cos(a), math.sin(a)
                h = polygon_distance(pad.vertices, ux, uy, 0.0)
                ux, uy = ux / h, uy / h
                start = 1.0
            else:
                ux, uy = math.cos(a) * pad.rx, math.sin(a) * pad.ry
                start = 0.0
            inside = start
            outside = None
            for j in range(1, steps + 1):
                t = start + (reach - start) * j / steps
                if hits(ux * t, uy * t):
                    inside = t
                else:
                    outside = t
                    break
            if outside is not None:
                for _ in range(halvings):
                    mid = (inside + outside) / 2
                    if hits(ux * mid, uy * mid):
                        inside = mid
                    else:
                        outside = mid
            points.append(pad.surface_point(ux * inside, uy * inside))
        return points

    def local(self, pad: Pad, x: float, y: float) -> tuple[float, float]:
        return pad.local(x * self.aspect, y)

    def point(self, index: int, fx: float = 0.5, fy: float = 0.5) -> tuple[float, float]:
        """The normalised position of a point of a pad: fx 0..1 from its left, fy 0..1 from its
        bottom (in its frame; 0.5, 0.5 is the centre) — the scripted touches' cell=I,0."""
        pad = self.pads[index]
        px, py = pad.surface_point((fx - 0.5) * 2 * pad.rx, (0.5 - fy) * 2 * pad.ry)
        return px / self.aspect, py


# ---- The expression (model.c, the same formulas) ------------------------------------------

def polygon_distance(vertices, lx: float, ly: float, margin: float) -> float:
    """A convex polygon's normalised distance (model.c polygon_distance): the smallest factor the
    polygon, each edge moved out by ``margin`` along its normal, is scaled by about the centre
    (the frame's origin) to hold the point: the largest over the edges of (n . p) / (n . v + m |n|)
    (n the edge's outward normal, v a corner of it). 1 on the (moved) edge, 0 at the centre."""
    n = len(vertices)
    h = 0.0
    for i in range(n):
        x0, y0 = vertices[i]
        x1, y1 = vertices[(i + 1) % n]
        nx = y1 - y0
        ny = x0 - x1
        c = nx * x0 + ny * y0
        if c < 0:
            nx, ny, c = -nx, -ny, -c
        v = (nx * lx + ny * ly) / (c + margin * math.sqrt(nx * nx + ny * ny))
        if i == 0 or v > h:
            h = v
    return h


def along(pad: Pad, lx: float, ly: float) -> float:
    """A slide pad's position along its axis: 0 at the near end, 1 at the far end, clamped."""
    ax, ay, lo, hi, _ = pad.axis
    t = (ax * lx + ay * ly - lo) / (hi - lo)
    return 0.0 if t < 0.0 else 1.0 if t > 1.0 else t


def across(pad: Pad, lx: float, ly: float) -> float:
    """A slide pad's position across its axis, in its half widths (positive: right of the axis on
    the screen, seen from the near end), unclamped."""
    ax, ay, _, _, half = pad.axis
    return (ax * ly - ay * lx) / half


def distance(pad: Pad, lx: float, ly: float) -> float:
    if pad.shape == SHAPE_POLYGON:
        return polygon_distance(pad.vertices, lx, ly, 0.0)
    u = lx / pad.rx
    v = ly / pad.ry
    return math.sqrt(u * u + v * v)


def angle(pad: Pad, lx: float, ly: float) -> float:
    u = lx / pad.rx
    v = ly / pad.ry
    a = math.atan2(-v, u)
    if a < 0:
        a += 2 * math.pi
    return a


def timbre_margin(margin: float, aspect: float) -> float:
    """pad_timbre_margin (a part of the surface's shorter side) in surface units."""
    return margin * min(aspect, 1.0)


def expression_distance(pad: Pad, margin: float, lx: float, ly: float) -> float:
    """The expression's distance e: the normalised distance to the drawn shape enlarged by margin
    (surface units) on both half axes (a polygon: its edges moved out by margin along their
    normals), clamped to 1; a slide pad: its position along the axis (model.c
    pad_expression_distance)."""
    if pad.axis is not None:
        return along(pad, lx, ly)
    if pad.shape == SHAPE_POLYGON:
        e = polygon_distance(pad.vertices, lx, ly, margin)
        return e if e < 1.0 else 1.0
    u = lx / (pad.rx + margin)
    v = ly / (pad.ry + margin)
    if pad.shape == SHAPE_ELLIPSE:
        e = math.sqrt(u * u + v * v)
    else:
        e = max(abs(u), abs(v))
    return e if e < 1.0 else 1.0


def _shaped(d: float, curve: float) -> float:
    return d ** curve


def timbre(settings, d: float) -> int:
    c = _shaped(d, settings.pad_curve)
    value = round(settings.pad_timbre_centre + (settings.pad_timbre_edge - settings.pad_timbre_centre) * c)
    return max(0, min(127, value))


def distance_velocity(settings, d: float) -> int:
    c = _shaped(d, settings.pad_curve)
    value = round(settings.pad_velocity_centre + (settings.pad_velocity_edge - settings.pad_velocity_centre) * c)
    return max(1, min(127, value))


def unit_value(f: float) -> int:
    """0..1 (clamped) as a controller value 0..127."""
    f = 0.0 if f < 0.0 else 1.0 if f > 1.0 else f
    return round(f * 127)


def xy_values(pad: Pad, lx: float, ly: float) -> tuple[int, int]:
    """An xyz pad's X and Y controller values: 0..127 over its bounding box, X from the left, Y
    from the bottom (clamped)."""
    return unit_value((lx + pad.rx) / (2 * pad.rx)), unit_value((pad.ry - ly) / (2 * pad.ry))


def angle_value(a: float) -> int:
    return max(0, min(127, round(a / (2 * math.pi) * 127)))


def bend_semitones(settings, pad: Pad, lx0: float, ly0: float, e0: float, lx: float, ly: float, e: float,
                   slide_range: float = 0.0) -> float:
    """The bend in semitones (e0 / e: the expression's distance at the strike and now); a slide
    pad: the move across its axis since the strike, in its half widths, clamped to [-1, 1], times
    ``slide_range`` (0: off; pad_bend doesn't apply)."""
    if pad.axis is not None:
        if slide_range == 0:
            return 0.0
        delta = across(pad, lx, ly) - across(pad, lx0, ly0)
        delta = max(-1.0, min(1.0, delta))
        return slide_range * delta
    mode = BEND_MODES[settings.pad_bend]
    if mode == 0:
        return 0.0
    if mode == 1:
        delta = e - e0
    elif mode == 2:
        delta = (ly0 - ly) / pad.ry
    else:
        delta = (lx - lx0) / pad.rx
    delta = max(-1.0, min(1.0, delta))
    return settings.pad_bend_range * delta


# ---- Drums --------------------------------------------------------------------------------

def drum_label(note: int) -> str:
    return GM_DRUMS.get(note, "")


def drum_surface(settings, aspect: float) -> PadSurface:
    """drum_columns x drum_rows pads filling the surface, the first at the bottom left, then to
    the right and upwards."""
    cols, rows = settings.drum_columns, settings.drum_rows
    cw = aspect / cols
    ch = 1.0 / rows
    gap = settings.drum_gap * min(cw, ch)
    rx = max(1e-6, cw / 2 - gap / 2)
    ry = max(1e-6, ch / 2 - gap / 2)
    shape = DRUM_SHAPE[settings.drum_shape]
    corner = 0.25 * min(rx, ry) if shape == SHAPE_ROUNDED else 0.0
    pads = []
    for row in range(rows):
        for col in range(cols):
            i = row * cols + col
            if settings.drum_notes:
                note = settings.drum_notes[i] if i < len(settings.drum_notes) else None
            else:
                note = settings.drum_base + i
                note = note if note <= 127 else None
            pads.append(Pad(i, note, (col + 0.5) * cw, 1.0 - (row + 0.5) * ch, rx, ry, 0.0, shape, corner, KIND_PAD,
                            drum_label(note) if note is not None else "",
                            "pad" if note is not None else "silent"))
    return PadSurface("drums", aspect, pads, None, settings.drum_hit_scale, 0.0,
                      timbre_margin(settings.pad_timbre_margin, aspect))


# ---- The handpan --------------------------------------------------------------------------

def _notes(text: str) -> list[int]:
    try:
        return [parse_note_name(word) for word in text.replace(",", " ").split()]
    except ScaleError as ex:
        raise HandpanError(f"handpan scale: {ex}") from None


def parse_handpan(text: str) -> tuple[int, list[int], list[int]]:
    """(ding, ring notes, bottom notes) of a preset name (HANDPAN_SCALES, any case; also without
    its key: "Kurd") or of notes "D3 | A3 Bb3 ... [| F3 G3]" (without "|": the first is the
    ding)."""
    name = str(text).strip()
    presets = {k.lower(): v for k, v in HANDPAN_SCALES.items()}
    presets.update({k.split(" ", 1)[1].lower(): v for k, v in HANDPAN_SCALES.items()})
    notation = presets.get(name.lower(), name)
    parts = notation.split("|")
    if len(parts) == 1:
        notes = _notes(parts[0])
        if not notes:
            raise HandpanError("handpan scale: empty")
        ding, ring, bottom = notes[0], notes[1:], []
    elif len(parts) in (2, 3):
        head = _notes(parts[0])
        if len(head) != 1:
            raise HandpanError(f"handpan scale {name!r}: one ding before the |")
        ding, ring = head[0], _notes(parts[1])
        bottom = _notes(parts[2]) if len(parts) == 3 else []
    else:
        raise HandpanError(f"handpan scale {name!r}: ding | ring [| bottom]")
    if not 3 <= len(ring) <= MAX_RING:
        raise HandpanError(f"handpan scale {name!r}: 3..{MAX_RING} ring notes (presets: "
                           f"{', '.join(HANDPAN_SCALES)})")
    if len(bottom) > MAX_BOTTOM:
        raise HandpanError(f"handpan scale {name!r}: at most {MAX_BOTTOM} bottom notes")
    return ding, ring, bottom


def flat_name(note: int, prefer_flats: bool) -> str:
    """note_name, with flats (Bb3) if the scale was written with them."""
    name = note_name(note)
    if prefer_flats and "#" in name:
        return note_name(note + 1)[0] + "b" + name[2:]
    return name


def zigzag(n: int) -> list[float]:
    """The positions of n ring fields, in the order the notes go up: angles from the bottom
    (0: towards the player, positive: to the right), alternating left and right."""
    offset = 0.0 if n % 2 else 0.5
    angles = []
    for k in range(n):
        a = (k + offset) * 2 * math.pi / n
        if a > math.pi + 1e-9:
            a -= 2 * math.pi
        angles.append(a)
    return sorted(angles, key=lambda a: (round(abs(a), 9), a))


def handpan_surface(settings, aspect: float) -> PadSurface:
    ding, ring, bottom = parse_handpan(settings.handpan_scale)
    t = settings.handpan_transpose

    def note_of(n):
        n += t
        return n if 0 <= n <= 127 else None

    pc = (ding + t) % 12
    presets = {k.lower(): v for k, v in HANDPAN_SCALES.items()}
    presets.update({k.split(" ", 1)[1].lower(): v for k, v in HANDPAN_SCALES.items()})
    written = presets.get(settings.handpan_scale.strip().lower(), settings.handpan_scale)
    flats = re.search(r"[A-G]b", written) is not None
    # Untransposed: the names as written
    spelled = {} if t else {parse_note_name(w): w[0].upper() + w[1:] for w in
                            re.findall(r"[A-Ga-g][#b]?-?\d+", written)}
    # The layout in the surface's long / short axes: the pan in the middle, bottom notes beside
    # it along the long axis (left / right, in portrait below / above) where there is room
    short = min(aspect, 1.0)
    landscape = aspect >= 1.0
    long_half = (aspect if landscape else 1.0) / 2
    radius = 0.5 * short * PAN_MARGIN
    cx, cy = aspect / 2, 0.5
    sides = bool(bottom) and long_half - radius >= 0.12 * short
    inner = bool(bottom) and not sides
    pan_long = radius
    if settings.handpan_fill:
        room = long_half * PAN_MARGIN - (0.3 * short if sides else 0.0)
        pan_long = max(radius, min(radius * PAN_FILL_MAX, room))
    stretch = pan_long / radius
    sx, sy = (stretch, 1.0) if landscape else (1.0, stretch)
    pads: list[Pad] = []

    def add(note, x, y, rx, ry, angle_, kind, drawn=True):
        n = note_of(note) if note is not None else None
        if kind == KIND_SLAP:
            role = "slap"
        elif n is None:
            role = "silent"
        else:
            role = "tonic" if kind == KIND_DING or n % 12 == pc else "scale"
        label = "" if n is None else spelled.get(n) or flat_name(n, flats)
        pads.append(Pad(len(pads), n, x, y, rx, ry, angle_, SHAPE_ELLIPSE, 0.0, kind, label, role, drawn))

    ding_r = (0.26 if inner else 0.29) * radius
    add(ding, cx, cy, ding_r, ding_r, 0.0, KIND_DING)
    n = len(ring)
    ring_r = (0.55 if inner else 0.64) * radius
    size = 0.85 if inner else 1.0
    field = (0.22 if inner else 0.25) * radius
    outer = ring_r + field * size  # the fields' outer edges on one circle: the smaller further out
    for i, a in enumerate(zigzag(n)):
        f = (1.0 - 0.22 * i / (n - 1)) * size
        ry = field * f
        rx = min(0.9 * math.pi * ring_r / n, field) * f
        at = outer - ry
        add(ring[i], cx + sx * at * math.sin(a), cy + sy * at * math.cos(a), rx, ry, -a, KIND_TONE)
    if sides:
        # Columns hugging the pan: on an arc a gap outside it, as large as the room allows
        per_side = (len(bottom) + 1) // 2
        gap = 0.06 * short
        side = long_half - pan_long
        rb = min((side - gap - 0.01 * short) / 2, short / (2.3 * per_side - 0.3), 0.18 * short)
        step = 2.3 * rb
        reach = pan_long + gap + rb
        for i, note in enumerate(bottom):
            j = i // 2
            count = (len(bottom) + 1 - i % 2) // 2  # on this side
            across = ((count - 1) / 2 - j) * step  # the first ones nearest the player / left
            along = math.sqrt(max(0.0, reach * reach - across * across))
            along = min(along, long_half - rb - 0.01 * short)
            sign = -1.0 if i % 2 == 0 else 1.0
            if landscape:
                add(note, cx + sign * along, cy + across, rb, rb, 0.0, KIND_BOTTOM)
            else:
                add(note, cx - across, cy - sign * along, rb, rb, 0.0, KIND_BOTTOM)
    elif inner:
        rb_r = 0.87 * radius
        rb = 0.105 * radius
        for i, a in enumerate(zigzag(len(bottom))):
            add(bottom[i], cx + sx * rb_r * math.sin(a), cy + sy * rb_r * math.cos(a), rb, rb, -a, KIND_BOTTOM)
    pan_rx, pan_ry = radius * sx, radius * sy
    if settings.handpan_slap is not None:
        slap = settings.handpan_slap
        pads.append(Pad(len(pads), slap if 0 <= slap <= 127 else None, cx, cy, pan_rx, pan_ry, 0.0, SHAPE_ELLIPSE,
                        0.0, KIND_SLAP, "slap", "slap", False, True))
    return PadSurface("handpan", aspect, pads, (cx, cy, pan_rx, pan_ry), settings.handpan_hit_scale,
                      settings.handpan_hit_max, timbre_margin(settings.pad_timbre_margin, aspect))


# ---- The hands ----------------------------------------------------------------------------
#
# Per row two clusters of five elliptical fields where the fingertips of a relaxed hand rest, the
# left hand the mirror image of the right. The geometry of the right hand, in its own frame (x to
# the right, y up, in *pitches*: the distance between neighbouring fingertips; the origin at the
# middle fingertip):
#
#   index (-1, -0.18 arc), middle (0, 0), ring (1, -0.18 arc), little (1.95, -0.18 arc 1.95^2):
#   on a parabola, the middle finger highest, the little finger lower and a little further out;
#   the thumb (-1 - 0.85 thumb, -1.25 thumb): lower and further in, towards the body's centre (at
#   least 1.25 from the index finger: pushed away from it).
#
# Each field's long axis points away from the palm centre (0.35, -3.2). The whole hand is turned
# about it by ``hands_rotate`` degrees, the right hand anticlockwise and the left clockwise: the
# fingers point towards the middle like two relaxed hands on a table, the thumbs come closer and
# the outer fingers rise (HandGeometry.tilt, clockwise on the screen: the rotation's negative). A
# field is an ellipse, rx across the finger, ry along it (HAND_FIELDS, in pitches).
#
# A row: the two hands ``hands_spread`` pitches apart at their innermost fields (the thumbs, or
# the index fingers when turned far), the highest row so; each row below ``hands_row_fan``
# pitches wider (a V: 0 all rows alike). The rows are stacked as close as their shapes allow with
# HANDS_ROW_GAP between the fields of neighbouring rows (``_row_step``: they interlock, a row's
# thumbs above the gap between the lower row's hands, its outer fingers beside the lower row's
# risen little fingers). The pitch is hands_size (a part of the surface's shorter side), shrunk
# until everything fits.
#
# The calibration: three touches of one hand, the little finger L, the middle finger M and the
# thumb T (``assign_calibration`` tells them apart and a left hand from a right one), in
# millimetres, give the pitch (|L - M| over the default little finger's distance at the arc), the
# turn (the angle of L - M against the default: the hand's rotation) and the thumb's offset (T - M
# in the hand's frame, in pitches): ``calibration_geometry``; ``calibration_touches`` is its
# inverse. Settings.hands_calibration holds the three points as a right hand's, in mm (the surface's
# size in mm, Instrument.surface_mm, turns them into surface units). A calibrated hand keeps its
# size: rows that don't fit are left out (PadSurface.fit says how many fit), only a single row
# too large for the surface is shrunk.

FINGERS = ("thumb", "index", "middle", "ring", "little")
HAND_NAMES = ("left", "right")
HANDS_ASSIGNS = ("consecutive", "mirror", "mirror-symmetric")
HANDS_ROW_OFFSETS = ("octave", "fifth", "fourth")
CALIBRATION_HANDS = ("auto", "right", "left")
# The fields' half axes (across, along the finger) in pitches
HAND_FIELDS = {"thumb": (0.46, 0.52), "index": (0.42, 0.54), "middle": (0.42, 0.55), "ring": (0.41, 0.53),
               "little": (0.38, 0.48)}
HAND_PALM = (0.35, -3.2)
HAND_ARC = 0.18
HAND_THUMB_INDEX = 1.25
"""The least distance of the thumb's centre from the index finger's, in pitches."""
HAND_LITTLE_X = 1.95
HANDS_ROW_GAP = 0.32
"""The least gap between the fields of neighbouring rows, in pitches (the fingers' gap is 0.16)."""
HANDS_FINGER_GAP = 0.16
"""The fingers' gap (between neighbouring fields of a hand), in pitches."""
HANDS_OUTLINE = 0.12
"""The faint outline around a hand's fields, in pitches."""
HANDS_EDGE = 0.01
"""The least room to the surface's edges, a part of the shorter side."""
HANDS_MAX_ROWS = 4
DEFAULT_SURFACE_MM = 110.0
"""The surface's height in mm where the window doesn't say (Instrument.surface_mm None): a 10"
1280x800 screen's surface under the settings bar (648 px at 0.17 mm)."""


@dataclass(frozen=True)
class HandGeometry:
    """A right hand's fingertips (the left is its mirror image); the module's "The hands"."""
    pitch: float = 0.15
    """The distance between neighbouring fingertips: a part of the surface's shorter side (the
    layout's), or mm (a calibration's)."""
    arc: float = 1.0
    """The fingertips' curvature: 0 a straight line, 1 a relaxed hand."""
    thumb: tuple[float, float] = (-1.85, -1.25)
    """The thumb's centre relative to the middle fingertip, in pitches (x to the right, y up)."""
    tilt: float = 0.0
    """The hand's turn, radians, clockwise on the screen (the left hand's anticlockwise): minus
    hands_rotate."""

    @property
    def rotate(self) -> float:
        """The hand's rotation in degrees, anticlockwise for the right hand (hands_rotate)."""
        return -math.degrees(self.tilt)

    def tips(self) -> list[tuple[float, float]]:
        """The fields' centres, thumb to little, in the hand's untilted frame (pitches, y up); the
        thumb at least HAND_THUMB_INDEX from the index finger (pushed away from it)."""
        def arc_y(x):
            return -HAND_ARC * self.arc * x * x
        index = (-1.0, arc_y(-1.0))
        tx, ty = self.thumb
        dx, dy = tx - index[0], ty - index[1]
        d = math.hypot(dx, dy)
        if d < HAND_THUMB_INDEX:
            if d < 1e-9:
                dx, dy, d = -1.0, -1.0, math.sqrt(2)
            tx, ty = index[0] + dx / d * HAND_THUMB_INDEX, index[1] + dy / d * HAND_THUMB_INDEX
        return [(tx, ty), index, (0.0, 0.0), (1.0, arc_y(1.0)), (HAND_LITTLE_X, arc_y(HAND_LITTLE_X))]

    def fields(self) -> list[tuple[float, float, float, float, float]]:
        """The right hand's fields, thumb to little: (x, y, rx, ry, angle) in pitches on the screen
        (y down, the middle fingertip at 0, 0; angle clockwise, the tilt included)."""
        result = []
        c, s = math.cos(self.tilt), math.sin(self.tilt)
        for finger, (x, y) in zip(FINGERS, self.tips()):
            rx, ry = HAND_FIELDS[finger]
            a = math.atan2(x - HAND_PALM[0], y - HAND_PALM[1])
            vx, vy = x, -y
            result.append((vx * c - vy * s, vx * s + vy * c, rx, ry, a + self.tilt))
        return result


def thumb_offset(thumb: float) -> tuple[float, float]:
    """hands_thumb (1: a relaxed hand) as the thumb's offset from the middle fingertip."""
    return (-1.0 - 0.85 * thumb, -1.25 * thumb)


def hand_geometry(settings, aspect: float = 1.0, surface_mm: float | None = None) -> HandGeometry:
    """The settings' hand, its pitch a part of the surface's shorter side: hands_calibration (mm;
    the surface ``surface_mm`` high, DEFAULT_SURFACE_MM if None) if set, else hands_size,
    hands_rotate, hands_arc, hands_thumb."""
    if settings.hands_calibration is not None:
        g = calibration_geometry(settings.hands_calibration, settings.hands_arc)
        height = surface_mm if surface_mm and surface_mm > 0 else DEFAULT_SURFACE_MM
        return HandGeometry(g.pitch / (height * min(aspect, 1.0)), g.arc, g.thumb, g.tilt)
    return HandGeometry(settings.hands_size, settings.hands_arc, thumb_offset(settings.hands_thumb),
                        -math.radians(settings.hands_rotate))


def calibration_geometry(points, arc: float = 1.0) -> HandGeometry:
    """The hand of three touches (lx, ly, mx, my, tx, ty: the little finger, the middle finger and
    the thumb of one hand, y down, any unit: the pitch comes in it); a left hand (the thumb
    right of the line from the little finger through the middle) is mirrored. The turn of L - M
    against the default is the hand's rotation (tilt: clockwise on the screen)."""
    lx, ly, mx, my, tx, ty = (float(v) for v in points)
    if _cross(lx - mx, ly - my, tx - mx, ty - my) < 0:
        lx, mx, tx = -lx, -mx, -tx
    # In the hand's frame y is up
    dx, dy = lx - mx, -(ly - my)
    ref = (HAND_LITTLE_X, -HAND_ARC * arc * HAND_LITTLE_X * HAND_LITTLE_X)
    pitch = math.hypot(dx, dy) / math.hypot(*ref)
    turn = math.atan2(dy, dx) - math.atan2(ref[1], ref[0])  # anticlockwise in the y-up frame
    turn = math.atan2(math.sin(turn), math.cos(turn))
    c, s = math.cos(-turn), math.sin(-turn)
    ux, uy = (tx - mx) / pitch, -(ty - my) / pitch
    return HandGeometry(pitch, arc, (ux * c - uy * s, ux * s + uy * c), -turn)


def calibration_touches(geometry: HandGeometry) -> tuple[float, ...]:
    """The three touches (little, middle, thumb; as calibration_geometry takes them) of a right
    hand with its middle fingertip at 0, 0, in the geometry's pitch unit: the inverse of
    calibration_geometry."""
    fields = geometry.fields()
    little, thumb = fields[4], fields[0]
    p = geometry.pitch
    return (little[0] * p, little[1] * p, 0.0, 0.0, thumb[0] * p, thumb[1] * p)


def _cross(ax: float, ay: float, bx: float, by: float) -> float:
    """The cross product on the screen (y down): positive when b is clockwise from a, as a right
    hand's thumb from its little finger seen from the middle finger."""
    return ax * by - ay * bx


def assign_calibration(points, hand: str = "auto") -> tuple[str, tuple[float, ...], tuple[int, int, int]]:
    """Three touch points (x, y; y down, mm) of one hand: which is which, and which hand. The
    middle finger is the corner with the widest angle (about 125 degrees, whatever the turn); of
    the two others, with ``hand`` "auto" the reading turned further inwards (each is a right hand
    or, the two swapped, a left one: a hand turned outwards by more than about 7 degrees reads as
    the other hand), with "right" / "left" the one on that hand's thumb side (the thumb clockwise
    from a right hand's little finger seen from the middle finger; whatever the turn). Returns
    the hand, (lx, ly, mx, my, tx, ty) as a right hand's (a left hand mirrored; the middle finger
    at 0, 0) and the indices of the little finger, the middle finger and the thumb in
    ``points``."""
    pts = [(float(x), float(y)) for x, y in points]
    if len(pts) != 3:
        raise ValueError("three touches")

    def corner(i):
        a, b, c = pts[i], pts[(i + 1) % 3], pts[(i + 2) % 3]
        ux, uy, vx, vy = b[0] - a[0], b[1] - a[1], c[0] - a[0], c[1] - a[1]
        nu, nv = math.hypot(ux, uy), math.hypot(vx, vy)
        if nu < 1e-9 or nv < 1e-9:
            return 0.0
        return math.acos(max(-1.0, min(1.0, (ux * vx + uy * vy) / (nu * nv))))
    m = max(range(3), key=corner)
    mx, my = pts[m]
    i, j = (k for k in range(3) if k != m)
    if hand == "auto":
        # Either point may be the thumb (a right hand, or a left hand with the two swapped; the
        # readings' turns lie symmetric about -7 degrees): the reading turned further inwards
        def turn(little, thumb):
            side = "right" if _cross(pts[little][0] - mx, pts[little][1] - my, pts[thumb][0] - mx,
                                     pts[thumb][1] - my) > 0 else "left"
            sign = -1.0 if side == "left" else 1.0
            values = (sign * (pts[little][0] - mx), pts[little][1] - my, 0.0, 0.0, sign * (pts[thumb][0] - mx),
                      pts[thumb][1] - my)
            return calibration_geometry(values).rotate, side
        little, thumb = (i, j) if turn(i, j)[0] >= turn(j, i)[0] else (j, i)
        hand = turn(little, thumb)[1]
    else:
        # A right hand: the thumb clockwise from the little finger (seen from the middle finger)
        right_order = _cross(pts[i][0] - mx, pts[i][1] - my, pts[j][0] - mx, pts[j][1] - my) > 0
        little, thumb = (i, j) if (hand == "right") == right_order else (j, i)
    sign = -1.0 if hand == "left" else 1.0
    (lx, ly), (tx, ty) = pts[little], pts[thumb]
    return hand, (sign * (lx - mx), ly - my, 0.0, 0.0, sign * (tx - mx), ty - my), (little, m, thumb)


def row_offset_degrees(scale, value) -> int:
    """hands_row_offset in scale degrees: "octave" the degrees of the scale's period (7 in major,
    5 in a pentatonic, 17 in 17-TET), "fifth" / "fourth" the degree count nearest 7 / 5
    semitones, or a number of degrees."""
    if value == "octave":
        return scale.degrees
    if value in ("fifth", "fourth"):
        target = 7.0 if value == "fifth" else 5.0
        return min(range(1, scale.degrees + 1), key=lambda d: (abs(scale.offset(d) - target), d))
    return int(value)


def hands_degrees(assign: str, degrees: int) -> list[list[int]]:
    """The scale degrees of one row (relative to its first), [left, right], each thumb to little.
    consecutive: left little .. thumb 0..4, right thumb .. little 5..9; mirror: as two piano
    five-finger positions, left little .. thumb 0..4, right thumb .. little a period up;
    mirror-symmetric: each hand from the thumb outwards 0..4, the left a period lower than the
    right (degrees: per period)."""
    if assign == "consecutive":
        return [[4, 3, 2, 1, 0], [5, 6, 7, 8, 9]]
    if assign == "mirror":
        return [[4, 3, 2, 1, 0], [degrees + k for k in range(5)]]
    return [[k for k in range(5)], [degrees + k for k in range(5)]]


def _extent(rx: float, ry: float, a: float, margin: float = 0.0) -> tuple[float, float]:
    """A rotated ellipse's half extents on the screen (x, y), enlarged by margin."""
    c, s = math.cos(a), math.sin(a)
    return (math.hypot((rx + margin) * c, (ry + margin) * s), math.hypot((rx + margin) * s, (ry + margin) * c))


def hand_row(right: list[tuple], gap: float) -> list[tuple]:
    """A row of the two hands (left, then right; each thumb to little; pitches, around x = 0): the
    right hand's fields moved so that its innermost field is ``gap`` / 2 right of the middle, the
    left its mirror image."""
    inner = min(x - _extent(rx, ry, a)[0] for x, y, rx, ry, a in right)
    shift = gap / 2 - inner
    return [(-x - shift, y, rx, ry, -a) for x, y, rx, ry, a in right] + \
           [(x + shift, y, rx, ry, a) for x, y, rx, ry, a in right]


def _columns(fields: list[tuple], margin: float, width: float = 0.02) -> dict[int, list[float]]:
    """The fields' vertical extents (top, bottom; y down) per column of ``width`` over x, each
    field enlarged by margin."""
    bins: dict[int, list[float]] = {}
    for x, y, rx, ry, a in fields:
        c, s = math.cos(a), math.sin(a)
        for k in range(180):
            t = 2 * math.pi * k / 180
            lx, ly = (rx + margin) * math.cos(t), (ry + margin) * math.sin(t)
            px, py = x + c * lx - s * ly, y + s * lx + c * ly
            b = bins.setdefault(math.floor(px / width), [math.inf, -math.inf])
            b[0] = min(b[0], py)
            b[1] = max(b[1], py)
    return bins


def _row_step(lower: list[tuple], upper: list[tuple], margin: float) -> float:
    """The least distance (pitches) the ``upper`` row goes up from ``lower`` (both at y 0) so that
    no field of one comes within 2 margin of one of the other: the largest overlap of their
    vertical extents over x (and the neighbouring columns: the sampling)."""
    low, up = _columns(lower, margin), _columns(upper, margin)
    need = 0.0
    for key, (top, _) in low.items():
        for k in (key - 1, key, key + 1):
            if k in up:
                need = max(need, up[k][1] - top)
    return need


def hands_layout(geometry: HandGeometry, rows: int, spread: float,
                 fan: float) -> tuple[list[list[tuple]], list[float]]:
    """The rows' fields in pitches (row 0 at the bottom, y down, row 0's middle fingertips at y
    0) and each row's y offset: rows stacked by _row_step, row r's hands spread + fan (rows - 1
    - r) apart."""
    right = geometry.fields()
    rows_fields = [hand_row(right, spread + fan * (rows - 1 - r)) for r in range(rows)]
    offsets = [0.0]
    for r in range(1, rows):
        offsets.append(offsets[-1] - _row_step(rows_fields[r - 1], rows_fields[r], HANDS_ROW_GAP / 2))
    return rows_fields, offsets


def _bounds(rows_fields, offsets) -> tuple[float, float, float, float]:
    """min x, max x, min y, max y of all fields with the outline (pitches)."""
    xs, ys = [], []
    for fields, dy in zip(rows_fields, offsets):
        for x, y, rx, ry, a in fields:
            hx, hy = _extent(rx, ry, a, HANDS_OUTLINE)
            xs += [x - hx, x + hx]
            ys += [y + dy - hy, y + dy + hy]
    return min(xs), max(xs), min(ys), max(ys)


def hands_surface(settings, aspect: float, surface_mm: float | None = None) -> PadSurface:
    """hands_rows rows of a left and a right hand cluster (module "The hands"): row 0 at the
    bottom; pads in the order row, hand (left, right), finger (thumb .. little): the index is
    row * 10 + hand * 5 + finger (piano fingering minus 1). ``surface_mm``: the surface's height
    in mm (for a calibration)."""
    from .scaler import STEPS, Scaler
    from .tunings import find_scale, retuning, twelve_tone
    scale = find_scale(settings.scale, settings)
    scaler = Scaler(scale, settings.tonic, settings.octave, 0.0, STEPS, STEPS)
    tuning = retuning(settings, settings.tonic) if twelve_tone(scale) else None
    requested = settings.hands_rows
    offset = row_offset_degrees(scale, settings.hands_row_offset)
    per_row = hands_degrees(settings.hands_assign, scale.degrees)
    geometry = hand_geometry(settings, aspect, surface_mm)
    calibrated = settings.hands_calibration is not None
    short = min(aspect, 1.0)
    edge = HANDS_EDGE * short

    def fit(rows):
        rows_fields, offsets = hands_layout(geometry, rows, settings.hands_spread, settings.hands_row_fan)
        bounds = _bounds(rows_fields, offsets)
        most = min((aspect - 2 * edge) / (bounds[1] - bounds[0]), (1.0 - 2 * edge) / (bounds[3] - bounds[2]))
        return rows_fields, offsets, bounds, most
    rows = requested
    rows_fields, offsets, bounds, most = fit(rows)
    want = geometry.pitch * short
    if calibrated:
        # A calibrated hand keeps its size: as many rows as fit (one shrunk if even it doesn't)
        while rows > 1 and most < want * (1 - 1e-9):
            rows -= 1
            rows_fields, offsets, bounds, most = fit(rows)
    pitch = min(want, most)
    ox = aspect / 2 - pitch * (bounds[1] + bounds[0]) / 2
    oy = 0.5 - pitch * (bounds[3] + bounds[2]) / 2
    pads: list[Pad] = []
    groups: list[dict] = []
    for r in range(rows):
        for h in range(2):
            indices = []
            for f in range(5):
                x, y, rx, ry, a = rows_fields[r][5 * h + f]
                degree = per_row[h][f] + r * offset
                nominal = scaler.note(0, degree)
                value = tuning.pitch(nominal) if tuning is not None else nominal
                note = round(value)
                detune = round((value - note) * 10000)
                if not 0 <= note <= 127:
                    note, detune = None, 0
                index = degree % scale.degrees
                role = "silent" if note is None else ("tonic" if index == 0 else "scale")
                label = note_name(nominal) if note is not None else ""
                indices.append(len(pads))
                pads.append(Pad(len(pads), note, ox + pitch * x, oy + pitch * (y + offsets[r]), pitch * rx,
                                pitch * ry, a, SHAPE_ELLIPSE, 0.0, KIND_FINGER, label, role, True, False, detune,
                                index, len(groups), cents=(value - nominal) * 100 if note is not None else 0.0))
            groups.append({"row": r, "hand": HAND_NAMES[h], "fields": indices,
                           "points": [(pads[i].cx, pads[i].cy) for i in indices],
                           "margin": pitch * HANDS_OUTLINE, "band": pitch * 0.5})
    surface = PadSurface("hands", aspect, pads, None, settings.hands_hit_scale, 0.0,
                         timbre_margin(settings.pad_timbre_margin, aspect), groups)
    surface.fit = {"rows": rows, "requested": requested, "calibrated": calibrated,
                   "shrunk": pitch < want * (1 - 1e-9), "pitch": pitch, "rotate": geometry.rotate}
    return surface

# ---- The thunder layout -------------------------------------------------------------------
#
# After the Buchla Thunder overlay for the Sensel Morph (itself after Don Buchla's Thunder MIDI
# controller); README "Thunder layout". The geometry was measured from the overlay's "Default Note
# Numbers" picture (586 x 340 px for the panel): THUNDER_LEFT holds the left half and the centre
# column in those pixels (x from the panel's centre line, y from its top); the right half is the
# mirror image. The panel keeps its aspect ratio: it is letterboxed into the surface.
#
# Rows from the top: nine function buttons (the wide centre one is the programmer's bar), the
# keys 1..9 (5 is the centre column's pentagon S), the long slanted feathers C..G and I (left)
# and L..P and K (right), the centre column's hexagon H and diamond J, and the two large
# hexagons A and B (XYZ controllers). A feather's slide runs from its hatched (lower) end, CC74
# 0 there, to its far end, 127; across it the bend (thunder_feather_bend, off by default).


THUNDER_PANEL = (586.0, 340.0)
"""The panel's width and height in the reference's pixels."""
THUNDER_MARGIN = 0.98
"""The panel's part of the surface's limiting side (a thin border)."""
_S3 = math.sqrt(3) / 2

# label: (kind, the corners (dx, y) in reference pixels, the slide's direction (dx, dy) or None)
THUNDER_LEFT = {
    "back": (KIND_FUNCTION, ((46 - 331.6, 5.5), (107 - 331.6, 5.5), (99 - 331.6, 22.5), (46 - 331.6, 22.5)), None),
    "forward": (KIND_FUNCTION, ((115 - 331.6, 5.5), (162 - 331.6, 5.5), (154 - 331.6, 22.5),
                                (107 - 331.6, 22.5)), None),
    "punch": (KIND_FUNCTION, ((171 - 331.6, 5.5), (218 - 331.6, 5.5), (210 - 331.6, 22.5),
                              (163 - 331.6, 22.5)), None),
    "wave": (KIND_FUNCTION, ((226 - 331.6, 5.5), (274 - 331.6, 5.5), (266 - 331.6, 22.5),
                             (218 - 331.6, 22.5)), None),
    "bar": (KIND_FUNCTION, ((-44.5, 5.0), (44.5, 5.0), (54.5, 22.5), (-54.5, 22.5)), None),
    "1": (KIND_KEY, ((102.5 - 331.6, 33), (146.5 - 331.6, 33), (125 - 331.6, 73), (81 - 331.6, 73)), None),
    "2": (KIND_KEY, ((157.5 - 331.6, 33), (201.5 - 331.6, 33), (180 - 331.6, 73), (136 - 331.6, 73)), None),
    "3": (KIND_KEY, ((213.5 - 331.6, 33), (257.5 - 331.6, 33), (236 - 331.6, 73), (192 - 331.6, 73)), None),
    "4": (KIND_KEY, ((268.5 - 331.6, 33), (312.5 - 331.6, 33), (291 - 331.6, 73), (247 - 331.6, 73)), None),
    "S": (KIND_KEY, ((-9.1, 33), (9.1, 33), (31.4, 74), (8.4, 116), (-8.4, 116), (-31.4, 74)), None),
    "C": (KIND_FEATHER, ((75 - 331.6, 81), (118 - 331.6, 81), (48 - 331.6, 202), (47 - 331.6, 128)), (70, -121)),
    "D": (KIND_FEATHER, ((129 - 331.6, 81), (173 - 331.6, 81), (95.5 - 331.6, 221), (51 - 331.6, 221)),
          (77.5, -140)),
    "E": (KIND_FEATHER, ((185 - 331.6, 81), (228 - 331.6, 81), (165 - 331.6, 196.5), (121 - 331.6, 196.5)),
          (63, -115.5)),
    "F": (KIND_FEATHER, ((241 - 331.6, 81), (284 - 331.6, 81), (221 - 331.6, 197), (177 - 331.6, 197)),
          (63, -116)),
    "G": (KIND_FEATHER, ((294 - 331.6, 85), (318 - 331.6, 123), (249 - 331.6, 241), (226 - 331.6, 204)),
          (68, -119)),
    "I": (KIND_FEATHER, ((296 - 331.6, 178), (318 - 331.6, 214), (263 - 331.6, 314), (219 - 331.6, 314)),
          (77, -136)),
    "H": (KIND_KEY, ((-4.6, 124), (4.6, 124), (30.5, 168), (4.6, 212), (-4.6, 212), (-30.5, 168)), None),
    "J": (KIND_KEY, ((-4.6, 220), (4.6, 220), (28.4, 263), (0.0, 311), (-28.4, 263)), None),
    "A": (KIND_HEX, tuple((165.2 - 331.6 + 59 * math.cos(k * math.pi / 3), 263.7 - 59 * math.sin(k * math.pi / 3))
                          for k in range(6)), None),
}
# The right half: label, its left counterpart (the centre column has none)
THUNDER_RIGHT = (("play", "wave"), ("stop", "punch"), ("record", "forward"), ("loop", "back"),
                 ("6", "4"), ("7", "3"), ("8", "2"), ("9", "1"), ("L", "G"), ("M", "F"), ("N", "E"), ("O", "D"),
                 ("P", "C"), ("K", "I"), ("B", "A"))
THUNDER_ORDER = ("back", "forward", "punch", "wave", "bar", "play", "stop", "record", "loop",
                 "1", "2", "3", "4", "S", "6", "7", "8", "9",
                 "C", "D", "E", "F", "G", "L", "M", "N", "O", "P", "I", "K", "H", "J", "A", "B")
"""The pads' order (their indices; cell=I,0 of the scripted touches)."""
THUNDER_FUNCTIONS = ("back", "forward", "punch", "wave", "play", "stop", "record", "loop")
"""The function buttons (thunder_button_cc in this order); the bar between wave and play."""
THUNDER_GLYPHS = {"back": "\u2190", "forward": "\u2192", "punch": "\u2198", "wave": "\u223f", "bar": "",
                  "play": "\u25b6", "stop": "\u25a0", "record": "\u25cf", "loop": "\u21c4"}
THUNDER_NOTES = {"1": 67, "2": 69, "3": 71, "4": 72, "S": 43, "6": 84, "7": 83, "8": 81, "9": 79,
                 "C": 48, "D": 50, "E": 52, "F": 53, "G": 55, "I": 57, "L": 67, "M": 65, "N": 64, "O": 62, "P": 60,
                 "K": 69, "H": 40, "J": 36}
"""The overlay's default note numbers (preset 1)."""
THUNDER_ANCHOR = 60
"""The default notes are C major degrees around C (60, the feather P): a preset with another
scale keeps each key's degree from P in its scale, from its tonic in that octave."""
THUNDER_PRESET_KEYS = {"1": 1, "2": 2, "3": 3, "4": 4, "S": 5, "6": 6, "7": 7, "8": 8, "9": 9}
THUNDER_CC_KEYS = ("1", "2", "3", "4", "6", "7", "8", "9", "S", "H", "J")
"""The CC preset's buttons (CC THUNDER_CC_KEY_BASE upwards in this order)."""
THUNDER_CC_KEY_BASE = 52
THUNDER_CC_FEATHERS = ("C", "D", "E", "F", "G", "I", "K", "L", "M", "N", "O", "P")
"""The CC preset's sliders (CC THUNDER_CC_FEATHER_BASE upwards in this order)."""
THUNDER_CC_FEATHER_BASE = 102
THUNDER_PRESETS = ("scale=major tonic=C mode=mpe", "scale=major-pentatonic tonic=C mode=mpe",
                   "scale=dorian tonic=D mode=mpe", "scale=whole-tone tonic=C mode=mpe", "mode=cc",
                   "scale=major tonic=C mode=channel", "scale=major-pentatonic tonic=C mode=channel",
                   "scale=dorian tonic=D mode=channel", "scale=whole-tone tonic=C mode=channel")
"""The nine presets' defaults (Settings.thunder_presets; parse_thunder_preset)."""
THUNDER_MODES = ("mpe", "channel", "cc")


class ThunderError(ValueError):
    pass


@dataclass(frozen=True)
class ThunderPreset:
    scale: str = "major"
    tonic: int = 0
    """Semitones above C."""
    mode: str = "mpe"
    """"mpe" / "channel": the MIDI mode it sets when selected; "cc": the keys send controllers."""
    transpose: int = 0


def parse_thunder_preset(text: str) -> ThunderPreset:
    """A preset: words "scale=NAME" (a scale, "-" for spaces: major-pentatonic), "tonic=NOTE",
    "mode=mpe|channel|cc", "transpose=N" (semitones); missing ones: major, C, mpe, 0."""
    from .scaler import NOTE_NAMES, SCALES
    values = {"scale": "major", "tonic": "C", "mode": "mpe", "transpose": "0"}
    for word in str(text).split():
        key, sep, value = word.partition("=")
        if not sep or key not in values:
            raise ThunderError(f"thunder preset {text!r}: words scale=, tonic=, mode=, transpose=")
        values[key] = value
    scale = values["scale"].replace("-", " ").replace("_", " ")
    if scale not in SCALES:
        raise ThunderError(f"thunder preset {text!r}: unknown scale {scale!r}")
    name = values["tonic"][:1].upper() + values["tonic"][1:]
    name = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}.get(name, name)
    if name not in NOTE_NAMES:
        raise ThunderError(f"thunder preset {text!r}: tonic a note name (C, F#, Bb)")
    if values["mode"] not in THUNDER_MODES:
        raise ThunderError(f"thunder preset {text!r}: mode {', '.join(THUNDER_MODES)}")
    try:
        transpose = int(values["transpose"])
    except ValueError:
        raise ThunderError(f"thunder preset {text!r}: transpose in semitones") from None
    if not -48 <= transpose <= 48:
        raise ThunderError(f"thunder preset {text!r}: transpose -48..48")
    return ThunderPreset(scale, NOTE_NAMES.index(name), values["mode"], transpose)


def thunder_preset_title(text: str) -> str:
    """A preset for people: "C major", "D dorian, channel", "CC"."""
    from .scaler import NOTE_NAMES
    p = parse_thunder_preset(text)
    if p.mode == "cc":
        return "CC"
    title = f"{NOTE_NAMES[p.tonic]} {p.scale}"
    if p.transpose:
        title += f" {p.transpose:+d}"
    return title + (", channel" if p.mode == "channel" else "")


def thunder_notes(preset: ThunderPreset) -> dict[str, int | None]:
    """The keys' notes of a preset (None: beyond 0..127): each key's degree in C major from the
    feather P (60) in the preset's scale from its tonic (60 + tonic), transposed."""
    from .scaler import SCALES
    major = SCALES["major"]
    scale = SCALES[preset.scale]
    result = {}
    for label, note in THUNDER_NOTES.items():
        degree = major.degree_of(note - THUNDER_ANCHOR)
        octave = math.floor((note - THUNDER_ANCHOR) / 12)
        d = degree + 7 * octave  # the degree from P
        value = THUNDER_ANCHOR + preset.tonic + scale.offset(d) + preset.transpose
        n = round(value)
        result[label] = n if 0 <= n <= 127 and abs(value - n) < 1e-9 else None
    return result


def thunder_geometry() -> dict[str, tuple[str, tuple[tuple[float, float], ...], tuple[float, float] | None]]:
    """Every pad's kind, corners and slide direction in reference pixels (dx from the centre line,
    y from the top), the right half mirrored."""
    shapes = dict(THUNDER_LEFT)
    for label, left in THUNDER_RIGHT:
        kind, corners, direction = THUNDER_LEFT[left]
        shapes[label] = (kind, tuple((-x, y) for x, y in reversed(corners)),
                         None if direction is None else (-direction[0], direction[1]))
    return shapes


def thunder_panel(aspect: float) -> tuple[float, float, float]:
    """The panel letterboxed into the surface: (x, y of its top left, surface units per reference
    pixel)."""
    w, h = THUNDER_PANEL
    unit = min(aspect / w, 1.0 / h) * THUNDER_MARGIN
    return aspect / 2 - unit * w / 2, 0.5 - unit * h / 2, unit


def thunder_cc_channel(settings) -> int | None:
    """The thunder's controllers' channel: thunder_cc_channel, else the MPE master (mode mpe) or
    the channel (mode channel); None: none sent."""
    if settings.thunder_cc_channel is not None:
        return settings.thunder_cc_channel
    return settings.master if settings.mode == "mpe" else settings.channel


def thunder_surface(settings, aspect: float) -> PadSurface:
    """The thunder layout (module "The thunder layout") in the settings' preset."""
    preset = parse_thunder_preset(settings.thunder_preset_texts[settings.thunder_preset - 1])
    notes = thunder_notes(preset)
    ox, oy, unit = thunder_panel(aspect)
    mid = aspect / 2
    channel = thunder_cc_channel(settings)
    hex_cc = settings.thunder_hex_cc
    shapes = thunder_geometry()
    pads: list[Pad] = []
    for label in THUNDER_ORDER:
        kind, corners, direction = shapes[label]
        pts = [(mid + x * unit, oy + y * unit) for x, y in corners]
        cx = sum(x for x, _ in pts) / len(pts)
        cy = sum(y for _, y in pts) / len(pts)
        local = tuple((x - cx, y - cy) for x, y in pts)
        rx = max(abs(x) for x, _ in local)
        ry = max(abs(y) for _, y in local)
        axis = None
        if direction is not None:
            length = math.hypot(*direction)
            ax, ay = direction[0] / length, direction[1] / length
            side = [ax * y - ay * x for x, y in local]
            # The ends where the centre line leaves the polygon (beyond them: clamped)
            lo = -1.0 / polygon_distance(local, -ax, -ay, 0.0)
            hi = 1.0 / polygon_distance(local, ax, ay, 0.0)
            axis = (ax, ay, lo, hi, (max(side) - min(side)) / 2)
        note = None
        action = ACTION_NOTE
        ccs: tuple = ()
        role = "scale"
        name = label
        if kind == KIND_FUNCTION:
            if label == "bar":
                action, role = ACTION_MODIFIER, "function"
            else:
                action, role = ACTION_BUTTON, "function"
                ccs = (settings.thunder_button_cc[THUNDER_FUNCTIONS.index(label)],)
            name = THUNDER_GLYPHS[label]
        elif kind == KIND_HEX:
            k = 0 if label == "A" else 3
            action, role, ccs = ACTION_XYZ, "xyz", tuple(hex_cc[k:k + 3])
        elif preset.mode == "cc":
            role = "cc"
            if kind == KIND_FEATHER:
                action, ccs = ACTION_SLIDER, (THUNDER_CC_FEATHER_BASE + THUNDER_CC_FEATHERS.index(label),)
            else:
                action, ccs = ACTION_BUTTON, (THUNDER_CC_KEY_BASE + THUNDER_CC_KEYS.index(label),)
        else:
            note = notes[label]
            if note is None:
                role = "silent"
            elif (note - THUNDER_ANCHOR - preset.tonic - preset.transpose) % 12 == 0:
                role = "tonic"
        pads.append(Pad(len(pads), note, cx, cy, rx, ry, 0.0, SHAPE_POLYGON, 0.0, kind, name, role,
                        vertices=local, action=action, ccs=ccs, cc_channel=channel if ccs else None,
                        preset=THUNDER_PRESET_KEYS.get(label, 0), axis=axis))
    surface = PadSurface("thunder", aspect, pads, None, settings.thunder_hit_scale, 0.0,
                         timbre_margin(settings.pad_timbre_margin, aspect))
    w, h = THUNDER_PANEL
    surface.panel = (ox, oy, w * unit, h * unit)
    surface.fit = {"preset": settings.thunder_preset, "mode": preset.mode, "scale": preset.scale,
                   "tonic": preset.tonic, "transpose": preset.transpose}
    return surface


def build_surface(settings, aspect: float, surface_mm: float | None = None) -> PadSurface | None:
    """The pads of the settings' surface (None for the keygrid); ``surface_mm``: the surface's
    height in mm (the hands' calibration)."""
    if settings.surface == "drums":
        surface = drum_surface(settings, aspect)
    elif settings.surface == "handpan":
        surface = handpan_surface(settings, aspect)
    elif settings.surface == "hands":
        return hands_surface(settings, aspect, surface_mm)  # retuned with its scale (a 12-tone one)
    elif settings.surface == "thunder":
        surface = thunder_surface(settings, aspect)
    else:
        return None
    return retune_pads(surface, settings, tuning_tonic(settings, surface))


def tuning_tonic(settings, surface: "PadSurface | None") -> float:
    """The surface's tonic for the tuning's root (semitones above C): the handpan's ding, the
    thunder preset's tonic, else ``tonic``."""
    if surface is not None and surface.kind == "handpan":
        ding = next((p.note for p in surface.pads if p.kind == KIND_DING and p.note is not None), None)
        if ding is not None:
            return float(ding % 12)
    if surface is not None and surface.kind == "thunder":
        return float(surface.fit["tonic"])
    return settings.tonic


def retune_pads(surface: PadSurface, settings, tonic: float) -> PadSurface:
    """The tuning (tunings.py) on fixed notes (the drums, the handpan, the thunder): each note
    pad keeps its MIDI note and starts with the bend to its tuned pitch (``detune``); an offset
    beyond a semitone (a far root, the concert pitch) moves the note by its whole semitones, the
    rest stays the detune (at most a semitone either way: model.c's range)."""
    from .tunings import retuning
    tuning = retuning(settings, tonic)
    if tuning is None:
        return surface
    for p in surface.pads:
        if p.action != ACTION_NOTE or p.note is None:
            continue
        offset = tuning.offset(p.note)
        note = p.note
        rest = offset
        if abs(offset) > 1 + 1e-9:
            whole = round(offset)
            note, rest = note + whole, offset - whole
        p.cents = offset * 100
        if 0 <= note <= 127:
            p.note, p.detune = note, round(rest * 10000)
        else:
            p.note, p.detune, p.role = None, 0, "silent"
    return surface


def scale_names() -> list[str]:
    return list(HANDPAN_SCALES)
