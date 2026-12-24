# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

# The tests never touch the user's config: the saved settings of the app (ease_mpe/app_settings.py,
# also in the subprocesses the tests start) go to a temporary directory.
import atexit as _atexit
import os as _os
import shutil as _shutil
import tempfile as _tempfile

_CONFIG = _tempfile.mkdtemp(prefix="ease-mpe-test-config-")
_os.environ["XDG_CONFIG_HOME"] = _CONFIG
_atexit.register(_shutil.rmtree, _CONFIG, True)

# Nor the user's tunings (ease_mpe/tunings.py: $XDG_DATA_HOME/ease-mpe/tunings)
_DATA = _tempfile.mkdtemp(prefix="ease-mpe-test-data-")
_os.environ["XDG_DATA_HOME"] = _DATA
_atexit.register(_shutil.rmtree, _DATA, True)
