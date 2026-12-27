"""The scenes in the first saved data of a DALI gateway can be programmed as they were read."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.dali_commissioning_support import _GROUPS, _SCENES, _Editor
from editor_mcp.tests.server_support import _data
from xknxeditor.app import programming_dali
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.recover.tests.dali_recover_support import _application
from xknxeditor.dali.model import Scene, SceneValue

_persist_dali_backup = programming_dali.persist_dali_backup


@pytest.mark.parametrize("app_id", ["M-0083_A-0154-40-0000", "M-006C_A-C030-40-0000"])
@pytest.mark.parametrize(
    ("tool", "change"),
    [
        (_GROUPS, {"groups": [{"slot": 0, "group": 6}]}),
        (_SCENES, {"scenes": [{"scene": 2, "levels": [{"group": 0, "level": 255}]}]}),
    ],
)
async def test_the_first_backup_keeps_the_colours_of_the_scenes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app_id: str,
    tool: str,
    change: dict[str, Any],
) -> None:
    read = [Scene(index, knx_scene=index + 1) for index in range(16)]
    read[2].values = [
        SceneValue(2, 0, 255, (3000).to_bytes(4, "little")),  # colour temperature
        SceneValue(2, 5, 128, bytes((184, 11, 3, 4))),  # not set up in the project
        SceneValue(2, 16 + 12, 128, bytes((1, 2, 3, 4))),  # RGBW
    ]
    editor = _Editor(tmp_path, monkeypatch)
    device = Device(
        node_id=7,
        name="Gateway",
        app=_application(app_id, 2),
        individual_address="1.1.20",
    )
    editor.device = device  # type: ignore[assignment]

    async def read_scenes() -> list[Scene]:
        return read

    on = editor.gateway.on

    def with_scenes(channel: int) -> Any:
        commissioner = on(channel)
        commissioner.read_scenes = read_scenes
        return commissioner

    def store(_device: Any, name: str, data: bytes, **_: Any) -> None:
        device.binary_data = [SimpleNamespace(name=name, data=data)]

    monkeypatch.setattr(editor.project, "find_device_by_node_id", {7: device}.get)
    monkeypatch.setattr(editor.gateway, "on", with_scenes)
    monkeypatch.setattr(programming_dali, "persist_dali_backup", _persist_dali_backup)
    monkeypatch.setattr(editor.project, "persist_dali_backup", store)
    monkeypatch.setattr(editor.project, "device_binary_data", lambda *_: None)
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7, channel=1)
        result = await _data(client, tool, node_id=7, channel=1, **change)
    assert result["saved"] is True
    plan = programming_dali.prepare_dali_configuration(device, 1).configuration
    assert list(plan.scenes) == read
