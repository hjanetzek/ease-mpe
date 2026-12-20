# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The window must cover its screen while the native engine reads the touchscreen (doc/NATIVE.md
"Fullscreen"): evdev positions are the panel's, mapped to the whole screen, so a window that is
smaller (a tiling compositor ignoring the fullscreen request, a window put back to a tile) plays
the wrong notes. Qt-free; the app (main.py) feeds it the window's and the screen's geometry and
applies the modes it decides.

On a mismatch (the window's size, and its position where known, differ from the screen's):

1. if the window should be fullscreen (``--fullscreen``, F11) and niri runs (``NIRI_SOCKET``),
   ask niri over its IPC socket: our window by PID (else app id), and if niri sees it smaller
   than its output, the action ``FullscreenWindow`` (a toggle in niri, so only then), at most
   ``attempts`` times per mismatch; it is checked again after ``recheck`` seconds;
2. meanwhile, and when that isn't possible or fails: where Qt knows the window's position (X11,
   eglfs), the touches are mapped through the window's geometry (MODE_MAPPED); else (Wayland)
   the device's touches are switched off and Qt's touch points play (MODE_QT), with a note for
   the status bar.

When the window covers the screen again, the device plays (MODE_DEVICE).

niri's IPC (niri-ipc): one JSON request per line on the Unix socket, one JSON reply line,
``{"Ok": ...}`` or ``{"Err": "..."}``; requests such as ``"Windows"``, ``"Workspaces"``,
``"Outputs"``, ``{"Action": {"FullscreenWindow": {"id": 5}}}``, ``{"Action": {"Spawn":
{"command": [...]}}}``.
"""

import json
import os
import socket
from dataclasses import dataclass
from typing import Callable

MODE_DEVICE = "device"
"""The window covers the screen: the device plays through the plain transform."""
MODE_MAPPED = "mapped"
"""The window's geometry is known: the device plays, mapped through it."""
MODE_QT = "qt"
"""The device's touches are off; Qt's touch points play."""
TOLERANCE = 1.0


class NiriError(RuntimeError):
    pass


def niri_socket(env=None) -> str | None:
    """NIRI_SOCKET if it names a socket that exists."""
    env = os.environ if env is None else env
    path = env.get("NIRI_SOCKET")
    return path if path and os.path.exists(path) else None


class NiriIpc:
    """A client of niri's IPC socket (a connection per request)."""

    def __init__(self, path: str, timeout: float = 1.0):
        self.path = path
        self.timeout = timeout

    @classmethod
    def from_env(cls, env=None) -> "NiriIpc | None":
        path = niri_socket(env)
        return cls(path) if path else None

    def request(self, req):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(self.timeout)
                s.connect(self.path)
                s.sendall(json.dumps(req).encode() + b"\n")
                s.shutdown(socket.SHUT_WR)
                data = b""
                while b"\n" not in data:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    data += chunk
        except OSError as ex:
            raise NiriError(f"niri IPC {self.path}: {ex}") from None
        try:
            reply = json.loads(data.split(b"\n", 1)[0])
        except ValueError:
            raise NiriError(f"niri IPC: bad reply {data[:80]!r}") from None
        if not isinstance(reply, dict):
            raise NiriError(f"niri IPC: bad reply {reply!r}")
        if "Err" in reply:
            raise NiriError(f"niri: {reply['Err']}")
        return reply.get("Ok")

    def _list(self, name: str):
        ok = self.request(name)
        if not isinstance(ok, dict) or name not in ok:
            raise NiriError(f"niri IPC: no {name} in {ok!r}")
        return ok[name]

    def windows(self) -> list[dict]:
        return self._list("Windows")

    def workspaces(self) -> list[dict]:
        return self._list("Workspaces")

    def outputs(self) -> dict:
        return self._list("Outputs")

    def action(self, name: str, **args) -> None:
        self.request({"Action": {name: args}})

    def fullscreen_window(self, window_id: int) -> None:
        """Toggles fullscreen of the window."""
        self.action("FullscreenWindow", id=window_id)

    def spawn(self, command: list[str]) -> None:
        self.action("Spawn", command=list(command))

    def find_window(self, pid: int | None = None, app_id: str | None = None) -> dict | None:
        """Our window: by PID, else the only one with the app id."""
        windows = self.windows()
        if pid is not None:
            mine = [w for w in windows if w.get("pid") == pid]
            if mine:
                return mine[0]
        if app_id is not None:
            mine = [w for w in windows if w.get("app_id") == app_id]
            if len(mine) == 1:
                return mine[0]
        return None

    def window_fills_output(self, window: dict) -> bool | None:
        """niri's view: the window's size equals its output's logical size (None: unknown)."""
        size = (window.get("layout") or {}).get("window_size")
        if not size:
            return None
        output = None
        for ws in self.workspaces():
            if ws.get("id") == window.get("workspace_id"):
                output = ws.get("output")
        logical = (self.outputs().get(output) or {}).get("logical") if output else None
        if not logical:
            return None
        return abs(size[0] - logical["width"]) <= TOLERANCE and abs(size[1] - logical["height"]) <= TOLERANCE


@dataclass(frozen=True)
class Geometry:
    window: tuple[float, float, float, float]
    """x, y, width, height (logical pixels; x/y meaningless unless position_known)."""
    screen: tuple[float, float, float, float]
    position_known: bool = False

    def covers(self) -> bool:
        wx, wy, ww, wh = self.window
        sx, sy, sw, sh = self.screen
        if abs(ww - sw) > TOLERANCE or abs(wh - sh) > TOLERANCE:
            return False
        return not self.position_known or (abs(wx - sx) <= TOLERANCE and abs(wy - sy) <= TOLERANCE)

    def offset(self) -> tuple[float, float]:
        """The window's position on its screen."""
        return self.window[0] - self.screen[0], self.window[1] - self.screen[1]


class ScreenFit:
    """Decides the touch mode from the geometry (see the module). ``call_later(seconds, fn)``
    schedules on the UI loop; ``apply(mode, geometry, note)`` switches the engine's input and
    transform; ``want_fullscreen()`` says whether the window should be fullscreen (only then is
    niri asked)."""

    def __init__(self, apply: Callable[[str, Geometry, str], None], call_later, niri: NiriIpc | None = None,
                 pid: int | None = None, app_id: str = "ease-mpe", want_fullscreen=lambda: True,
                 log=lambda text: None, settle: float = 0.4, recheck: float = 1.0, attempts: int = 2):
        self.apply = apply
        self.call_later = call_later
        self.niri = niri
        self.pid = os.getpid() if pid is None else pid
        self.app_id = app_id
        self.want_fullscreen = want_fullscreen
        self.log = log
        self.settle = settle
        self.recheck = recheck
        self.max_attempts = attempts
        self.geometry: Geometry | None = None
        self.mode: str | None = None
        self.note = ""
        self.attempts = 0
        self._serial = 0

    def update(self, geometry: Geometry) -> None:
        """A change of the window (size, position, screen, visibility): decided after
        ``settle`` seconds without another change (the compositor's configure settles)."""
        self.geometry = geometry
        self._schedule(self.settle)

    def _schedule(self, delay: float) -> None:
        self._serial += 1
        serial = self._serial
        self.call_later(delay, lambda: serial == self._serial and self.evaluate())

    def _set(self, mode: str, note: str) -> None:
        if mode != self.mode or note != self.note:
            self.mode, self.note = mode, note
            self.apply(mode, self.geometry, note)

    def _fallback(self, why: str) -> None:
        g = self.geometry
        if g.position_known:
            self._set(MODE_MAPPED, f"window not fullscreen ({why}): touches mapped to the window")
        else:
            self._set(MODE_QT, f"window not fullscreen ({why}): Qt touch input, not evdev")

    def evaluate(self) -> None:
        g = self.geometry
        if g is None:
            return
        if g.covers():
            self.attempts = 0
            self._set(MODE_DEVICE, "")
            return
        if not self.want_fullscreen():
            self._fallback("windowed")
            return
        if self.niri is None:
            self._fallback("no niri to ask")
            return
        if self.attempts >= self.max_attempts:
            self._fallback("niri didn't make it fullscreen")
            return
        self.attempts += 1
        try:
            window = self.niri.find_window(self.pid, self.app_id)
            if window is None:
                self._fallback("window not found in niri")
                return
            fills = self.niri.window_fills_output(window)
            if fills:
                self.log(f"niri: window {window['id']} fills its output, waiting for the resize")
            else:
                self.log(f"niri: fullscreen for window {window['id']} "
                         f"({(window.get('layout') or {}).get('window_size')})")
                self.niri.fullscreen_window(window["id"])
        except NiriError as ex:
            self.log(str(ex))
            self._fallback("niri IPC failed")
            return
        self._fallback("asked niri for fullscreen")
        self._schedule(self.recheck)
