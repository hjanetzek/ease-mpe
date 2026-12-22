# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The standalone app's saved settings (app_settings.py, main.load_settings), SIGUSR1 without
--dump, the default control socket and ease-mpe-ctl."""

import contextlib
import io
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from ease_mpe import app_settings, ctl, main as app
from ease_mpe.instrument import Instrument
from ease_mpe.output import NullOut
from ease_mpe.settings import Settings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DUET_MAP = "area:z:50-90:curve=1.4:out=0-127:smooth=80"


class FakeLoop:
    """post runs at once; call_later collects (run_timers runs the due ones)."""

    def __init__(self):
        self.timers = []

    def post(self, fn):
        fn()

    def call_later(self, seconds, fn):
        self.timers.append(fn)

    def run_timers(self):
        timers, self.timers = self.timers, []
        for fn in timers:
            fn()


class FileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "sub", "settings.json")
        self.warnings = []

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_path(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x/config"}):
            self.assertEqual(app_settings.default_path(), "/x/config/ease-mpe/settings.json")
        env = {k: v for k, v in os.environ.items() if k != "XDG_CONFIG_HOME"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(app_settings.default_path(),
                             os.path.join(os.path.expanduser("~"), ".config", "ease-mpe", "settings.json"))

    def test_save_load(self):
        self.assertIsNone(app_settings.load(self.path, self.warnings.append))  # no file: no warning
        inst = Instrument(NullOut(), Settings().updated(scale="minor", z_source="area", z_curve=1.4))
        app_settings.save(self.path, inst.to_dict())
        loaded = app_settings.load(self.path, self.warnings.append)
        self.assertEqual(loaded, inst.settings)
        self.assertEqual(self.warnings, [])
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["settings.json"])  # no temporary file left

    def test_atomic_write(self):
        app_settings.save(self.path, Settings().updated(scale="minor").state())
        with open(self.path) as f:
            before = f.read()
        with mock.patch("json.dump", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                app_settings.save(self.path, Settings().updated(scale="dorian").state())
        with open(self.path) as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["settings.json"])

    def test_corrupted_falls_back_with_a_warning(self):
        os.makedirs(os.path.dirname(self.path))
        for content in ("{not json", json.dumps({"format": "other"}),
                        json.dumps(Settings().state() | {"settings": {"z_curve": 99}})):
            with open(self.path, "w") as f:
                f.write(content)
            self.warnings.clear()
            self.assertIsNone(app_settings.load(self.path, self.warnings.append))
            self.assertEqual(len(self.warnings), 1)
            self.assertIn("starting from the defaults", self.warnings[0])

    def test_autosave_debounced(self):
        inst = Instrument(NullOut())
        loop = FakeLoop()
        saver = app_settings.AutoSave(inst, loop, self.path)
        self.assertEqual(loop.timers, [])  # nothing changed: nothing written
        inst.apply_settings(scale="minor")
        inst.apply_settings(z_source="area", z_curve=1.4)
        self.assertEqual(len(loop.timers), 2)
        loop.run_timers()  # the first is stale: one write
        self.assertEqual(saver.saves, 1)
        self.assertEqual(app_settings.load(self.path, self.warnings.append), inst.settings)
        inst.apply_settings(z_curve=1.5)
        saver.close()  # a pending change is written at the end
        self.assertEqual(saver.saves, 2)
        self.assertEqual(app_settings.load(self.path, self.warnings.append).z_curve, 1.5)
        loop.run_timers()  # the change's timer: written already
        self.assertEqual(saver.saves, 2)
        inst.apply_settings(z_curve=1.6)  # closed: no longer listening
        self.assertEqual(loop.timers, [])


class CommandLineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "settings.json")
        app_settings.save(self.path, Settings().updated(scale="minor", columns=10, show_outside=False,
                                                        z_source="area", z_in_min=50, z_in_max=90,
                                                        z_curve=1.4, master=15).state())

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, *argv):
        args = app.parse_args(["--settings", self.path, *argv])
        return app.load_settings(args)

    def test_explicit_options(self):
        self.assertEqual(app.explicit_options([]), set())
        self.assertEqual(app.explicit_options(["--columns", "8", "--hide-outside", "--map", DUET_MAP]),
                         {"columns", "hide_outside", "map"})

    def test_saved_with_the_options_on_top(self):
        s = self.load()
        self.assertEqual((s.scale, s.columns, s.show_outside, s.z_source, s.z_curve, s.master),
                         ("minor", 10, False, "area", 1.4, 15))
        s = self.load("--columns", "8", "--scale", "dorian", "--zone", "lower")
        self.assertEqual((s.scale, s.columns, s.show_outside, s.z_curve, s.master), ("dorian", 8, False, 1.4, 0))
        s = self.load("--map", "pressure:z:10-60")
        self.assertEqual((s.z_source, s.z_in_min, s.z_in_max, s.z_curve), ("pressure", 10, 60, 1.4))
        s = self.load("--map", DUET_MAP.replace("1.4", "2"))
        self.assertEqual((s.z_source, s.z_curve, s.z_smooth), ("area", 2.0, 80.0))

    def test_touch_rings(self):
        """The rings' options: saved, --no-touch-rings / --touch-rings on top; an older state (4)
        gets them on."""
        s = self.load()
        self.assertEqual((s.touch_rings, s.touch_ring_labels), (True, True))
        s = self.load("--no-touch-rings", "--no-touch-ring-labels")
        self.assertEqual((s.touch_rings, s.touch_ring_labels, s.columns), (False, False, 10))
        app_settings.save(self.path, s.updated(columns=10).state())
        self.assertEqual(self.load().touch_rings, False)
        self.assertEqual(self.load("--touch-rings").touch_rings, True)
        old = Settings().state()
        old["version"] = 4
        del old["settings"]["touch_rings"]
        self.assertTrue(Settings.from_state(old).touch_rings)

    def test_reset_and_no_file(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            s = self.load("--reset-settings", "--columns", "9")
        self.assertEqual((s.scale, s.columns, s.master), ("major", 9, 0))
        self.assertFalse(os.path.exists(self.path))
        self.assertIn("deleted", err.getvalue())
        self.assertEqual(self.load(), Settings())

    def test_corrupted_file(self):
        with open(self.path, "w") as f:
            f.write("{")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            s = self.load("--columns", "9")
        self.assertEqual(s, Settings().updated(columns=9))
        self.assertIn("starting from the defaults", err.getvalue())


def run_app(env, *argv, timeout=30, **kw):
    return subprocess.Popen([sys.executable, "-m", "ease_mpe", "--no-gui", "--no-alsa", *argv], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kw)


def wait_for(predicate, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class RunTest(unittest.TestCase):
    """The app as a subprocess with its own config and runtime directories."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = os.path.join(self.tmp.name, "config")
        self.runtime = os.path.join(self.tmp.name, "run")
        os.makedirs(self.runtime, mode=0o700)
        self.env = dict(os.environ, XDG_CONFIG_HOME=self.config, XDG_RUNTIME_DIR=self.runtime,
                        QT_QPA_PLATFORM="offscreen")
        self.file = os.path.join(self.config, "ease-mpe", "settings.json")
        self.socket = os.path.join(self.runtime, "ease-mpe.sock")

    def tearDown(self):
        self.tmp.cleanup()

    def ctl(self, *argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ctl.main(["--socket", self.socket, *argv])
        return code, out.getvalue(), err.getvalue()

    def test_options_not_saved_until_changed(self):
        result = subprocess.run([sys.executable, "-m", "ease_mpe", "--no-gui", "--no-alsa", "--columns", "9",
                                 "--quit-after", "0.3"], cwd=ROOT, env=self.env, capture_output=True, text=True,
                                timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(os.path.exists(self.file))

    def test_control_auto_ctl_and_saving(self):
        proc = run_app(self.env, "--control", "auto", "--columns", "9", "--quit-after", "20")
        try:
            self.assertTrue(wait_for(lambda: os.path.exists(self.socket)), "no socket")
            code, out, _ = self.ctl("settings")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["columns"], 9)
            code, out, _ = self.ctl("set", "z_source=area", "z_in_min=50", "z_in_max=90", "z_curve=1.4")
            self.assertEqual(code, 0)
            self.assertTrue(wait_for(lambda: os.path.exists(self.file)), "not saved")
            code, out, _ = self.ctl("dump")
            self.assertEqual(code, 0)
            state = json.loads(out)
            self.assertEqual(state["format"], "ease-mpe-state")
            self.assertEqual(state["settings"]["z_curve"], 1.4)
            code, _, err = self.ctl("set", "z_curve=99")
            self.assertEqual(code, 1)
            self.assertIn("z_curve", err)
            code, _, _ = self.ctl("--json", '{"cmd": "help"}')
            self.assertEqual(code, 0)
            self.assertEqual(self.ctl("quit")[0], 0)
            self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            proc.stderr.close()
        saved = app_settings.load(self.file, print)
        self.assertEqual((saved.columns, saved.z_source, saved.z_curve), (9, "area", 1.4))
        self.assertFalse(os.path.exists(self.socket))
        # The next start: the saved settings, an option on top
        proc = run_app(self.env, "--control", "auto", "--map", DUET_MAP.replace("1.4", "2"), "--quit-after", "20")
        try:
            self.assertTrue(wait_for(lambda: os.path.exists(self.socket)), "no socket")
            settings = json.loads(self.ctl("settings")[1])
            self.assertEqual((settings["columns"], settings["z_curve"], settings["z_smooth"]), (9, 2.0, 80.0))
            self.ctl("quit")
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            proc.stderr.close()
        self.assertEqual(app_settings.load(self.file, print).z_curve, 1.4)  # the option wasn't saved

    def test_no_save(self):
        proc = run_app(self.env, "--control", "auto", "--no-save", "--quit-after", "20")
        try:
            self.assertTrue(wait_for(lambda: os.path.exists(self.socket)), "no socket")
            self.assertEqual(self.ctl("set", "scale=minor")[0], 0)
            time.sleep(0.8)
            self.ctl("quit")
            self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            proc.stderr.close()
        self.assertFalse(os.path.exists(self.file))

    def test_ctl_without_app(self):
        code, _, err = self.ctl("settings")
        self.assertEqual(code, 2)
        self.assertIn("--control auto", err)
        self.assertEqual(ctl.make_request("tap", ["cell=3,2", "ms=100", "x=a"]),
                         {"cmd": "tap", "cell": [3, 2], "ms": 100, "x": "a"})

    def test_sigusr1_without_dump(self):
        """SIGUSR1 without --dump writes $XDG_RUNTIME_DIR/ease-mpe-state.json; the app runs on."""
        for gui in (False, True):
            with self.subTest(gui=gui):
                if gui and importlib.util.find_spec("PySide6") is None:
                    self.skipTest("PySide6 missing")
                dump = os.path.join(self.runtime, "ease-mpe-state.json")
                argv = [sys.executable, "-m", "ease_mpe", "--no-alsa", "--control", "auto", "--no-save",
                        "--quit-after", "90"]
                if not gui:
                    argv.insert(3, "--no-gui")
                proc = subprocess.Popen(argv, cwd=ROOT, env=self.env, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True)
                try:
                    # Slow build chroots: a GUI start may take long; say why if it ends early
                    up = wait_for(lambda: os.path.exists(self.socket) or proc.poll() is not None, 60)
                    if not os.path.exists(self.socket):
                        if proc.poll() is None:
                            proc.kill()
                        out, err = proc.communicate(timeout=10)
                        self.fail(f"no socket (waited: {up}, exit {proc.returncode}):\n{out}\n{err}")
                    os.kill(proc.pid, signal.SIGUSR1)
                    self.assertTrue(wait_for(lambda: os.path.exists(dump)), "no dump")
                    self.assertIsNone(proc.poll())
                    with open(dump) as f:
                        self.assertEqual(json.load(f)["format"], "ease-mpe-state")
                    os.kill(proc.pid, signal.SIGUSR1)
                    time.sleep(0.3)
                    self.assertIsNone(proc.poll())
                    self.assertEqual(self.ctl("quit")[0], 0)
                    self.assertEqual(proc.wait(timeout=10), 0)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                    proc.stdout.close()
                    proc.stderr.close()
                os.unlink(dump)


if __name__ == "__main__":
    unittest.main()
