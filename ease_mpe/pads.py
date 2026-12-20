# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The pad surfaces: drums (a grid of pads) and the handpan (a ding and a ring of tone fields),
their layout, hit test and the expression from the strike position (doc/ARCHITECTURE.md "Pads").
Qt-free; the C model (native/src/model.c) runs the same hit test and expression on the table
native.py builds from these pads (tests/test_native.py keeps them byte-identical).

**Coordinates.** Touches come normalised to the surface (x 0..1 from the left, y 0..1 from the
top). The pads live in *surface units*: x 0..aspect, y 0..1 (aspect = width / height in
pixels), so a circle is a circle on the screen. A pad has a centre (cx, cy), half axes (rx, ry)
in its own frame, a rotation ``angle`` (radians, clockwise on the screen) and a shape: a
rectangle, an ellipse, or a rounded rectangle (``corner`` radius). A point's pad-local position:

    dx, dy = px - cx, py - cy
    lx = cos(angle) dx + sin(angle) dy          ly = -sin(angle) dx + cos(angle) dy

(ly downwards, as on the screen). The hit test takes the first pad (in list order) that contains
the point; the handpan's shoulder is a last pad, the whole pan, so the fields win over it.

**Expression** (per touch, the landing pad's frame, also after the finger left it):

- the distance d = sqrt((lx / rx)^2 + (ly / ry)^2): 0 at the centre, 1 on the edge of an
  ellipse (and of a rectangle's inscribed ellipse; a rectangle's corners go beyond 1);
- c = min(1, d) ** pad_curve; CC74 = round(timbre_centre + (timbre_edge - timbre_centre) c),
  on the landing and on every move;
- the velocity, with pad_velocity "distance": round(velocity_centre + (velocity_edge -
  velocity_centre) c) at the landing (1..127); else the fixed (or pressure / size) velocity;
- the angle a = atan2(-ly / ry, lx / rx) in [0, 2 pi) (0 at the right, counter-clockwise), as
  round(a / 2 pi * 127) on ``pad_angle_cc`` if set;
- pitch bend (``pad_bend``, off by default) from the move since the touch-down, in pad radii,
  clamped to [-1, 1], times ``pad_bend_range`` semitones: "radial" d - d0, "vertical"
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

BEND_MODES = {"off": 0, "radial": 1, "vertical": 2, "horizontal": 3}
# The pan's radius as a part of the surface's smaller side's half
PAN_MARGIN = 0.97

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

    def surface_point(self, lx: float, ly: float) -> tuple[float, float]:
        """The inverse of local: a pad-local point in surface units."""
        c = math.cos(self.angle)
        s = math.sin(self.angle)
        return self.cx + c * lx - s * ly, self.cy + s * lx + c * ly

    def info(self) -> dict:
        return {"index": self.index, "note": self.note, "cx": self.cx, "cy": self.cy, "rx": self.rx, "ry": self.ry,
                "angle": self.angle, "shape": SHAPE_NAMES[self.shape], "corner": self.corner, "kind": self.kind,
                "label": self.label, "name": (self.label if self.kind in (KIND_DING, KIND_TONE, KIND_BOTTOM) else
                                              note_name(self.note)) if self.note is not None else "",
                "role": self.role, "drawn": self.drawn}


@dataclass
class PadSurface:
    kind: str
    """"drums" or "handpan"."""
    aspect: float
    pads: list[Pad] = field(default_factory=list)
    pan: tuple[float, float, float] | None = None
    """The handpan's disc (cx, cy, radius) in surface units."""

    def hit(self, x: float, y: float) -> tuple[Pad, float, float] | None:
        """The pad under a normalised position and the position in its frame (model.c pad_hit)."""
        px = x * self.aspect
        for pad in self.pads:
            lx, ly = pad.local(px, y)
            if pad.contains(lx, ly):
                return pad, lx, ly
        return None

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


def _shaped(d: float, curve: float) -> float:
    return min(1.0, d) ** curve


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


def bend_semitones(settings, pad: Pad, lx0: float, ly0: float, d0: float, lx: float, ly: float, d: float) -> float:
    mode = BEND_MODES[settings.pad_bend]
    if mode == 0:
        return 0.0
    if mode == 1:
        delta = d - d0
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
    return PadSurface("drums", aspect, pads)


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
    radius = 0.5 * min(aspect, 1.0) * PAN_MARGIN
    cx, cy = aspect / 2, 0.5
    side = aspect / 2 - radius
    sides = bool(bottom) and side >= 0.12
    inner = bool(bottom) and not sides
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

    add(ding, cx, cy, 0.25 * radius, 0.25 * radius, 0.0, KIND_DING)
    n = len(ring)
    ring_r = (0.55 if inner else 0.62) * radius
    size = 0.85 if inner else 1.0
    for i, a in enumerate(zigzag(n)):
        f = (1.0 - 0.22 * i / (n - 1)) * size
        ry = 0.21 * radius * f
        rx = min(0.88 * math.pi * ring_r / n, 0.21 * radius) * f
        add(ring[i], cx + ring_r * math.sin(a), cy + ring_r * math.cos(a), rx, ry, -a, KIND_TONE)
    if sides:
        per_side = (len(bottom) + 1) // 2
        rb = min(0.42 * side, 0.45 / per_side, 0.12)
        step = 2.3 * rb
        for i, note in enumerate(bottom):
            j = i // 2
            x = side / 2 if i % 2 == 0 else aspect - side / 2
            y = 0.5 + (per_side - 1) / 2 * step - j * step
            add(note, x, y, rb, rb, 0.0, KIND_BOTTOM)
    elif inner:
        rb_r = 0.86 * radius
        rb = 0.1 * radius
        for i, a in enumerate(zigzag(len(bottom))):
            add(bottom[i], cx + rb_r * math.sin(a), cy + rb_r * math.cos(a), rb, rb, -a, KIND_BOTTOM)
    if settings.handpan_slap is not None:
        slap = settings.handpan_slap
        pads.append(Pad(len(pads), slap if 0 <= slap <= 127 else None, cx, cy, radius, radius, 0.0, SHAPE_ELLIPSE,
                        0.0, KIND_SLAP, "slap", "slap", False))
    return PadSurface("handpan", aspect, pads, (cx, cy, radius))


def build_surface(settings, aspect: float) -> PadSurface | None:
    """The pads of the settings' surface (None for the keygrid)."""
    if settings.surface == "drums":
        return drum_surface(settings, aspect)
    if settings.surface == "handpan":
        return handpan_surface(settings, aspect)
    return None


def scale_names() -> list[str]:
    return list(HANDPAN_SCALES)

