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


def make_request(command: str, fields: list[str]) -> dict:
    request: dict = {"cmd": command}
    for field in fields:
        key, sep, value = field.partition("=")
        if not sep or not key:
            raise ValueError(f"{field!r}: KEY=VALUE")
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
    p.add_argument("command", nargs="?", help="settings, dump, set, help, tap, ... (README \"Control socket\")")
    p.add_argument("fields", nargs="*", metavar="KEY=VALUE")
    args = p.parse_args(argv)
    path = args.socket or default_socket_path()
    try:
        if args.json is not None:
            request = json.loads(args.json)
        elif args.command:
            request = make_request(args.command, args.fields)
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
