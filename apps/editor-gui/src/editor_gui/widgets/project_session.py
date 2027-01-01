"""What a panel keeps between frames belongs to the project it comes from: database ids start
again in every project, so an id kept over a switch would mean another element there.

The session is a number from the project service: another one after a project was opened or
closed, the same one after Save As, which goes on with the same project and the same ids."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext

from imgui_bundle import imgui

from editor_gui.imgui_context import current_context

# Gives the session of the open project.
GetSession = Callable[[], int]


def one_session() -> int:
    """The session where projects are never switched."""
    return 0


# Holds the project for the reads in its block, and gives whether they get the project's data: while
# another thread holds it (a product being stored), they return empty placeholders.
Reading = Callable[[], AbstractContextManager[bool]]


def never_busy() -> AbstractContextManager[bool]:
    """A :data:`Reading` of a project no other thread uses."""
    return nullcontext(True)


def drop_active_edit() -> None:
    """End the edit in progress in a text field without storing it: imgui keeps the text typed by
    the field's id, so the same field of another project would show it and store it there."""
    imgui.internal.clear_active_id()
    # What would still report the field as left after an edit.
    context = current_context()
    context.deactivated_item_data.id_ = 0
    context.input_text_deactivated_state.id_ = 0


class SessionWatch:
    """Notices for a panel that another project was opened (the same one again counts too) or
    the project closed."""

    def __init__(self, get_session: GetSession) -> None:
        self._get_session = get_session
        self._seen = get_session()

    def switched(self) -> bool:
        """Whether the session changed since the last call."""
        session = self._get_session()
        if session == self._seen:
            return False
        self._seen = session
        return True
