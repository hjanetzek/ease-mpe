# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""Remote control and scripted runs, without Qt (README "Control socket"): the commands
(``Controller``), the Unix socket with JSON lines (``ControlServer``) and what a run does besides
the GUI (``Session``: the ``--touch`` actions, ``--dump`` at the end and on SIGUSR1,
``--control``).

Adapted from drivenbymoss-rust support/controller_simulator/sim_common/control.py: the same
protocol (one JSON request per line, e.g. ``{"cmd": "down", "id": 1, "x": 0.3, "y": 0.5}``; one
JSON response line, ``{"ok": true, "cmd": ...}`` or ``{"ok": false, "error": ...}``; a command
answers when it is done), with touch commands instead of the controllers' buttons. An optional
request id to echo is ``"req"`` here, as ``"id"`` is the touch id.

In ``--mode grid`` (the remote surface: ``surface``, the GridHost) the touch commands are the
surface's: a ``cell`` is the client's key (x, y from the top left), ``x``/``y`` a point
normalised to the grid's key area (outside 0..1: the other parts there), ``px``/``py`` a point of
the view in its pixels (the layout's, as the dump has it); all go the way a finger goes
(``Instrument.touch`` → the host's ``touch``: sliding, the held block, the native engine).
``button``, ``ring_key``, ``knob`` and ``ring`` press and turn the other parts without a finger
(GridHost.press / turn). Every touch-like reply has ``time_ns``, the CLOCK_MONOTONIC time of its
(first) event as written into the event (``up_ns`` the release's of a hold), for latency
measurements against ``dump``.
"""

import json
import os
import signal
import socket
import threading
import time
from typing import Callable

from . import state as ease_state
from .settings import SettingsError
from .touch import DOWN, MOVE, UP, ScriptError, TouchEvent, TouchSource

Reply = Callable[[dict], None]

SOCKET_NAME = "ease-mpe.sock"
CONTROL_AUTO = "auto"


def default_socket_path() -> str:
    """``--control auto``: $XDG_RUNTIME_DIR/ease-mpe.sock (``ease-mpe-ctl``'s default)."""
    return os.path.join(ease_state.runtime_dir(), SOCKET_NAME)


def socket_path(value: str | None) -> str | None:
    """The socket of a --control value ("auto": default_socket_path())."""
    if value == CONTROL_AUTO:
        return default_socket_path()
    return value

CELL_TOUCH = 1 << 16
"""The touch id of a ``cell`` command without one: this + y * 256 + x (its down and up match)."""
SCREENSHOT_SCALE = 4

COMMANDS = {
    "down": "down id=N (x, y | cell=[C, R], fx, fy | px, py): a finger lands (--mode grid: cell the client's key "
            "[X, Y] from the top left, x/y normalised to its keys, px/py the view's pixels)",
    "move": "move id=N (x, y | cell, fx, fy): it moves",
    "up": "up id=N [x, y | cell]: it lifts",
    "glide": "glide id=N (x, y | cell) [ms=300] [steps=10]: move there in steps; answers at the end",
    "tap": "tap (x, y | cell) [id=N] [ms=200]: down, hold, up",
    "wait": "wait ms=MS: answers after MS",
    "release_all": "release_all: lift every finger (and the buttons and ring keys the socket holds)",
    "config": "config: send the MPE configuration again (for a synth connected after the start)",
    "set": "set KEY=VALUE ...: change settings (e.g. {\"cmd\": \"set\", \"scale\": \"minor\", \"tonic\": \"D\"})",
    "settings": "settings: the current settings",
    "tunings": "tunings: the tunings and scales there are (README \"Tunings\"), the active tuning",
    "tuning": "tuning [name=NAME] [cents=[0, 111.7, ...]] [period_cents=1200] [scl=TEXT] [root=NOTE] "
              "[reference_hz=HZ] [use=auto|tuning|scale]: a tuning as data (Instrument.set_tuning); only name: "
              "select one; nothing: 12-TET",
    "calibrate": "calibrate [action=start|cancel|reset|status] [hand=auto|right|left] [wait=true]: the hands' "
                 "calibration (start: three fingers held still; wait: answer when it ends)",
    "cell": "cell x=X y=Y [ms=200 | down=true|false] [fx, fy] [id=N]: (--mode grid) the client's key X, Y "
            "(0-based from the top left): tapped (held ms), or held / let go",
    "button": "button index=N [ms=200 | down=true|false]: (--mode grid) press K(N+1) (0-based: K1 is 0, as "
              "EV_BUTTON's x): tapped (held ms), or held / let go",
    "ring_key": "ring_key index=N [ms=200 | down=true|false]: (--mode grid) the arc ring N's key (0-based)",
    "knob": "knob index=N steps=S [fine=false]: (--mode grid) turn E(N+1) (0-based: E1 is 0) by S detents "
            "(+ clockwise): one EV_KNOB",
    "ring": "ring index=N ticks=T [fine=false]: (--mode grid) turn arc ring N (0-based) by T ticks (1024 a turn): "
            "one EV_ENC",
    "screenshot_display": "screenshot_display path=PATH [scale=4]: (--mode grid, not with --no-gui) the client's "
                          "display's current frame as a PNG, scale x its size",
    "dump": "dump: the state (the --dump JSON; in --mode grid with \"remote_surface\")",
    "screenshot": "screenshot path=PATH: grab the window to a PNG (not with --no-gui)",
    "help": "help: the commands",
    "quit": "quit: end the program",
}


def _flag(request: dict, key: str) -> bool:
    value = request.get(key, False)
    if value in (True, 1, "1", "true", "yes"):
        return True
    if value in (False, 0, "0", "false", "no"):
        return False
    raise ScriptError(f"{key!r} must be true or false, got {value!r}")


def _int(request: dict, key: str, default=None) -> int:
    value = request.get(key, default)
    if value is None:
        raise ScriptError(f"missing {key!r}")
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, bool) or not isinstance(value, (int, str)) or isinstance(value, str) and not \
            value.strip().lstrip("+-").isdigit():
        raise ScriptError(f"{key!r} must be an integer, got {value!r}")
    return int(value)


def _now_ns() -> int:
    """A touch's time: CLOCK_MONOTONIC (the events' time_ns), on whole microseconds (TouchEvent's)."""
    return time.monotonic_ns() // 1000 * 1000


def _number(request: dict, key: str, default=None) -> float:
    value = request.get(key, default)
    if value is None:
        raise ScriptError(f"missing {key!r}")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ScriptError(f"{key!r} must be a number, got {value!r}") from None


class Controller:
    """The commands on an instrument; runs on the loop's thread (``loop``: loop.py). Touches go
    through its own TouchSource into ``instrument.touch``."""

    def __init__(self, instrument, loop, log: Callable[[str], None] | None = None,
                 screenshot: Callable[[str], None] | None = None, quit: Callable[[], None] | None = None):
        self.instrument = instrument
        self.loop = loop
        self.log = log
        self.screenshot = screenshot
        self.quit_hook = quit
        self.surface = None
        """The remote surface's host (grid_host.GridHost) in --mode grid; None: none (the
        commands for it refuse)."""
        self.render_display = None
        """``screenshot_display``: a function (path, scale) -> dict (path, frame, width, height)
        that saves the client's display (the window's SurfaceBridge.save_display); None without
        the GUI."""
        self.source = TouchSource()
        self.source.connect(instrument.touch)
        self._last: dict[int, tuple[float, float]] = {}

    def state(self) -> dict:
        """The --dump state; in --mode grid with the surface's (``remote_surface``: GridHost.dump,
        after the instrument's, which takes the native engine's samples first)."""
        state = ease_state.full_state(self.instrument)
        if self._remote() and self.surface is not None:
            state["remote_surface"] = self.surface.dump()
        return state

    # Positions

    def _remote(self) -> bool:
        """--mode grid: the touches are the remote surface's."""
        return bool(getattr(self.instrument, "remote_grid", False))

    def _host(self):
        if self.surface is None:
            raise ScriptError("no remote surface here (--mode grid without its host)")
        return self.surface

    @staticmethod
    def _cell(request: dict) -> tuple[int, int]:
        cell = request["cell"]
        if isinstance(cell, str):
            cell = cell.split(",")
        try:
            col, row = (int(v) for v in cell)
        except (TypeError, ValueError):
            raise ScriptError(f"cell must be [C, R], got {request['cell']!r}") from None
        return col, row

    def _where(self, request: dict, required: bool = True) -> Callable[[], tuple[float, float] | None]:
        """The position of a request as a function called when it runs: on the keygrid checked
        now (``position``); in --mode grid read then (the client's grid may change its size
        meanwhile, and --touch is checked before the surface's host is there)."""
        if not self._remote():
            pos = self.position(request, required)
            return lambda: pos
        from .grid_host import SurfaceError

        def surface(fn, *args):
            def resolve():
                try:
                    return fn(*args)
                except SurfaceError as ex:
                    raise ScriptError(str(ex)) from None
            return resolve
        if "cell" in request:
            col, row = self._cell(request)
            fx, fy = _number(request, "fx", 0.5), _number(request, "fy", 0.5)
            return lambda: surface(self._host().key_point, col, row, fx, fy)()
        if "px" in request or "py" in request:
            px, py = _number(request, "px"), _number(request, "py")
            return lambda: surface(self._host().view_point, px, py)()
        if "x" in request or "y" in request:
            pos = _number(request, "x"), _number(request, "y")
            return lambda: pos
        if required:
            raise ScriptError("a position: cell [X, Y] (the client's key), x and y (normalised to the grid's keys) "
                              "or px and py (the view's pixels)")
        return lambda: None

    def position(self, request: dict, required: bool = True) -> tuple[float, float] | None:
        """(x, y) normalised (y from the top) of x/y or cell=[C, R] with fx/fy (0..1, fy from the
        bottom). In --mode grid the touch point of the surface (the key area's): a cell is the
        client's key [X, Y] (from the top left, fx/fy from its left / top), x/y as they are,
        px/py a point of the view in its pixels."""
        if self._remote():
            return self._where(request, required)()
        if "cell" in request:
            col, row = self._cell(request)
            fx, fy = _number(request, "fx", 0.5), _number(request, "fy", 0.5)
            pads = self.instrument.pads
            if pads is not None:
                # Drums: the pad in column C, row R; the handpan: field C (0 the ding), R 0; the
                # hands: field C (row * 10 + hand * 5 + finger: left 0, right 1; thumb 0 .. little 4)
                s = self.instrument.settings
                index = row * s.drum_columns + col if s.surface == "drums" and col < s.drum_columns else \
                    col if row == 0 else -1
                if not 0 <= index < len(pads.pads):
                    raise ScriptError(f"no pad {col},{row}: {len(pads.pads)} pads")
                return pads.point(index, fx, fy)
            grid = self.instrument.grid
            if not (0 <= col < grid.columns and 0 <= row < grid.rows):
                raise ScriptError(f"no cell {col},{row}: columns 0..{grid.columns - 1}, rows 0..{grid.rows - 1}")
            return (col + fx) / grid.columns, 1 - (row + fy) / grid.rows
        if "x" in request or "y" in request:
            return _number(request, "x"), _number(request, "y")
        if required:
            raise ScriptError("a position: x and y, or cell [C, R]")
        return None

    def _id(self, request: dict, default=None) -> int:
        value = request.get("id", default)
        if value is None:
            raise ScriptError("missing 'id' (the touch id)")
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ScriptError(f"'id' must be an integer, got {value!r}") from None

    def _ms(self, request: dict, default: float) -> float:
        ms = _number(request, "ms", default)
        if ms < 0:
            raise ScriptError("'ms' must be >= 0")
        return ms / 1000.0

    # Commands

    def check(self, request: dict) -> None:
        self._prepare(request)

    def handle(self, request: dict, reply: Reply) -> None:
        """Run a request, ``reply`` gets the response (maybe later, e.g. after a glide)."""
        cmd = request.get("cmd") if isinstance(request, dict) else None
        base = {"cmd": cmd}
        if isinstance(request, dict) and "req" in request:
            base["req"] = request["req"]

        def answer(data: dict | None = None, error: str | None = None) -> None:
            response = dict(base)
            response["ok"] = error is None
            if error is not None:
                response["error"] = error
            response.update(data or {})
            reply(response)

        try:
            run = self._prepare(request)
        except (ScriptError, SettingsError) as ex:
            answer(error=str(ex))
            return
        if self.log:
            self.log("control: " + json.dumps(request, ensure_ascii=False))
        try:
            run(answer)
        except (ScriptError, SettingsError) as ex:
            answer(error=str(ex))

    def _later(self, seconds: float, fn: Callable[[], None]) -> None:
        if seconds > 0:
            self.loop.call_later(seconds, fn)
        else:
            fn()

    def _emit(self, kind: str, touch_id: int, pos: tuple[float, float]) -> int:
        """A touch event, stamped now; its time (ns)."""
        now = _now_ns()
        self.source.emit(TouchEvent(kind, touch_id, pos[0], pos[1], time=now // 1000))
        return now

    def _down(self, touch_id: int, pos: tuple[float, float]) -> int:
        self._last[touch_id] = pos
        return self._emit(DOWN, touch_id, pos)

    def _move(self, touch_id: int, pos: tuple[float, float]) -> int:
        self._last[touch_id] = pos
        return self._emit(MOVE, touch_id, pos)

    def _up(self, touch_id: int, pos: tuple[float, float] | None) -> int:
        pos = pos or self._last.get(touch_id, (0.0, 0.0))
        self._last.pop(touch_id, None)
        return self._emit(UP, touch_id, pos)

    def _hold(self, request: dict, press: Callable[[bool], int]) -> Callable[[Callable], None]:
        """A press: ``down`` true / false holds or lets go, else down, ``ms`` (200), up.
        ``press(down)`` does it and gives the time (ns)."""
        if "down" in request:
            if "ms" in request:
                raise ScriptError("either 'down' (hold / let go) or 'ms' (a tap)")
            down = _flag(request, "down")
            return lambda answer: answer({"time_ns": press(down), "down": down})
        seconds = self._ms(request, 200)

        def tap(answer):
            t = press(True)

            def up():
                try:
                    answer({"time_ns": t, "up_ns": press(False)})
                except ScriptError as ex:
                    answer(error=str(ex))
            self._later(seconds, up)
        return tap

    def _index(self, request: dict) -> int:
        index = _int(request, "index")
        if index < 0:
            raise ScriptError(f"'index' must be >= 0 (0-based), got {index}")
        return index

    def _part(self, cmd: str, request: dict) -> Callable[[Callable], None]:
        """button, ring_key, knob, ring (--mode grid): checked when it runs (GridHost.check_part)."""
        from .grid_host import SurfaceError
        if not self._remote():
            raise ScriptError(f"{cmd}: the remote surface's (--mode grid)")
        index = self._index(request)

        def guard(fn):
            def run(*args):
                try:
                    return fn(*args)
                except SurfaceError as ex:
                    raise ScriptError(f"{cmd}: {ex}") from None
            return run

        if cmd in ("button", "ring_key"):
            def press(down: bool) -> int:
                now = _now_ns()
                guard(self._host().press)(cmd, index, down, now)
                return now
            return self._hold(request, press)
        value = _int(request, "steps" if cmd == "knob" else "ticks")
        fine = _flag(request, "fine")

        def turn(answer):
            now = _now_ns()
            guard(self._host().turn)(cmd, index, value, fine, now)
            answer({"time_ns": now})
        return turn

    def _cell_command(self, request: dict) -> Callable[[Callable], None]:
        """cell x=X y=Y: the client's key, as a finger on it (--mode grid)."""
        if not self._remote():
            raise ScriptError("cell: the remote grid's key (--mode grid); on the keygrid: tap cell=C,R")
        x, y = _int(request, "x"), _int(request, "y")
        where = self._where({"cell": [x, y], "fx": request.get("fx", 0.5), "fy": request.get("fy", 0.5)})
        touch_id = self._id(request, CELL_TOUCH + (y & 0xFF) * 256 + (x & 0xFF))

        def press(down: bool) -> int:
            if down:
                return self._down(touch_id, where())
            return self._up(touch_id, None)
        return self._hold(request, press)

    def _screenshot_display(self, request: dict) -> Callable[[Callable], None]:
        path = request.get("path")
        if not path:
            raise ScriptError("missing 'path'")
        scale = _number(request, "scale", SCREENSHOT_SCALE)
        if not 0 < scale <= 16:
            raise ScriptError("'scale' must be > 0 and at most 16")
        if not self._remote():
            raise ScriptError("screenshot_display: the remote surface's display (--mode grid)")
        if self.render_display is None:
            raise ScriptError("screenshot_display: needs the window (Qt), not with --no-gui")
        from .grid_host import SurfaceError

        def shot(answer):
            try:
                answer(self.render_display(str(path), scale))
            except SurfaceError as ex:
                raise ScriptError(f"screenshot_display: {ex}") from None
        return shot

    def _calibrate(self, request) -> Callable[[Callable], None]:
        action = str(request.get("action", "start"))
        hand = str(request.get("hand", "auto"))
        wait = request.get("wait") in (True, 1, "1", "true", "yes")
        inst = self.instrument
        if action not in ("start", "cancel", "reset", "status"):
            raise ScriptError("calibrate: action start, cancel, reset or status")
        if action == "start":
            if inst.settings.surface != "hands":
                raise ScriptError("calibrate: on the hands surface (set surface=hands)")
            from .pads import CALIBRATION_HANDS
            if hand not in CALIBRATION_HANDS:
                raise ScriptError(f"calibrate: hand {', '.join(CALIBRATION_HANDS)}")

        def info():
            return {"calibration": inst.calibration_info(), "hands_calibration": inst.settings.hands_calibration}

        def run(answer):
            if action == "start":
                inst.start_calibration(hand)
            elif action == "cancel":
                inst.cancel_calibration()
            elif action == "reset":
                inst.reset_calibration()
            if not (wait and action == "start"):
                answer(info())
                return

            def check():
                if inst.calibrating:
                    self._later(0.05, check)
                else:
                    answer(info())
            check()
        return run

    def _prepare(self, request) -> Callable[[Callable], None]:
        if not isinstance(request, dict):
            raise ScriptError("a request is a JSON object with \"cmd\"")
        cmd = request.get("cmd")
        if cmd == "down":
            touch_id, where = self._id(request), self._where(request)
            return lambda answer: answer({"time_ns": self._down(touch_id, where())})
        if cmd == "move":
            touch_id, where = self._id(request), self._where(request)
            return lambda answer: answer({"time_ns": self._move(touch_id, where())})
        if cmd == "up":
            touch_id, where = self._id(request), self._where(request, required=False)
            return lambda answer: answer({"time_ns": self._up(touch_id, where())})
        if cmd == "glide":
            touch_id, where = self._id(request), self._where(request)
            seconds = self._ms(request, 300)
            steps = max(1, int(_number(request, "steps", 10)))

            def glide(answer):
                start = self._last.get(touch_id)
                if start is None:
                    answer(error=f"touch {touch_id} is not down")
                    return
                pos = where()
                first = []

                def step(i):
                    t = i / steps
                    first.append(self._move(touch_id, (start[0] + (pos[0] - start[0]) * t,
                                                       start[1] + (pos[1] - start[1]) * t)))
                    if i < steps:
                        self._later(seconds / steps, lambda: step(i + 1))
                    else:
                        answer({"time_ns": first[0]})
                self._later(seconds / steps, lambda: step(1))
            return glide
        if cmd == "tap":
            touch_id, where = self._id(request, 1), self._where(request)
            seconds = self._ms(request, 200)

            def tap(answer):
                t = self._down(touch_id, where())
                self._later(seconds, lambda: answer({"time_ns": t, "up_ns": self._up(touch_id, None)}))
            return tap
        if cmd == "cell":
            return self._cell_command(request)
        if cmd in ("button", "ring_key", "knob", "ring"):
            return self._part(cmd, request)
        if cmd == "screenshot_display":
            return self._screenshot_display(request)
        if cmd == "wait":
            seconds = self._ms(request, 0)
            return lambda answer: self._later(seconds, answer)
        if cmd == "release_all":
            def release(answer):
                for touch_id in list(self._last):
                    self._up(touch_id, None)
                self.instrument.release_all()
                if self._remote() and self.surface is not None:
                    self.surface.release_presses(_now_ns())
                answer()
            return release
        if cmd == "config":
            return lambda answer: (self.instrument.start(), answer())
        if cmd == "set":
            changes = {k: v for k, v in request.items() if k not in ("cmd", "req")}
            if not changes:
                raise ScriptError("set: at least one KEY=VALUE")
            self.instrument.settings.updated(**changes)  # check before running

            def apply(answer):
                self._last.clear()
                answer({"settings": self.instrument.apply_settings(**changes).as_dict()})
            return apply
        if cmd == "settings":
            return lambda answer: answer({"settings": self.instrument.settings.as_dict()})
        if cmd == "tunings":
            from . import tunings as tn

            def tunings(answer):
                s = self.instrument.settings
                answer({"tunings": [t.info() for t in tn.library(s)], "scales": tn.scale_names(s),
                        "tuning": self.instrument.tuning_info(), "user_dir": str(tn.user_dir())})
            return tunings
        if cmd == "tuning":
            keys = ("name", "cents", "period_cents", "scl", "root", "reference_hz", "use")
            unknown = set(request) - set(keys) - {"cmd", "req"}
            if unknown:
                raise ScriptError(f"tuning: unknown fields {', '.join(sorted(unknown))}; fields {', '.join(keys)}")
            args = {k: request[k] for k in keys if k in request}
            if "name" in args:
                args["name"] = str(args["name"])
            if isinstance(args.get("cents"), (int, float)):
                args["cents"] = [args["cents"]]

            def tuning(answer):
                try:
                    settings = self.instrument.set_tuning(**args)
                except SettingsError as ex:
                    answer(error=str(ex))
                    return
                answer({"settings": settings.as_dict(), "tuning": self.instrument.tuning_info()})
            return tuning
        if cmd == "calibrate":
            return self._calibrate(request)
        if cmd == "dump":
            return lambda answer: answer({"state": self.state()})
        if cmd == "screenshot":
            path = request.get("path")
            if not path:
                raise ScriptError("missing 'path'")
            if self.screenshot is None:
                raise ScriptError("no screenshot without the GUI (--no-gui)")
            return lambda answer: (self.screenshot(path), answer({"path": path}))
        if cmd == "help":
            return lambda answer: answer({"commands": COMMANDS})
        if cmd == "quit":
            def quit_it(answer):
                answer()
                if self.quit_hook:
                    self.loop.post(self.quit_hook)
            return quit_it
        raise ScriptError(f"unknown command {cmd!r}; commands: {', '.join(COMMANDS)}")


class ControlServer:
    """The Unix socket: one thread per connection reads the lines, the loop runs each request,
    the connection waits for its response before it reads the next line."""

    def __init__(self, path: str, loop, controller: Controller):
        self.path = path
        self.loop = loop
        self.controller = controller
        self._sock: socket.socket | None = None
        self._stopped = False

    def start(self) -> None:
        if os.path.exists(self.path):
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            probe.settimeout(0.5)
            try:
                probe.connect(self.path)
                raise OSError(f"{self.path} is in use by another program")
            except (ConnectionRefusedError, FileNotFoundError):
                os.unlink(self.path)
            finally:
                probe.close()
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(self.path)
        self._sock.listen(4)
        threading.Thread(target=self._accept, name="control-accept", daemon=True).start()

    def stop(self) -> None:
        self._stopped = True
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._sock.close()
            self._sock = None
            try:
                os.unlink(self.path)
            except OSError:
                pass

    def _accept(self) -> None:
        sock = self._sock
        while not self._stopped and sock is not None:
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), name="control-conn", daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        lock = threading.Lock()

        def send(response: dict) -> None:
            with lock:
                try:
                    conn.sendall((json.dumps(response, ensure_ascii=False) + "\n").encode())
                except OSError:
                    pass

        with conn, conn.makefile("r", encoding="utf-8") as lines:
            for line in lines:
                if not line.strip():
                    continue
                try:
                    request = json.loads(line)
                except ValueError as ex:
                    send({"ok": False, "error": f"not JSON: {ex}"})
                    continue
                done = threading.Event()

                def reply(response: dict, done=done) -> None:
                    send(response)
                    done.set()
                self.loop.post(lambda request=request, reply=reply: self.controller.handle(request, reply))
                while not done.wait(0.5):
                    if self._stopped:
                        return


class Session:
    """What a run does besides the window: the scripted touches (``args.touches``), the ``--dump``
    file (at the end and on SIGUSR1), the ``--control`` socket.

    SIGUSR1 always writes the state, to ``--dump`` or else to ``state.default_dump_path()``
    ($XDG_RUNTIME_DIR/ease-mpe-state.json): it never ends the program. With ``--control auto``
    (the default socket) a socket in use is logged and skipped (a second instance still runs);
    an explicit path in use ends the start."""

    def __init__(self, controller: Controller, args):
        self.controller = controller
        self.args = args
        self.server: ControlServer | None = None
        self.requests = [a.request() for a in getattr(args, "touches", None) or []]
        self.on_script_done: Callable[[], None] | None = None

    def check(self) -> None:
        """Raise ScriptError for an action which can't run (before anything runs)."""
        for request in self.requests:
            try:
                self.controller.check(request)
            except ScriptError as ex:
                raise ScriptError(f"--touch {request.get('cmd')}: {ex}") from None

    def start(self) -> None:
        loop = self.controller.loop
        signal.signal(signal.SIGUSR1, lambda *_: loop.post(self.signal_dump))
        control = getattr(self.args, "control", None)
        path = socket_path(control)
        if path:
            self.server = ControlServer(path, loop, self.controller)
            try:
                self.server.start()
            except OSError as ex:
                self.server = None
                if control != CONTROL_AUTO:
                    raise SystemExit(f"--control {control}: {ex}") from None
                if self.controller.log:
                    self.controller.log(f"control: no socket ({path}: {ex})")
            else:
                if self.controller.log:
                    self.controller.log(f"control: listening on {path}")
        if self.requests or self.on_script_done:
            loop.call_later(getattr(self.args, "touch_delay", 0.0), lambda: self._run(0))

    def _run(self, index: int) -> None:
        if index >= len(self.requests):
            if self.on_script_done:
                self.on_script_done()
            return
        log = self.controller.log

        def done(response: dict) -> None:
            if not response.get("ok") and log:
                log(f"touch failed: {response.get('error')}")
            self.controller.loop.call_later(getattr(self.args, "touch_gap", 0.05), lambda: self._run(index + 1))
        self.controller.handle(self.requests[index], done)

    def write_dump(self) -> None:
        path = getattr(self.args, "dump", None)
        if path:
            ease_state.write_dump(path, self.controller.state())

    def signal_dump(self) -> None:
        """SIGUSR1: the state to --dump, else to the default path (logged)."""
        path = getattr(self.args, "dump", None) or ease_state.default_dump_path()
        try:
            ease_state.write_dump(path, self.controller.state())
        except OSError as ex:
            if self.controller.log:
                self.controller.log(f"dump: can't write {path} ({ex})")
            return
        if self.controller.log:
            self.controller.log(f"dump: {path}")

    def finish(self) -> None:
        """At the end (before the notes are released): the dump file, the socket closed."""
        if self.server is not None:
            self.server.stop()
            self.server = None
        if getattr(self.args, "dump", None) and not getattr(self, "dump_written", False):
            self.write_dump()
            print(f"dump: {self.args.dump}")
