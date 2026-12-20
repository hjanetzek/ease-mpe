# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""examples/embed_minimal.py offscreen: a host's own QML engine loads the EaseMpe module from
qml_import_path(), its theme bound to the KeyGrid, an Instrument with the host's output."""

import os
import subprocess
import sys
import tempfile
import unittest

try:
    from PySide6.QtGui import QImage
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipUnless(HAVE_QT, "PySide6 missing")
class EmbedExampleTest(unittest.TestCase):
    def test_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = os.path.join(tmp, "embed.png")
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen",
                       PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
            result = subprocess.run([sys.executable, os.path.join(ROOT, "examples", "embed_minimal.py"), "--demo",
                                     "--size", "640x400", "--screenshot", png],
                                    cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            image = QImage(png)
            self.assertEqual((image.width(), image.height()), (640, 400))
        out = result.stdout
        self.assertNotIn("did not load", result.stderr)
        # MPE first (member channel 1), then the host switched to channel mode on channel 3
        self.assertIn("out: note_on chan=1 note=57 velocity=100", out)
        self.assertIn("out: note_on chan=3 note=54 velocity=100", out)
        self.assertIn('zone: {"mode": "channel", "channel": 3', out)
        self.assertIn('"format": "ease-mpe-settings"', out)


if __name__ == "__main__":
    unittest.main()
