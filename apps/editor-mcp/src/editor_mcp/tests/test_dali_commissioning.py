"""The MCP tools for the DALI commissioning (MDT, Theben) with a simulated gateway: the same
checks as in the window (``project/tests/test_dali_window.py``)."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from editor_mcp.tests.structure_support import _error
from xknxeditor.app import programming_dali
from xknxeditor.app.plugins.project.tests.dali_window import Gateway, lamp
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.model import Template, TemplateCommand

_persist_dali_backup = programming_dali.persist_dali_backup

_GROUPS = "connection_dali_program_groups"
_SCENES = "connection_dali_program_scenes"


class _Editor:
    """An MCP server for a project with one gateway of two channels."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ctx = _build_ctx(tmp_path)
        self.service: Any = self.ctx.api.connection
        self.project: Any = self.ctx.api.project
        self.gateway = Gateway()
        self.started = 0
        self.saved: list[tuple[int, dict[int, int], list[int]]] = []
        self.device = SimpleNamespace(
            node_id=7,
            name="Gateway",
            individual_address="1.1.20",
            app=SimpleNamespace(id="M-0083_A-0155-11-FA68"),
            binary_data=[],
            dynamic_ui=None,
        )
        monkeypatch.setattr(self.service, "_xknx", object())
        monkeypatch.setattr(
            self.project, "find_device_by_node_id", {7: self.device}.get
        )
        monkeypatch.setattr(
            self.project,
            "get_device_info",
            lambda _: SimpleNamespace(order_number="SCN-DA642"),
        )
        monkeypatch.setattr(
            "xknxeditor.app.programming_dali.run_dali_operation",
            lambda _xknx, _address, _security, channel, op, **_: (op, channel),
        )
        monkeypatch.setattr(self.service, "run_async", self._run)
        monkeypatch.setattr(
            "xknxeditor.app.programming_dali.persist_dali_backup", self._persist
        )
        self.server = build_server(self.ctx)

    def _run(self, operation: tuple[Any, int]) -> Future[Any]:
        op, channel = operation
        self.started += 1
        future: Future[Any] = Future()
        try:
            future.set_result(asyncio.run(op(self.gateway.on(channel))))
        except Exception as exc:
            future.set_exception(exc)
        return future

    def _persist(
        self,
        _project: Any,
        _device: Any,
        _scan: Any,
        assignments: list[Any],
        scenes: list[Any],
        channel: int,
        **_: Any,
    ) -> bool:
        groups = {a.slot: a.group_index for a in assignments}
        self.saved.append((channel, groups, [s.index for s in scenes]))
        return True


@pytest.fixture(name="editor")
def _editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Editor:
    return _Editor(tmp_path, monkeypatch)


async def test_each_channel_is_programmed_from_its_own_scan(editor: _Editor) -> None:
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7, channel=1)
        change = {"groups": [{"slot": 1, "group": 6}], "node_id": 7}
        await _error(client, _GROUPS, "scan the channel first", channel=0, **change)
        await _data(client, _GROUPS, channel=1, **change)
        levels = [{"group": 6, "level": 0}, {"group": 3, "level": 255}]
        await _data(
            client,
            _SCENES,
            node_id=7,
            channel=1,
            scenes=[{"scene": 4, "levels": levels}],
        )
    assert editor.gateway.sent == [
        ("groups", 1, {1: (1, 6)}),
        ("scenes", 1, {4: {3: 255, 6: 0}}),
    ]
    assert editor.saved == [(1, {1: 6}, []), (1, {}, [4])]


async def test_a_list_that_contradicts_itself_is_refused(editor: _Editor) -> None:
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7)
        twice = [{"slot": 1, "group": 6}, {"slot": 1, "group": 7}]
        await _error(client, _GROUPS, "slot 1 is listed twice", node_id=7, groups=twice)
        one = {"group": 1, "level": 5}
        for scenes, reason in (
            ([{"scene": 2, "levels": [one, one]}], "group 1 is listed twice in scene"),
            ([{"scene": 2, "levels": [one]}] * 2, "scene 2 is listed twice"),
        ):
            await _error(client, _SCENES, reason, node_id=7, scenes=scenes)
    assert editor.started == 1 and not editor.gateway.sent


@pytest.mark.parametrize("installation", ["new", "post"])
async def test_after_an_installation_that_failed_the_groups_need_a_scan(
    editor: _Editor, installation: str
) -> None:
    editor.gateway.found[0] = [lamp(0, 1, 0xA2), lamp(5, 2, 0xA0)]
    change = {"groups": [{"slot": 0, "group": 6}], "node_id": 7}
    install = {"installation": installation, "node_id": 7}
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7)
        editor.gateway.failure = RuntimeError("no answer")
        await _error(client, "connection_dali_installation", "no answer", **install)
        await _error(client, _GROUPS, "scan the channel first", **change)
        found = await _data(client, "connection_dali_installation", **install)
        assert [e["slot"] for e in found["ecgs"]] == [0, 5]
        await _data(client, _GROUPS, **change)
    assert [sent[0] for sent in editor.gateway.sent] == [
        *(installation, installation, "groups")
    ]


async def test_a_replacement_that_failed_needs_a_scan(editor: _Editor) -> None:
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7)
        editor.gateway.failure = RuntimeError("no answer")
        state = await _data(client, "project_dali_replacement_state", node_id=7)
        await _error(
            client,
            "connection_dali_replace",
            "no answer",
            node_id=7,
            revision=state["revision"],
        )
        change = {"groups": [{"slot": 0, "group": 6}]}
        await _error(client, _GROUPS, "scan the channel first", node_id=7, **change)
    assert editor.gateway.sent == [("replace", 0)] and not editor.saved


async def test_a_failed_write_is_reported_and_not_saved(editor: _Editor) -> None:
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7)
        for tool, change in (
            (_GROUPS, {"groups": [{"slot": 0, "group": 6}]}),
            (_SCENES, {"scenes": [{"scene": 0, "levels": [{"group": 1, "level": 9}]}]}),
        ):
            editor.gateway.failure = ConnectionError("tunnel lost")
            await _error(client, tool, "tunnel lost", node_id=7, **change)
        assert not editor.saved
        # The scan still tells the group the lamp has.
        assert editor.gateway.lamps[0][0].group_index == 1


async def test_nothing_is_sent_without_the_bus_or_with_block_bus_writes(
    editor: _Editor,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = [
        (_GROUPS, {"groups": [{"slot": 0, "group": 6}]}),
        (_SCENES, {"scenes": [{"scene": 0, "levels": [{"group": 1, "level": 9}]}]}),
        ("connection_dali_installation", {"installation": "new"}),
        ("connection_dali_identify", {"action": "off"}),
    ]
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7)
        editor.service.block_bus_writes = True
        for tool, options in calls:
            await _error(client, tool, "Block Bus Writes", node_id=7, **options)
        editor.service._xknx = None
        for tool, options in calls:
            await _error(client, tool, "no KNX connection", node_id=7, **options)
    assert editor.started == 1 and not editor.gateway.sent and not editor.saved


async def test_a_scan_of_another_application_is_not_used(editor: _Editor) -> None:
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7)
        editor.device.app = SimpleNamespace(id="M-0083_A-0154-40-0F69-O00EF")
        change = {"groups": [{"slot": 0, "group": 6}]}
        await _error(client, _GROUPS, "scan the channel first", node_id=7, **change)


@pytest.mark.parametrize("readable", [True, False])
@pytest.mark.parametrize(
    ("tool", "change"),
    [
        (_GROUPS, {"groups": [{"slot": 0, "group": 6}]}),
        (_SCENES, {"scenes": [{"scene": 0, "levels": [{"group": 1, "level": 9}]}]}),
    ],
)
async def test_the_first_backup_keeps_the_time_control_of_the_gateway(
    editor: _Editor,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    change: dict[str, Any],
    readable: bool,
) -> None:
    """Programming the saved configuration later must not clear it."""
    read = [Template(index, mode=1) for index in range(16)]
    action = TemplateCommand(1, 6, 30, bytes((128, 0, 0, 0)), 5, 0b0011111)
    read[2] = Template(2, 2, True, groups=(1,), commands=[action])

    async def read_templates() -> list[Template]:
        if not readable:
            raise DaliCommissioningError("inconsistent template metadata received")
        return read

    on = editor.gateway.on

    def with_templates(channel: int) -> Any:
        commissioner = on(channel)
        commissioner.read_templates = read_templates
        return commissioner

    def store(_device: Any, name: str, data: bytes, **_: Any) -> None:
        editor.device.binary_data.append(SimpleNamespace(name=name, data=data))

    monkeypatch.setattr(editor.gateway, "on", with_templates)
    monkeypatch.setattr(programming_dali, "persist_dali_backup", _persist_dali_backup)
    monkeypatch.setattr(editor.project, "persist_dali_backup", store)
    monkeypatch.setattr(
        editor.project,
        "device_binary_data",
        lambda device, name: next(
            (b.data for b in device.binary_data if b.name == name), None
        ),
    )
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7)
        result = await _data(client, tool, node_id=7, **change)
    assert result["saved"] is readable
    assert len(editor.gateway.sent) == 1  # written in either case
    assert len(editor.device.binary_data) == readable
    if readable:
        plan = programming_dali.prepare_dali_configuration(editor.device).configuration
        assert plan.templates[2] == read[2]


async def test_a_client_learns_that_a_post_installation_needs_power(
    editor: _Editor,
) -> None:
    async with Client(editor.server) as client:
        (tool,) = [
            tool
            for tool in await client.list_tools()
            if tool.name == "connection_dali_installation"
        ]
    assert "all lamps must have power" in " ".join((tool.description or "").split())
