# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The standalone app's saved settings (README "Saved settings"): ``Instrument.to_dict()`` as
JSON in ``$XDG_CONFIG_HOME/ease-mpe/settings.json`` (default ``~/.config/ease-mpe/settings.json``),
loaded at the start before the command line's options, written again (debounced, atomically) after
every settings change. Only ``main.py`` uses it: a host embedding the instrument (zynthian) keeps
its own state (``to_dict`` / ``from_dict``)."""

import json
import os

from .settings import Settings, SettingsError

FILE_NAME = "settings.json"
SAVE_DELAY = 0.5
"""Seconds after the last change before the file is written."""


def config_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "ease-mpe")


def default_path() -> str:
    return os.path.join(config_dir(), FILE_NAME)


def load(path: str, warn) -> Settings | None:
    """The settings saved in ``path``; None if there is no file, or (with a warning through
    ``warn``) if it can't be read: the app starts from the defaults then."""
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as ex:
        warn(f"settings: can't read {path} ({ex}); starting from the defaults")
        return None
    try:
        return Settings.from_state(state)
    except SettingsError as ex:
        warn(f"settings: {path}: {ex}; starting from the defaults")
        return None


def save(path: str, state: dict) -> None:
    """Write the state as JSON: to a temporary file next to it, flushed, then renamed over the
    old one (a crash leaves the old file or the new one, never half of one)."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = os.path.join(directory, f".{os.path.basename(path)}.tmp{os.getpid()}")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1, sort_keys=True, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def remove(path: str) -> bool:
    """--reset-settings: the file deleted (True if there was one)."""
    try:
        os.unlink(path)
        return True
    except FileNotFoundError:
        return False


class AutoSave:
    """Saves the instrument's state ``SAVE_DELAY`` seconds after its last settings change (the
    instrument's listener "settings"; any thread), on the loop's thread; ``flush`` writes a
    pending change at once (at the end). Nothing is written while nothing changes: the options
    of a run are saved only once the user changes something."""

    def __init__(self, instrument, loop, path: str, log=None, delay: float = SAVE_DELAY):
        self.instrument = instrument
        self.loop = loop
        self.path = path
        self.log = log
        self.delay = delay
        self.pending = False
        self.saves = 0
        self._generation = 0
        self._failed = False
        instrument.add_listener(self._on_change)

    def _on_change(self, what: str) -> None:
        if what == "settings":
            self.loop.post(self._schedule)

    def _schedule(self) -> None:
        self.pending = True
        self._generation += 1
        generation = self._generation
        self.loop.call_later(self.delay, lambda: self._due(generation))

    def _due(self, generation: int) -> None:
        if generation == self._generation:
            self.flush()

    def flush(self) -> None:
        if not self.pending:
            return
        self.pending = False
        try:
            save(self.path, self.instrument.to_dict())
            self.saves += 1
            self._failed = False
        except OSError as ex:
            if not self._failed and self.log:
                self.log(f"settings: can't save {self.path} ({ex})")
            self._failed = True

    def close(self) -> None:
        self.flush()
        self.instrument.remove_listener(self._on_change)
