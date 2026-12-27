# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The control socket on the remote surface (--mode grid) against a fake norns
(tests/fake_norns.py): ``cell`` and the touch commands with a cell press the client's keys the way
a finger does (sliding, the held block, the reply's time_ns the event's), ``button`` / ``ring_key``
hold and tap, ``knob`` / ``ring`` turn (one event each, fine flagged), ``px``/``py`` reach the part
at a point of the view; the errors (no client, not offered, hidden, out of range, not in grid
mode); ``dump``'s ``remote_surface``; ``release_all``; ``ease-mpe-ctl``'s positional fields; the
native engine's path (the parts' events posted to the engine, the keys written by it); and ease-mpe
with --control end to end, headless and its window offscreen (screenshot_display)."""

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from ease_mpe import ctl, native
from ease_mpe import surface_shm as shm
from ease_mpe.control import Controller
from ease_mpe.grid_host import GridHost
from ease_mpe.instrument import Instrument
from ease_mpe.settings import Settings

from tests.fake_norns import FEATURES, FakeNorns

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H = 1280, 800


class InstantLoop:
    def call_later(self, seconds, fn):
        fn()

    def post(self, fn):
        fn()

    def quit(self, code=0):
        pass


class Clock:
    def __init__(self):
        self.ms = 1_000_000

    def __call__(self):
        return self.ms


class SurfaceCase(unittest.TestCase):
    features = FEATURES

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ease-ctl-surface-")
        self.norns = FakeNorns(self.dir, resources="", features=self.features)
        self.norns.ready()
        self.c = self.norns.c
        self.h = GridHost(self.dir, clock=Clock())
        self.h.set_active(True)
        self.h.set_visible(True)
        self.h.frame()
        self.h.frame_parts()
        self.h.set_view(W, H)
        self.instrument = Instrument(lambda data: None, Settings().updated(surface="grid"))
        self.instrument.grid_sink = self.sink
        self.ctl = Controller(self.instrument, InstantLoop())
        self.ctl.surface = self.h
        self.c.pop_all()

    def tearDown(self):
        self.h.close()
        self.norns.remove()
        shutil.rmtree(self.dir, ignore_errors=True)

    def sink(self, event):
        self.h.touch(event.kind, event.id, event.x, event.y, event.time, event.pressure, event.size, event.minor)
        self.h.flush()

    def ask(self, request: dict) -> dict:
        out = []
        self.ctl.handle(request, out.append)
        self.assertEqual(len(out), 1, out)
        return out[0]

    def ok(self, request: dict) -> dict:
        r = self.ask(request)
        self.assertTrue(r["ok"], r)
        return r

    def error(self, request: dict) -> str:
        r = self.ask(request)
        self.assertFalse(r["ok"], r)
        return r["error"]

    def events(self):
        return [(e.kind, e.x, e.y, e.value, e.touch, e.flags) for e in self.c.pop_all()]


class CellTest(SurfaceCase):
    def test_cell_tap(self):
        r = self.ok({"cmd": "cell", "x": 3, "y": 4, "ms": 100})
        evs = self.c.pop_all()
        self.assertEqual([(e.kind, e.x, e.y, e.value) for e in evs], [(shm.EV_KEY, 3, 4, 1), (shm.EV_KEY, 3, 4, 0)])
        self.assertEqual(evs[0].time_ns, r["time_ns"])  # the reply's time is the event's
        self.assertEqual(evs[1].time_ns, r["up_ns"])
        self.assertGreater(r["time_ns"], 0)

    def test_cell_hold_and_dump(self):
        self.ok({"cmd": "cell", "x": 15, "y": 7, "down": True})
        self.assertEqual(self.c.read_held()[1], {(15, 7)})
        self.assertEqual(self.ok({"cmd": "dump"})["state"]["remote_surface"]["held"]["keys"], [[15, 7]])
        self.ok({"cmd": "cell", "x": 15, "y": 7, "down": False})
        self.assertEqual(self.c.read_held()[1], set())
        self.assertEqual([(e[0], e[3]) for e in self.events()], [(shm.EV_KEY, 1), (shm.EV_KEY, 0)])

    def test_touch_commands_with_a_cell_slide(self):
        """down / move / up with a cell: the client's keys, sliding as a finger does."""
        self.ok({"cmd": "down", "id": 1, "cell": [0, 0]})
        self.ok({"cmd": "move", "id": 1, "cell": [1, 0]})
        self.ok({"cmd": "up", "id": 1})
        self.assertEqual([(e[0], e[1], e[2], e[3]) for e in self.events()],
                         [(shm.EV_KEY, 0, 0, 1), (shm.EV_KEY, 0, 0, 0), (shm.EV_KEY, 1, 0, 1), (shm.EV_KEY, 1, 0, 0)])
        self.ok({"cmd": "tap", "cell": [5, 6], "ms": 10})
        self.assertEqual([(e[0], e[1], e[2], e[3]) for e in self.events()],
                         [(shm.EV_KEY, 5, 6, 1), (shm.EV_KEY, 5, 6, 0)])

    def test_two_holds_one_key(self):
        """A cell held by the socket and a finger on it: one press (the held rules)."""
        self.ok({"cmd": "cell", "x": 2, "y": 2, "down": True})
        self.ok({"cmd": "down", "id": 9, "cell": [2, 2]})
        self.ok({"cmd": "cell", "x": 2, "y": 2, "down": False})
        self.assertEqual(self.c.read_held()[1], {(2, 2)})
        self.ok({"cmd": "up", "id": 9})
        self.assertEqual([e[3] for e in self.events()], [1, 0])

    def test_cell_errors(self):
        self.assertIn("no key 16,0: the client's grid is 16x8, x 0..15, y 0..7", self.error(
            {"cmd": "cell", "x": 16, "y": 0}))
        self.assertIn("no key 0,8", self.error({"cmd": "tap", "cell": [0, 8]}))
        self.assertIn("'x' must be an integer", self.error({"cmd": "cell", "x": "a", "y": 0}))
        self.assertIn("either 'down'", self.error({"cmd": "cell", "x": 1, "y": 0, "down": True, "ms": 5}))
        self.assertEqual(self.events(), [])

    def test_view_pixels_reach_the_parts(self):
        lay = self.h.layout
        k2 = lay.buttons[1]
        self.ok({"cmd": "tap", "px": k2.x, "py": k2.y, "ms": 10})
        self.assertEqual([(e[0], e[1], e[3]) for e in self.events()], [(shm.EV_BUTTON, 1, 1), (shm.EV_BUTTON, 1, 0)])
        g = lay.grid
        self.ok({"cmd": "tap", "px": g.x + g.w - 1, "py": g.y + 1, "ms": 10})
        self.assertEqual([(e[0], e[1], e[2]) for e in self.events()], [(shm.EV_KEY, 15, 0)] * 2)


class PartsTest(SurfaceCase):
    def test_button_tap(self):
        r = self.ok({"cmd": "button", "index": 1, "ms": 150})
        evs = self.c.pop_all()
        self.assertEqual([(e.kind, e.x, e.value, e.touch) for e in evs],
                         [(shm.EV_BUTTON, 1, 1, shm.EV_NO_TOUCH), (shm.EV_BUTTON, 1, 0, shm.EV_NO_TOUCH)])
        self.assertEqual((evs[0].time_ns, evs[1].time_ns), (r["time_ns"], r["up_ns"]))
        self.assertEqual(self.c.read_buttons_held()[1], 0)

    def test_k1_held_with_k2(self):
        self.ok({"cmd": "button", "index": 0, "down": True})
        self.ok({"cmd": "button", "index": 1, "down": True})
        self.assertEqual(self.c.read_buttons_held()[1], 0b011)
        held = self.ok({"cmd": "dump"})["state"]["remote_surface"]["held"]
        self.assertEqual((held["buttons"], held["control"]), ([0, 1], [["button", 0], ["button", 1]]))
        self.ok({"cmd": "button", "index": 0, "down": True})  # held already: nothing
        self.ok({"cmd": "button", "index": 1, "down": False})
        self.ok({"cmd": "button", "index": 0, "down": False})
        self.assertEqual([(e[0], e[1], e[3]) for e in self.events()],
                         [(shm.EV_BUTTON, 0, 1), (shm.EV_BUTTON, 1, 1), (shm.EV_BUTTON, 1, 0), (shm.EV_BUTTON, 0, 0)])

    def test_button_and_a_finger(self):
        """The socket's K2 and a finger on K2: one press, up with the last."""
        k2 = self.h.layout.buttons[1]
        self.ok({"cmd": "button", "index": 1, "down": True})
        self.ok({"cmd": "down", "id": 3, "px": k2.x, "py": k2.y})
        self.ok({"cmd": "button", "index": 1, "down": False})
        self.assertEqual(self.c.read_buttons_held()[1], 0b010)
        self.ok({"cmd": "up", "id": 3})
        self.assertEqual([(e[0], e[3]) for e in self.events()], [(shm.EV_BUTTON, 1), (shm.EV_BUTTON, 0)])

    def test_knob(self):
        r = self.ok({"cmd": "knob", "index": 2, "steps": 3})
        self.ok({"cmd": "knob", "index": 0, "steps": -2, "fine": True})
        evs = self.c.pop_all()
        self.assertEqual([(e.kind, e.x, e.value, e.flags) for e in evs],
                         [(shm.EV_KNOB, 2, 3, 0), (shm.EV_KNOB, 0, -2, shm.EV_F_FINE)])
        self.assertEqual(evs[0].time_ns, r["time_ns"])
        self.assertEqual(self.ok({"cmd": "dump"})["state"]["remote_surface"]["knob_positions"], [-2, 0, 3])

    def test_ring_and_its_key(self):
        self.ok({"cmd": "ring", "index": 0, "ticks": 128})
        self.ok({"cmd": "ring", "index": 3, "ticks": -5, "fine": "true"})
        self.ok({"cmd": "ring_key", "index": 2, "ms": 150})
        self.ok({"cmd": "ring_key", "index": 1, "down": True})
        self.assertEqual(self.c.read_held()[2], 0b10)
        self.assertEqual(self.events(), [(shm.EV_ENC, 0, 0, 128, shm.EV_NO_TOUCH, 0),
                                         (shm.EV_ENC, 3, 0, -5, shm.EV_NO_TOUCH, shm.EV_F_FINE),
                                         (shm.EV_ENC_KEY, 2, 0, 1, shm.EV_NO_TOUCH, 0),
                                         (shm.EV_ENC_KEY, 2, 0, 0, shm.EV_NO_TOUCH, 0),
                                         (shm.EV_ENC_KEY, 1, 0, 1, shm.EV_NO_TOUCH, 0)])
        self.assertEqual(self.ok({"cmd": "dump"})["state"]["remote_surface"]["ring_positions"], [128, 0, 0, -5])

    def test_release_all(self):
        self.ok({"cmd": "button", "index": 2, "down": True})
        self.ok({"cmd": "ring_key", "index": 0, "down": True})
        self.ok({"cmd": "cell", "x": 1, "y": 1, "down": True})
        self.c.pop_all()
        self.ok({"cmd": "release_all"})
        self.assertEqual(self.c.read_buttons_held()[1], 0)
        self.assertEqual(self.c.read_held()[1:], (set(), 0))
        self.assertEqual(self.h.parts.pressed(), [])

    def test_hidden_part_lets_go(self):
        self.ok({"cmd": "button", "index": 0, "down": True})
        self.h.set_show(controls=False)
        self.assertEqual(self.c.read_buttons_held()[1], 0)
        self.assertEqual(self.error({"cmd": "button", "index": 0, "down": True}),
                         "button: the buttons are hidden (grid_controls off)")
        self.assertEqual(self.error({"cmd": "knob", "index": 0, "steps": 1}),
                         "knob: the knobs are hidden (grid_controls off)")
        self.h.set_show(arc=False)
        self.assertEqual(self.error({"cmd": "ring", "index": 0, "ticks": 1}), "ring: the arc is hidden (grid_arc off)")

    def test_errors(self):
        self.assertEqual(self.error({"cmd": "button", "index": 3}),
                         "button: no button 3: buttons 0..2 (0-based: K1 is 0)")
        self.assertEqual(self.error({"cmd": "knob", "index": 3, "steps": 1}),
                         "knob: no knob 3: knobs 0..2 (0-based: E1 is 0)")
        self.assertEqual(self.error({"cmd": "ring", "index": 4, "ticks": 1}),
                         "ring: no ring 4: rings 0..3 (0-based: the first ring is 0)")
        self.assertIn("'index' must be >= 0", self.error({"cmd": "button", "index": -1}))
        self.assertIn("missing 'index'", self.error({"cmd": "button"}))
        self.assertIn("missing 'steps'", self.error({"cmd": "knob", "index": 0}))
        self.assertIn("'fine' must be true or false", self.error({"cmd": "ring", "index": 0, "ticks": 1, "fine": 3}))
        self.assertEqual(self.error({"cmd": "screenshot_display", "path": "/tmp/x.png"}),
                         "screenshot_display: needs the window (Qt), not with --no-gui")
        self.assertEqual(self.events(), [])

    def test_no_client(self):
        self.norns.remove()
        self.h.tick()
        self.h._last_scan = None
        self.h.tick()
        self.assertIn("no client (waiting for", self.error({"cmd": "button", "index": 0}))
        self.assertIn("no client (", self.error({"cmd": "cell", "x": 0, "y": 0}))


class OfferTest(SurfaceCase):
    features = shm.F_GRID | shm.F_BUTTONS

    def test_not_offered(self):
        self.assertEqual(self.error({"cmd": "knob", "index": 0, "steps": 1}), "knob: norns-0 has no knobs")
        self.assertEqual(self.error({"cmd": "ring_key", "index": 0}), "ring_key: norns-0 has no arc")
        self.ok({"cmd": "button", "index": 0, "ms": 0})


class NotGridModeTest(unittest.TestCase):
    def test_refused_on_the_keygrid(self):
        ctl_ = Controller(Instrument(lambda data: None, Settings()), InstantLoop())
        for request, text in (({"cmd": "button", "index": 0}, "button: the remote surface's (--mode grid)"),
                              ({"cmd": "cell", "x": 0, "y": 0}, "cell: the remote grid's key (--mode grid)"),
                              ({"cmd": "screenshot_display", "path": "/tmp/x.png"}, "(--mode grid)")):
            out = []
            ctl_.handle(request, out.append)
            self.assertFalse(out[0]["ok"])
            self.assertIn(text, out[0]["error"])
        out = []
        ctl_.handle({"cmd": "tap", "cell": [0, 0], "ms": 0}, out.append)
        self.assertTrue(out[0]["ok"])
        self.assertIn("time_ns", out[0])
        out = []
        ctl_.handle({"cmd": "dump"}, out.append)
        self.assertNotIn("remote_surface", out[0]["state"])


class DumpTest(SurfaceCase):
    def test_dump(self):
        levels = [[(x + y) % 16 for x in range(16)] for y in range(8)]
        self.c.set_grid(levels, 16, 8, intensity=12)
        self.c.set_arc([[i % 16 for i in range(64)], [5] * 64])
        self.norns.publish(1)
        self.norns.publish(2)
        self.h.frame_parts()
        self.ok({"cmd": "button", "index": 1, "down": True})
        self.ok({"cmd": "cell", "x": 4, "y": 2, "down": True})
        s = self.ok({"cmd": "dump"})["state"]["remote_surface"]
        self.assertEqual((s["client"], s["instance"], s["label"], s["state"], s["status"]),
                         ("norns", 0, "norns-0", "READY", "ready"))
        self.assertEqual(s["features"], ["grid", "arc", "labels", "buttons", "knobs", "display"])
        self.assertEqual((s["grid"]["cols"], s["grid"]["rows"], s["grid"]["intensity"]), (16, 8, 12))
        self.assertEqual(s["grid"]["levels"], levels)
        self.assertEqual(s["arc"]["rings"], 4)
        self.assertEqual(s["arc"]["levels"][0][:18], [i % 16 for i in range(18)])
        self.assertEqual(s["arc"]["levels"][1], [5] * 64)
        self.assertEqual(s["display"]["frame"], 2)
        self.assertEqual((s["display"]["width"], s["display"]["height"]), (128, 64))
        self.assertEqual(s["held"]["keys"], [[4, 2]])
        self.assertEqual(s["held"]["buttons"], [1])
        self.assertEqual(s["controls"]["buttons"], ["K1", "K2", "K3"])
        self.assertEqual(len(s["layout"]["buttons"]), 3)
        self.assertEqual(s["writer"], "python")
        self.assertGreater(s["now_ns"], 0)
        # a new LED frame: seen at once (read now, not at the host's next frame)
        seq = s["grid"]["seq"]
        self.c.set_grid([[15] * 16] * 8, 16, 8)
        g = self.ok({"cmd": "dump"})["state"]["remote_surface"]["grid"]
        self.assertNotEqual(g["seq"], seq)
        self.assertEqual(g["levels"][0][0], 15)
        json.dumps(s)  # all of it is JSON

    def test_starting(self):
        self.c.set_state(shm.STARTING)
        self.h.tick()
        self.assertEqual(self.ok({"cmd": "dump"})["state"]["remote_surface"]["state"], "STARTING")
        self.ok({"cmd": "button", "index": 0, "ms": 0})  # the events still go


@unittest.skipUnless(native.available(), "libeasempe not available")
class NativeEngineTest(SurfaceCase):
    """The native engine has the ring: the keys are written by it, the parts' events posted to it;
    the Python host writes nothing."""

    def setUp(self):
        super().setUp()
        self.engine = native.NativeEngine(device=None, rt_priority=0)
        self.engine.set_sampling(True)
        self.h.set_native(self.engine)
        self.assertTrue(self.h.native_writes)
        self.c.pop_all()
        pushed = self.h.host.push
        self.writes = []
        self.h.host.push = lambda *a, **kw: self.writes.append(a) or pushed(*a, **kw)

    def tearDown(self):
        self.h.set_native(None)
        self.engine.close()
        super().tearDown()

    def sync(self):
        self.engine.sync()
        self.h.samples(self.engine.read_samples())

    def test_engine_writes(self):
        r = self.ok({"cmd": "cell", "x": 3, "y": 4, "down": True})
        self.ok({"cmd": "button", "index": 1, "ms": 0})
        self.ok({"cmd": "knob", "index": 2, "steps": 3, "fine": True})
        self.ok({"cmd": "ring", "index": 0, "ticks": 128})
        self.sync()
        self.assertEqual(self.c.read_held()[1], {(3, 4)})
        self.assertEqual(self.ok({"cmd": "dump"})["state"]["remote_surface"]["held"]["keys"], [[3, 4]])
        self.ok({"cmd": "cell", "x": 3, "y": 4, "down": False})
        self.sync()
        evs = self.c.pop_all()
        self.assertEqual([(e.kind, e.x, e.value, e.flags) for e in evs],
                         [(shm.EV_KEY, 3, 1, 0), (shm.EV_BUTTON, 1, 1, 0), (shm.EV_BUTTON, 1, 0, 0),
                          (shm.EV_KNOB, 2, 3, shm.EV_F_FINE), (shm.EV_ENC, 0, 128, 0), (shm.EV_KEY, 3, 0, 0)])
        self.assertEqual(evs[0].time_ns, r["time_ns"])
        self.assertEqual(self.writes, [])
        self.assertEqual(self.ok({"cmd": "dump"})["state"]["remote_surface"]["writer"], "native")


class CtlTest(unittest.TestCase):
    def sent(self, *argv) -> dict:
        got = []
        with mock.patch.object(ctl, "send", side_effect=lambda path, request: got.append(request) or {"ok": True}), \
                mock.patch("sys.stdout"):
            self.assertEqual(ctl.main(list(argv)), 0)
        return got[0]

    def test_positional(self):
        self.assertEqual(self.sent("button", "1", "--ms", "150"), {"cmd": "button", "index": 1, "ms": 150})
        self.assertEqual(self.sent("button", "0", "--down"), {"cmd": "button", "index": 0, "down": True})
        self.assertEqual(self.sent("ring_key", "2", "--up"), {"cmd": "ring_key", "index": 2, "down": False})
        self.assertEqual(self.sent("knob", "2", "3"), {"cmd": "knob", "index": 2, "steps": 3})
        self.assertEqual(self.sent("knob", "0", "-3", "--fine"), {"cmd": "knob", "index": 0, "steps": -3, "fine": True})
        self.assertEqual(self.sent("ring", "0", "128"), {"cmd": "ring", "index": 0, "ticks": 128})
        self.assertEqual(self.sent("cell", "3", "4", "--ms", "100"), {"cmd": "cell", "x": 3, "y": 4, "ms": 100})
        self.assertEqual(self.sent("cell", "3", "4", "fx=0.2"), {"cmd": "cell", "x": 3, "y": 4, "fx": 0.2})
        self.assertEqual(self.sent("screenshot_display", "/tmp/1.png", "--scale", "2.5"),
                         {"cmd": "screenshot_display", "path": "/tmp/1.png", "scale": 2.5})
        self.assertEqual(self.sent("tap", "cell=3,2"), {"cmd": "tap", "cell": [3, 2]})

    def test_bad(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            ctl.main(["knob", "1", "2", "3"])
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            ctl.main(["tap", "3"])


class ProcessTest(unittest.TestCase):
    """ease-mpe --mode grid --control with a fake norns, headless (--no-gui) and the window
    offscreen: the commands over the socket, the LEDs the client writes in the dump; offscreen
    screenshot_display."""

    def test_headless(self):
        self.session(["--no-gui"])

    @unittest.skipUnless(importlib.util.find_spec("PySide6"), "PySide6 missing")
    def test_offscreen_window(self):
        self.session(["--size", "1280x800"], gui=True)

    def session(self, args, gui=False):
        d = tempfile.mkdtemp(prefix="ease-ctl-surface-proc-")
        norns = FakeNorns(d, resources="")
        norns.ready()
        stop = threading.Event()

        def beat():
            while not stop.wait(0.1):
                norns.c.heartbeat()
        beater = threading.Thread(target=beat, daemon=True)
        beater.start()
        path = os.path.join(d, "ctl.sock")
        env = dict(os.environ, EASEMPE_SURFACE_DIR=d, QT_QPA_PLATFORM="offscreen")
        proc = subprocess.Popen([sys.executable, "-m", "ease_mpe", *args, "--mode", "grid", "--no-save",
                                 "--settings", os.path.join(d, "settings.json"), "--no-alsa", "--control", path,
                                 "--quit-after", "20"], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 10
            while not os.path.exists(path) and time.monotonic() < deadline:
                time.sleep(0.05)
            with socket.socket(socket.AF_UNIX) as sock:
                sock.connect(path)
                lines = sock.makefile("r")

                def ask(request):
                    sock.sendall((json.dumps(request) + "\n").encode())
                    return json.loads(lines.readline())
                while ask({"cmd": "dump"})["state"]["remote_surface"]["status"] != "ready":
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                norns.c.pop_all()
                r = ask({"cmd": "button", "index": 1, "ms": 20})
                self.assertTrue(r["ok"], r)
                k = ask({"cmd": "knob", "index": 2, "steps": 3})
                self.assertTrue(k["ok"], k)
                c = ask({"cmd": "cell", "x": 3, "y": 4, "ms": 20})
                self.assertTrue(c["ok"], c)
                self.assertIn("0-based: K1 is 0", ask({"cmd": "button", "index": 7})["error"])
                evs = norns.c.pop_all()
                self.assertEqual([(e.kind, e.x, e.value) for e in evs],
                                 [(shm.EV_BUTTON, 1, 1), (shm.EV_BUTTON, 1, 0), (shm.EV_KNOB, 2, 3),
                                  (shm.EV_KEY, 3, 1), (shm.EV_KEY, 3, 0)])
                self.assertEqual(evs[0].time_ns, r["time_ns"])
                self.assertEqual(evs[3].time_ns, c["time_ns"])
                # the client answers with an LED: the dump has it
                norns.c.set_grid([[0] * 16] * 4 + [[0, 0, 0, 15] + [0] * 12] + [[0] * 16] * 3, 16, 8)
                s = ask({"cmd": "dump"})["state"]["remote_surface"]
                self.assertEqual(s["grid"]["levels"][4][3], 15)
                self.assertGreaterEqual(s["now_ns"], c["up_ns"])
                shot = os.path.join(d, "display.png")
                r = ask({"cmd": "screenshot_display", "path": shot, "scale": 2})
                if not gui:
                    self.assertEqual(r["error"], "screenshot_display: needs the window (Qt), not with --no-gui")
                else:
                    norns.c.set_display(shm.DISPLAY_GRAY8, 4, 2)
                    norns.c.publish_display(bytes(range(0, 256, 32)))
                    while not r["ok"]:
                        self.assertLess(time.monotonic(), deadline + 5, r)
                        time.sleep(0.05)
                        r = ask({"cmd": "screenshot_display", "path": shot, "scale": 2})
                    self.assertEqual((r["width"], r["height"]), (8, 4))
                    self.assertTrue(os.path.getsize(shot) > 0)
                self.assertTrue(ask({"cmd": "quit"})["ok"])
            self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            stop.set()
            if proc.poll() is None:
                proc.kill()
            proc.communicate()
            norns.remove()
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
