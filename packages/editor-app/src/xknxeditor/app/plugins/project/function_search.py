"""The search for the building functions to suggest, beside the window: it runs on a copy of the
project, as evaluating the devices added in the editor takes long."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from xknxeditor.app import running_tasks
from xknxeditor.app.plugins.project.messages import S

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.project_model import ProjectModelSnapshot
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj.core.service import FunctionCandidate

# The open project, its revision and the catalog's state and language.
type SearchStamp = tuple[int, int, tuple[int, str]]


@dataclass(frozen=True)
class FunctionSearch:
    """One search in the project as it was at ``stamp``."""

    stamp: SearchStamp
    snapshot: ProjectModelSnapshot = field(repr=False)
    # What is known already for this state of the project.
    known: list[FunctionCandidate] | None = field(default=None, repr=False)

    def find(self, cancel: threading.Event) -> list[FunctionCandidate]:
        """The functions to suggest; on any thread. Raises when ``cancel`` is set meanwhile."""
        if self.known is not None:
            return self.known
        with running_tasks.running(
            S.SUGGEST_FUNCTIONS_SEARCHING, asks=False, cancel=cancel.set
        ):
            return self.snapshot.function_candidates(cancel)


@dataclass(frozen=True)
class _Job:
    search: FunctionSearch
    wake: Callable[[], None]
    cancel: threading.Event = field(default_factory=threading.Event)
    found: Future[list[FunctionCandidate]] = field(
        default_factory=Future["list[FunctionCandidate]"]
    )

    def run(self) -> None:
        try:
            self.found.set_result(self.search.find(self.cancel))
        except BaseException as exc:
            self.found.set_exception(exc)
        finally:
            self.wake()


def _start_worker(run: Callable[[], None]) -> None:
    threading.Thread(target=run, name="function-search", daemon=True).start()


class FunctionSearcher:
    """Keeps the suggested functions in step with the open project, while a window asks for them
    each frame (:meth:`update`). For the thread of the window."""

    def __init__(
        self,
        project: ProjectService,
        start_worker: Callable[[Callable[[], None]], None] = _start_worker,
    ) -> None:
        self._project = project
        self._start_worker = start_worker
        self._job: _Job | None = None
        # The state of the project last searched, successfully or not.
        self._searched: SearchStamp | None = None
        # What was found last, also while the project is searched again; None before the first
        # result.
        self.found: list[FunctionCandidate] | None = None
        self.error = ""

    def update(self) -> bool:
        """Take the result of a search that ended, and search again when the project changed.
        Whether :attr:`found` is that of the project as it is now."""
        now = self._project.function_search_stamp()
        if now is None:
            return False  # Another thread holds the project.
        job = self._job
        if job is not None:
            if job.search.stamp != now:
                job.cancel.set()
            if not job.found.done():
                return False
            self._job = None
            if not job.cancel.is_set():
                self._take(job)
        if self._searched != now:
            self._search()
            return False
        return not self.error

    def stop(self) -> None:
        """End a running search: nobody waits for it any more. One that failed is tried again
        the next time."""
        if self._job is not None:
            self._job.cancel.set()
        if self.error:
            self.error = ""
            self._searched = None

    def forget(self) -> None:
        """Another project is open."""
        self.stop()
        self.found = None
        self._searched = None

    def _search(self) -> None:
        search = self._project.capture_function_search()
        if search is None:
            return
        self.error = ""
        self._job = job = _Job(search, self._project.wake_ui)
        self._start_worker(job.run)

    def _take(self, job: _Job) -> None:
        try:
            found = job.found.result()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            self._searched = job.search.stamp
            self._project.report_function_search_failed(self.error)
            return
        if self._project.take_function_candidates(job.search, found):
            self.found = found
            self._searched = job.search.stamp
