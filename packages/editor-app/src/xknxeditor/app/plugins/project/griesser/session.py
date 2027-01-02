"""Using the Griesser tab without a user interface: it shows :meth:`GriesserSession.view` and calls
the session with the keys in there."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.griesser.view import (
    COPY,
    MOTOR,
    PRODUCT,
    GriesserView,
    motor_of,
    product_of,
)
from xknxeditor.app.plugins.project.tab_blocks import InputValue, Notice
from xknxeditor.app.project_session import SessionWatch

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService

logger = logging.getLogger(__name__)


class GriesserSession:
    """One user's work on one actuator of the open project."""

    def __init__(self, project: ProjectService, node_id: int) -> None:
        self._project = project
        self._node_id = node_id
        # Why the last change was refused or failed.
        self.error = ""

    def view(self) -> GriesserView:
        try:
            view = self._project.griesser_view(self._node_id)
        except ValueError as exc:
            return GriesserView((Notice("hint", str(exc)),), ())
        if not self.error:
            return view
        return replace(view, notices=(*view.notices, Notice("error", self.error)))

    def choose(self, row: str, column: str, value: InputValue) -> None:
        """Give the channel ``row`` the choice ``value`` of ``column``."""

        def change() -> None:
            if column == PRODUCT:
                library, product = product_of(value)
                self._project.griesser_set(
                    self._node_id, [int(row)], library=library, product=product
                )
            elif column == MOTOR:
                self._project.griesser_set(
                    self._node_id, [int(row)], motor=motor_of(value)
                )
            else:
                raise ValueError(f"No choice {column}")

        self._run(change)

    def run(self, row: str, action: str) -> None:
        """Run the button ``action`` of the channel ``row``."""

        def change() -> None:
            if action != COPY:
                raise ValueError(f"No action {action}")
            numbers = [c.number for c in self._project.griesser(self._node_id)]
            source = int(row)
            self._project.griesser_copy(
                self._node_id, source, [n for n in numbers if n != source]
            )

        self._run(change)

    def _run(self, change: Callable[[], None]) -> None:
        try:
            change()
        except ValueError as exc:
            self.error = str(exc)
        except Exception as exc:
            logger.exception("a change of a Griesser actuator failed")
            self.error = str(exc) or type(exc).__name__
        else:
            self.error = ""


class GriesserSessions:
    """The sessions of one user interface, one per device, until another project opens or Save As."""

    def __init__(self, project: ProjectService) -> None:
        self._project = project
        self._watch = SessionWatch(lambda: project.generation)
        self._sessions: dict[int, GriesserSession] = {}

    def of(self, node_id: int) -> GriesserSession:
        if self._watch.switched():
            self._sessions.clear()
        session = self._sessions.get(node_id)
        if session is None:
            session = self._sessions[node_id] = GriesserSession(self._project, node_id)
        return session
