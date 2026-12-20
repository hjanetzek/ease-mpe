# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The screen fit (screenfit.py): niri's IPC against a fake niri socket, and the decisions on a
window that doesn't cover its screen."""

import json
import os
import socket
import tempfile
import threading
import unittest

from ease_mpe.screenfit import (MODE_DEVICE, MODE_MAPPED, MODE_QT, Geometry, NiriError, NiriIpc, ScreenFit,
                                niri_socket)

FULL = (0, 0, 1280, 800)


class FakeNiri:
    """A niri IPC socket: one request line per connection, one reply line. The window is a tile
    until FullscreenWindow toggles it (``fullscreen_works`` False: the action is accepted, nothing
    changes)."""

    def __init__(self, path, pid=4242, fullscreen_works=True):
        self.path = path
        self.pid = pid
        self.fullscreen_works = fullscreen_works
        self.fullscreen = False
        self.requests = []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(8)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def window(self):
        size = [1280, 800] if self.fullscreen else [640, 800]
        return {"id": 5, "title": "ease-mpe", "app_id": "ease-mpe", "pid": self.pid, "workspace_id": 3,
                "layout": {"tile_size": [float(size[0]), 800.0], "window_size": size}}

    def reply(self, req):
        if req == "Windows":
            return {"Ok": {"Windows": [{"id": 2, "app_id": "zynthian", "pid": 1, "workspace_id": 1,
                                        "layout": {"window_size": [1280, 800]}}, self.window()]}}
        if req == "Workspaces":
            return {"Ok": {"Workspaces": [{"id": 1, "output": "DSI-1"}, {"id": 3, "output": "DSI-1"}]}}
        if req == "Outputs":
            return {"Ok": {"Outputs": {"DSI-1": {"name": "DSI-1", "logical": {
                "x": 0, "y": 0, "width": 1280, "height": 800, "scale": 1.5, "transform": "90"}}}}}
        if isinstance(req, dict) and "Action" in req:
            action = req["Action"]
            if "FullscreenWindow" in action:
                if action["FullscreenWindow"].get("id") != 5:
                    return {"Err": "no such window"}
                if self.fullscreen_works:
                    self.fullscreen = not self.fullscreen
                return {"Ok": "Handled"}
            if "Spawn" in action:
                return {"Ok": "Handled"}
        return {"Err": f"unknown request {req!r}"}

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                req = json.loads(data.split(b"\n", 1)[0])
                self.requests.append(req)
                conn.sendall(json.dumps(self.reply(req)).encode() + b"\n")

    def close(self):
        self.sock.close()


class Clock:
    """call_later collected; run() runs what is due."""

    def __init__(self):
        self.now = 0.0
        self.timers = []

    def call_later(self, delay, fn):
        self.timers.append((self.now + delay, fn))

    def advance(self, seconds):
        self.now += seconds
        due = [t for t in self.timers if t[0] <= self.now]
        self.timers = [t for t in self.timers if t[0] > self.now]
        for _, fn in sorted(due, key=lambda t: t[0]):
            fn()


class NiriIpcTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.niri = FakeNiri(os.path.join(self.tmp.name, "niri.sock"))
        self.ipc = NiriIpc(self.niri.path)

    def tearDown(self):
        self.niri.close()
        self.tmp.cleanup()

    def test_requests(self):
        self.assertEqual([w["id"] for w in self.ipc.windows()], [2, 5])
        self.assertEqual(self.ipc.find_window(pid=4242)["id"], 5)
        self.assertEqual(self.ipc.find_window(pid=1, app_id="ease-mpe")["id"], 2)  # the PID wins
        self.assertEqual(self.ipc.find_window(pid=999, app_id="ease-mpe")["id"], 5)
        self.assertIsNone(self.ipc.find_window(pid=999, app_id="other"))
        window = self.ipc.find_window(pid=4242)
        self.assertFalse(self.ipc.window_fills_output(window))
        self.ipc.fullscreen_window(5)
        self.assertEqual(self.niri.requests[-1], {"Action": {"FullscreenWindow": {"id": 5}}})
        self.assertTrue(self.ipc.window_fills_output(self.ipc.find_window(pid=4242)))
        self.ipc.spawn(["ease-mpe", "--fullscreen"])
        self.assertEqual(self.niri.requests[-1], {"Action": {"Spawn": {"command": ["ease-mpe", "--fullscreen"]}}})
        with self.assertRaisesRegex(NiriError, "no such window"):
            self.ipc.fullscreen_window(7)

    def test_no_socket(self):
        with self.assertRaises(NiriError):
            NiriIpc(os.path.join(self.tmp.name, "missing.sock")).windows()
        self.assertIsNone(niri_socket({"NIRI_SOCKET": os.path.join(self.tmp.name, "missing.sock")}))
        self.assertEqual(niri_socket({"NIRI_SOCKET": self.niri.path}), self.niri.path)
        self.assertIsNone(niri_socket({}))


class GeometryTest(unittest.TestCase):
    def test_covers(self):
        self.assertTrue(Geometry(FULL, FULL).covers())
        self.assertFalse(Geometry((0, 0, 640, 800), FULL).covers())
        self.assertTrue(Geometry((0.4, 0, 1280.5, 800), FULL).covers())
        # The position counts only where it is known
        self.assertTrue(Geometry((100, 0, 1280, 800), FULL).covers())
        self.assertFalse(Geometry((100, 0, 1280, 800), FULL, position_known=True).covers())
        self.assertTrue(Geometry((1280, 0, 1280, 800), (1280, 0, 1280, 800), position_known=True).covers())
        self.assertEqual(Geometry((1380, 50, 640, 400), (1280, 0, 1280, 800), True).offset(), (100, 50))


class ScreenFitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.applied = []
        self.want = True

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, niri=None):
        return ScreenFit(lambda mode, g, note: self.applied.append((mode, note)), self.clock.call_later,
                         niri=NiriIpc(niri.path) if niri else None, pid=4242,
                         want_fullscreen=lambda: self.want)

    def test_covered(self):
        fit = self.make()
        fit.update(Geometry(FULL, FULL))
        self.assertEqual(self.applied, [])  # settles first
        self.clock.advance(0.5)
        self.assertEqual(self.applied, [(MODE_DEVICE, "")])

    def test_niri_fullscreen(self):
        niri = FakeNiri(os.path.join(self.tmp.name, "niri.sock"))
        try:
            fit = self.make(niri)
            fit.update(Geometry((0, 0, 640, 800), FULL))
            fit.update(Geometry((0, 0, 641, 800), FULL))  # only the last change counts
            self.clock.advance(0.5)
            self.assertTrue(niri.fullscreen)
            self.assertEqual(sum(1 for r in niri.requests if isinstance(r, dict)), 1)
            self.assertEqual(self.applied[-1][0], MODE_QT)  # meanwhile Qt's touches
            self.assertIn("asked niri", self.applied[-1][1])
            # The compositor's resize arrives: the device plays
            fit.update(Geometry(FULL, FULL))
            self.clock.advance(0.5)
            self.assertEqual(self.applied[-1], (MODE_DEVICE, ""))
            self.clock.advance(5)  # the recheck was dropped by the update
            self.assertEqual(sum(1 for r in niri.requests if isinstance(r, dict)), 1)
        finally:
            niri.close()

    def test_niri_already_fullscreen(self):
        """niri has it fullscreen, Qt hasn't got the resize yet: no toggle (it would undo it)."""
        niri = FakeNiri(os.path.join(self.tmp.name, "niri.sock"))
        niri.fullscreen = True
        try:
            fit = self.make(niri)
            fit.update(Geometry((0, 0, 640, 800), FULL))
            self.clock.advance(0.5)
            self.assertTrue(niri.fullscreen)
            self.assertFalse(any(isinstance(r, dict) for r in niri.requests))
        finally:
            niri.close()

    def test_niri_fails(self):
        niri = FakeNiri(os.path.join(self.tmp.name, "niri.sock"), fullscreen_works=False)
        try:
            fit = self.make(niri)
            fit.update(Geometry((0, 0, 640, 800), FULL))
            self.clock.advance(0.5)
            self.clock.advance(1.1)
            self.clock.advance(1.1)
            self.assertEqual(sum(1 for r in niri.requests if isinstance(r, dict)), 2)  # the attempts
            self.assertEqual(self.applied[-1][0], MODE_QT)
            self.assertIn("didn't make it", self.applied[-1][1])
        finally:
            niri.close()

    def test_window_not_found(self):
        niri = FakeNiri(os.path.join(self.tmp.name, "niri.sock"), pid=1)
        try:
            fit = ScreenFit(lambda mode, g, note: self.applied.append((mode, note)), self.clock.call_later,
                            niri=NiriIpc(niri.path), pid=999, app_id="other")
            fit.update(Geometry((0, 0, 640, 800), FULL))
            self.clock.advance(0.5)
            self.assertEqual(self.applied[-1][0], MODE_QT)
            self.assertIn("not found", self.applied[-1][1])
        finally:
            niri.close()

    def test_no_niri(self):
        fit = self.make()
        fit.update(Geometry((0, 0, 640, 800), FULL))
        self.clock.advance(0.5)
        self.assertEqual(self.applied[-1][0], MODE_QT)
        # X11 / eglfs: the window's position is known, the touches are mapped through it
        fit.update(Geometry((100, 0, 640, 800), FULL, position_known=True))
        self.clock.advance(0.5)
        self.assertEqual(self.applied[-1][0], MODE_MAPPED)

    def test_windowed_on_purpose(self):
        niri = FakeNiri(os.path.join(self.tmp.name, "niri.sock"))
        try:
            self.want = False  # F11 back to a window: niri isn't asked
            fit = self.make(niri)
            fit.update(Geometry((0, 0, 640, 800), FULL))
            self.clock.advance(0.5)
            self.assertFalse(niri.requests)
            self.assertEqual(self.applied[-1][0], MODE_QT)
            self.assertIn("windowed", self.applied[-1][1])
        finally:
            niri.close()

    def test_niri_socket_gone(self):
        fit = self.make()
        fit.niri = NiriIpc(os.path.join(self.tmp.name, "gone.sock"))
        fit.update(Geometry((0, 0, 640, 800), FULL))
        self.clock.advance(0.5)
        self.assertEqual(self.applied[-1][0], MODE_QT)
        self.assertIn("IPC failed", self.applied[-1][1])


if __name__ == "__main__":
    unittest.main()
