"""Loading the applications of the open project while the user pauses, before a device that needs
one is selected: the device then shows at once.

Only what fits: the applications in memory together take at most half of what they may (see
``xknxeditor.app.memory_use``), none is dropped for it, and with little memory free none is loaded
ahead. Each application is loaded once per opened project, so nothing goes on calculating."""

from __future__ import annotations

import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable

import structlog

from xknxeditor.app.device import Device
from xknxeditor.app.memory_use import MemoryUse, available_memory, memory_use
from xknxeditor.prod import Application
from xknxeditor.prod.application import load_ahead, resident_budget

_log = structlog.get_logger(__name__)

# How often a pause is waited for (seconds).
_POLL = 0.1
# After each application it rests this many times as long as the application took: it takes at
# most half of the time.
_REST = 1.0
# The share of the memory the applications may take now that is filled ahead: the rest is for what the
# user opens next, so that seldom drops anything.
_SHARE = 0.5


def applications_by_use(devices: Iterable[Device]) -> list[Application]:
    """The applications of ``devices`` not in memory, those of most devices first."""
    applications: dict[str, Application] = {}
    count: Counter[str] = Counter()
    for device in devices:
        app = device.app
        if app is not None:
            applications.setdefault(app.id, app)
            count[app.id] += 1
    return [
        applications[app_id]
        for app_id, _n in count.most_common()
        if not applications[app_id].loaded
    ]


def keeps_several(use: MemoryUse) -> bool:
    """Whether there is enough memory to load applications ahead: more than one device stays
    evaluated then."""
    return use.devices > 1


class ApplicationsAhead:
    """``busy`` tells whether the user works in the app just now (any thread)."""

    def __init__(self, busy: Callable[[], bool]) -> None:
        self._busy = busy
        self._stopped: threading.Event | None = None

    def start(self, applications: list[Application]) -> None:
        """Load ``applications`` one after the other, in place of those of the project before."""
        self.stop()
        if not applications:
            return
        self._stopped = threading.Event()
        threading.Thread(
            target=self._work,
            args=(applications, self._stopped),
            name="applications-ahead",
            daemon=True,
        ).start()

    def stop(self) -> None:
        """Load no more of them; the one being loaded is dropped."""
        if self._stopped is not None:
            self._stopped.set()
            self._stopped = None

    def _work(self, applications: list[Application], stopped: threading.Event) -> None:
        loaded = 0
        for app in applications:
            while self._busy():
                if stopped.wait(_POLL):
                    return
            if stopped.is_set():
                return
            # As Automatic decides at the start, whatever is chosen: other programs may have
            # taken the memory since.
            now = memory_use("automatic", available_memory())
            if not keeps_several(now):
                break
            most = min(resident_budget(), now.applications)
            started = time.monotonic()
            try:
                # Others that are smaller may still fit when one does not.
                loaded += load_ahead(app, most=int(most * _SHARE))
            except Exception as e:
                # Told to the user where a device of it is shown.
                _log.debug("application not loaded ahead", app=app.id, error=repr(e))
            if stopped.is_set():
                app.unload()
                return
            stopped.wait((time.monotonic() - started) * _REST)
        _log.debug("applications loaded ahead", loaded=loaded, of=len(applications))
