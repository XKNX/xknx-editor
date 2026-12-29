"""The MCP tools for the DALI commissioning (MDT, Theben) with a simulated gateway: the same
checks as in the window (``project/tests/test_dali_window.py``)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.dali_commissioning_support import _GROUPS, _SCENES, _Editor
from editor_mcp.tests.server_support import _data
from editor_mcp.tests.structure_support import _error
from xknxeditor.app import programming_dali
from xknxeditor.app.plugins.project.tests.dali_window import lamp
from xknxeditor.dali.backup_store import (
    BackupSceneItem,
    BackupStore,
    BackupTplCommand,
    dump_backup_store,
)
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.model import Template, TemplateCommand

_TEMPLATES = "connection_dali_program_templates"
_SAVED_SCENES = "connection_dali_program_saved_scenes"

_persist_dali_backup = programming_dali.persist_dali_backup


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


async def test_a_client_learns_what_programming_the_saved_data_replaces(
    editor: _Editor,
) -> None:
    async with Client(editor.server) as client:
        (tool,) = [
            tool
            for tool in await client.list_tools()
            if tool.name == "connection_dali_program_configuration"
        ]
    text = " ".join((tool.description or "").split())
    assert "what is empty in the project is deleted in the gateway" in text
    assert "connection_dali_read_scenes and connection_dali_read_templates" in text


def _saved_data(editor: _Editor, *, used: bool = True) -> None:
    store = BackupStore.defaults(individual_address="1.1.20")
    store.ecgs[8].description, store.ecgs[8].groupindex = "Hall", 5
    if used:
        store.templates[2].commands = [
            BackupTplCommand("SetValue", "30", "VFadeIn0", "07:30", "1111111")
        ]
    editor.device.binary_data = [
        SimpleNamespace(name="DaliGC16-Backup-Store.1", data=dump_backup_store(store))
    ]


async def test_a_lamp_found_becomes_a_planned_ecg(editor: _Editor) -> None:
    _saved_data(editor)
    async with Client(editor.server) as client:
        target = {"node_id": 7, "channel": 1}
        planned = await _data(client, "project_dali_planned_ecgs", **target)
        assert len(planned["ecgs"]) == 64
        assert planned["ecgs"][8] == {"ecg_number": 8, "name": "Hall", "group": 5}
        assert planned["ecgs"][9] == {"ecg_number": 9, "name": "", "group": None}
        await _data(client, "connection_dali_scan", **target)
        done = await _data(
            client, _GROUPS, groups=[{"slot": 1, "ecg_number": 8}], **target
        )
        assert done["assignments"] == [{"slot": 1, "ecg_number": 8, "group": 5}]
        # With a group of its own, and one lamp without a number.
        await _data(
            client,
            _GROUPS,
            groups=[
                {"slot": 0, "ecg_number": 8, "group": "single"},
                {"slot": 1, "ecg_number": None},
            ],
            **target,
        )
        scan = await _data(client, "connection_dali_scan", **target)
    assert [(e["slot"], e["ecg_number"], e["group"]) for e in scan["ecgs"]] == [
        (0, 8, "single"),
        (1, None, "unassigned"),
    ]
    assert editor.saved == [(1, {1: 5}, []), (1, {0: 16, 1: 32}, [])]


@pytest.mark.parametrize(
    ("groups", "reason"),
    [
        ([{"slot": 0, "ecg_number": 64}], "ecg_number must be 0-63 or null"),
        ([{"slot": 0, "ecg_number": "9"}], "ecg_number must be"),
        ([{"slot": 0, "ecg_number": True}], "ecg_number must be"),
        ([{"slot": s, "ecg_number": 9} for s in (0, 1)], "9 is listed twice"),
        ([{"slot": 0}], "group must be"),
    ],
)
async def test_a_wrong_ecg_number_is_refused(editor: _Editor, groups, reason) -> None:
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7)
        await _error(client, _GROUPS, reason, node_id=7, groups=groups)
    assert not editor.gateway.sent


async def test_the_saved_time_control_is_programmed(editor: _Editor) -> None:
    _saved_data(editor)
    target = {"node_id": 7, "channel": 1}
    async with Client(editor.server) as client:
        state = await _data(client, "project_dali_replacement_state", **target)
        await _error(client, _TEMPLATES, "revision changed", revision="x", **target)
        await _error(
            client, _TEMPLATES, "no saved time control", node_id=7, revision="x"
        )
        assert not editor.gateway.sent
        done = await _data(
            client, _TEMPLATES, revision=state["revision"], timeout=60, **target
        )
        assert done == {**target, "used": 1, "commands": 1}
        assert editor.gateway.sent == [("templates", 1, list(range(16)))]
        read = await _data(client, "connection_dali_read_templates", **target)
        assert [(t["template"], t["same"]) for t in read["templates"]] == [(2, True)]
        editor.gateway.failure = RuntimeError("no answer")
        await _error(
            client, _TEMPLATES, "no answer", revision=state["revision"], **target
        )


async def test_a_failed_call_can_be_repeated_unless_it_changed_numbers(
    editor: _Editor,
) -> None:
    async with Client(editor.server) as client:
        await _data(client, "connection_dali_scan", node_id=7)
        change = {"node_id": 7, "groups": [{"slot": 0, "group": 6}]}
        editor.gateway.failure = RuntimeError("no answer")
        await _error(client, _GROUPS, "no answer", **change)
        await _data(client, _GROUPS, **change)
        editor.gateway.failure = RuntimeError("no answer")
        number = {"node_id": 7, "groups": [{"slot": 0, "ecg_number": 9}]}
        await _error(client, _GROUPS, "no answer", **number)
        await _error(client, _GROUPS, "scan the channel first", **number)


async def test_the_saved_scenes_are_programmed(editor: _Editor) -> None:
    store = BackupStore.defaults(individual_address="1.1.20")
    store.scenes[1].items = [BackupSceneItem("Dali.DcaApp.Group", 2, value=40)]
    store.scenes[4].is_dirty = True
    editor.device.binary_data = [
        SimpleNamespace(name="DaliGC16-Backup-Store.1", data=dump_backup_store(store))
    ]
    persisted: list[str] = []
    editor.project.persist_dali_backup = lambda _d, name, _data, **_: persisted.append(
        name
    )
    target: dict[str, Any] = {"node_id": 7, "channel": 1}
    async with Client(editor.server) as client:
        state = await _data(client, "project_dali_replacement_state", **target)
        await _error(client, _SAVED_SCENES, "revision changed", revision="x", **target)
        await _error(client, _SAVED_SCENES, "no scenes", node_id=7, revision="x")
        editor.gateway.failure = RuntimeError("no answer")
        revision = state["revision"]
        await _error(client, _SAVED_SCENES, "no answer", revision=revision, **target)
        assert not persisted
        target["revision"] = revision
        for delete in ([1], [16]):
            await _error(client, _SAVED_SCENES, "not an empty", delete=delete, **target)
        done = await _data(client, _SAVED_SCENES, **target)
        del target["revision"]
        assert done == {**target, "replaced": [1], "deleted": [], "emptied": [4]}
        options = {**target, "revision": revision, "delete": [4]}
        done = await _data(client, _SAVED_SCENES, **options)
        assert done == {**target, "replaced": [1], "deleted": [4], "emptied": []}
        read = await _data(client, "connection_dali_read_scenes", **target)
    values = {s["scene"]: len(s["values"]) for s in read["scenes"]}
    assert values == {3: 1, 1: 1, 4: 0}  # scene 3 is only in the gateway, and stays
    # Scene 1 was not marked as changed, so only the second call has something to save.
    assert persisted == ["DaliGC16-Backup-Store.1"]
