# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""``ease-mpe-ctl`` (``python3 -m ease_mpe.ctl``): a command to a running ease-mpe over its
control socket (README "Control socket"; the app listens with ``--control auto``, which the session
keeper passes), e.g. over SSH:

    ease-mpe-ctl settings                 the current settings (JSON)
    ease-mpe-ctl dump                     the state: settings, zone, cells, touches, the last MIDI
    ease-mpe-ctl set z_curve=1.4 z_smooth=80
    ease-mpe-ctl tap cell=3,2             any command, its fields as KEY=VALUE
    ease-mpe-ctl --json '{"cmd": "help"}'

The remote surface's commands (--mode grid) take their main fields in order (``POSITIONAL``):

    ease-mpe-ctl cell 3 4 --ms 100        the client's key 3,4 tapped (held 100 ms)
    ease-mpe-ctl button 1 --ms 150        K2 (0-based: K1 is 0); --down / --up hold and let go
    ease-mpe-ctl knob 2 3 [--fine]        E3 by 3 detents
    ease-mpe-ctl ring 0 128               the first ring by 128 ticks
    ease-mpe-ctl ring_key 0 --down
    ease-mpe-ctl screenshot_display /tmp/norns.png --scale 4

Values are JSON where they parse as JSON (numbers, true / false, [1, 2]), else strings; "a,b"
with numbers is a list (cell=3,2). Exit status: 0 ok, 1 the command was refused, 2 no
connection.
"""

import argparse
import json
import socket
import sys

from .control import default_socket_path
from .state import format_dump


def parse_value(text: str):
    try:
        return json.loads(text)
    except ValueError:
        pass
    if "," in text:
        parts = text.split(",")
        try:
            return [json.loads(p) for p in parts]
        except ValueError:
            pass
    return text


POSITIONAL = {
    "cell": ("x", "y"),
    "button": ("index",),
    "ring_key": ("index",),
    "knob": ("index", "steps"),
    "ring": ("index", "ticks"),
    "screenshot_display": ("path",),
    "screenshot": ("path",),
}
"""The fields a command takes in order, without KEY= (``ease-mpe-ctl knob 2 3``)."""


def make_request(command: str, fields: list[str]) -> dict:
    request: dict = {"cmd": command}
    names = list(POSITIONAL.get(command, ()))
    for field in fields:
        key, sep, value = field.partition("=")
        if not sep or not key:
            if not names:
                expected = " ".join(POSITIONAL[command]) + " then " if command in POSITIONAL else ""
                raise ValueError(f"{field!r}: {expected}KEY=VALUE")
            request[names.pop(0)] = parse_value(field) if command not in ("screenshot", "screenshot_display") \
                else field
            continue
        request[key] = parse_value(value)
    return request


def send(path: str, request: dict, timeout: float = 10.0) -> dict:
    """One request, its response (OSError if the socket can't be reached)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(path)
        sock.sendall((json.dumps(request) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
    if not data.strip():
        raise OSError("no response")
    return json.loads(data)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="ease-mpe-ctl", description="Send a command to a running ease-mpe (its --control socket) and print "
        "the response: settings, dump, set KEY=VALUE ..., help, or any control command with KEY=VALUE fields.")
    p.add_argument("--socket", default=None, metavar="PATH",
                   help=f"the control socket (default {default_socket_path()}, --control auto)")
    p.add_argument("--json", default=None, metavar="REQUEST", help="send this JSON request as it is")
    p.add_argument("--ms", type=float, default=None, help="the hold of a tap (tap, cell, button, ring_key)")
    hold = p.add_mutually_exclusive_group()
    hold.add_argument("--down", action="store_true", help="cell, button, ring_key: hold it (down=true)")
    hold.add_argument("--up", action="store_true", help="cell, button, ring_key: let go of it (down=false)")
    p.add_argument("--fine", action="store_true", help="knob, ring: flagged fine")
    p.add_argument("--scale", type=float, default=None, help="screenshot_display: the size, times the display's")
    p.add_argument("command", nargs="?", help="settings, dump, set, help, tap, cell, button, knob, ring, ring_key, "
                   "... (README \"Control socket\")")
    p.add_argument("fields", nargs="*", metavar="KEY=VALUE",
                   help="the fields; cell X Y, button N, ring_key N, knob N STEPS, ring N TICKS, "
                        "screenshot_display PATH take theirs in order")
    args = p.parse_args(argv)
    path = args.socket or default_socket_path()
    try:
        if args.json is not None:
            request = json.loads(args.json)
        elif args.command:
            request = make_request(args.command, args.fields)
            for key, value in (("ms", args.ms), ("scale", args.scale)):
                if value is not None:
                    request[key] = int(value) if value.is_integer() else value
            if args.down or args.up:
                request["down"] = args.down
            if args.fine:
                request["fine"] = True
        else:
            p.error("a command (settings, dump, set KEY=VALUE, help) or --json")
    except ValueError as ex:
        p.error(str(ex))
    try:
        response = send(path, request)
    except (OSError, ValueError) as ex:
        print(f"ease-mpe-ctl: {path}: {ex} (is ease-mpe running with --control auto?)", file=sys.stderr)
        return 2
    if not response.get("ok"):
        print(f"ease-mpe-ctl: {response.get('error', response)}", file=sys.stderr)
        return 1
    if "state" in response:
        sys.stdout.write(format_dump(response["state"]))
    elif "settings" in response:
        print(json.dumps(response["settings"], indent=1, sort_keys=True, ensure_ascii=False))
    else:
        body = {k: v for k, v in response.items() if k not in ("ok", "cmd")}
        if body:
            print(json.dumps(body, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
