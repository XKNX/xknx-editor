from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.ui import paste_special
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.device_config_copy_paste_support import (
    _com_object,
)
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.prod import MasterData

from .device_config_copy_paste_support import _add, _fixture

_OBJECT = "_M-200_MI-1_O-2-0_R-1"
_FIRST, _SECOND = 1, 2


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Projects A and B: two devices each and the group addresses 1/1/0 and 1/1/1; the first
    device's object sends on the second group address. Only the names differ."""
    folder = tmp_path_factory.mktemp("projects")
    catalog = CatalogService(folder / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    for letter in "AB":
        project.new(folder / f"{letter}.xknx")
        devices = [_add(project, catalog, f"{letter} device {n}") for n in (1, 2)]
        addresses = [
            project.create_group_address_value(0x0900 + n, f"{letter} address {n}")
            for n in (1, 2)
        ]
        assert devices == addresses == [_FIRST, _SECOND]
        com_object = _com_object(project, _FIRST, _OBJECT).db_id
        assert com_object is not None
        project.link_com_object_to_ga(com_object, _SECOND, is_sending=True)
    project.close()
    return folder


class Editor:
    """The project plugin with project A open; as in the app, it stays the same one when another
    project is opened."""

    def __init__(self, files: Path, folder: Path) -> None:
        for name in ("A.xknx", "B.xknx", "c.xknxcatalog"):
            shutil.copy(files / name, folder / name)
        self.folder = folder
        self.told: list[str] = []
        runtime = build_runtime(
            folder / "c.xknxcatalog",
            RuntimeHooks(warn=self.told.append),
            master=MasterData(None),
        )
        self.api = runtime.api
        self.project = runtime.project
        self.plugin: Any = ProjectPlugin(self.api)
        self.open("A")

    def open(self, letter: str) -> None:
        self.project.open(self.folder / f"{letter}.xknx")

    @property
    def topology(self) -> Any:
        return self.plugin._topology_panel

    @property
    def group_addresses(self) -> Any:
        return self.plugin._group_addresses_panel

    @property
    def configure(self) -> Any:
        panel = self.plugin._configure_panel
        # Pictures need a graphics context.
        panel._get_icon = panel._get_picture = None
        return panel

    @property
    def table(self) -> Any:
        return self.plugin._configure_panel._group_objects_table

    def links(self, node_id: int) -> list[int]:
        com_object = _com_object(self.project, node_id, _OBJECT).db_id
        assert com_object is not None
        return [
            link.group_address_id
            for link in self.project.get_links_for_com_object(com_object)
        ]

    def devices(self) -> list[str]:
        return [device.name for device in self.project.devices]

    def addresses(self) -> list[tuple[str, str]]:
        return [(ga.address, ga.name) for ga in self.project.group_addresses]

    def segment(self) -> PasteTarget:
        return PasteTarget("segment", self.project.device_segments()[_SECOND])

    def render_table(self) -> None:
        device = self.project.find_device_by_node_id(_SECOND)
        assert device is not None
        self.table.render(
            device,
            [_com_object(self.project, _SECOND, _OBJECT)],
            self.plugin._links_for_com_object,
            list,
        )


@pytest.fixture
def editor(files: Path, tmp_path: Path) -> Iterator[Editor]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    paste_special._Clipboard.copied = None  # pyright: ignore[reportPrivateUsage]
    made = Editor(files, tmp_path)
    yield made
    made.project.close()
    paste_special._Clipboard.copied = None  # pyright: ignore[reportPrivateUsage]
    imgui.destroy_context(context)


def _frames(
    render: Callable[[], object], count: int = 2, keys: tuple[imgui.Key, ...] = ()
) -> None:
    """Frames of a window rendering ``render``. With ``keys`` it has the keyboard and they are
    down in the last frame (a shortcut takes its keys from the frame after the first one)."""
    io = imgui.get_io()
    for index in range(count):
        for key in keys if index == count - 1 else ():
            io.add_key_event(key, True)
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        if keys:
            imgui.set_next_window_focus()
        imgui.begin("Panel")
        render()
        imgui.end()
        imgui.end_frame()
    for key in keys:
        io.add_key_event(key, False)


def _popup_open() -> bool:
    return bool(imgui.get_current_context().open_popup_stack)
