# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The state dump (``--dump PATH``, the control socket's ``dump``): a header and the atomic write
of the JSON, one line per section item (a row of cells, a touch, a MIDI message) for reading and
diffs. Adapted from drivenbymoss-rust support/controller_simulator/sim_common/state.py."""

import datetime
import json
import os

DUMP_FORMAT = "ease-mpe-state"
DUMP_VERSION = 1


def runtime_dir() -> str:
    """$XDG_RUNTIME_DIR, else /run/user/UID if there is one, else the temporary directory (the
    default control socket and SIGUSR1's dump live there)."""
    path = os.environ.get("XDG_RUNTIME_DIR")
    if path and os.path.isdir(path):
        return path
    path = f"/run/user/{os.getuid()}"
    if os.path.isdir(path) and os.access(path, os.W_OK):
        return path
    import tempfile
    return tempfile.gettempdir()


def default_dump_path() -> str:
    """Where SIGUSR1 writes the state without --dump: $XDG_RUNTIME_DIR/ease-mpe-state.json."""
    return os.path.join(runtime_dir(), "ease-mpe-state.json")


def header() -> dict:
    return {"format": DUMP_FORMAT, "version": DUMP_VERSION,
            "time": datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")}


def full_state(instrument) -> dict:
    state = header()
    state.update(instrument.dump_state())
    return state


def write_dump(path: str, state: dict) -> None:
    """Write the state as JSON, replacing the file at once (a reader never sees half a file)."""
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(format_dump(state))
    os.replace(tmp, path)


def format_dump(state: dict) -> str:
    def compact(value) -> str:
        return json.dumps(value, ensure_ascii=False)

    def section(value) -> str:
        if isinstance(value, list) and value:
            return "[\n" + ",\n".join(f"  {compact(v)}" for v in value) + "\n ]"
        return compact(value)

    return "{\n" + ",\n".join(f" {compact(k)}: {section(v)}" for k, v in state.items()) + "\n}\n"
