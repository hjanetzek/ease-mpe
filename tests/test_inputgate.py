# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The input gate (inputgate.py, Instrument.set_input_active, doc/NATIVE.md "The input gate"):
niri's event stream against a fake niri (focus and workspace sequences, the overview, a niri
restart), the combination with Qt's window state and the debounce, and what the native engine
does while the gate is closed: the device's held notes end (Note Offs and the rest values),
touches meanwhile play nothing, a finger down across the reopening is ignored until it lifts, the
calibration and the debug samples get no device touches, the remote grid's keys go up and it gets
no events. The window's state offscreen with the app's wiring (main.start_input_gate)."""

import json
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest

from ease_mpe import inputgate as ig
from ease_mpe import native
from ease_mpe.instrument import Instrument
from ease_mpe.output import RecordingOut
from ease_mpe.settings import Settings
from ease_mpe.touch import TouchEvent

EV_SYN, EV_ABS = 0, 3
SLOT, X, Y, TID = 0x2F, 0x35, 0x36, 0x39
PID = 4242


def window(wid, workspace, focused=False, pid=1, app_id="other"):
    return {"id": wid, "title": app_id, "app_id": app_id, "pid": pid, "workspace_id": workspace,
            "is_focused": focused, "is_floating": False, "is_urgent": False}


def workspace(wid, output, active, focused=False):
    return {"id": wid, "idx": wid, "name": None, "output": output, "is_urgent": False, "is_active": active,
            "is_focused": focused, "active_window_id": None}


# The Duet: zynthian on workspace 1, ease-mpe on workspace 2, one output
INITIAL = [
    {"WorkspacesChanged": {"workspaces": [workspace(1, "DSI-1", True, True), workspace(2, "DSI-1", False)]}},
    {"WindowsChanged": {"windows": [window(7, 1, True, 1, "zynthian"), window(9, 2, False, PID, "ease-mpe")]}},
    {"KeyboardLayoutsChanged": {"keyboard_layouts": {"names": ["us"], "current_idx": 0}}},
    {"OverviewOpenedOrClosed": {"is_open": False}},
]
TO_OURS = [{"WorkspaceActivated": {"id": 2, "focused": True}}, {"WindowFocusChanged": {"id": 9}}]
TO_ZYNTHIAN = [{"WorkspaceActivated": {"id": 1, "focused": True}}, {"WindowFocusChanged": {"id": 7}}]


class NiriStateTest(unittest.TestCase):
    def verdict(self, events):
        st = ig.NiriState()
        for ev in events:
            st.apply(ev)
        return st.verdict(PID, "ease-mpe")

    def test_sequences(self):
        self.assertEqual(self.verdict(INITIAL), (False, ig.REASON_WORKSPACE))
        self.assertEqual(self.verdict(INITIAL + TO_OURS), (True, ""))
        self.assertEqual(self.verdict(INITIAL + TO_OURS + TO_ZYNTHIAN), (False, ig.REASON_WORKSPACE))
        # Another window takes the focus on our workspace (a dialog, a floating window)
        opened = {"WindowOpenedOrChanged": {"window": window(11, 2, True, 3, "dialog")}}
        self.assertEqual(self.verdict(INITIAL + TO_OURS + [opened]), (False, ig.REASON_FOCUS))
        closed = [{"WindowClosed": {"id": 11}}, {"WindowFocusChanged": {"id": 9}}]
        self.assertEqual(self.verdict(INITIAL + TO_OURS + [opened] + closed), (True, ""))
        # Nothing focused (an empty workspace)
        self.assertEqual(self.verdict(INITIAL + TO_OURS + [{"WindowFocusChanged": {"id": None}}]),
                         (False, ig.REASON_FOCUS))
        # The overview
        self.assertEqual(self.verdict(INITIAL + TO_OURS + [{"OverviewOpenedOrClosed": {"is_open": True}}]),
                         (False, ig.REASON_OVERVIEW))
        # Our window moved to the shown workspace (by PID; the app id matched too)
        moved = {"WindowOpenedOrChanged": {"window": window(9, 1, True, PID, "ease-mpe")}}
        self.assertEqual(self.verdict(INITIAL + [moved]), (True, ""))

    def test_two_outputs(self):
        """Each output has its active workspace; ours shown on the other output, but the focus
        is on this one's window: not ours."""
        events = [{"WorkspacesChanged": {"workspaces": [workspace(1, "A", True, True), workspace(2, "B", True)]}},
                  {"WindowsChanged": {"windows": [window(7, 1, True), window(9, 2, False, PID, "ease-mpe")]}}]
        self.assertEqual(self.verdict(events), (False, ig.REASON_FOCUS))
        events.append({"WorkspaceActivated": {"id": 2, "focused": True}})
        events.append({"WindowFocusChanged": {"id": 9}})
        self.assertEqual(self.verdict(events), (True, ""))
        # Another workspace activated on output A: ours on B stays shown
        events.append({"WorkspaceActivated": {"id": 3, "focused": False}})
        self.assertEqual(self.verdict(events), (True, ""))

    def test_unknown_window(self):
        """Our window not known (by PID or a unique app id): niri can't tell."""
        st = ig.NiriState()
        for ev in INITIAL:
            st.apply(ev)
        self.assertEqual(st.verdict(1234, "nope"), (None, ""))
        self.assertEqual(st.verdict(1234, "ease-mpe")[0], False)  # the only one with the app id
        st.apply({"WindowOpenedOrChanged": {"window": window(12, 1, False, 5, "ease-mpe")}})
        self.assertEqual(st.verdict(1234, "ease-mpe"), (None, ""))  # two: ambiguous
        st.apply({"Unknown": {}})
        st.apply("garbage")


class FakeNiriStream:
    """niri's IPC socket for event streams: a ``"EventStream"`` request gets {"Ok": "Handled"},
    then the initial events and every event sent later."""

    def __init__(self, path, initial=INITIAL):
        self.path = path
        self.initial = list(initial)
        self.conns = []
        self.requests = []
        self.lock = threading.Lock()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(4)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            data = b""
            while b"\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            req = json.loads(data.split(b"\n", 1)[0])
            self.requests.append(req)
            if req != "EventStream":
                conn.sendall(b'{"Err": "only streams here"}\n')
                conn.close()
                continue
            conn.sendall(b'{"Ok": "Handled"}\n' + b"".join(json.dumps(ev).encode() + b"\n" for ev in self.initial))
            with self.lock:
                self.conns.append(conn)

    def send(self, *events):
        with self.lock:
            for conn in self.conns:
                for ev in events:
                    conn.sendall(json.dumps(ev).encode() + b"\n")

    def close(self):
        """niri goes away: the socket and every stream."""
        self.sock.close()
        with self.lock:
            for conn in self.conns:
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                conn.close()
            self.conns.clear()
        if os.path.exists(self.path):
            os.unlink(self.path)


class Recorder:
    """The watcher's verdicts (from its thread)."""

    def __init__(self):
        self.got = []
        self.cond = threading.Condition()

    def __call__(self, active, reason):
        with self.cond:
            self.got.append((active, reason))
            self.cond.notify_all()

    def wait_for(self, verdict, timeout=3.0):
        with self.cond:
            ok = self.cond.wait_for(lambda: self.got and self.got[-1] == verdict, timeout)
        if not ok:
            raise AssertionError(f"no {verdict}: {self.got}")


class WatcherTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ease-niri-")
        self.path = os.path.join(self.dir, "niri.sock")
        self.niri = FakeNiriStream(self.path)
        self.rec = Recorder()
        self.logs = []
        self.watcher = ig.NiriFocusWatcher(self.path, self.rec, pid=PID, retry=0.05, log=self.logs.append).start()

    def tearDown(self):
        self.watcher.close()
        self.niri.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_focus_and_workspaces(self):
        self.rec.wait_for((False, ig.REASON_WORKSPACE))
        self.assertEqual(self.niri.requests, ["EventStream"])
        self.niri.send(*TO_OURS)
        self.rec.wait_for((True, ""))
        self.niri.send({"OverviewOpenedOrClosed": {"is_open": True}})
        self.rec.wait_for((False, ig.REASON_OVERVIEW))
        self.niri.send({"OverviewOpenedOrClosed": {"is_open": False}})
        self.rec.wait_for((True, ""))
        self.niri.send(*TO_ZYNTHIAN)  # a swipe to zynthian's workspace: no touch of ours
        self.rec.wait_for((False, ig.REASON_WORKSPACE))
        self.assertTrue(self.watcher.connected)

    def test_niri_restart(self):
        """niri goes away: niri can't tell (None, the gate follows Qt); back: the stream again."""
        self.rec.wait_for((False, ig.REASON_WORKSPACE))
        self.niri.send(*TO_OURS)
        self.rec.wait_for((True, ""))
        self.niri.close()
        self.rec.wait_for((None, ""))
        self.assertFalse(self.watcher.connected)
        time.sleep(0.15)  # retries meanwhile (no socket)
        self.assertEqual(self.rec.got[-1], (None, ""))
        self.niri = FakeNiriStream(self.path, INITIAL + TO_OURS)
        self.rec.wait_for((True, ""))
        self.assertTrue(any("niri" in line for line in self.logs))

    def test_close(self):
        self.rec.wait_for((False, ig.REASON_WORKSPACE))
        self.watcher.close()
        self.assertFalse(self.watcher._thread.is_alive())


class Clock:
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


class GateTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.got = []
        self.gate = ig.InputGate(lambda a, r: self.got.append((a, r)), self.clock.call_later)

    def test_debounce(self):
        self.gate.set_qt(True)
        self.assertEqual(self.got, [(True, "")])
        # A flicker during a fullscreen toggle: nothing
        self.gate.set_qt(False)
        self.clock.advance(0.02)
        self.gate.set_qt(True)
        self.clock.advance(0.1)
        self.assertEqual(self.got, [(True, "")])
        # Inactive for longer: closed after the debounce
        self.gate.set_qt(False)
        self.clock.advance(0.03)
        self.assertEqual(self.got, [(True, "")])
        self.clock.advance(0.03)
        self.assertEqual(self.got[-1], (False, ig.REASON_INACTIVE))
        # Opening is immediate
        self.gate.set_qt(True)
        self.assertEqual(self.got[-1], (True, ""))
        self.gate.set_qt(True, hidden=True)
        self.clock.advance(0.06)
        self.assertEqual(self.got[-1], (False, ig.REASON_HIDDEN))

    def test_and(self):
        self.gate.set_qt(True)
        self.gate.set_niri(False, ig.REASON_WORKSPACE)  # Qt still says active: niri knows better
        self.clock.advance(0.06)
        self.assertEqual(self.got[-1], (False, ig.REASON_WORKSPACE))
        self.gate.set_niri(True)
        self.assertEqual(self.got[-1], (True, ""))
        self.gate.set_qt(False)
        self.clock.advance(0.06)
        self.assertEqual(self.got[-1], (False, ig.REASON_INACTIVE))
        self.gate.set_niri(None)  # niri gone: Qt decides
        self.clock.advance(0.06)
        self.assertEqual(self.got[-1], (False, ig.REASON_INACTIVE))
        self.gate.set_qt(True)
        self.assertEqual(self.got[-1], (True, ""))

    def test_disabled(self):
        gate = ig.InputGate(lambda a, r: self.got.append((a, r)), self.clock.call_later, enabled=False)
        gate.set_qt(False, hidden=True)
        gate.set_niri(False, ig.REASON_WORKSPACE)
        self.clock.advance(1)
        self.assertEqual(self.got, [(True, "")])


def frame(t, *slots):
    """One evdev frame: (slot, tracking id, x, y) per slot (tracking id -1: lifted, x None: no
    position change)."""
    sec, usec = divmod(t, 1_000_000)
    evs = []
    for slot, tid, x, y in slots:
        evs += [(SLOT, slot), (TID, tid)] if tid is not None else [(SLOT, slot)]
        if x is not None:
            evs += [(X, x), (Y, y)]
    return [(sec, usec, EV_ABS, c, v) for c, v in evs] + [(sec, usec, EV_SYN, 0, 0)]


def kinds(messages):
    return [m[0] & 0xF0 for m in messages]


@unittest.skipUnless(native.available(), "libeasempe not available")
class NativeGateTest(unittest.TestCase):
    """The engine with an evdev device (fed), the Duet's characteristics."""

    def setUp(self):
        self.got = []
        self.engine = native.NativeEngine(sink=lambda t, data: self.got.append(data))
        self.inst = Instrument(None, Settings())
        self.inst.attach_native(self.engine, send_config=False)
        self.engine.set_device_info(native.device_info(7200, 11520, slots=10, resolution=53))
        self.engine.set_transform(native.make_transform())
        self.inst.set_native_enabled(True)

    def tearDown(self):
        self.engine.close()

    def feed(self, *frames):
        for f in frames:
            self.engine.feed_events(f)
        self.engine.sync()

    def test_close_releases(self):
        listener = []
        self.inst.add_listener(listener.append)
        self.feed(frame(1_000_000, (0, 10, 3600, 5760), (1, 11, 1000, 2000)))
        self.feed(frame(1_010_000, (0, None, 3900, 5000)))  # a bend and a CC74
        self.assertEqual(kinds(self.got).count(0x90), 2)
        self.got.clear()
        self.inst.set_input_active(False, ig.REASON_WORKSPACE)
        self.engine.sync()
        self.assertTrue(self.inst.input_paused)
        self.assertEqual(self.inst.input_reason, ig.REASON_WORKSPACE)
        self.assertIn("input", listener)
        self.assertEqual(kinds(self.got)[:2], [0x80, 0x80])
        rest = self.got[2:]
        self.assertTrue(rest, "the rest values")
        self.assertTrue(any(m[0] & 0xF0 == 0xE0 and m[1:] == b"\x00\x40" for m in rest))  # bend 8192
        self.assertTrue(any(m[0] & 0xF0 == 0xB0 and m[1] == 74 and m[2] == 64 for m in rest))
        state = self.engine.state()
        self.assertFalse(state["enabled"])
        self.assertFalse(state["device_input"])
        self.assertEqual(state["touches"], [])
        # Touches while closed play nothing (the device's and injected ones)
        self.got.clear()
        self.feed(frame(1_020_000, (0, None, 4000, 5000)), frame(1_030_000, (2, 12, 500, 500)))
        self.inst.touch(TouchEvent("down", 1, 0.5, 0.5))
        self.engine.sync()
        self.assertEqual(self.got, [])
        self.assertEqual(self.engine.state()["touches"], [])

    def test_reopen_ignores_fingers_down(self):
        self.inst.set_input_active(False, "window not active")
        self.feed(frame(1_000_000, (0, 10, 3600, 5760)))  # down while closed
        self.inst.set_input_active(True)
        self.engine.sync()
        self.assertFalse(self.inst.input_paused)
        self.assertEqual(self.inst.input_reason, "")
        self.feed(frame(1_010_000, (0, None, 3700, 5000)))  # still down: ignored
        self.assertEqual(self.got, [])
        self.feed(frame(1_020_000, (0, -1, None, None)), frame(1_030_000, (0, 13, 3600, 5760)))
        self.assertEqual(kinds(self.got)[-1], 0x90)  # lifted, a new one plays

    def test_finger_across_reopen(self):
        """Down before closing, held through: released at closing, ignored after reopening until
        it lifts."""
        self.feed(frame(1_000_000, (0, 10, 3600, 5760)))
        self.inst.set_input_active(False, "window not active")
        self.inst.set_input_active(True)
        self.engine.sync()
        self.got.clear()
        self.feed(frame(1_010_000, (0, None, 1000, 1000)))
        self.assertEqual(self.got, [])
        self.assertEqual(self.engine.state()["touches"], [])

    def test_qt_fallback_not_gated(self):
        """The Qt touch fallback (device input off): the compositor routes Qt's touches, the gate
        holds nothing back."""
        self.inst.set_device_input(False)
        self.inst.set_input_active(False, "window not active")
        self.assertFalse(self.inst.input_paused)
        self.inst.touch(TouchEvent("down", 1, 0.5, 0.5))
        self.engine.sync()
        self.assertEqual(kinds(self.got)[-1], 0x90)
        self.assertFalse(self.engine.device_input)
        self.inst.set_device_input(True)  # the device again: paused now
        self.engine.sync()
        self.assertTrue(self.inst.input_paused)
        self.assertFalse(self.engine.device_input)
        self.assertFalse(self.engine.state()["enabled"])

    def test_samples_gated(self):
        """The debug view's samples: no device downs and moves while closed, nor afterwards for a
        finger down across the reopening (its up passes)."""
        self.inst.set_sampling(True)
        self.feed(frame(1_000_000, (0, 10, 3600, 5760)))
        self.assertEqual([(s["kind"], s["id"]) for s in self.inst.read_samples()], [("down", 10)])
        self.inst.set_input_active(False, "window not active")
        self.feed(frame(1_010_000, (0, None, 3000, 3000)), frame(1_020_000, (1, 11, 100, 100)))
        self.inst.touch(TouchEvent("down", 5, 0.5, 0.5))  # an injected one is no device touch
        self.engine.sync()
        got = [(s["kind"], s["id"], s["device"]) for s in self.inst.read_samples()]
        self.assertNotIn(("move", 10, True), got)
        self.assertNotIn(("down", 11, True), got)
        self.assertIn(("down", 5, False), got)
        self.inst.set_input_active(True)
        self.feed(frame(1_030_000, (1, None, 200, 200)), frame(1_040_000, (2, 12, 300, 300)))
        got = [(s["kind"], s["id"]) for s in self.inst.read_samples()]
        self.assertEqual(got, [("down", 12)])
        self.feed(frame(1_050_000, (1, -1, None, None)))
        self.assertEqual([(s["kind"], s["id"]) for s in self.inst.read_samples()], [("up", 11)])

    def test_calibration_gated(self):
        inst = Instrument(None, Settings().updated(surface="hands", hands_rows=1))
        engine = native.NativeEngine()
        try:
            inst.attach_native(engine, send_config=False)
            engine.set_device_info(native.device_info(7200, 11520, slots=10, resolution=53))
            engine.set_transform(native.make_transform())
            inst.set_aspect(1280 / 800)
            inst.set_surface_mm(110, "evdev")
            inst.start_calibration()
            for f in (frame(1_000_000, (0, 10, 3000, 5000)), frame(1_000_000, (1, 11, 3500, 5200))):
                engine.feed_events(f)
            engine.sync()
            inst.poll()
            self.assertEqual(inst.calibration_info()["touches"], 2)
            inst.set_input_active(False, "window not active")
            self.assertEqual(inst.calibration_info()["touches"], 0)
            engine.feed_events(frame(1_010_000, (2, 12, 4000, 5000)))
            engine.sync()
            inst.poll()
            self.assertEqual(inst.calibration_info()["touches"], 0)
            inst.set_input_active(True)
            engine.feed_events(frame(1_020_000, (0, None, 3100, 5100)))
            engine.sync()
            inst.poll()
            self.assertEqual(inst.calibration_info()["touches"], 0)  # still down from before
            engine.feed_events(frame(1_030_000, (3, 13, 3100, 5100)))
            engine.sync()
            inst.poll()
            self.assertEqual(inst.calibration_info()["touches"], 1)
        finally:
            engine.close()


@unittest.skipUnless(native.available(), "libeasempe not available")
class RemoteGridGateTest(unittest.TestCase):
    """The remote grid fed by the engine from the device: closing lifts its keys, nothing is
    written while closed, a finger down across the reopening writes nothing until it lifts."""

    def setUp(self):
        from ease_mpe import surface_shm as shm
        from ease_mpe.grid_host import GridHost
        self.shm = shm
        self.dir = tempfile.mkdtemp(prefix="ease-grid-gate-")
        self.client = shm.Client.create(os.path.join(self.dir, "surface-test-0.shm"), "test", 0,
                                        features=shm.F_GRID)
        self.client.want(grid=(16, 8), events=0)
        self.client.set_state(shm.READY)
        self.host = GridHost(self.dir, clock=lambda: 1_000_000)
        self.host.set_active(True)
        self.engine = native.NativeEngine()
        self.inst = Instrument(None, Settings().updated(surface="grid"))
        self.inst.grid_native = self.host.set_native
        self.inst.grid_samples = self.host.samples
        self.inst.attach_native(self.engine, send_config=False)
        self.engine.set_device_info(native.device_info(1600, 800, slots=4))
        self.engine.set_transform(native.make_transform())
        self.host.set_visible(True)
        self.assertTrue(self.host.native_writes)

    def tearDown(self):
        self.host.close()
        self.engine.close()
        self.client.remove()
        shutil.rmtree(self.dir, ignore_errors=True)

    def feed(self, *frames):
        for f in frames:
            self.engine.feed_events(f)
        self.engine.sync()
        self.inst.poll()

    def events(self):
        return [(e.kind, e.x, e.y, e.value) for e in self.client.pop_all()]

    def test_gate(self):
        shm = self.shm
        self.client.pop_all()
        self.feed(frame(1_000_000, (0, 10, 50, 50)))
        self.assertEqual(self.events(), [(shm.EV_KEY, 0, 0, 1)])
        self.inst.set_input_active(False, ig.REASON_WORKSPACE)
        self.engine.sync()
        self.assertEqual(self.events(), [(shm.EV_KEY, 0, 0, 0)])  # the key up
        self.assertEqual(self.client.read_held()[1], set())
        # The app hides the grid as well (Main.qml: !inputPaused): EV_RESET only if keys were held
        self.host.set_visible(False)
        self.host.set_visible(True)
        self.events()
        self.feed(frame(1_010_000, (0, None, 1550, 50)), frame(1_020_000, (1, 11, 800, 400)))
        self.assertEqual(self.events(), [])
        self.inst.set_input_active(True)
        self.engine.sync()
        self.feed(frame(1_030_000, (1, None, 900, 400)))
        self.assertEqual(self.events(), [])  # down across the reopening
        self.feed(frame(1_040_000, (1, -1, None, None)), frame(1_050_000, (2, 12, 50, 750)))
        self.assertEqual(self.events(), [(shm.EV_KEY, 0, 7, 1)])


@unittest.skipUnless(native.available(), "libeasempe not available")
class WindowGateTest(unittest.TestCase):
    """The app's wiring offscreen (main.start_input_gate): Qt's window state through the gate to
    the instrument and the bridge (inputPaused, the status line)."""

    def test_window(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtGui import QGuiApplication, QWindow
            from PySide6.QtTest import QTest
        except ImportError:
            self.skipTest("no PySide6")
        from ease_mpe.loop import QtLoop
        from ease_mpe.main import start_input_gate
        from ease_mpe.qt_bridge import EaseBridge
        app = QGuiApplication.instance() or QGuiApplication([])
        got = []
        engine = native.NativeEngine(device="/nonexistent/event99", sink=lambda t, data: got.append(data))
        env = os.environ.pop("NIRI_SOCKET", None)
        try:
            inst = Instrument(RecordingOut(), Settings())
            inst.attach_native(engine, send_config=False)
            inst.set_native_enabled(True)
            bridge = EaseBridge(inst)
            win = QWindow()
            gate = start_input_gate(app, win, bridge, QtLoop(app))
            self.assertIsNotNone(gate)
            self.assertIsNone(gate.watcher)  # no niri
            QTest.qWait(80)
            bridge._tick()
            self.assertTrue(bridge.inputPaused)  # not shown yet
            self.assertIn(f"Input paused ({ig.REASON_HIDDEN})", bridge.statusText)
            self.assertTrue(bridge.nativeInput)  # the device stays the input (Qt's stays off)
            win.show()
            win.requestActivate()
            QTest.qWaitForWindowExposed(win)
            QTest.qWait(80)
            if not win.isActive():
                gate.set_qt(True)  # offscreen may not activate: the handler's input directly
            bridge._tick()
            engine.sync()
            self.assertFalse(bridge.inputPaused)
            self.assertNotIn("Input paused", bridge.statusText)
            self.assertTrue(engine.state()["enabled"])
            self.assertTrue(engine.state()["device_input"])
            # Another window takes the activation
            other = QWindow()
            other.show()
            other.requestActivate()
            QTest.qWaitForWindowExposed(other)
            QTest.qWait(80)
            if win.isActive():
                gate.set_qt(False)
                QTest.qWait(80)
            bridge._tick()
            self.assertIn(f"Input paused ({ig.REASON_INACTIVE})", bridge.statusText)
            win.requestActivate()
            QTest.qWait(80)
            if not win.isActive():
                gate.set_qt(True)
            bridge._tick()
            self.assertFalse(bridge.inputPaused)
            other.destroy()
            win.hide()
            QTest.qWait(80)
            bridge._tick()
            engine.sync()
            self.assertTrue(bridge.inputPaused)
            self.assertFalse(engine.state()["enabled"])
            self.assertFalse(engine.state()["device_input"])
            gate.close()
            # --no-input-gate
            gate = start_input_gate(app, win, bridge, QtLoop(app), enabled=False)
            QTest.qWait(80)
            self.assertFalse(inst.input_paused)
            gate.close()
            win.destroy()
            bridge.detach()
        finally:
            if env is not None:
                os.environ["NIRI_SOCKET"] = env
            engine.close()

    def test_no_device(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtGui import QGuiApplication, QWindow
        except ImportError:
            self.skipTest("no PySide6")
        from ease_mpe.loop import QtLoop
        from ease_mpe.main import start_input_gate
        from ease_mpe.qt_bridge import EaseBridge
        app = QGuiApplication.instance() or QGuiApplication([])
        bridge = EaseBridge(Instrument(None, Settings()))
        self.assertIsNone(start_input_gate(app, QWindow(), bridge, QtLoop(app)))
        bridge.detach()


if __name__ == "__main__":
    unittest.main()
