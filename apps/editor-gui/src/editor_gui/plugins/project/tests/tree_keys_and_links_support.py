from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import paste_special
from editor_gui.plugins.project.ui.group_addresses import GroupAddressesPanel
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.paste import (
    PasteError,
    PasteTarget,
    paste_error_text,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import PasteOptions


def _project(tmp_path: Path, style: GroupAddressStyle) -> ProjectService:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / f"{style.value}.xknx", group_address_style=style)
    return project


def _frames(render: Any, count: int = 3, keys: tuple[imgui.Key, ...] = ()) -> None:
    """Frames of a window rendering ``render``; with ``keys`` it has the keyboard and the last
    frame has them down (a shortcut takes its keys from the frame after the one it was first
    asked in). Without, nothing takes the focus (that would close an open dialog)."""
    io = imgui.get_io()
    for index in range(count):
        if keys and index == count - 1:
            for key in keys:
                io.add_key_event(key, True)
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        if keys:
            imgui.set_next_window_focus()
        imgui.begin("Tree")
        render()
        imgui.end()
        imgui.end_frame()
    if keys:
        for key in keys:
            io.add_key_event(key, False)
        imgui.new_frame()
        imgui.end_frame()


def _focus_tree(monkeypatch: pytest.MonkeyPatch, module: Any) -> None:
    """The tree area of ``module``'s panel takes the keyboard, as after a click into it."""
    real = module.begin_tree_area

    def begin_tree_area(*args: Any, **kwargs: Any) -> bool:
        imgui.set_next_window_focus()
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "begin_tree_area", begin_tree_area)


def _paster(project: ProjectService) -> Any:
    """Paste as the plugin does: the reason it cannot, or None."""

    def paste(
        kind: Any, ids: list[int], target: PasteTarget, options: PasteOptions
    ) -> str | None:
        try:
            project.paste(kind, ids, target, options)
        except PasteError as error:
            return paste_error_text(error)
        return None

    return paste


def _free_panel(project: ProjectService, notes: list[str]) -> GroupAddressesPanel:
    dialog = paste_special.PasteSpecialDialog(
        "test",
        group_style=lambda: project.group_address_style,
        group_ranges=project.get_group_range_tree,
        names=lambda _k, ids: [str(i) for i in ids],
        on_paste=_paster(project),
        on_move=project.move_pasted,
        notify=notes.append,
    )
    return GroupAddressesPanel(
        get_range_tree=project.get_group_range_tree,
        get_assignments_for_ga=project.get_assignments_for_ga,
        get_devices=lambda: [],
        on_remove_ga=project.remove_group_address,
        on_create_range=project.create_group_range,
        on_remove_range=project.remove_group_range,
        group_style=lambda: project.group_address_style,
        notify=notes.append,
        one_undo_step=project.one_undo_step,
        on_create_free_range=project.create_free_group_range,
        on_create_ga_in=project.create_group_address_in,
        on_move_ga=project.move_group_address,
        on_move_range=project.move_group_range,
        paste_dialog=dialog,
    )
