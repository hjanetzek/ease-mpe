# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The remote grid's host side (doc/CONTROL_SURFACE_PLAN.md, phase 2), Qt-free: finds a client's
surface file, claims it, keeps the presence, reads the LED and label blocks when they change and
turns touches into key events.

``GridHost`` is driven from one thread (the UI's, or the headless loop's):

- ``tick()`` at the frame rate (the bridge's 16 ms timer): the scan (once a second while it has
  no client, and to notice a restarted client: the file replaced), the claim, the host's
  heartbeat (every 250 ms), the client's (a lapse of 2 s: "waiting for <client>…"; at once when
  its process is gone: ``kill(client_pid, 0)`` gives ESRCH), the size offer; True when what
  ``info()`` says changed;
- ``frame()``: the grid and labels blocks copied when their seq moved (one load per block
  otherwise); which changed;
- ``touch(kind, id, x, y, ...)``: a touch in the key area's coordinates (0..1, y from the top) →
  EV_KEY down / up (and EV_KEY_MOVE when the client asks), the held block before each event;
  ``flush()`` wakes the client after a frame's touches.

The other parts (version 1.1, the combined view): the arc's rings, the buttons and knobs and the
display. ``frame_parts()`` copies the arc, controls and display blocks when they moved (the display
when its frame counter moved and it is shown); ``set_view(w, h)`` and ``set_show(...)`` (the
user's switches: display, controls, arc) lay the view out (surface_layout: ``layout``,
``layout_revision``). A touch is the grid's when it lands in the key area (and the client has a
grid), else the other parts' (surface_parts.Parts: buttons, knobs, rings; in the view's pixels,
mapped back from the key area's coordinates through ``layout.key``); its moves and its lift
follow it there. The parts' events go to the ring as the grid's do, or, while the native engine
has the ring, to the engine (``easempe_remote_grid_post``): one producer either way. The host
flags: ``*_PLUGGED`` for what the client offers (GRID, ARC, BUTTONS, KNOBS, DISPLAY), ``*_VISIBLE``
while it is shown (the grid visible, the user's switch on).

The control socket (control.py, README "Control socket"): ``key_point`` and ``view_point`` give
the touch point of a key (the client's x, y) and of a point of the view (its pixels), for
``touch`` as a finger's; ``press`` and ``turn`` hold the buttons and ring keys and turn the knobs
and rings without a finger (surface_parts.Parts.press / turn: the parts' writer, the engine's
post while it has the ring), after ``check_part`` (SurfaceError: not offered, hidden, out of
range); ``dump()`` is the surface's state (the client, the held keys and buttons, the LED levels
read now, the display's frame number, the layout).

Sliding (``slide``, the default): a finger that moves onto another key releases the one it held
and presses the one it entered (painting steps, runs). Without it a finger keeps its key until it
lifts (no accidental steps when it rolls; may suit small screens). Either way a key is down while
at least one finger holds it: one down for the first, one up for the last.

The native engine (phase 3, ``set_native``): while a client is claimed and alive, the engine's
thread writes the key events (``easempe_set_remote_grid``: the same rules in C, at the touch's
time, no Python on the path) and this host writes none: the ring has one producer. The hand-over:
this host's keys go up (EV_RESET) and the engine gets the memory; back (no engine, the client
lapsed or gone, another client, the grid off) the engine lets go of the memory (its keys up) and
``sync`` waits for that before this host writes again. Meanwhile ``touch`` (mouse, Qt touches,
scripts) posts the touches to the engine, and ``samples`` (the engine's touch samples, the
instrument's ``grid_samples``) follows the touches the engine took, for the markers
(``touches()``) and ``held()``.
"""

import errno
import math
import os
from dataclasses import dataclass, field

from . import expression as ex
from . import surface_shm as shm
from .surface_layout import Layout, Parts as LayoutParts, layout as make_layout
from .surface_parts import Parts
from .touch import CANCEL, DOWN, MOVE, UP

SCAN_MS = 1000
"""The surface directory scanned this often (no client, or watching for a restarted one)."""
DEFAULT_SIZE = (16, 8)
"""Shown before the client says anything."""

HEADLESS_VIEW = (1280.0, 800.0)
"""The view laid out without a window (--no-gui): the parts have their places as in a window of
this size, so scripted touches and the control socket reach them."""

STATE_NAMES = {shm.STARTING: "STARTING", shm.READY: "READY", shm.STOPPED: "STOPPED"}
FEATURE_NAMES = (("grid", shm.F_GRID), ("arc", shm.F_ARC), ("labels", shm.F_LABELS), ("buttons", shm.F_BUTTONS),
                 ("knobs", shm.F_KNOBS), ("display", shm.F_DISPLAY))
PARTS = {
    # part: (what the client offers, the user's switch, the layout's list, the first one's name)
    "button": ("buttons", "controls", "buttons", "K1"),
    "knob": ("knobs", "controls", "knobs", "E1"),
    "ring": ("arc", "arc", "rings", "the first ring"),
    "ring_key": ("arc", "arc", "rings", "the first ring's key"),
}
"""The parts the control socket presses and turns (``check_part``)."""


class SurfaceError(ValueError):
    """The control socket's request can't reach the surface (no client, a part not offered or
    hidden, an index out of range); the text says why."""


# The host's state (info()["status"])
OFF = "off"            # not active (another surface is shown)
SEARCHING = "searching"  # no client file (or none that matches the choice)
TAKEN = "taken"        # the chosen client has another host
WAITING = "waiting"    # claimed, but its heartbeat lapsed (the client stopped or hangs)
READY = "ready"        # claimed and alive


def parse_size(text: str) -> tuple[int, int] | None:
    """"16x8" as (16, 8); "auto" (or empty) None."""
    text = str(text).strip().lower()
    if text in ("", "auto"):
        return None
    cols, sep, rows = text.partition("x")
    if not sep:
        raise ValueError(f"grid size {text!r}: COLSxROWS or auto")
    cols, rows = int(cols), int(rows)
    if not (1 <= cols <= shm.GRID_COLS and 1 <= rows <= shm.GRID_ROWS):
        raise ValueError(f"grid size {text!r}: at most {shm.GRID_COLS}x{shm.GRID_ROWS}")
    return cols, rows


def client_label(name: str, instance: int) -> str:
    return f"{name}-{instance}"


def matches(choice: str, name: str, instance: int) -> bool:
    """A --grid-client choice: auto (any), NAME (any instance) or NAME-N."""
    if choice in ("", "auto"):
        return True
    return choice == name or choice == client_label(name, instance)


@dataclass
class _Touch:
    finger: int
    key: tuple[int, int] | None
    x: float
    y: float
    zf: ex.ZFollower = field(default_factory=ex.ZFollower)


class GridHost:
    def __init__(self, directory: str | None = None, choice: str = "auto", slide: bool = True,
                 size: str = "auto", name: str = "ease-mpe", clock=shm.now_ms):
        self.directory = directory
        """The surface directory (None: surface_shm.surface_dir(), $EASEMPE_SURFACE_DIR or
        $XDG_RUNTIME_DIR/ease-mpe)."""
        self.choice = choice
        self.slide = slide
        self.size = parse_size(size)
        self.name = name
        self.clock = clock
        self.settings = None
        """The instrument's settings for z (the Z mapping's source, range and curve; None: no z)."""
        self.host: shm.Host | None = None
        self.active = False
        self.visible = False
        self.status = OFF
        self.clients: list[str] = []
        """The scanned clients' labels (name-instance), alive ones."""
        self.client: dict = {}
        self.grid: shm.Grid | None = None
        self.labels: shm.Labels | None = None
        self._grid_seq = None
        self._labels_seq = None
        self._inode = None
        self._alive = False
        self._last_scan = None
        self._last_beat = None
        self._touches: dict[int, _Touch] = {}
        self._count: dict[tuple[int, int], int] = {}
        self._wake = False
        self.events_pushed = 0
        self.touch_revision = 0
        self.native = None
        """The native engine (native.NativeEngine) the event writing goes to (set_native)."""
        self._owner = False
        self._native_sent = None
        self._native_pos: dict[tuple[bool, int], tuple[float, float]] = {}
        # the other parts (1.1)
        self.arc: shm.Arc | None = None
        self.controls: shm.Controls | None = None
        self.display_info: shm.DisplayInfo | None = None
        self.display: tuple[int, bytes] | None = None
        """The latest display frame read: (frame number, bytes)."""
        self._arc_seq = self._controls_seq = self._display_seq = None
        self._display_frame = None
        self.show = {"display": True, "controls": True, "arc": True}
        """The user's switches: the parts shown when the client offers them."""
        self.view: tuple[float, float] | None = None
        self.layout: Layout | None = None
        self.layout_revision = 0
        self._layout_parts = None
        self.parts = Parts(self._part_event)
        self._offer_seen = None
        self._routes: dict[int, str] = {}
        self._sample_routes: dict[tuple[bool, int], str] = {}

    # -- the client

    def set_active(self, on: bool) -> bool:
        """Look for a client and claim it (on), or release the claim (off). True: changed."""
        on = bool(on)
        if on == self.active:
            return False
        self.active = on
        if on:
            self.status = SEARCHING
            self._last_scan = None
            self.tick()
        else:
            self._detach()
            self.status = OFF
        return True

    def set_choice(self, choice: str) -> None:
        choice = choice or "auto"
        if choice == self.choice:
            return
        self.choice = choice
        if self.host is not None and not matches(choice, self.client.get("name", ""),
                                                 self.client.get("instance", -1)):
            self._detach()
            self.status = SEARCHING
        self._last_scan = None

    def set_slide(self, on: bool) -> None:
        self.slide = bool(on)
        self._sync_native()

    def set_size(self, size: str) -> None:
        self.size = parse_size(size)
        self._offer()
        self._sync_native()

    def set_visible(self, on: bool) -> None:
        """The grid is shown now (GRID_VISIBLE); hidden: every key up."""
        on = bool(on)
        if on == self.visible:
            return
        self.visible = on
        if not on:
            self.release_all()
            self.flush()
        self._flags()

    def close(self) -> None:
        self.set_active(False)

    def tick(self) -> bool:
        """Presence and discovery (call it at the frame rate). True when info() changed."""
        if not self.active:
            return False
        now = self.clock()
        before = (self.status, self.clients, self.client.get("id"), self.client.get("title"),
                  self.client.get("grid"), self.client.get("state"), self.client.get("features"))
        scan_due = self._last_scan is None or now - self._last_scan >= SCAN_MS
        if scan_due:
            self._last_scan = now
            self._scan()
        if self.host is not None:
            if self._last_beat is None or now - self._last_beat >= shm.HEARTBEAT_MS:
                self._last_beat = now
                self.host.heartbeat()
            self.client = self.host.client
            alive = self.host.client_alive() and not self._client_exited()
            if alive != self._alive:
                self._alive = alive
                if not alive:
                    self.release_all()  # the client is gone: nothing stays held
                    self.flush()
                self._flags()
            self.status = READY if alive else WAITING
            self._offer()
            if (self.features, self.client.get("arc")) != self._offer_seen:
                self._offer_seen = (self.features, self.client.get("arc"))
                self._relayout()
                self._flags()
        self._sync_native()
        return before != (self.status, self.clients, self.client.get("id"), self.client.get("title"),
                          self.client.get("grid"), self.client.get("state"), self.client.get("features"))

    def _scan(self) -> None:
        found = shm.scan(self.directory)
        self.clients = [client_label(name, instance) for _, name, instance, _ in found]
        if self.host is not None:
            if not self._replaced():
                if self._alive or self.choice not in ("", "auto"):
                    return
                # auto: a lapsed client gives way to another one that is alive
                if not any(path != self.host.path for path, *_ in found):
                    return
            self._detach()
        taken = False
        for path, name, instance, _ in found:
            if not matches(self.choice, name, instance):
                continue
            try:
                self._attach(path)
                return
            except OSError as e:
                if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                    taken = True
                continue
        self.status = TAKEN if taken else SEARCHING

    def _replaced(self) -> bool:
        """The client's file is gone or another one (a restarted client renamed a new one into
        place)."""
        try:
            return os.stat(self.host.path).st_ino != self._inode
        except OSError:
            return True

    def _attach(self, path: str) -> None:
        host = shm.Host.attach(path, self.name)
        self.host = host
        self._inode = os.fstat(host._fd).st_ino
        self._grid_seq = self._labels_seq = None
        self.grid = self.labels = None
        self._forget_parts()
        self._alive = host.client_alive() and not self._client_exited()
        self._last_beat = self.clock()
        self.client = host.client
        self.status = READY if self._alive else WAITING
        self._touches.clear()
        self._count.clear()
        self._relayout()
        self._flags()
        self._offer()
        host.wake()

    def _detach(self) -> None:
        if self.host is None:
            return
        self.release_all()
        if self._owner:
            self._take_back()  # before the memory goes
        self.flush()
        self.host.detach()
        self.host = None
        self._inode = None
        self._alive = False
        self.client = {}
        self.grid = self.labels = None
        self._grid_seq = self._labels_seq = None
        self._forget_parts()
        self._relayout()

    def _forget_parts(self) -> None:
        self.arc = self.controls = self.display_info = self.display = None
        self._arc_seq = self._controls_seq = self._display_seq = None
        self._display_frame = None
        self.parts.forget()

    def _client_exited(self) -> bool:
        """The client's process is gone (kill(pid, 0): ESRCH), so it lapsed now and not 2 s later
        (a client killed without an exit handler leaves READY and its last heartbeat). Only
        this side: a reused pid could make a dead client look alive, so the heartbeat stays
        what says "alive"; EPERM (another user's process) and pid 0 count as alive."""
        pid = self.host.s.header.client_pid
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False

    def _flags(self) -> None:
        """PLUGGED for what the client offers (while active), VISIBLE for what is shown now (the
        grid visible, the client alive, the user's switch on)."""
        if self.host is None:
            return
        offer = self.offered()
        shown = self.visible and self._alive
        flags = 0
        for part, plugged, visible in (("grid", shm.GRID_PLUGGED, shm.GRID_VISIBLE),
                                       ("arc", shm.ARC_PLUGGED, shm.ARC_VISIBLE),
                                       ("buttons", shm.BUTTONS_PLUGGED, shm.BUTTONS_VISIBLE),
                                       ("knobs", shm.KNOBS_PLUGGED, shm.KNOBS_VISIBLE),
                                       ("display", shm.DISPLAY_PLUGGED, shm.DISPLAY_VISIBLE)):
            if not (self.active and offer[part]):
                continue
            flags |= plugged
            switch = {"buttons": "controls", "knobs": "controls"}.get(part, part)
            if shown and self.show.get(switch, True):
                flags |= visible
        if self.host.s.header.host_flags != flags:
            self.host.set_flags(flags)

    @property
    def features(self) -> int:
        return self.client.get("features", 0) if self.client else 0

    def offered(self) -> dict:
        """What the client has: the grid (also before a client: the waiting grid), the arc (with
        rings: its block's or arc_wanted_rings), the buttons, the knobs, the display (its
        features)."""
        f = self.features
        return {"grid": not self.client or bool(f & shm.F_GRID), "arc": bool(f & shm.F_ARC) and self.rings() > 0,
                "buttons": bool(f & shm.F_BUTTONS), "knobs": bool(f & shm.F_KNOBS),
                "display": bool(f & shm.F_DISPLAY)}

    # -- the other parts and the view

    def set_view(self, width: float, height: float) -> None:
        """The combined view's size in px: the layout."""
        view = (float(width), float(height))
        if view != self.view:
            self.view = view
            self._relayout()

    def set_show(self, display: bool | None = None, controls: bool | None = None, arc: bool | None = None) -> None:
        """The user's switches; a part hidden lets go of what it holds (BUTTON up, ENC_KEY up)."""
        changed = False
        for part, on in (("display", display), ("controls", controls), ("arc", arc)):
            if on is None or bool(on) == self.show[part]:
                continue
            self.show[part] = bool(on)
            changed = True
            if not on and part != "display":
                self.parts.release(part)
        if changed:
            self.parts.flush()
            self.flush()
            self._relayout()
            self._flags()

    def rings(self) -> int:
        """The arc's rings shown: the arc block's, else what the client wants (1-4)."""
        if self.arc is not None and self.arc.rings:
            n = self.arc.rings
        else:
            n = self.client.get("arc", 0) if self.client else 0
        return max(0, min(shm.RINGS, n))

    def _layout_spec(self) -> LayoutParts:
        offer = self.offered()
        c = self.controls
        screen = None
        if offer["display"] and self.show["display"]:
            info = self.display_info
            screen = info.width / info.height if info is not None and info.width > 0 and info.height > 0 else 2.0
        controls = self.show["controls"]
        buttons = len(c.buttons) if c is not None and offer["buttons"] and controls else 0
        knobs = len(c.knobs) if c is not None and offer["knobs"] and controls else 0
        rings = self.rings() if offer["arc"] and self.show["arc"] else 0  # offer: rings() > 0
        return LayoutParts(self.shape if offer["grid"] else None, screen, buttons, knobs, rings)

    def _relayout(self) -> None:
        p = self.parts
        p.show_controls, p.show_arc = self.show["controls"], self.show["arc"]
        p.knob_steps = [k.steps for k in self.controls.knobs] if self.controls is not None else []
        spec = self._layout_spec()
        if self.view is None:
            lay = None
        elif (spec, self.view) == self._layout_parts:
            return
        else:
            lay = make_layout(self.view[0], self.view[1], spec)
        self._layout_parts = (spec, self.view) if lay is not None else None
        self.layout = lay
        self.layout_revision += 1
        p.set_layout(lay)

    def frame_parts(self) -> set[str]:
        """The other parts' blocks copied when they moved: "arc", "controls", "display_info",
        "display" (a new frame; read only while the display is shown)."""
        h = self.host
        if h is None:
            return set()
        changed = set()
        offer = self.offered()
        for name, attr, read in (("arc", "_arc_seq", h.read_arc), ("controls", "_controls_seq", h.read_controls),
                                 ("display", "_display_seq", h.read_display_info)):
            seq = h.seq(name)
            if seq == getattr(self, attr) or seq & 1:
                continue
            value = read()
            if value is None:
                continue
            setattr(self, attr, value.seq)
            if name == "display":
                self.display_info = value
                changed.add("display_info")
            else:
                setattr(self, name, value)
                changed.add(name)
        if offer["display"] and self.show["display"]:
            frame = h.display_frame()
            if frame and frame != self._display_frame:
                got = h.read_display()
                if got is not None:
                    self._display_frame = got[0]
                    self.display = got
                    changed.add("display")
        if changed - {"display"}:
            self._relayout()
            self._flags()
        return changed

    def _parts_touch(self, kind, touch_id, x, y, time_us) -> None:
        lay = self.layout
        if lay is None or x is None or y is None:
            px = py = None
        else:
            px, py = lay.key.x + x * lay.key.w, lay.key.y + y * lay.key.h
        if px is None and kind == DOWN:
            return
        self.parts.touch(kind, touch_id, px, py, _ns(time_us))

    def _on_grid(self, x, y) -> bool:
        """A touch landing here is the grid's (the key area, the client has a grid)."""
        return x is not None and y is not None and self.offered()["grid"] and 0 <= x <= 1 and 0 <= y <= 1

    def _part_event(self, kind, index, value, finger, flags, time_ns) -> None:
        """A part's event (surface_parts.Parts.emit): to the engine while it has the ring, else
        into it here (the held buttons and ring keys first, as the engine does)."""
        if self.host is None or not self._alive:
            return
        if self._owner:
            self.native.remote_grid_post(kind, index, value, finger, flags, time_ns)
        else:
            h = self.host
            extra = {"touch": finger, "time_ns": time_ns}
            if kind == shm.EV_BUTTON:
                h.button(index, bool(value), **extra)
            elif kind == shm.EV_ENC_KEY:
                h.ring_key(index, bool(value), **extra)
            elif kind == shm.EV_KNOB:
                h.knob(index, value, fine=bool(flags & shm.EV_F_FINE), **extra)
            elif kind == shm.EV_ENC:
                h.turn(index, value, fine=bool(flags & shm.EV_F_FINE), **extra)
            self._wake = True
        self.events_pushed += 1

    def _offer(self) -> None:
        """The size the host shows: the user's (grid_size) or, auto, what the client wants."""
        if self.host is None:
            return
        size = self.size or self.wanted()
        if size is not None:
            h = self.host.s.header
            if (h.grid_request_cols, h.grid_request_rows) != size:
                self.host.request(grid=size)

    def wanted(self) -> tuple[int, int] | None:
        cols, rows = self.client.get("grid", (0, 0)) if self.client else (0, 0)
        if 1 <= cols <= shm.GRID_COLS and 1 <= rows <= shm.GRID_ROWS:
            return cols, rows
        return None

    @property
    def shape(self) -> tuple[int, int]:
        """The grid shown (cols, rows): the grid block's size (what the client draws), else what
        it wants, else the user's size, else 16 x 8."""
        g = self.grid
        if g is not None and 1 <= g.cols <= shm.GRID_COLS and 1 <= g.rows <= shm.GRID_ROWS:
            return g.cols, g.rows
        return self.wanted() or self.size or DEFAULT_SIZE

    def info(self) -> dict:
        c = self.client
        return {"status": self.status, "clients": list(self.clients), "client": c.get("name", ""),
                "instance": c.get("instance", 0), "title": c.get("title", ""),
                "label": client_label(c["name"], c["instance"]) if c else "", "choice": self.choice,
                "shape": self.shape, "request": self.size or self.wanted(),
                "state": c.get("state", shm.STOPPED),  # STARTING: usable, its controls may not respond yet
                "features": self.features}

    def status_text(self) -> str:
        """For people: "norns-0: ready", "waiting for norns-0…"."""
        label = self.info()["label"]
        if self.status == OFF:
            return "grid: off"
        if self.status == READY:
            return f"grid: {label}"
        if self.status == WAITING:
            return f"waiting for {label}…"
        if self.status == TAKEN:
            return f"{self.choice if self.choice != 'auto' else 'every client'}: taken by another host"
        return f"waiting for {'a client' if self.choice in ('', 'auto') else self.choice}…"

    # -- the control socket

    def _need_client(self) -> None:
        if self.host is None or not self._alive:
            raise SurfaceError(f"no client ({self.status_text()})")

    def key_point(self, x: int, y: int, fx: float = 0.5, fy: float = 0.5) -> tuple[float, float]:
        """The touch point (the key area's) of the client's key x, y (0-based, y from the top) at
        fx, fy inside it (0..1 from its left / top)."""
        self._need_client()
        if not self.offered()["grid"]:
            raise SurfaceError(f"{self.info()['label']} has no grid")
        cols, rows = self.shape
        if not (0 <= x < cols and 0 <= y < rows):
            raise SurfaceError(f"no key {x},{y}: the client's grid is {cols}x{rows}, x 0..{cols - 1}, "
                               f"y 0..{rows - 1} (from the top left)")
        return (x + fx) / cols, (y + fy) / rows

    def view_point(self, px: float, py: float) -> tuple[float, float]:
        """The touch point (the key area's) of a point of the view in its pixels (the layout's
        coordinates, as ``dump()["layout"]`` gives them): whatever part is there takes it."""
        lay = self.layout
        if lay is None:
            raise SurfaceError("no layout yet (the view has no size)")
        k = lay.key
        return (px - k.x) / k.w, (py - k.y) / k.h

    def check_part(self, part: str, index: int) -> None:
        """SurfaceError unless ``part`` (PARTS) ``index`` (0-based) is there to press or turn: a
        client alive, offering it, the user's switch on, the index in range."""
        offer, switch, attr, first = PARTS[part]
        self._need_client()
        noun = {"buttons": "buttons", "knobs": "knobs", "rings": "arc"}[attr]
        if not self.offered()[offer]:
            raise SurfaceError(f"{self.info()['label']} has no {noun}")
        if not self.show[switch]:
            raise SurfaceError(f"the {noun} {'is' if noun == 'arc' else 'are'} hidden (grid_{switch} off)")
        lay = self.layout
        if lay is None:
            raise SurfaceError("no layout yet (the view has no size)")
        n = len(getattr(lay, attr))
        what = part.replace("_", " ")
        if not 0 <= index < n:
            raise SurfaceError(f"no {what} {index}: {what}s 0..{n - 1} (0-based: {first} is 0)" if n else
                               f"no {what} {index}: none shown")

    def press(self, part: str, index: int, down: bool, time_ns: int | None = None) -> bool:
        """Hold or let go of a button or a ring's key ("button", "ring_key") without a finger;
        the event is written (or posted to the engine) now. False: no change (held already / not
        held by the control socket)."""
        if down:
            self.check_part(part, index)
        changed = self.parts.press(part, index, down, time_ns)
        self.flush()
        return changed

    def turn(self, part: str, index: int, value: int, fine: bool = False, time_ns: int | None = None) -> None:
        """Turn a knob by detents or a ring by ticks ("knob", "ring"; + clockwise) without a
        finger: one event, written (or posted to the engine) now."""
        self.check_part(part, index)
        if value:
            self.parts.turn(part, index, value, fine, time_ns)
        self.flush()

    def release_presses(self, time_ns: int | None = None) -> None:
        """The control socket's held buttons and ring keys up."""
        for part, index in self.parts.pressed():
            self.parts.press(part, index, False, time_ns)
        self.flush()

    def dump(self) -> dict:
        """The surface's state (the control socket's ``dump``): the client (name, instance, state,
        features), what it offers and what is shown, the held keys, buttons and ring keys (and
        which the control socket holds), the touches, the LED levels and the arc's rings read
        now (rows top first; [ring][led]), the knobs' and rings' positions sent, the display's
        frame number (the latest and the one read), the layout, who writes the events
        ("python" or "native") and the monotonic time now (ns)."""
        c = self.client
        h = self.host
        features = self.features
        out = {"status": self.status, "status_text": self.status_text(), "client": c.get("name", ""),
               "instance": c.get("instance", 0), "label": self.info()["label"], "title": c.get("title", ""),
               "state": STATE_NAMES.get(c.get("state"), "") if c else "",
               "features": [name for name, bit in FEATURE_NAMES if features & bit],
               "offered": self.offered(), "show": dict(self.show), "visible": self.visible,
               "writer": "native" if self._owner else "python", "events_pushed": self.events_pushed,
               "now_ns": shm.now_ns()}
        cols, rows = self.shape
        grid = (h.read_grid() if h is not None else None) or self.grid
        out["grid"] = {"cols": cols, "rows": rows, "seq": grid.seq if grid else None,
                       "intensity": grid.intensity if grid else None,
                       "levels": [[grid.level[y * shm.GRID_COLS + x] for x in range(cols)] for y in range(rows)]
                       if grid else None}
        out["held"] = {"keys": [list(k) for k in sorted(self.held())],
                       "buttons": [i for i in range(shm.BUTTONS) if self.parts.held_buttons() >> i & 1],
                       "ring_keys": [i for i in range(shm.RINGS) if self.parts.held_ring_keys() >> i & 1],
                       "control": [[part, index] for part, index in self.parts.pressed()]}
        out["touches"] = self.touches()
        out["parts_touches"] = self.parts.touching()
        arc = (h.read_arc() if h is not None else None) or self.arc
        n = min(shm.RINGS, arc.rings) if arc else 0
        out["arc"] = {"rings": n, "seq": arc.seq if arc else None, "intensity": arc.intensity if arc else None,
                      "levels": [list(arc.level[r * shm.RING_LEDS:(r + 1) * shm.RING_LEDS]) for r in range(n)]}
        ctl = self.controls
        out["knob_positions"] = [self.parts.knob_position.get(i, 0) for i in range(len(ctl.knobs) if ctl else 0)]
        out["ring_positions"] = [self.parts.ring_position.get(i, 0) for i in range(self.rings())]
        out["controls"] = {"buttons": [b.name for b in ctl.buttons] if ctl else [],
                           "knobs": [{"name": k.name, "steps": k.steps} for k in ctl.knobs] if ctl else []}
        info = self.display_info
        out["display"] = {"frame": h.display_frame() if h is not None else 0,
                          "read": self.display[0] if self.display else 0,
                          "format": info.format if info else None, "width": info.width if info else None,
                          "height": info.height if info else None}
        out["layout"] = self.layout.dict() if self.layout is not None else None
        return out

    # -- the blocks

    def frame(self) -> tuple[bool, bool]:
        """(grid changed, labels changed): the blocks copied when their seq moved."""
        h = self.host
        if h is None:
            return False, False
        grid = labels = False
        seq = h.seq("grid")
        if seq != self._grid_seq and not seq & 1:
            g = h.read_grid()
            if g is not None:
                self._grid_seq = g.seq
                self.grid = g
                grid = True
        seq = h.seq("labels")
        if seq != self._labels_seq and not seq & 1:
            lb = h.read_labels()
            if lb is not None:
                self._labels_seq = lb.seq
                self.labels = lb
                labels = True
        if grid:
            self._sync_native()  # the shape
            self._relayout()
        return grid, labels

    # -- the native engine

    def set_native(self, engine) -> None:
        """Hand the event writing to a native engine (None: this host writes). It takes it while
        a client is claimed and alive (the module's doc: the hand-over)."""
        if engine is not self.native and self._owner:
            self._take_back()
        self.native = engine
        self._sync_native()

    @property
    def native_writes(self) -> bool:
        """The native engine writes the key events now (this host writes none)."""
        return self._owner

    def _native_config(self) -> tuple:
        cols, rows = self.shape
        s = self.settings
        z = None if s is None or not ex.z_enabled(s) else (s.z_source, s.z_in_min, s.z_in_max, s.z_curve,
                                                           s.z_smooth)
        return self.host.addr, cols, rows, self.slide, z

    def _sync_native(self) -> None:
        """The engine writes while there is one and a live client; its config follows the shape,
        the slide and z."""
        engine = self.native
        if engine is None or engine.closed or self.host is None or not self._alive or not self.offered()["grid"]:
            if self._owner:
                self._take_back()
            return
        config = self._native_config()
        if self._owner and config == self._native_sent:
            return
        if not self._owner:
            self.release_all()  # this host's keys up: it writes until the engine has the memory
            self.flush()
        _, cols, rows, slide, z = config
        engine.set_remote_grid(self.host.addr, shm.SIZE, cols, rows, slide, self.settings if z else None)
        self._owner = True
        self._native_sent = config

    def _take_back(self) -> None:
        """The engine lets go of the memory (its keys up); after the sync it writes nothing and
        this host is the only writer again."""
        engine = self.native
        self._owner = False
        self._native_sent = None
        if engine is not None and not engine.closed:
            engine.set_remote_grid(None)
            engine.sync()  # the acknowledgement
        elif self.host is not None:
            self.host.reset()  # the engine went without letting go: its keys up here
            self.host.wake()
        self.parts.forget()  # the engine's release put them up
        if self._touches or self._count:
            self._touches.clear()
            self._count.clear()
            self.touch_revision += 1
        self._native_pos.clear()

    def samples(self, samples: list[dict]) -> None:
        """The native engine's touch samples (native.sample_dict; Instrument.grid_samples): those
        it took (``grid``) are followed without writing (the markers, ``held()``) while it writes;
        the others are touches for this host while it writes (the engine without a grid: phase 2's
        way)."""
        for smp in samples:
            key = (smp["device"], smp["id"])
            touch_id = smp["id"] + (1 << 20 if smp["device"] else 0)
            if smp["x"] is not None:
                self._native_pos[key] = (smp["x"], smp["y"])
            x, y = self._native_pos.get(key, (None, None))
            if smp["kind"] in (UP, CANCEL):
                self._native_pos.pop(key, None)
            if smp["device"]:
                # the device's touches landing outside the grid (no GRID flag) are the other parts'
                if smp["kind"] == DOWN:
                    self._sample_routes[key] = "grid" if smp.get("grid") or self._on_grid(x, y) else "parts"
                route = self._sample_routes.get(key, "grid")
                if smp["kind"] in (UP, CANCEL):
                    self._sample_routes.pop(key, None)
                if route == "parts":
                    self._parts_touch(smp["kind"], touch_id, x, y, smp["time"])
                    continue
            if x is None or bool(smp.get("grid")) != self._owner:
                continue  # taken by the other writer (around a hand-over)
            self._touch(smp["kind"], touch_id, x, y, smp["time"], smp["pressure"], smp["touch_major"],
                        smp["touch_minor"])

    # -- the touches

    def key_at(self, x: float, y: float) -> tuple[int, int]:
        """The key under a point of the key area (0..1; the gaps belong to the nearest key; outside
        the area: the nearest edge key)."""
        cols, rows = self.shape
        return (min(cols - 1, max(0, int(x * cols))), min(rows - 1, max(0, int(y * rows))))

    def touch(self, kind: str, touch_id: int, x: float | None, y: float | None, time_us: int | None = None,
              pressure=None, size=None, minor=None) -> None:
        """A touch (kind touch.DOWN / MOVE / UP / CANCEL) in the key area's coordinates: one landing
        on the keys is the grid's (to the native engine while it writes), one landing outside
        them the other parts' (``parts``)."""
        if kind == DOWN:
            self._routes[touch_id] = "grid" if x is None or self._on_grid(x, y) else "parts"
        route = self._routes.get(touch_id, "grid")
        if kind in (UP, CANCEL):
            self._routes.pop(touch_id, None)
        if route == "parts":
            self._parts_touch(kind, touch_id, x, y, time_us)
            return
        if self._owner:
            if x is None and kind == MOVE:
                return
            self.native.touch(kind, touch_id, math.nan if x is None else x, math.nan if y is None else y,
                              pressure, size, minor, time_us)
            return
        self._touch(kind, touch_id, x, y, time_us, pressure, size, minor)

    def _touch(self, kind, touch_id, x, y, time_us, pressure, size, minor) -> None:
        """The rules (native/src/remote_grid.c has them too); writes only while the engine
        doesn't (else this follows the touches it took)."""
        if kind == DOWN:
            if touch_id in self._touches:
                self._lift(touch_id, time_us)
            if self.host is None or not self._alive or x is None or not (0 <= x <= 1 and 0 <= y <= 1):
                return
            used = {t.finger for t in self._touches.values()}
            finger = next(i for i in range(len(used) + 1) if i not in used)
            t = _Touch(min(finger, 254), None, x, y)
            self._touches[touch_id] = t
            self._z(t, pressure, size, minor, time_us)
            self._press(t, self.key_at(x, y), time_us)
            self.touch_revision += 1
        elif kind == MOVE:
            t = self._touches.get(touch_id)
            if t is None or x is None:
                return
            t.x, t.y = x, y
            self._z(t, pressure, size, minor, time_us)
            key = self.key_at(x, y)
            if key != t.key and self.slide:
                self._release(t, time_us)
                self._press(t, key, time_us)
            elif self.client.get("events", 0) & shm.WANT_KEY_MOVE and t.key is not None and not self._owner:
                fx, fy, z, flags = self._extra(t, t.key)
                self.host.push(shm.EV_KEY_MOVE, t.key[0], t.key[1], 0, touch=t.finger, fx=fx, fy=fy, z=z,
                               flags=flags, time_ns=_ns(time_us))
                self.events_pushed += 1
                self._wake = True
            self.touch_revision += 1
        elif kind in (UP, CANCEL):
            if touch_id in self._touches:
                t = self._touches[touch_id]
                if x is not None:
                    t.x, t.y = x, y
                self._lift(touch_id, time_us)
                self.touch_revision += 1

    def _lift(self, touch_id: int, time_us) -> None:
        t = self._touches.pop(touch_id)
        self._release(t, time_us)

    def _z(self, t: _Touch, pressure, size, minor, time_us) -> None:
        s = self.settings
        if s is not None and ex.z_enabled(s):
            t.zf.follow(s, pressure, size, minor, time_us if time_us is not None else shm.now_ns() // 1000)

    def _extra(self, t: _Touch, key) -> tuple[int, int, int, int]:
        """fx, fy (the position in the key, 0..65535 from its left / top), z (the Z mapping's
        level through its curve, 0..65535) and the flags."""
        flags = 0
        fx = fy = z = 0
        if self.client.get("events", 0) & (shm.WANT_KEY_POS | shm.WANT_KEY_MOVE):
            cols, rows = self.shape
            fx = round(min(1.0, max(0.0, t.x * cols - key[0])) * 65535)
            fy = round(min(1.0, max(0.0, t.y * rows - key[1])) * 65535)
            flags |= shm.EV_F_POS
            if t.zf.level is not None:
                z = round(t.zf.level ** self.settings.z_curve * 65535)
                flags |= shm.EV_F_Z
        return fx, fy, z, flags

    def _press(self, t: _Touch, key, time_us) -> None:
        t.key = key
        n = self._count.get(key, 0) + 1
        self._count[key] = n
        if n == 1 and not self._owner:
            fx, fy, z, flags = self._extra(t, key)
            self.host.key(key[0], key[1], True, touch=t.finger, fx=fx, fy=fy, z=z, flags=flags,
                          time_ns=_ns(time_us))
            self.events_pushed += 1
            self._wake = True

    def _release(self, t: _Touch, time_us) -> None:
        key, t.key = t.key, None
        if key is None or self.host is None:
            return
        n = self._count.get(key, 0) - 1
        if n > 0:
            self._count[key] = n
            return
        self._count.pop(key, None)
        if self._owner:
            return
        fx, fy, z, flags = self._extra(t, key)
        self.host.key(key[0], key[1], False, touch=t.finger, fx=fx, fy=fy, z=z, flags=flags, time_ns=_ns(time_us))
        self.events_pushed += 1
        self._wake = True

    def release_all(self) -> None:
        """Every key, button and ring key up (EV_RESET and the held blocks cleared), the touches
        forgotten."""
        had = bool(self._touches or self._count or self.parts.holding())
        self._touches.clear()
        self._count.clear()
        self.parts.forget()
        if self._owner:
            self.native.remote_grid_release()  # the engine's keys (it decides about EV_RESET)
        elif self.host is not None and had:
            self.host.reset()
            self.events_pushed += 1
            self._wake = True
        if had:
            self.touch_revision += 1

    def flush(self) -> None:
        """The frame's turns (the parts'), then wake the client after the pushes of a frame of
        touches."""
        self.parts.flush()
        if self._wake and self.host is not None:
            self.host.wake()
        self._wake = False

    def touches(self) -> list[dict]:
        """The fingers on the grid: id, x, y (the key area's), the key they hold."""
        return [{"id": tid, "x": t.x, "y": t.y, "finger": t.finger,
                 "kx": t.key[0] if t.key else -1, "ky": t.key[1] if t.key else -1}
                for tid, t in self._touches.items()]

    def held(self) -> set[tuple[int, int]]:
        return set(self._count)


def _ns(time_us):
    return None if time_us is None else int(time_us) * 1000
