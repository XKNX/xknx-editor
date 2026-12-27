from __future__ import annotations

from pathlib import Path

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.project_tools_support import _device
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from fastmcp import Client

from editor_gui.tests.mcp.server_support import _build_project_plugin

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


async def test_triton_setup_long_name_is_refused_not_crashing(tmp_path: Path) -> None:
    # A device name longer than the display allows makes setup validation fail; the GUI handler
    # reports it as a refusal instead of raising an uncaught exception.
    from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME

    ctx = _build_ctx(tmp_path)
    plugin = _build_project_plugin(ctx.api)
    project = ctx.api.project
    refused: list[str] = []
    ctx.api.warn = lambda msg: refused.append(msg)
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        await _data(
            client,
            "project_rename_device",
            node_id=node_id,
            name="triton 6325 " + "x" * 40,
        )
        device = project.find_device_by_node_id(node_id)
        plugin._handle_setup_display(device, "triton-6325")  # must not raise
        assert refused
        assert project.device_binary_data(device, BLOB_NAME) is None


async def test_triton_import_dropped_when_project_swapped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A ".prj" picker left open while the project is swapped must not write the stale import into
    # the new project's device at the same node id.
    from editor_gui import file_dialogs
    from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME
    from xknxeditor.vendor.triton import DeviceType, DisplayDevice, blank_prj

    class _ReadyPick:
        def __init__(self, paths: list[str]) -> None:
            self._paths = paths

        def ready(self, timeout: int = 0) -> bool:
            return True

        def result(self) -> list[str]:
            return self._paths

    prj = tmp_path / "x.prj"
    prj.write_bytes(
        blank_prj(
            [
                DisplayDevice(
                    device_type=DeviceType.TRITON_6325, physical_address="1.1.1"
                )
            ]
        )
    )

    ctx = _build_ctx(tmp_path)
    plugin = _build_project_plugin(ctx.api)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "a.xknx"))
        project.find_or_create_segment_for_address("1.1.1")
        node_id = await _device(client, "1.1.1")
        device = project.find_device_by_node_id(node_id)
        monkeypatch.setattr(
            file_dialogs, "open_file", lambda *a, **k: _ReadyPick([str(prj)])
        )
        plugin._handle_import_prj(device)  # captures project A's generation

        # Swap to a fresh project and give it a device at the same address.
        await _data(client, "project_new", path=str(tmp_path / "b.xknx"))
        project.find_or_create_segment_for_address("1.1.1")
        node_b = await _device(client, "1.1.1")
        plugin._poll_triton_prj_dialog()  # stale: generation changed -> no write
        device_b = project.find_device_by_node_id(node_b)
        assert project.device_binary_data(device_b, BLOB_NAME) is None


async def test_triton_first_edit_atomic_and_undoable(tmp_path: Path) -> None:
    from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME
    from xknxeditor.vendor.triton import from_json_bytes

    ctx = _build_ctx(tmp_path)
    plugin = _build_project_plugin(ctx.api)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        await _data(
            client, "project_rename_device", node_id=node_id, name="triton 6325"
        )
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        revision = project.revision
        history_before = len(project.history())
        plugin.handle_param_change(
            device, f"triton_lcd:{BLOB_NAME}:device:beep_on_keypress", "false"
        )
        plugin.handle_param_change(device, "triton_lcd:Other:device:name", "Wrong")
        plugin.handle_param_change(
            device, f"triton_lcd:{BLOB_NAME}:device:name", device.name
        )
        assert project.device_binary_data(device, BLOB_NAME) is None
        assert project.revision == revision
        plugin.handle_param_change(
            device, f"triton_lcd:{BLOB_NAME}:line:1:data_type", "eis1-switch"
        )
        original_device = device
        device = project.find_device_by_node_id(node_id)
        blob = project.device_binary_data(device, BLOB_NAME)
        assert (
            blob is not None
            and from_json_bytes(blob).lines[0].data_type.value == "eis1-switch"
        )
        assert len(project.history()) == history_before + 1
        assert project.history()[0].display_text == "Edit LCD display"
        revision = project.revision
        plugin.handle_param_change(
            device, f"triton_lcd:{BLOB_NAME}:line:1:data_type", "eis1-switch"
        )
        assert project.revision == revision
        assert project.undo()
        assert (
            project.device_binary_data(
                project.find_device_by_node_id(node_id), BLOB_NAME
            )
            is None
        )
        assert project.redo()
        assert (
            project.device_binary_data(
                project.find_device_by_node_id(node_id), BLOB_NAME
            )
            == blob
        )

        plugin.handle_param_change(
            original_device, f"triton_lcd:{BLOB_NAME}:device:name", "Updated"
        )
        current = project.find_device_by_node_id(node_id)
        config = from_json_bytes(project.device_binary_data(current, BLOB_NAME))
        assert config.name == "Updated"
        assert config.lines[0].data_type.value == "eis1-switch"
