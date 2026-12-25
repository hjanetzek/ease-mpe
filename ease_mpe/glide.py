# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""Glide steps: a slide's pitch snaps to a grid of steps instead of moving continuously
(README "Glide steps"; model.c the same formulas in the same order: byte parity).

The grid (``glide_quantize``):

- ``off``: continuous (no grid at all);
- ``semitone``, ``quarter`` (24 per octave), ``sixth`` (36), ``edo:N`` (N per octave): equal
  steps **from the touch-down pitch** (the struck note is a step, so the slide counts its own
  subdivisions: a quarter tone above, a semitone below, also on a tuned note);
- ``scale``: the scale's degrees (``scale``, ``tonic``; also microtonal scales), as the surface
  tunes them (a tuning retunes a 12-tone scale's degrees), from the tonic;
- ``tuning``: the active tuning's pitches, from its root; ``tuning:NAME`` any tuning's (a Scala
  file with ``tuning:file:PATH``; e.g. ``tuning:shruti 22``), from the tuning root.

A step's interval [lo, hi] and the position t in it (0 at lo, 1 at hi) give the played pitch
``lo + f(t) (hi - lo)``. ``f`` (the magnet m, 0..1) is symmetric about t = 0.5; with x the
distance from the nearer step (min(t, 1 - t)) and z = DEAD_ZONE (1 - m) the dead zone:

- x <= z: x (a small vibrato on a step passes through unchanged);
- else x = z + (0.5 - z) u ** (1 / (1 - m)), u = (x - z) / (0.5 - z): pulled towards the step,
  steep in the middle of the interval;
- m = 0: f(t) = t (continuous); m = 1: hard steps (t < 0.5: lo, else hi: a fretted feel).

The slew (``glide_slew_ms``): when the nearest step changes, the played pitch moves to the new
one at the rate that covers the distance in slew_ms, advanced on the events' times (as Z's
smoothing): at an event dt after the previous one by rate * dt, then it follows the grid again.
A finger that stops mid-slew holds there until its next event.

Where it applies: the keygrid's glide (after the in-tune band: the flat band around the cell
centre stays, the grid acts on its output), the pads' bends (``pad_bend``) and the thunder
feathers' bend across (``thunder_feather_bend``), only while that bend is on. The touch-down
pitch is never moved: the note starts as struck; on the first move a pitch off an absolute grid
(an out-of-scale cell with ``scale``) goes to the grid.
"""

import math
from dataclasses import dataclass

from . import tunings as tn

OFF = "off"
NAMED = {"semitone": 12, "quarter": 24, "sixth": 36}
MODES = (OFF, "scale", "semitone", "quarter", "sixth", "edo:N", "tuning", "tuning:NAME")
MAX_STEPS = 128
"""Steps per period at most (model.c EASEMPE_GLIDE_MAX_STEPS)."""
MAX_EDO = 96
DEAD_ZONE = 0.2
"""The dead zone around each step at magnet 0, as a part of the step's interval (each side); it
shrinks to 0 at magnet 1."""


class GlideError(ValueError):
    pass


@dataclass(frozen=True)
class Grid:
    steps: tuple[float, ...]
    """The steps of a period above the origin in semitones: 0 first, ascending, below the period."""
    period: float
    reference: float | None
    """The origin's pitch; None: the touch-down pitch (relative)."""
    magnet: float = 1.0
    slew_ms: float = 0.0


def check(value: str, settings=None) -> None:
    """A glide_quantize value (GlideError)."""
    text = str(value)
    if text == "scale" and settings is not None:
        if tn.find_scale(settings.scale, settings).degrees > MAX_STEPS:
            raise GlideError(f"glide_quantize scale: the scale has more than {MAX_STEPS} degrees")
        return
    if text in (OFF, "scale", "tuning") or text in NAMED:
        return
    if text.startswith("edo:"):
        try:
            n = int(text[4:])
        except ValueError:
            n = 0
        if not 1 <= n <= MAX_EDO:
            raise GlideError(f"glide_quantize {text!r}: edo:N with N 1..{MAX_EDO}")
        return
    if text.startswith("tuning:"):
        try:
            t = tn.find(text[7:], settings)
        except tn.TuningError as ex:
            raise GlideError(f"glide_quantize: {ex}") from None
        if t.size > MAX_STEPS:
            raise GlideError(f"glide_quantize {text!r}: at most {MAX_STEPS} steps per period")
        return
    raise GlideError(f"glide_quantize {text!r}: {', '.join(MODES)}")


def grid(settings, scale, retuning, tonic: float) -> Grid | None:
    """The settings' grid on a surface: ``scale`` the keygrid's (and hands') scale, ``retuning``
    the surface's (tunings.Retuning, None: none) and ``tonic`` its tonic (semitones above C: the
    tuning's root when tuning_root is None); None: off."""
    mode = settings.glide_quantize
    if mode == OFF:
        return None
    m, slew = settings.glide_magnet, settings.glide_slew_ms
    if mode in NAMED or mode.startswith("edo:"):
        n = NAMED.get(mode) or int(mode[4:])
        return Grid(tuple(12 * i / n for i in range(n)), 12.0, None, m, slew)
    if mode == "scale":
        base = 60.0 + settings.tonic
        tune = retuning.pitch if retuning is not None and tn.twelve_tone(scale) else (lambda p: p)
        ref = tune(base)
        if scale.degrees > MAX_STEPS:
            raise GlideError(f"glide_quantize scale: {scale.name} has more than {MAX_STEPS} degrees")
        steps = tuple(tune(base + s) - ref for s in scale.steps[:-1])
        return Grid(steps, tune(base + scale.period) - ref, ref, m, slew)
    t = tn.find(settings.tuning if mode == "tuning" else mode[7:], settings)
    root = float(settings.tuning_root) if settings.tuning_root is not None else 60.0 + tonic % 12
    ref = root + tn.reference_shift(settings)
    return Grid(tuple(c / 100 for c in t.cents[:-1]), t.period / 100, ref, m, slew)


def shape(t: float, m: float) -> float:
    """The magnet's curve over a step's interval (model.c glide_shape)."""
    if m >= 1.0:
        return 0.0 if t < 0.5 else 1.0
    if m <= 0.0:
        return t
    x = t if t <= 0.5 else 1.0 - t
    z = DEAD_ZONE * (1.0 - m)
    if x > z:
        u = (x - z) / (0.5 - z)
        x = z + (0.5 - z) * u ** (1.0 / (1.0 - m))
    return x if t <= 0.5 else 1.0 - x


def quantize(g: Grid, p: float, ref: float) -> tuple[float, int]:
    """The pitch p on the grid with its origin at ref: (the played pitch, the nearest step's
    index; model.c glide_quantize)."""
    n = len(g.steps)
    rel = p - ref
    octave = math.floor(rel / g.period)
    r = rel - octave * g.period
    if r >= g.period:
        r -= g.period
        octave += 1
    if r < 0.0:
        r = 0.0
    i = n - 1
    while i > 0 and g.steps[i] > r:
        i -= 1
    lo = g.steps[i]
    hi = g.steps[i + 1] if i + 1 < n else g.period
    t = (r - lo) / (hi - lo)
    f = shape(t, g.magnet)
    value = ref + octave * g.period + lo + f * (hi - lo)
    return value, octave * n + i + (1 if t >= 0.5 else 0)


class Follower:
    """A touch's glide: the origin, the played pitch, the step, the slew (model.c's model_touch
    q_*)."""

    __slots__ = ("ref", "out", "index", "rate", "time")

    def __init__(self, g: Grid, pitch: float, time_us: int):
        self.ref = pitch if g.reference is None else g.reference
        self.out = pitch
        self.index = quantize(g, pitch, self.ref)[1]
        self.rate = 0.0
        self.time = time_us

    def follow(self, g: Grid, p: float, time_us: int) -> float:
        """The played pitch for the slide's pitch p at an event (model.c glide_follow)."""
        target, index = quantize(g, p, self.ref)
        dt = (time_us - self.time) / 1000.0
        self.time = time_us
        if index != self.index:
            self.index = index
            self.rate = abs(target - self.out) / g.slew_ms if g.slew_ms > 0 else 0.0
        if self.rate > 0:
            step = self.rate * dt if dt > 0 else 0.0
            d = target - self.out
            if abs(d) <= step:
                self.out = target
                self.rate = 0.0
            elif d > 0:
                self.out = self.out + step
            else:
                self.out = self.out - step
        else:
            self.out = target
        return self.out
