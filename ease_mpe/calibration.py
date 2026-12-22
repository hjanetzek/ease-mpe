# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The hands' calibration (README "Hands", pads.py "The hands"): the player puts the little
finger, the middle finger and the thumb of one hand on the screen and holds still; their average
positions over the hold give the hand's size, rotation and thumb (pads.assign_calibration,
pads.calibration_geometry).

``HandCalibration`` is the procedure, Qt-free and clock-injected: ``touch`` takes the touches
(normalised surface positions; the instrument feeds it from its own touches on the Python path or
from the native engine's sample ring), ``tick`` advances the hold. It waits for exactly three
touches down at once; while they stay within STILL_MM of where the hold began, it averages their
positions (once per tick) and after HOLD seconds it is done (``result``: the hand and the six
values of Settings.hands_calibration, mm). A fourth finger or a lifted one waits again, a move
farther than STILL_MM starts the hold over; after ``timeout`` seconds without a result it gives
up. The instrument plays nothing meanwhile (Instrument.start_calibration).
"""

import math

from . import pads as pd

HOLD = 1.0
"""Seconds the three fingers stay still."""
STILL_MM = 6.0
"""How far a finger may wander during the hold, mm."""
TIMEOUT = 30.0
"""Seconds until the calibration gives up."""

WAITING = "waiting"
HOLDING = "holding"
DONE = "done"
TIMED_OUT = "timeout"
CANCELLED = "cancelled"


class HandCalibration:
    """One calibration run; ``scale`` (sx, sy): mm per normalised unit across and down (the
    surface's width and height in mm)."""

    def __init__(self, scale: tuple[float, float], hand: str = "auto", now: float = 0.0, timeout: float = TIMEOUT,
                 hold: float = HOLD, mm_source: str = "default"):
        if hand not in pd.CALIBRATION_HANDS:
            raise ValueError(f"calibration hand: {', '.join(pd.CALIBRATION_HANDS)}")
        self.scale = scale
        self.hand = hand
        self.start = now
        self.timeout = timeout
        self.hold = hold
        self.mm_source = mm_source
        """Where the mm come from: "evdev" (the touch device's resolution), "screen" (Qt's DPI) or
        "default" (pads.DEFAULT_SURFACE_MM)."""
        self.phase = WAITING
        self.touches: dict = {}
        """key -> [x, y] normalised (the key: the touch id, with the native engine (device, id))."""
        self._anchor: dict = {}
        self._sums: dict = {}
        self._count = 0
        self._hold_start = 0.0
        self.progress = 0.0
        self.result: tuple[str, tuple[float, ...]] | None = None
        """When done: the hand ("right" / "left") and (lx, ly, mx, my, tx, ty) in mm as a right
        hand's (pads.assign_calibration)."""
        self.averages: list[tuple[float, float]] = []
        """When done: the three averaged positions, normalised."""

    @property
    def finished(self) -> bool:
        return self.phase in (DONE, TIMED_OUT, CANCELLED)

    def mm(self, x: float, y: float) -> tuple[float, float]:
        return x * self.scale[0], y * self.scale[1]

    def touch(self, kind: str, key, x: float | None, y: float | None, now: float) -> None:
        """A touch event (touch.DOWN / MOVE / UP / CANCEL); x, y normalised (None: unknown)."""
        if self.finished:
            return
        if kind in ("up", "cancel"):
            self.touches.pop(key, None)
        elif x is not None and y is not None:
            self.touches[key] = [x, y]
        self._update(now)

    def tick(self, now: float) -> bool:
        """Advance the hold (and the average); True when something shown changed."""
        if self.finished:
            return False
        if now - self.start > self.timeout:
            self.phase = TIMED_OUT
            return True
        if self.phase != HOLDING:
            return False
        for key, (x, y) in self.touches.items():
            sx, sy = self._sums[key]
            self._sums[key] = (sx + x, sy + y)
        self._count += 1
        self.progress = min(1.0, (now - self._hold_start) / self.hold) if self.hold > 0 else 1.0
        if self.progress >= 1.0:
            self._finish()
        return True

    def cancel(self) -> None:
        if not self.finished:
            self.phase = CANCELLED

    def _update(self, now: float) -> None:
        if len(self.touches) != 3:
            self.phase = WAITING
            self.progress = 0.0
            return
        moved = self.phase != HOLDING or set(self._anchor) != set(self.touches) or any(
            math.hypot(*(a - b for a, b in zip(self.mm(*self.touches[k]), self.mm(*self._anchor[k])))) > STILL_MM
            for k in self.touches)
        if moved:
            self.phase = HOLDING
            self._hold_start = now
            self._anchor = {k: list(v) for k, v in self.touches.items()}
            self._sums = {k: (0.0, 0.0) for k in self.touches}
            self._count = 0
            self.progress = 0.0

    def _finish(self) -> None:
        if self._count == 0:
            points = [tuple(v) for v in self.touches.values()]
        else:
            points = [(sx / self._count, sy / self._count) for sx, sy in self._sums.values()]
        self.averages = points
        hand, values, _ = pd.assign_calibration([self.mm(x, y) for x, y in points], self.hand)
        self.result = (hand, values)
        self.phase = DONE
        self.progress = 1.0

    def preview(self, aspect: float, arc: float = 1.0) -> dict:
        """What the overlay shows of the current three touches (or none): the fingers assigned
        ({"x", "y", "finger"} normalised), the hand, the derived hand's five fields (surface units,
        as pads: cx, cy, rx, ry, angle), its pitch (mm) and rotation (degrees)."""
        points = list(self.touches.values()) if len(self.touches) == 3 else []
        if self.phase == DONE:
            points = list(self.averages)
        out: dict = {"fingers": [], "fields": [], "hand": "", "pitch_mm": 0.0, "rotate": 0.0}
        if len(points) != 3:
            out["fingers"] = [{"x": x, "y": y, "finger": ""} for x, y in self.touches.values()]
            return out
        mm = [self.mm(x, y) for x, y in points]
        try:
            hand, values, order = pd.assign_calibration(mm, self.hand)
            geometry = pd.calibration_geometry(values, arc)
        except (ValueError, ZeroDivisionError):
            return out
        sign = -1.0 if hand == "left" else 1.0
        roles = [""] * 3
        for finger, k in zip(("little", "middle", "thumb"), order):
            roles[k] = finger
        out["fingers"] = [{"x": x, "y": y, "finger": r} for (x, y), r in zip(points, roles)]
        mx, my = points[order[1]]
        # mm -> surface units (y: the surface's height; x: its width / aspect)
        unit = self.scale[1]
        p = geometry.pitch
        cx, cy = mx * aspect, my
        fields = []
        for fx, fy, rx, ry, a in geometry.fields():
            fields.append({"cx": cx + sign * fx * p / unit, "cy": cy + fy * p / unit, "rx": rx * p / unit,
                           "ry": ry * p / unit, "angle": sign * a})
        out.update(fields=fields, hand=hand, pitch_mm=p, rotate=geometry.rotate)
        return out

    def info(self, aspect: float, arc: float = 1.0) -> dict:
        """The state for the bridge and the control socket."""
        result = {"active": not self.finished, "phase": self.phase, "choice": self.hand, "progress": self.progress,
                  "touches": len(self.touches), "mm_source": self.mm_source}
        result.update(self.preview(aspect, arc))
        return result
