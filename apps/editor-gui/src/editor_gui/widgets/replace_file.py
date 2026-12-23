"""The question before a file is replaced, for a dialog of :func:`begin_dialog`."""

from __future__ import annotations

from pathlib import Path

from imgui_bundle import imgui

from editor_gui.strings import S
from editor_gui.widgets.dialog import dialog_buttons
from editor_gui.widgets.fonts import heading


def replace_file_question(target: Path) -> bool | None:
    """Ask in the open dialog whether to replace ``target``: True for Replace, False for Cancel,
    None while the user has not answered."""
    with heading():
        imgui.text_wrapped(S.OVERWRITE_HEADING.format(name=target.name))
    imgui.text_wrapped(S.OVERWRITE_PROMPT.format(dir=str(target.parent)))
    clicked = dialog_buttons(S.BTN_OVERWRITE, S.BTN_CANCEL)
    return None if clicked is None else clicked == 0
