# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""``ease-mpe-session``: start ease-mpe in a running graphical session from another shell (an
SSH login, a script), detached from it, with the session's Wayland and niri environment, and log
to a file (doc/NATIVE.md "Starting it from SSH").

Ways to start it (``--via``):

- ``niri``: niri's IPC action ``Spawn``: the program becomes a child of the compositor, with its
  environment, groups and resource limits (on Nura's kiosk session: LimitRTPRIO=95);
- ``systemd``: ``systemd-run --user`` (a transient unit of the user's service manager, with
  ``LimitRTPRIO``), the environment passed with ``--setenv``;
- ``setsid``: a new session of this shell's process: its groups and limits (an SSH login gets no
  realtime priority on Nura: JACK and the engine run without SCHED_FIFO).

The native engine needs read access to the touchscreen (``/dev/input/event*``, usually the group
``input``) and, for SCHED_FIFO, an RLIMIT_RTPRIO above 0. Groups are fixed when a session or
service manager starts: a user added to ``input`` later has it only in new logins. ``--status``
shows what each way would get; ``auto`` picks the first that has the device access and realtime
(niri, systemd, setsid), else the first with the device access, else niri.

A pid file (``$XDG_RUNTIME_DIR/ease-mpe-session.pid``) keeps the instance for ``--stop`` and
``--replace``.
"""

import argparse
import glob
import grp
import os
import re
import resource
import shlex
import shutil
import signal
import subprocess
import sys
import time

from .screenfit import NiriError, NiriIpc

UNIT = "ease-mpe-session"
PID_FILE = "ease-mpe-session.pid"
WAYS = ("niri", "systemd", "setsid")
DEFAULT_RTPRIO = 95


# ---- The session's environment -------------------------------------------------------------

def runtime_dir(uid: int | None = None, env=None) -> str:
    """XDG_RUNTIME_DIR if set and present, else /run/user/UID."""
    env = os.environ if env is None else env
    path = env.get("XDG_RUNTIME_DIR")
    if path and os.path.isdir(path):
        return path
    return f"/run/user/{os.getuid() if uid is None else uid}"


def _alive(pid: int) -> bool:
    return os.path.exists(f"/proc/{pid}")


def find_niri(rundir: str) -> tuple[str, str, int] | None:
    """niri's IPC socket of a running niri in the runtime dir: (socket, wayland display, pid);
    the newest if there are several."""
    found = []
    for path in glob.glob(os.path.join(rundir, "niri.*.sock")):
        m = re.match(r"niri\.(.+)\.(\d+)\.sock$", os.path.basename(path))
        if m and _alive(int(m.group(2))):
            found.append((os.path.getmtime(path), path, m.group(1), int(m.group(2))))
    if not found:
        return None
    _, path, display, pid = max(found)
    return path, display, pid


def find_wayland(rundir: str, env=None) -> str | None:
    """The Wayland display: WAYLAND_DISPLAY if its socket is there, else the first wayland-N."""
    env = os.environ if env is None else env
    name = env.get("WAYLAND_DISPLAY")
    if name and os.path.exists(os.path.join(rundir, name)):
        return name
    names = sorted(os.path.basename(p) for p in glob.glob(os.path.join(rundir, "wayland-*"))
                   if not p.endswith(".lock"))
    return names[0] if names else None


def session_env(rundir: str, display: str | None, niri_sock: str | None) -> dict[str, str]:
    env = {"XDG_RUNTIME_DIR": rundir, "QT_QPA_PLATFORM": "wayland"}
    if display:
        env["WAYLAND_DISPLAY"] = display
    if niri_sock:
        env["NIRI_SOCKET"] = niri_sock
    return env


# ---- What a way would get -----------------------------------------------------------------

def proc_groups(pid: int) -> set[int]:
    with open(f"/proc/{pid}/status") as f:
        for line in f:
            if line.startswith("Groups:"):
                return {int(g) for g in line.split()[1:]}
    return set()


def proc_rtprio(pid: int) -> int:
    """The soft RLIMIT_RTPRIO of a process."""
    with open(f"/proc/{pid}/limits") as f:
        for line in f:
            if line.startswith("Max realtime priority"):
                value = line.split()[3]
                return 0 if value == "unlimited" else int(value) if value.isdigit() else 0
    return 0


def user_manager_pid() -> int | None:
    """Our ``systemd --user``."""
    uid = os.getuid()
    for path in glob.glob("/proc/[0-9]*"):
        try:
            if os.stat(path).st_uid != uid:
                continue
            with open(os.path.join(path, "cmdline"), "rb") as f:
                args = f.read().split(b"\0")
        except OSError:
            continue
        if args and os.path.basename(args[0]) == b"systemd" and b"--user" in args:
            return int(os.path.basename(path))
    return None


def systemd_default_rtprio() -> int | None:
    try:
        out = subprocess.run(["systemctl", "--user", "show", "-p", "DefaultLimitRTPRIO", "--value"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return int(out) if out.isdigit() else None


def input_gids() -> set[int]:
    """The groups of the touch devices (the evdev nodes)."""
    gids = set()
    for path in glob.glob("/dev/input/event*"):
        try:
            gids.add(os.stat(path).st_gid)
        except OSError:
            pass
    return gids


def group_names(gids) -> str:
    names = []
    for g in sorted(gids):
        try:
            names.append(grp.getgrgid(g).gr_name)
        except KeyError:
            names.append(str(g))
    return ", ".join(names)


def capabilities(rundir: str) -> dict[str, dict]:
    """Per way: available, groups, rtprio, device (the evdev nodes' group among the groups)."""
    devs = input_gids()
    result: dict[str, dict] = {}
    niri = find_niri(rundir)
    if niri:
        try:
            groups, rt = proc_groups(niri[2]), proc_rtprio(niri[2])
            result["niri"] = {"available": True, "pid": niri[2], "groups": groups, "rtprio": rt}
        except OSError:
            result["niri"] = {"available": False, "why": "niri's /proc entry not readable"}
    else:
        result["niri"] = {"available": False, "why": f"no niri socket in {rundir}"}
    manager = user_manager_pid() if shutil.which("systemd-run") else None
    if manager:
        rt = min(systemd_default_rtprio() or DEFAULT_RTPRIO, proc_rtprio(manager) or DEFAULT_RTPRIO)
        try:
            result["systemd"] = {"available": True, "pid": manager, "groups": proc_groups(manager), "rtprio": rt}
        except OSError:
            result["systemd"] = {"available": False, "why": "the user manager's /proc entry not readable"}
    else:
        result["systemd"] = {"available": False, "why": "no systemd --user (or no systemd-run)"}
    soft, _ = resource.getrlimit(resource.RLIMIT_RTPRIO)
    result["setsid"] = {"available": True, "pid": os.getpid(), "groups": set(os.getgroups()) | {os.getgid()},
                        "rtprio": soft if soft != resource.RLIM_INFINITY else 99}
    for cap in result.values():
        if cap["available"]:
            cap["device"] = not devs or bool(devs & cap["groups"]) or os.getuid() == 0
    return result


def choose(caps: dict[str, dict], need_device: bool = True) -> str:
    """niri first (the session's limits and environment), then systemd, then setsid: the first
    with the device access (if needed) and realtime, else the first with the device access."""
    usable = [w for w in WAYS if caps[w]["available"]]
    for w in usable:
        if (caps[w]["device"] or not need_device) and caps[w]["rtprio"] > 0:
            return w
    for w in usable:
        if caps[w]["device"] or not need_device:
            return w
    return usable[0]


def describe(caps: dict[str, dict]) -> list[str]:
    lines = []
    for way in WAYS:
        cap = caps[way]
        if not cap["available"]:
            lines.append(f"{way:8s} not available: {cap['why']}")
            continue
        device = "evdev ok" if cap["device"] else f"NO evdev access (needs group {group_names(input_gids())})"
        rt = f"RTPRIO {cap['rtprio']}" if cap["rtprio"] > 0 else "no realtime (RTPRIO 0)"
        lines.append(f"{way:8s} pid {cap['pid']}: {device}, {rt}")
    return lines


# ---- Starting and stopping ----------------------------------------------------------------

def default_command() -> list[str]:
    """ease-mpe if installed, else this package's (a PYTHONPATH=... first: the wrapper's env sets it)."""
    exe = shutil.which("ease-mpe")
    if exe:
        return [exe]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [f"PYTHONPATH={root}", sys.executable, "-m", "ease_mpe"]


def wrapper(command: list[str], env: dict[str, str], log: str, pid_file: str) -> list[str]:
    """sh: write its pid (the exec'd program keeps it), then the program with the environment,
    its output appended to the log."""
    script = 'echo $$ > "$1"; log="$2"; shift 2; exec env "$@" >> "$log" 2>&1 < /dev/null'
    return ["sh", "-c", script, "sh", pid_file, log, *[f"{k}={v}" for k, v in sorted(env.items())], *command]


def read_pid(pid_file: str) -> int | None:
    try:
        with open(pid_file) as f:
            pid = int(f.read().strip())
    except (OSError, ValueError):
        return None
    return pid if _alive(pid) else None


def stop(pid_file: str, timeout: float = 5.0, out=print) -> bool:
    pid = read_pid(pid_file)
    if pid is None:
        out("ease-mpe-session: no instance running")
        return False
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    if _alive(pid):
        os.kill(pid, signal.SIGKILL)
    out(f"ease-mpe-session: stopped {pid}")
    try:
        os.unlink(pid_file)
    except OSError:
        pass
    return True


def start(way: str, command: list[str], env: dict[str, str], log: str, pid_file: str, niri_sock: str | None,
          rtprio: int, dry_run: bool = False, out=print) -> int:
    wrapped = wrapper(command, env, log, pid_file)
    if way == "niri":
        out(f"niri spawn: {shlex.join(wrapped)}")
        if not dry_run:
            NiriIpc(niri_sock, timeout=3.0).spawn(wrapped)
        return 0
    if way == "systemd":
        run = ["systemd-run", "--user", "--quiet", "--collect", f"--unit={UNIT}", "-p", f"LimitRTPRIO={rtprio}",
               *wrapped]
        out(shlex.join(run))
        if not dry_run:
            return subprocess.run(run).returncode
        return 0
    out(f"setsid: {shlex.join(wrapped)}")
    if not dry_run:
        full = dict(os.environ, **env)
        # A new session, and in the background of a shell that ends at once (nothing to wait for)
        subprocess.run(["sh", "-c", '"$@" &', "sh", *wrapped], env=full, start_new_session=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        prog="ease-mpe-session",
        description="Start ease-mpe in the running graphical session (Wayland, niri), detached from this shell, "
                    "logging to a file. Arguments after -- go to ease-mpe (with --control auto unless they name "
                    "a --control).",
        epilog="Example: ease-mpe-session --jack-connect AMYX_Modal_Synth-01:midi_in -- --native-device auto "
               "--rotation 90 --fullscreen")
    p.add_argument("--via", default="auto", choices=("auto",) + WAYS,
                   help="how to start it (see --status): niri's spawn, a systemd --user unit, or setsid")
    p.add_argument("--runtime-dir", default=None, help="the session's XDG_RUNTIME_DIR (default: found)")
    p.add_argument("--log", default=None, help="the log file (default $XDG_STATE_HOME/ease-mpe/session.log)")
    p.add_argument("--command", default=None, help="the program (default: ease-mpe, else python3 -m ease_mpe)")
    p.add_argument("--jack-connect", action="append", default=[], metavar="PORT",
                   help="MIDI on the JACK port, connected to PORT (adds --jack --jack-connect PORT)")
    p.add_argument("--rtprio", type=int, default=DEFAULT_RTPRIO, help="systemd: the unit's LimitRTPRIO")
    p.add_argument("--replace", action="store_true", help="stop the instance this started before")
    p.add_argument("--stop", action="store_true", help="stop the instance this started, and nothing else")
    p.add_argument("--status", action="store_true", help="show the session and what each way would get")
    p.add_argument("--dry-run", action="store_true", help="show the command, start nothing")
    p.add_argument("args", nargs=argparse.REMAINDER, help="-- ease-mpe's arguments")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    rundir = args.runtime_dir or runtime_dir()
    pid_file = os.path.join(rundir, PID_FILE)
    if args.stop:
        return 0 if stop(pid_file) else 1
    extra = list(args.args)
    if extra[:1] == ["--"]:
        extra = extra[1:]
    if args.jack_connect:
        extra = ["--jack", *[a for port in args.jack_connect for a in ("--jack-connect", port)], *extra]
    if not any(a == "--control" or a.startswith("--control=") for a in extra):
        extra += ["--control", "auto"]  # the state over SSH: ease-mpe-ctl (README "Control socket")
    niri = find_niri(rundir)
    display = find_wayland(rundir) if niri is None else niri[1]
    env = session_env(rundir, display, niri[0] if niri else None)
    caps = capabilities(rundir)
    need_device = "--native-device" in extra
    way = choose(caps, need_device) if args.via == "auto" else args.via
    if args.status:
        print(f"runtime dir {rundir}, wayland {display or 'none'}, niri {niri[0] if niri else 'none'}")
        print("\n".join(describe(caps)))
        print(f"auto: {choose(caps)} (with --native-device), {choose(caps, False)} (without)")
        running = read_pid(pid_file)
        print(f"running: {running}" if running else "running: none")
        return 0
    if not caps[way]["available"]:
        print(f"ease-mpe-session: {way}: {caps[way]['why']}", file=sys.stderr)
        return 2
    if display is None:
        print(f"ease-mpe-session: no Wayland display in {rundir}", file=sys.stderr)
        return 2
    for line in describe({w: caps[w] for w in caps}):
        if line.startswith(way + " "):
            print(f"via {line}")
    if caps[way]["rtprio"] <= 0:
        print("ease-mpe-session: warning: no realtime priority there: JACK's callback and the engine run "
              "without SCHED_FIFO (xruns likely)", file=sys.stderr)
    if need_device and not caps[way]["device"]:
        print("ease-mpe-session: warning: no access to /dev/input there (the group is set at login: a new "
              "session, or the touchscreen by Qt)", file=sys.stderr)
    if read_pid(pid_file) is not None:
        if not args.replace:
            print(f"ease-mpe-session: already running ({read_pid(pid_file)}); --replace or --stop", file=sys.stderr)
            return 1
        if not args.dry_run:
            stop(pid_file)
    log = args.log or os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
                                   "ease-mpe", "session.log")
    os.makedirs(os.path.dirname(os.path.abspath(log)), exist_ok=True)
    command = shlex.split(args.command) if args.command else default_command()
    try:
        code = start(way, command + extra, env, log, pid_file, niri[0] if niri else None, args.rtprio, args.dry_run)
    except NiriError as ex:
        print(f"ease-mpe-session: {ex}", file=sys.stderr)
        return 1
    if code == 0 and not args.dry_run:
        for _ in range(30):
            if read_pid(pid_file):
                break
            time.sleep(0.1)
        print(f"started: pid {read_pid(pid_file) or '?'}, log {log}")
    return code


if __name__ == "__main__":
    sys.exit(main())
