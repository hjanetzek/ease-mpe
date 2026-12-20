# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The instrument's settings: one dataclass, set from the command line, the control socket and
the QML top bar through ``Settings.updated`` (checked values, names accepted where a person types
them: tonic "D#", layout "in-key")."""

import dataclasses
from dataclasses import dataclass

from .scaler import NOTE_NAMES, SCALES, SEMITONES, STEPS

CHROMATIC = "chromatic"
IN_KEY = "in-key"
LAYOUTS = (CHROMATIC, IN_KEY)
Y_DRAG = "drag"
Y_ABSOLUTE = "absolute"
Y_MODES = (Y_DRAG, Y_ABSOLUTE)


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    scale: str = "major"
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
    members: int = 15
    bend_range: int = 48

    def updated(self, **changes) -> "Settings":
        """A copy with checked changes (SettingsError for an unknown key or a bad value)."""
        known = {f.name for f in dataclasses.fields(self)}
        values = {}
        for key, value in changes.items():
            key = key.replace("-", "_")
            if key not in known:
                raise SettingsError(f"unknown setting {key!r}; settings: {', '.join(sorted(known))}")
            values[key] = _convert(key, value)
        result = dataclasses.replace(self, **values)
        result.check()
        return result

    def check(self) -> None:
        if self.scale not in SCALES:
            raise SettingsError(f"unknown scale {self.scale!r}; scales: {', '.join(SCALES)}")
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
        if not 1 <= self.members <= 15:
            raise SettingsError("members: 1..15")
        if not 1 <= self.bend_range <= 96:
            raise SettingsError("bend_range: 1..96")
        if not -1 <= self.octave <= 9:
            raise SettingsError("octave: -1..9")
        if self.y_drag_range <= 0:
            raise SettingsError("y_drag_range: > 0")

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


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
        if key in ("octave", "columns", "rows", "velocity", "members", "bend_range"):
            return int(value)
        if key in ("row_offset", "y_drag_range", "in_tune"):
            return float(value)
        if key in ("show_outside", "snap"):
            return _bool(value)
        if key == "layout":
            text = str(value).replace("_", "-").lower()
            return IN_KEY if text in ("in-key", "inkey", "key") else text
    except (TypeError, ValueError) as ex:
        if isinstance(ex, SettingsError):
            raise
        raise SettingsError(f"{key}: bad value {value!r}") from None
    return str(value)
