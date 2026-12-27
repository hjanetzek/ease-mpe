# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The remote grid's host side (doc/CONTROL_SURFACE_PLAN.md, phase 2), Qt-free: finds a client's
surface file, claims it, keeps the presence, reads the LED and label blocks when they change and
turns touches into key events.

``GridHost`` is driven from one thread (the UI's, or the headless loop's; the thread rules
below):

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

Threads. One thread drives the host (``tick``, ``frame``, ``frame_parts``, the touches, the
options: the Qt thread, or the headless loop); two more ways in are safe from any thread:

- ``snapshot(since=None)``: a plain-Python copy of the surface (the client, its grid, arc,
  labels and controls, the held keys, buttons and ring keys) read from the shared memory with
  the blocks' sequence locks, without the producer lock: a poller never waits for ``tick`` nor
  holds it up. Only the mapping's lifetime is guarded (``_map_lock``, held while it reads and
  around a detach), so a client swapped or released by ``tick`` meanwhile can't unmap the memory
  under it. Each part carries its ``seq``; given the last snapshot, a part whose seq didn't move
  is taken over from it unread.
- ``post_key``, ``post_button``, ``post_knob``, ``post_ring``, ``post_ring_key``: a controller's
  presses and turns (zynthian's DBM controller thread), checked as the control socket's (no
  client, not offered, out of range: SurfaceError) and written at once, not at the next tick:
  the held block (or the held buttons) before the event, then the client woken. A post holds a
  key, button or ring key as one more finger would: down for the first holder, up for the last
  (a finger and a post on one key: up when both let go); a second post down (up) of the same one
  changes nothing. Their events carry no finger (``EV_NO_TOUCH``) and no position. While the
  native engine has the ring they go to it (``easempe_remote_grid_post``, in order with its
  touches). A hand-over (the engine taking or giving back the ring, the shown host switched,
  the client lost or hidden) lets go of them as of the touches.

Every write into the ring (the touches, the parts, the posts, EV_RESET, the release, the
hand-over) and every change of the client happens under one lock (``lock``, re-entrant: the
producer lock), so the ring keeps one producer whichever thread posts. The driving thread takes
it in each call; a post waits at most for one call of it (a tick: a scan once a second).
"""

import errno
import functools
import math
import os
import threading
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


def _locked(method):
    """The method under the host's producer lock (``GridHost.lock``)."""
    @functools.wraps(method)
    def locked(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return locked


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
        self.lock = threading.RLock()
        """The producer lock: every ring write and client change (the module's doc, Threads)."""
        self._map_lock = threading.Lock()
        """Held while ``snapshot`` reads the mapping and around its detach."""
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
        self._posted: set[tuple[int, int]] = set()
        """The keys held by posts (post_key): one more holder each besides the fingers."""
        self._attached = 0
        """Counts the attaches (a snapshot's parts are of one mapping)."""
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

    @_locked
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

    @_locked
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

    @_locked
    def set_slide(self, on: bool) -> None:
        self.slide = bool(on)
        self._sync_native()

    @_locked
    def set_size(self, size: str) -> None:
        self.size = parse_size(size)
        self._offer()
        self._sync_native()

    @_locked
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

    @_locked
    def close(self) -> None:
        self.set_active(False)

    @_locked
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
        with self._map_lock:
            self.host = host
            self._attached += 1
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
        with self._map_lock:  # not while a snapshot reads it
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

    @_locked
    def set_view(self, width: float, height: float) -> None:
        """The combined view's size in px: the layout."""
        view = (float(width), float(height))
        if view != self.view:
            self.view = view
            self._relayout()

    @_locked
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

    @_locked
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

    @_locked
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

    @_locked
    def view_point(self, px: float, py: float) -> tuple[float, float]:
        """The touch point (the key area's) of a point of the view in its pixels (the layout's
        coordinates, as ``dump()["layout"]`` gives them): whatever part is there takes it."""
        lay = self.layout
        if lay is None:
            raise SurfaceError("no layout yet (the view has no size)")
        k = lay.key
        return (px - k.x) / k.w, (py - k.y) / k.h

    @_locked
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

    @_locked
    def press(self, part: str, index: int, down: bool, time_ns: int | None = None) -> bool:
        """Hold or let go of a button or a ring's key ("button", "ring_key") without a finger;
        the event is written (or posted to the engine) now. False: no change (held already / not
        held by the control socket)."""
        if down:
            self.check_part(part, index)
        changed = self.parts.press(part, index, down, time_ns)
        self.flush()
        return changed

    @_locked
    def turn(self, part: str, index: int, value: int, fine: bool = False, time_ns: int | None = None) -> None:
        """Turn a knob by detents or a ring by ticks ("knob", "ring"; + clockwise) without a
        finger: one event, written (or posted to the engine) now."""
        self.check_part(part, index)
        if value:
            self.parts.turn(part, index, value, fine, time_ns)
        self.flush()

    @_locked
    def release_presses(self, time_ns: int | None = None) -> None:
        """The control socket's held buttons and ring keys up."""
        for part, index in self.parts.pressed():
            self.parts.press(part, index, False, time_ns)
        self.flush()

    @_locked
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

    @_locked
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

    @_locked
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
        if self._touches or self._count or self._posted:
            self._touches.clear()
            self._count.clear()
            self._posted.clear()
            self.touch_revision += 1
        self._native_pos.clear()

    @_locked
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

    @_locked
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
        if n == 1 and not self._owner and key not in self._posted:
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
        if self._owner or key in self._posted:
            return
        fx, fy, z, flags = self._extra(t, key)
        self.host.key(key[0], key[1], False, touch=t.finger, fx=fx, fy=fy, z=z, flags=flags, time_ns=_ns(time_us))
        self.events_pushed += 1
        self._wake = True

    @_locked
    def release_all(self) -> None:
        """Every key, button and ring key up (EV_RESET and the held blocks cleared), the touches
        forgotten."""
        had = bool(self._touches or self._count or self._posted or self.parts.holding())
        self._touches.clear()
        self._count.clear()
        self._posted.clear()
        self.parts.forget()
        if self._owner:
            self.native.remote_grid_release()  # the engine's keys (it decides about EV_RESET)
        elif self.host is not None and had:
            self.host.reset()
            self.events_pushed += 1
            self._wake = True
        if had:
            self.touch_revision += 1

    @_locked
    def flush(self) -> None:
        """The frame's turns (the parts'), then wake the client after the pushes of a frame of
        touches."""
        self.parts.flush()
        if self._wake and self.host is not None:
            self.host.wake()
        self._wake = False

    @_locked
    def touches(self) -> list[dict]:
        """The fingers on the grid: id, x, y (the key area's), the key they hold."""
        return [{"id": tid, "x": t.x, "y": t.y, "finger": t.finger,
                 "kx": t.key[0] if t.key else -1, "ky": t.key[1] if t.key else -1}
                for tid, t in self._touches.items()]

    @_locked
    def held(self) -> set[tuple[int, int]]:
        """The keys held: by a finger or a post."""
        return set(self._count) | self._posted

    @_locked
    def sink(self, event) -> None:
        """A touch.TouchEvent (``Instrument.grid_sink``, ``Instrument.set_grid_host``'s default),
        the client woken at once."""
        self.touch(event.kind, event.id, event.x, event.y, event.time, event.pressure, event.size, event.minor)
        self.flush()

    # -- posts (any thread: the module's doc, Threads)

    def _check_post(self, part: str, index: int) -> None:
        """SurfaceError unless the client is alive and offers ``part`` (PARTS) ``index``: the
        client's own counts (its controls block, its rings), not the view's layout or switches."""
        offer = PARTS[part][0]
        self._need_client()
        noun = {"buttons": "buttons", "knobs": "knobs", "arc": "arc"}[offer]
        if not self.offered()[offer]:
            raise SurfaceError(f"{self.info()['label']} has no {noun}")
        if part in ("button", "knob"):
            c = self.controls if self.controls is not None else self.host.read_controls()
            n = len((c.buttons if part == "button" else c.knobs) if c is not None else [])
        else:
            n = self.rings()
        what = part.replace("_", " ")
        if not 0 <= index < n:
            raise SurfaceError(f"no {what} {index}: {what}s 0..{n - 1} (0-based: {PARTS[part][3]} is 0)" if n else
                               f"no {what} {index}: the client has none")

    @_locked
    def post_key(self, x: int, y: int, down: bool, time_ns: int | None = None) -> bool:
        """Hold (down) or let go of the client's key x, y (0-based, y from the top) without a
        finger, written now. Down: SurfaceError for no client, no grid, a key outside the grid
        shown. False: no change (held by a post already / not held by one)."""
        key = (int(x), int(y))
        down = bool(down)
        if down:
            self.key_point(*key)  # the checks
        if down == (key in self._posted):
            return False
        (self._posted.add if down else self._posted.discard)(key)
        if self._owner:
            self.native.remote_grid_post(shm.EV_KEY, key[0], int(down), shm.EV_NO_TOUCH, 0, time_ns, y=key[1])
            self.events_pushed += 1
        elif key not in self._count and self.host is not None:
            self.host.key(key[0], key[1], down, touch=shm.EV_NO_TOUCH, time_ns=time_ns)
            self.events_pushed += 1
            self._wake = True
        self.touch_revision += 1
        self.flush()
        return True

    @_locked
    def post_button(self, index: int, down: bool, time_ns: int | None = None) -> bool:
        """Hold or let go of button ``index`` (0-based: K1 is 0) without a finger, written now.
        Down: SurfaceError for no client, no buttons, out of range. False: no change."""
        if down:
            self._check_post("button", index)
        changed = self.parts.press("button", index, bool(down), time_ns, holder="post")
        self.flush()
        return changed

    @_locked
    def post_ring_key(self, index: int, down: bool, time_ns: int | None = None) -> bool:
        """Hold or let go of the arc ring ``index``'s key (0-based) without a finger, written now.
        Down: SurfaceError for no client, no arc, out of range. False: no change."""
        if down:
            self._check_post("ring_key", index)
        changed = self.parts.press("ring_key", index, bool(down), time_ns, holder="post")
        self.flush()
        return changed

    @_locked
    def post_knob(self, index: int, steps: int, fine: bool = False, time_ns: int | None = None) -> None:
        """Turn knob ``index`` (0-based: E1 is 0) by ``steps`` detents (+ clockwise; ``fine``:
        EV_F_FINE), one EV_KNOB written now. SurfaceError for no client, no knobs, out of range."""
        self._check_post("knob", index)
        if steps:
            self.parts.turn("knob", index, int(steps), fine, time_ns)
        self.flush()

    @_locked
    def post_ring(self, index: int, ticks: int, fine: bool = False, time_ns: int | None = None) -> None:
        """Turn the arc ring ``index`` (0-based) by ``ticks`` (1024 a turn, + clockwise; ``fine``:
        EV_F_FINE), one EV_ENC written now. SurfaceError for no client, no arc, out of range."""
        self._check_post("ring", index)
        if ticks:
            self.parts.turn("ring", index, int(ticks), fine, time_ns)
        self.flush()

    # -- the snapshot (any thread: the module's doc, Threads)

    def snapshot(self, since: dict | None = None) -> dict:
        """The surface as plain Python, read from the shared memory without the producer lock
        (from any thread):

        - ``status``, ``status_text``, ``attach`` (counts the clients claimed: the parts belong to
          one), ``writer`` ("python" or "native"), ``visible``;
        - ``client``: name, instance, label, title, state ("STARTING", "READY", "STOPPED"),
          features (names), alive; None without a client;
        - ``grid``: seq, cols, rows (what the client draws), intensity, levels (rows, top first);
        - ``arc``: seq, rings, intensity, levels ([ring][64 LEDs]);
        - ``labels``: seq, title, script, keys ({x, y, text}), groups ({x1, y1, x2, y2, style,
          name}), rings (the rings' names);
        - ``controls``: seq, buttons ({name, led (None: none), modifier}), knobs ({name, steps});
        - ``held``: seq, keys ([x, y]), ring_keys, buttons_seq, buttons (indexes);
        - ``changed``: the parts read now (the others taken over from ``since``).

        A part is None without a client or while its writer held it through every try (it comes
        with the next snapshot). ``since``: the last snapshot; a part whose seq didn't move (and
        of the same ``attach``) is taken over from it unread."""
        out = {"status": self.status, "status_text": self.status_text(),
               "writer": "native" if self._owner else "python", "visible": self.visible, "attach": None,
               "client": None, "grid": None, "arc": None, "labels": None, "controls": None, "held": None,
               "changed": []}
        with self._map_lock:
            h = self.host
            out["attach"] = self._attached
            if h is None or h.s is None:
                return out
            same = since is not None and since.get("attach") == self._attached and since.get("client") is not None
            c = h.client
            features = c["features"]
            out["client"] = {"name": c["name"], "instance": c["instance"],
                             "label": client_label(c["name"], c["instance"]), "title": c["title"],
                             "state": STATE_NAMES.get(c["state"], ""),
                             "features": [name for name, bit in FEATURE_NAMES if features & bit],
                             "alive": h.client_alive()}
            parts = (("grid", h.s.grid.h, _snap_grid), ("arc", h.s.arc.h, _snap_arc),
                     ("labels", h.s.labels.h, _snap_labels), ("controls", h.s.controls.h, _snap_controls),
                     ("held", h.s.held.h, _snap_held))
            for name, block, read in parts:
                seq = block.seq
                old = since.get(name) if same else None
                if old is not None and old["seq"] == seq and not seq & 1 and \
                        (name != "held" or old["buttons_seq"] == h.s.buttons_held.h.seq):
                    out[name] = old
                    continue
                out[name] = read(h)
                if out[name] is not None:
                    out["changed"].append(name)
        return out


def _ns(time_us):
    return None if time_us is None else int(time_us) * 1000


# The snapshot's parts (GridHost.snapshot): plain Python from a seqlocked copy, None while the
# writer held the block through every try

def _snap_grid(h: shm.Host) -> dict | None:
    g = h.read_grid()
    if g is None:
        return None
    cols, rows = min(g.cols, shm.GRID_COLS), min(g.rows, shm.GRID_ROWS)
    return {"seq": g.seq, "cols": cols, "rows": rows, "intensity": g.intensity,
            "levels": [list(g.level[y * shm.GRID_COLS:y * shm.GRID_COLS + cols]) for y in range(rows)]}


def _snap_arc(h: shm.Host) -> dict | None:
    a = h.read_arc()
    if a is None:
        return None
    n = min(shm.RINGS, a.rings)
    return {"seq": a.seq, "rings": n, "intensity": a.intensity,
            "levels": [list(a.level[r * shm.RING_LEDS:(r + 1) * shm.RING_LEDS]) for r in range(n)]}


def _snap_labels(h: shm.Host) -> dict | None:
    lb = h.read_labels()
    if lb is None:
        return None
    return {"seq": lb.seq, "title": lb.title, "script": lb.script,
            "keys": [{"x": x, "y": y, "text": text} for (x, y), text in sorted(lb.keys.items())],
            "groups": [{"x1": g.x1, "y1": g.y1, "x2": g.x2, "y2": g.y2, "style": g.style, "name": g.name}
                       for g in lb.groups],
            "rings": list(lb.rings)}


def _snap_controls(h: shm.Host) -> dict | None:
    c = h.read_controls()
    if c is None:
        return None
    return {"seq": c.seq, "buttons": [{"name": b.name, "led": b.led, "modifier": b.modifier} for b in c.buttons],
            "knobs": [{"name": k.name, "steps": k.steps} for k in c.knobs]}


def _snap_held(h: shm.Host) -> dict | None:
    held = h.read_held()
    buttons = h.read_buttons_held()
    if held is None or buttons is None:
        return None
    return {"seq": held[0], "keys": [list(k) for k in sorted(held[1])],
            "ring_keys": [i for i in range(shm.RINGS) if held[2] >> i & 1],
            "buttons_seq": buttons[0], "buttons": [i for i in range(shm.BUTTONS) if buttons[1] >> i & 1]}
