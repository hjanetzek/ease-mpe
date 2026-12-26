# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The remote grid's key events written by the native engine (doc/CONTROL_SURFACE_PLAN.md, phase
3) against the Python host's (grid_host.GridHost): the same scripted and random touch sequences
(slides, multitouch, gaps and edges, landing outside, a finger landing again, KEY_MOVE and the
positions on and off, z on and off and smoothed, an overflowing ring), through the Python path
into one client's memory and through the engine (easempe_touch with explicit times, the evdev
replay) into another's: the rings' events and the held blocks byte for byte (EV_RESET's time
aside: the host's clock at the reset). Then the hand-over: one writer at a time, the engine
letting go before the host writes again (a lapsed client, a restarted one, the grid hidden, no
engine), and the engine thread writing while the host ticks."""

import ctypes
import os
import random
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

from ease_mpe import native
from ease_mpe import surface_shm as shm
from ease_mpe.grid_host import SCAN_MS, GridHost
from ease_mpe.settings import Settings
from ease_mpe.touch import CANCEL, DOWN, MOVE, UP

EV_SYN, EV_ABS = 0, 3
SLOT, X, Y, TID, PRESSURE = 0x2F, 0x35, 0x36, 0x39, 0x3A
EV_SIZE = ctypes.sizeof(shm.SurfaceEvent)
HELD_SIZE = ctypes.sizeof(shm.SurfaceHeld)

WANTS = (0, shm.WANT_KEY_POS, shm.WANT_KEY_MOVE, shm.WANT_KEY_POS | shm.WANT_KEY_MOVE)
Z_OFF = Settings()
Z_PRESSURE = Settings().updated(z_source="pressure", z_in_min=10, z_in_max=200, z_curve=1.7, z_smooth=25)
Z_AREA = Settings().updated(z_source="area", z_in_min=0, z_in_max=900, z_curve=0.6)


class Clock:
    def __init__(self):
        self.ms = 1_000_000

    def __call__(self):
        return self.ms


def snapshot(c: shm.Client) -> tuple:
    """The ring's slots (EV_RESET's time zeroed), head, dropped and the held block, as bytes."""
    raw = bytearray(ctypes.string_at(c.addr + shm.Surface.events.offset, shm.EVENTS * EV_SIZE))
    for i in range(shm.EVENTS):
        if raw[i * EV_SIZE + 8] == shm.EV_RESET:
            raw[i * EV_SIZE:i * EV_SIZE + 8] = bytes(8)
    held = ctypes.string_at(c.addr + shm.Surface.held.offset, HELD_SIZE)
    return bytes(raw), c.s.ring.head, c.s.ring.dropped, held


def events(c: shm.Client) -> list[tuple]:
    """The events written (the oldest the ring still has), readable, for the failure messages."""
    head = c.s.ring.head
    out = []
    for n in range(max(0, head - shm.EVENTS), head):
        e = c.s.events[n % shm.EVENTS]
        out.append((e.kind, e.touch, e.x, e.y, e.value, e.fx, e.fy, e.z, e.flags,
                    0 if e.kind == shm.EV_RESET else e.time_ns))
    return out


def script(seed: int, steps: int = 160, ids: int = 6) -> list[tuple]:
    """A random touch sequence: (kind, id, x, y, time_us, pressure, size, minor)."""
    rnd = random.Random(seed)
    t = 5_000_000
    down: dict[int, tuple[float, float]] = {}
    out = []

    def pos():
        if rnd.random() < 0.1:
            return rnd.uniform(-0.2, 1.2), rnd.uniform(-0.2, 1.2)  # off the grid
        if rnd.random() < 0.15:
            return rnd.randrange(0, 33) / 32, rnd.randrange(0, 17) / 16  # on key edges
        return rnd.random(), rnd.random()

    def contact():
        p = None if rnd.random() < 0.2 else rnd.randrange(0, 255)
        major = None if rnd.random() < 0.3 else rnd.randrange(1, 40)
        minor = None if major is None or rnd.random() < 0.5 else rnd.randrange(1, 40)
        return p, major, minor

    for _ in range(steps):
        t += rnd.choice((0, 1, 3, 8, 16, 40)) * 1000
        tid = rnd.randrange(ids)
        if tid not in down or rnd.random() < 0.05:
            x, y = pos()
            down[tid] = (x, y)
            out.append((DOWN, tid, x, y, t, *contact()))
            continue
        r = rnd.random()
        x0, y0 = down[tid]
        if r < 0.15:
            out.append((UP if r < 0.12 else CANCEL, tid, x0, y0, t, None, None, None))
            del down[tid]
        else:
            if rnd.random() < 0.5:  # a small move (mostly within the key)
                x, y = x0 + rnd.uniform(-0.02, 0.02), y0 + rnd.uniform(-0.03, 0.03)
            else:
                x, y = pos()
            down[tid] = (x, y)
            out.append((MOVE, tid, x, y, t, *contact()))
    for tid, (x, y) in down.items():
        t += 1000
        out.append((UP, tid, x, y, t, None, None, None))
    return out


class ParityCase(unittest.TestCase):
    def setUp(self):
        self.dirs = []
        self.clients = []
        self.hosts = []
        self.engines = []
        self.clock = Clock()

    def tearDown(self):
        for h in self.hosts:
            h.close()
        for e in self.engines:
            e.close()
        for c in self.clients:
            if c.s is not None:
                c.remove()
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)

    def later(self, ms):
        self.clock.ms += ms

    def pair(self, size=(16, 8), events=0, slide=True, settings=Z_OFF, device=None):
        """Two clients (one per directory) with a host each: Python's writes itself, the other
        hands the writing to an engine."""
        out = []
        for name in ("py", "native"):
            d = tempfile.mkdtemp(prefix=f"ease-grid-{name}-")
            self.dirs.append(d)
            c = shm.Client.create(os.path.join(d, "surface-test-0.shm"), "test", 0, features=shm.F_GRID)
            c.want(grid=size, events=events)
            c.set_state(shm.READY)
            self.clients.append(c)
            h = GridHost(d, slide=slide, clock=self.clock)
            h.settings = settings
            self.hosts.append(h)
            h.set_active(True)
            out += [c, h]
        engine = native.NativeEngine(device=None, rt_priority=0)
        self.engines.append(engine)
        if device is not None:
            engine.set_device_info(device)
            engine.set_transform(native.make_transform())
        out[3].set_native(engine)
        self.assertTrue(out[3].native_writes)
        self.assertFalse(out[1].native_writes)
        return (*out, engine)

    def same(self, py: shm.Client, nat: shm.Client, what: str = ""):
        self.assertEqual(events(nat), events(py), what)
        self.assertEqual(snapshot(nat), snapshot(py), what)


@unittest.skipUnless(native.available(), "libeasempe not available")
class ParityTest(ParityCase):
    def run_script(self, steps, **kw):
        cp, hp, cn, hn, engine = self.pair(**kw)
        for kind, tid, x, y, t, p, s, m in steps:
            hp.touch(kind, tid, x, y, t, p, s, m)
            hn.touch(kind, tid, x, y, t, p, s, m)  # to the engine (easempe_touch_ex)
        hp.flush()
        engine.sync()
        self.assertGreater(cp.s.ring.head, 1)
        self.same(cp, cn, repr(kw))
        return cp, cn

    def test_scripted(self):
        k = lambda x, y, fx=0.5, fy=0.5, cols=16, rows=8: ((x + fx) / cols, (y + fy) / rows)  # noqa: E731
        steps = [
            (DOWN, 1, *k(1, 2, 0.25, 0.75), 1_000_000, 50, 10, 8),
            (MOVE, 1, *k(1, 2, 0.9, 0.1), 1_002_000, 70, 12, None),   # within the key
            (MOVE, 1, *k(2, 2, 0.1), 1_004_000, 90, None, None),      # slides on
            (DOWN, 2, *k(2, 2), 1_005_000, 30, None, None),           # a second finger on the held key
            (DOWN, 3, *k(9, 5), 1_005_000, None, 5, 5),
            (MOVE, 1, *k(3, 2), 1_006_000, 90, None, None),           # leaves it: 2 still holds it
            (UP, 2, *k(2, 2), 1_007_000, None, None, None),           # the last finger: up
            (MOVE, 3, 1.3, 1.4, 1_008_000, 10, None, None),           # off the edge: the edge key
            (DOWN, 4, 1.1, 0.5, 1_009_000, None, None, None),         # lands outside: ignored
            (MOVE, 4, *k(0, 0), 1_010_000, None, None, None),         # and its moves
            (DOWN, 1, *k(7, 7), 1_011_000, 20, None, None),           # lands again: lifted first
            (MOVE, 5, *k(1, 1), 1_012_000, None, None, None),         # unknown
            (CANCEL, 3, 1.3, 1.4, 1_013_000, None, None, None),
            (UP, 1, *k(7, 7), 1_013_000, None, None, None),
            (DOWN, 6, 1 / 16, 0.0, 1_014_000, None, None, None),      # on the line between two keys
            (MOVE, 6, 1.0, 1.0, 1_015_000, None, None, None),
            (UP, 6, 1.0, 1.0, 1_016_000, None, None, None),
        ]
        for slide in (True, False):
            for events_wanted in WANTS:
                for settings in (Z_OFF, Z_PRESSURE, Z_AREA):
                    self.run_script(steps, slide=slide, events=events_wanted, settings=settings)

    def test_random(self):
        n = 0
        for seed in range(12):
            for size in ((16, 8), (8, 8), (5, 3), (32, 32)):
                kw = {"size": size, "slide": seed % 2 == 0, "events": WANTS[seed % 4],
                      "settings": (Z_OFF, Z_PRESSURE, Z_AREA)[seed % 3]}
                self.run_script(script(seed * 7 + size[0]), **kw)
                n += 1
        self.assertEqual(n, 48)

    def test_overflow(self):
        """More events than the ring holds (the client doesn't read): the same ones dropped, the
        held block right."""
        cp, cn = self.run_script(script(99, steps=900, ids=8), events=shm.WANT_KEY_MOVE)
        self.assertGreater(cp.s.ring.dropped, 0)

    def test_device_replay(self):
        """The engine's evdev frames (several slots; the parser's order: the lifts first, then the
        landings and moves, by slot) against the same touches given to the Python host."""
        info = native.device_info(1600, 800, slots=4, pressure_max=255)
        transform = native.make_transform()
        for slide in (True, False):
            for events_wanted in WANTS:
                cp, hp, cn, hn, engine = self.pair(events=events_wanted, slide=slide, settings=Z_PRESSURE,
                                                   device=info)
                rnd = random.Random(slide * 10 + events_wanted)
                slots = [{"tid": -1, "x": 0, "y": 0, "p": -1, "reported": -1} for _ in range(4)]
                next_tid = 100
                t = 20_000_000
                for _ in range(120):
                    t += rnd.choice((1, 4, 8, 16)) * 1000
                    evs = []
                    dirty = set()
                    for i in rnd.sample(range(4), rnd.randrange(1, 3)):
                        sl = slots[i]
                        evs.append((SLOT, i))
                        dirty.add(i)
                        if sl["tid"] < 0 or rnd.random() < 0.15:
                            if sl["tid"] >= 0:
                                sl["tid"] = -1
                                evs.append((TID, -1))
                                continue
                            sl["tid"] = next_tid
                            next_tid += 1
                            evs.append((TID, sl["tid"]))
                        sl["x"] = min(1599, max(0, sl["x"] + rnd.randrange(-300, 300)) if rnd.random() < 0.7
                                      else rnd.randrange(0, 1600))
                        sl["y"] = min(799, max(0, sl["y"] + rnd.randrange(-150, 150)))
                        evs += [(X, sl["x"]), (Y, sl["y"])]
                        if rnd.random() < 0.6:
                            sl["p"] = rnd.randrange(0, 256)
                            evs.append((PRESSURE, sl["p"]))
                    sec, usec = divmod(t, 1_000_000)
                    engine.feed_events([(sec, usec, EV_ABS, code, value) for code, value in evs] +
                                       [(sec, usec, EV_SYN, 0, 0)])
                    # mt_parser's frame: the lifts in slot order, then the landings and moves
                    for i, sl in enumerate(slots):
                        if sl["reported"] != -1 and sl["tid"] != sl["reported"]:
                            x, y = native.map_point(transform, info, sl["x"], sl["y"])
                            hp.touch(UP, sl["reported"], x, y, t, sl["p"], None, None)
                            sl["reported"] = -1
                    for i, sl in enumerate(slots):
                        if sl["tid"] == -1:
                            continue
                        x, y = native.map_point(transform, info, sl["x"], sl["y"])
                        pressure = None if sl["p"] < 0 else sl["p"]
                        if sl["reported"] == -1:
                            sl["reported"] = sl["tid"]
                            hp.touch(DOWN, sl["tid"], x, y, t, pressure, None, None)
                        elif i in dirty:
                            hp.touch(MOVE, sl["tid"], x, y, t, pressure, None, None)
                engine.sync()
                self.same(cp, cn, f"slide {slide}, events {events_wanted}")
                self.assertGreater(cp.s.ring.head, 20)

    def test_no_engine_no_change(self):
        """The Python host alone writes what it wrote in phase 2 (one producer, no engine)."""
        cp, hp, cn, hn, engine = self.pair()
        hn.set_native(None)
        self.assertFalse(hn.native_writes)
        for h in (hp, hn):
            h.touch(DOWN, 1, 0.03, 0.06, 1_000_000)
            h.touch(UP, 1, 0.03, 0.06, 1_001_000)
        self.same(cp, cn)


@unittest.skipUnless(native.available(), "libeasempe not available")
class HandOverTest(ParityCase):
    def watch(self, host: shm.Host):
        """Every write of the Python host's shm.Host, while the engine writes: a failure."""
        calls = []
        for name in ("push", "key", "reset"):
            fn = getattr(host, name)

            def wrapped(*a, _fn=fn, _name=name, **kw):
                calls.append((_name, self.h.native_writes))
                return _fn(*a, **kw)
            setattr(host, name, wrapped)
        return calls

    def test_one_writer(self):
        cp, hp, c, h, engine = self.pair(events=shm.WANT_KEY_MOVE)
        self.h = h
        # The Python host's key held before the hand-over goes up first
        h.set_native(None)
        h.touch(DOWN, 1, 0.03, 0.06, 1_000_000)
        self.assertEqual(c.read_held()[1], {(0, 0)})
        calls = self.watch(h.host)
        h.set_native(engine)
        self.assertTrue(h.native_writes)
        self.assertIn("reset", [name for name, _ in calls])
        self.assertEqual([c for c in calls if c[1]], [])
        h.touch(DOWN, 2, 0.09, 0.06, 1_001_000)
        h.touch(MOVE, 2, 0.15, 0.06, 1_002_000)
        h.set_slide(False)  # the engine's config changes, its finger keeps its key
        h.touch(MOVE, 2, 0.21, 0.06, 1_003_000)
        engine.sync()
        h.tick()
        h.frame()
        self.assertEqual([c for c in calls if c[1]], [])  # nothing while the engine writes
        got = [(e.kind, e.x, e.value) for e in c.pop_all()]
        self.assertEqual(got, [(shm.EV_RESET, 0, 0), (shm.EV_KEY, 0, 1), (shm.EV_RESET, 0, 0),
                               (shm.EV_KEY, 1, 1), (shm.EV_KEY, 1, 0), (shm.EV_KEY, 2, 1),
                               (shm.EV_KEY_MOVE, 2, 0)])
        self.assertEqual(c.read_held()[1], {(2, 0)})
        # Back: the engine lets go (EV_RESET), then the host writes
        h.set_native(None)
        self.assertFalse(h.native_writes)
        self.assertEqual([e.kind for e in c.pop_all()], [shm.EV_RESET])
        self.assertEqual(c.read_held()[1], set())
        head = c.s.ring.head
        engine.touch(DOWN, 3, 0.5, 0.5, time_us=1_004_000)  # the engine writes nothing now
        engine.sync()
        self.assertEqual(c.s.ring.head, head)
        h.touch(DOWN, 4, 0.5, 0.5, 1_005_000)
        self.assertEqual([(e.kind, e.x, e.y, e.value) for e in c.pop_all()], [(shm.EV_KEY, 8, 4, 1)])

    def test_lapse_and_restart(self):
        cp, hp, c, h, engine = self.pair()
        c.pop_all()
        h.touch(DOWN, 1, 0.03, 0.06, 1_000_000)
        engine.sync()
        self.assertEqual(c.read_held()[1], {(0, 0)})
        # The client's heartbeat lapses: the engine lets go, the host takes over
        c.s.header.client_heartbeat_ms = shm.beat(shm.now_ms() - shm.LAPSE_MS - 10)
        h.tick()
        self.assertFalse(h.native_writes)
        self.assertEqual(c.read_held()[1], set())
        self.assertEqual([e.kind for e in c.pop_all()], [shm.EV_KEY, shm.EV_RESET])
        # Alive again: the engine writes again
        c.heartbeat()
        h.tick()
        self.assertTrue(h.native_writes)
        h.touch(DOWN, 2, 0.09, 0.06, 1_001_000)
        engine.sync()
        self.assertEqual([(e.kind, e.x) for e in c.pop_all()], [(shm.EV_KEY, 1)])
        # A restarted client (a new file in place): the engine lets go of the old memory before
        # it is unmapped and gets the new one
        path = c.path
        old = c
        self.clients.remove(old)  # its file is replaced: unmapped below, not removed
        c = shm.Client.create(path, "test", 0, features=shm.F_GRID)
        c.want(grid=(16, 8))
        c.set_state(shm.READY)
        self.clients.append(c)
        self.later(SCAN_MS)
        h.tick()
        self.assertTrue(h.native_writes)
        self.assertEqual(h.host.path, path)
        self.assertNotEqual(h.client["id"], old.s.header.client_id)
        self.assertEqual(old.read_held()[1], set())  # the old one's keys went up
        self.assertEqual([e.kind for e in old.pop_all()], [shm.EV_RESET])
        old.close()
        h.touch(DOWN, 3, 0.15, 0.06, 1_002_000)
        engine.sync()
        self.assertEqual([(e.kind, e.x) for e in c.pop_all()], [(shm.EV_RESET, 0), (shm.EV_KEY, 2)])
        # Hidden: every key up, by the engine
        h.set_visible(True)
        h.set_visible(False)
        engine.sync()
        self.assertEqual([e.kind for e in c.pop_all()], [shm.EV_RESET])
        self.assertTrue(h.native_writes)
        # The grid off: the engine lets go first, then the claim goes
        h.set_active(False)
        self.assertFalse(h.native_writes)
        engine.touch(DOWN, 4, 0.5, 0.5, time_us=1_003_000)
        engine.sync()
        self.assertEqual(c.pop_all(), [])

    def test_exited_client(self):
        """A client whose process is gone: the engine lets go at the next tick."""
        cp, hp, c, h, engine = self.pair()
        c.pop_all()
        h.touch(DOWN, 1, 0.03, 0.06, 1_000_000)
        engine.sync()
        gone = subprocess.Popen(["true"])
        gone.wait()
        c.s.header.client_pid = gone.pid
        h.tick()
        self.assertFalse(h.native_writes)
        self.assertEqual([e.kind for e in c.pop_all()], [shm.EV_KEY, shm.EV_RESET])
        self.assertEqual(c.read_held()[1], set())
        engine.touch(DOWN, 2, 0.5, 0.5, time_us=1_001_000)
        engine.sync()
        self.assertEqual(c.pop_all(), [])

    def test_engine_thread(self):
        """The engine thread writing device frames while the host ticks and the client sleeps in
        wait(): every event once, in order."""
        info = native.device_info(1600, 800, slots=2)
        engine = native.NativeEngine(device=None, rt_priority=0)
        self.engines.append(engine)
        d = tempfile.mkdtemp(prefix="ease-grid-thread-")
        self.dirs.append(d)
        c = shm.Client.create(os.path.join(d, "surface-test-0.shm"), "test", 0, features=shm.F_GRID)
        c.want(grid=(16, 8))
        c.set_state(shm.READY)
        self.clients.append(c)
        h = GridHost(d)
        self.hosts.append(h)
        h.set_active(True)
        engine.set_device_info(info)
        engine.set_transform(native.make_transform())
        h.set_native(engine)
        engine.start()
        c.pop_all()
        got = []
        stop = threading.Event()

        def client_loop():
            while not stop.is_set():
                c.heartbeat()
                if c.wait(50):
                    got.extend(c.pop_all())
        th = threading.Thread(target=client_loop)
        th.start()
        try:
            t = time.monotonic_ns() // 1000
            for i in range(60):
                x = 50 + (i % 16) * 100
                sec, usec = divmod(t + i * 2000, 1_000_000)
                engine.feed_events([(sec, usec, EV_ABS, SLOT, 0), (sec, usec, EV_ABS, TID, i),
                                    (sec, usec, EV_ABS, X, x), (sec, usec, EV_ABS, Y, 50), (sec, usec, EV_SYN, 0, 0)])
                sec, usec = divmod(t + i * 2000 + 1000, 1_000_000)
                engine.feed_events([(sec, usec, EV_ABS, TID, -1), (sec, usec, EV_SYN, 0, 0)])
                h.tick()
                h.frame()
                time.sleep(0.001)
            deadline = time.monotonic() + 3
            while len(got) < 120 and time.monotonic() < deadline:
                time.sleep(0.01)
        finally:
            stop.set()
            th.join(3)
        self.assertEqual([(e.x, e.value) for e in got], [(i % 16, v) for i in range(60) for v in (1, 0)])
        h.close()
        self.assertFalse(h.native_writes)


if __name__ == "__main__":
    unittest.main()
