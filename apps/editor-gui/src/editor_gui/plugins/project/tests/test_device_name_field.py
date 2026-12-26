"""Editing the device name and description in the Configure panel."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.base.api import API_VERSION, PluginAPI
from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.ui.configure import ConfigurePanel


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    yield
    imgui.destroy_context(ctx)


def _panel(renamed: list[str]) -> ConfigurePanel:
    def unused(*_args: Any) -> None:
        raise AssertionError("not expected")

    return ConfigurePanel(
        get_devices=list,
        get_selected_device=lambda: None,
        set_selected_device=unused,
        on_param_change=unused,
        on_individual_address_change=unused,
        on_name_change=lambda _device, _old, name: renamed.append(name),
        on_description_change=lambda _device, _old, text: renamed.append(text),
        set_flag=unused,
        get_links_for_com_object=cast(Any, unused),
        get_all_group_addresses=cast(Any, unused),
        on_link_com_object=unused,
        on_unlink_com_object=unused,
        on_auto_create_gas=unused,
        get_device_info=lambda _node_id: None,
    )


def _device(name: str) -> Any:
    device = SimpleNamespace(
        node_id=1, name=name, description=name, product_name="Switch Actuator", app=None
    )
    device.display_name = name or device.product_name
    return device


def _frames(
    panel: ConfigurePanel, device: Any, field: str = "name"
) -> Callable[[], None]:
    def frame() -> None:
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(400, 300))
        imgui.begin("Device")
        if field == "description":
            panel._description_input(device)  # pyright: ignore[reportPrivateUsage]
        else:
            panel._name_input(device)  # pyright: ignore[reportPrivateUsage]
        imgui.button("Other")
        imgui.end()
        imgui.end_frame()
        imgui.render()

    return frame


def _enter_and_leave(
    frame: Callable[[], None],
    keys: str = "",
    *,
    while_active: Callable[[], None] | None = None,
    last_key: imgui.Key | None = None,
) -> None:
    """Focus the field, run ``while_active``, append ``keys``, press ``last_key`` if given, then click away."""
    io = imgui.get_io()

    def click(y: float) -> None:
        io.add_mouse_pos_event(50.0, y)
        frame()
        io.add_mouse_button_event(0, True)
        frame()
        io.add_mouse_button_event(0, False)
        frame()

    def press(key: imgui.Key) -> None:
        io.add_key_event(key, True)
        frame()
        io.add_key_event(key, False)
        frame()

    frame()
    frame()
    click(30)
    if while_active:
        while_active()
        frame()
    if keys:
        press(imgui.Key.end)
        io.add_input_characters_utf8(keys)
        frame()
    if last_key is not None:
        press(last_key)
    click(200)


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("name", ["Kitchen Light", ""])
def test_leaving_the_field_unchanged_keeps_the_name(name: str) -> None:
    renamed: list[str] = []
    device = _device(name)
    _enter_and_leave(_frames(_panel(renamed), device))
    assert renamed == []


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("field", ["name", "description"])
def test_typing_saves(field: str) -> None:
    renamed: list[str] = []
    device = _device("Kitchen")
    _enter_and_leave(_frames(_panel(renamed), device, field), " Light")
    assert renamed == ["Kitchen Light"]


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("field", ["name", "description"])
@pytest.mark.parametrize(
    "last_key",
    [None, imgui.Key.backspace, imgui.Key.escape],
    ids=["untouched", "backspace", "escape"],
)
def test_leaving_unchanged_preserves_external_edit(
    tmp_path: Path, field: str, last_key: imgui.Key | None
) -> None:
    _, project, _ = _project_with_device(tmp_path)
    device = project.devices[0]
    changes: list[str] = []

    def update() -> None:
        if field == "name":
            project.set_device_name(device.node_id, device.name, "Office")
        else:
            project.set_device_description(device.node_id, device.description, "Office")

    try:
        _enter_and_leave(
            _frames(_panel(changes), device, field),
            "" if last_key is None else "X",
            while_active=update,
            last_key=last_key,
        )
        assert changes == []
        assert getattr(device, field) == "Office"
    finally:
        project.close()


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("field", ["name", "description"])
@pytest.mark.parametrize("matching", [False, True], ids=["conflict", "matching"])
def test_stale_device_edit(tmp_path: Path, field: str, matching: bool) -> None:
    catalog, project, _ = _project_with_device(tmp_path)
    warnings: list[str] = []
    api = PluginAPI(
        API_VERSION,
        project,
        catalog,
        ConnectionService(),
        LogService(),
        warn=warnings.append,
    )
    api.operations = OperationsService(api)
    panel = ProjectPlugin(api)._configure_panel  # pyright: ignore[reportPrivateUsage]
    device = project.devices[0]
    before = project.cursor
    warning = S.DEVICE_NAME_CHANGED if field == "name" else S.DEVICE_DESCRIPTION_CHANGED
    external = getattr(device, field) + " Light" if matching else "Office"

    def update() -> None:
        if field == "name":
            project.set_device_name(device.node_id, device.name, external)
        else:
            project.set_device_description(device.node_id, device.description, external)

    try:
        _enter_and_leave(_frames(panel, device, field), " Light", while_active=update)
        assert getattr(device, field) == external
        assert project.cursor == before + 1
        assert warnings == ([] if matching else [warning])
    finally:
        project.close()
