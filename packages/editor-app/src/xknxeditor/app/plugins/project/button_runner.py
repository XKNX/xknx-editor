"""Runs offline Button handlers on the script worker while the GUI waits."""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.prod.script import AbortToken, ScriptAborted, ScriptError
from xknxeditor.prod.script.button import run_offline_button
from xknxeditor.prod.script.worker import default_worker

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.project.service import ProjectService, RemovedLink
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.prod.parser_v2.ui import UiButton


@dataclass
class ButtonOutcome:
    """How an offline handler ended: the parameters it stored (each with its value before and
    after, by ref id; none when it failed), its error (None: it succeeded), what it logged, as
    (level, message), and the group address links its changes removed (as
    ``Device.last_lost_links``)."""

    changes: ChangeSet
    error: str | None
    log: list[tuple[str, str]]
    lost_links: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])


@dataclass
class ButtonRun:
    device: Device
    button: UiButton
    future: Future[ChangeSet]
    abort: AbortToken
    started: float
    old_active: set[str]
    # The project the device is one of (ProjectService.download_generation).
    session: int
    log: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    ended: Future[ButtonOutcome] | None = None
    # Its dialog cannot be drawn: the script goes on without it.
    hidden: bool = False
    # Tells the user of the group address links its changes removed.
    tell_removed_links: Callable[[list[RemovedLink]], None] | None = None

    def end(
        self,
        changes: ChangeSet,
        error: str | None,
        lost_links: list[dict[str, Any]] | None = None,
    ) -> None:
        if self.ended is not None:
            self.ended.set_result(
                ButtonOutcome(changes, error, self.log, lost_links or [])
            )


class ButtonRunner:
    """One offline handler at a time; the GUI is blocked by a modal until it finishes."""

    WAIT = 0.2

    def __init__(self, project: ProjectService, log: Logger) -> None:
        self._project = project
        self._log = log
        self._run: ButtonRun | None = None

    @property
    def busy(self) -> bool:
        return self._run is not None

    def running_on(self, node_id: int) -> bool:
        return self._run is not None and self._run.device.node_id == node_id

    def start(
        self,
        device: Device,
        button: UiButton,
        *,
        ended: Future[ButtonOutcome] | None = None,
        tell_removed_links: Callable[[list[RemovedLink]], None] | None = None,
    ) -> bool:
        """Run ``button``'s handler on ``device``; ``ended`` is resolved with its outcome,
        ``tell_removed_links`` called with the group address links its changes removed. False
        when it could not start: another handler runs, or one runs on the device."""
        if self._run is not None or device.script_running:
            return False
        old_active = self._project.parameter_driven_com_objects(device)
        ui = device.begin_script()
        if ui is None:
            device.end_script()
            return False
        device.param_errors.pop(button.id, None)
        abort = AbortToken()
        log: list[tuple[str, str]] = []

        def script_log(level: str, message: str) -> None:
            log.append((level, message))
            self._log.info("script log", level=level, message=message)

        future = default_worker().submit(
            lambda: run_offline_button(ui, button, abort=abort, on_log=script_log)
        )
        self._run = ButtonRun(
            device,
            button,
            future,
            abort,
            time.monotonic(),
            old_active,
            self._project.download_generation,
            log,
            ended,
            tell_removed_links=tell_removed_links,
        )
        try:
            future.result(timeout=self.WAIT)
        except FutureTimeout:
            return True
        except BaseException:
            pass
        self.poll()
        return True

    def poll(self) -> None:
        run = self._run
        if run is None or not run.future.done():
            return
        self._run = None
        run.device.end_script()
        if run.session != self._project.download_generation:
            # Another project was opened meanwhile: the device's id is another device there.
            self._log.warning("button script dropped", button=run.button.id)
            run.end({}, S.DEVICE_CHANGED)
            return
        try:
            changes = run.future.result()
        except ScriptAborted:
            run.device.param_errors[run.button.id] = S.SCRIPT_ABORTED
            run.end({}, S.SCRIPT_ABORTED)
            return
        except ScriptError as exc:
            run.device.param_errors[run.button.id] = exc.message
            self._log.warning(
                "button script failed", button=run.button.id, error=exc.message
            )
            run.end({}, exc.message)
            return
        except Exception as exc:
            run.device.param_errors[run.button.id] = str(exc)
            self._log.error(
                "button script failed", button=run.button.id, error=str(exc)
            )
            run.end({}, str(exc))
            return
        try:
            with self._project.collect_removed_links() as removed:
                self._project.commit_param_changes(
                    run.device,
                    changes,
                    run.old_active,
                    label=S.BUTTON_EXECUTED.format(run.button.text),
                )
        except ValueError as exc:
            # Refused: the project built the device again without the values.
            device = self._project.find_device_by_node_id(run.device.node_id)
            (device or run.device).param_errors[run.button.id] = str(exc)
            run.end({}, str(exc))
            return
        if removed and run.tell_removed_links is not None:
            run.tell_removed_links(removed)
        run.end(changes, None, list(run.device.last_lost_links) if removed else None)

    @property
    def current(self) -> ButtonRun | None:
        return self._run
