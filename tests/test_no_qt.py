# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The core is Qt-free: in a fresh interpreter where PySide6 (and shiboken6) can't be imported,
the core modules import, an instrument plays, and the headless run works. Only qt_bridge needs
Qt (loop.QtLoop imports it when made)."""

import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CORE = ("ease_mpe", "ease_mpe.alsa_seq", "ease_mpe.control", "ease_mpe.instrument", "ease_mpe.loop",
        "ease_mpe.main", "ease_mpe.mapper", "ease_mpe.midi", "ease_mpe.mpe_out", "ease_mpe.native", "ease_mpe.output",
        "ease_mpe.scaler", "ease_mpe.settings", "ease_mpe.state", "ease_mpe.touch", "ease_mpe.touch_probe",
        "ease_mpe.voices", "ease_mpe.expression", "ease_mpe.touchdebug", "ease_mpe.inputgate", "ease_mpe.screenfit")

BLOCK = """
import importlib.abc, sys

class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("PySide6", "shiboken6", "PyQt5", "PyQt6"):
            raise ImportError(f"{name} is blocked (the core must not import Qt)")
        return None

sys.meta_path.insert(0, Block())
"""

PLAY = """
import importlib
for name in %r:
    importlib.import_module(name)
from ease_mpe import Instrument, RecordingOut, TouchEvent
out = RecordingOut()
inst = Instrument(out)
inst.start()
inst.touch(TouchEvent("down", 1, 0.05, 0.95))
inst.touch(TouchEvent("up", 1, 0.05, 0.95))
assert [c[0] for c in out.calls if c[0].startswith("note")] == ["note_on", "note_off"], out.calls
bad = sorted(m for m in sys.modules if m.split(".")[0] in ("PySide6", "shiboken6"))
assert not bad, bad
try:
    import ease_mpe.qt_bridge
except ImportError:
    pass
else:
    raise AssertionError("the block doesn't work")
print("ok")
""" % (CORE,)


class NoQtTest(unittest.TestCase):
    def run_python(self, code, *args):
        env = dict(os.environ, PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
        return subprocess.run([sys.executable, "-c", code, *args], cwd=ROOT, env=env, capture_output=True,
                              text=True, timeout=60)

    def test_core_imports_without_qt(self):
        result = self.run_python(BLOCK + PLAY)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "ok")

    def test_headless_run_without_qt(self):
        code = BLOCK + "from ease_mpe.main import main\nsys.exit(main(sys.argv[1:]))\n"
        result = self.run_python(code, "--no-gui", "--no-alsa", "--touch-delay", "0", "--quit-when-done",
                                 "--monitor", "--touch", "tap cell=0,0 ms=10")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Note On", result.stdout)


if __name__ == "__main__":
    unittest.main()
