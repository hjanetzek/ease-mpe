# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""Where the parts of a client's surface go in the combined view (doc/CONTROL_SURFACE_PLAN.md
§2 "Both on one screen", §10): the grid, the display (norns' screen), the buttons and knobs (K1-K3,
E1-E3) and the arc's rings, in a view of w x h pixels. Qt-free: the same rects place the QML
items (RemoteSurface.qml) and hit-test the touches (surface_parts.Parts, also the native
engine's samples).

The parts that are there (the client's features, the user's switches) decide:

- only the grid: it fills the view as before (square keys, letterboxed);
- with the display or the controls, a **strip** holds them in norns' order: the first knob and
  button (E1, K1) left of the screen, the others (E2 E3 over K2 K3) right of it. The strip lies
  on top of the grid ("top": the screen, the controls and the rings in one row) or left of it
  ("side": the screen on top, the controls under it, the rings under those, two a row);
- the arc's rings go into the strip, in a column right of the grid or in a row under it.

Every arrangement is tried; the one whose grid keys are the largest wins (the grid is the
playing surface), and among those, the larger screen and rings. The strip grows into what the
grid can't use (a 16 x 16 grid on a landscape screen leaves width: a side strip with a large
screen), never below the touch minimum. Without a grid the parts share the whole view. Portrait
views come out stacked (a top strip, the grid, the rings under it).

The grid's rect is its key area exactly (cols x rows keys of a whole pixel size, as
RemoteGrid.qml computes it), so a touch normalised to it (the native transform's grid rect)
maps back to the view: ``key`` (the grid's key area, else the whole view).
"""

import math
from dataclasses import dataclass, field

MIN_CONTROL = 52
"""The least control cell (a knob or a button with its name) in px: about a finger."""
MIN_SCREEN = 64
"""The least screen height in px (norns' 64 pixels at 1x)."""
MIN_RING = 96
"""The least ring cell in px (a circular drag needs some room)."""
RING_LABEL = 18
"""The room under a ring for its name."""
MARGIN = 6
"""Between the parts."""
KNOB_SCALE = 0.78
"""A knob's diameter in its cell."""
BUTTON_SCALE = 0.56
"""A button's diameter in its cell (norns' keys are smaller than its encoders)."""
STRIP_CAP = 0.5
"""The strip takes at most this much of the view's height (top) or width (side)."""
STRIP_SHARE = 0.27
"""The strip's share of the view's height (top) it gets even when the grid could use it (the
screen stays readable); more when the grid can't use it."""
SIDE_SHARE = 0.3
"""The same for a side strip, of the width."""


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h

    def dict(self) -> dict:
        return {"x": self.x, "y": self.y, "width": self.w, "height": self.h}


@dataclass(frozen=True)
class Circle:
    x: float  # the centre
    y: float
    r: float

    def distance(self, px: float, py: float) -> float:
        return math.hypot(px - self.x, py - self.y)

    def dict(self) -> dict:
        return {"cx": self.x, "cy": self.y, "r": self.r, "x": self.x - self.r, "y": self.y - self.r,
                "size": 2 * self.r}


@dataclass(frozen=True)
class Mins:
    """The least sizes a layout keeps (smaller for a view too small for MIN_*)."""
    control: float = MIN_CONTROL
    screen: float = MIN_SCREEN
    ring: float = MIN_RING


@dataclass(frozen=True)
class Parts:
    """What the view shows: grid (cols, rows) or None, the screen's aspect (width / height) or
    None, the buttons, knobs and rings."""
    grid: tuple[int, int] | None = (16, 8)
    screen: float | None = None
    buttons: int = 0
    knobs: int = 0
    rings: int = 0


@dataclass
class Layout:
    width: float
    height: float
    key: Rect
    """The touches' normalisation rect: the grid's key area, else the whole view."""
    grid: Rect | None = None
    key_size: int = 0
    screen: Rect | None = None
    controls: Rect | None = None
    """The buttons' and knobs' strip area (a finger resting there makes the knobs fine)."""
    buttons: list[Circle] = field(default_factory=list)
    knobs: list[Circle] = field(default_factory=list)
    arc: Rect | None = None
    """The rings' area (a finger resting there makes the rings fine)."""
    rings: list[Circle] = field(default_factory=list)
    arrangement: str = "grid"
    """grid (only the grid), grid_arc (the grid and the rings), top, side (a strip with the
    screen and the controls), parts (no grid)."""

    def dict(self) -> dict:
        """For QML: rects as {x, y, width, height}, circles as {cx, cy, r, x, y, size}."""
        def r(v):
            return v.dict() if v is not None else None
        return {"width": self.width, "height": self.height, "key": r(self.key), "grid": r(self.grid),
                "keySize": self.key_size, "screen": r(self.screen), "controls": r(self.controls),
                "buttons": [c.dict() for c in self.buttons], "knobs": [c.dict() for c in self.knobs],
                "arc": r(self.arc), "rings": [c.dict() for c in self.rings], "arrangement": self.arrangement}


def _keys(area: Rect, cols: int, rows: int) -> tuple[Rect, int]:
    """The key area of cols x rows square keys of a whole pixel size, centred in area (on whole
    pixels, as RemoteGrid's anchors.centerIn)."""
    k = max(1, math.floor(min(area.w / cols, area.h / rows)))
    w, h = k * cols, k * rows
    return Rect(area.x + round((area.w - w) / 2), area.y + round((area.h - h) / 2), w, h), k


def _cluster_columns(p: Parts) -> tuple[int, int]:
    """(rows, columns right of the screen) of the controls: the first knob and button left of
    the screen, the others right of it (norns: E1 K1 | screen | E2 E3 over K2 K3)."""
    rows = (1 if p.knobs else 0) + (1 if p.buttons else 0)
    right = max(p.knobs - 1, p.buttons - 1, 0)
    return rows, right


def _place_controls(p: Parts, left: Rect | None, right: Rect | None, u: float) -> tuple[list, list]:
    """The knobs and buttons in their cells: row 0 the knobs, row 1 the buttons; the first of
    each in left, the rest in right."""
    knobs, buttons = [], []
    rows = []
    if p.knobs:
        rows.append(("knob", p.knobs))
    if p.buttons:
        rows.append(("button", p.buttons))
    for row, (kind, n) in enumerate(rows):
        out = knobs if kind == "knob" else buttons
        scale = KNOB_SCALE if kind == "knob" else BUTTON_SCALE
        for i in range(n):
            area, col = (left, 0) if i == 0 else (right, i - 1)
            if area is None:
                continue
            cx = area.x + (col + 0.5) * u
            cy = area.y + (row + 0.5) * u
            out.append(Circle(cx, cy, u * scale / 2))
    return knobs, buttons


def _ring_cells(area: Rect, n: int, columns: int) -> list[Circle]:
    """n rings in area, columns a row, each in a square cell with its name under it."""
    rows = math.ceil(n / columns)
    cw, ch = area.w / columns, area.h / rows
    d = max(8.0, min(cw, ch - RING_LABEL) - MARGIN)
    out = []
    for i in range(n):
        c, r = i % columns, i // columns
        cx = area.x + (c + 0.5) * cw
        cy = area.y + r * ch + (ch - RING_LABEL) / 2
        out.append(Circle(cx, cy, d / 2))
    return out


def _rings_outside(grid_area: Rect, p: Parts, where: str, m: "Mins") -> tuple[Rect, Rect | None]:
    """The grid's area less the rings' (a column right of it, or a row under it), and theirs."""
    n = p.rings
    if not n or where == "strip":
        return grid_area, None
    if where == "right":
        cell = min(grid_area.h / n, grid_area.w * 0.3)
        if p.grid:
            # as wide as the grid leaves, at least a ring
            cols, rows = p.grid
            k = min((grid_area.w - m.ring) / cols, grid_area.h / rows)
            cell = max(m.ring, min(grid_area.h / n, grid_area.w - k * cols))
        cell = min(cell, grid_area.w)
        arc = Rect(grid_area.x + grid_area.w - cell, grid_area.y, cell, grid_area.h)
        return Rect(grid_area.x, grid_area.y, grid_area.w - cell - MARGIN, grid_area.h), arc
    cell = min(grid_area.w / n, grid_area.h * 0.3)
    if p.grid:
        cols, rows = p.grid
        k = min(grid_area.w / cols, (grid_area.h - m.ring) / rows)
        cell = max(m.ring, min(grid_area.w / n, grid_area.h - k * rows))
    cell = min(cell, grid_area.h)
    arc = Rect(grid_area.x, grid_area.y + grid_area.h - cell, grid_area.w, cell)
    return Rect(grid_area.x, grid_area.y, grid_area.w, grid_area.h - cell - MARGIN), arc


def _grid_key(area: Rect, grid) -> float:
    if grid is None:
        return 0.0
    cols, rows = grid
    return max(0.0, min(area.w / cols, area.h / rows))


def _top(w: float, h: float, p: Parts, rings_at: str, m: "Mins") -> Layout | None:
    rows, right = _cluster_columns(p)
    a = p.screen or 0.0
    controls = rows > 0
    has_screen = p.screen is not None
    strip_rings = p.rings if rings_at == "strip" else 0

    def strip_width(t):
        u = t / rows if controls else 0.0
        return (u * (1 + right) if controls else 0.0) + a * t + strip_rings * m.ring

    t_min = max(rows * m.control if controls else 0, m.screen if has_screen else 0,
                m.ring if strip_rings else 0)
    if not (t_min > 0):
        return None
    t_cap = h * STRIP_CAP if p.grid else h
    # the widest the strip may be: as tall as the width allows
    per_t = (1 + right) / rows if controls else 0.0
    t_fit = (w - strip_rings * m.ring - 2 * MARGIN) / max(1e-9, per_t + a) if (per_t + a) > 0 else t_cap
    t_cap = min(t_cap, t_fit)
    if t_cap < t_min:
        return None
    if p.grid:
        cols, grows = p.grid
        t_pref = min(t_cap, max(t_min, h * STRIP_SHARE))
        area0 = Rect(0, t_pref + MARGIN, w, h - t_pref - MARGIN)
        g0, _ = _rings_outside(area0, p, rings_at, m)
        k = _grid_key(g0, p.grid)
        t = h - MARGIN - grows * k - (h - MARGIN - t_pref - g0.h if rings_at == "below" else 0)
        t = min(t_cap, max(t_pref, t))
    else:
        t = t_cap
    t = math.floor(t)
    u = t / rows if controls else 0.0
    x = 0.0
    left = right_area = None
    if controls:
        left = Rect(x, 0, u, t)
        x += u
    screen = None
    if has_screen:
        x += MARGIN if controls else 0
        screen = Rect(x, 0, a * t, t)
        x += a * t + MARGIN
    if controls and right:
        right_area = Rect(x, 0, right * u, t)
        x += right * u
    knobs, buttons = _place_controls(p, left, right_area, u)
    ctrl = Rect(0, 0, x, t) if controls else None
    arc = None
    rings: list[Circle] = []
    if strip_rings:
        room = w - x - MARGIN
        cell = min(t, room / p.rings)
        if cell < m.ring:
            return None
        arc = Rect(w - cell * p.rings, 0, cell * p.rings, t)
        rings = _ring_cells(arc, p.rings, p.rings)
    # the strip's parts centred in the width when there is room left
    used = (arc.x + arc.w - x if arc else 0) + x
    shift = max(0.0, (w - used) / 2) if not strip_rings else 0.0
    if shift:
        screen = _shift(screen, shift)
        ctrl = _shift(ctrl, shift)
        knobs = [Circle(c.x + shift, c.y, c.r) for c in knobs]
        buttons = [Circle(c.x + shift, c.y, c.r) for c in buttons]
    grid = None
    key = Rect(0, 0, w, h)
    k = 0
    rest = Rect(0, t + MARGIN, w, h - t - MARGIN)
    area, outside = _rings_outside(rest, p, rings_at, m)
    if outside is not None:
        arc = outside
        rings = _ring_cells(outside, p.rings, 1 if rings_at == "right" else p.rings)
        if min(c.r for c in rings) * 2 < m.ring * 0.6:
            return None
    if p.grid:
        cols, grows = p.grid
        grid, k = _keys(area, cols, grows)
        grid = Rect(grid.x, area.y, grid.w, grid.h)  # under the strip
        key = grid
        if outside is not None and rings_at == "below":  # the rings right under the grid
            dy = grid.y + grid.h + MARGIN - arc.y
            arc = _shift_y(arc, dy)
            rings = [Circle(c.x, c.y + dy, c.r) for c in rings]
    lay = Layout(w, h, key, grid, k, screen, ctrl, buttons, knobs, arc, rings, "top")
    if grid is not None and rings_at in ("strip", "below"):  # the stack centred in the height
        bottom = arc.y + arc.h if rings_at == "below" else grid.y + grid.h
        _move(lay, 0, max(0, round((h - bottom) / 2)))
    return lay


def _side(w: float, h: float, p: Parts, rings_at: str, m: "Mins") -> Layout | None:
    rows, right = _cluster_columns(p)
    a = p.screen or 0.0
    controls = rows > 0
    has_screen = p.screen is not None
    strip_rings = p.rings if rings_at == "strip" else 0
    ring_rows = math.ceil(strip_rings / 2)
    cols_c = 1 + right if controls else 0

    def height(s):  # the strip's content height at width s (as placed below)
        hh = s / a + MARGIN if has_screen else 0.0
        u = s / cols_c if controls else 0.0
        return hh + (rows * u + MARGIN if controls else 0) + ring_rows * (s / 2 + RING_LABEL)

    s_min = max(cols_c * m.control if controls else 0, m.screen * a if has_screen else 0,
                2 * m.ring if strip_rings else 0)
    if not (s_min > 0):
        return None
    s_cap = w * STRIP_CAP if p.grid else w
    # as wide as the height allows
    lo, hi = 0.0, s_cap
    for _ in range(40):
        mid = (lo + hi) / 2
        if height(mid) <= h:
            lo = mid
        else:
            hi = mid
    s_cap = min(s_cap, lo)
    if s_cap < s_min:
        return None
    if p.grid:
        cols, grows = p.grid
        s_pref = min(s_cap, max(s_min, w * SIDE_SHARE))
        area0 = Rect(s_pref + MARGIN, 0, w - s_pref - MARGIN, h)
        g0, _ = _rings_outside(area0, p, rings_at, m)
        k = _grid_key(g0, p.grid)
        s = w - MARGIN - cols * k - (w - MARGIN - s_pref - g0.w if rings_at == "right" else 0)
        s = min(s_cap, max(s_pref, s))
    else:
        s = s_cap
    s = math.floor(s)
    y = 0.0
    screen = None
    if has_screen:
        screen = Rect(0, 0, s, s / a)
        y = s / a + MARGIN
    knobs = buttons = []
    ctrl = None
    if controls:
        u = s / cols_c
        left = Rect(0, y, u, rows * u)
        right_area = Rect(u, y, right * u, rows * u) if right else None
        knobs, buttons = _place_controls(p, left, right_area, u)
        ctrl = Rect(0, y, s, rows * u)
        y += rows * u + MARGIN
    arc = None
    rings: list[Circle] = []
    if strip_rings:
        arc = Rect(0, y, s, ring_rows * (s / 2 + RING_LABEL))
        rings = _ring_cells(arc, p.rings, 2)
    grid = None
    key = Rect(0, 0, w, h)
    k = 0
    rest = Rect(s + MARGIN, 0, w - s - MARGIN, h)
    area, outside = _rings_outside(rest, p, rings_at, m)
    if outside is not None:
        arc = outside
        rings = _ring_cells(outside, p.rings, 1 if rings_at == "right" else p.rings)
        if min(c.r for c in rings) * 2 < m.ring * 0.6:
            return None
    if p.grid:
        cols, grows = p.grid
        grid, k = _keys(area, cols, grows)
        grid = Rect(area.x, grid.y, grid.w, grid.h)  # next to the strip
        key = grid
        if outside is not None and rings_at == "right":  # the rings right of the grid
            dx = grid.x + grid.w + MARGIN - arc.x
            arc = _shift(arc, dx)
            rings = [Circle(c.x + dx, c.y, c.r) for c in rings]
    lay = Layout(w, h, key, grid, k, screen, ctrl, buttons, knobs, arc, rings, "side")
    if grid is not None and rings_at in ("strip", "right"):  # the row centred in the width
        right_end = arc.x + arc.w if rings_at == "right" else grid.x + grid.w
        _move(lay, max(0, round((w - right_end) / 2)), 0)
    if ctrl is not None or screen is not None:  # the strip's content centred in its height
        bottom = max(r.y + r.h for r in (screen, ctrl, arc if strip_rings else None) if r is not None)
        dy = max(0, round((h - bottom) / 2))
        lay.screen, lay.controls = _shift_y(lay.screen, dy), _shift_y(lay.controls, dy)
        lay.knobs = [Circle(c.x, c.y + dy, c.r) for c in lay.knobs]
        lay.buttons = [Circle(c.x, c.y + dy, c.r) for c in lay.buttons]
        if strip_rings:
            lay.arc = _shift_y(lay.arc, dy)
            lay.rings = [Circle(c.x, c.y + dy, c.r) for c in lay.rings]
    return lay


def _shift(r: Rect | None, dx: float) -> Rect | None:
    return None if r is None else Rect(r.x + dx, r.y, r.w, r.h)


def _shift_y(r: Rect | None, dy: float) -> Rect | None:
    return None if r is None else Rect(r.x, r.y + dy, r.w, r.h)


def _move(lay: Layout, dx: float, dy: float) -> None:
    """Every part by (dx, dy)."""
    def m(r):
        return None if r is None else Rect(r.x + dx, r.y + dy, r.w, r.h)

    def c(lst):
        return [Circle(v.x + dx, v.y + dy, v.r) for v in lst]
    lay.grid, lay.screen, lay.controls, lay.arc = m(lay.grid), m(lay.screen), m(lay.controls), m(lay.arc)
    lay.key = m(lay.key) if lay.grid is not None else lay.key
    lay.buttons, lay.knobs, lay.rings = c(lay.buttons), c(lay.knobs), c(lay.rings)


def _score(lay: Layout) -> float:
    """The grid's keys first; then the screen and the rings (a key size step is worth a lot)."""
    screen = lay.screen.h if lay.screen else 0.0
    ring = 2 * min(c.r for c in lay.rings) if lay.rings else 0.0
    knob = 2 * min(c.r for c in lay.knobs) if lay.knobs else 0.0
    return lay.key_size * 8 + screen * 0.5 + ring * 0.3 + knob * 0.2


def layout(width: float, height: float, parts: Parts) -> Layout:
    """The view's layout (see the module's doc)."""
    w, h = max(1.0, float(width)), max(1.0, float(height))
    full = Rect(0, 0, w, h)
    if parts.screen is None and not parts.buttons and not parts.knobs and not parts.rings:
        if parts.grid is None:
            return Layout(w, h, full, arrangement="parts")
        cols, rows = parts.grid
        grid, k = _keys(full, cols, rows)
        return Layout(w, h, grid, grid, k, arrangement="grid")
    if parts.screen is None and not parts.buttons and not parts.knobs:
        # the grid and the arc
        if parts.grid is None:
            arc = full
            cols = parts.rings if w >= h else 1
            return Layout(w, h, full, None, 0, None, None, [], [], arc, _ring_cells(arc, parts.rings, cols), "parts")
        options = []
        for at in ("right", "below"):
            area, arc = _rings_outside(full, parts, at, Mins())
            rings = _ring_cells(arc, parts.rings, 1 if at == "right" else parts.rings)
            grid, k = _keys(area, *parts.grid)
            options.append(Layout(w, h, grid, grid, k, None, None, [], [], arc, rings, "grid_arc"))
        return max(options, key=_score)
    candidates = []
    placements = ("strip", "right", "below") if parts.rings else ("strip",)
    for f in (1.0, 0.75, 0.5, 0.3, 0.15):  # a view too small for the minimums: smaller ones
        m = Mins(MIN_CONTROL * f, MIN_SCREEN * f, MIN_RING * f)
        for at in placements:
            for make in (_top, _side):
                lay = make(w, h, parts, at, m)
                if lay is not None:
                    candidates.append(lay)
        if candidates:
            break
    if not candidates:
        cols, rows = parts.grid or (1, 1)
        grid, k = _keys(full, cols, rows)
        return Layout(w, h, grid if parts.grid else full, grid if parts.grid else None, k, arrangement="grid")
    best = max(candidates, key=_score)
    if parts.grid is None:
        best.arrangement = "parts"
    return best
