"""Loading the application of a device that is shown, and evaluating its parameters, in the
background: both can take a second for a large device, which the window would stand still for.

Whoever shows a device asks for it in every frame (:meth:`DeviceLoader.ready`). One thread works on
one device after the other, the selected one first, then the one asked for last. A device nobody
asks for any more, because another one was selected meanwhile, is left out. Whatever needs the
parameters at once (an edit, a download, an MCP client) evaluates them itself, as ever: the
device then keeps those, and what the background made of it is dropped."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from xknxeditor.app.device import Device, Evaluation
from xknxeditor.prod.gc_pause import gc_paused

# What is asked for first is waited for this long (seconds): most devices are ready by then and
# shown at once, without the notice that they load. With the rest of a frame, less than a pause
# anyone notices (0.1 s).
_FIRST_WAIT = 0.03


@dataclass(eq=False)
class _Job:
    device: Device
    # Loads the device's application; whether it could.
    load: Callable[[], bool]
    evaluate: Callable[[], Evaluation]
    take: Callable[[Evaluation], bool]
    # The frames it was asked for first and last in (see DeviceLoader.end_frame).
    first: int
    asked: int
    # How often the loader had been cleared before (see DeviceLoader.clear).
    project: int
    done: threading.Event = field(default_factory=threading.Event)
    # What it gave; None when the application could not be loaded or the evaluation failed.
    evaluation: Evaluation | None = None
    failed: bool = False


class DeviceLoader:
    """``selected`` gives the node id of the selected device, ``wake`` starts the next frame
    (any thread; the window draws few of them while the user does nothing). Every method is
    called on the UI thread."""

    def __init__(
        self,
        selected: Callable[[], int | None],
        wake: Callable[[], None] = lambda: None,
    ) -> None:
        self._selected = selected
        self._wake = wake
        self._lock = threading.Lock()
        # The devices asked for, by the identity of their object: a device built again is
        # another one. In the order they were asked for first.
        self._jobs: dict[int, _Job] = {}
        # Those whose evaluation failed, by the identity of their object too: whoever shows one
        # evaluates it itself, which reports the error.
        self._failed: dict[int, Device] = {}
        self._working = False
        self._frame = 0
        # How long the window waited in this frame (seconds).
        self._waited = 0.0
        self._project = 0

    def ready(self, device: Device, load: Callable[[], bool]) -> bool:
        """Whether the parameters of ``device``, which are not evaluated, can be shown now: they
        are loaded (``load`` loads its application and gives whether it could) and evaluated in
        the background, and this gives ``False`` until they are."""
        key = id(device)
        if key in self._failed:
            return True
        with self._lock:
            job = self._jobs.get(key)
            wait = 0.0
            if job is None:
                job = _Job(
                    device,
                    load,
                    *device.evaluation(),
                    first=self._frame,
                    asked=self._frame,
                    project=self._project,
                )
                # Behind a device that takes longer it would not be ready either.
                wait = _FIRST_WAIT - self._waited
                if any(
                    not other.done.is_set() and other.first < self._frame
                    for other in self._jobs.values()
                ):
                    wait = 0.0
                self._jobs[key] = job
                if not self._working:
                    self._working = True
                    threading.Thread(
                        target=self._work, name="device-load", daemon=True
                    ).start()
            job.asked = self._frame
        if wait > 0:
            # All devices asked for in a frame share the time.
            started = time.monotonic()
            job.done.wait(wait)
            self._waited += time.monotonic() - started
        if not job.done.is_set():
            return False
        with self._lock:
            if self._jobs.get(key) is job:
                del self._jobs[key]
        if job.failed:
            self._failed[key] = device
            return True
        # Changed or evaluated meanwhile: asked for again in the next frame.
        return job.evaluation is not None and job.take(job.evaluation)

    def end_frame(self) -> None:
        """Forget the devices nobody asked for in the whole frame before (once per frame)."""
        self._waited = 0.0
        with self._lock:
            self._frame += 1
            for key, job in list(self._jobs.items()):
                if job.asked < self._frame - 1:
                    del self._jobs[key]

    def clear(self) -> None:
        """Forget every device: another project is opened."""
        with self._lock:
            self._jobs.clear()
            self._project += 1
        self._failed.clear()

    def _next(self) -> _Job | None:
        with self._lock:
            waiting = [job for job in self._jobs.values() if not job.done.is_set()]
            if not waiting:
                self._working = False
                return None
            selected = self._selected()
            return next(
                (job for job in waiting if job.device.node_id == selected), waiting[-1]
            )

    def _wanted(self, job: _Job) -> bool:
        with self._lock:
            return self._jobs.get(id(job.device)) is job

    def _work(self) -> None:
        while (job := self._next()) is not None:
            try:
                if job.load() and self._wanted(job):
                    # As the device build: the collector would look at the many new objects over
                    # and over, and the window waits while it does.
                    with gc_paused():
                        job.evaluation = job.evaluate()
            except Exception:
                job.failed = True
            if job.project != self._project and job.device.app is not None:
                # Closed meanwhile, which left out what was being loaded and evaluated.
                job.evaluation = None
                job.device.app.unload()
            job.done.set()
            self._wake()
