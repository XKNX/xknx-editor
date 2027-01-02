"""Groups reach the ECGs they were planned for, or none, and the project keeps what was changed in
it meanwhile."""

from __future__ import annotations

from pathlib import Path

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
from xknxeditor.dali.gira_model import (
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


async def test_groups_changed_during_the_programming_stay(tmp_path: Path) -> None:
    with gira_project(tmp_path, {0: LAMP_A, 1: LAMP_B}, {1: (0,), 2: (1,)}) as gira:

        def change(command: int) -> None:
            if command == GiraCommissioningCommand.UPDATE_GROUP_ASSIGNMENTS:
                gira.edit_groups(1, (5,))

        gira.gateway.on_command = change
        async with Client(build_server(gira.ctx)) as client:
            result = await _data(client, _PROGRAM, node_id=gira.node_id)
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
