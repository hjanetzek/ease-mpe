# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The remote grid's host from other threads (grid_host.py, "Threads"; doc/EMBEDDING.md): the
posts (a controller's keys, buttons, knobs, rings and ring keys without a finger: written at once,
a finger and a post on one key held until both let go, the control socket's errors), the same
through the native engine (event for event as the Python writer), the snapshot (plain Python,
seqlocked reads, a part taken over while its seq stays, safe while tick attaches and detaches),
a stress run (the driving thread ticking and touching, a poster and a snapshot reader at once, the
client popping: the ring's events and the held blocks consistent, the hand-over too), and several
hosts with one native engine (Instrument.set_grid_host: it writes for the shown one only, the old
one's keys up)."""

import os
import random
import shutil
import tempfile
import threading
import time
import unittest

from ease_mpe import native
from ease_mpe import surface_shm as shm
from ease_mpe.grid_host import GridHost, SurfaceError
from ease_mpe.instrument import Instrument
from ease_mpe.settings import Settings
from ease_mpe.touch import CANCEL, DOWN, MOVE, UP, TouchEvent

from tests.test_grid_native import ParityCase, script

PARTS = shm.F_GRID | shm.F_BUTTONS | shm.F_KNOBS | shm.F_ARC | shm.F_LABELS


class Clock:
    def __init__(self):
        self.ms = 1_000_000

    def __call__(self):
        return self.ms


class HostCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ease-grid-threads-")
        self.clients = []
        self.hosts = []
        self.engines = []

    def tearDown(self):
        for h in self.hosts:
            h.close()
        for e in self.engines:
            e.close()
        for c in self.clients:
            if c.s is not None:
                c.remove()
        shutil.rmtree(self.dir, ignore_errors=True)

    def client(self, name="test", instance=0, features=PARTS, size=(16, 8)):
        c = shm.Client.create(os.path.join(self.dir, f"surface-{name}-{instance}.shm"), name, instance,
                              features=features, title=name)
        c.want(grid=size, arc=4 if features & shm.F_ARC else 0)
        if features & (shm.F_BUTTONS | shm.F_KNOBS):
            c.set_controls(["K1", "K2", "K3"], ["E1", "E2", "E3"])
        c.set_state(shm.READY)
        self.clients.append(c)
        return c

    def host(self, choice="auto", clock=None, **kw):
        h = GridHost(self.dir, choice=choice, **({"clock": clock} if clock else {}), **kw)
        self.hosts.append(h)
        return h

    def engine(self):
        e = native.NativeEngine(device=None, rt_priority=0)
        self.engines.append(e)
        return e

    @staticmethod
    def evs(c):
        return [(e.kind, e.touch, e.x, e.y, e.value, e.flags) for e in c.pop_all()]


class PostTest(HostCase):
    def test_keys(self):
        c = self.client()
        h = self.host()
        h.set_active(True)
        c.pop_all()
        self.assertTrue(h.post_key(2, 3, True, time_ns=111))
        self.assertFalse(h.post_key(2, 3, True))  # held by a post already
        got = c.pop_all()
        self.assertEqual([(e.kind, e.touch, e.x, e.y, e.value, e.flags, e.time_ns) for e in got],
                         [(shm.EV_KEY, shm.EV_NO_TOUCH, 2, 3, 1, 0, 111)])
        self.assertEqual(c.read_held()[1], {(2, 3)})
        self.assertEqual(h.held(), {(2, 3)})
        # A finger on the same key: no event; the post lets go, the finger still holds it
        h.touch(DOWN, 7, 2.5 / 16, 3.5 / 8, 1_000)
        self.assertTrue(h.post_key(2, 3, False))
        self.assertFalse(h.post_key(2, 3, False))  # not held by a post
        self.assertEqual(c.pop_all(), [])
        self.assertEqual(c.read_held()[1], {(2, 3)})
        h.touch(UP, 7, 2.5 / 16, 3.5 / 8, 2_000)
        self.assertEqual(self.evs(c), [(shm.EV_KEY, 0, 2, 3, 0, 0)])
        # The finger first: the post adds nothing, the finger's lift nothing, the post's up the up
        h.touch(DOWN, 8, 5.5 / 16, 1.5 / 8, 3_000)
        h.post_key(5, 1, True)
        h.touch(UP, 8, 5.5 / 16, 1.5 / 8, 4_000)
        self.assertEqual(self.evs(c), [(shm.EV_KEY, 0, 5, 1, 1, 0)])
        self.assertEqual(c.read_held()[1], {(5, 1)})
        h.post_key(5, 1, False)
        self.assertEqual(self.evs(c), [(shm.EV_KEY, shm.EV_NO_TOUCH, 5, 1, 0, 0)])
        self.assertEqual(c.read_held()[1], set())
        # Out of range: the control socket's errors; up of a key never posted: no change
        with self.assertRaisesRegex(SurfaceError, "no key 16,0"):
            h.post_key(16, 0, True)
        self.assertFalse(h.post_key(16, 0, False))
        # The grid hidden: every key up (EV_RESET), the posts forgotten
        h.set_visible(True)
        h.post_key(0, 0, True)
        h.set_visible(False)
        self.assertEqual([e[0] for e in self.evs(c)], [shm.EV_KEY, shm.EV_RESET])
        self.assertFalse(h.post_key(0, 0, False))
        self.assertEqual(h.held(), set())

    def test_no_client(self):
        h = self.host()
        h.set_active(True)
        with self.assertRaisesRegex(SurfaceError, "no client"):
            h.post_key(0, 0, True)
        with self.assertRaisesRegex(SurfaceError, "no client"):
            h.post_button(0, True)
        self.assertFalse(h.post_button(0, False))

    def test_parts(self):
        c = self.client()
        h = self.host()
        h.set_active(True)  # no view: no layout; the posts don't need one
        c.pop_all()
        self.assertTrue(h.post_button(0, True, time_ns=5))
        self.assertFalse(h.post_button(0, True))
        h.post_knob(1, -3, fine=True)
        h.post_ring(2, 40)
        self.assertTrue(h.post_ring_key(3, True))
        self.assertEqual(self.evs(c), [(shm.EV_BUTTON, shm.EV_NO_TOUCH, 0, 0, 1, 0),
                                       (shm.EV_KNOB, shm.EV_NO_TOUCH, 1, 0, -3, shm.EV_F_FINE),
                                       (shm.EV_ENC, shm.EV_NO_TOUCH, 2, 0, 40, 0),
                                       (shm.EV_ENC_KEY, shm.EV_NO_TOUCH, 3, 0, 1, 0)])
        self.assertEqual(c.read_buttons_held()[1], 1)
        self.assertEqual(c.read_held()[2], 8)
        # The control socket's press of the same button is another holder
        h.set_view(1280, 800)
        h.frame_parts()  # the controls block: the layout's buttons
        self.assertTrue(h.press("button", 0, True))
        self.assertTrue(h.post_button(0, False))
        self.assertEqual(c.pop_all(), [])
        h.press("button", 0, False)
        self.assertEqual(self.evs(c), [(shm.EV_BUTTON, shm.EV_NO_TOUCH, 0, 0, 0, 0)])
        # Hiding the controls lets go of the fingers' and the control socket's, not the posts'
        h.post_button(1, True)
        h.set_show(controls=False)
        self.assertEqual(c.pop_all()[-1].x, 1)  # only the post's down
        self.assertEqual(c.read_buttons_held()[1], 2)
        self.assertTrue(h.post_button(1, False))
        h.post_ring_key(3, False)
        self.assertEqual(c.read_buttons_held()[1], 0)
        self.assertEqual(c.read_held()[2], 0)
        # The errors: the client's own counts
        for call, text in ((lambda: h.post_button(3, True), "no button 3: buttons 0..2"),
                           (lambda: h.post_knob(3, 1), "no knob 3: knobs 0..2"),
                           (lambda: h.post_ring(4, 1), "no ring 4: rings 0..3"),
                           (lambda: h.post_ring_key(-1, True), "no ring key -1")):
            with self.assertRaisesRegex(SurfaceError, text):
                call()

    def test_not_offered(self):
        self.client(features=shm.F_GRID)
        h = self.host()
        h.set_active(True)
        with self.assertRaisesRegex(SurfaceError, "has no buttons"):
            h.post_button(0, True)
        with self.assertRaisesRegex(SurfaceError, "has no knobs"):
            h.post_knob(0, 1)
        with self.assertRaisesRegex(SurfaceError, "has no arc"):
            h.post_ring(0, 1)


class SnapshotTest(HostCase):
    def test_contents(self):
        h = self.host()
        self.assertIsNone(h.snapshot()["client"])
        c = self.client()
        c.set_grid([[(x + y) % 16 for x in range(16)] for y in range(8)], 16, 8, intensity=12)
        c.set_arc([[i % 16 for i in range(64)]] * 2, rings=2)
        c.set_labels(16, 8, {(1, 2): "kick"}, title="page", script="demo")
        h.set_active(True)
        h.post_key(3, 4, True)
        h.post_button(2, True)
        snap = h.snapshot()
        self.assertEqual(snap["client"], {"name": "test", "instance": 0, "label": "test-0", "title": "test",
                                          "state": "READY", "features": ["grid", "arc", "labels", "buttons", "knobs"],
                                          "alive": True})
        self.assertEqual(snap["status"], "ready")
        self.assertEqual((snap["grid"]["cols"], snap["grid"]["rows"], snap["grid"]["intensity"]), (16, 8, 12))
        self.assertEqual(snap["grid"]["levels"][2][:3], [2, 3, 4])
        self.assertEqual(snap["arc"]["rings"], 2)
        self.assertEqual(snap["arc"]["levels"][1][17], 1)
        self.assertEqual(snap["labels"]["keys"], [{"x": 1, "y": 2, "text": "kick"}])
        self.assertEqual((snap["labels"]["title"], snap["labels"]["script"]), ("page", "demo"))
        self.assertEqual([b["name"] for b in snap["controls"]["buttons"]], ["K1", "K2", "K3"])
        self.assertEqual(snap["controls"]["knobs"][0], {"name": "E1", "steps": 0})
        self.assertEqual(snap["held"]["keys"], [[3, 4]])
        self.assertEqual(snap["held"]["buttons"], [2])
        self.assertEqual(sorted(snap["changed"]), ["arc", "controls", "grid", "held", "labels"])
        # Unchanged parts are taken over unread; a changed one is read again
        again = h.snapshot(since=snap)
        self.assertEqual(again["changed"], [])
        self.assertIs(again["grid"], snap["grid"])
        c.set_grid([[15] * 16 for _ in range(8)], 16, 8)
        h.post_key(3, 4, False)
        third = h.snapshot(since=again)
        self.assertEqual(sorted(third["changed"]), ["grid", "held"])
        self.assertEqual(third["grid"]["levels"][0][0], 15)
        self.assertEqual(third["held"]["keys"], [])
        self.assertIs(third["labels"], snap["labels"])
        # Another client: nothing taken over from the last one
        h.set_active(False)
        self.assertIsNone(h.snapshot(since=third)["client"])
        h.set_active(True)
        fourth = h.snapshot(since=third)
        self.assertEqual(len(fourth["changed"]), 5)

    def test_while_attaching(self):
        """Snapshots from another thread while tick's attach and detach swap the mapping: no
        crash, every snapshot of a client whole."""
        self.client()
        h = self.host()
        stop = threading.Event()
        errors = []
        seen = [0]

        def reader():
            last = None
            while not stop.is_set():
                try:
                    snap = h.snapshot(since=last)
                    if snap["client"] is not None:
                        assert snap["client"]["name"] == "test", snap["client"]
                        seen[0] += 1
                    last = snap
                except Exception as e:  # pragma: no cover - the failure
                    errors.append(e)
                    return
        th = threading.Thread(target=reader)
        th.start()
        try:
            for _ in range(200):
                h.set_active(True)
                h.tick()
                h.set_active(False)
        finally:
            stop.set()
            th.join(5)
        self.assertEqual(errors, [])
        self.assertGreater(seen[0], 0)


def replay(events, keys, buttons):
    """The client's view of the events: keys and buttons held; AssertionError on a down of one
    held or an up of one not held (two producers would interleave like that)."""
    for e in events:
        if e.kind == shm.EV_RESET:
            keys.clear()
            buttons.clear()
        elif e.kind == shm.EV_KEY:
            k = (e.x, e.y)
            if e.value:
                assert k not in keys, f"key {k} down twice"
                keys.add(k)
            else:
                assert k in keys, f"key {k} up while not down"
                keys.discard(k)
        elif e.kind == shm.EV_BUTTON:
            if e.value:
                assert e.x not in buttons, f"button {e.x} down twice"
                buttons.add(e.x)
            else:
                assert e.x in buttons, f"button {e.x} up while not down"
                buttons.discard(e.x)
        elif e.kind not in (shm.EV_KNOB, shm.EV_ENC, shm.EV_ENC_KEY, shm.EV_KEY_MOVE):
            raise AssertionError(f"event kind {e.kind}")


class StressTest(HostCase):
    """tick at the frame rate with touches on the driving thread, posts and snapshots from two
    others, the client popping in a fourth: the ring's events consistent (no key down twice, no up
    without a down), none dropped, the held block and buttons as the events say at the end."""

    def run_stress(self, engine=None, hand_over=False, seconds=1.0):
        c = self.client()
        h = self.host()
        h.set_active(True)
        h.set_visible(True)
        h.set_view(1280, 800)
        if engine is not None:
            engine.start()  # its thread writes (without it the commands wait for a sync)
            h.set_native(engine)
            self.assertTrue(h.native_writes)
        c.pop_all()
        got = []
        stop = threading.Event()
        stop_posting = threading.Event()
        errors = []
        posted = [0]

        def client_loop():
            while not stop.is_set() or c.s.ring.head != c.s.ring.tail:
                c.heartbeat()
                c.wait(5)
                got.extend(c.pop_all())

        def poster():
            rnd = random.Random(1)
            held_keys, held_buttons = set(), set()
            try:
                while not stop_posting.is_set():
                    r = rnd.random()
                    if r < 0.5:
                        k = (rnd.randrange(16), rnd.randrange(8))
                        h.post_key(*k, k not in held_keys)
                        (held_keys.discard if k in held_keys else held_keys.add)(k)
                    elif r < 0.8:
                        b = rnd.randrange(3)
                        h.post_button(b, b not in held_buttons)
                        (held_buttons.discard if b in held_buttons else held_buttons.add)(b)
                    else:
                        h.post_knob(rnd.randrange(3), rnd.choice((-2, -1, 1, 2)))
                    posted[0] += 1
                    time.sleep(0.0002)
                for k in held_keys:
                    h.post_key(*k, False)
                for b in held_buttons:
                    h.post_button(b, False)
            except Exception as e:  # pragma: no cover - the failure
                errors.append(e)

        def snapshots():
            last = None
            try:
                while not stop.is_set():
                    last = h.snapshot(since=last)
                    for x, y in last["held"]["keys"] if last["held"] else []:
                        assert 0 <= x < 16 and 0 <= y < 8
                    time.sleep(0.001)  # a poller's pace (a spinning one would starve the others of the GIL)
            except Exception as e:  # pragma: no cover - the failure
                errors.append(e)

        threads = [threading.Thread(target=f) for f in (client_loop, poster, snapshots)]
        for th in threads:
            th.start()
        rnd = random.Random(2)
        down = {}
        t_us = 10_000_000
        frames = 0
        try:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                frames += 1
                h.tick()
                h.frame()
                h.frame_parts()
                for _ in range(3):
                    t_us += 1000
                    tid = rnd.randrange(4)
                    x, y = rnd.random(), rnd.random()
                    if tid in down:
                        kind = MOVE if rnd.random() < 0.7 else (UP if rnd.random() < 0.9 else CANCEL)
                    else:
                        kind = DOWN
                    h.touch(kind, tid, x, y, t_us)
                    if kind == DOWN:
                        down[tid] = True
                    elif kind != MOVE:
                        down.pop(tid)
                h.flush()
                if hand_over and frames % 20 == 0:
                    h.set_native(None if h.native_writes else engine)
                time.sleep(0.004)
            for tid in list(down):
                h.touch(UP, tid, None, None, t_us + 1000)
            h.flush()
        finally:
            stop_posting.set()
            threads[1].join(10)  # the poster lets go of what it holds first
            stop.set()
            if engine is not None:
                engine.sync()
            for th in (threads[0], threads[2]):
                th.join(10)
        self.assertEqual(errors, [])
        self.assertGreater(posted[0], 100)
        self.assertGreater(len(got), 200)
        self.assertEqual(c.s.ring.dropped, 0)
        keys, buttons = set(), set()
        replay(got, keys, buttons)
        self.assertEqual(keys, set())
        self.assertEqual(buttons, set())
        self.assertEqual(c.read_held()[1], set())
        self.assertEqual(c.read_buttons_held()[1], 0)
        self.assertEqual(h.held(), set())

    def test_python_writer(self):
        self.run_stress()

    @unittest.skipUnless(native.available(), "libeasempe not available")
    def test_native_writer(self):
        self.run_stress(self.engine())

    @unittest.skipUnless(native.available(), "libeasempe not available")
    def test_hand_over(self):
        self.run_stress(self.engine(), hand_over=True)


@unittest.skipUnless(native.available(), "libeasempe not available")
class PostParityTest(ParityCase):
    """Posted keys among the touches: the engine writes them as the Python host does."""

    def test_random(self):
        for seed in range(4):
            for events in (0, shm.WANT_KEY_POS | shm.WANT_KEY_MOVE):
                cp, hp, cn, hn, engine = self.pair(events=events)
                rnd = random.Random(seed)
                posted = set()
                for kind, tid, x, y, t, p, s, m in script(seed, steps=120):
                    if rnd.random() < 0.25:
                        k = (rnd.randrange(16), rnd.randrange(8)) if not posted or rnd.random() < 0.5 \
                            else rnd.choice(sorted(posted))
                        down = k not in posted
                        (posted.add if down else posted.discard)(k)
                        for h in (hp, hn):
                            h.post_key(*k, down, time_ns=t * 1000 + 1)
                    hp.touch(kind, tid, x, y, t, p, s, m)
                    hn.touch(kind, tid, x, y, t, p, s, m)
                for k in sorted(posted):
                    hp.post_key(*k, False, time_ns=1)
                    hn.post_key(*k, False, time_ns=1)
                for tid in range(6):  # the script may leave a finger that landed again
                    hp.touch(UP, tid, None, None, 99_000_000)
                    hn.touch(UP, tid, None, None, 99_000_000)
                hp.flush()
                engine.sync()
                self.same(cp, cn, f"seed {seed}, events {events}")
                self.assertEqual(cn.read_held()[1], set())
                self.tearDown()
                self.setUp()


@unittest.skipUnless(native.available(), "libeasempe not available")
class ShownHostTest(HostCase):
    """Two hosts (two clients) and one native engine: it writes for the shown one only; switching
    hands it over (the old one's keys up, no double producer); a finger held across the switch
    doesn't press on the new one."""

    def watch(self, h):
        calls = []
        for name in ("push", "key", "reset"):
            fn = getattr(h.host, name)

            def wrapped(*a, _fn=fn, _name=name, **kw):
                calls.append((_name, h.native_writes))
                return _fn(*a, **kw)
            setattr(h.host, name, wrapped)
        return calls

    def test_switch(self):
        ca, cb = self.client("test", 0), self.client("test", 1)
        ha, hb = self.host("test-0"), self.host("test-1")
        for h in (ha, hb):
            h.set_active(True)
            h.set_visible(True)
        ca.pop_all()
        cb.pop_all()
        calls = {"a": self.watch(ha), "b": self.watch(hb)}
        engine = self.engine()
        engine.set_device_info(native.device_info(1600, 800, slots=4))
        engine.set_transform(native.make_transform())
        inst = Instrument(None, Settings().updated(surface="grid"))
        inst.set_grid_host(ha)
        inst.attach_native(engine, send_config=False)
        self.assertIs(inst.grid_host, ha)
        self.assertTrue(ha.native_writes)
        self.assertFalse(hb.native_writes)
        EV_SYN, EV_ABS, SLOT, X, Y, TID = 0, 3, 0x2F, 0x35, 0x36, 0x39
        # A mouse touch and a device finger on A
        inst.touch(TouchEvent(DOWN, 1, 1.5 / 16, 0.5 / 8, time=1_000))
        engine.feed_events([(5, 0, EV_ABS, SLOT, 0), (5, 0, EV_ABS, TID, 7), (5, 0, EV_ABS, X, 550),
                            (5, 0, EV_ABS, Y, 50), (5, 0, EV_SYN, 0, 0)])
        engine.sync()
        inst.poll()
        self.assertEqual(ca.read_held()[1], {(1, 0), (5, 0)})
        self.assertEqual(ha.held(), {(1, 0), (5, 0)})
        # B shown: A's keys up, B gets the engine
        inst.set_grid_host(hb)
        self.assertFalse(ha.native_writes)
        self.assertTrue(hb.native_writes)
        self.assertEqual(ca.read_held()[1], set())
        self.assertEqual([e.kind for e in ca.pop_all()][-1], shm.EV_RESET)
        self.assertEqual(ha.held(), set())
        # The finger held across the switch presses nothing on B (until it lifts); the mouse's up
        # goes to B (which doesn't know it); new touches land on B
        engine.feed_events([(5, 20_000, EV_ABS, X, 650), (5, 20_000, EV_SYN, 0, 0)])
        inst.touch(TouchEvent(UP, 1, 1.5 / 16, 0.5 / 8, time=2_000))
        inst.touch(TouchEvent(DOWN, 2, 3.5 / 16, 2.5 / 8, time=3_000))
        engine.sync()
        inst.poll()
        self.assertEqual([(e.kind, e.x, e.y, e.value) for e in cb.pop_all()], [(shm.EV_KEY, 3, 2, 1)])
        self.assertEqual(ca.pop_all(), [])
        # Posts to the shown host go through the engine; the hidden host writes its own
        hb.post_key(9, 1, True)
        ha.post_key(4, 4, True)
        engine.sync()
        self.assertEqual(cb.read_held()[1], {(3, 2), (9, 1)})
        self.assertEqual(ca.read_held()[1], {(4, 4)})
        ha.post_key(4, 4, False)
        # Back to A: B's keys up (the engine's release), A's engine again
        inst.set_grid_host(ha)
        self.assertTrue(ha.native_writes)
        self.assertFalse(hb.native_writes)
        engine.sync()
        self.assertEqual(cb.read_held()[1], set())
        self.assertEqual([e.kind for e in cb.pop_all()][-1], shm.EV_RESET)
        inst.touch(TouchEvent(UP, 2, 3.5 / 16, 2.5 / 8, time=4_000))
        engine.feed_events([(5, 40_000, EV_ABS, TID, -1), (5, 40_000, EV_SYN, 0, 0)])
        inst.touch(TouchEvent(DOWN, 3, 0.5 / 16, 0.5 / 8, time=5_000))
        engine.sync()
        inst.poll()
        self.assertEqual([(e.kind, e.x, e.value) for e in ca.pop_all()],
                         [(shm.EV_KEY, 4, 1), (shm.EV_KEY, 4, 0), (shm.EV_KEY, 0, 1)])
        self.assertEqual(cb.pop_all(), [])
        # No host wrote while the engine wrote for it
        self.assertEqual([c for c in calls["a"] + calls["b"] if c[1]], [])
        # None shown: the engine writes for none
        inst.set_grid_host(None)
        self.assertFalse(ha.native_writes or hb.native_writes)
        self.assertEqual(ca.read_held()[1], set())
        self.assertIsNone(inst.grid_sink)
        inst.detach_native()

    def test_switching_while_touching(self):
        """Switching back and forth while the device's fingers come and go and a thread posts to
        both: each client's events consistent, nothing held at the end."""
        clients = [self.client("test", i) for i in range(2)]
        hosts = [self.host(f"test-{i}") for i in range(2)]
        for h in hosts:
            h.set_active(True)
            h.set_visible(True)
        for c in clients:
            c.pop_all()
        engine = self.engine()
        engine.set_device_info(native.device_info(1600, 800, slots=4))
        engine.set_transform(native.make_transform())
        inst = Instrument(None, Settings().updated(surface="grid"))
        inst.set_grid_host(hosts[0])
        inst.attach_native(engine, send_config=False)
        engine.start()
        got = [[], []]
        stop = threading.Event()
        stop_posting = threading.Event()
        errors = []

        def client_loop():
            while not stop.is_set():
                for i, c in enumerate(clients):
                    c.heartbeat()
                    got[i].extend(c.pop_all())
                time.sleep(0.002)

        def poster():
            rnd = random.Random(3)
            held = [set(), set()]
            try:
                while not stop_posting.is_set():
                    i = rnd.randrange(2)
                    k = (rnd.randrange(16), rnd.randrange(8))
                    down = k not in held[i]
                    hosts[i].post_key(*k, down)
                    (held[i].add if down else held[i].discard)(k)
                    time.sleep(0.0005)
                for i in range(2):
                    for k in held[i]:
                        hosts[i].post_key(*k, False)
            except Exception as e:  # pragma: no cover - the failure
                errors.append(e)
        threads = [threading.Thread(target=client_loop), threading.Thread(target=poster)]
        for th in threads:
            th.start()
        EV_SYN, EV_ABS, SLOT, X, Y, TID = 0, 3, 0x2F, 0x35, 0x36, 0x39
        rnd = random.Random(4)
        try:
            for n in range(300):
                sec, usec = divmod(10_000_000 + n * 3000, 1_000_000)
                slot = rnd.randrange(2)
                tid = -1 if rnd.random() < 0.4 else n
                evs = [(sec, usec, EV_ABS, SLOT, slot), (sec, usec, EV_ABS, TID, tid)]
                if tid >= 0:
                    evs += [(sec, usec, EV_ABS, X, rnd.randrange(1600)), (sec, usec, EV_ABS, Y, rnd.randrange(800))]
                engine.feed_events(evs + [(sec, usec, EV_SYN, 0, 0)])
                inst.touch(TouchEvent(DOWN if n % 2 == 0 else UP, 1, rnd.random(), rnd.random(), time=n * 3000))
                if n % 25 == 0:
                    inst.set_grid_host(hosts[(n // 25) % 2])
                inst.poll()
                for h in hosts:
                    h.tick()
                time.sleep(0.001)
            sec, usec = divmod(20_000_000, 1_000_000)
            engine.feed_events([(sec, usec, EV_ABS, SLOT, 0), (sec, usec, EV_ABS, TID, -1),
                                (sec, usec, EV_ABS, SLOT, 1), (sec, usec, EV_ABS, TID, -1), (sec, usec, EV_SYN, 0, 0)])
            inst.touch(TouchEvent(UP, 1, 0.5, 0.5, time=10_000_000))
            stop_posting.set()
            threads[1].join(10)
            engine.sync()
            time.sleep(0.05)
        finally:
            stop_posting.set()
            stop.set()
            for th in threads:
                th.join(10)
        self.assertEqual(errors, [])
        for i, c in enumerate(clients):
            got[i].extend(c.pop_all())
            self.assertEqual(c.s.ring.dropped, 0)
            keys, buttons = set(), set()
            replay(got[i], keys, buttons)
            self.assertEqual(keys, set(), f"client {i}")
            self.assertEqual(c.read_held()[1], set(), f"client {i}")
        inst.set_grid_host(None)
        inst.detach_native()


if __name__ == "__main__":
    unittest.main()
