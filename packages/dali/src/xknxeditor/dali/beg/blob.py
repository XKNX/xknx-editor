"""The configuration blob the B.E.G. DALI gateway app keeps in the KNX device, and its
``.dali`` single-device file.

The app builds the project and gateway part of the blob by hand without escaping
strings, so the reader also accepts quotes and backslashes inside those values. The
writer escapes them and keeps the app's key order and value formatting. Keys the model
does not know or change are written back as they were read.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import cast

type JsonValue = (
    str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None
)

BOM = "\ufeff"
SCENE_COUNT = 16
DEFAULT_SCENE_NAMES: tuple[str, ...] = tuple(f"Scene {n}" for n in range(SCENE_COUNT))


class BegBlobError(ValueError):
    """The data is not a blob (or device file) of the B.E.G. DALI gateway app."""


@dataclass(frozen=True, slots=True)
class ParameterRow:
    """A row of a device's parameter table."""

    section: str
    name: str
    value: int
    tc_value: int | None = 4000
    rgb_value: int = 0
    w_value: int = 254
    scene_active: int = 0
    blind_value: int = 0
    slat_value: int = 0
    value_text: str = ""

    @property
    def key(self) -> str:
        """Section and name joined, the key of the parameter in its device."""
        return self.section + self.name


@dataclass(frozen=True, slots=True)
class SceneItem:
    """A scene of a device as the app lists it (``SceneItems``)."""

    number: int
    header: str
    display_name: str
    user_name: str
    active: bool = False
    value: int = 0
    tc_value: int = 4000
    tc_enabled: bool = True
    rgb_value: str = "#FF000000"
    w_value: int = 254
    blind_value: int = 0
    slat_value: int = 0
    contains_colour_control: bool = False
    device_items: tuple[JsonValue, ...] = ()


def default_scene(number: int) -> SceneItem:
    """The scene the app creates for a new device."""
    name = f"Scene {number}"
    return SceneItem(number, name, name, name)


DEFAULT_SCENES: tuple[SceneItem, ...] = tuple(
    default_scene(n) for n in range(SCENE_COUNT)
)


@dataclass(frozen=True, slots=True)
class DaliDevice:
    """A DALI device (control gear or control device) of a gateway.

    ``fields`` holds the object as stored, with every key in its order; the typed
    attributes override the stored keys they stand for when they differ from them.
    ``parameters`` is None while the device has no parameter table (defaults apply).
    """

    id: int
    name: str
    device_type: int
    short_address: int = 255
    part_number: int = 0
    major_version: int = 0
    minor_version: int = 0
    version: str = ""
    serial0: int = 0
    serial1: int = 0
    random_h: int = 0
    random_m: int = 0
    random_l: int = 0
    feature: int = 0
    location: str = ""
    device_number: int = 0
    line: int = 0
    room: int = 0
    blue: str = ""
    virtual: bool = True
    instance_type: str = ""
    channels: int = 0
    min_level: int = 0
    tc_min: int = 2700
    tc_max: int = 6535
    next_type1: int = 0
    next_type2: int = 0
    group_text: str = ""
    scene_text: str = ""
    scenes: tuple[SceneItem, ...] = DEFAULT_SCENES
    parameters: tuple[ParameterRow, ...] | None = None
    fields: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])


@dataclass(frozen=True, slots=True)
class Gateway:
    """The DALI gateway of a KNX device and its DALI devices."""

    name: str
    main_type: int = 2
    description: str = ""
    online: bool = True
    virtual: bool = False
    version: str = ""
    hw_version: str = ""
    address: str = ""
    mac: str = ""
    from_ble: bool = False
    scene_names: tuple[str, ...] = DEFAULT_SCENE_NAMES
    devices: tuple[DaliDevice, ...] = ()
    uuid: str | None = None
    """None: the same as ``mac``, as the app writes it."""
    extra: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    """The stored keys this model does not know."""


@dataclass(frozen=True, slots=True)
class Project:
    """The project of the blob. ``date`` is kept as stored (the app writes it in the
    format of its culture)."""

    id: str = "0"
    name: str = "Project"
    date: str = ""
    customer: str = ""
    integrator_company: str = ""
    integrator_person: str = ""
    programming_version: str = ""
    description: str = ""
    gateways: tuple[Gateway, ...] = ()
    extra: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    """The stored keys this model does not know."""
    others: tuple[JsonValue, ...] = ()
    """Further projects of the blob; the app uses the first."""
    around: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    """The keys of the blob beside its projects."""


# Key order of a device object as the app writes it.
DEVICE_KEYS: tuple[str, ...] = (
    "CgEmLightInfo", "IconPath", "IsFlashed", "IsFlashing", "HardwareVersion",
    "UniqueId", "Status", "IsReplacedSuccess", "Name", "DisplayName",
    "ParameterTypeList", "id", "channelNum", "short_address", "device_type",
    "transferDeviceType", "transferNextType1", "transferNextType2", "DevMajorVersion",
    "DevMinorVersion", "version", "part_number", "DevSerialNum0", "DevSerialNum1",
    "serial_number", "location", "device_number", "CdAddrInfo", "randomH", "randomM",
    "randomL", "feature", "TcMin", "TcMax", "instanceType", "MinLev", "PhysMinLev",
    "DimCurve", "ConvertStatus", "CpEnable", "DevFailStatus", "belongto_blue",
    "belongto_project", "belongto_mainEquip", "belongto_ch", "belongto_room",
    "coordinate", "IsCgDevice", "IsColorControl", "IsLight", "IsSba", "IsPb",
    "isVirtual", "isExisting", "isNewCg", "isNewCd", "group_str", "scene_str",
    "SceneItems", "SceneName", "SceneValue", "SceneTcValue", "SceneRgbValue",
    "SceneWValue", "SceneSlatValue", "SceneBlindValue", "IsTcEnabled", "IsTcType",
    "IsRgbType", "IsWType", "IsSbaType", "IsValueVisible", "parameters",
)  # fmt: skip

_PROJECT_KEYS = (
    "Id", "Name", "Date", "Customer", "IntegratorCompany", "IntegratorPerson",
    "ProgrammingVersion", "Description",
)  # fmt: skip
_GATEWAY_KEYS = (
    "name", "MainEquipType", "sub_name", "IsOnline", "IsVirtual", "version",
    "hwVersion", "Ip", "id", "isFromBle", "SavedSceneName", "uuid",
)  # fmt: skip


def dumps(value: JsonValue) -> str:
    """Compact JSON as the app's serializer writes it."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (
        text.replace("\u0085", "\\u0085")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _text(data: bytes | str) -> str:
    if isinstance(data, bytes):
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise BegBlobError("not UTF-8") from error
    return data.removeprefix(BOM)


def _int(value: JsonValue, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _str(value: JsonValue) -> str:
    return value if isinstance(value, str) else "" if value is None else dumps(value)


def _bool(value: JsonValue) -> bool:
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return bool(value)


# --- parameter table -------------------------------------------------------------


def parse_rows(table: str | None) -> tuple[ParameterRow, ...] | None:
    """The rows of a stored parameter table, or None when there is none (the app
    treats a text shorter than 10 characters as none). Rows that are not objects or
    have no integer value are left out."""
    if table is None or len(table) < 10:
        return None
    try:
        loaded = json.loads(table)
    except json.JSONDecodeError as error:
        raise BegBlobError("parameter table is not JSON") from error
    if not isinstance(loaded, list):
        raise BegBlobError("parameter table is not a list")
    rows: list[ParameterRow] = []
    for item in cast("list[JsonValue]", loaded):
        if not isinstance(item, dict):
            continue
        value = _int(item.get("value"), -1)
        if value < 0:
            continue
        tc = item.get("tcValue", "4000")
        rows.append(
            ParameterRow(
                section=_str(item.get("section")),
                name=_str(item.get("name")),
                value=value,
                tc_value=None if tc is None or tc == "" else _int(tc),
                rgb_value=_int(item.get("rgbValue")),
                w_value=_int(item.get("wValue"), 0),
                scene_active=_int(item.get("sceneActive")),
                blind_value=_int(item.get("blindValue")),
                slat_value=_int(item.get("slatValue")),
                value_text=_str(item.get("valueStr")),
            )
        )
    return tuple(rows)


def table_has_extras(table: str | None) -> bool:
    """Whether a stored table has the colour and blind columns (its first row has
    ``tcValue``)."""
    if not table:
        return False
    try:
        loaded = json.loads(table)
    except json.JSONDecodeError:
        return False
    if not isinstance(loaded, list) or not loaded:
        return False
    first = cast("list[JsonValue]", loaded)[0]
    return isinstance(first, dict) and "tcValue" in first


def serialize_rows(rows: Sequence[ParameterRow]) -> str:
    """The parameter table text of ``rows`` (every value written as a string)."""
    table: list[JsonValue] = [
        {
            "section": row.section,
            "name": row.name,
            "value": str(row.value),
            "tcValue": None if row.tc_value is None else str(row.tc_value),
            "rgbValue": str(row.rgb_value),
            "wValue": str(row.w_value),
            "sceneActive": str(row.scene_active),
            "blindValue": str(row.blind_value),
            "slatValue": str(row.slat_value),
            "valueStr": row.value_text,
        }
        for row in rows
    ]
    return dumps(table)


# --- scenes ------------------------------------------------------------------------


def _scene_from_json(item: Mapping[str, JsonValue], index: int) -> SceneItem:
    items = item.get("DaliDeviceItems")
    return SceneItem(
        number=_int(item.get("Num"), index),
        header=_str(item.get("Header")),
        display_name=_str(item.get("DisplayName")),
        user_name=_str(item.get("UserName")),
        active=_bool(item.get("IsActive")),
        value=_int(item.get("SceneValue")),
        tc_value=_int(item.get("SceneTcValue"), 4000),
        tc_enabled=_bool(item.get("IsTcEnabled", True)),
        rgb_value=_str(item.get("SceneRgbValue")) or "#FF000000",
        w_value=_int(item.get("SceneWValue"), 254),
        blind_value=_int(item.get("SceneBlindValue")),
        slat_value=_int(item.get("SceneSlatValue")),
        contains_colour_control=_bool(item.get("IsContainColorControl")),
        device_items=tuple(cast("list[JsonValue]", items))
        if isinstance(items, list)
        else (),
    )


def scene_to_json(scene: SceneItem) -> dict[str, JsonValue]:
    return {
        "Header": scene.header,
        "DisplayName": scene.display_name,
        "UserName": scene.user_name,
        "IsActive": scene.active,
        "SceneValue": scene.value,
        "SceneTcValue": scene.tc_value,
        "IsTcEnabled": scene.tc_enabled,
        "SceneRgbValue": scene.rgb_value,
        "SceneWValue": scene.w_value,
        "SceneBlindValue": scene.blind_value,
        "SceneSlatValue": scene.slat_value,
        "Num": scene.number,
        "IsContainColorControl": scene.contains_colour_control,
        "DaliDeviceItems": list(scene.device_items),
    }


def _scenes_from_json(value: JsonValue) -> tuple[SceneItem, ...]:
    if not isinstance(value, list):
        return DEFAULT_SCENES
    return tuple(
        _scene_from_json(cast("dict[str, JsonValue]", item), index)
        for index, item in enumerate(value)
        if isinstance(item, dict)
    )


# --- devices -------------------------------------------------------------------


def device_from_json(fields: Mapping[str, JsonValue]) -> DaliDevice:
    """A device from its stored object."""
    instance = fields.get("instanceType")
    instance_text = instance if isinstance(instance, str) else ""
    table = fields.get("parameters")
    return DaliDevice(
        id=_int(fields.get("id")),
        name=_str(fields.get("Name")),
        device_type=_int(fields.get("device_type"), 255),
        short_address=_int(fields.get("short_address"), 255),
        part_number=_int(fields.get("part_number")),
        major_version=_int(fields.get("DevMajorVersion")),
        minor_version=_int(fields.get("DevMinorVersion")),
        version=_str(fields.get("version")),
        serial0=_int(fields.get("DevSerialNum0")),
        serial1=_int(fields.get("DevSerialNum1")),
        random_h=_int(fields.get("randomH")),
        random_m=_int(fields.get("randomM")),
        random_l=_int(fields.get("randomL")),
        feature=_int(fields.get("feature")),
        location=_str(fields.get("location")),
        device_number=_int(fields.get("device_number")),
        line=_int(fields.get("belongto_ch")),
        room=_int(fields.get("belongto_room")),
        blue=_str(fields.get("belongto_blue")),
        virtual=_bool(fields.get("isVirtual", True)),
        instance_type="" if instance_text == "null" else instance_text,
        channels=_int(fields.get("channelNum")),
        min_level=_int(fields.get("MinLev")),
        tc_min=_int(fields.get("TcMin"), 2700),
        tc_max=_int(fields.get("TcMax"), 6535),
        next_type1=_int(fields.get("transferNextType1")),
        next_type2=_int(fields.get("transferNextType2")),
        group_text=_str(fields.get("group_str")),
        scene_text=_str(fields.get("scene_str")),
        scenes=_scenes_from_json(fields.get("SceneItems")),
        parameters=parse_rows(table if isinstance(table, str) else None),
        fields=dict(fields),
    )


# Typed attribute -> stored key.
_DEVICE_JSON_KEYS: dict[str, str] = {
    "id": "id",
    "name": "Name",
    "device_type": "device_type",
    "short_address": "short_address",
    "part_number": "part_number",
    "major_version": "DevMajorVersion",
    "minor_version": "DevMinorVersion",
    "version": "version",
    "serial0": "DevSerialNum0",
    "serial1": "DevSerialNum1",
    "random_h": "randomH",
    "random_m": "randomM",
    "random_l": "randomL",
    "feature": "feature",
    "location": "location",
    "device_number": "device_number",
    "line": "belongto_ch",
    "room": "belongto_room",
    "blue": "belongto_blue",
    "virtual": "isVirtual",
    "instance_type": "instanceType",
    "channels": "channelNum",
    "min_level": "MinLev",
    "tc_min": "TcMin",
    "tc_max": "TcMax",
    "next_type1": "transferNextType1",
    "next_type2": "transferNextType2",
    "group_text": "group_str",
    "scene_text": "scene_str",
    "scenes": "SceneItems",
    "parameters": "parameters",
}


def device_to_json(device: DaliDevice) -> dict[str, JsonValue]:
    """The object of ``device``: the stored keys, with the typed attributes that
    differ from them written over them."""
    out: dict[str, JsonValue] = dict(device.fields)
    stored = device_from_json(device.fields)
    for attribute, key in _DEVICE_JSON_KEYS.items():
        value: object = getattr(device, attribute)
        if key in out and value == getattr(stored, attribute):
            continue
        if attribute == "scenes":
            out[key] = [scene_to_json(scene) for scene in device.scenes]
        elif attribute == "parameters":
            rows = device.parameters
            out[key] = None if rows is None else serialize_rows(rows)
        else:
            out[key] = cast("JsonValue", value)
    return out


# --- project -----------------------------------------------------------------------


def _gateway_from_json(item: Mapping[str, JsonValue]) -> Gateway:
    main_type = _int(item.get("MainEquipType"), 2)
    if main_type == 1:
        raise BegBlobError("time switch entries are not supported")
    devices = item.get("devices")
    if not isinstance(devices, list):
        raise BegBlobError("gateway without devices")
    names = item.get("SavedSceneName")
    mac = _str(item.get("id"))
    uuid = _str(item.get("uuid", mac))
    return Gateway(
        name=_str(item.get("name")),
        main_type=main_type,
        description=_str(item.get("sub_name")),
        online=_bool(item.get("IsOnline")),
        virtual=_bool(item.get("IsVirtual")),
        version=_str(item.get("version")),
        hw_version=_str(item.get("hwVersion")),
        address=_str(item.get("Ip")),
        mac=mac,
        from_ble=_str(item.get("isFromBle")) == "t",
        scene_names=tuple(names.split(","))
        if isinstance(names, str)
        else DEFAULT_SCENE_NAMES,
        devices=_with_unique_ids(
            [
                device_from_json(_object(device, f"device {index}"))
                for index, device in enumerate(cast("list[JsonValue]", devices))
            ]
        ),
        uuid=None if uuid == mac else uuid,
        extra=_without(item, (*_GATEWAY_KEYS, "devices")),
    )


def _without(
    item: Mapping[str, JsonValue], keys: Sequence[str]
) -> dict[str, JsonValue]:
    return {key: value for key, value in item.items() if key not in keys}


def _object(item: JsonValue, what: str) -> dict[str, JsonValue]:
    """An entry of a list of gateways or devices; one that is no object is refused, as
    leaving it out would lose it at the next save."""
    if not isinstance(item, dict):
        raise BegBlobError(f"{what} is not an object")
    return cast("dict[str, JsonValue]", item)


def _with_unique_ids(devices: list[DaliDevice]) -> tuple[DaliDevice, ...]:
    """The devices with their stored ids, or numbered again in their order (from 1)
    when an id is missing, not a whole number or used twice; the app gives the
    devices new ids on every load."""
    ids = [device.fields.get("id") for device in devices]
    numbers = {
        i for i in ids if isinstance(i, int) and not isinstance(i, bool) and i >= 0
    }
    if len(numbers) == len(ids):
        return tuple(devices)
    return tuple(
        replace(device, id=number, fields={**device.fields, "id": number})
        for number, device in enumerate(devices, 1)
    )


def _project_from_json(root: JsonValue) -> Project:
    if not isinstance(root, dict):
        raise BegBlobError("not a JSON object")
    if "DaliInfo" in root or "ItemMainEquipments" in root:
        raise BegBlobError("an older blob format, which is not supported")
    wrapped = root.get("Project")
    others: tuple[JsonValue, ...] = ()
    around: dict[str, JsonValue] = {}
    if isinstance(wrapped, list) and wrapped and isinstance(wrapped[0], dict):
        others = tuple(wrapped[1:])
        around = _without(root, ("Project",))
        root = cast("dict[str, JsonValue]", wrapped[0])
    gateways = root.get("Devices")
    if not isinstance(gateways, list):
        raise BegBlobError("no gateway list")
    return Project(
        id=_str(root.get("Id")),
        name=_str(root.get("Name")),
        date=_str(root.get("Date")),
        customer=_str(root.get("Customer")),
        integrator_company=_str(root.get("IntegratorCompany")),
        integrator_person=_str(root.get("IntegratorPerson")),
        programming_version=_str(root.get("ProgrammingVersion")),
        description=_str(root.get("Description")),
        gateways=tuple(
            _gateway_from_json(_object(item, f"gateway {index}"))
            for index, item in enumerate(cast("list[JsonValue]", gateways))
        ),
        extra=_without(root, (*_PROJECT_KEYS, "Devices")),
        others=others,
        around=around,
    )


_KEY_INSIDE = re.compile(r'","\w+":"')


def _read_fields(
    text: str, pos: int, keys: tuple[str, ...], end: str
) -> tuple[dict[str, JsonValue], int]:
    """Reads the unescaped ``"key":"value"`` pairs the app writes by hand, up to
    ``end``; each value ends where the next key starts."""
    values: dict[str, JsonValue] = {}
    start = f'{{"{keys[0]}":"'
    if not text.startswith(start, pos):
        raise BegBlobError(f"expected {start!r} at {pos}")
    pos += len(start)
    for index, key in enumerate(keys):
        boundary = f'","{keys[index + 1]}":"' if index + 1 < len(keys) else f'",{end}'
        found = text.find(boundary, pos)
        if found < 0:
            raise BegBlobError(f"value of {key!r} has no end")
        value = text[pos:found]
        if _KEY_INSIDE.search(value):
            # A key not known here cannot be told from the text before it.
            raise BegBlobError(f"unknown key after {key!r}")
        values[key] = value
        pos = found + len(boundary)
    return values, pos


def _parse_lenient(text: str) -> Project:
    decoder = json.JSONDecoder()
    pos = len('{"Project":[') if text.startswith('{"Project":[') else 0
    project, pos = _read_fields(text, pos, _PROJECT_KEYS, '"Devices":[')
    gateways: list[JsonValue] = []
    while pos < len(text) and text[pos] != "]":
        gateway, pos = _read_fields(text, pos, _GATEWAY_KEYS, '"devices":')
        try:
            devices, pos = decoder.raw_decode(text, pos)
        except json.JSONDecodeError as error:
            raise BegBlobError("device list is not JSON") from error
        gateway["devices"] = cast("JsonValue", devices)
        gateways.append(gateway)
        if not text.startswith("}", pos):
            raise BegBlobError(f"expected '}}' at {pos}")
        pos += 1
        if text.startswith(",", pos):
            pos += 1
    closing = "]}]}" if text.startswith('{"Project":[') else "]}"
    if text[pos:] != closing:
        raise BegBlobError(f"expected {closing!r} at {pos}")
    project["Devices"] = gateways
    return _project_from_json(project)


def parse_blob(data: bytes | str) -> Project:
    """The project of a blob (UTF-8 with or without BOM)."""
    text = _text(data).strip()
    try:
        root = json.loads(text)
    except json.JSONDecodeError:
        return _parse_lenient(text)
    return _project_from_json(cast("JsonValue", root))


def _members(pairs: Iterable[tuple[str, JsonValue]]) -> str:
    return ",".join(f"{dumps(key)}:{dumps(value)}" for key, value in pairs)


def _gateway_json(gateway: Gateway) -> str:
    devices = sorted(gateway.devices, key=lambda device: not is_cg(device.device_type))
    header: list[tuple[str, str]] = [
        ("name", gateway.name),
        ("MainEquipType", str(gateway.main_type)),
        ("sub_name", gateway.description),
        ("IsOnline", str(gateway.online)),
        ("IsVirtual", str(gateway.virtual)),
        ("version", gateway.version),
        ("hwVersion", gateway.hw_version),
        ("Ip", gateway.address),
        ("id", gateway.mac),
        ("isFromBle", "t" if gateway.from_ble else "f"),
        ("SavedSceneName", ",".join(gateway.scene_names)),
        ("uuid", gateway.mac if gateway.uuid is None else gateway.uuid),
    ]
    body = _members([*header, *gateway.extra.items()])
    listed = ",".join(dumps(device_to_json(device)) for device in devices)
    return f'{{{body},"devices":[{listed}]}}'


def serialize_blob(project: Project) -> bytes:
    """The blob of ``project`` (UTF-8 without BOM, as the app stores it)."""
    header: list[tuple[str, str]] = [
        ("Id", project.id),
        ("Name", project.name),
        ("Date", project.date),
        ("Customer", project.customer),
        ("IntegratorCompany", project.integrator_company),
        ("IntegratorPerson", project.integrator_person),
        ("ProgrammingVersion", project.programming_version),
        ("Description", project.description),
    ]
    body = _members([*header, *project.extra.items()])
    gateways = ",".join(_gateway_json(gateway) for gateway in project.gateways)
    projects = ",".join(
        [f'{{{body},"Devices":[{gateways}]}}', *map(dumps, project.others)]
    )
    around = "".join(f",{_members([pair])}" for pair in project.around.items())
    return f'{{"Project":[{projects}]{around}}}'.encode()


def parse_device_file(data: bytes | str) -> DaliDevice:
    """The device of a ``.dali`` file."""
    try:
        root = json.loads(_text(data).strip())
    except json.JSONDecodeError as error:
        raise BegBlobError("device file is not JSON") from error
    if not isinstance(root, dict) or "device_type" not in root:
        raise BegBlobError("not a device file")
    return device_from_json(cast("dict[str, JsonValue]", root))


def serialize_device_file(device: DaliDevice) -> bytes:
    """The ``.dali`` file of ``device`` (UTF-8 with BOM)."""
    return (BOM + dumps(device_to_json(device))).encode()


def is_cg(device_type: int) -> bool:
    """Whether a device type is control gear (a lamp) rather than a control device."""
    return device_type < 100 or device_type == 254
