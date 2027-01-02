"""A plain question before something is done: a title, a text, the button that does it and the one
that leaves it. A question with fields, a list or several actions is a dialog of its own."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from imgui_bundle import imgui

from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)


@dataclass
class _Asked:
    title: str
    text: str
    buttons: tuple[str, str]
    on_yes: Callable[[], object]
    still_valid: Callable[[], bool] | None
    opened: bool = False


class PlainQuestion:
    """The plain questions of one window, one at a time. ``dialog_id`` is the lasting id of their
    dialog (what follows "###")."""

    def __init__(self, dialog_id: str) -> None:
        self._dialog_id = dialog_id
        self._asked: _Asked | None = None

    def ask(
        self,
        title: str,
        text: str,
        buttons: tuple[str, str],
        on_yes: Callable[[], object],
        *,
        still_valid: Callable[[], bool] | None = None,
    ) -> None:
        """Ask from the next :meth:`render` on. The first of the ``buttons`` runs ``on_yes``, the
        second only closes the dialog. It also closes, without an answer, as soon as
        ``still_valid`` says that what it asks about is gone."""
        self._asked = _Asked(title, text, buttons, on_yes, still_valid)

    def cancel(self) -> None:
        """Ask no more, e.g. because another project is open."""
        self._asked = None

    def render(self) -> None:
        """Draw the question, if there is one. Call it once per frame, always in the same window."""
        asked = self._asked
        if asked is None:
            return
        popup = f"{asked.title}###{self._dialog_id}"
        if not asked.opened:
            imgui.open_popup(popup)
            asked.opened = True
        if not begin_dialog(popup, width=QUESTION_WIDTH):
            # Closed some other way, e.g. with the window it belongs to.
            self._asked = None
            return
        clicked = None
        gone = asked.still_valid is not None and not asked.still_valid()
        if not gone:
            imgui.text_wrapped(asked.text)
            clicked = dialog_buttons(*asked.buttons)
        if gone or clicked is not None:
            self._asked = None
            imgui.close_current_popup()
        end_dialog()
        # Last, as it may ask the next question or open another dialog.
        if clicked == 0:
            asked.on_yes()
