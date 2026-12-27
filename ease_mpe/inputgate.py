# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The input gate of the standalone app (doc/NATIVE.md "The input gate"): the native engine reads
the touchscreen through evdev, past the compositor, so it would play from touches meant for other
windows (another niri workspace shown, another window focused). The device's touches play only
while the window is shown and active (Instrument.set_input_active). Qt-free; the app (main.py)
feeds it.

Two sources, ANDed:

- **Qt**: the window's ``active`` and its ``visibility`` (hidden, minimized);
- **niri** (``NIRI_SOCKET``): its IPC event stream, in a background thread: our window (by PID,
  else the only one with our app id) has the focus, its workspace is the active one of its output
  and the overview is closed. Workspace switches by gesture or key need no touch of ours. While
  niri isn't reachable (not running, restarted, our window not found) only Qt decides; the thread
  connects again every ``retry`` seconds.

Closing the gate waits ``debounce`` seconds (activation flickers during fullscreen toggles must not
cut the notes); opening is immediate. ``enabled`` False (``--no-input-gate``, a kiosk where the app
is the only window): the gate stays open.

niri's event stream (niri-ipc): the request ``"EventStream"`` on its own connection, the reply
``{"Ok": "Handled"}``, then one JSON event per line, externally tagged, e.g.
``{"WorkspacesChanged": {"workspaces": [...]}}``, ``{"WorkspaceActivated": {"id": 3, "focused":
true}}``, ``{"WindowsChanged": {"windows": [...]}}``, ``{"WindowOpenedOrChanged": {"window":
{...}}}``, ``{"WindowClosed": {"id": 5}}``, ``{"WindowFocusChanged": {"id": 5}}`` (null: none),
``{"OverviewOpenedOrClosed": {"is_open": true}}``; the first events give the full state.
"""

import json
import os
import socket
import threading
from typing import Callable

REASON_INACTIVE = "window not active"
REASON_HIDDEN = "window hidden"
REASON_FOCUS = "another window has the focus"
REASON_WORKSPACE = "workspace not shown"
REASON_OVERVIEW = "niri overview open"
DEBOUNCE = 0.05


class NiriState:
    """niri's windows, workspaces and overview as the event stream tells them."""

    def __init__(self):
        self.windows: dict[int, dict] = {}
        self.workspaces: dict[int, dict] = {}
        self.overview = False

    def apply(self, event: dict) -> None:
        if not isinstance(event, dict) or len(event) != 1:
            return
        (name, body), = event.items()
        body = body if isinstance(body, dict) else {}
        if name == "WorkspacesChanged":
            self.workspaces = {ws["id"]: dict(ws) for ws in body.get("workspaces", []) if "id" in ws}
        elif name == "WorkspaceActivated":
            ws = self.workspaces.get(body.get("id"))
            if ws is None:
                return
            for other in self.workspaces.values():
                if other.get("output") == ws.get("output"):
                    other["is_active"] = False
                if body.get("focused"):
                    other["is_focused"] = False
            ws["is_active"] = True
            if body.get("focused"):
                ws["is_focused"] = True
        elif name == "WorkspaceActiveWindowChanged":
            ws = self.workspaces.get(body.get("workspace_id"))
            if ws is not None:
                ws["active_window_id"] = body.get("active_window_id")
        elif name == "WindowsChanged":
            self.windows = {w["id"]: dict(w) for w in body.get("windows", []) if "id" in w}
        elif name == "WindowOpenedOrChanged":
            w = body.get("window") or {}
            if "id" not in w:
                return
            if w.get("is_focused"):
                for other in self.windows.values():
                    other["is_focused"] = False
            self.windows[w["id"]] = dict(w)
        elif name == "WindowClosed":
            self.windows.pop(body.get("id"), None)
        elif name == "WindowFocusChanged":
            for w in self.windows.values():
                w["is_focused"] = w["id"] == body.get("id")
        elif name == "OverviewOpenedOrClosed":
            self.overview = bool(body.get("is_open"))

    def find(self, pid: int | None, app_id: str | None) -> dict | None:
        """Our window: by PID, else the only one with the app id."""
        if pid is not None:
            for w in self.windows.values():
                if w.get("pid") == pid:
                    return w
        if app_id is not None:
            mine = [w for w in self.windows.values() if w.get("app_id") == app_id]
            if len(mine) == 1:
                return mine[0]
        return None

    def verdict(self, pid: int | None, app_id: str | None) -> tuple[bool | None, str]:
        """(True, ""): our window has the focus on a shown workspace; (False, reason); (None,
        ""): niri can't tell (our window not known)."""
        w = self.find(pid, app_id)
        if w is None:
            return None, ""
        if self.overview:
            return False, REASON_OVERVIEW
        ws = self.workspaces.get(w.get("workspace_id"))
        if ws is not None and not ws.get("is_active"):
            return False, REASON_WORKSPACE
        if not w.get("is_focused"):
            return False, REASON_FOCUS
        return True, ""


class NiriFocusWatcher:
    """Follows niri's event stream in a daemon thread; ``on_change(active, reason)`` (on that
    thread: hand it over to the UI loop) whenever the verdict changes; ``active`` None while niri
    can't tell (not connected, our window not known)."""

    def __init__(self, path: str, on_change: Callable[[bool | None, str], None], pid: int | None = None,
                 app_id: str | None = "ease-mpe", retry: float = 1.0, log=lambda text: None):
        self.path = path
        self.on_change = on_change
        self.pid = os.getpid() if pid is None else pid
        self.app_id = app_id
        self.retry = retry
        self.log = log
        self.verdict: tuple[bool | None, str] = (None, "")
        self.connected = False
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="niri-events", daemon=True)

    def start(self) -> "NiriFocusWatcher":
        self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self._thread.join(2.0)

    def _report(self, verdict: tuple[bool | None, str]) -> None:
        if verdict != self.verdict:
            self.verdict = verdict
            self.on_change(*verdict)

    def _run(self) -> None:
        logged = False
        while not self._stop.is_set():
            try:
                self._stream()
                if not self._stop.is_set():
                    self.log("niri: the event stream ended; the input gate follows Qt until it is back")
                logged = False
            except OSError as ex:
                if not logged and not self._stop.is_set():
                    self.log(f"niri: no event stream ({ex}); the input gate follows Qt, retrying")
                    logged = True
            except ValueError as ex:
                self.log(f"niri: bad event stream ({ex}); the input gate follows Qt, retrying")
            self.connected = False
            self._report((None, ""))
            self._stop.wait(self.retry)

    def _stream(self) -> None:
        state = NiriState()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            with self._lock:
                self._sock = s
            try:
                if self._stop.is_set():
                    return
                s.connect(self.path)
                s.sendall(b'"EventStream"\n')
                reader = s.makefile("rb")
                first = reader.readline()
                if not first:
                    raise OSError("closed before the reply")
                reply = json.loads(first)
                if not isinstance(reply, dict) or "Ok" not in reply:
                    raise ValueError(f"EventStream refused: {reply!r}")
                self.connected = True
                for line in reader:
                    if self._stop.is_set():
                        return
                    line = line.strip()
                    if not line:
                        continue
                    state.apply(json.loads(line))
                    self._report(state.verdict(self.pid, self.app_id))
            finally:
                with self._lock:
                    self._sock = None


class InputGate:
    """Combines the window's sources and debounces the closing; ``apply(active, reason)`` gets
    the outcome (Instrument.set_input_active), ``call_later(seconds, fn)`` schedules on the UI
    loop."""

    def __init__(self, apply: Callable[[bool, str], None], call_later, enabled: bool = True,
                 debounce: float = DEBOUNCE):
        self.apply = apply
        self.call_later = call_later
        self.enabled = enabled
        self.debounce = debounce
        self.qt: tuple[bool, str] = (True, "")
        self.niri: tuple[bool | None, str] = (None, "")
        self.state: tuple[bool, str] | None = None
        self.watcher: NiriFocusWatcher | None = None
        """niri's event stream feeding set_niri (closed with the gate)."""
        self._serial = 0

    def close(self) -> None:
        if self.watcher is not None:
            self.watcher.close()
            self.watcher = None

    def set_qt(self, active: bool, hidden: bool = False) -> None:
        """Qt's window: active, hidden (visibility Hidden or Minimized)."""
        self.qt = (True, "") if active and not hidden else (False, REASON_HIDDEN if hidden else REASON_INACTIVE)
        self._evaluate()

    def set_niri(self, active: bool | None, reason: str = "") -> None:
        """niri's verdict (NiriFocusWatcher); None: niri can't tell."""
        self.niri = (active, reason)
        self._evaluate()

    def verdict(self) -> tuple[bool, str]:
        if not self.enabled:
            return True, ""
        if not self.qt[0]:
            return self.qt
        if self.niri[0] is False:
            return False, self.niri[1]
        return True, ""

    def _evaluate(self) -> None:
        verdict = self.verdict()
        self._serial += 1
        if verdict[0]:
            self._set(verdict)
            return
        serial = self._serial
        self.call_later(self.debounce, lambda: serial == self._serial and self._set(self.verdict()))

    def _set(self, verdict: tuple[bool, str]) -> None:
        if verdict != self.state:
            self.state = verdict
            self.apply(*verdict)
