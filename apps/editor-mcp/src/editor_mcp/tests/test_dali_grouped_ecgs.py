"""The first saved data of a DALI gateway after a lamp with scene values of its own joined or left a group."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.dali_commissioning_support import _GROUPS, _Editor
from editor_mcp.tests.server_support import _data
from xknxeditor.app import programming_dali
from xknxeditor.dali.model import Scene, SceneValue

_persist_dali_backup = programming_dali.persist_dali_backup


@pytest.mark.parametrize(
    ("scanned", "group", "targets"),
    [(16, 6, [6, 16 + 1]), (1, "single", [6, 16 + 0, 16 + 1])],
)
async def test_the_first_backup_can_be_programmed_after_a_group_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scanned: int,
    group: int | str,
    targets: list[int],
) -> None:
    editor = _Editor(tmp_path, monkeypatch)
    on = editor.gateway.on

    async def read_scenes() -> list[Scene]:
        return [Scene(3, values=[SceneValue(3, t, 255) for t in (6, 16 + 0, 16 + 1)])]

    def with_scenes(channel: int) -> Any:
        commissioner = on(channel)
        commissioner.read_scenes = read_scenes
        return commissioner

    def store(_device: Any, name: str, data: bytes, **_: Any) -> None:
        editor.device.binary_data = [SimpleNamespace(name=name, data=data)]

    editor.gateway.lamps[0][0].group_index = scanned
    editor.gateway.lamps[0][1].group_index = 16  # ECG 2 stays on its own
    monkeypatch.setattr(editor.gateway, "on", with_scenes)
    monkeypatch.setattr(programming_dali, "persist_dali_backup", _persist_dali_backup)
    monkeypatch.setattr(editor.project, "persist_dali_backup", store)
    monkeypatch.setattr(editor.project, "device_binary_data", lambda *_: None)
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7)
        change = {"groups": [{"slot": 0, "group": group}]}
        assert (await _data(client, _GROUPS, node_id=7, **change))["saved"] is True
    plan = programming_dali.prepare_dali_configuration(editor.device).configuration
    assert [value.target_index for value in plan.scenes[3].values] == targets
