"""The Gira DALI tools send the same bytes as the window: the settings of the project, no white
for RGB, and switching and dimming of groups and single devices."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.gira_dali_support import (
    _attach_fake_gira_device,
    _bind_programmer,
    _FakeGiraProgrammer,
)
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.dali.gira_model import PID_COMMISSIONING, GiraCommissioningCommand

_SEARCH = "connection_gira_dali_search"
_PROGRAM = "connection_gira_dali_program"
_RGBW = "connection_gira_dali_rgbw"
_CHANNEL = "connection_gira_dali_channel"


async def _sent(
    tmp_path: Path, tool: str, *, project: dict[str, str] | None = None, **options: Any
) -> tuple[_FakeGiraProgrammer, Any, list[bool]]:
    """Call ``tool`` with these parameters in the project: the gateway, the result, the writes."""
    ctx = _build_ctx(tmp_path)
    _, values, _ = _attach_fake_gira_device(ctx)
    values.update(project or {})
    gateway = _FakeGiraProgrammer()
    writes = _bind_programmer(ctx, gateway)
    async with Client(build_server(ctx)) as client:
        result = await _data(client, tool, node_id=30, **options)
    return gateway, result, writes


def _commands(
    gateway: _FakeGiraProgrammer, command: GiraCommissioningCommand
) -> list[bytes]:
    return [
        data
        for _, property_id, _, data in gateway.writes
        if property_id == PID_COMMISSIONING and data[0] == command
    ]


@pytest.mark.parametrize(
    ("compatibility", "adapt", "options", "flags"),
    [
        ("1", "1", {}, 0x05),
        ("1", "0", {}, 0x01),
        ("0", "1", {}, 0x04),
        ("0", "0", {}, 0x00),
        ("0", "0", {"compatibility": True, "adapt_brightness": True}, 0x05),
        ("1", "1", {"compatibility": False, "adapt_brightness": False}, 0x00),
        # One given, the other one from the project.
        ("1", "1", {"compatibility": False}, 0x04),
        ("1", "1", {"adapt_brightness": False}, 0x01),
        # None is the same as not given.
        ("1", "0", {"compatibility": None, "adapt_brightness": None}, 0x01),
        # Only new devices.
        ("1", "1", {"partial": True}, 0x07),
    ],
)
async def test_a_search_takes_the_settings_of_the_project(
    tmp_path: Path, compatibility: str, adapt: str, options: dict[str, Any], flags: int
) -> None:
    gateway, _, _ = await _sent(
        tmp_path,
        _SEARCH,
        project={"R_COMPAT": compatibility, "R_ADAPT": adapt},
        **{"partial": False, **options},
    )
    assert _commands(gateway, GiraCommissioningCommand.SEARCH_DALI_EVGS) == [
        bytes([1, flags, 0, 0])
    ]


class _SecondLine(_FakeGiraProgrammer):
    """The same lamps on the second line; keeps the interface objects it was asked for."""

    def __init__(self) -> None:
        super().__init__()
        self.objects: set[int] = set()

    async def read_property(
        self, object_index: int, property_id: int, **options: Any
    ) -> bytes:
        self.objects.add(object_index)
        return await super().read_property(11, property_id, **options)

    async def write_property(
        self, object_index: int, property_id: int, data: bytes, **options: Any
    ) -> bytes:
        self.objects.add(object_index)
        return await super().write_property(11, property_id, data, **options)

    async def function_property_raw(
        self, object_index: int, property_id: int, data: bytes, *, command: bool
    ) -> bytes:
        self.objects.add(object_index)
        return await super().function_property_raw(
            object_index, property_id, data, command=command
        )


async def test_the_second_line_has_settings_of_its_own(tmp_path: Path) -> None:
    """The first line has the compatibility mode on, the second one is as in the product."""
    ctx = _build_ctx(tmp_path)
    _attach_fake_gira_device(ctx)
    gateway = _SecondLine()
    _bind_programmer(ctx, gateway)
    async with Client(build_server(ctx)) as client:
        config = await _data(client, "project_gira_dali_config", node_id=30, line=1)
        assert (config["compatibility_mode"], config["adapt_brightness"]) == (
            False,
            True,
        )
        await _data(client, _SEARCH, node_id=30, line=1, partial=False)
        await _data(
            client,
            _CHANNEL,
            node_id=30,
            line=1,
            action="on",
            channel_type="group",
            channel_no=3,
        )
    assert _commands(gateway, GiraCommissioningCommand.SEARCH_DALI_EVGS) == [
        bytes([1, 4, 0, 0])
    ]
    assert gateway.test_commands == [bytes([20, 0, 3, 1])]
    assert gateway.objects == {12}


@pytest.mark.parametrize("mode", ["short_addresses", "all"])
@pytest.mark.parametrize(
    ("compatibility", "options", "sent"),
    [
        ("1", {}, 1),
        ("0", {}, 0),
        ("0", {"compatibility": True}, 1),
        ("1", {"compatibility": False}, 0),
    ],
)
async def test_programming_takes_the_setting_of_the_project(
    tmp_path: Path, mode: str, compatibility: str, options: dict[str, Any], sent: int
) -> None:
    gateway, _, _ = await _sent(
        tmp_path, _PROGRAM, project={"R_COMPAT": compatibility}, mode=mode, **options
    )
    assert _commands(gateway, GiraCommissioningCommand.UPDATE_SHORT_ADDRESSES) == [
        bytes([4, 255, sent, 0])
    ]


@pytest.mark.parametrize(
    ("colour_type", "code", "white"), [("rgb", 0, 0), ("rgbw", 1, 200)]
)
@pytest.mark.parametrize(
    ("target", "head", "tail"),
    [
        ({"short_address": 0}, [17, 1], [90]),
        ({"channel_type": "group", "channel_no": 2}, [27, 0, 2], []),
        ({"channel_type": "single", "channel_no": 6}, [27, 1, 6], []),
    ],
)
async def test_rgb_sends_no_white(
    tmp_path: Path,
    target: dict[str, Any],
    head: list[int],
    tail: list[int],
    colour_type: str,
    code: int,
    white: int,
) -> None:
    gateway, _, _ = await _sent(
        tmp_path,
        _RGBW,
        channels=[1, 2, 3, 200],
        colour_type=colour_type,
        brightness=90,
        **target,
    )
    assert gateway.test_commands[0] == bytes([*head, code, 1, 2, 3, white, *tail])


@pytest.mark.parametrize(
    ("channel_type", "channel_no", "kind"), [("group", 32, 0), ("single", 64, 1)]
)
@pytest.mark.parametrize(
    ("action", "function", "value"),
    [
        ("on", 20, 1),
        ("off", 20, 0),
        ("brighter", 24, 9),
        ("darker", 24, 1),
        ("stop", 24, 8),  # up without start, as in the window
    ],
)
async def test_a_channel_is_switched_and_dimmed(
    tmp_path: Path,
    channel_type: str,
    channel_no: int,
    kind: int,
    action: str,
    function: int,
    value: int,
) -> None:
    gateway, result, writes = await _sent(
        tmp_path,
        _CHANNEL,
        action=action,
        channel_type=channel_type,
        channel_no=channel_no,
    )
    assert gateway.test_commands == [bytes([function, kind, channel_no, value])]
    assert gateway.writes == []
    assert writes == [True]
    assert result == {
        "node_id": 30,
        "individual_address": "1.1.30",
        "line": 0,
        "channel_type": channel_type,
        "channel_no": channel_no,
        "action": action,
    }


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"channel_type": "group", "channel_no": 33}, "1..32"),
        ({"channel_type": "single", "channel_no": 65}, "1..64"),
        ({"channel_type": "group", "channel_no": 0}, "1..32"),
        ({"channel_type": "group", "channel_no": 1, "timeout": 0}, "timeout"),
        ({"channel_type": "group", "channel_no": 1, "line": 2}, "line"),
    ],
)
async def test_a_wrong_channel_sends_nothing(
    tmp_path: Path, options: dict[str, Any], message: str
) -> None:
    ctx = _build_ctx(tmp_path)
    _attach_fake_gira_device(ctx)
    gateway = _FakeGiraProgrammer()
    _bind_programmer(ctx, gateway)
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError, match=message):
            await _data(client, _CHANNEL, node_id=30, action="on", **options)
    assert gateway.test_commands == []
