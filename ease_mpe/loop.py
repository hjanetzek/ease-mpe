# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The event loop the instrument, the scripted touches and the control socket run on: Qt's
(``QtLoop``, the GUI) or a plain one without Qt (``PlainLoop``, ``--no-gui``). Everything that
touches the instrument runs on the loop's thread; other threads hand work over with ``post``.

Adapted from drivenbymoss-rust support/controller_simulator/sim_common/loop.py."""

import heapq
import itertools
import threading
import time
from typing import Callable


class PlainLoop:
    """Timers and posted calls on the thread which calls ``run`` (without Qt)."""

    def __init__(self):
        self._cond = threading.Condition()
        self._posted: list[Callable[[], None]] = []
        self._timers: list[tuple[float, int, Callable[[], None]]] = []
        self._seq = itertools.count()
        self._quit = False
        self.exit_code = 0

    def call_later(self, seconds: float, fn: Callable[[], None]) -> None:
        with self._cond:
            heapq.heappush(self._timers, (time.monotonic() + max(0.0, seconds), next(self._seq), fn))
            self._cond.notify()

    def post(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` on the loop's thread (from any thread, also a signal handler)."""
        with self._cond:
            self._posted.append(fn)
            self._cond.notify()

    def quit(self, code: int = 0) -> None:
        with self._cond:
            self.exit_code = code
            self._quit = True
            self._cond.notify()

    def run(self) -> int:
        while True:
            with self._cond:
                if self._quit:
                    return self.exit_code
                now = time.monotonic()
                due: list[Callable[[], None]] = self._posted
                self._posted = []
                while self._timers and self._timers[0][0] <= now:
                    due.append(heapq.heappop(self._timers)[2])
                if not due:
                    # Capped, so that signal handlers run soon
                    wait = min(0.05, self._timers[0][0] - now) if self._timers else 0.05
                    self._cond.wait(max(0.0, wait))
                    continue
            for fn in due:
                fn()


class QtLoop:
    """The same interface on Qt's event loop (the application must exist)."""

    def __init__(self, app):
        from PySide6.QtCore import QObject, Qt, Signal, Slot

        class _Poster(QObject):
            posted = Signal(object)

            @Slot(object)
            def call(self, fn):
                fn()

        self.app = app
        self._poster = _Poster()
        self._poster.posted.connect(self._poster.call, Qt.QueuedConnection)

    def call_later(self, seconds: float, fn: Callable[[], None]) -> None:
        from PySide6.QtCore import QTimer
        QTimer.singleShot(max(0, round(seconds * 1000)), fn)

    def post(self, fn: Callable[[], None]) -> None:
        self._poster.posted.emit(fn)

    def quit(self, code: int = 0) -> None:
        self.app.exit(code)
