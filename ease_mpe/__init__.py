# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""ease-mpe: a touchscreen MPE instrument (doc/ARCHITECTURE.md), also a library for hosts that
embed its keygrid (doc/EMBEDDING.md).

The core is Qt-free and importable without PySide6 (tests/test_no_qt.py checks it): the
instrument and its settings, the MIDI outputs, the touch sources::

    from ease_mpe import Instrument, Settings, MidiOut, TouchSource

The Qt side: ``ease_mpe.qt_bridge.EaseBridge`` (the QObject the QML module drives) and the QML
module ``EaseMpe`` in the directory ``qml_import_path()`` (``engine.addImportPath(...)``).
"""

import os

__version__ = "0.4.0"

from .instrument import ActiveTouch, Instrument  # noqa: E402
from .output import CallbackOut, MidiOut, NullOut, RecordingOut  # noqa: E402
from .settings import MODE_CHANNEL, MODE_MPE, Settings, SettingsError  # noqa: E402
from .touch import TouchEvent, TouchSource  # noqa: E402

QML_MODULE = "EaseMpe"


def qml_import_path() -> str:
    """The directory to add to a QQmlEngine's import path for ``import EaseMpe`` (it holds
    EaseMpe/qmldir; also the standalone window, Main.qml)."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "qml")


__all__ = ["ActiveTouch", "CallbackOut", "Instrument", "MidiOut", "MODE_CHANNEL", "MODE_MPE", "NullOut",
           "QML_MODULE", "RecordingOut", "Settings", "SettingsError", "TouchEvent", "TouchSource",
           "qml_import_path", "__version__"]
