"""The question before a file is replaced, for a dialog of :func:`begin_dialog`."""

from __future__ import annotations

from pathlib import Path

from imgui_bundle import imgui

from editor_gui.strings import S
from editor_gui.widgets.dialog import dialog_buttons
from editor_gui.widgets.fonts import heading
from xknxeditor.app.messages import S as APP_S
from xknxeditor.app.plugins.backups.messages import S as BACKUP_S


def project_kept_prompt(target: Path) -> str:
    """What the question says when the project in ``target`` is kept as a backup."""
    return S.OVERWRITE_PROJECT_PROMPT.format(
        dir=str(target.parent), menu=f"{APP_S.MENU_FILE} > {BACKUP_S.MENU}"
    )


def replace_file_question(target: Path, prompt: str | None = None) -> bool | None:
    """Ask in the open dialog whether to replace ``target``: True for Replace, False for Cancel,
    None while the user has not answered. ``prompt`` is what it says when the content of the file is
    not lost."""
    with heading():
        imgui.text_wrapped(S.OVERWRITE_HEADING.format(name=target.name))
    imgui.text_wrapped(prompt or S.OVERWRITE_PROMPT.format(dir=str(target.parent)))
    clicked = dialog_buttons(S.BTN_OVERWRITE, S.BTN_CANCEL)
    return None if clicked is None else clicked == 0
