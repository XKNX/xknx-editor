"""Groups reach the ECGs they were planned for, or none, and the project keeps what was changed in
it meanwhile."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.gira_lamps_support import (
    LAMP_A,
    LAMP_B,
    LAMP_C,
    gira_project,
)
from editor_mcp.tests.server_support import _data
from editor_mcp.tests.structure_support import _error
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.tests.gira_bus import LockProgrammer, command_timeouts, gira_bus
from xknxeditor.dali.gira_model import (
    PID_COMMISSIONING,
    PID_EVG_ADDRESSES,
    PID_PROJECT_DEVICE_ID,
    GiraCommissioningCommand,
)

_EDIT = "project_gira_dali_edit"
_PROGRAM = "connection_gira_dali_program"
_SEARCH = "connection_gira_dali_search"


async def test_groups_are_refused_after_a_search_not_taken_over(tmp_path: Path) -> None:
    with gira_project(tmp_path, {0: LAMP_A, 1: LAMP_B}, {1: (0,), 2: (1,)}) as gira:
        gira.gateway.after_search = {0: LAMP_B, 1: LAMP_A}
        planned = gira.lamps()
        async with Client(build_server(gira.ctx)) as client:
            await _data(client, _SEARCH, node_id=gira.node_id)
            await _error(
                client, _PROGRAM, "other short addresses", node_id=gira.node_id
            )
            assert not gira.gateway.wrote_tables
            assert gira.ctx.api.project.dali_lamps.tables_version(gira.node_id, 0) == 0
            assert gira.lamps() == planned
            assert gira.gateway.lamp_groups == {LAMP_A: (1,), LAMP_B: (2,)}
            # What the message says helps.
            await _data(client, _PROGRAM, node_id=gira.node_id, mode="all")
            result = await _data(client, _PROGRAM, node_id=gira.node_id)
        assert result["diff"]["in_sync"]
        assert gira.lamps() == planned
        assert gira.gateway.lamp_groups == {LAMP_A: (1,), LAMP_B: (2,)}


async def test_groups_are_refused_after_a_move_not_programmed(tmp_path: Path) -> None:
    with gira_project(tmp_path, {0: LAMP_A}, {1: (0,)}) as gira:
        async with Client(build_server(gira.ctx)) as client:
            await _data(
                client,
                _EDIT,
                node_id=gira.node_id,
                action="move_or_swap_ecg",
                short_address=0,
                target_short_address=7,
            )
            await _error(client, _PROGRAM, "addresses: 7", node_id=gira.node_id)
        assert not gira.gateway.wrote_tables
        assert gira.lamps() == {LAMP_A: (7, (1,))}


async def test_groups_are_refused_for_an_ecg_the_gateway_lost(tmp_path: Path) -> None:
    with gira_project(tmp_path, {0: LAMP_A, 1: LAMP_B}, {1: (0, 1)}) as gira:
        gira.gateway.after_search = {0: LAMP_A}
        planned = gira.lamps()
        async with Client(build_server(gira.ctx)) as client:
            await _data(client, _SEARCH, node_id=gira.node_id)
            await _error(client, _PROGRAM, "does not know", node_id=gira.node_id)
            assert gira.lamps() == planned
            # The other one can still get its groups, and this one stays in the project.
            gira.edit_groups(0, (2,))
            await _data(client, _PROGRAM, node_id=gira.node_id, short_address=0)
        assert gira.gateway.lamp_groups[LAMP_A] == (2,)
        assert gira.lamps() == {**planned, LAMP_A: (0, (2,))}


async def test_an_ecg_without_groups_stays_when_the_gateway_lost_it(
    tmp_path: Path,
) -> None:
    """Such as one of a single device."""
    with gira_project(tmp_path, {0: LAMP_A, 1: LAMP_B}, {1: (0,)}) as gira:
        gira.gateway.after_search = {0: LAMP_A}
        planned = gira.lamps()
        async with Client(build_server(gira.ctx)) as client:
            await _data(client, _SEARCH, node_id=gira.node_id)
            result = await _data(client, _PROGRAM, node_id=gira.node_id)
        assert gira.lamps() == planned
        assert gira.line().project_id.raw == gira.gateway.table(PID_PROJECT_DEVICE_ID)
        assert not result["diff"]["in_sync"]


async def test_the_groups_of_one_ecg_bring_no_others_into_the_project(
    tmp_path: Path,
) -> None:
    """Another ECG in the place of the second one would get its groups with the next download."""
    with gira_project(tmp_path, {0: LAMP_A, 1: LAMP_B}, {1: (0,), 2: (1,)}) as gira:
        gira.gateway.after_search = {0: LAMP_A, 1: LAMP_C}
        planned = gira.lamps()
        async with Client(build_server(gira.ctx)) as client:
            await _data(client, _SEARCH, node_id=gira.node_id)
            await _data(client, _PROGRAM, node_id=gira.node_id, short_address=0)
            assert gira.lamps() == planned
            await _error(client, _PROGRAM, "does not know", node_id=gira.node_id)


async def test_a_new_ecg_gets_groups_before_it_is_taken_over(tmp_path: Path) -> None:
    with gira_project(tmp_path, {0: LAMP_A}, {1: (0,)}) as gira:
        gira.gateway.after_search = {0: LAMP_A, 1: LAMP_C}
        async with Client(build_server(gira.ctx)) as client:
            await _data(client, _SEARCH, node_id=gira.node_id, partial=True)
            await _data(
                client,
                _EDIT,
                node_id=gira.node_id,
                action="set_ecg_groups",
                short_address=1,
                groups=[2],
            )
            result = await _data(client, _PROGRAM, node_id=gira.node_id)
        assert result["diff"]["in_sync"]
        assert gira.gateway.lamp_groups == {LAMP_A: (1,), LAMP_C: (2,)}
        assert gira.lamps() == {LAMP_A: (0, (1,)), LAMP_C: (1, (2,))}


async def test_the_groups_of_one_ecg_leave_the_others_alone(tmp_path: Path) -> None:
    with gira_project(tmp_path, {0: LAMP_A, 1: LAMP_B}, {3: (1,)}) as gira:
        async with Client(build_server(gira.ctx)) as client:
            for sa, group in ((0, 1), (1, 2)):
                await _data(
                    client,
                    _EDIT,
                    node_id=gira.node_id,
                    action="set_ecg_groups",
                    short_address=sa,
                    groups=[group],
                )
            result = await _data(
                client, _PROGRAM, node_id=gira.node_id, short_address=0
            )
            assert gira.gateway.lamp_groups == {LAMP_A: (1,), LAMP_B: (3,)}
            # The project keeps what it has for the other one, and that it differs is told.
            assert gira.lamps() == {LAMP_A: (0, (1,)), LAMP_B: (1, (2,))}
            assert not result["diff"]["in_sync"]
            result = await _data(client, _PROGRAM, node_id=gira.node_id)
        assert result["diff"]["in_sync"]
        assert gira.gateway.lamp_groups == {LAMP_A: (1,), LAMP_B: (2,)}


@pytest.mark.parametrize("mode", ["short_addresses", "all"])
async def test_the_project_keeps_the_groups_of_ecgs_that_changed_places(
    tmp_path: Path, mode: str
) -> None:
    with gira_project(tmp_path, {0: LAMP_A, 1: LAMP_B}, {1: (0,), 2: (1,)}) as gira:
        async with Client(build_server(gira.ctx)) as client:
            await _data(
                client,
                _EDIT,
                node_id=gira.node_id,
                action="move_or_swap_ecg",
                short_address=0,
                target_short_address=1,
            )
            planned = gira.lamps()
            assert planned == {LAMP_A: (1, (1,)), LAMP_B: (0, (2,))}
            result = await _data(client, _PROGRAM, node_id=gira.node_id, mode=mode)
            assert gira.lamps() == planned
            # The gateway of this test still has the groups at their old places.
            assert result["diff"]["in_sync"] is (mode == "all")
            result = await _data(client, _PROGRAM, node_id=gira.node_id)
        assert result["diff"]["in_sync"]
        assert gira.gateway.lamp_groups == {LAMP_A: (1,), LAMP_B: (2,)}


@pytest.mark.parametrize("mode", ["groups", "all"])
async def test_groups_changed_during_the_programming_stay(
    tmp_path: Path, mode: str
) -> None:
    with gira_project(tmp_path, {0: LAMP_A, 1: LAMP_B}, {1: (0,), 2: (1,)}) as gira:

        def change(command: int) -> None:
            if command == GiraCommissioningCommand.UPDATE_GROUP_ASSIGNMENTS:
                gira.edit_groups(1, (5,))

        gira.gateway.on_command = change
        async with Client(build_server(gira.ctx)) as client:
            result = await _data(client, _PROGRAM, node_id=gira.node_id, mode=mode)
        assert gira.lamps() == {LAMP_A: (0, (1,)), LAMP_B: (1, (5,))}
        assert gira.line().project_id.raw == gira.gateway.table(PID_PROJECT_DEVICE_ID)
        assert not result["diff"]["in_sync"]


async def test_an_ecg_removed_during_the_programming_stays_removed(
    tmp_path: Path,
) -> None:
    with gira_project(tmp_path, {0: LAMP_A, 1: LAMP_B}, {1: (0, 1)}) as gira:

        def remove(command: int) -> None:
            if command == GiraCommissioningCommand.UPDATE_GROUP_ASSIGNMENTS:
                gira.remove(1)

        gira.gateway.on_command = remove
        async with Client(build_server(gira.ctx)) as client:
            await _data(client, _PROGRAM, node_id=gira.node_id)
        assert gira.lamps() == {LAMP_A: (0, (1,))}


async def test_a_move_during_the_programming_of_groups_stays(tmp_path: Path) -> None:
    with gira_project(tmp_path, {0: LAMP_A}, {1: (0,)}) as gira:

        def move(command: int) -> None:
            if command == GiraCommissioningCommand.UPDATE_GROUP_ASSIGNMENTS:
                gira.move(0, 7)

        gira.gateway.on_command = move
        async with Client(build_server(gira.ctx)) as client:
            result = await _data(client, _PROGRAM, node_id=gira.node_id)
        assert gira.lamps() == {LAMP_A: (7, (1,))}
        assert gira.line().project_id.raw == gira.gateway.table(PID_PROJECT_DEVICE_ID)
        assert not result["diff"]["in_sync"]


@pytest.mark.parametrize("mode", ["short_addresses", "all"])
async def test_an_undo_while_the_places_are_programmed(
    tmp_path: Path, mode: str
) -> None:
    """The gateway has the new ones by then, so the project takes them over with all that
    belongs to the ECGs."""
    with gira_project(tmp_path, {0: LAMP_A}, {1: (0,)}) as gira:
        assert gira.belongings() == ({0: "Mirror"}, 0)
        gira.move(0, 5)
        planned = gira.lamps(), gira.belongings()
        assert planned == ({LAMP_A: (5, (1,))}, ({5: "Mirror"}, 5))

        def undo(command: int) -> None:
            if command == GiraCommissioningCommand.UPDATE_SHORT_ADDRESSES:
                assert gira.ctx.api.project.undo()
                assert gira.belongings() == ({0: "Mirror"}, 0)

        gira.gateway.on_command = undo
        async with Client(build_server(gira.ctx)) as client:
            await _data(client, _PROGRAM, node_id=gira.node_id, mode=mode)
        assert (gira.lamps(), gira.belongings()) == planned
        assert gira.line().groups == {1: (5,)}
        # All of it is one undo step.
        assert gira.ctx.api.project.undo()
        assert (gira.lamps(), gira.belongings()) == (
            {LAMP_A: (0, (1,))},
            ({0: "Mirror"}, 0),
        )


@pytest.mark.parametrize("change", ["project", "address"])
@pytest.mark.parametrize(
    ("tool", "options"),
    [
        (_PROGRAM, {}),
        (_SEARCH, {"sync_to_project": True}),
        ("connection_gira_dali_sync", {}),
    ],
)
async def test_a_result_is_not_saved_for_another_gateway(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    options: dict[str, Any],
    change: str,
) -> None:
    with gira_project(tmp_path, {0: LAMP_A}, {1: (0,)}) as gira:
        project = gira.ctx.api.project
        run = gira.ctx.api.connection.run_gira_dali

        def then_change(device: Device, op: Any, *, writes: bool) -> Any:
            future = run(device, op, writes=writes)
            if change == "project":
                # The device has the same node id in the other one.
                monkeypatch.setattr(project, "_generation", project.generation + 1)
            else:
                assert project.set_device_individual_address(
                    device.node_id, device.individual_address, "1.1.99"
                )
            return future

        monkeypatch.setattr(gira.ctx.api.connection, "run_gira_dali", then_change)
        gira.gateway.after_search = {3: LAMP_C}
        gira.edit_groups(0, (4,))
        before = gira.line()
        async with Client(build_server(gira.ctx)) as client:
            await _error(
                client, tool, "changed meanwhile", node_id=gira.node_id, **options
            )
        assert gira.line() == before


async def test_a_result_is_not_saved_after_a_later_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with gira_project(tmp_path, {0: LAMP_A}, {1: (0,)}) as gira:
        run = gira.ctx.api.connection.run_gira_dali

        def then_search(device: Device, op: Any, *, writes: bool) -> Any:
            future = run(device, op, writes=writes)
            gira.ctx.api.project.dali_lamps.changed(gira.node_id, 0)
            return future

        monkeypatch.setattr(gira.ctx.api.connection, "run_gira_dali", then_search)
        before = gira.line()
        async with Client(build_server(gira.ctx)) as client:
            await _error(client, _PROGRAM, "new addresses", node_id=gira.node_id)
        assert gira.line() == before


@pytest.mark.parametrize("queued", [True, False])
@pytest.mark.parametrize(
    ("tool", "options"),
    [(_PROGRAM, {"mode": "all"}), ("connection_gira_dali_reset", {"target": "groups"})],
)
async def test_nothing_reaches_a_gateway_changed_since_it_was_prepared(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    options: dict[str, Any],
    queued: bool,
) -> None:
    with gira_project(tmp_path, {0: LAMP_A}, {1: (0,)}) as gira:
        project = gira.ctx.api.project
        started: list[str] = []
        if queued:
            gira.ctx.api.queue_action = lambda *_, **__: started.append("queue")  # type: ignore[assignment,func-returns-value]
        reach = gira.ctx.api.connection.can_reach_bus

        def changed() -> bool:
            """Asked between the preparation and the start."""
            device = project.find_device_by_node_id(gira.node_id)
            assert device is not None
            if device.individual_address != "1.1.99":
                assert project.set_device_individual_address(
                    gira.node_id, device.individual_address, "1.1.99"
                )
            return reach()

        monkeypatch.setattr(gira.ctx.api.connection, "can_reach_bus", changed)
        async with Client(build_server(gira.ctx)) as client:
            await _error(
                client, tool, "changed meanwhile", node_id=gira.node_id, **options
            )
        assert not started and not gira.gateway.writes


@pytest.mark.parametrize(
    ("tool", "options"),
    [
        ("connection_gira_dali_scan", {}),
        (_SEARCH, {}),
        (_PROGRAM, {}),
        ("connection_gira_dali_reset", {"target": "groups"}),
    ],
)
async def test_nothing_reaches_a_gateway_changed_while_the_connection_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, options: dict[str, Any]
) -> None:
    with gira_project(tmp_path, {0: LAMP_A}, {1: (0,)}) as gira:
        project, service = gira.ctx.api.project, gira.ctx.api.connection
        monkeypatch.delattr(service, "run_gira_dali")  # the real one

        def opens() -> Future[None]:
            device = project.find_device_by_node_id(gira.node_id)
            assert device is not None
            assert project.set_device_individual_address(
                gira.node_id, device.individual_address, "1.1.99"
            )
            opening: Future[None] = Future()
            opening.set_result(None)
            return opening

        connector = MagicMock()
        connector.submit.side_effect = lambda fn: fn()
        connector.open.side_effect = opens
        service.operation_connector = connector
        read = AsyncMock(side_effect=gira.gateway.read_property)
        monkeypatch.setattr(gira.gateway, "read_property", read)
        programmer = LockProgrammer(gira.gateway, "ends", releases=True)
        with gira_bus(monkeypatch, service, programmer):
            async with Client(build_server(gira.ctx)) as client:
                await _error(
                    client, tool, S.DEVICE_CHANGED, node_id=gira.node_id, **options
                )
        connector.open.assert_called_once()
        read.assert_not_awaited()
        assert not gira.gateway.writes


@pytest.mark.parametrize(
    ("tool", "options", "commands"),
    [
        (_SEARCH, {"compatibility": True, "adapt_brightness": False}, ["01030000"]),
        (_SEARCH, {"adapt_brightness": True, "partial": False}, ["01040000"]),
        (_SEARCH, {"sensors": True}, ["09010000"]),
        (_PROGRAM, {"mode": "groups"}, ["03ff0000"]),
        (
            _PROGRAM,
            {"mode": "all", "compatibility": True},
            ["04ff0100", "03ff0000"],
        ),
        ("connection_gira_dali_reset", {"target": "groups"}, ["02000000"]),
        ("connection_gira_dali_reset", {"target": "evgs"}, ["05000000"]),
        ("connection_gira_dali_reset", {"target": "control_devices"}, ["0b000000"]),
    ],
)
async def test_the_arguments_reach_the_gateway(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    options: dict[str, Any],
    commands: list[str],
) -> None:
    timeouts = command_timeouts(monkeypatch)
    with gira_project(tmp_path, {0: LAMP_A}, {1: (0,)}) as gira:
        async with Client(build_server(gira.ctx)) as client:
            await _data(client, tool, node_id=gira.node_id, timeout=600, **options)
        assert [
            data.hex()
            for _, pid, _, data in gira.gateway.writes
            if pid == PID_COMMISSIONING and data[0] != GiraCommissioningCommand.LOCK
        ] == commands
    assert timeouts == [600] * len(commands)


async def test_two_ecgs_with_one_long_address_do_not_stop_the_editor(
    tmp_path: Path,
) -> None:
    """A table like that is damaged, but it has to be read, and saving it has to end."""
    with gira_project(tmp_path, {0: LAMP_A, 1: LAMP_A, 2: LAMP_B}, {1: (0,)}) as gira:
        before = gira.line()
        gira.move(0, 2)

        def undo(command: int) -> None:
            if command == GiraCommissioningCommand.UPDATE_SHORT_ADDRESSES:
                assert gira.ctx.api.project.undo()
                assert gira.line() == before

        gira.gateway.on_command = undo
        async with Client(build_server(gira.ctx)) as client:
            await _data(client, _PROGRAM, node_id=gira.node_id, mode="all")
        assert gira.line().long_addresses_raw == gira.gateway.table(PID_EVG_ADDRESSES)
