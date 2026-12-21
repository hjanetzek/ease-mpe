# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""Touches, independent of where they come from.

A touch source turns its input into ``TouchEvent``s (down, move, up, cancel) with an id that stays
the same while the finger is down and a position normalised to the playing surface (x 0..1 from
the left, y 0..1 from the top). It hands them to its sinks (e.g. ``Instrument.touch``).

Sources:
- the QML surface (``KeyGrid.qml``: a MultiPointTouchArea, the mouse as one touch) through the Qt
  bridge's ``touchDown/touchMove/touchUp`` slots (qt_bridge.py);
- scripted touches (``--touch``, the control socket), parsed here;
- the native engine's evdev reader (C) and the touch debug view's replay of a probe recording
  (touchdebug.py) carry the raw contact values (``pressure``, ``size``, ``minor``, None while
  unknown) and the time.

The scripted touch actions (``--touch "down id=1 x=0.3 y=0.5"``):

    down id=N (x=X y=Y | cell=C,R [fx=FX] [fy=FY])     a finger lands
    move id=N (x=X y=Y | cell=C,R [fx=FX] [fy=FY])     it moves
    up id=N                                              it lifts (at its last position)
    glide id=N (x=X y=Y | cell=...) [ms=300] [steps=10]  moves there in steps over ms
    tap (x=X y=Y | cell=...) [id=N] [ms=200]             down, hold, up
    wait MS                                              a pause (e.g. "wait 300", "wait 0.3s")

``cell=C,R`` is a grid cell (column, row, 0-based, row 0 at the bottom) and fx/fy the position
inside it (0..1, fy from the bottom, default the centre). Actions run one after another, the next
one ``--touch-gap`` after the previous one has ended.
"""

import re
from dataclasses import dataclass
from typing import Callable

DOWN = "down"
MOVE = "move"
UP = "up"
CANCEL = "cancel"
KINDS = (DOWN, MOVE, UP, CANCEL)


@dataclass(frozen=True)
class TouchEvent:
    kind: str
    id: int
    x: float
    y: float
    pressure: float | None = None
    """The raw pressure (evdev ABS_MT_PRESSURE units), None unknown; a velocity source."""
    size: float | None = None
    """The raw contact size (ABS_MT_TOUCH_MAJOR units), None unknown; a velocity source."""
    minor: float | None = None
    """The raw contact's minor axis (ABS_MT_TOUCH_MINOR units), None unknown."""
    time: int | None = None
    """When it happened, CLOCK_MONOTONIC in microseconds (the evdev stamp); None: now. Z's
    smoothing runs on these times."""


TouchSink = Callable[[TouchEvent], None]


class TouchSource:
    """The base of the touch sources: ``emit`` hands an event to all sinks."""

    def __init__(self):
        self.sinks: list[TouchSink] = []

    def connect(self, sink: TouchSink) -> None:
        self.sinks.append(sink)

    def emit(self, event: TouchEvent) -> None:
        for sink in self.sinks:
            sink(event)

    def down(self, touch_id: int, x: float, y: float) -> None:
        self.emit(TouchEvent(DOWN, touch_id, x, y))

    def move(self, touch_id: int, x: float, y: float) -> None:
        self.emit(TouchEvent(MOVE, touch_id, x, y))

    def up(self, touch_id: int, x: float, y: float) -> None:
        self.emit(TouchEvent(UP, touch_id, x, y))


# Scripted touches

class ScriptError(ValueError):
    pass


_DURATION = re.compile(r"^(\d+(?:\.\d*)?|\.\d+)(ms|s)?$")


def parse_duration(text: str) -> float:
    """Seconds of "300" / "300ms" (milliseconds) or "0.3s"."""
    m = _DURATION.match(str(text).strip())
    if not m:
        raise ScriptError(f"bad duration {text!r} (e.g. 300, 300ms or 0.3s)")
    return float(m.group(1)) / (1.0 if m.group(2) == "s" else 1000.0)


@dataclass(frozen=True)
class TouchAction:
    kind: str
    """down, move, up, glide, tap, wait"""
    id: int = 1
    x: float | None = None
    y: float | None = None
    cell: tuple[int, int] | None = None
    fx: float = 0.5
    fy: float = 0.5
    ms: float = 0.0
    steps: int = 10

    def request(self) -> dict:
        """The control socket's request of this action."""
        req: dict = {"cmd": self.kind}
        if self.kind == "wait":
            req["ms"] = self.ms
            return req
        req["id"] = self.id
        if self.cell is not None:
            req["cell"] = list(self.cell)
            req["fx"] = self.fx
            req["fy"] = self.fy
        elif self.x is not None:
            req["x"] = self.x
            req["y"] = self.y
        if self.kind in ("glide", "tap"):
            req["ms"] = self.ms
        if self.kind == "glide":
            req["steps"] = self.steps
        return req


_ACTIONS = ("down", "move", "up", "glide", "tap", "wait")


def _float(key: str, value: str) -> float:
    try:
        return float(value)
    except ValueError:
        raise ScriptError(f"{key}={value!r} is not a number") from None


def parse_touch(text: str) -> TouchAction:
    words = text.split()
    if not words or words[0] not in _ACTIONS:
        raise ScriptError(f"{text!r}: starts with one of {', '.join(_ACTIONS)}")
    kind = words[0]
    if kind == "wait":
        if len(words) != 2:
            raise ScriptError(f"{text!r}: wait MS")
        return TouchAction("wait", ms=parse_duration(words[1]) * 1000)
    fields: dict[str, str] = {}
    for word in words[1:]:
        key, sep, value = word.partition("=")
        if not sep or key not in ("id", "x", "y", "cell", "fx", "fy", "ms", "steps"):
            raise ScriptError(f"{text!r}: unknown {word!r} (id=, x=, y=, cell=C,R, fx=, fy=, ms=, steps=)")
        fields[key] = value
    kwargs: dict = {"kind": kind}
    if "id" in fields:
        try:
            kwargs["id"] = int(fields["id"])
        except ValueError:
            raise ScriptError(f"{text!r}: id must be an integer") from None
    elif kind != "tap":
        raise ScriptError(f"{text!r}: missing id=N")
    if "cell" in fields:
        parts = fields["cell"].split(",")
        if len(parts) != 2 or not all(p.strip().lstrip("-").isdigit() for p in parts):
            raise ScriptError(f"{text!r}: cell=C,R (column, row, 0-based, row 0 at the bottom)")
        kwargs["cell"] = (int(parts[0]), int(parts[1]))
        for key in ("fx", "fy"):
            if key in fields:
                kwargs[key] = _float(key, fields[key])
    elif "x" in fields or "y" in fields:
        if "x" not in fields or "y" not in fields:
            raise ScriptError(f"{text!r}: x= and y= together")
        kwargs["x"] = _float("x", fields["x"])
        kwargs["y"] = _float("y", fields["y"])
    elif kind != "up":
        raise ScriptError(f"{text!r}: a position: x=X y=Y or cell=C,R")
    if "ms" in fields:
        kwargs["ms"] = parse_duration(fields["ms"]) * 1000
    elif kind == "glide":
        kwargs["ms"] = 300.0
    elif kind == "tap":
        kwargs["ms"] = 200.0
    if "steps" in fields:
        try:
            kwargs["steps"] = max(1, int(fields["steps"]))
        except ValueError:
            raise ScriptError(f"{text!r}: steps must be an integer") from None
    return TouchAction(**kwargs)
