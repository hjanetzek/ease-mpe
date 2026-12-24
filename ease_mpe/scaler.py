# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The scaler: from a musical position (row, key) to a float MIDI note number.

The idea is EigenD's scaler (``piw_scaler.cpp``, GPL-3; the formula is ported, not the code):

- A scale is a list of float semitone offsets from the tonic, ascending, starting at 0; its last
  entry is the period (12 for octave scales, e.g. 19.02 for Bohlen-Pierce). Major is
  ``[0, 2, 4, 5, 7, 9, 11, 12]``: 7 degrees per period. Microtonal scales come for free (17-TET:
  ``[0, 12/17, 24/17, ..., 12]``).
- A scale degree d maps to ``period * floor(d / n) + steps[d mod n]`` (n = the degrees per period);
  a fractional degree is interpolated linearly between its neighbours.
- The key axis (the columns of a grid) counts either scale degrees (in-key layout) or semitones
  (chromatic layout); the row offset is given in scale degrees or in semitones. Unlike EigenD, the
  unit is an explicit flag (EigenD adds 10000 to mark a semitone offset).
- The base note is ``12 * (octave + 1) + tonic``: octave 4 with tonic 0 is C4 = 60.
"""

import math
import re
from dataclasses import dataclass

STEPS = "steps"
SEMITONES = "semitones"
UNITS = (STEPS, SEMITONES)

# Pitches closer than this (semitones) count as equal (roles, scale membership)
TOLERANCE = 1e-3

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


class ScaleError(ValueError):
    pass


@dataclass(frozen=True)
class Scale:
    name: str
    steps: tuple[float, ...]
    """Offsets from the tonic: 0 first, ascending, the last one is the period."""

    def __post_init__(self):
        steps = tuple(float(s) for s in self.steps)
        object.__setattr__(self, "steps", steps)
        if len(steps) < 2:
            raise ScaleError(f"scale {self.name!r}: at least 0 and the period")
        if abs(steps[0]) > TOLERANCE:
            raise ScaleError(f"scale {self.name!r}: the first step must be 0")
        if any(b <= a for a, b in zip(steps, steps[1:])):
            raise ScaleError(f"scale {self.name!r}: the steps must ascend")

    @property
    def degrees(self) -> int:
        """Degrees per period."""
        return len(self.steps) - 1

    @property
    def period(self) -> float:
        return self.steps[-1]

    def offset(self, degree: float) -> float:
        """Semitones above the tonic of a (maybe negative, maybe fractional) degree."""
        n = self.degrees
        base = math.floor(degree)
        frac = degree - base
        ntave, index = divmod(base, n)
        low = self.period * ntave + self.steps[index]
        if frac == 0:
            return low
        high = self.period * ((base + 1) // n) + self.steps[(base + 1) % n]
        return low + (high - low) * frac

    def degree_of(self, semitones: float) -> int | None:
        """The degree (0 .. degrees - 1) of an offset from the tonic, None if not in the scale."""
        within = semitones % self.period
        for i, step in enumerate(self.steps):
            if abs(within - step) <= TOLERANCE:
                return i % self.degrees
        return None


def equal_temperament(name: str, divisions: int, period: float = 12.0) -> Scale:
    """All steps of an equal division of the period, e.g. 17-TET."""
    return Scale(name, tuple(period * i / divisions for i in range(divisions + 1)))


SCALES: dict[str, Scale] = {s.name: s for s in (
    Scale("major", (0, 2, 4, 5, 7, 9, 11, 12)),
    Scale("minor", (0, 2, 3, 5, 7, 8, 10, 12)),
    Scale("dorian", (0, 2, 3, 5, 7, 9, 10, 12)),
    Scale("phrygian", (0, 1, 3, 5, 7, 8, 10, 12)),
    Scale("lydian", (0, 2, 4, 6, 7, 9, 11, 12)),
    Scale("mixolydian", (0, 2, 4, 5, 7, 9, 10, 12)),
    Scale("locrian", (0, 1, 3, 5, 6, 8, 10, 12)),
    Scale("harmonic minor", (0, 2, 3, 5, 7, 8, 11, 12)),
    Scale("melodic minor", (0, 2, 3, 5, 7, 9, 11, 12)),
    Scale("major pentatonic", (0, 2, 4, 7, 9, 12)),
    Scale("minor pentatonic", (0, 3, 5, 7, 10, 12)),
    Scale("blues", (0, 3, 5, 6, 7, 10, 12)),
    Scale("whole tone", (0, 2, 4, 6, 8, 10, 12)),
    Scale("chromatic", tuple(range(13))),
    equal_temperament("17-TET", 17),
    equal_temperament("19-TET", 19),
    # Quarter tones (Arabic and Turkish theory's notation), and 31-TET (Huygens, Fokker: near
    # quarter-comma meantone)
    equal_temperament("24-TET", 24),
    equal_temperament("31-TET", 31),
    # The harmonic series 8..16 in an octave (8 degrees: 9/8, 10/8, ..., 15/8, 2/1)
    Scale("harmonics 8-16", tuple(12 * math.log2(n / 8) for n in range(8, 17))),
    # Bohlen-Pierce (equal tempered): 13 steps in a tritave (3:1, 19.02 semitones)
    equal_temperament("Bohlen-Pierce", 13, 12 * math.log2(3)),
)}

TONIC = "tonic"
IN_SCALE = "scale"
OUTSIDE = "outside"


def note_name(note: float) -> str:
    """C4 = 60; a fractional note gets its cents, e.g. "C#4+29"."""
    nearest = round(note)
    cents = round((note - nearest) * 100)
    name = f"{NOTE_NAMES[nearest % 12]}{nearest // 12 - 1}"
    return name if cents == 0 else f"{name}{cents:+d}"


def parse_note_name(text: str) -> int:
    """A MIDI note of a name as note_name gives it (C4 = 60): "D3", "Bb3", "C#4", "c-1"; or a
    number."""
    text = str(text).strip()
    if text.lstrip("-").isdigit():
        return int(text)
    m = re.match(r"^([A-Ga-g])([#b]?)(-?\d+)$", text)
    if not m:
        raise ScaleError(f"note {text!r}: a name such as D3, Bb3, C#4 (C4 = 60) or a number")
    pc = NOTE_NAMES.index(m.group(1).upper()) + {"#": 1, "b": -1, "": 0}[m.group(2)]
    return 12 * (int(m.group(3)) + 1) + pc


@dataclass
class Scaler:
    scale: Scale = SCALES["major"]
    tonic: float = 0.0
    """Semitones above C (0 = C, 9 = A; fractional for microtonal tonics)."""
    octave: int = 4
    """The octave of the base note (key 0 of row 0): 4 = the octave of middle C (60)."""
    row_offset: float = 5.0
    row_unit: str = SEMITONES
    """The unit of ``row_offset``: STEPS (scale degrees, in-key isomorphism) or SEMITONES."""
    key_unit: str = SEMITONES
    """What one key (one column) is: STEPS (in-key layout) or SEMITONES (chromatic layout)."""

    def __post_init__(self):
        for unit in (self.row_unit, self.key_unit):
            if unit not in UNITS:
                raise ScaleError(f"unit {unit!r}: {STEPS} or {SEMITONES}")

    @property
    def base(self) -> float:
        return 12 * (self.octave + 1) + self.tonic

    def note(self, row: float, key: float) -> float:
        """The float MIDI note of a musical position (row, key)."""
        s = self.scale
        if self.key_unit == STEPS and self.row_unit == STEPS:
            rel = s.offset(key + row * self.row_offset)
        elif self.key_unit == STEPS:
            rel = s.offset(key) + row * self.row_offset
        elif self.row_unit == SEMITONES:
            rel = key + row * self.row_offset
        else:
            rel = key + s.offset(row * self.row_offset)
        return self.base + rel

    def role(self, note: float) -> str:
        """TONIC, IN_SCALE or OUTSIDE for a note."""
        degree = self.scale.degree_of(note - self.base)
        if degree is None:
            return OUTSIDE
        return TONIC if degree == 0 else IN_SCALE

    def degree(self, note: float) -> int | None:
        return self.scale.degree_of(note - self.base)
