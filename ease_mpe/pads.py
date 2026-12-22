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
DRUM_SHAPE = {"square": SHAPE_RECT, "round": SHAPE_ELLIPSE, "rounded": SHAPE_ROUNDED}
SHAPE_NAMES = {SHAPE_RECT: "rect", SHAPE_ELLIPSE: "ellipse", SHAPE_ROUNDED: "rounded"}

KIND_PAD = "pad"
KIND_DING = "ding"
KIND_TONE = "tone"
KIND_BOTTOM = "bottom"
KIND_SLAP = "slap"
KIND_FINGER = "finger"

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
        the drawn edge."""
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
                "degree": self.degree, "group": self.group}


@dataclass
class PadSurface:
    kind: str
    """"drums", "handpan" or "hands"."""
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
    below the wanted one), "pitch" (surface units), "rotate" (degrees)}."""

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
        units). Empty for a background pad."""
        pad = self.pads[index]
        if pad.background:
            return []
        reach = max(1.0, self.hit_scale, self.hit_max) * 1.02
        steps = 24
        # Only the pads that can reach the rays' points take part (the same answers, faster)
        span = reach * max(pad.rx, pad.ry)
        near = PadSurface(self.kind, self.aspect, [p for p in self.pads if p.background or math.hypot(
            p.cx - pad.cx, p.cy - pad.cy) <= span + reach * max(p.rx, p.ry)], self.pan, self.hit_scale,
            self.hit_max, self.timbre_margin)

        def hits(lx, ly):
            px, py = pad.surface_point(lx, ly)
            got = near.hit(px / self.aspect, py)
            return got is not None and got[0] is pad

        points = []
        for k in range(rays):
            a = 2 * math.pi * k / rays
            ux, uy = math.cos(a) * pad.rx, math.sin(a) * pad.ry
            inside = 0.0
            outside = None
            for j in range(1, steps + 1):
                t = reach * j / steps
                if hits(ux * t, uy * t):
                    inside = t
                else:
                    outside = t
                    break
            if outside is not None:
                for _ in range(10):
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

def distance(pad: Pad, lx: float, ly: float) -> float:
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
    (surface units) on both half axes, clamped to 1 (model.c pad_expression_distance)."""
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


def angle_value(a: float) -> int:
    return max(0, min(127, round(a / (2 * math.pi) * 127)))


def bend_semitones(settings, pad: Pad, lx0: float, ly0: float, e0: float, lx: float, ly: float, e: float) -> float:
    """The bend in semitones (e0 / e: the expression's distance at the strike and now)."""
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
    from .scaler import SCALES, STEPS, Scaler
    scale = SCALES[settings.scale]
    scaler = Scaler(scale, settings.tonic, settings.octave, 0.0, STEPS, STEPS)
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
                value = scaler.note(0, degree)
                note = round(value)
                detune = round((value - note) * 10000)
                if not 0 <= note <= 127:
                    note, detune = None, 0
                index = degree % scale.degrees
                role = "silent" if note is None else ("tonic" if index == 0 else "scale")
                label = note_name(value) if note is not None else ""
                indices.append(len(pads))
                pads.append(Pad(len(pads), note, ox + pitch * x, oy + pitch * (y + offsets[r]), pitch * rx,
                                pitch * ry, a, SHAPE_ELLIPSE, 0.0, KIND_FINGER, label, role, True, False, detune,
                                index, len(groups)))
            groups.append({"row": r, "hand": HAND_NAMES[h], "fields": indices,
                           "points": [(pads[i].cx, pads[i].cy) for i in indices],
                           "margin": pitch * HANDS_OUTLINE, "band": pitch * 0.5})
    surface = PadSurface("hands", aspect, pads, None, settings.hands_hit_scale, 0.0,
                         timbre_margin(settings.pad_timbre_margin, aspect), groups)
    surface.fit = {"rows": rows, "requested": requested, "calibrated": calibrated,
                   "shrunk": pitch < want * (1 - 1e-9), "pitch": pitch, "rotate": geometry.rotate}
    return surface


def build_surface(settings, aspect: float, surface_mm: float | None = None) -> PadSurface | None:
    """The pads of the settings' surface (None for the keygrid); ``surface_mm``: the surface's
    height in mm (the hands' calibration)."""
    if settings.surface == "drums":
        return drum_surface(settings, aspect)
    if settings.surface == "handpan":
        return handpan_surface(settings, aspect)
    if settings.surface == "hands":
        return hands_surface(settings, aspect, surface_mm)
    return None


def scale_names() -> list[str]:
    return list(HANDPAN_SCALES)
