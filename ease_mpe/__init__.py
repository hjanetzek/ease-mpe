# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""ease-mpe: a touchscreen MPE instrument (doc/ARCHITECTURE.md). The model (scaler, mapper,
voices, MPE out, instrument) is Qt-free; qt_bridge.py and qml/ are the surface."""

import os

QML_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qml")
