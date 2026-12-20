# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""ease-mpe-session (session.py): finding the session's sockets, the choice of the way, the
wrapper (pid file, environment, log), a start through niri's spawn (a fake niri) and setsid."""

import os
import subprocess
import tempfile
import time
import unittest

from ease_mpe import session
from tests.test_screenfit import FakeNiri


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_find_sockets(self):
        self.assertIsNone(session.find_niri(self.dir))
        self.assertIsNone(session.find_wayland(self.dir, {}))
        for name in ("wayland-1", "wayland-1.lock", "wayland-0", "wayland-0.lock"):
            open(os.path.join(self.dir, name), "w").close()
        self.assertEqual(session.find_wayland(self.dir, {}), "wayland-0")
        self.assertEqual(session.find_wayland(self.dir, {"WAYLAND_DISPLAY": "wayland-1"}), "wayland-1")
        self.assertEqual(session.find_wayland(self.dir, {"WAYLAND_DISPLAY": "wayland-9"}), "wayland-0")
        # niri's socket names its display and pid; a dead niri's socket is left out
        open(os.path.join(self.dir, "niri.wayland-1.999999999.sock"), "w").close()
        self.assertIsNone(session.find_niri(self.dir))
        live = os.path.join(self.dir, f"niri.wayland-1.{os.getpid()}.sock")
        open(live, "w").close()
        self.assertEqual(session.find_niri(self.dir), (live, "wayland-1", os.getpid()))
        self.assertEqual(session.runtime_dir(env={"XDG_RUNTIME_DIR": self.dir}), self.dir)
        self.assertEqual(session.runtime_dir(uid=1234, env={}), "/run/user/1234")

    def test_choose(self):
        def cap(device, rt, available=True):
            return {"available": available, "device": device, "rtprio": rt, "pid": 1, "groups": set(), "why": "-"}
        # Nura's kiosk session: niri has RT but not the input group, the SSH shell the group
        caps = {"niri": cap(False, 95), "systemd": cap(False, 95), "setsid": cap(True, 0)}
        self.assertEqual(session.choose(caps), "setsid")
        caps["systemd"] = cap(True, 95)
        self.assertEqual(session.choose(caps), "systemd")
        caps["niri"] = cap(True, 95)
        self.assertEqual(session.choose(caps), "niri")
        caps["niri"] = cap(False, 95)
        self.assertEqual(session.choose(caps, need_device=False), "niri")  # without evdev: the session's
        caps = {"niri": cap(False, 95), "systemd": cap(False, 0, False), "setsid": cap(False, 0)}
        self.assertEqual(session.choose(caps), "niri")
        self.assertTrue(any("NO evdev" in line for line in session.describe(caps)))

    def test_wrapper(self):
        pid_file = os.path.join(self.dir, "pid")
        log = os.path.join(self.dir, "log")
        cmd = session.wrapper(["sh", "-c", 'echo "$QT_QPA_PLATFORM $WAYLAND_DISPLAY $$"'],
                              {"QT_QPA_PLATFORM": "wayland", "WAYLAND_DISPLAY": "wayland-1"}, log, pid_file)
        subprocess.run(cmd, check=True)
        with open(log) as f, open(pid_file) as g:
            words = f.read().split()
            self.assertEqual(words[:2], ["wayland", "wayland-1"])
            self.assertEqual(words[2], g.read().strip())  # exec keeps the pid

    def test_start_setsid_and_stop(self):
        pid_file = os.path.join(self.dir, "pid")
        log = os.path.join(self.dir, "log")
        out = []
        session.start("setsid", ["sh", "-c", "echo started; exec sleep 30"], {"QT_QPA_PLATFORM": "wayland"}, log,
                      pid_file, None, 95, out=out.append)
        for _ in range(50):
            if session.read_pid(pid_file):
                break
            time.sleep(0.05)
        pid = session.read_pid(pid_file)
        self.assertIsNotNone(pid)
        self.assertNotEqual(os.getsid(pid), os.getsid(0))  # its own session: not ended with this shell
        self.assertTrue(session.stop(pid_file, out=out.append))
        self.assertIsNone(session.read_pid(pid_file))
        self.assertFalse(session.stop(pid_file, out=out.append))

    def test_start_niri(self):
        niri = FakeNiri(os.path.join(self.dir, "niri.sock"))
        try:
            session.start("niri", ["ease-mpe", "--fullscreen"], {"QT_QPA_PLATFORM": "wayland"}, "/tmp/x.log",
                          "/tmp/x.pid", niri.path, 95, out=lambda line: None)
            command = niri.requests[-1]["Action"]["Spawn"]["command"]
            self.assertEqual(command[:2], ["sh", "-c"])
            self.assertEqual(command[-3:], ["QT_QPA_PLATFORM=wayland", "ease-mpe", "--fullscreen"])
        finally:
            niri.close()

    def test_dry_run_systemd(self):
        out = []
        session.start("systemd", ["ease-mpe"], {}, "/tmp/x.log", "/tmp/x.pid", None, 95, dry_run=True,
                      out=out.append)
        self.assertTrue(out[0].startswith("systemd-run --user --quiet --collect --unit=ease-mpe-session -p "
                                          "LimitRTPRIO=95 sh -c"))

    def test_status_runs(self):
        result = subprocess.run([__import__("sys").executable, "-m", "ease_mpe.session", "--status",
                                 "--runtime-dir", self.dir], capture_output=True, text=True, timeout=30,
                                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("setsid", result.stdout)
        self.assertIn("auto:", result.stdout)


if __name__ == "__main__":
    unittest.main()
