# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The touches on a surface's other parts (doc/CONTROL_SURFACE_PLAN.md §2 "Remote arc", §10):
the buttons, the knobs and the arc's rings of the combined view, in the view's pixels
(surface_layout.Layout). Qt-free: the Qt touches, the mouse, scripts and the native engine's
samples (a touch outside the grid) all come here (grid_host.GridHost routes them).

The gestures:

- **A button** (K1-K3): down when the first finger lands on it, up when the last one lifts
  (EV_BUTTON 1 / 0); a finger that slides off keeps it until it lifts. Several buttons at once
  (K1 held and K2: two fingers).
- **A knob** (E1-E3), endless: a **circular drag** around its centre turns it, one turn of the
  finger one turn of the knob, ``knob_steps`` detents to the turn (the client's, else
  ``KNOB_STEPS`` 24), + clockwise (EV_KNOB, signed steps). A finger landing in the knob's centre
  (inside ``KNOB_CENTRE`` of its radius, where an angle means little) drags **vertically**
  instead: up clockwise, the knob's height a quarter turn.
- **A ring** (the arc): a circular drag on it, ``TICKS_PER_TURN`` (1024) ticks to the turn, +
  clockwise (EV_ENC); a small ring (radius under ``SMALL_RING`` px) drags vertically, its height
  a quarter turn. A touch landing in the ring's centre disc (inside ``RING_KEY`` of its radius)
  is the ring's key (EV_ENC_KEY 1 / 0) and doesn't turn.
- **Fine:** while another finger rests on the controls' strip (not on a button or another knob)
  or on the same knob, a knob turns by ``FINE_KNOB`` (1/4); while one rests on the arc's area
  (not on a ring's key) or on the same ring, a ring by ``FINE_RING`` (1/8); flagged
  EV_F_FINE. The fractions are accumulated per finger, so no step is lost.
- At most one EV_KNOB per knob and one EV_ENC per ring per touch frame (``flush``).

``emit(kind, index, value, touch, flags, time_ns)`` writes an event: the Python host's ring or,
while the native engine has it, a post to the engine (grid_host).

The control socket (control.py) presses and turns them without a finger: ``press`` holds a button
or a ring's key as one more finger would (one down for the first holder, one up for the last; a
hidden part lets go of it too), ``turn`` queues detents or ticks as a drag's result is queued
(one event per knob and ring at the next ``flush``, the drawing's position follows). Their events
carry no finger (``EV_NO_TOUCH``). A host's posts (grid_host.GridHost.post_button, a controller
mapped to the surface) press as another holder (``holder="post"``): a holder of its own besides
the control socket and the fingers, kept when the layout changes or a part is hidden (the posts
don't depend on the view).
"""

import math
from dataclasses import dataclass

from . import surface_shm as shm
from .surface_layout import Layout
from .touch import CANCEL, DOWN, MOVE, UP

KNOB_STEPS = 24
"""Detents per turn of a knob whose client gives none."""
KNOB_CENTRE = 0.35
"""A knob touched inside this part of its radius drags vertically."""
RING_KEY = 0.45
"""A ring's key: its centre disc, this part of its radius (the plan's 45 %)."""
SMALL_RING = 40
"""A ring of a smaller radius (px) is turned by a vertical drag."""
TURN_DEAD = 0.2
"""Near the centre (this part of the radius) a circular drag's angle is not followed."""
FINE_KNOB = 0.25
FINE_RING = 1 / 8
VERTICAL_TURN = 0.25
"""A vertical drag of the knob's or ring's height turns this much."""
HIT_SLACK = 1.15
"""Buttons and knobs take touches a bit beyond their circle."""


@dataclass
class _Touch:
    finger: int
    target: str          # "button", "knob", "ring", "ring_key", "rest" (the strip, the arc's area), "none"
    index: int = -1
    area: str = ""       # rest: "controls" or "arc"
    vertical: bool = False
    angle: float = 0.0
    last_y: float = 0.0
    acc: float = 0.0     # the fraction not sent yet


def _posted(touch_id) -> bool:
    """A post's press (``press(..., holder="post")``)."""
    return isinstance(touch_id, tuple) and touch_id[0] == "post"


def _area_part(area: str) -> str:
    """The part a resting finger's area belongs to: "controls" (the strip, a knob) or "arc"."""
    return "controls" if area == "controls" or area.startswith("knob") else "arc" if area else ""


class Parts:
    def __init__(self, emit):
        self.emit = emit
        self.layout: Layout | None = None
        self.knob_steps: list[int] = []
        """Steps per turn of each knob (the controls block's; 0: KNOB_STEPS)."""
        self.show_controls = True
        self.show_arc = True
        self._touches: dict = {}
        """The fingers by touch id; the control socket's presses by ("ctl", target, index)."""
        self._buttons: dict[int, int] = {}   # fingers per held button
        self._ring_keys: dict[int, int] = {}  # fingers per held ring key
        self._pending: dict[tuple[int, int], list] = {}  # (kind, index) -> [value, flags, touch, time_ns]
        self.knob_position: dict[int, int] = {}
        """The steps sent per knob (the drawing's angle)."""
        self.ring_position: dict[int, int] = {}
        """The ticks sent per ring."""
        self.revision = 0

    # -- state

    def set_layout(self, layout: Layout | None) -> None:
        """New rects; a finger whose button, knob or ring is gone lets go of it."""
        self.layout = layout
        n_buttons = len(layout.buttons) if layout else 0
        n_knobs = len(layout.knobs) if layout else 0
        n_rings = len(layout.rings) if layout else 0
        for tid, t in list(self._touches.items()):
            if _posted(tid):
                continue
            gone = (t.target == "button" and t.index >= n_buttons) or (t.target == "knob" and t.index >= n_knobs) \
                or (t.target in ("ring", "ring_key") and t.index >= n_rings)
            if gone:
                self._lift(tid, None)

    def holding(self) -> bool:
        """Buttons or ring keys are held."""
        return bool(self._buttons or self._ring_keys)

    def held_buttons(self) -> int:
        return sum(1 << i for i in self._buttons)

    def held_ring_keys(self) -> int:
        return sum(1 << i for i in self._ring_keys)

    def touching(self) -> list[dict]:
        """The fingers: target, index (for the drawing's pressed states)."""
        return [{"target": t.target, "index": t.index} for t in self._touches.values()]

    def forget(self) -> None:
        """Everything up without events (an EV_RESET said it)."""
        if self._touches or self._buttons or self._ring_keys or self._pending:
            self.revision += 1
        self._touches.clear()
        self._buttons.clear()
        self._ring_keys.clear()
        self._pending.clear()

    def release(self, part: str, time_ns=None) -> None:
        """A part hidden ("controls", "arc"): its held buttons or ring keys up, its fingers
        dropped (their turns not sent)."""
        targets = ("button", "knob") if part == "controls" else ("ring", "ring_key")
        for tid, t in list(self._touches.items()):
            if _posted(tid):
                continue
            if t.target in targets or (t.target == "rest" and _area_part(t.area) == part):
                self._lift(tid, time_ns)
        kinds = (shm.EV_KNOB,) if part == "controls" else (shm.EV_ENC,)
        for key in [k for k in self._pending if k[0] in kinds]:
            del self._pending[key]

    # -- the control socket (no finger)

    def press(self, target: str, index: int, down: bool, time_ns: int | None, holder: str = "ctl") -> bool:
        """Hold (down) or let go of button or ring key ``index`` (target "button", "ring_key") as
        a finger would; ``holder``: "ctl" (the control socket) or "post" (the host's posts), each
        one holder. False: it was held (down) or not held (up) by this holder already."""
        key = (holder, target, index)
        if not down:
            if key not in self._touches:
                return False
            self._lift(key, time_ns)
            return True
        if key in self._touches:
            return False
        self._touches[key] = _Touch(shm.EV_NO_TOUCH, target, index)
        held = self._buttons if target == "button" else self._ring_keys
        n = held.get(index, 0) + 1
        held[index] = n
        if n == 1:
            self.emit(shm.EV_BUTTON if target == "button" else shm.EV_ENC_KEY, index, 1, shm.EV_NO_TOUCH, 0, time_ns)
        self.revision += 1
        return True

    def pressed(self, holder: str = "ctl") -> list[tuple[str, int]]:
        """The control socket's presses (or the posts', holder "post"): (target, index)."""
        return [(k[1], k[2]) for k in self._touches if isinstance(k, tuple) and k[0] == holder]

    def turn(self, target: str, index: int, value: int, fine: bool, time_ns: int | None) -> None:
        """Knob ``index`` by ``value`` detents or ring ``index`` by ``value`` ticks (target "knob",
        "ring"), flagged fine: queued as a drag's turn (sent by ``flush``)."""
        kind = shm.EV_KNOB if target == "knob" else shm.EV_ENC
        self._queue(kind, index, int(value), shm.EV_F_FINE if fine else 0, shm.EV_NO_TOUCH, time_ns)

    # -- touches (view pixels)

    def touch(self, kind: str, touch_id: int, x: float | None, y: float | None, time_ns: int | None) -> None:
        if kind == DOWN:
            if touch_id in self._touches:
                self._lift(touch_id, time_ns)
            if x is None or y is None or self.layout is None:
                return
            used = {t.finger for t in self._touches.values() if t.finger != shm.EV_NO_TOUCH}
            finger = min(254, next(i for i in range(len(used) + 1) if i not in used))
            t = self._hit(x, y, finger)
            self._touches[touch_id] = t
            if t.target == "button":
                n = self._buttons.get(t.index, 0) + 1
                self._buttons[t.index] = n
                if n == 1:
                    self.emit(shm.EV_BUTTON, t.index, 1, finger, 0, time_ns)
            elif t.target == "ring_key":
                n = self._ring_keys.get(t.index, 0) + 1
                self._ring_keys[t.index] = n
                if n == 1:
                    self.emit(shm.EV_ENC_KEY, t.index, 1, finger, 0, time_ns)
            self.revision += 1
        elif kind == MOVE:
            t = self._touches.get(touch_id)
            if t is None or x is None or y is None:
                return
            if t.target == "knob":
                self._turn(touch_id, t, self.layout.knobs[t.index], x, y, time_ns)
            elif t.target == "ring":
                self._turn(touch_id, t, self.layout.rings[t.index], x, y, time_ns)
        elif kind in (UP, CANCEL):
            if touch_id in self._touches:
                self._lift(touch_id, time_ns)

    def _hit(self, x: float, y: float, finger: int) -> _Touch:
        lay = self.layout
        if self.show_controls:
            for i, c in enumerate(lay.buttons):
                if c.distance(x, y) <= c.r * HIT_SLACK:
                    return _Touch(finger, "button", i)
            for i, c in enumerate(lay.knobs):
                d = c.distance(x, y)
                if d <= c.r * HIT_SLACK:
                    if self._turner("knob", i) is not None:
                        return _Touch(finger, "rest", i, area=f"knob{i}")  # a second finger: fine
                    return _Touch(finger, "knob", i, vertical=d < c.r * KNOB_CENTRE,
                                  angle=math.atan2(y - c.y, x - c.x), last_y=y)
        if self.show_arc:
            for i, c in enumerate(lay.rings):
                d = c.distance(x, y)
                if d <= c.r * RING_KEY:
                    return _Touch(finger, "ring_key", i)
                if d <= c.r * HIT_SLACK:
                    if self._turner("ring", i) is not None:
                        return _Touch(finger, "rest", i, area=f"ring{i}")
                    return _Touch(finger, "ring", i, vertical=c.r < SMALL_RING,
                                  angle=math.atan2(y - c.y, x - c.x), last_y=y)
            if lay.arc is not None and lay.arc.contains(x, y):
                return _Touch(finger, "rest", area="arc")
        if self.show_controls and lay.controls is not None and lay.controls.contains(x, y):
            return _Touch(finger, "rest", area="controls")
        return _Touch(finger, "none")

    def _turner(self, target: str, index: int):
        for t in self._touches.values():
            if t.target == target and t.index == index:
                return t
        return None

    def _fine(self, t: _Touch) -> bool:
        areas = ("controls", f"knob{t.index}") if t.target == "knob" else ("arc", f"ring{t.index}")
        return any(o.target == "rest" and o.area in areas for o in self._touches.values())

    def _turn(self, touch_id: int, t: _Touch, c, x: float, y: float, time_ns) -> None:
        if t.vertical:
            turns = (t.last_y - y) / max(1.0, 2 * c.r) * VERTICAL_TURN
            t.last_y = y
        else:
            if c.distance(x, y) < c.r * TURN_DEAD:
                return  # the angle means little there; followed again from where it leaves
            a = math.atan2(y - c.y, x - c.x)  # y down: grows clockwise
            da = a - t.angle
            da = (da + math.pi) % (2 * math.pi) - math.pi
            t.angle = a
            turns = da / (2 * math.pi)
        if turns == 0:
            return
        fine = self._fine(t)
        if t.target == "knob":
            steps = (self.knob_steps[t.index] if t.index < len(self.knob_steps) else 0) or KNOB_STEPS
            units = turns * steps * (FINE_KNOB if fine else 1.0)
            kind = shm.EV_KNOB
        else:
            units = turns * shm.TICKS_PER_TURN * (FINE_RING if fine else 1.0)
            kind = shm.EV_ENC
        t.acc += units
        whole = math.trunc(t.acc + math.copysign(1e-9, t.acc))  # toward 0 (the remainder keeps its sign),
        # a float's 0.99999... a whole one
        if whole == 0:
            return
        t.acc -= whole
        self._queue(kind, t.index, whole, shm.EV_F_FINE if fine else 0, t.finger, time_ns)

    def _queue(self, kind: int, index: int, value: int, flags: int, finger: int, time_ns) -> None:
        """A turn for the frame's event (flush): added to the one pending."""
        key = (kind, index)
        p = self._pending.get(key)
        if p is not None and p[1] != flags:
            self._send(key)  # the fine state changed within a frame: what came before goes first
            p = None
        if p is None:
            self._pending[key] = [value, flags, finger, time_ns]
        else:
            p[0] += value
            p[2], p[3] = finger, time_ns

    def _lift(self, touch_id: int, time_ns) -> None:
        t = self._touches.pop(touch_id)
        if t.target == "button":
            n = self._buttons.get(t.index, 0) - 1
            if n > 0:
                self._buttons[t.index] = n
            else:
                self._buttons.pop(t.index, None)
                self.emit(shm.EV_BUTTON, t.index, 0, t.finger, 0, time_ns)
        elif t.target == "ring_key":
            n = self._ring_keys.get(t.index, 0) - 1
            if n > 0:
                self._ring_keys[t.index] = n
            else:
                self._ring_keys.pop(t.index, None)
                self.emit(shm.EV_ENC_KEY, t.index, 0, t.finger, 0, time_ns)
        self.revision += 1

    def _send(self, key) -> None:
        value, flags, finger, time_ns = self._pending.pop(key)
        if value == 0:
            return
        kind, index = key
        positions = self.knob_position if kind == shm.EV_KNOB else self.ring_position
        positions[index] = positions.get(index, 0) + value
        self.revision += 1
        self.emit(kind, index, value, finger, flags, time_ns)

    def flush(self) -> None:
        """The frame's turns: one event per knob and ring."""
        for key in list(self._pending):
            self._send(key)
