# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""Touch values to expression: the mapping of a raw contact value (evdev ABS_MT_PRESSURE, touch
major / minor, the contact area) to the Note On velocity and to a continuous "Z" (channel
pressure, CC74 or another CC). Qt-free; ``Instrument`` and the native model (model.c, the same
formulas in the same order) use it, and the touch debug view (touchdebug.py) shows it.

A mapping (doc/ARCHITECTURE.md "Expression mapping"):

1. the **source**'s raw value: ``pressure`` (ABS_MT_PRESSURE), ``size`` (ABS_MT_TOUCH_MAJOR),
   ``minor`` (ABS_MT_TOUCH_MINOR) or ``area`` (major × minor; major² without a minor); unknown
   (no such axis, a negative value) gives no value;
2. the **input range**: ``level = clamp((raw - in_min) / (in_max - in_min), 0, 1)``;
3. Z only: the **smoothing**, a one-pole low-pass on the level with the time constant ``smooth``
   (ms; 0 off) over the events' timestamps: ``level += (1 - exp(-dt / smooth)) * (new - level)``;
4. the **curve** and the **output range**: ``out_min + round(level ** curve * (out_max - out_min))``
   (Python's round: ties to even), the pads' ``x ** curve`` convention.

The velocity takes the touch-down event's value; Z takes it at the strike and, if continuous, on
every later event of the touch (the strike's value only, else).

The command line's ``--map SPEC`` (``parse_map``): ``SOURCE:TARGET[:MIN-MAX][:key=value ...]``
with TARGET ``velocity``, ``z`` (= ``pressure``, channel pressure), ``timbre`` (= ``cc74``) or
``ccN``; keys ``curve=``, ``out=MIN-MAX``, ``smooth=MS``, and ``strike`` (Z only at the strike).
"""

import math

SOURCE_OFF = "off"
SOURCE_PRESSURE = "pressure"
SOURCE_SIZE = "size"
SOURCE_MINOR = "minor"
SOURCE_AREA = "area"
SOURCES = (SOURCE_PRESSURE, SOURCE_SIZE, SOURCE_MINOR, SOURCE_AREA)
Z_PRESSURE = "pressure"
Z_TIMBRE = "timbre"
Z_CC = "cc"
Z_TARGETS = (Z_PRESSURE, Z_TIMBRE, Z_CC)
CC_TIMBRE = 74


def raw_value(source: str, pressure, major, minor):
    """The source's raw value of a contact (None: unknown)."""
    if source == SOURCE_PRESSURE:
        value = pressure
    elif source == SOURCE_SIZE:
        value = major
    elif source == SOURCE_MINOR:
        value = minor
    elif source == SOURCE_AREA:
        if major is None or major < 0:
            return None
        other = minor if minor is not None and minor >= 0 else major
        value = major * other
    else:
        return None
    return None if value is None or value < 0 else value


def level(raw: float, in_min: float, in_max: float) -> float:
    """The raw value in the input range, 0..1."""
    f = (raw - in_min) / (in_max - in_min)
    return max(0.0, min(1.0, f))


def output(lvl: float, curve: float, out_min: int, out_max: int) -> int:
    """A level 0..1 through the curve to the output range."""
    return out_min + round(lvl ** curve * (out_max - out_min))


def smoothed(previous: float, new: float, dt_ms: float, smooth_ms: float) -> float:
    """One step of the low-pass (model.c z_follow)."""
    if dt_ms <= 0:
        return previous
    return previous + (1.0 - math.exp(-dt_ms / smooth_ms)) * (new - previous)


def velocity(settings, pressure, major, minor) -> int:
    """The Note On velocity of a landing with these raw values (settings.velocity_source and
    velocity_*; the fixed velocity without a source or a value)."""
    s = settings
    raw = raw_value(s.velocity_source, pressure, major, minor)
    if raw is None:
        return s.velocity
    return output(level(raw, s.velocity_in_min, s.velocity_in_max), s.velocity_curve, s.velocity_out_min,
                  s.velocity_out_max)


def z_enabled(settings) -> bool:
    return settings.z_source != SOURCE_OFF


def z_cc(settings) -> int | None:
    """The controller Z sends on (CC74 for the timbre target), None for channel pressure."""
    if settings.z_target == Z_TIMBRE:
        return CC_TIMBRE
    if settings.z_target == Z_CC:
        return settings.z_cc
    return None


class ZFollower:
    """A touch's Z: the smoothed level and the output value (None until the source had a value)."""

    __slots__ = ("level", "time", "value")

    def __init__(self):
        self.level: float | None = None
        self.time = 0
        self.value: int | None = None

    def follow(self, settings, pressure, major, minor, time_us: int) -> None:
        s = settings
        raw = raw_value(s.z_source, pressure, major, minor)
        if raw is None:
            return
        new = level(raw, s.z_in_min, s.z_in_max)
        if self.level is None or not s.z_smooth > 0:
            self.level = new
        else:
            self.level = smoothed(self.level, new, (time_us - self.time) / 1000.0, s.z_smooth)
        self.time = time_us
        self.value = output(self.level, s.z_curve, s.z_out_min, s.z_out_max)


# ---- The command line's --map ------------------------------------------------------------

class MapError(ValueError):
    pass


def _range(text: str, what: str) -> tuple[float, float]:
    low, sep, high = text.partition("-")
    if not sep:
        raise MapError(f"{what}: MIN-MAX, got {text!r}")
    try:
        return float(low), float(high)
    except ValueError:
        raise MapError(f"{what}: numbers MIN-MAX, got {text!r}") from None


def parse_map(spec: str) -> dict:
    """The settings of a ``--map`` SPEC (module doc): ``"pressure:z:0-80:curve=0.7"`` ->
    {"z_source": "pressure", "z_target": "pressure", "z_in_min": 0.0, "z_in_max": 80.0,
    "z_curve": 0.7}. ``off:velocity`` / ``off:z`` switch a mapping off."""
    parts = [p.strip() for p in spec.split(":")]
    if len(parts) < 2:
        raise MapError(f"--map {spec!r}: SOURCE:TARGET[:MIN-MAX][:key=value ...]")
    source, target = parts[0].lower(), parts[1].lower()
    if source == "major":
        source = SOURCE_SIZE
    if source not in SOURCES + (SOURCE_OFF, "fixed"):
        raise MapError(f"--map: source {source!r}: {', '.join(SOURCES)} or off")
    changes: dict = {}
    if target == "velocity":
        prefix = "velocity_"
        changes["velocity_source"] = "fixed" if source in (SOURCE_OFF, "fixed") else source
    else:
        prefix = "z_"
        changes["z_source"] = SOURCE_OFF if source in (SOURCE_OFF, "fixed") else source
        if target in ("z", "pressure", "aftertouch"):
            changes["z_target"] = Z_PRESSURE
        elif target in ("timbre", "cc74"):
            changes["z_target"] = Z_TIMBRE
        elif target.startswith("cc"):
            try:
                number = int(target[2:])
            except ValueError:
                raise MapError(f"--map: target {target!r}: velocity, z, pressure, timbre or ccN") from None
            if number == CC_TIMBRE:
                changes["z_target"] = Z_TIMBRE
            else:
                changes["z_target"] = Z_CC
                changes["z_cc"] = number
        else:
            raise MapError(f"--map: target {target!r}: velocity, z, pressure, timbre or ccN")
    for part in parts[2:]:
        if not part:
            continue
        key, sep, value = part.partition("=")
        key = key.lower()
        if not sep:
            if key == "strike" and prefix == "z_":
                changes["z_continuous"] = False
            elif key == "continuous" and prefix == "z_":
                changes["z_continuous"] = True
            else:
                low, high = _range(part, "the input range")
                changes[prefix + "in_min"], changes[prefix + "in_max"] = low, high
            continue
        if key in ("in", "range"):
            changes[prefix + "in_min"], changes[prefix + "in_max"] = _range(value, "in")
        elif key == "out":
            low, high = _range(value, "out")
            changes[prefix + "out_min"], changes[prefix + "out_max"] = int(low), int(high)
        elif key == "curve":
            try:
                changes[prefix + "curve"] = float(value)
            except ValueError:
                raise MapError(f"--map: curve={value!r}: a number") from None
        elif key == "smooth" and prefix == "z_":
            try:
                changes["z_smooth"] = float(value.removesuffix("ms"))
            except ValueError:
                raise MapError(f"--map: smooth={value!r}: milliseconds") from None
        else:
            raise MapError(f"--map: unknown key {key!r} (curve=, out=MIN-MAX, smooth=MS, strike)")
    return changes


def describe_map(settings, which: str) -> str:
    """A mapping as a --map SPEC ("velocity" or "z"); "" when off."""
    s = settings
    if which == "velocity":
        if s.velocity_source == "fixed":
            return ""
        spec = f"{s.velocity_source}:velocity:{s.velocity_in_min:g}-{s.velocity_in_max:g}"
        if s.velocity_curve != 1.0:
            spec += f":curve={s.velocity_curve:g}"
        if (s.velocity_out_min, s.velocity_out_max) != (1, 127):
            spec += f":out={s.velocity_out_min}-{s.velocity_out_max}"
        return spec
    if s.z_source == SOURCE_OFF:
        return ""
    target = {Z_PRESSURE: "z", Z_TIMBRE: "timbre"}.get(s.z_target, f"cc{s.z_cc}")
    spec = f"{s.z_source}:{target}:{s.z_in_min:g}-{s.z_in_max:g}"
    if s.z_curve != 1.0:
        spec += f":curve={s.z_curve:g}"
    if (s.z_out_min, s.z_out_max) != (0, 127):
        spec += f":out={s.z_out_min}-{s.z_out_max}"
    if s.z_smooth > 0:
        spec += f":smooth={s.z_smooth:g}"
    if not s.z_continuous:
        spec += ":strike"
    return spec
