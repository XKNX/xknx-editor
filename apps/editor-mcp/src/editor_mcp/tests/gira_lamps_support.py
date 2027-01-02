"""A Gira DALI gateway whose ECGs keep the groups they got, on a real project."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from editor_mcp.context import McpContext
from editor_mcp.tests.gira_dali_support import _bind_programmer, _FakeGiraProgrammer
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.device import Device
from xknxeditor.app.gira_dali import (
    edit_ecg_groups,
    move_or_swap_project_ecg,
    read_ecg_names,
    read_line_config,
    read_project_line,
    remove_project_ecg,
    save_project_line,
)
from xknxeditor.app.plugins.project.tests.gira_dali_support import _gateway_app
from xknxeditor.dali.gira import GiraDaliProjectLine, build_project_line
from xknxeditor.dali.gira_codecs import (
    decode_group_assignments,
    decode_long_addresses,
    encode_device_types_table,
    encode_group_assignments,
    encode_long_addresses,
)
from xknxeditor.dali.gira_model import (
    PID_COMMISSIONING,
    PID_CONTROL_DEVICE_ADDRESSES,
    PID_DEVICETYPES,
    PID_DEVICETYPES_SUBINFO,
    PID_EVG_ADDRESSES,
    PID_EVG_GROUP_ASSIGNMENTS,
    PID_PROJECT_DEVICE_ID,
    UNASSIGNED_LONG_ADDRESS,
    GiraCommissioningCommand,
)

LAMP_A, LAMP_B, LAMP_C = 0x111111, 0x222222, 0x333333
Groups = Mapping[int, tuple[int, ...]]


def address_table(lamps: Mapping[int, int]) -> bytes:
    """The long addresses of ``lamps``, by short address."""
    return encode_long_addresses(
        [lamps.get(sa, UNASSIGNED_LONG_ADDRESS) for sa in range(64)]
    )


class LampGateway(_FakeGiraProgrammer):
    """Each ECG keeps the groups the gateway last told it (command 3), which the gateway's own
    table does not show. Programming short addresses leaves the group table as it is; whether a
    real gateway does that is not known."""

    def __init__(self, lamps: Mapping[int, int], groups: Groups) -> None:
        super().__init__()
        types = encode_device_types_table(
            [[6] if sa in lamps else [] for sa in range(64)]
        )
        subinfo = encode_device_types_table(
            [[0] if sa in lamps else [] for sa in range(64)]
        )
        for pid, table, size in (
            (PID_EVG_ADDRESSES, address_table(lamps), 3),
            (PID_EVG_GROUP_ASSIGNMENTS, encode_group_assignments(groups), 8),
            (PID_DEVICETYPES, types, 10),
            (PID_DEVICETYPES_SUBINFO, subinfo, 10),
            (PID_CONTROL_DEVICE_ADDRESSES, address_table({}), 3),
        ):
            self._tables[11, pid] = (table, size)
        self.lamp_groups = {lamp: self.groups_at(sa) for sa, lamp in lamps.items()}
        # The addresses a search gives the ECGs.
        self.after_search: Mapping[int, int] | None = None
        # Called with each command, before the gateway carries it out.
        self.on_command: Callable[[int], None] = lambda command: None

    def table(self, pid: int) -> bytes:
        return self._tables[11, pid][0]

    def groups_at(self, sa: int) -> tuple[int, ...]:
        groups = decode_group_assignments(self.table(PID_EVG_GROUP_ASSIGNMENTS))
        return tuple(number for number, members in groups.items() if sa in members)

    async def write_property(
        self, object_index: int, property_id: int, data: bytes, **options: Any
    ) -> bytes:
        if property_id == PID_COMMISSIONING:
            self.on_command(data[0])
        answer = await super().write_property(
            object_index, property_id, data, **options
        )
        if property_id != PID_COMMISSIONING:
            return answer
        if data[0] == GiraCommissioningCommand.UPDATE_GROUP_ASSIGNMENTS:
            for sa, lamp in enumerate(
                decode_long_addresses(self.table(PID_EVG_ADDRESSES))
            ):
                if lamp != UNASSIGNED_LONG_ADDRESS and data[1] in (255, sa + 1):
                    self.lamp_groups[lamp] = self.groups_at(sa)
        elif (
            data[0] == GiraCommissioningCommand.SEARCH_DALI_EVGS
            and self.after_search is not None
        ):
            self._tables[11, PID_EVG_ADDRESSES] = (address_table(self.after_search), 3)
        return answer

    @property
    def wrote_tables(self) -> bool:
        return any(write[1] != PID_COMMISSIONING for write in self.writes)


class Gira:
    """The project, its gateway, and MCP on both."""

    def __init__(self, ctx: McpContext, node_id: int, gateway: LampGateway) -> None:
        self.ctx = ctx
        self.node_id = node_id
        self.gateway = gateway

    def _device(self) -> Device:
        device = self.ctx.api.project.find_device_by_node_id(self.node_id)
        assert device is not None
        return device

    def edit_groups(self, sa: int, groups: tuple[int, ...]) -> None:
        edit_ecg_groups(
            self.ctx.api.project, self._device(), 0, sa, groups, label="Edit"
        )

    def move(self, source: int, target: int) -> None:
        move_or_swap_project_ecg(
            self.ctx.api.project, self._device(), 0, source, target, label="Edit"
        )

    def remove(self, sa: int) -> None:
        remove_project_ecg(self.ctx.api.project, self._device(), 0, sa, label="Edit")

    def line(self) -> GiraDaliProjectLine:
        line = read_project_line(self._device(), 0)
        assert line is not None
        return line

    def belongings(self) -> tuple[dict[int, str], int | None]:
        """The names of the project's ECGs, and the short address of the first single device."""
        device = self._device()
        single = read_line_config(device, 0).single_devices[0]
        return read_ecg_names(device, 0), single.short_address

    def lamps(self) -> dict[int, tuple[int, tuple[int, ...]]]:
        """The project's ECGs: their short addresses and groups."""
        return {
            ecg.long_address: (ecg.short_address, ecg.groups)
            for ecg in self.line().ecgs
        }


@contextmanager
def gira_project(
    tmp_path: Path, lamps: Mapping[int, int], groups: Groups
) -> Iterator[Gira]:
    """A project that has what its gateway has."""
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "gira.xknx")
    try:
        node_id = project.add_device("P", "HP", "Gateway", _gateway_app())
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        gateway = LampGateway(lamps, groups)
        line = build_project_line(
            0,
            project_id_raw=gateway.table(PID_PROJECT_DEVICE_ID),
            long_addresses_raw=gateway.table(PID_EVG_ADDRESSES),
            groups_raw=gateway.table(PID_EVG_GROUP_ASSIGNMENTS),
            device_types_raw=gateway.table(PID_DEVICETYPES),
            device_subinfo_raw=gateway.table(PID_DEVICETYPES_SUBINFO),
        )
        save_project_line(project, device, line, label="Setup")
        _bind_programmer(ctx, gateway)
        yield Gira(ctx, node_id, gateway)
    finally:
        project.close()
