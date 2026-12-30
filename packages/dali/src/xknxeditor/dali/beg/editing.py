"""Edits of a gateway project. Each returns a new project and does no I/O.

An edit of a device's parameters works as the app does once the device is opened:
the stored table is loaded over the defaults, the table is written again in full and
the group and scene summaries follow.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from typing import cast

from xknxeditor.dali.beg.blob import (
    DEFAULT_SCENE_NAMES,
    DEFAULT_SCENES,
    SCENE_COUNT,
    DaliDevice,
    Gateway,
    JsonValue,
    ParameterRow,
    Project,
    SceneItem,
    device_from_json,
    is_cg,
    parse_device_file,
    scene_to_json,
    serialize_device_file,
    serialize_rows,
    table_has_extras,
)
from xknxeditor.dali.beg.catalog import GatewayModel, ParameterDefinition
from xknxeditor.dali.beg.data.gateways import GATEWAY_MODELS
from xknxeditor.dali.beg.parameters import (
    BROADCAST,
    MASK,
    NO_TEMPERATURE,
    TARGET_GROUP_KEY,
    apply_light_limits,
    apply_scene_items,
    apply_stored_rows,
    device_definitions,
    device_profile,
    group_text,
    is_colour,
    is_light,
    is_pb,
    is_sba,
    linked_keys,
    loaded_rows,
    opened_rows,
    parameter_categories,
    parameter_enabled,
    pb_target_key,
    refresh_scene_flags,
    reset_out_of_range,
    scene_items,
    scene_key,
    scene_text,
    shown_value,
    table_rows,
    validate,
)
from xknxeditor.dali.beg.texts import text

DEVICE_NUMBERS = 64
"""Device numbers (1 to 64) a DALI device can be bound to."""
CONTROL_DEVICE_NUMBERS_HW20 = 16
"""Device numbers (1 to 16) of control devices on a gateway with hardware 2.0."""

# Device type -> (feature, major version) of the virtual devices the app adds.
VIRTUAL_DEVICE_TYPES: dict[int, tuple[int, int]] = {
    0: (0, 0),
    1: (255, 0),
    6: (0, 0),
    7: (0, 0),
    8: (2, 0),
    101: (0, 10),
    102: (0, 0),
}

# Stored keys of a device found on the line, as a planned device has them.
_ICONS = "/BEGConfigTool;component/images/"


class BegEditError(ValueError):
    """The edit is not possible."""


# --- lookup ----------------------------------------------------------------------


def _gateway(project: Project, gateway: int) -> Gateway:
    if not 0 <= gateway < len(project.gateways):
        raise BegEditError(f"no gateway {gateway}")
    return project.gateways[gateway]


def find_device(project: Project, device_id: int, gateway: int = 0) -> DaliDevice:
    """The device with ``device_id`` of a gateway. A loaded blob has unique ids; a
    project built with an id twice cannot be edited at that id."""
    found = [d for d in _gateway(project, gateway).devices if d.id == device_id]
    if not found:
        raise BegEditError(f"no device {device_id}")
    if len(found) > 1:
        raise BegEditError(f"device id {device_id} is not unique")
    return found[0]


def _with_gateway(project: Project, index: int, new: Gateway) -> Project:
    gateways = list(project.gateways)
    gateways[index] = new
    return replace(project, gateways=tuple(gateways))


def _with_device(project: Project, gateway: int, new: DaliDevice) -> Project:
    current = _gateway(project, gateway)
    devices = tuple(new if d.id == new.id else d for d in current.devices)
    return _with_gateway(project, gateway, replace(current, devices=devices))


# --- project and gateway ---------------------------------------------------------


def _model(application_id: str) -> GatewayModel | None:
    return next(
        (m for m in GATEWAY_MODELS if f"-{m.program_id}-" in application_id), None
    )


def for_application(project: Project, application_id: str) -> Project:
    """The project with the hardware version of the application's gateway (an
    application or hardware-to-program id), which the app takes over the stored one when
    it loads a project."""
    model = _model(application_id)
    if model is None:
        return project
    return replace(
        project,
        gateways=tuple(
            replace(gateway, hw_version=model.hw_version)
            for gateway in project.gateways
        ),
    )


def new_project(application_id: str, address: str, date: datetime) -> Project:
    """The configuration the app starts with for a gateway that has none: an empty
    project with the gateway of the application (an application or hardware-to-program
    id such as ``M-00C8_A-7405-12-10BC``) at its individual address."""
    model = _model(application_id)
    if model is None:
        raise BegEditError(f"no B.E.G. DALI gateway for {application_id}")
    gateway = Gateway(
        name=text(model.name_key),
        main_type=model.main_type,
        hw_version=model.hw_version,
        address=address,
    )
    return Project(
        name=text("LNG_MENU_PROJECT"),
        date=date.strftime("%Y-%m-%d %H:%M:%S"),
        gateways=(gateway,),
    )


def update_project(
    project: Project,
    *,
    name: str | None = None,
    customer: str | None = None,
    integrator_company: str | None = None,
    integrator_person: str | None = None,
    programming_version: str | None = None,
    description: str | None = None,
    date: datetime | None = None,
) -> Project:
    """Sets the given project fields; a date is written as ``yyyy-MM-dd HH:mm:ss``,
    which the app reads in every culture."""
    return replace(
        project,
        name=project.name if name is None else name,
        customer=project.customer if customer is None else customer,
        integrator_company=project.integrator_company
        if integrator_company is None
        else integrator_company,
        integrator_person=project.integrator_person
        if integrator_person is None
        else integrator_person,
        programming_version=project.programming_version
        if programming_version is None
        else programming_version,
        description=project.description if description is None else description,
        date=project.date if date is None else date.strftime("%Y-%m-%d %H:%M:%S"),
    )


def update_gateway(
    project: Project,
    *,
    gateway: int = 0,
    name: str | None = None,
    description: str | None = None,
    address: str | None = None,
) -> Project:
    """Sets the gateway's name, description or individual address."""
    current = _gateway(project, gateway)
    return _with_gateway(
        project,
        gateway,
        replace(
            current,
            name=current.name if name is None else name,
            description=current.description if description is None else description,
            address=current.address if address is None else address,
        ),
    )


def set_scene_name(
    project: Project, scene: int, name: str, *, gateway: int = 0
) -> Project:
    """Renames one of the 16 scenes of a gateway. The names are stored joined by
    commas, so a name cannot hold one."""
    if not 0 <= scene < SCENE_COUNT:
        raise BegEditError(f"no scene {scene}")
    if "," in name:
        raise BegEditError("a scene name cannot contain a comma")
    current = _gateway(project, gateway)
    names = list(current.scene_names) + list(
        DEFAULT_SCENE_NAMES[len(current.scene_names) :]
    )
    names[scene] = name
    return _with_gateway(project, gateway, replace(current, scene_names=tuple(names)))


# --- devices ---------------------------------------------------------------------


def display_name(device: DaliDevice) -> str:
    """The name the app shows in its tree."""
    number = "?" if device.device_number == 0 else str(device.device_number - 1)
    version = device.version or "0.0"
    return (
        f"D{number} - {device.name} (A{device.short_address} V{version} "
        f"Location: {device.location})"
    )


def _refresh_name(device: DaliDevice) -> DaliDevice:
    fields: dict[str, JsonValue] = dict(device.fields)
    fields["DisplayName"] = display_name(device)
    return replace(device, fields=fields)


def set_location(
    project: Project, device_id: int, location: str, *, gateway: int = 0
) -> Project:
    """Sets the location text of a device."""
    device = replace(find_device(project, device_id, gateway), location=location)
    return _with_device(project, gateway, _refresh_name(device))


def _with_table(device: DaliDevice, rows: dict[str, ParameterRow]) -> DaliDevice:
    """``device`` with ``rows`` as its stored table."""
    table = table_rows(device, rows)
    fields: dict[str, JsonValue] = dict(device.fields)
    fields["parameters"] = serialize_rows(table)
    return replace(device, parameters=table, fields=fields)


def _fit_scene_colours(rows: dict[str, ParameterRow], warm: int, cool: int) -> None:
    """Keeps the colour of each scene a colour lamp is in within the lamp: its colour
    temperature within ``warm``..``cool``, its white level within 0..255. A scene that is
    off keeps what it stores and gets fitted once it is switched on."""
    for number in range(SCENE_COUNT):
        key = scene_key(number)
        row = rows.get(key)
        if row is None or row.value in (MASK, 255):
            continue
        temperature = row.tc_value
        if temperature is not None and temperature not in NO_TEMPERATURE:
            temperature = min(max(temperature, warm), cool)
        white = min(max(row.w_value, 0), 0xFF)
        rows[key] = replace(row, tc_value=temperature, w_value=white)


def _with_rows(
    device: DaliDevice,
    rows: dict[str, ParameterRow],
    scenes: tuple[SceneItem, ...] | None = None,
) -> DaliDevice:
    """``device`` after an edit of its parameters: ``rows`` as its table, the lamp
    limits, scene flags, scene list and summaries that follow from them."""
    if is_light(device.device_type):
        min_level, tc_min, tc_max = apply_light_limits(rows)
        device = replace(device, min_level=min_level, tc_min=tc_min, tc_max=tc_max)
        if is_colour(device.device_type):
            _fit_scene_colours(rows, tc_min, tc_max)
    refresh_scene_flags(device, rows)
    items = scene_items(device.device_type, rows, scenes or device.scenes)
    active = [index for index, item in enumerate(items) if item.active]
    return replace(
        _with_table(device, rows),
        scenes=items,
        group_text=group_text(device, rows),
        scene_text=scene_text(device, active),
    )


def _set_value(
    rows: dict[str, ParameterRow], definition: ParameterDefinition, value: int
) -> None:
    """Sets a parameter and the parameters the app keeps equal to it."""
    rows[definition.key] = replace(rows[definition.key], value=value)
    for key in linked_keys(definition.key, rows):
        rows[key] = replace(rows[key], value=value)


def _definition(device: DaliDevice, key: str) -> ParameterDefinition:
    definition = next(
        (d for d in device_definitions(device) if d.key == key and d.dca), None
    )
    if definition is None:
        raise BegEditError(f"device {device.id} has no parameter {key}")
    return definition


def _edit_rows(
    project: Project,
    device_id: int,
    gateway: int,
    change: Callable[[DaliDevice, dict[str, ParameterRow]], None],
) -> Project:
    device = find_device(project, device_id, gateway)
    rows = opened_rows(device)
    before = dict(rows)
    change(device, rows)
    if rows == before:
        # Writing the table again would still change how other values are stored.
        return project
    return _with_device(project, gateway, _with_rows(device, rows))


def set_parameter(
    project: Project, device_id: int, key: str, value: int, *, gateway: int = 0
) -> Project:
    """Sets a visible parameter (``key`` is section and name joined). Choosing the value
    shown gives ``project`` itself: nothing changes (channel 1 on keeps its mode)."""
    device = find_device(project, device_id, gateway)
    rows = opened_rows(device)
    definition = _definition(device, key)
    problem = validate(definition, value)
    if problem is not None:
        raise BegEditError(problem)
    if not parameter_enabled(key, rows):
        raise BegEditError(f"{key} cannot be changed while channel 1 is off")
    if shown_value(definition, rows[key].value) == value:
        return project
    _set_value(rows, definition, value)
    return _with_device(project, gateway, _with_rows(device, rows))


def set_group(
    project: Project,
    device_id: int,
    group: int,
    member: bool,
    *,
    channel: int | None = None,
    gateway: int = 0,
) -> Project:
    """Adds a device to a DALI group or removes it. A lamp can be in several groups;
    a control device sends to one group (removing it sends to all again); a
    push-button coupler sets the target of one ``channel`` (from 1)."""
    if not 0 <= group < 16:
        raise BegEditError(f"no group {group}")

    def change(device: DaliDevice, rows: dict[str, ParameterRow]) -> None:
        if is_light(device.device_type):
            key = f"LNG_PARAM_GROUPLNG_PARAM_GROUP_{group}"
            if key not in rows:
                raise BegEditError(f"device {device_id} has no groups")
            rows[key] = replace(rows[key], value=1 if member else 0)
            return
        if is_pb(device.device_type):
            if channel is None or not 1 <= channel <= device.channels:
                raise BegEditError(f"device {device_id} needs a channel")
            key = pb_target_key(channel)
        else:
            key = TARGET_GROUP_KEY
        row = rows.get(key)
        if row is None:
            raise BegEditError(f"device {device_id} has no group target")
        if member:
            rows[key] = replace(row, value=group)
        elif row.value == group:
            rows[key] = replace(row, value=BROADCAST)

    return _edit_rows(project, device_id, gateway, change)


def set_scene(
    project: Project, device_id: int, scene: int, level: int | None, *, gateway: int = 0
) -> Project:
    """Sets the level (0 to 100 percent) of a lamp in a scene; None takes it out."""
    if not 0 <= scene < SCENE_COUNT:
        raise BegEditError(f"no scene {scene}")
    if level is not None and not 0 <= level <= 100:
        raise BegEditError(f"{level} is outside 0..100")

    def change(device: DaliDevice, rows: dict[str, ParameterRow]) -> None:
        if not is_light(device.device_type):
            raise BegEditError(f"device {device_id} has no scenes")
        definition = _definition(device, scene_key(scene))
        _set_value(rows, definition, MASK if level is None else level)

    return _edit_rows(project, device_id, gateway, change)


def _next_id(devices: Iterable[DaliDevice]) -> int:
    listed = list(devices)
    return max([len(listed), *(device.id for device in listed)]) + 1


def _visibility(shown: bool) -> int:
    return 0 if shown else 2


def new_device(device_type: int, device_id: int, line: int = 0) -> DaliDevice:
    """A virtual device as the app adds it (no short address, not bound)."""
    feature, major = VIRTUAL_DEVICE_TYPES.get(device_type, (0, 0))
    profile = device_profile(device_type)
    version = f"{major}.0" if major else ""
    icon: str | None = None
    if is_light(device_type):
        icon = _ICONS + "led.png"
    elif is_pb(device_type):
        icon = _ICONS + "push_button.png"
    elif 100 < device_type <= 120:
        icon = _ICONS + "sensor.png"
    colour = is_colour(device_type)
    fields: dict[str, JsonValue] = {
        "CgEmLightInfo": {
            "Mode": 0, "Status": 0, "FailureStatus": 0, "MaxLevel": 100,
            "MinLevel": 0, "Level": 0, "TestTimeOut": 0, "ProlongTime": 0,
            "FtDelayTime": 10, "DtDelayTime": 16, "FtInterval": 10, "DtInterval": 16,
            "EmergencyTime": 0, "TotalOpTime": 0, "ChargeLevel": 0, "DtResult": 0,
        },
        "IconPath": icon,
        "IsFlashed": False,
        "IsFlashing": False,
        "HardwareVersion": "",
        "UniqueId": "",
        "Status": "",
        "IsReplacedSuccess": False,
        "Name": profile.name,
        "DisplayName": "",
        "ParameterTypeList": list(
            parameter_categories(profile.parameter_rule, major, 0)
        ),
        "id": device_id,
        "channelNum": profile.channels,
        "short_address": 255,
        "device_type": device_type,
        "transferDeviceType": 0,
        "transferNextType1": 0,
        "transferNextType2": 0,
        "DevMajorVersion": major,
        "DevMinorVersion": 0,
        "version": version,
        "part_number": 0,
        "DevSerialNum0": 0,
        "DevSerialNum1": 0,
        "serial_number": "",
        "location": "",
        "device_number": 0,
        "CdAddrInfo": 0,
        "randomH": 0,
        "randomM": 0,
        "randomL": 0,
        "feature": feature,
        "TcMin": 2700,
        "TcMax": 6535,
        "instanceType": profile.instance_info,
        "MinLev": 0,
        "PhysMinLev": 1,
        "DimCurve": 0,
        "ConvertStatus": 0,
        "CpEnable": 0,
        "DevFailStatus": False,
        "belongto_blue": "",
        "belongto_project": 0,
        "belongto_mainEquip": 0,
        "belongto_ch": line,
        "belongto_room": 0,
        "coordinate": "",
        "IsCgDevice": is_cg(device_type),
        "IsColorControl": colour,
        "IsLight": is_light(device_type),
        "IsSba": is_sba(device_type),
        "IsPb": is_pb(device_type),
        "isVirtual": True,
        "isExisting": False,
        "isNewCg": (device_type == 7 and major > 1) or is_sba(device_type),
        "isNewCd": False,
        "group_str": "",
        "scene_str": "",
        "SceneItems": [scene_to_json(scene) for scene in DEFAULT_SCENES],
        "SceneName": "",
        "SceneValue": 0,
        "SceneTcValue": 4000,
        "SceneRgbValue": "#FF000000",
        "SceneWValue": 254,
        "SceneSlatValue": 0,
        "SceneBlindValue": 0,
        "IsTcEnabled": True,
        "IsTcType": _visibility(colour and feature & 2 != 0),
        "IsRgbType": _visibility(colour and feature & 0xE0 != 0),
        "IsWType": _visibility(colour and (feature & 0xE0) >> 5 > 3),
        "IsSbaType": _visibility(is_sba(device_type)),
        "IsValueVisible": _visibility(not is_sba(device_type)),
        "parameters": None,
    }  # fmt: skip
    return _refresh_name(device_from_json(fields))


def _limit_problem(gateway: Gateway, device_type: int, count: int) -> str | None:
    hw = gateway.hw_version
    devices = gateway.devices
    control_device = not is_cg(device_type)
    if control_device and hw in ("2.1", "2.2"):
        return f"gateway {hw} takes no control devices"
    if hw in ("1.1", "1.2"):
        if len(devices) + count > DEVICE_NUMBERS:
            return f"a gateway {hw} takes at most {DEVICE_NUMBERS} devices"
    elif control_device:
        control_devices = sum(not is_cg(d.device_type) for d in devices)
        if hw == "2.0" and control_devices + count > CONTROL_DEVICE_NUMBERS_HW20:
            return (
                f"a gateway 2.0 takes at most {CONTROL_DEVICE_NUMBERS_HW20} "
                "control devices"
            )
    elif sum(is_cg(d.device_type) for d in devices) + count > DEVICE_NUMBERS:
        return f"a gateway takes at most {DEVICE_NUMBERS} lamps"
    return None


def add_virtual_devices(
    project: Project, device_type: int, count: int = 1, *, gateway: int = 0
) -> Project:
    """Adds ``count`` virtual devices of a type the app offers (lamp 0, emergency
    light 1, LED module 6, relay 7, colour control 8, multi-sensor 101, push-button
    coupler 102). Refuses when the gateway would exceed its limits."""
    if device_type not in VIRTUAL_DEVICE_TYPES:
        raise BegEditError(f"device type {device_type} cannot be added")
    if not 1 <= count <= DEVICE_NUMBERS:
        raise BegEditError(f"count {count} is outside 1..{DEVICE_NUMBERS}")
    current = _gateway(project, gateway)
    problem = _limit_problem(current, device_type, count)
    if problem is not None:
        raise BegEditError(problem)
    devices = list(current.devices)
    for _ in range(count):
        devices.append(new_device(device_type, _next_id(devices)))
    # The app saves the device it selects last, the last one added, with its default
    # table before it shows the device (the scene flags are not set yet).
    devices[-1] = _with_table(devices[-1], loaded_rows(devices[-1]))
    return _with_gateway(project, gateway, replace(current, devices=tuple(devices)))


# What a device found on the bus holds of itself (beside its type, product and firmware,
# which decide on its parameters), as a virtual device the app adds has it.
_NOT_FOUND: dict[str, JsonValue] = {
    "short_address": 255,
    "DevSerialNum0": 0,
    "DevSerialNum1": 0,
    "serial_number": "",
    "randomH": 0,
    "randomM": 0,
    "randomL": 0,
    "transferDeviceType": 0,
    "transferNextType1": 0,
    "transferNextType2": 0,
    "CdAddrInfo": 0,
    "HardwareVersion": "",
    "UniqueId": "",
    "Status": "",
    "IsFlashed": False,
    "IsFlashing": False,
    "IsReplacedSuccess": False,
    "DevFailStatus": False,
    "isVirtual": True,
    "isExisting": False,
}
# The state an emergency light reports of itself, not its settings.
_EMERGENCY_STATE: dict[str, JsonValue] = {
    "Mode": 0,
    "Status": 0,
    "FailureStatus": 0,
    "EmergencyTime": 0,
    "TotalOpTime": 0,
    "ChargeLevel": 0,
    "DtResult": 0,
}


def _was_found(device: DaliDevice) -> bool:
    return (
        not device.virtual
        or device.short_address < 64
        or any((device.serial0, device.serial1))
        or any((device.random_h, device.random_m, device.random_l))
    )


def _not_found(device: DaliDevice) -> DaliDevice:
    fields = {key: _NOT_FOUND.get(key, value) for key, value in device.fields.items()}
    emergency = fields.get("CgEmLightInfo")
    if isinstance(emergency, dict):
        fields["CgEmLightInfo"] = {**emergency, **_EMERGENCY_STATE}
    return _refresh_name(
        replace(
            device,
            short_address=255,
            serial0=0,
            serial1=0,
            random_h=0,
            random_m=0,
            random_l=0,
            next_type1=0,
            next_type2=0,
            virtual=True,
            fields=fields,
        )
    )


def delete_device(project: Project, device_id: int, *, gateway: int = 0) -> Project:
    """Removes a device (its binding goes with it)."""
    find_device(project, device_id, gateway)
    current = _gateway(project, gateway)
    devices = tuple(d for d in current.devices if d.id != device_id)
    return _with_gateway(project, gateway, replace(current, devices=devices))


def for_another_gateway(project: Project, address: str) -> tuple[Project, bool]:
    """``project`` for a copy of its gateway at ``address``, and whether it named DALI
    devices found on the line of the first one. Those stay as planned (virtual) devices with
    their parameters, groups, scenes, location and device numbers, but without what tells one
    device from another (short address, serial number, random address) and without the
    state an emergency light reported: the copy has others on its line. The gateway's
    firmware version, MAC address and id are left out, and so are further projects, which
    the app does not use: they can name devices too."""
    found = bool(project.others)
    gateways: list[Gateway] = []
    for gateway in project.gateways:
        found |= any(_was_found(device) for device in gateway.devices)
        gateways.append(
            replace(
                gateway,
                address=address,
                mac="",
                uuid=None,
                version="",
                from_ble=False,
                devices=tuple(_not_found(device) for device in gateway.devices),
            )
        )
    return replace(project, gateways=tuple(gateways), others=()), found


def _separate_numbers(gateway: Gateway) -> bool:
    # Hardware 2.0 numbers control gear and control devices separately.
    return gateway.hw_version == "2.0"


def max_device_number(gateway: Gateway, device: DaliDevice) -> int:
    """The highest device number ``device`` can be bound to on ``gateway``."""
    if _separate_numbers(gateway) and not is_cg(device.device_type):
        return CONTROL_DEVICE_NUMBERS_HW20
    return DEVICE_NUMBERS


def bind_device_number(
    project: Project, device_id: int, number: int, *, gateway: int = 0
) -> Project:
    """Binds a device to a free KNX device number (1 to 64; 1 to 16 for a control
    device on hardware 2.0). Each line has its own numbers; on hardware 2.0 control
    gear and control devices have their own as well."""
    current = _gateway(project, gateway)
    device = find_device(project, device_id, gateway)
    highest = max_device_number(current, device)
    if not 1 <= number <= highest:
        raise BegEditError(f"device number {number} is outside 1..{highest}")
    separate = _separate_numbers(current)
    for other in current.devices:
        if (
            other.device_number == number
            and other.id != device_id
            and other.line == device.line
            and (not separate or is_cg(other.device_type) == is_cg(device.device_type))
        ):
            raise BegEditError(f"device number {number} is taken by device {other.id}")
    return _with_device(
        project, gateway, _refresh_name(replace(device, device_number=number))
    )


def unbind_device_number(
    project: Project, device_id: int, *, gateway: int = 0
) -> Project:
    """Releases the KNX device number of a device."""
    device = find_device(project, device_id, gateway)
    return _with_device(
        project, gateway, _refresh_name(replace(device, device_number=0))
    )


def _is_group_key(device_type: int, key: str) -> bool:
    return (
        (is_sba(device_type) and "LNG_PARAM_GROUP" in key)
        or (is_pb(device_type) and "LNG_PARAM_TARGET_ADDRESS" in key)
        or (is_light(device_type) and "LNG_PARAM_GROUP_" in key)
        or key == TARGET_GROUP_KEY
    )


def copy_parameters(
    project: Project,
    source_id: int,
    target_ids: Iterable[int],
    *,
    groups: bool = True,
    gateway: int = 0,
) -> Project:
    """Copies the parameter values and scenes of a device to devices of the same
    type; with ``groups`` False the group and target parameters stay as they are.
    A value the target does not allow (another firmware version may have another
    range) leaves the target's value as it is. Parameters the app keeps equal (channel
    1 and the operating mode of a sensor) are copied together, when the target allows
    the value for one of them, as the app would set it there."""
    source = find_device(project, source_id, gateway)
    source_rows = opened_rows(source)
    source_scenes = scene_items(source.device_type, source_rows, source.scenes)
    for target_id in target_ids:
        target = find_device(project, target_id, gateway)
        if target.device_type != source.device_type:
            raise BegEditError(
                f"device {target_id} has another type than device {source_id}"
            )
        rows = opened_rows(target)
        definitions = {d.key: d for d in device_definitions(target)}
        done: set[str] = set()
        for key, row in source_rows.items():
            if key in done or key not in rows:
                continue
            unit = (key, *linked_keys(key, rows))
            done.update(unit)
            if not groups and _is_group_key(target.device_type, key):
                continue
            if any(validate(definitions[k], row.value) is None for k in unit):
                for linked in unit:
                    rows[linked] = replace(rows[linked], value=row.value)
        scenes = tuple(
            replace(
                mine,
                value=theirs.value,
                w_value=theirs.w_value,
                tc_value=theirs.tc_value,
                rgb_value=theirs.rgb_value,
                blind_value=theirs.blind_value,
                slat_value=theirs.slat_value,
                active=theirs.active,
                tc_enabled=theirs.tc_enabled,
                user_name=theirs.user_name,
            )
            for mine, theirs in zip(target.scenes, source_scenes, strict=False)
        )
        apply_scene_items(target.device_type, rows, scenes)
        project = _with_device(project, gateway, _with_rows(target, rows, scenes))
    return project


def device_file(project: Project, device_id: int, *, gateway: int = 0) -> bytes:
    """The ``.dali`` file of a device, with its full parameter table."""
    device = find_device(project, device_id, gateway)
    return serialize_device_file(_with_rows(device, opened_rows(device)))


# Key -> JSON type of a scene of a device file.
_SCENE_FIELDS: dict[str, type] = {
    "Header": str,
    "DisplayName": str,
    "UserName": str,
    "IsActive": bool,
    "SceneValue": int,
    "SceneTcValue": int,
    "IsTcEnabled": bool,
    "SceneRgbValue": str,
    "SceneWValue": int,
    "SceneBlindValue": int,
    "SceneSlatValue": int,
    "Num": int,
    "IsContainColorControl": bool,
    "DaliDeviceItems": list,
}
_RGB = re.compile(r"#[0-9A-Fa-f]{8}")


def _colour_problem(
    item: dict[str, JsonValue], temperatures: tuple[int, int]
) -> str | None:
    """What is wrong with the colour of a colour lamp's scene: one that is on has to be
    within the lamp's colour temperatures ``temperatures``, one that is off only within
    what can be stored."""
    temperature = cast("int", item["SceneTcValue"])
    if item["IsActive"] and item["IsTcEnabled"]:
        if temperature in NO_TEMPERATURE:
            return f"has the colour temperature {temperature}, which stands for none"
        warm, cool = temperatures
        if not warm <= temperature <= cool:
            return (
                f"has the colour temperature {temperature} K, outside the lamp's "
                f"{warm}..{cool} K"
            )
    elif not 0 <= temperature <= 0xFFFF:
        return "has a colour temperature outside 0..65535"
    if not 0 <= cast("int", item["SceneWValue"]) <= 0xFF:
        return "has a white level outside 0..255"
    if not _RGB.fullmatch(cast("str", item["SceneRgbValue"])):
        return "has no valid colour"
    return None


def _scene_problem(
    device: DaliDevice,
    definitions: dict[str, ParameterDefinition],
    temperatures: tuple[int, int],
    number: int,
    item: JsonValue,
) -> str | None:
    if not isinstance(item, dict):
        return "is not an object"
    for key, kind in _SCENE_FIELDS.items():
        value = item.get(key)
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            return f"has no valid {key}"
    if item["Num"] != number:
        return f"has the number {item['Num']}"
    if not is_light(device.device_type):
        return None
    scene = cast("dict[str, JsonValue]", item)
    if is_colour(device.device_type):
        problem = _colour_problem(scene, temperatures)
        if problem is not None:
            return problem
    level = cast("int", scene["SceneValue"])
    definition = definitions.get(scene_key(number))
    if (
        scene["IsActive"]
        and definition is not None
        and not definition.minimum <= level <= definition.maximum
    ):
        return (
            f"has the level {level}, outside {definition.minimum}..{definition.maximum}"
        )
    return None


def _check_scene_list(
    device: DaliDevice, rows: dict[str, ParameterRow], items: JsonValue
) -> None:
    """Refuses a scene list that is not complete and valid for the device with the
    parameters ``rows`` (its colour temperature range), whose values are in range."""
    if not isinstance(items, list) or len(items) != SCENE_COUNT:
        raise BegEditError(f"the device file has no list of {SCENE_COUNT} scenes")
    definitions = {d.key: d for d in device_definitions(device)}
    _min_level, warm, cool = apply_light_limits(dict(rows))
    for number, item in enumerate(cast("list[JsonValue]", items)):
        problem = _scene_problem(device, definitions, (warm, cool), number, item)
        if problem is not None:
            raise BegEditError(f"scene {number} of the device file {problem}")


def apply_device_file(
    project: Project, device_id: int, data: bytes, *, gateway: int = 0
) -> Project:
    """Takes the parameters and scenes of a ``.dali`` file into a device of the same
    type. A scene list that is not complete and valid is refused."""
    loaded = parse_device_file(data)
    device = find_device(project, device_id, gateway)
    if loaded.device_type != device.device_type:
        raise BegEditError(text("LNG_DLG_DEVICE_TYPE_NOT_MATCH"))
    rows = opened_rows(device)
    if loaded.parameters:
        raw = loaded.fields.get("parameters")
        extras = table_has_extras(raw if isinstance(raw, str) else None)
        apply_stored_rows(device.device_type, rows, loaded.parameters, extras)
    # The scenes are checked against the lamp's limits as they are taken.
    reset_out_of_range(device, rows)
    _check_scene_list(device, rows, loaded.fields.get("SceneItems"))
    apply_scene_items(device.device_type, rows, loaded.scenes)
    return _with_device(project, gateway, _with_rows(device, rows, loaded.scenes))
