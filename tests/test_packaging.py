# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The packaging: pyproject's package data covers every file of the QML module (a new QML file
can't be left out of the installed package), the console scripts point at functions that exist,
qml_import_path() holds the module, the desktop file runs the console script."""

import fnmatch
import importlib
import os
import unittest

import ease_mpe

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:
    import tomllib
except ImportError:  # Python 3.10
    tomllib = None


@unittest.skipIf(tomllib is None, "tomllib (Python 3.11)")
class PackagingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
            cls.project = tomllib.load(f)

    def test_package_data_covers_the_qml(self):
        patterns = self.project["tool"]["setuptools"]["package-data"]["ease_mpe"]
        package = os.path.dirname(ease_mpe.__file__)
        qml = os.path.join(package, "qml")
        for folder, _, files in os.walk(qml):
            for name in files:
                rel = os.path.relpath(os.path.join(folder, name), package).replace(os.sep, "/")
                self.assertTrue(any(fnmatch.fnmatch(rel, p) for p in patterns), f"{rel} is not package data")

    def test_console_scripts(self):
        scripts = self.project["project"]["scripts"]
        self.assertEqual(set(scripts), {"ease-mpe", "ease-mpe-touch-probe", "ease-mpe-session", "ease-mpe-ctl",
                                        "ease-mpe-grid-demo"})
        for target in scripts.values():
            module, func = target.split(":")
            self.assertTrue(callable(getattr(importlib.import_module(module), func)))

    def test_qml_import_path(self):
        path = ease_mpe.qml_import_path()
        self.assertTrue(os.path.isfile(os.path.join(path, ease_mpe.QML_MODULE, "qmldir")))
        self.assertTrue(os.path.isfile(os.path.join(path, "Main.qml")))

    def test_desktop_file(self):
        with open(os.path.join(ROOT, "data", "ease-mpe.desktop"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertIn("Exec=ease-mpe", lines)
        self.assertIn("Icon=ease-mpe", lines)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "data", "ease-mpe.svg")))


if __name__ == "__main__":
    unittest.main()
