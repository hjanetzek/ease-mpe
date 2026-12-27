# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The remote surfaces' shared memory (``native/include/easempe_surface.h``, doc/CONTROL_SURFACE_PLAN.md)
in Python: a ctypes mirror of the layout and a reference reader and writer of its protocol.

One file per client instance (``surface-<client>-<instance>.shm`` in ``surface_dir()``). The
client (``Client.create``) writes the LED, label, controls and display blocks and takes the
events; the host (``Host.attach``, ease-mpe) claims the file with ``flock``, reads the blocks at
its frame rate and writes the event ring and the held keys and buttons. Each block is a sequence
lock (``seq`` odd while written, moved only on a change); the event ring is single-producer
single-consumer. Version 1.1 added the buttons and knobs (``set_controls`` / ``read_controls``,
``Host.button`` / ``knob``) and the display, a double buffer with a lock per buffer
(``publish_display`` / ``read_display``).

Memory order: the protocol needs fences between a block's data and its ``seq`` (and a slot and
the ring's ``head`` / ``tail``). Python has none of its own; ``fence()`` calls libatomic's
``atomic_thread_fence`` (a full barrier) when it is there (``FENCE`` says which). Without it the
protocol holds on x86 (stores and loads keep their order there) and between threads of this
process, not between processes on ARM. The single words (heartbeats, flags, seq, head, tail) are
aligned 32-bit fields: ctypes reads and writes them with one load or store.

Waking: ``Client.wait(timeout_ms)`` sleeps on the ring's head word (a shared futex through
``libc.syscall``) and ``Host.wake()`` wakes it after the pushes, as the header's
easempe_surface_wait / _wake. ``FUTEX`` is False where the syscall number isn't known (not
x86_64, i686, aarch64, armv7): then ``wait`` sleeps the timeout and ``wake`` does nothing, and
the client's timeout bounds the latency.
"""

import collections
import ctypes
import ctypes.util
import errno
import fcntl
import glob
import mmap
import os
import platform
import struct
import time

MAGIC = 0x46525345  # "ESRF"
VERSION_MAJOR = 1
VERSION_MINOR = 1
HEARTBEAT_MS = 250
LAPSE_MS = 2000

GRID_COLS = 32
GRID_ROWS = 32
RINGS = 4
RING_LEDS = 64
LABEL = 8
GROUPS = 32
EVENTS = 256
TICKS_PER_TURN = 1024
BUTTONS = 8
KNOBS = 8
CONTROL_NAME = 8
DISPLAY_MAX = 131072
DISPLAY_PATH = 128

F_GRID = 1 << 0
F_ARC = 1 << 1
F_LABELS = 1 << 2
F_BUTTONS = 1 << 3
F_KNOBS = 1 << 4
F_DISPLAY = 1 << 5

STARTING, READY, STOPPED = 0, 1, 2

WANT_KEY_MOVE = 1 << 0
WANT_KEY_POS = 1 << 1

GRID_PLUGGED = 1 << 0
GRID_VISIBLE = 1 << 1
ARC_PLUGGED = 1 << 2
ARC_VISIBLE = 1 << 3
BUTTONS_PLUGGED = 1 << 4
BUTTONS_VISIBLE = 1 << 5
KNOBS_PLUGGED = 1 << 6
KNOBS_VISIBLE = 1 << 7
DISPLAY_PLUGGED = 1 << 8
DISPLAY_VISIBLE = 1 << 9

GRID_MAGIC = 0x44495247
ARC_MAGIC = 0x20435241
LABELS_MAGIC = 0x4C42414C
HELD_MAGIC = 0x444C4548
RING_MAGIC = 0x53545645
CONTROLS_MAGIC = 0x4C525443
BUTTONS_MAGIC = 0x534E5442
DISPLAY_MAGIC = 0x50534944

BUTTON_MODIFIER = 1 << 0
NO_LED = 0xFF
DISPLAY_NONE, DISPLAY_NORNS_ND, DISPLAY_GRAY8, DISPLAY_ARGB32 = 0, 1, 2, 3

GROUP_OUTLINE, GROUP_REGION = 0, 1
SCRIPT_NONE, SCRIPT_OWN, SCRIPT_OVERLAY = 0, 1, 2

EV_NONE, EV_KEY, EV_KEY_MOVE, EV_ENC, EV_ENC_KEY, EV_RESET, EV_BUTTON, EV_KNOB = 0, 1, 2, 3, 4, 5, 6, 7
EV_F_POS = 1 << 0
EV_F_Z = 1 << 1
EV_F_FINE = 1 << 2
EV_NO_TOUCH = 0xFF

u8, u16, u32, i32, u64, f32 = ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint32, ctypes.c_int32, ctypes.c_uint64, ctypes.c_float


class SurfaceHeader(ctypes.Structure):
    _fields_ = [
        ("magic", u32), ("version_major", u32), ("version_minor", u32), ("size", u32),
        ("features", u32), ("client_pid", u32), ("client_id", u32), ("instance", u32),
        ("client_heartbeat_ms", u32), ("client_state", u32), ("grid_wanted_cols", u32),
        ("grid_wanted_rows", u32), ("arc_wanted_rings", u32), ("events_wanted", u32),
        ("client_reserved", u32 * 2), ("client_name", ctypes.c_char * 32), ("client_title", ctypes.c_char * 32),
        ("host_pid", u32), ("host_id", u32), ("host_heartbeat_ms", u32), ("host_flags", u32),
        ("grid_request_cols", u32), ("grid_request_rows", u32), ("arc_request_rings", u32),
        ("host_reserved0", u32), ("host_name", ctypes.c_char * 32), ("host_reserved", u32 * 16),
    ]


class SurfaceBlock(ctypes.Structure):
    _fields_ = [("magic", u32), ("size", u32), ("seq", u32), ("reserved", u32)]


class SurfaceGrid(ctypes.Structure):
    _fields_ = [("h", SurfaceBlock), ("cols", u32), ("rows", u32), ("intensity", u32), ("flags", u32),
                ("level", (u8 * GRID_COLS) * GRID_ROWS), ("reserved", u8 * 32)]


class SurfaceArc(ctypes.Structure):
    _fields_ = [("h", SurfaceBlock), ("rings", u32), ("intensity", u32), ("flags", u32), ("reserved0", u32),
                ("level", (u8 * RING_LEDS) * RINGS), ("dot", f32 * RINGS), ("reserved", u32 * 20)]


class SurfaceGroup(ctypes.Structure):
    _fields_ = [("x1", u8), ("y1", u8), ("x2", u8), ("y2", u8), ("style", u8), ("reserved", u8 * 3),
                ("name", ctypes.c_char * 16)]


class SurfaceLabels(ctypes.Structure):
    _fields_ = [("h", SurfaceBlock), ("cols", u32), ("rows", u32), ("group_count", u32), ("script_kind", u32),
                ("script", ctypes.c_char * 32), ("title", ctypes.c_char * 64), ("ring", (ctypes.c_char * 16) * RINGS),
                ("group", SurfaceGroup * GROUPS), ("key", ((ctypes.c_char * LABEL) * GRID_COLS) * GRID_ROWS),
                ("reserved", u8 * 64)]


class SurfaceHeld(ctypes.Structure):
    _fields_ = [("h", SurfaceBlock), ("key", u32 * GRID_ROWS), ("ring_keys", u32), ("reserved", u32 * 11)]


class SurfaceRing(ctypes.Structure):
    _fields_ = [("magic", u32), ("size", u32), ("capacity", u32), ("slot_size", u32), ("dropped", u32),
                ("reserved0", u32 * 11), ("head", u32), ("reserved1", u32 * 15), ("tail", u32),
                ("waiting", u32), ("reserved2", u32 * 14)]


class SurfaceEvent(ctypes.Structure):
    _fields_ = [("time_ns", u64), ("kind", u8), ("touch", u8), ("x", u8), ("y", u8), ("value", i32),
                ("fx", u16), ("fy", u16), ("z", u16), ("flags", u16)]


class SurfaceControls(ctypes.Structure):
    _fields_ = [("h", SurfaceBlock), ("button_count", u32), ("knob_count", u32), ("flags", u32), ("reserved0", u32),
                ("button", (ctypes.c_char * CONTROL_NAME) * BUTTONS), ("knob", (ctypes.c_char * CONTROL_NAME) * KNOBS),
                ("knob_steps", u16 * KNOBS), ("button_flags", u8 * BUTTONS), ("button_led", u8 * BUTTONS),
                ("reserved", u8 * 64)]


class SurfaceButtonsHeld(ctypes.Structure):
    _fields_ = [("h", SurfaceBlock), ("buttons", u32), ("reserved", u32 * 11)]


class SurfaceDisplayBuffer(ctypes.Structure):
    _fields_ = [("length", u32), ("generation", u32), ("frame", u32), ("reserved", u32)]


class SurfaceDisplay(ctypes.Structure):
    _fields_ = [("h", SurfaceBlock), ("format", u32), ("width", u32), ("height", u32), ("flags", u32),
                ("resources", ctypes.c_char * DISPLAY_PATH), ("which", u32), ("frame", u32), ("reserved0", u32 * 6),
                ("buf", SurfaceDisplayBuffer * 2), ("reserved", u8 * 32)]


class Surface(ctypes.Structure):
    _fields_ = [("header", SurfaceHeader), ("grid", SurfaceGrid), ("arc", SurfaceArc), ("labels", SurfaceLabels),
                ("held", SurfaceHeld), ("ring", SurfaceRing), ("events", SurfaceEvent * EVENTS),
                # version 1.1
                ("controls", SurfaceControls), ("buttons_held", SurfaceButtonsHeld), ("display", SurfaceDisplay),
                ("display_data", (u8 * DISPLAY_MAX) * 2)]


SIZE = 280192
_LAYOUT = {
    Surface: SIZE, SurfaceHeader: 256, SurfaceBlock: 16, SurfaceGrid: 1088, SurfaceArc: 384, SurfaceGroup: 24,
    SurfaceLabels: 9216, SurfaceHeld: 192, SurfaceRing: 192, SurfaceEvent: 24, SurfaceControls: 256,
    SurfaceButtonsHeld: 64, SurfaceDisplayBuffer: 16, SurfaceDisplay: 256,
}
for _t, _n in _LAYOUT.items():
    if ctypes.sizeof(_t) != _n:
        raise ImportError(f"surface_shm: {_t.__name__} is {ctypes.sizeof(_t)} bytes, the header says {_n}")

#: what a host or a client reads of an event
Event = collections.namedtuple("Event", "time_ns kind touch x y value fx fy z flags")
#: a consistent copy of the grid block
Grid = collections.namedtuple("Grid", "seq cols rows intensity level")  # level: bytes, [y][x], GRID_COLS a row
Arc = collections.namedtuple("Arc", "seq rings intensity level dot")    # level: bytes, [ring][led]
Labels = collections.namedtuple("Labels", "seq cols rows script_kind script title rings groups keys")
Group = collections.namedtuple("Group", "x1 y1 x2 y2 style name")
#: the controls block: buttons [Button], knobs [Knob] (as many as the counts say)
Controls = collections.namedtuple("Controls", "seq buttons knobs")
Button = collections.namedtuple("Button", "name modifier led")  # led: 0-15, None: no light
Knob = collections.namedtuple("Knob", "name steps")             # steps per turn, 0: the host's default
#: the display's descriptor
DisplayInfo = collections.namedtuple("DisplayInfo", "seq format width height resources")


# ---- Memory order --------------------------------------------------------------------------

def _load_fence():
    name = ctypes.util.find_library("atomic") or "libatomic.so.1"
    try:
        lib = ctypes.CDLL(name)
        f = lib.atomic_thread_fence
    except (OSError, AttributeError):
        return (lambda: None), "none"
    f.argtypes = [ctypes.c_int]
    f.restype = None
    return (lambda: f(5)), "libatomic"  # 5: memory_order_seq_cst


fence, FENCE = _load_fence()


# ---- Waking (Linux futex) ----------------------------------------------------------------

FUTEX_WAIT, FUTEX_WAKE = 0, 1  # shared (no FUTEX_PRIVATE_FLAG): two processes map the word


def _futex_syscall():
    machine = platform.machine().lower()
    bits = struct.calcsize("P") * 8
    if machine in ("x86_64", "amd64"):
        nr = 202 if bits == 64 else 240
    elif machine in ("i386", "i486", "i586", "i686"):
        nr = 240
    elif machine in ("aarch64", "arm64"):
        nr = 98 if bits == 64 else 240  # a 32-bit userland on a 64-bit kernel: armv7's
    elif machine.startswith("armv7") or machine.startswith("armv8l"):
        nr = 240
    else:
        return None
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        call = libc.syscall
    except (OSError, AttributeError):
        return None
    call.restype = ctypes.c_long
    return nr, call


class _Timespec(ctypes.Structure):  # the old SYS_futex's: longs, also on 32-bit
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_nsec", ctypes.c_long)]


_futex = _futex_syscall()
FUTEX = _futex is not None


def futex(addr, op, value, timeout_ms=None):
    """The futex syscall on the 32-bit word at addr: its result, -errno on failure."""
    nr, call = _futex
    ts = None
    if timeout_ms is not None:
        ts = ctypes.byref(_Timespec(timeout_ms // 1000, (timeout_ms % 1000) * 1_000_000))
    r = call(ctypes.c_long(nr), ctypes.c_void_p(addr), ctypes.c_int(op), ctypes.c_uint32(value), ts,
             ctypes.c_void_p(None), ctypes.c_int(0))
    return r if r >= 0 else -ctypes.get_errno()


# ---- Time, paths ---------------------------------------------------------------------------

def now_ns():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC)


def now_ms():
    return now_ns() // 1_000_000


def beat(ms=None):
    """A heartbeat word's value (the low 32 bits of CLOCK_MONOTONIC ms, never 0)."""
    v = (now_ms() if ms is None else ms) & 0xFFFFFFFF
    return v or 1


def alive(word, ms=None):
    """Whether a heartbeat word is fresh (wrap-safe)."""
    ms = now_ms() if ms is None else ms
    return word != 0 and ((ms - word) & 0xFFFFFFFF) < LAPSE_MS


def surface_dir(create=False):
    d = os.environ.get("EASEMPE_SURFACE_DIR")
    if not d:
        run = os.environ.get("XDG_RUNTIME_DIR")
        d = os.path.join(run, "ease-mpe") if run else f"/tmp/ease-mpe-{os.getuid()}"
    if create:
        os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def surface_path(name, instance=0, create=False):
    return os.path.join(surface_dir(create), f"surface-{name}-{instance}.shm")


def scan(directory=None):
    """The surface files of running clients: [(path, client_name, instance, host_pid)]."""
    found = []
    for path in sorted(glob.glob(os.path.join(directory or surface_dir(), "surface-*.shm"))):
        try:
            with open(path, "rb") as f:
                data = f.read(ctypes.sizeof(SurfaceHeader))
        except OSError:
            continue
        if len(data) < ctypes.sizeof(SurfaceHeader):
            continue
        h = SurfaceHeader.from_buffer_copy(data)
        if h.magic != MAGIC or h.version_major != VERSION_MAJOR or not alive(h.client_heartbeat_ms):
            continue
        found.append((path, h.client_name.decode(errors="replace"), h.instance, h.host_pid))
    return found


# ---- The mapping ---------------------------------------------------------------------------

class _Mapped:
    """A mapped surface file: ``s`` is the ctypes view (fields read and written in place)."""

    def __init__(self, path, fd, mm):
        self.path = path
        self._fd = fd
        self._mm = mm
        view = ctypes.c_char.from_buffer(mm)
        self.addr = ctypes.addressof(view)
        del view  # no buffer export held: the mmap can close
        self.s = Surface.from_address(self.addr)

    def close(self):
        if self._mm is not None:
            self.s = None
            self._mm.close()
            self._mm = None
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- the sequence locks

    def _write(self, block, fill):
        """Run fill() between the odd and the even seq of block (a ctypes block head)."""
        s = block.seq
        block.seq = (s | 1) & 0xFFFFFFFF
        fence()
        fill()
        fence()
        block.seq = ((s | 1) + 1) & 0xFFFFFFFF

    def _update(self, block, offset, data):
        """data at offset (in the file) under block's lock, only if it differs. True: written."""
        if ctypes.string_at(self.addr + offset, len(data)) == data:
            return False
        self._write(block, lambda: ctypes.memmove(self.addr + offset, data, len(data)))
        return True

    def _read(self, block, offset, size, tries=64):
        """(seq, bytes) of a consistent copy, None while the writer is busy."""
        for _ in range(tries):
            s1 = block.seq
            if s1 & 1:
                continue
            fence()
            data = ctypes.string_at(self.addr + offset, size)
            fence()
            if block.seq == s1:
                return s1, data
        return None

    def _read_block(self, name):
        struct = getattr(Surface, name)
        return self._read(getattr(self.s, name).h, struct.offset, struct.size)

    @staticmethod
    def _cstr(raw):
        return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")

    def read_held(self):
        """(seq, {(x, y)}, ring_keys) of the host's held keys, None while it writes."""
        r = self._read_block("held")
        if r is None:
            return None
        held = SurfaceHeld.from_buffer_copy(r[1])
        keys = {(x, y) for y in range(GRID_ROWS) for x in range(GRID_COLS) if held.key[y] >> x & 1}
        return r[0], keys, held.ring_keys

    def read_buttons_held(self):
        """(seq, mask) of the host's held buttons (bit n: button n), None while it writes."""
        r = self._read(self.s.buttons_held.h, Surface.buttons_held.offset + SurfaceButtonsHeld.buttons.offset, 4)
        if r is None:
            return None
        return r[0], u32.from_buffer_copy(r[1]).value


def _fit(text, size):
    """UTF-8 bytes of text, cut at a character boundary to at most size bytes."""
    b = text.encode("utf-8")
    if len(b) <= size:
        return b
    b = b[:size]
    while b and (b[-1] & 0xC0) == 0x80:
        b = b[:-1]
    if b and b[-1] & 0x80:  # a lead byte whose continuation was cut
        b = b[:-1]
    return b


class Client(_Mapped):
    """The client's side: makes the file, writes its blocks, takes the events."""

    @classmethod
    def create(cls, path, name, instance=0, features=F_GRID | F_ARC | F_LABELS, title=""):
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
        try:
            os.ftruncate(fd, SIZE)
            mm = mmap.mmap(fd, SIZE)
        except OSError:
            os.close(fd)
            os.unlink(tmp)
            raise
        os.close(fd)
        c = cls(path, None, mm)
        s = c.s
        h = s.header
        h.version_major, h.version_minor, h.size, h.features = VERSION_MAJOR, VERSION_MINOR, SIZE, features
        h.client_pid = os.getpid()
        h.client_id = (now_ns() ^ (os.getpid() << 20)) & 0xFFFFFFFF or 1
        h.instance = instance
        h.client_name = _fit(name, 31)
        h.client_title = _fit(title, 31)
        for block, magic, struct in ((s.grid.h, GRID_MAGIC, SurfaceGrid), (s.arc.h, ARC_MAGIC, SurfaceArc),
                                     (s.labels.h, LABELS_MAGIC, SurfaceLabels), (s.held.h, HELD_MAGIC, SurfaceHeld)):
            block.magic, block.size = magic, ctypes.sizeof(struct)
        for i in range(RINGS):
            s.arc.dot[i] = -1.0
        for block, magic, size in ((s.controls.h, CONTROLS_MAGIC, ctypes.sizeof(SurfaceControls)),
                                   (s.buttons_held.h, BUTTONS_MAGIC, ctypes.sizeof(SurfaceButtonsHeld)),
                                   (s.display.h, DISPLAY_MAGIC, ctypes.sizeof(SurfaceDisplay) + 2 * DISPLAY_MAX)):
            block.magic, block.size = magic, size
        for i in range(BUTTONS):
            s.controls.button_led[i] = NO_LED
        s.ring.magic, s.ring.size = RING_MAGIC, ctypes.sizeof(SurfaceRing) + EVENTS * ctypes.sizeof(SurfaceEvent)
        s.ring.capacity, s.ring.slot_size = EVENTS, ctypes.sizeof(SurfaceEvent)
        h.client_heartbeat_ms = beat()
        fence()
        h.magic = MAGIC
        os.rename(tmp, path)
        return c

    def remove(self):
        """The client ends: STOPPED, the file removed and unmapped."""
        if self.s is not None:
            self.s.header.client_state = STOPPED
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        self.close()

    # -- presence

    def heartbeat(self):
        self.s.header.client_heartbeat_ms = beat()

    def set_state(self, state):
        self.s.header.client_state = state

    def want(self, grid=None, arc=None, events=None):
        """grid: (cols, rows) or None for none; arc: rings; events: WANT_* bits."""
        h = self.s.header
        if grid is not None:
            h.grid_wanted_cols, h.grid_wanted_rows = grid
        if arc is not None:
            h.arc_wanted_rings = arc
        if events is not None:
            h.events_wanted = events

    def host_alive(self):
        h = self.s.header
        return h.host_pid != 0 and alive(h.host_heartbeat_ms)

    @property
    def host_flags(self):
        return self.s.header.host_flags if self.host_alive() else 0

    @property
    def host_id(self):
        return self.s.header.host_id

    # -- the blocks

    def set_grid(self, level, cols, rows, intensity=15):
        """level: rows of levels ([y][x], 0-15) or bytes in the block's layout. True: changed."""
        g = SurfaceGrid()
        g.cols, g.rows, g.intensity = cols, rows, intensity
        if isinstance(level, (bytes, bytearray)):
            ctypes.memmove(ctypes.addressof(g.level), bytes(level), min(len(level), GRID_COLS * GRID_ROWS))
        else:
            for y, row in enumerate(level[:GRID_ROWS]):
                for x, v in enumerate(row[:GRID_COLS]):
                    g.level[y][x] = v & 15
        start = SurfaceGrid.cols.offset
        data = bytes(g)[start:SurfaceGrid.reserved.offset]
        return self._update(self.s.grid.h, Surface.grid.offset + start, data)

    def set_arc(self, level, dot=None, rings=RINGS, intensity=15):
        """level: per ring 64 levels; dot: per ring turns 0..1, None or < 0: none. True: changed."""
        a = SurfaceArc()
        a.rings, a.intensity = rings, intensity
        for r, ring in enumerate(level[:RINGS]):
            for i, v in enumerate(ring[:RING_LEDS]):
                a.level[r][i] = v & 15
        for r in range(RINGS):
            d = dot[r] if dot is not None and r < len(dot) and dot[r] is not None else -1.0
            a.dot[r] = d
        start = SurfaceArc.rings.offset
        data = bytes(a)[start:SurfaceArc.reserved.offset]
        return self._update(self.s.arc.h, Surface.arc.offset + start, data)

    def set_labels(self, cols, rows, keys=None, title="", groups=(), rings=(), script="", script_kind=SCRIPT_NONE):
        """keys: {(x, y): name} or rows of names; groups: (x1, y1, x2, y2, name[, style]), 0-based
        inclusive. True: changed."""
        lb = SurfaceLabels()
        lb.cols, lb.rows, lb.script_kind = cols, rows, script_kind
        lb.script = _fit(script, 31)
        lb.title = _fit(title, 63)
        for i, name in enumerate(list(rings)[:RINGS]):
            lb.ring[i].value = _fit(name, 15)
        groups = list(groups)[:GROUPS]
        lb.group_count = len(groups)
        for i, g in enumerate(groups):
            x1, y1, x2, y2, name = g[:5]
            o = lb.group[i]
            o.x1, o.y1, o.x2, o.y2 = x1, y1, x2, y2
            o.style = g[5] if len(g) > 5 else GROUP_OUTLINE
            o.name = _fit(name, 16)
        if isinstance(keys, dict):
            items = keys.items()
        else:
            items = (((x, y), n) for y, row in enumerate(keys or ()) for x, n in enumerate(row))
        for (x, y), name in items:
            if name and 0 <= x < GRID_COLS and 0 <= y < GRID_ROWS:
                b = _fit(name, LABEL)
                ctypes.memmove(ctypes.addressof(lb.key[y][x]), b, len(b))
        start = SurfaceLabels.cols.offset
        data = bytes(lb)[start:SurfaceLabels.reserved.offset]
        return self._update(self.s.labels.h, Surface.labels.offset + start, data)

    def set_controls(self, buttons=(), knobs=()):
        """buttons: names or (name, modifier, led) (led 0-15, None: no light); knobs: names or
        (name, steps per turn). True: changed."""
        c = SurfaceControls()
        buttons, knobs = list(buttons)[:BUTTONS], list(knobs)[:KNOBS]
        c.button_count, c.knob_count = len(buttons), len(knobs)
        for i in range(BUTTONS):
            c.button_led[i] = NO_LED
        for i, b in enumerate(buttons):
            b = (b,) if isinstance(b, str) else tuple(b)
            name, modifier, led = b + (None, False, None)[len(b):]
            c.button[i].value = _fit(name, CONTROL_NAME)
            c.button_flags[i] = BUTTON_MODIFIER if modifier else 0
            c.button_led[i] = NO_LED if led is None else led & 15
        for i, k in enumerate(knobs):
            k = (k,) if isinstance(k, str) else tuple(k)
            name, steps = k + (None, 0)[len(k):]
            c.knob[i].value = _fit(name, CONTROL_NAME)
            c.knob_steps[i] = steps
        start = SurfaceControls.button_count.offset
        data = bytes(c)[start:SurfaceControls.reserved.offset]
        return self._update(self.s.controls.h, Surface.controls.offset + start, data)

    def set_display(self, format, width, height, resources=""):
        """The display's descriptor (format DISPLAY_*, pixels, the resources path). True: changed."""
        d = SurfaceDisplay()
        d.format, d.width, d.height = format, width, height
        d.resources = _fit(resources, DISPLAY_PATH - 1)
        start, end = SurfaceDisplay.format.offset, SurfaceDisplay.which.offset
        return self._update(self.s.display.h, Surface.display.offset + start, bytes(d)[start:end])

    def publish_display(self, data):
        """A frame (bytes, at most DISPLAY_MAX) into the buffer the host isn't told to read, then
        the flip (easempe_surface_display_publish). False: too long."""
        n = len(data)
        if n > DISPLAY_MAX:
            return False
        d = self.s.display
        i = d.which ^ 1
        frame = (d.frame + 1) & 0xFFFFFFFF or 1
        b = d.buf[i]
        g = b.generation
        b.generation = (g | 1) & 0xFFFFFFFF
        fence()
        ctypes.memmove(self.addr + Surface.display_data.offset + i * DISPLAY_MAX, bytes(data), n)
        b.length, b.frame = n, frame
        fence()
        b.generation = ((g | 1) + 1) & 0xFFFFFFFF
        fence()
        d.which = i
        fence()
        d.frame = frame
        return True

    # -- the events

    @property
    def dropped(self):
        return self.s.ring.dropped

    def pop(self):
        """The oldest event, None if there is none."""
        r = self.s.ring
        tail = r.tail
        head = r.head
        if head == tail:
            return None
        fence()
        off = Surface.events.offset + (tail & (EVENTS - 1)) * ctypes.sizeof(SurfaceEvent)
        ev = SurfaceEvent.from_buffer_copy(ctypes.string_at(self.addr + off, ctypes.sizeof(SurfaceEvent)))
        fence()
        r.tail = (tail + 1) & 0xFFFFFFFF
        return Event(*(getattr(ev, f) for f in Event._fields))

    def pop_all(self, limit=EVENTS):
        out = []
        while len(out) < limit:
            ev = self.pop()
            if ev is None:
                break
            out.append(ev)
        return out

    def flush(self):
        self.s.ring.tail = self.s.ring.head

    def wait(self, timeout_ms=HEARTBEAT_MS):
        """Sleep until the ring has events, at most timeout_ms (None: no limit). True: events are
        there (easempe_surface_wait's protocol: waiting set, the ring checked again, the sleep on
        head, waiting cleared)."""
        r = self.s.ring
        tail = r.tail
        r.waiting = 1
        fence()
        head = r.head
        if head == tail:
            if FUTEX:
                e = futex(self.addr + Surface.ring.offset + SurfaceRing.head.offset, FUTEX_WAIT, head, timeout_ms)
                if e < 0 and -e not in (errno.EAGAIN, errno.EINTR, errno.ETIMEDOUT):
                    r.waiting = 0
                    raise OSError(-e, os.strerror(-e))
            elif timeout_ms:
                time.sleep(timeout_ms / 1000)
            head = r.head
        r.waiting = 0
        return head != tail


class Host(_Mapped):
    """The host's side (ease-mpe): claims the file, reads the blocks, writes the events."""

    @classmethod
    def attach(cls, path, name="ease-mpe"):
        """Map and claim a client's file. OSError: EWOULDBLOCK (another host has it), EPROTO
        (not a surface of this major version), ENOENT."""
        fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if os.fstat(fd).st_size < SIZE:
                raise OSError(errno.EPROTO, "not a surface file", path)
            mm = mmap.mmap(fd, SIZE)
        except OSError:
            os.close(fd)
            raise
        h = cls(path, fd, mm)
        s = h.s
        if (s.header.magic != MAGIC or s.header.version_major != VERSION_MAJOR or s.header.size < SIZE
                or s.ring.capacity != EVENTS or s.ring.slot_size != ctypes.sizeof(SurfaceEvent)):
            h.close()
            raise OSError(errno.EPROTO, "not a surface of this version", path)
        h._held = set()
        h._ring_keys = 0
        h._buttons = 0
        s.header.host_name = _fit(name, 31)
        s.header.host_id = (s.header.host_id + 1) & 0xFFFFFFFF or 1
        s.header.host_pid = os.getpid()
        h.heartbeat()
        h._write_held()
        h._write_buttons()
        h.push(EV_RESET)
        return h

    def detach(self):
        if self.s is not None:
            hd = self.s.header
            hd.host_flags = 0
            hd.host_heartbeat_ms = 0
            hd.host_pid = 0
        self.close()

    # -- presence

    def heartbeat(self):
        self.s.header.host_heartbeat_ms = beat()

    def set_flags(self, flags):
        self.s.header.host_flags = flags

    def request(self, grid=None, arc=None):
        h = self.s.header
        if grid is not None:
            h.grid_request_cols, h.grid_request_rows = grid
        if arc is not None:
            h.arc_request_rings = arc

    def client_alive(self):
        h = self.s.header
        return h.client_state != STOPPED and alive(h.client_heartbeat_ms)

    @property
    def client(self):
        h = self.s.header
        return {"name": self._cstr(h.client_name), "title": self._cstr(h.client_title), "instance": h.instance,
                "pid": h.client_pid, "id": h.client_id, "state": h.client_state, "features": h.features,
                "grid": (h.grid_wanted_cols, h.grid_wanted_rows), "arc": h.arc_wanted_rings,
                "events": h.events_wanted}

    # -- the blocks (poll seq at the frame rate, read when it moved)

    def seq(self, block):
        """A block's seq ("grid", "arc", "labels"): it moves only on a change."""
        return getattr(self.s, block).h.seq

    def read_grid(self):
        r = self._read_block("grid")
        if r is None:
            return None
        g = SurfaceGrid.from_buffer_copy(r[1])
        return Grid(r[0], g.cols, g.rows, g.intensity, bytes(g.level))

    def read_arc(self):
        r = self._read_block("arc")
        if r is None:
            return None
        a = SurfaceArc.from_buffer_copy(r[1])
        return Arc(r[0], a.rings, a.intensity, bytes(a.level), tuple(a.dot))

    def read_labels(self):
        r = self._read_block("labels")
        if r is None:
            return None
        lb = SurfaceLabels.from_buffer_copy(r[1])
        cstr = self._cstr
        groups = [Group(g.x1, g.y1, g.x2, g.y2, g.style, cstr(g.name))
                  for g in lb.group[:min(lb.group_count, GROUPS)]]
        keys = {}
        for y in range(min(lb.rows, GRID_ROWS)):
            for x in range(min(lb.cols, GRID_COLS)):
                name = cstr(bytes(lb.key[y][x]))
                if name:
                    keys[(x, y)] = name
        return Labels(r[0], lb.cols, lb.rows, lb.script_kind, cstr(lb.script), cstr(lb.title),
                      [cstr(bytes(lb.ring[i])) for i in range(RINGS)], groups, keys)

    def read_controls(self):
        """Controls(seq, [Button], [Knob]), None while the client writes."""
        r = self._read_block("controls")
        if r is None:
            return None
        c = SurfaceControls.from_buffer_copy(r[1])
        cstr = self._cstr
        buttons = [Button(cstr(bytes(c.button[i])), bool(c.button_flags[i] & BUTTON_MODIFIER),
                          None if c.button_led[i] == NO_LED else c.button_led[i] & 15)
                   for i in range(min(c.button_count, BUTTONS))]
        knobs = [Knob(cstr(bytes(c.knob[i])), c.knob_steps[i]) for i in range(min(c.knob_count, KNOBS))]
        return Controls(r[0], buttons, knobs)

    def read_display_info(self):
        """DisplayInfo(seq, format, width, height, resources), None while the client writes."""
        start, end = SurfaceDisplay.format.offset, SurfaceDisplay.which.offset
        r = self._read(self.s.display.h, Surface.display.offset + start, end - start)
        if r is None:
            return None
        d = SurfaceDisplay.from_buffer_copy(bytes(start) + r[1] + bytes(ctypes.sizeof(SurfaceDisplay) - end))
        return DisplayInfo(r[0], d.format, d.width, d.height, self._cstr(bytes(d.resources)))

    def display_frame(self):
        """The latest frame's number (poll it; 0: none yet)."""
        return self.s.display.frame

    def read_display(self, tries=64):
        """(frame, bytes) of the latest frame, None if there is none yet or the client overtook
        the copy every time (easempe_surface_display_read)."""
        d = self.s.display
        for _ in range(tries):
            i = d.which & 1
            fence()
            b = d.buf[i]
            g1 = b.generation
            if g1 & 1:
                continue
            if g1 == 0:
                return None
            fence()
            n, f = b.length, b.frame
            data = ctypes.string_at(self.addr + Surface.display_data.offset + i * DISPLAY_MAX, min(n, DISPLAY_MAX))
            fence()
            if b.generation != g1:
                continue  # overtaken: the client began the next frame in this buffer
            if d.which & 1 != i:
                continue  # which moved: a newer frame is out (or this one isn't yet): keeps the order
            if n > DISPLAY_MAX:
                return None
            return f, data
        return None

    # -- the events

    def push(self, kind, x=0, y=0, value=0, touch=EV_NO_TOUCH, fx=0, fy=0, z=0, flags=0, time_ns=None):
        """One event into the ring. False: the ring was full (counted in dropped)."""
        r = self.s.ring
        head = r.head
        tail = r.tail
        if ((head - tail) & 0xFFFFFFFF) >= EVENTS:
            r.dropped = (r.dropped + 1) & 0xFFFFFFFF
            return False
        fence()
        ev = SurfaceEvent(now_ns() if time_ns is None else time_ns, kind, touch, x, y, value, fx, fy, z, flags)
        off = Surface.events.offset + (head & (EVENTS - 1)) * ctypes.sizeof(SurfaceEvent)
        ctypes.memmove(self.addr + off, ctypes.addressof(ev), ctypes.sizeof(ev))
        fence()
        r.head = (head + 1) & 0xFFFFFFFF
        return True

    def wake(self):
        """After the pushes: wake the client if it sleeps in wait. False: nobody waits (or no
        futex here)."""
        fence()  # head's store before waiting's load
        if not self.s.ring.waiting or not FUTEX:
            return False
        e = futex(self.addr + Surface.ring.offset + SurfaceRing.head.offset, FUTEX_WAKE, 1)
        if e < 0:
            raise OSError(-e, os.strerror(-e))
        return True

    def _write_held(self):
        held = SurfaceHeld()
        for x, y in self._held:
            held.key[y] |= 1 << x
        held.ring_keys = self._ring_keys
        start = SurfaceHeld.key.offset
        self._update(self.s.held.h, Surface.held.offset + start, bytes(held)[start:SurfaceHeld.reserved.offset])

    def key(self, x, y, down, **extra):
        """A grid key down or up: the held block, then the event (the held block is right even
        when the ring is full)."""
        (self._held.add if down else self._held.discard)((x, y))
        self._write_held()
        return self.push(EV_KEY, x, y, 1 if down else 0, **extra)

    def ring_key(self, ring, down, **extra):
        self._ring_keys = (self._ring_keys | 1 << ring) if down else (self._ring_keys & ~(1 << ring))
        self._write_held()
        return self.push(EV_ENC_KEY, ring, 0, 1 if down else 0, **extra)

    def turn(self, ring, ticks, fine=False, **extra):
        return self.push(EV_ENC, ring, 0, ticks, flags=EV_F_FINE if fine else 0, **extra)

    def _write_buttons(self):
        self._update(self.s.buttons_held.h, Surface.buttons_held.offset + SurfaceButtonsHeld.buttons.offset,
                     bytes(u32(self._buttons)))

    def button(self, index, down, **extra):
        """A button down or up: the held buttons, then EV_BUTTON (easempe_surface_push_button)."""
        if not 0 <= index < BUTTONS:
            return False
        self._buttons = (self._buttons | 1 << index) if down else (self._buttons & ~(1 << index))
        self._write_buttons()
        return self.push(EV_BUTTON, index, 0, 1 if down else 0, **extra)

    def knob(self, index, steps, fine=False, **extra):
        """A knob turned by steps (+ clockwise) (easempe_surface_push_knob)."""
        if not 0 <= index < KNOBS:
            return False
        return self.push(EV_KNOB, index, 0, steps, flags=EV_F_FINE if fine else 0, **extra)

    def reset(self):
        """Every key and button up (the surface hidden, the touches lost)."""
        self._held.clear()
        self._ring_keys = 0
        self._buttons = 0
        self._write_held()
        self._write_buttons()
        return self.push(EV_RESET)
