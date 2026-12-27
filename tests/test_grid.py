# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The remote grid's host (grid_host.py) against the reference client (surface_shm.Client) in one
process: discovery, the claim, the heartbeats, the lapse, a restarted client, the size, touches →
key events with and without sliding, the held block, threads; the instrument in grid mode (no
MIDI, the native engine's device touches); grid_demo as a client of a headless ease-mpe."""

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from ease_mpe import native
from ease_mpe import surface_shm as shm
from ease_mpe.grid_host import READY, SCAN_MS, SEARCHING, TAKEN, WAITING, GridHost
from ease_mpe.instrument import Instrument
from ease_mpe.output import RecordingOut
from ease_mpe.settings import Settings
from ease_mpe.touch import DOWN, MOVE, UP, TouchEvent

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Clock:
    def __init__(self):
        self.ms = 1_000_000

    def __call__(self):
        return self.ms


class GridCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ease-grid-")
        self.clients = []
        self.hosts = []
        self.clock = Clock()

    def tearDown(self):
        for h in self.hosts:
            h.close()
        for c in self.clients:
            if c.s is not None:
                c.remove()
        shutil.rmtree(self.dir, ignore_errors=True)

    def client(self, name="demo", instance=0, size=(16, 8), events=0):
        c = shm.Client.create(os.path.join(self.dir, f"surface-{name}-{instance}.shm"), name, instance,
                              features=shm.F_GRID | shm.F_LABELS, title=name)
        c.want(grid=size, events=events)
        c.set_state(shm.READY)
        self.clients.append(c)
        return c

    def host(self, **kw):
        h = GridHost(self.dir, clock=self.clock, **kw)
        self.hosts.append(h)
        return h

    def later(self, ms):
        self.clock.ms += ms

    @staticmethod
    def keys(events):
        return [(e.kind, e.x, e.y, e.value) for e in events if e.kind != shm.EV_RESET]


class DiscoveryTest(GridCase):
    def test_claim_and_presence(self):
        h = self.host()
        h.set_active(True)
        self.assertEqual(h.status, SEARCHING)
        self.assertEqual(h.status_text(), "waiting for a client…")
        c = self.client()
        h.tick()
        self.assertEqual(h.status, SEARCHING)  # the next scan is a second later
        self.later(SCAN_MS)
        self.assertTrue(h.tick())
        self.assertEqual(h.status, READY)
        info = h.info()
        self.assertEqual((info["client"], info["instance"], info["title"], info["label"]), ("demo", 0, "demo",
                                                                                            "demo-0"))
        self.assertEqual(info["clients"], ["demo-0"])
        self.assertEqual(c.s.header.host_pid, os.getpid())
        self.assertTrue(c.host_alive())
        self.assertEqual(c.host_flags, shm.GRID_PLUGGED)
        h.set_visible(True)
        self.assertEqual(c.host_flags, shm.GRID_PLUGGED | shm.GRID_VISIBLE)
        # A second host: taken
        h2 = self.host()
        h2.set_active(True)
        self.assertEqual(h2.status, TAKEN)
        # The claim released on a mode switch
        h.set_active(False)
        self.assertFalse(c.host_alive())
        self.assertEqual(c.s.header.host_flags, 0)
        self.later(SCAN_MS)
        h2.tick()
        self.assertEqual(h2.status, READY)

    def test_starting_client(self):
        """STARTING (a client still starting, e.g. norns before its startup is over): the surface is usable,
        the grid plugged and played; only STOPPED (or a lapse) ends it."""
        c = self.client()
        c.set_state(shm.STARTING)
        h = self.host()
        h.set_active(True)
        h.set_visible(True)
        self.assertEqual(h.status, READY)
        self.assertEqual(c.host_flags, shm.GRID_PLUGGED | shm.GRID_VISIBLE)
        self.assertEqual(h.info()["state"], shm.STARTING)
        c.pop_all()
        h.touch(DOWN, 1, 1.5 / 16, 2.5 / 8)
        h.touch(UP, 1, 1.5 / 16, 2.5 / 8)
        self.assertEqual(self.keys(c.pop_all()), [(shm.EV_KEY, 1, 2, 1), (shm.EV_KEY, 1, 2, 0)])
        c.set_state(shm.READY)
        h.tick()
        self.assertEqual(h.info()["state"], shm.READY)
        self.assertEqual(h.status, READY)
        c.set_state(shm.STOPPED)
        self.later(SCAN_MS)
        h.tick()
        self.assertNotEqual(h.status, READY)

    def test_choice(self):
        self.client("norns", 0)
        self.client("norns", 1)
        self.client("demo", 0)
        h = self.host(choice="norns-1")
        h.set_active(True)
        self.assertEqual(h.info()["label"], "norns-1")
        self.assertEqual(sorted(h.info()["clients"]), ["demo-0", "norns-0", "norns-1"])
        h.set_choice("demo")
        h.tick()
        self.assertEqual(h.info()["label"], "demo-0")
        h.set_choice("auto")  # keeps the one it has
        h.tick()
        self.assertEqual(h.info()["label"], "demo-0")
        h.set_choice("zyn")
        h.tick()
        self.assertEqual((h.status, h.status_text()), (SEARCHING, "waiting for zyn…"))

    def test_heartbeats_and_lapse(self):
        c = self.client()
        h = self.host()
        h.set_active(True)
        h.set_visible(True)
        hd = c.s.header
        hd.host_heartbeat_ms = 0
        self.later(100)
        h.tick()
        self.assertEqual(hd.host_heartbeat_ms, 0)
        self.later(shm.HEARTBEAT_MS)
        h.tick()
        self.assertNotEqual(hd.host_heartbeat_ms, 0)
        # A finger down, then the client's heartbeat lapses: every key up, waiting
        h.touch(DOWN, 1, 0.1, 0.1)
        self.assertEqual(h.held(), {(1, 0)})
        hd.client_heartbeat_ms = shm.beat(shm.now_ms() - shm.LAPSE_MS - 10)
        self.assertTrue(h.tick())
        self.assertEqual((h.status, h.status_text()), (WAITING, "waiting for demo-0…"))
        self.assertEqual(h.held(), set())
        self.assertEqual(c.host_flags, shm.GRID_PLUGGED)  # not visible while the client is gone
        events = c.pop_all()
        self.assertEqual(events[-1].kind, shm.EV_RESET)
        self.assertEqual(c.read_held()[1], set())
        h.touch(DOWN, 2, 0.5, 0.5)  # nobody listens: no event
        self.assertEqual(c.pop_all(), [])
        c.heartbeat()
        h.tick()
        self.assertEqual(h.status, READY)
        self.assertEqual(c.host_flags, shm.GRID_PLUGGED | shm.GRID_VISIBLE)

    def test_exited_client(self):
        """The client's process is gone (killed without an exit handler: READY and a fresh
        heartbeat stay in the file): it lapses at the next tick, not 2 s later."""
        c = self.client()
        h = self.host()
        h.set_active(True)
        h.set_visible(True)
        h.touch(DOWN, 1, 0.1, 0.1)
        c.pop_all()
        c.s.header.client_pid = 0  # unset: not checked
        h.tick()
        self.assertEqual(h.status, READY)
        c.s.header.client_pid = 1  # another user's (EPERM, unless root): alive
        h.tick()
        self.assertEqual(h.status, READY)
        gone = subprocess.Popen(["true"])
        gone.wait()
        c.s.header.client_pid = gone.pid
        self.assertTrue(h.tick())
        self.assertEqual((h.status, h.status_text()), (WAITING, "waiting for demo-0…"))
        self.assertEqual(h.held(), set())
        self.assertEqual(c.host_flags, shm.GRID_PLUGGED)
        self.assertEqual([e.kind for e in c.pop_all()], [shm.EV_RESET])
        self.assertEqual(c.read_held()[1], set())
        # The restart's new file (a live pid) is attached again
        c2 = shm.Client.create(c.path, "demo", 0, features=shm.F_GRID)
        c2.want(grid=(16, 8))
        c2.set_state(shm.READY)
        self.clients.append(c2)
        self.later(SCAN_MS)
        h.tick()
        self.assertEqual(h.status, READY)
        self.assertEqual(h.client["id"], c2.s.header.client_id)

    def test_client_restart(self):
        c = self.client()
        h = self.host()
        h.set_active(True)
        first = h.info()
        self.assertEqual(first["status"], READY)
        old_id = c.s.header.client_id
        c.remove()  # the client ends ...
        self.later(SCAN_MS)
        h.tick()
        self.assertEqual(h.status, SEARCHING)
        c2 = self.client()  # ... and starts again: a new file
        self.later(SCAN_MS)
        h.tick()
        self.assertEqual(h.status, READY)
        self.assertNotEqual(c2.s.header.client_id, old_id)
        self.assertEqual(c2.s.header.host_pid, os.getpid())
        self.assertEqual(c2.pop_all()[0].kind, shm.EV_RESET)
        # Replaced in place (renamed over the old one, the old one still mapped here)
        c3 = shm.Client.create(c2.path, "demo", 0, title="again")
        c3.want(grid=(8, 8))
        self.clients.append(c3)
        self.later(SCAN_MS)
        h.tick()
        self.assertEqual((h.status, h.info()["title"]), (READY, "again"))
        self.assertTrue(c3.host_alive())

    def test_auto_switches_from_a_lapsed_client(self):
        a = self.client("a")
        h = self.host()
        h.set_active(True)
        self.assertEqual(h.info()["label"], "a-0")
        a.s.header.client_heartbeat_ms = shm.beat(shm.now_ms() - shm.LAPSE_MS - 10)
        h.tick()
        self.assertEqual(h.status, WAITING)
        self.client("b")
        self.later(SCAN_MS)
        h.tick()
        self.assertEqual((h.status, h.info()["label"]), (READY, "b-0"))
        self.assertFalse(a.host_alive())

    def test_size(self):
        c = self.client(size=(8, 8))
        h = self.host()
        h.set_active(True)
        hd = c.s.header
        self.assertEqual((hd.grid_request_cols, hd.grid_request_rows), (8, 8))  # the offer: what it wants
        self.assertEqual(h.shape, (8, 8))
        h.set_size("16x16")
        self.assertEqual((hd.grid_request_cols, hd.grid_request_rows), (16, 16))
        self.assertEqual(h.shape, (8, 8))  # until the client follows
        c.want(grid=(16, 16))
        c.set_grid([[1] * 16] * 16, 16, 16)
        h.tick()
        h.frame()
        self.assertEqual(h.shape, (16, 16))
        h.set_size("auto")
        c.want(grid=(16, 8))
        h.tick()
        self.assertEqual((hd.grid_request_cols, hd.grid_request_rows), (16, 8))


class FrameTest(GridCase):
    def test_blocks_only_on_change(self):
        c = self.client()
        h = self.host()
        h.set_active(True)
        self.assertEqual(h.frame(), (True, True))  # the first copy (nothing written yet: seq 0)
        self.assertEqual(h.frame(), (False, False))
        c.set_grid([[3] * 16] * 8, 16, 8, intensity=12)
        c.set_labels(16, 8, {(0, 0): "kick", (1, 0): "snäre-long"}, title="page 1",
                     groups=[(0, 0, 15, 5, "pattern"), (0, 6, 15, 7, "controls", shm.GROUP_REGION)])
        self.assertEqual(h.frame(), (True, True))
        self.assertEqual(h.frame(), (False, False))
        self.assertEqual((h.grid.cols, h.grid.rows, h.grid.intensity, h.grid.level[0]), (16, 8, 12, 3))
        self.assertEqual(h.labels.title, "page 1")
        self.assertEqual(h.labels.keys[(0, 0)], "kick")
        self.assertEqual(len(h.labels.keys[(1, 0)].encode()), 8)
        self.assertEqual([g.name for g in h.labels.groups], ["pattern", "controls"])
        c.set_grid([[3] * 16] * 8, 16, 8, intensity=12)  # the same: no seq move
        self.assertEqual(h.frame(), (False, False))
        c.set_grid([[4] * 16] * 8, 16, 8, intensity=12)
        self.assertEqual(h.frame(), (True, False))


class TouchTest(GridCase):
    def setUp(self):
        super().setUp()
        self.c = self.client()  # 16 x 8: a key is 1/16 wide, 1/8 high
        self.h = self.host()
        self.h.set_active(True)
        self.h.set_visible(True)
        self.c.pop_all()  # the attach's reset

    def at(self, kx, ky, fx=0.5, fy=0.5):
        return (kx + fx) / 16, (ky + fy) / 8

    def check_held(self, events):
        """The held block matches the events (replayed)."""
        held = set()
        for e in events:
            if e.kind == shm.EV_KEY:
                (held.add if e.value else held.discard)((e.x, e.y))
            elif e.kind == shm.EV_RESET:
                held.clear()
        self.assertEqual(self.c.read_held()[1], held)
        self.assertEqual(self.h.held(), held)

    def test_slide(self):
        h = self.h
        log = []
        h.touch(DOWN, 7, *self.at(1, 2), time_us=5_000_000)
        log += self.c.pop_all()
        self.check_held(log)
        h.touch(MOVE, 7, *self.at(1, 2, fx=0.9))  # inside the key: nothing
        self.assertEqual(self.c.pop_all(), [])
        h.touch(MOVE, 7, *self.at(2, 2, fx=0.1))
        new = self.c.pop_all()
        log += new
        self.assertEqual(self.keys(new), [(shm.EV_KEY, 1, 2, 0), (shm.EV_KEY, 2, 2, 1)])
        self.check_held(log)
        h.touch(MOVE, 7, *self.at(3, 3))
        h.touch(UP, 7, *self.at(3, 3))
        log += self.c.pop_all()
        self.assertEqual(self.keys(log), [(shm.EV_KEY, 1, 2, 1), (shm.EV_KEY, 1, 2, 0), (shm.EV_KEY, 2, 2, 1),
                                          (shm.EV_KEY, 2, 2, 0), (shm.EV_KEY, 3, 3, 1), (shm.EV_KEY, 3, 3, 0)])
        self.check_held(log)
        self.assertEqual(log[0].time_ns, 5_000_000_000)  # the touch's time
        self.assertEqual({e.touch for e in log}, {0})

    def test_no_slide(self):
        h = self.h
        h.set_slide(False)
        h.touch(DOWN, 1, *self.at(1, 2))
        h.touch(MOVE, 1, *self.at(5, 6))  # the finger keeps its key
        log = self.c.pop_all()
        self.assertEqual(self.keys(log), [(shm.EV_KEY, 1, 2, 1)])
        self.check_held(log)
        h.touch(UP, 1, *self.at(5, 6))
        log += self.c.pop_all()
        self.assertEqual(self.keys(log), [(shm.EV_KEY, 1, 2, 1), (shm.EV_KEY, 1, 2, 0)])
        self.check_held(log)

    def test_multitouch(self):
        h = self.h
        log = []
        h.touch(DOWN, 10, *self.at(0, 0))
        h.touch(DOWN, 11, *self.at(4, 4))
        h.touch(DOWN, 12, *self.at(0, 0, fx=0.8))  # a second finger on a held key: no event
        log += self.c.pop_all()
        self.assertEqual([(e.x, e.y, e.value, e.touch) for e in log], [(0, 0, 1, 0), (4, 4, 1, 1)])
        self.check_held(log)
        h.touch(UP, 10, *self.at(0, 0))  # one finger still holds it
        self.assertEqual(self.c.pop_all(), [])
        h.touch(MOVE, 12, *self.at(1, 0))  # slides off: the key goes up, the next one down
        h.touch(UP, 11, *self.at(4, 4))
        log += self.c.pop_all()
        self.assertEqual(self.keys(log)[2:], [(shm.EV_KEY, 0, 0, 0), (shm.EV_KEY, 1, 0, 1), (shm.EV_KEY, 4, 4, 0)])
        self.check_held(log)
        self.assertEqual(h.held(), {(1, 0)})
        h.set_visible(False)  # hidden: every key up
        log += self.c.pop_all()
        self.assertEqual(log[-1].kind, shm.EV_RESET)
        self.check_held(log)

    def test_gaps_and_edges(self):
        h = self.h
        self.assertEqual(h.key_at(1 / 16 - 1e-6, 0), (0, 0))  # in the gap: the nearest key
        self.assertEqual(h.key_at(1.2, -0.1), (15, 0))
        h.touch(DOWN, 1, 1.1, 0.5)  # outside the key area: ignored
        self.assertEqual(self.c.pop_all(), [])
        h.touch(DOWN, 2, *self.at(15, 7))
        h.touch(MOVE, 2, 1.3, 1.4)  # slides off the edge: keeps the edge key
        log = self.c.pop_all()
        self.assertEqual(self.keys(log), [(shm.EV_KEY, 15, 7, 1)])

    def test_position_and_move_events(self):
        h = self.h
        s = Settings().updated(z_source="pressure", z_in_min=0, z_in_max=100)
        h.settings = s
        self.c.want(events=shm.WANT_KEY_POS | shm.WANT_KEY_MOVE)
        self.later(SCAN_MS)
        h.tick()
        h.set_slide(False)
        h.touch(DOWN, 1, *self.at(3, 1, fx=0.25, fy=0.75), pressure=50)
        h.touch(MOVE, 1, *self.at(3, 1, fx=0.5, fy=0.5), pressure=100)
        h.touch(MOVE, 1, *self.at(4, 1, fx=0.5, fy=0.5), pressure=100)  # no slide: still key 3
        log = self.c.pop_all()
        self.assertEqual([e.kind for e in log], [shm.EV_KEY, shm.EV_KEY_MOVE, shm.EV_KEY_MOVE])
        down = log[0]
        self.assertEqual((down.fx, down.fy, down.flags), (round(0.25 * 65535), round(0.75 * 65535),
                                                          shm.EV_F_POS | shm.EV_F_Z))
        self.assertEqual(down.z, round(0.5 * 65535))
        self.assertEqual((log[1].x, log[1].fx, log[1].z), (3, 32768, 65535))
        self.assertEqual((log[2].x, log[2].fx), (3, 65535))  # beyond the key: clamped

    def test_wake_once_per_flush(self):
        h = self.h
        woke = []
        th = threading.Thread(target=lambda: woke.append(self.c.wait(2000)))
        th.start()
        time.sleep(0.05)
        h.touch(DOWN, 1, *self.at(0, 0))
        h.touch(DOWN, 2, *self.at(1, 0))
        h.flush()
        th.join(3)
        self.assertEqual(woke, [True])
        self.assertEqual(len(self.c.pop_all()), 2)


class ThreadTest(GridCase):
    def test_host_and_client_threads(self):
        """A client thread sleeping in wait() and drawing; the host ticking and touching from
        another: the events arrive in order, the LEDs reach the host."""
        c = self.client()
        stop = threading.Event()
        got = []

        def client_loop():
            n = 0
            while not stop.is_set():
                c.heartbeat()
                if c.wait(50):
                    for ev in c.pop_all():
                        got.append(ev)
                        c.set_grid([[15 if (x, y) == (ev.x, ev.y) and ev.value else 0 for x in range(16)]
                                    for y in range(8)], 16, 8)
                n += 1
        th = threading.Thread(target=client_loop)
        th.start()
        try:
            h = GridHost(self.dir)  # the real clock
            self.hosts.append(h)
            h.set_active(True)
            h.set_visible(True)
            for i in range(40):
                x, y = i % 16, (i // 16) % 8
                h.touch(DOWN, i, (x + 0.5) / 16, (y + 0.5) / 8)
                h.flush()
                time.sleep(0.002)
                h.touch(UP, i, (x + 0.5) / 16, (y + 0.5) / 8)
                h.flush()
                h.tick()
                h.frame()
            deadline = time.monotonic() + 3
            while len([e for e in got if e.kind == shm.EV_KEY]) < 80 and time.monotonic() < deadline:
                time.sleep(0.01)
        finally:
            stop.set()
            th.join(3)
        keys = [(e.x, e.y, e.value) for e in got if e.kind == shm.EV_KEY]
        self.assertEqual(keys, [k for i in range(40) for k in ((i % 16, (i // 16) % 8, 1), (i % 16, (i // 16) % 8, 0))])
        h.frame()
        self.assertIsNotNone(h.grid)


class InstrumentGridTest(GridCase):
    def test_no_midi_and_the_sink(self):
        c = self.client()
        rec = RecordingOut()
        inst = Instrument(rec, Settings().updated(surface="grid"))
        h = self.host()
        inst.grid_sink = lambda e: (h.touch(e.kind, e.id, e.x, e.y, e.time), h.flush())
        h.set_active(True)
        h.set_visible(True)
        c.pop_all()
        inst.start()
        inst.touch(TouchEvent(DOWN, 1, 0.5 / 16, 0.5 / 8))
        inst.touch(TouchEvent(MOVE, 1, 1.5 / 16, 0.5 / 8))
        inst.touch(TouchEvent(UP, 1, 1.5 / 16, 0.5 / 8))
        inst.release_all()
        inst.reset()
        self.assertEqual(rec.messages, [])
        self.assertEqual(self.keys(c.pop_all()), [(shm.EV_KEY, 0, 0, 1), (shm.EV_KEY, 0, 0, 0),
                                                  (shm.EV_KEY, 1, 0, 1), (shm.EV_KEY, 1, 0, 0)])
        self.assertEqual(inst.lit(), {})
        # The grid's options don't end notes (display keys); back to the keygrid: the configuration
        inst.apply_settings(grid_slide=False, grid_client="demo-0", grid_labels=False, grid_size="8x8")
        self.assertEqual(rec.messages, [])
        inst.apply_settings(surface="keygrid")
        self.assertTrue(rec.messages)  # the MPE configuration

    def test_state(self):
        s = Settings().updated(surface="grid", grid_slide=False, grid_client="norns-1", grid_size="16x16",
                               grid_arc=False)
        state = s.state()
        self.assertEqual(state["version"], 12)
        back = Settings.from_state(state)
        self.assertEqual((back.surface, back.grid_slide, back.grid_client, back.grid_size, back.grid_labels),
                         ("grid", False, "norns-1", "16x16", True))
        self.assertEqual((back.grid_screen, back.grid_controls, back.grid_arc), (True, True, False))
        old = dict(state, version=10, settings={k: v for k, v in state["settings"].items()
                                                if not k.startswith("grid_")})
        self.assertTrue(Settings.from_state(old).grid_slide)
        from ease_mpe.settings import SettingsError
        with self.assertRaises(SettingsError):
            s.updated(grid_size="9x9")
        with self.assertRaises(SettingsError):
            s.updated(grid_client="a b")

    def test_cli(self):
        from ease_mpe.main import parse_args, settings_from_args
        args = parse_args(["--mode", "grid", "--no-grid-slide", "--grid-client", "norns-0", "--no-grid-labels",
                           "--grid-size", "8x8"])
        s = settings_from_args(args)
        self.assertEqual((s.surface, s.grid_slide, s.grid_client, s.grid_labels, s.grid_size),
                         ("grid", False, "norns-0", False, "8x8"))
        s = settings_from_args(parse_args(["--mode", "grid"]))
        self.assertTrue(s.grid_slide)
        self.assertEqual((s.grid_screen, s.grid_controls, s.grid_arc), (True, True, True))
        s = settings_from_args(parse_args(["--mode", "grid", "--no-grid-screen", "--no-grid-controls", "--no-grid-arc"]))
        self.assertEqual((s.grid_screen, s.grid_controls, s.grid_arc), (False, False, False))
        saved = Settings().updated(grid_slide=False)
        self.assertFalse(settings_from_args(parse_args(["--mode", "grid"]), saved).grid_slide)
        self.assertTrue(settings_from_args(parse_args(["--grid-slide"]), saved).grid_slide)


@unittest.skipUnless(native.available(), "libeasempe not available")
class NativeGridTest(GridCase):
    def test_device_touches_to_the_grid(self):
        """With the native engine: in grid mode it plays nothing; it writes its device's touches
        as key events itself (the host writes none, it follows them from the sample ring); back on
        the keygrid it plays again and the host writes."""
        EV_SYN, EV_ABS = 0, 3
        SLOT, X, Y, TID = 0x2F, 0x35, 0x36, 0x39
        c = self.client()
        got = []
        engine = native.NativeEngine(sink=lambda t, data: got.append(data))
        try:
            inst = Instrument(None, Settings().updated(surface="grid"))
            h = self.host()
            inst.grid_sink = lambda e: (h.touch(e.kind, e.id, e.x, e.y, e.time, e.pressure, e.size, e.minor))
            inst.grid_samples = h.samples
            inst.grid_native = h.set_native
            h.set_active(True)
            h.set_visible(True)
            c.pop_all()
            inst.attach_native(engine, send_config=True)
            self.assertTrue(h.native_writes)
            pushed = h.events_pushed
            engine.set_device_info(native.device_info(1600, 800, slots=10))
            engine.set_transform(native.make_transform())
            inst.set_native_enabled(True)
            # A finger lands on key (1, 0) of 16 x 8 (100 x 100 units a key), slides to (2, 0), lifts
            engine.feed_events([(10, 0, EV_ABS, SLOT, 0), (10, 0, EV_ABS, TID, 5), (10, 0, EV_ABS, X, 150),
                                (10, 0, EV_ABS, Y, 50), (10, 0, EV_SYN, 0, 0),
                                (10, 20_000, EV_ABS, X, 250), (10, 20_000, EV_SYN, 0, 0),
                                (10, 40_000, EV_ABS, TID, -1), (10, 40_000, EV_SYN, 0, 0)])
            engine.sync()
            events = c.pop_all()  # written by the engine, before any poll
            self.assertEqual(self.keys(events), [(shm.EV_KEY, 1, 0, 1), (shm.EV_KEY, 1, 0, 0), (shm.EV_KEY, 2, 0, 1),
                                                 (shm.EV_KEY, 2, 0, 0)])
            self.assertEqual(events[0].time_ns, 10_000_000_000)  # the evdev time
            self.assertEqual(got, [])
            self.assertEqual(inst.native.state()["touches"], [])
            # A finger held: the host follows it from the samples (the markers), writes nothing
            engine.feed_events([(10, 60_000, EV_ABS, TID, 9), (10, 60_000, EV_ABS, X, 350), (10, 60_000, EV_SYN, 0, 0)])
            engine.sync()
            inst.poll()
            self.assertEqual(h.held(), {(3, 0)})
            self.assertEqual([(t["kx"], t["ky"], t["finger"]) for t in h.touches()], [(3, 0, 0)])
            self.assertEqual(h.events_pushed, pushed)
            # A mouse touch goes to the engine too
            inst.touch(TouchEvent(DOWN, 1, 4.5 / 16, 6.5 / 8, time=10_070_000))
            engine.sync()
            self.assertEqual(self.keys(c.pop_all()), [(shm.EV_KEY, 3, 0, 1), (shm.EV_KEY, 4, 6, 1)])
            inst.poll()
            self.assertEqual(h.held(), {(3, 0), (4, 6)})
            # Back on the keygrid: the engine lets go (its keys up), the host writes again
            inst.apply_settings(surface="keygrid")
            self.assertFalse(h.native_writes)
            self.assertEqual([e.kind for e in c.pop_all()], [shm.EV_RESET])
            self.assertEqual(c.read_held()[1], set())
            engine.feed_events([(11, 0, EV_ABS, TID, 6), (11, 0, EV_ABS, X, 150), (11, 0, EV_ABS, Y, 50),
                                (11, 0, EV_SYN, 0, 0)])
            engine.sync()
            inst.poll()
            self.assertTrue(any(m[0] & 0xF0 == 0x90 for m in got))  # plays again
            self.assertEqual(c.pop_all(), [])
        finally:
            inst.detach_native()
            engine.close()


class DemoProcessTest(unittest.TestCase):
    """grid_demo in its own process as the client of a headless ease-mpe with scripted touches."""

    def test_demo_and_headless_host(self):
        d = tempfile.mkdtemp(prefix="ease-grid-")
        env = dict(os.environ, EASEMPE_SURFACE_DIR=d, PYTHONPATH=ROOT)
        demo = subprocess.Popen([sys.executable, "-m", "ease_mpe.grid_demo", "--duration", "8"], cwd=ROOT, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            path = os.path.join(d, "surface-demo-0.shm")
            deadline = time.monotonic() + 5
            while not os.path.exists(path) and time.monotonic() < deadline:
                time.sleep(0.02)
            midi = os.path.join(d, "midi.txt")
            run = subprocess.run([sys.executable, "-m", "ease_mpe", "--no-gui", "--mode", "grid", "--no-save",
                                  "--settings", os.path.join(d, "settings.json"), "--no-alsa", "--midi-out-file",
                                  midi, "--touch-delay", "0.3", "--touch", "down id=1 x=0.03 y=0.06",
                                  "--touch", "move id=1 x=0.09 y=0.06", "--touch", "up id=1",
                                  "--touch", "tap x=0.97 y=0.94", "--quit-when-done"],
                                 cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("grid: demo-0", run.stdout)
            with open(midi) as f:
                self.assertEqual(f.read(), "")  # no MIDI in grid mode
            # The claim is released at the end
            shm.Host.attach(path).detach()
        finally:
            demo.terminate()
            out = demo.communicate(timeout=10)[0]
            shutil.rmtree(d, ignore_errors=True)
        self.assertIn("key 0,0 down touch 0", out)
        self.assertIn("key 0,0 up touch 0", out)
        self.assertIn("key 1,0 down touch 0", out)
        self.assertIn("key 15,7 down", out)
        self.assertFalse(os.path.exists(path))  # the client removes its file


if __name__ == "__main__":
    unittest.main()
