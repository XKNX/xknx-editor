"""The Carel Modbus-KNX gateway as its Carel tab shows it: the general settings, the datapoints
with their group objects, the string tables and the imported variables, and their changes."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from editor_mcp.context import HostPath, McpContext, make_tool, require_project
from editor_mcp.tools.project import require_device
from xknxeditor.app.plugins.project.service_mixins.carel import (
    CarelConfirmation,
    CarelState,
    knx_type_token,
)
from xknxeditor.vendor.carel import gateway, rules
from xknxeditor.vendor.carel.files import CROSSTABLES, parse_2cf, read_variable_files

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.vendor.carel.gateway import DataPoint

_MODBUS_TYPES = ("coil", "discrete_input", "holding_register", "input_register")
_VALUE_TYPES = ("boolean", "signed", "unsigned", "float")
_GENERAL = {
    "slave_address": gateway.SLAVE_ADDRESS,
    "baud": gateway.BAUD,
    "max_coils": gateway.MAX_COILS,
    "max_registers": gateway.MAX_REGISTERS,
    "transmission_delay": gateway.TRANSMISSION_DELAY,
    "telegrams_per_second": gateway.TELEGRAMS_PER_SECOND,
}
_CROSSTABLES = "; ".join(f"{n}: {c[3]}" for n, c in enumerate(CROSSTABLES, 1))


def confirmation_message(question: CarelConfirmation) -> str:
    return (
        f"{question.message} Nothing was changed. To confirm, send the same call again with "
        "confirm: true."
    )


def _name(names: tuple[str, ...], index: int) -> str | int:
    return names[index] if 0 <= index < len(names) else index


def datapoint_dict(point: DataPoint, override: str | None) -> dict[str, Any]:
    """A datapoint with the settings its detail view shows for it."""
    found: dict[str, Any] = {
        "number": point.number,
        "varname": point.varname,
        "name": point.name,
        "description": point.description,
        "modbus_type": _name(_MODBUS_TYPES, point.modbus),
        "value_type": _name(_VALUE_TYPES, point.value_kind),
        "address_read": point.address_read,
        "address_write": point.address_write,
    }
    if rules.is_register(point.modbus):
        found["registers"] = point.registers
        found["bit_position"] = point.bit_position
        found["num_bits"] = point.num_bits
    if point.endianness_choices:
        found["endianness"] = point.endianness
        found["endianness_choices"] = list(point.endianness_choices)
    found["knx_type"] = point.knx_type
    found["datapoint_type"] = knx_type_token(point.knx_type, override)
    if point.knx_type == 1:
        if rules.is_register(point.modbus):
            found["truth_value"] = point.truth_value
        found["invert"] = point.invert
    else:
        found["factor"] = point.factor
        found["offset"] = point.offset
        found["rounding"] = point.rounding
    if point.knx_type == 16:
        found["string_table"] = (
            None
            if point.string_table == rules.NO_STRING_TABLE
            else point.string_table + 1
        )
    found["send_condition"] = point.send_condition
    found["send_conditions"] = list(rules.send_conditions(point.knx_type))
    if point.send_condition == rules.ON_DIFFERENCE:
        found["difference"] = rules.difference_text(point.difference)
    found["cyclic"] = point.cyclic
    if point.cyclic:
        found["interval"] = point.interval
    found["skip_for_reading"] = point.skip
    found["next_connected_object"] = point.next_object
    return found


def state_dict(state: CarelState, variable_filter: str, limit: int) -> dict[str, Any]:
    general = state.general
    variables = state.catalogue.variables
    descriptions = state.descriptions
    needle = variable_filter.strip().casefold()
    listed = [
        {
            "variable": i,
            "mnemonic": v.mnemonic,
            "description": descriptions[i],
            "modbus_type": (
                None if (kind := rules.modbus_type(v)) is None else _MODBUS_TYPES[kind]
            ),
            "address_read": v.index,
            "address_write": v.index_write,
            "dimension": v.dimension,
        }
        for i, v in enumerate(variables or ())
        if not needle
        or needle in v.mnemonic.casefold()
        or needle in descriptions[i].casefold()
    ]
    return {
        "objects": state.count,
        "general": {
            "slave_address": general.slave_address,
            "baud": general.baud * 100,
            "max_coils": general.max_coils,
            "max_registers": general.max_registers,
            "transmission_delay": general.transmission_delay,
            "telegrams_per_second": general.telegrams_per_second,
            "crosstable": general.crosstable or None,
        },
        "datapoints": [
            datapoint_dict(p, state.datapoint_types.get(p.number))
            for p in state.datapoints
        ],
        "string_tables": [
            {
                "table": t.index + 1,
                "name": t.name,
                "entries": [
                    {"entry": e + 1, "value": t.values[e], "text": t.texts[e]}
                    for e in range(t.count)
                ],
            }
            for t in state.tables
        ],
        "imported": variables is not None,
        "variable_count": len(variables or ()),
        "variables": listed[: max(limit, 0)],
    }


def _field_value(field: str, value: object) -> str:
    if field == "string_table":
        if value is None:
            return str(rules.NO_STRING_TABLE)
        if isinstance(value, bool):
            raise ValueError("string_table is a table from 1 to 8 or null")
        return str(_table(value))
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def _general(setting: str, value: int) -> tuple[str, int]:
    k = _GENERAL.get(setting)
    if k is None:
        raise ValueError(f"Unknown setting {setting!r}; one of {', '.join(_GENERAL)}")
    if k == gateway.BAUD:
        if value % 100:
            raise ValueError(f"{value} is not a baud rate of the gateway")
        value //= 100
    return k, value


def _table(value: object) -> int:
    table = int(str(value))
    if not 1 <= table <= rules.STRING_TABLES:
        raise ValueError(f"The gateway has string tables 1 to {rules.STRING_TABLES}")
    return table - 1


def _optional_int(value: object) -> int | None:
    return None if value is None else int(str(value))


def _optional_str(value: object) -> str | None:
    return None if value is None else str(value)


# What each action of edit takes besides the device.
ACTION_PARAMS: dict[str, tuple[str, ...]] = {
    action: (*params, "confirm")
    for action, params in {
        "add": ("variable",),
        "delete": ("number",),
        "set_knx_type": ("number", "datapoint_type"),
        "set": ("number", "field", "value"),
        "set_general": ("setting", "value"),
        "set_table": ("table", "name", "count"),
        "set_entry": ("table", "entry", "value", "text"),
    }.items()
}


def edit(
    project: ProjectService, node_id: int, action: str, p: Mapping[str, Any]
) -> dict[str, Any]:
    """One change of the gateway as the tool of the same name makes it; a question fails
    with :class:`CarelConfirmation` unless ``p`` has confirm: true."""
    confirmed = p.get("confirm", False) is True
    if action == "add":
        return {"number": project.carel_add(node_id, int(p["variable"]))}
    if action == "delete":
        project.carel_delete(node_id, int(p["number"]), confirmed=confirmed)
    elif action == "set_knx_type":
        project.carel_set_knx_type(
            node_id, int(p["number"]), str(p["datapoint_type"]), confirmed=confirmed
        )
    elif action == "set":
        field = str(p["field"])
        project.carel_set(
            node_id, int(p["number"]), field, _field_value(field, p["value"])
        )
    elif action == "set_general":
        project.carel_set_general(
            node_id, *_general(str(p["setting"]), int(p["value"]))
        )
    elif action == "set_table":
        project.carel_set_table(
            node_id,
            _table(p["table"]),
            name=_optional_str(p.get("name")),
            count=_optional_int(p.get("count")),
        )
    elif action == "set_entry":
        project.carel_set_entry(
            node_id,
            _table(p["table"]),
            int(p["entry"]) - 1,
            value=_optional_int(p.get("value")),
            text=_optional_str(p.get("text")),
        )
    else:
        raise ValueError(f"Unknown Carel action {action!r}")
    return {}


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    def change(
        action: str,
        node_id: int | None,
        device_address: str | None,
        **args: Any,
    ) -> dict[str, Any]:
        require_project(ctx)

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            return edit(project, device.node_id, action, args)

        try:
            return ctx.run_locked(apply)
        except CarelConfirmation as question:
            raise ToolError(confirmation_message(question)) from question

    @tool("read")
    def project_carel(
        node_id: int | None = None,
        device_address: str | None = None,
        variable_filter: str = "",
        variable_limit: int = 100,
    ) -> dict[str, Any]:
        """A Carel Modbus-KNX gateway's configuration as its Carel tab shows it; address the
        device by node_id OR device_address. Returns {objects (the gateway's group objects),
        general {slave_address, baud (in baud), max_coils, max_registers, transmission_delay,
        telegrams_per_second, crosstable (1..5 or null)}, datapoints [{number (its group
        object), varname, name, description, modbus_type, value_type, address_read,
        address_write, registers/bit_position/num_bits (registers), endianness and
        endianness_choices (0 big, 1 little, 2 big swapped, 3 little swapped; one register
        offers 0 and 2), knx_type, datapoint_type (DPT-9, DPST-5-1), invert (knx_type 1)
        with truth_value (knx_type 1 registers) or factor (A), offset (B) and rounding (0 to nearest, 1 down, 2 up,
        3 towards zero, 4 away from zero), string_table (knx_type 16: 1..8 or null),
        send_condition (0 none, 1 on change, 2 on difference) and send_conditions offered,
        difference (send_condition 2), cyclic, interval (cyclic), skip_for_reading,
        next_connected_object (how the gateway chains its Modbus reads; read-only)}],
        string_tables [{table (1..8), name, entries [{entry (1..16), value, text}]}],
        imported (a variable file is imported), variable_count, variables [{variable (index
        for project_carel_add), mnemonic, description, modbus_type (null: the gateway cannot
        use it), address_read, address_write, dimension}]}. variables lists at most
        variable_limit, sorted as imported; variable_filter matches mnemonic or description."""
        require_project(ctx)

        def read() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            return state_dict(
                project.carel(device.node_id), variable_filter, variable_limit
            )

        return ctx.run_locked(read)

    @tool("destructive", edits_project=True)
    def project_carel_import(
        path: HostPath,
        crosstable: int | None = None,
        translations_path: HostPath | None = None,
        confirm: bool = False,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Import a Carel variable file (.2cf) at path on the editor's computer into a gateway,
        as Import 2CF… does; address the device by node_id OR device_address. The translations
        are translations_path (.2ct), else the .2ct of the same name beside the file (without
        one the descriptions are the variable names). Every datapoint is deleted, with its
        group object's links: with datapoints the call fails asking for confirm: true. A file
        whose header asks for a crosstable needs crosstable, which moves the addresses of its
        integer variables (I) into the controller's range: 1 D:1-199;A:1-127;I:1-127 ->
        I:129-255, 2 D:1-207;A:1-207;I:1-207 -> I:209-415, 3 D:1-2048;A:1-5000;I:1-5000 ->
        I:5002-10001, 4 D:1-2048;A:1-127;I:1-10000 -> I:129-10128, 5
        D:1-2048;A:1-5000;I:1-10000 -> I:5002-15001. One undo step, no bus access. Browser
        uploads are paths in the server's file folder. Returns {variables (the number
        imported), crosstable}."""
        require_project(ctx)
        paths = [Path(path)]
        if translations_path:
            paths.append(Path(translations_path))
        variables_file, translations = read_variable_files(paths)
        if parse_2cf(variables_file).asks_crosstable and crosstable is None:
            raise ToolError(
                f"The file asks for a crosstable: send crosstable, {_CROSSTABLES}"
            )

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            count = project.carel_import(
                device.node_id,
                variables_file,
                translations,
                crosstable,
                confirmed=confirm,
            )
            general = project.carel(device.node_id).general
            return {"variables": count, "crosstable": general.crosstable or None}

        try:
            return ctx.run_locked(apply)
        except CarelConfirmation as question:
            raise ToolError(confirmation_message(question)) from question

    @tool("write", edits_project=True)
    def project_carel_add(
        variable: int, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Add a datapoint for an imported variable (its index in project_carel's variables)
        on the gateway's first free group object, as Add… does; its flags follow the
        variable's access. One undo step. Returns {number} (the group object's number)."""
        return change("add", node_id, device_address, variable=variable)

    @tool("destructive", edits_project=True)
    def project_carel_delete(
        number: int,
        confirm: bool = False,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Delete the datapoint on group object number, as Delete does: the later datapoints
        move down by one group object with their flags, data point types, links, priorities,
        descriptions and texts. A datapoint with links fails asking for confirm: true. One
        undo step. Returns {}."""
        return change("delete", node_id, device_address, number=number, confirm=confirm)

    @tool("destructive", edits_project=True)
    def project_carel_set_knx_type(
        number: int,
        datapoint_type: str,
        confirm: bool = False,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Set a datapoint's KNX type by a data point type of the main types 1, 2, 4, 5, 6,
        7, 8, 9, 12, 13, 14, 16, 17, 18, 20, 21, 22, 23, 27 (DPT-9, DPST-9-1; DPST-5-1 and
        DPST-5-3 are the percentage and the angle); the group object takes it. A type of
        another size switches the group object, which keeps its flags, priority, description
        and texts and loses its links: with links the call fails asking for confirm: true.
        The sending difference becomes the type's smallest, a send condition the type does
        not offer becomes 0. One undo step. Returns {}."""
        return change(
            "set_knx_type",
            node_id,
            device_address,
            number=number,
            datapoint_type=datapoint_type,
            confirm=confirm,
        )

    @tool("write", edits_project=True)
    def project_carel_set(
        number: int,
        field: str,
        value: str | int | bool | None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Set a setting of the datapoint on group object number, as its detail view does;
        field: name, description, endianness, bit_position, num_bits (registers), factor (A),
        offset (B) (decimals, at most 3 digits after the point), rounding (0..4), invert
        (knx_type 1), truth_value (knx_type 1 registers), string_table (knx_type 16: 1..8, null for none),
        send_condition (one of the datapoint's send_conditions), difference (send_condition
        2), cyclic (true/false), interval (cyclic, seconds, 1..65535). A setting the
        datapoint does not have now (one project_carel does not list for it) and values out
        of their limits are refused. One undo step. Returns {}."""
        return change(
            "set", node_id, device_address, number=number, field=field, value=value
        )

    @tool("write", edits_project=True)
    def project_carel_set_general(
        setting: str,
        value: int,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Set a general setting of the gateway: slave_address (1..247), baud (300, 600,
        1200, 2400, 4800, 9600, 19200, 38400, 57600, 76800, 115200), max_coils (1..2000) and
        max_registers (1..125) per request (the reads are chained again), transmission_delay
        (1..60 s after bus voltage recovery), telegrams_per_second (0..50, 0 unlimited). One
        undo step. Returns {}."""
        return change(
            "set_general", node_id, device_address, setting=setting, value=value
        )

    @tool("destructive", edits_project=True)
    def project_carel_set_table(
        table: int,
        name: str | None = None,
        count: int | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Rename string table (1..8) or set its number of entries (0..16): new entries get
        their number from 0 as value, fewer entries drop the values of the removed ones. One
        undo step. Returns {}."""
        return change(
            "set_table", node_id, device_address, table=table, name=name, count=count
        )

    @tool("write", edits_project=True)
    def project_carel_set_entry(
        table: int,
        entry: int,
        value: int | None = None,
        text: str | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Set the value (0..32767) or the text (at most 14 characters) of an entry (1 up to
        the table's number of entries) of string table (1..8). One undo step. Returns {}."""
        return change(
            "set_entry",
            node_id,
            device_address,
            table=table,
            entry=entry,
            value=value,
            text=text,
        )
