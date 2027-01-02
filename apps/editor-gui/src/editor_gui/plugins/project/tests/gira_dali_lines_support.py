"""DALI lines for the Gira window: what the project holds, and lamps that tell their state."""

from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace

from editor_gui.plugins.project.strings import S
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.tests.gira_dali_window import Gateway
from xknxeditor.dali.gira import encode_ibn_b64
from xknxeditor.dali.gira_codecs import (
    encode_device_types_table,
    encode_group_assignments,
    encode_long_addresses,
)
from xknxeditor.dali.gira_model import (
    MAX_CONTROL_DEVICES_PER_LINE,
    MAX_INSTANCES_PER_CONTROL_DEVICE,
    PID_CONTROL_DEVICE_ADDRESSES,
    PID_CONTROL_DEVICE_INSTANCE_TYPES,
    PID_DEVICETYPES,
    PID_DEVICETYPES_SUBINFO,
    PID_EVG_ADDRESSES,
    PID_EVG_GROUP_ASSIGNMENTS,
    UNASSIGNED_LONG_ADDRESS,
    UNUSED_TYPE_BYTE,
    GiraFunctionState,
)

from .gira_dali_window import GiraWindow

# The device types of a lamp and what is known of each.
Types = tuple[list[int], list[int]]
COLOURS: Types = ([8], [0x82])  # DT8 with every colour


def line_tables(
    ecgs: Mapping[int, int],
    groups: dict[int, tuple[int, ...]],
    types: Mapping[int, Types] | None = None,
) -> tuple[bytes, bytes, bytes, bytes]:
    """Long addresses, groups and types of the ECGs by short address. ``types`` are those of the
    ECGs that are not DT8 with every colour."""
    of = {sa: (types or {}).get(sa, COLOURS) for sa in ecgs}
    return (
        encode_long_addresses(
            [ecgs.get(sa, UNASSIGNED_LONG_ADDRESS) for sa in range(64)]
        ),
        encode_group_assignments(groups),
        encode_device_types_table([of[sa][0] if sa in of else [] for sa in range(64)]),
        encode_device_types_table([of[sa][1] if sa in of else [] for sa in range(64)]),
    )


def set_line(
    values: dict[str, str],
    ecgs: Mapping[int, int],
    groups: dict[int, tuple[int, ...]],
    line: int = 0,
    types: Mapping[int, Types] | None = None,
) -> None:
    """Give the project these ECGs."""
    for number, table in enumerate(line_tables(ecgs, groups, types), start=2):
        values[f"R_{line}_{number}"] = encode_ibn_b64(table)


def set_bus(
    window: GiraWindow,
    ecgs: Mapping[int, int],
    groups: dict[int, tuple[int, ...]],
    types: Mapping[int, Types] | None = None,
) -> None:
    """Give the first line of the gateway these ECGs."""
    addresses, members, kinds, subinfo = line_tables(ecgs, groups, types)
    window.gateway._tables |= {  # pyright: ignore[reportPrivateUsage]
        (11, PID_EVG_ADDRESSES): (addresses, 3),
        (11, PID_EVG_GROUP_ASSIGNMENTS): (members, 8),
        (11, PID_DEVICETYPES): (kinds, 10),
        (11, PID_DEVICETYPES_SUBINFO): (subinfo, 10),
    }


def sensor_tables(sensors: Mapping[int, tuple[int, list[int]]]) -> tuple[bytes, bytes]:
    """The long addresses and the instance types of control devices, which are given by short
    address."""
    addresses = [UNASSIGNED_LONG_ADDRESS] * MAX_CONTROL_DEVICES_PER_LINE
    types = [UNUSED_TYPE_BYTE] * (
        MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE
    )
    for sa, (address, instances) in sensors.items():
        addresses[sa] = address
        first = sa * MAX_INSTANCES_PER_CONTROL_DEVICE
        types[first : first + len(instances)] = instances
    return encode_long_addresses(addresses), bytes(types)


def set_sensors(
    values: dict[str, str], sensors: Mapping[int, tuple[int, list[int]]]
) -> None:
    """Give the project these control devices."""
    for number, table in enumerate(sensor_tables(sensors), start=6):
        values[f"R_0_{number}"] = encode_ibn_b64(table)


def add_parameter(window: GiraWindow, ref: str, name: str, tag: str | None) -> None:
    indexer = window.device.dynamic_ui.indexer
    indexer.parameter_refs[ref] = SimpleNamespace(ref_id=f"P_{ref}", tag=tag)
    indexer.parameters[f"P_{ref}"] = SimpleNamespace(name=name)
    indexer.ref_owner[ref] = None


def name_ecgs(window: GiraWindow, names: Mapping[int, str]) -> None:
    """Give ECGs of the first line a parameter for their name."""
    for sa, name in names.items():
        ref = f"R_EVG_{sa}"
        add_parameter(window, ref, "_Allg_IBN Bezeichnung EVG", f"9{sa + 1:02}14")
        window.values[ref] = name


def add_second_line(window: GiraWindow) -> None:
    """Give the project the parameters of the gateway's second DALI line too."""
    parameters = window.device.dynamic_ui.indexer.parameters
    for ref in [r for r in parameters if r.startswith("P_R_0_")]:
        first = ref.removeprefix("P_")
        second = first.replace("R_0_", "R_1_")
        name = parameters[ref].name.replace("_S1_", "_S2_")
        add_parameter(window, second, name, None)
        window.values[second] = window.values[first]


def configure_second_line(window: GiraWindow) -> None:
    """Give the second line options other than the first line's, the groups 3 and 17 and the
    single devices 1 and 2."""
    add_second_line(window)
    for ref, name, tag, value in (
        ("R2_MODE", "_Allg_S2_Adressierungsart", "120074", "3"),
        ("R2_COMPAT", "_IBN_S2_Kompatibilitaetsmodus", "120021", "0"),
        ("R2_ADAPT", "_IBN_S2_Helligkeit", "120023", "1"),
        ("R2_MULTI", "_IBN_S2_Mehrfachzuordnung", "120025", "0"),
    ):
        add_parameter(window, ref, name, tag)
        window.values[ref] = value
    device = window.device
    indexer, modules = device.dynamic_ui.indexer, device.app.program.module_defs
    modules.module_def.append(
        SimpleNamespace(id="MD-2", name="ModuleDef_S2_GruppeGerät")
    )
    for ref in ("P-9_R-11", "P-277_R-429", "P-274_R-426"):
        indexer.parameter_refs[f"MD-2_{ref}"] = indexer.parameter_refs[f"MD-1_{ref}"]
        indexer.ref_owner[f"MD-2_{ref}"] = "MD-2"
    instances = device.dynamic_ui.get_module_instances()
    arguments = device.dynamic_ui.get_module_instance_arguments()
    for number, channel, single, name in (
        (20, 3, 0, "Hall"),
        (21, 17, 0, "Stairs"),
        (22, 1, 1, "Door"),
        (23, 2, 1, "Gate"),
    ):
        instance = f"MD-2_M-5_MI-{number}"
        instances.append((instance, "MD-2"))
        arguments[instance] = [("MD-2_A-3", str(channel)), ("MD-2_A-7", str(single))]
        window.values[f"{instance}_P-9_R-11"] = name
    device.dynamic_ui.get_module_instances = lambda: instances
    device.dynamic_ui.get_module_instance_arguments = lambda: arguments


def show_groups_only(window: GiraWindow) -> None:
    """Leave the first line without single devices."""
    instances = window.device.dynamic_ui.get_module_instances()
    window.device.dynamic_ui.get_module_instances = lambda: instances[:2]


class Lamps(Gateway):
    """A gateway whose lamps have the status bits ``flags`` and the brightness 200. The state of
    the lamps ``failing`` cannot be read. All by short address."""

    def __init__(self, flags: Mapping[int, int], failing: tuple[int, ...] = ()) -> None:
        super().__init__()
        self.flags = flags
        self.failing = failing

    async def function_property_raw(
        self, object_index: int, property_id: int, data: bytes, *, command: bool
    ) -> bytes:
        answer = await super().function_property_raw(
            object_index, property_id, data, command=command
        )
        if command or answer[0] not in (13, 14):
            return answer
        sa = answer[1] - 1
        value = answer[2] if answer[0] == 13 else self.flags.get(sa, 0)
        state = (
            GiraFunctionState.ERROR
            if sa in self.failing
            else GiraFunctionState.COMPLETE
        )
        return bytes([answer[0], answer[1], value, state])


async def show_everything(window: GiraWindow) -> None:
    """Bring the window to a state with as much to see as possible: a line that differs from the
    gateway, lamps with faults, a named sensor, a move that needs a download, no valid target."""
    led: Types = ([6], [0])
    groups = {1: (0,), 17: (0,)}
    name_ecgs(window, {0: "Mirror", 5: ""})
    set_line(window.values, {0: 0x111111, 5: 0x555555}, groups, types={5: led})
    window.gateway = Lamps({0: 0x04, 7: 0x02})
    addresses, kinds = sensor_tables({1: (0xAAAAA1, [3, 4])})
    window.gateway._tables |= {  # pyright: ignore[reportPrivateUsage]
        (11, PID_CONTROL_DEVICE_ADDRESSES): (addresses, 3),
        (11, PID_CONTROL_DEVICE_INSTANCE_TYPES): (kinds, 1),
    }
    set_bus(window, {0: 0x111111, 7: 0x777777}, groups, {7: led})
    await window.scan()
    for button in (S.GIRA_DALI_READ_LIVE_STATE, M.E64_BUS_ACTIONS["read"]):
        window.frame(button)
        await window.execute(writes=False)
    window.inputs[f"{M.CONFIGURE_NAME}##edit_name"] = "Mirror left"
    window.frame(f"{S.E64_APPLY}##edit_name")
    window.inputs[f"{S.GIRA_DALI_TARGET_SA} (0..63)"] = 64
    window.frame()
    window.frame()
