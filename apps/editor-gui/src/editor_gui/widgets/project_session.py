"""For panels that show the open project: reading it while another thread may hold it, and ending an
edit once another project is open (which ``xknxeditor.app.project_session`` notices)."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext

from imgui_bundle import imgui

from editor_gui.imgui_context import current_context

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
