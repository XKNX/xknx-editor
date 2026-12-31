"""The configuration the manufacturer's app keeps in a device's ``device_config_data``: one XML
document per entity (device, channels, function stacks, sensors, outputs, scenes, ...), which
refer to each other by integer ids. Read only: every entity keeps its document (``xml``), and
the kinds not modelled here keep all their fields in ``fields``.

A channel's functions form a tree: the channel names the reference (``FunctionRef``) of its
root container, a container names the references of its children, and each reference names a
function and its priority (the higher, the higher in the stack). Several references of one
function share it: a change to it applies to all of them.
"""

from __future__ import annotations

import base64
import binascii
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TypedDict

from .store import Store, StoreItem, parse_store

# The storage schema the app writes; it updates older ones itself when it opens a device.
STORAGE_VERSION = 10
VERSION_ITEM = "M-00EE-version1"

_XSI = "{http://www.w3.org/2001/XMLSchema-instance}"
_ITEM_NUMBER = re.compile(r"(\d+)$")
# Element names of the items of a list of simple values.
_LIST_ITEMS = frozenset(
    {"int", "string", "boolean", "long", "short", "byte", "unsignedByte", "double"}
)

type Field = str | tuple[Field, ...] | Mapping[str, Field] | None
"""An element read without a model: its text (``None`` when nil), a list of its children's
values, or its children by name (with ``"xsi:type"`` for the kind of a polymorphic one). An
element with a single child of a complex type reads as a mapping, an empty list as ``""``."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Variant:
    """A polymorphic value the model keeps generically: its kind and fields."""

    kind: str
    fields: Mapping[str, Field]


@dataclass(frozen=True, slots=True, kw_only=True)
class StorageVersion:
    id: int
    version: int
    dca_version: str | None
    dca_config_version: str | None
    # "DCA" for the configuration app itself, another name for another app of the manufacturer.
    config_app: str | None
    # MD5 of the configuration blob the parameters were last made from.
    dca_config_hash: bytes
    xml: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class DeviceSettings:
    description: str | None
    device_led_state: str
    limit_underparts: str
    control_philosophy: str
    logging_config: str
    is_debug_logging_active: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class JaxDevice:
    id: int
    external_id: str | None
    # Ticks of the last download, None before the first.
    last_download_date: int | None
    settings: DeviceSettings | None
    channel_ids: tuple[int, ...]
    # The device's LED outputs and wire sensors (its local inputs).
    output_ids: tuple[int, ...]
    sensor_ids: tuple[int, ...]
    xml: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class Channel:
    id: int
    number: int
    name: str | None
    is_active: bool
    output_ids: tuple[int, ...]
    sensor_ids: tuple[int, ...]
    root_function_ref_id: int
    scene_ids: tuple[int, ...]
    xml: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class FunctionRef:
    id: int
    priority_row: int
    function_id: int
    xml: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class LockSet:
    trigger_event: int


@dataclass(frozen=True, slots=True, kw_only=True)
class LockLimit:
    is_used: bool
    limit_type: str
    angle_free_from: int
    angle_free_to: int
    height_free_from: int
    height_free_to: int
    position_free_from: str
    position_free_to: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LockReset:
    trigger_event: int
    # Milliseconds.
    reset_timeout: int
    underparts: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandBehaviour:
    is_used: bool
    # Flags separated by spaces (Safety, Automatic, Operation), "None" for none.
    usage: str
    command_repeating_after_lock: str
    command_reset_trigger: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Function:
    """A function of a kind without a model of its own is this class, with its ``kind``."""

    id: int
    kind: str
    description: str | None
    semantic_id: str | None
    lock_set: LockSet | None
    lock_limit: LockLimit | None
    lock_reset: LockReset | None
    command_behaviour: CommandBehaviour | None
    sensor_ids: tuple[int, ...]
    output_ids: tuple[int, ...]
    fields: Mapping[str, Field] = field(default_factory=dict[str, Field], repr=False)
    xml: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class ContainerFunction(Function):
    """A function holding others (by the ids of their references); the kinds without a class
    of their own (path, switch, room template) are this class."""

    children_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class VerticalContainerFunction(ContainerFunction):
    """Children one above the other: a stack by priority (a channel's root)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class HorizontalContainerFunction(ContainerFunction):
    """Children side by side, of equal rank."""


@dataclass(frozen=True, slots=True, kw_only=True)
class WireChannelFunction(Function):
    """A function a local input (``input_type`` "Wire") or the bus drives, with a LED it may
    light; the commands (kinds NormalCommandFunction and SecureCommandFunction) are this
    class."""

    wire_sensor_id: int | None
    contact_one: str | None
    contact_two: str | None
    send_to_led_type: str
    led_output_id: int | None
    input_type: str
    sensor_knx_objects: str


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationFunction(WireChannelFunction):
    """Operation; also the kind OperationAutomaticFunction."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ShutterSettings:
    manufacturer_id: int
    product_family_id: int
    product_type_id: int
    product_id: int
    real_product_id: int
    strain_textil: str
    # Milliseconds, as all durations below.
    slat_turnover_time_unit: int
    slat_turnover_time_unit_open: int
    step_duration_time: int
    step_behaviour: str
    move_strategy: str
    strike_out_time_up: int
    strike_out_time_down: int
    play_turnover: int
    murks_close_start_down_time: int
    murks_close_start_up_time: int
    murks_close_stop_time: int
    murks_open_start_time: int


@dataclass(frozen=True, slots=True, kw_only=True)
class MotorDiagnosticSettings:
    movetime_limit_tol: int
    heatup_duration: int
    cooldown_duration: int
    thermal_protection_threshold: int
    diagnostic_reverse_movement_duration: int


@dataclass(frozen=True, slots=True, kw_only=True)
class MotorSettings:
    model: str
    edition: str
    motor_id: int
    relay_switch_duration: int
    transit_time_measurement: str
    transit_time_up_duration: int
    transit_time_down_duration: int
    shutdown_follow_up_duration_up: int
    shutdown_follow_up_duration_down: int
    warmup_delay_duration: int
    motor_input_inversion: str
    diagnostic_settings: MotorDiagnosticSettings | None


@dataclass(frozen=True, slots=True, kw_only=True)
class PPositionSettings:
    shading_position: str
    p1_duration: int
    p1_dependency: str
    p2_duration: int
    p2_dependency: str
    p3_duration: int
    p3_dependency: str
    p4_duration: int
    p4_dependency: str
    # Percent.
    position_correction: int


@dataclass(frozen=True, slots=True, kw_only=True)
class InitialReaction:
    reaction: str
    angle: int
    height: int
    pn_position: str


@dataclass(frozen=True, slots=True, kw_only=True)
class InitialBehaviour:
    bus_interrupt: InitialReaction | None
    bus_return: InitialReaction | None
    power_return: InitialReaction | None
    system_reset: InitialReaction | None


@dataclass(frozen=True, slots=True, kw_only=True)
class Feedback:
    send_position: str
    feedback_preventable: str
    resend: str
    send_at_percentage: str


@dataclass(frozen=True, slots=True, kw_only=True)
class StatusFeedback:
    # Deactivated, OneBit or Rgb.
    feedback: str
    active_rgb_value: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ChannelFeedback:
    inactive_rgb_color: int
    inactive_rgb_color_availability: int
    # By status name (FinalPositionTop, ..., ChannelDefect), in the order stored.
    statuses: Mapping[str, StatusFeedback]


@dataclass(frozen=True, slots=True, kw_only=True)
class FeedbackLimit:
    feedback: str
    limit: int
    resend: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FeedbackStatistic:
    operating_hours_motor: FeedbackLimit | None
    operating_hours_shutter: FeedbackLimit | None
    operation_cycle_motor: FeedbackLimit | None
    operation_cycle_relay: FeedbackLimit | None
    motor_overcurrent: str
    motor_power: str
    device_voltage: str


@dataclass(frozen=True, slots=True, kw_only=True)
class FeedbackGlt:
    glt_object_send: str
    glt_coding: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ChannelSettingsFunction(Function):
    """The product, motor, positions, behaviour and feedback of a channel."""

    shutter_settings: ShutterSettings | None
    motor_settings: MotorSettings | None
    p_position_settings: PPositionSettings | None
    initial_behaviour: InitialBehaviour | None
    feedback: Feedback | None
    channel_feedback: ChannelFeedback | None
    feedback_statistic: FeedbackStatistic | None
    feedback_glt: FeedbackGlt | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ComObjectRef:
    """A group object of the device (by its number) and what it serves for."""

    number: int
    group_identifier: str | None
    com_object_type: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Sensor:
    """An input; a kind without a class of its own is this class."""

    id: int
    kind: str
    description: str | None
    xml: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class KnxSensor(Sensor):
    """An input from the bus, through a group object."""

    com_object: ComObjectRef | None


@dataclass(frozen=True, slots=True, kw_only=True)
class WireSensor(Sensor):
    """A local input of the device."""

    number: int
    # Contacts separated by spaces (Up, Down1, Down).
    contact_mask: str
    settings: Variant | None
    output_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Output:
    """An output; a kind without a class of its own is this class."""

    id: int
    kind: str
    xml: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class KnxOutput(Output):
    """A feedback to the bus, through a group object."""

    com_object: ComObjectRef | None


@dataclass(frozen=True, slots=True, kw_only=True)
class LedOutput(Output):
    """A LED of the device."""

    number: int
    settings: Variant | None
    sensor_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SceneMoveCommand:
    type: str
    angle: int
    height: int
    position: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Scene:
    id: int
    number: int
    description: str | None
    move_command: SceneMoveCommand | None
    lock_active: str | None
    xml: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class GrObjSector:
    """A sector address of the manufacturer's own group object."""

    id: int
    sector_address: int
    xml: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class Metadata:
    """What the app had selected when it was closed."""

    id: int
    selection: Variant | None
    xml: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class StackEntry:
    """A function in a channel's stack: ``shared`` when more than one reference uses it,
    ``channels`` the numbers of the channels whose stacks hold it, ``sensors`` and
    ``outputs`` the inputs and outputs it uses (its wire sensor and LED too), ``children``
    a container's entries, highest priority first."""

    ref: FunctionRef
    function: Function | None
    shared: bool
    channels: tuple[int, ...]
    sensors: tuple[Sensor, ...]
    outputs: tuple[Output, ...]
    children: tuple[StackEntry, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Configuration:
    store: Store = field(repr=False)
    version: StorageVersion
    device: JaxDevice | None
    # By number.
    channels: tuple[Channel, ...]
    function_refs: Mapping[int, FunctionRef]
    functions: Mapping[int, Function]
    sensors: Mapping[int, Sensor]
    outputs: Mapping[int, Output]
    scenes: Mapping[int, Scene]
    sectors: Mapping[int, GrObjSector]
    metadata: Metadata | None
    # Items of a kind not read here.
    others: tuple[StoreItem, ...]

    def references(self, function_id: int) -> tuple[FunctionRef, ...]:
        """The references of a function: more than one when it is shared."""
        return tuple(
            r for r in self.function_refs.values() if r.function_id == function_id
        )

    def root(self, channel: Channel) -> StackEntry | None:
        """The entry of the channel's root container."""
        ref = self.function_refs.get(channel.root_function_ref_id)
        if ref is None:
            return None
        counts: dict[int, int] = {}
        for r in self.function_refs.values():
            counts[r.function_id] = counts.get(r.function_id, 0) + 1
        return self._entry(ref, counts, self._function_channels(), frozenset())

    def stack(self, channel: Channel) -> tuple[StackEntry, ...]:
        """The channel's functions, highest priority first."""
        root = self.root(channel)
        return () if root is None else root.children

    def group_objects(self) -> dict[int, tuple[KnxSensor | KnxOutput, ...]]:
        """The sensors and outputs on each group object, by its number."""
        found: dict[int, list[KnxSensor | KnxOutput]] = {}
        for entity in (*self.sensors.values(), *self.outputs.values()):
            if (
                isinstance(entity, KnxSensor | KnxOutput)
                and entity.com_object is not None
            ):
                found.setdefault(entity.com_object.number, []).append(entity)
        return {n: tuple(found[n]) for n in sorted(found)}

    def _children(self, function: Function | None) -> list[FunctionRef]:
        if not isinstance(function, ContainerFunction):
            return []
        refs = [
            self.function_refs[i]
            for i in function.children_ids
            if i in self.function_refs
        ]
        return sorted(refs, key=lambda r: -r.priority_row)

    def _function_channels(self) -> dict[int, tuple[int, ...]]:
        found: dict[int, set[int]] = {}
        for channel in self.channels:
            pending = [self.function_refs.get(channel.root_function_ref_id)]
            seen: set[int] = set()
            while pending:
                ref = pending.pop()
                if ref is None or ref.id in seen:
                    continue
                seen.add(ref.id)
                found.setdefault(ref.function_id, set()).add(channel.number)
                pending.extend(self._children(self.functions.get(ref.function_id)))
        return {f: tuple(sorted(numbers)) for f, numbers in found.items()}

    def _entry(
        self,
        ref: FunctionRef,
        counts: Mapping[int, int],
        channels: Mapping[int, tuple[int, ...]],
        path: frozenset[int],
    ) -> StackEntry:
        function = self.functions.get(ref.function_id)
        sensor_ids: list[int] = []
        output_ids: list[int] = []
        if function is not None:
            sensor_ids.extend(function.sensor_ids)
            output_ids.extend(function.output_ids)
        if isinstance(function, WireChannelFunction):
            if function.wire_sensor_id is not None:
                sensor_ids.append(function.wire_sensor_id)
            if function.led_output_id is not None:
                output_ids.append(function.led_output_id)
        inner = path | {ref.id}
        return StackEntry(
            ref=ref,
            function=function,
            shared=counts.get(ref.function_id, 0) > 1,
            channels=channels.get(ref.function_id, ()),
            sensors=tuple(
                self.sensors[i] for i in dict.fromkeys(sensor_ids) if i in self.sensors
            ),
            outputs=tuple(
                self.outputs[i] for i in dict.fromkeys(output_ids) if i in self.outputs
            ),
            children=tuple(
                self._entry(child, counts, channels, inner)
                for child in self._children(function)
                if child.id not in inner
            ),
        )


def configuration(data: bytes) -> Configuration:
    """Read the binary data ``device_config_data``. Only the current storage schema is read;
    one written by an older version of the app is refused with a message to open the device
    in the app once (which updates it)."""
    store = parse_store(data)
    item = store.get(VERSION_ITEM)
    version = (
        _storage_version(_document(item))
        if item is not None
        else StorageVersion(
            id=1,
            version=0,
            dca_version=None,
            dca_config_version=None,
            config_app=None,
            dca_config_hash=b"",
        )
    )
    if version.version < STORAGE_VERSION:
        raise ValueError(
            f"The configuration was saved by an older version of the manufacturer's app "
            f"(storage version {version.version}): open the device once in the "
            f"manufacturer's app to update it"
        )
    if version.version > STORAGE_VERSION:
        raise ValueError(
            f"The configuration was saved by a newer version of the manufacturer's app "
            f"(storage version {version.version}), which is not supported"
        )
    devices: list[JaxDevice] = []
    channels: list[Channel] = []
    refs: dict[int, FunctionRef] = {}
    functions: dict[int, Function] = {}
    sensors: dict[int, Sensor] = {}
    outputs: dict[int, Output] = {}
    scenes: dict[int, Scene] = {}
    sectors: dict[int, GrObjSector] = {}
    metadata: list[Metadata] = []
    others: list[StoreItem] = []
    for item in store.items:
        if item.identifier == VERSION_ITEM:
            continue
        document = _document(item)
        root = document.root
        match root.tag:
            case "JaxDevice":
                devices.append(_device(document))
            case "Channel":
                channels.append(_channel(document))
            case "FunctionRef":
                ref = _function_ref(document)
                refs[ref.id] = ref
            case "Function":
                function = _function(document)
                functions[function.id] = function
            case "Sensor":
                sensor = _sensor(document)
                sensors[sensor.id] = sensor
            case "Output":
                output = _output(document)
                outputs[output.id] = output
            case "Scene":
                scene = _scene(document)
                scenes[scene.id] = scene
            case "GrObjSector":
                sector = _sector(document)
                sectors[sector.id] = sector
            case "Metadata":
                metadata.append(_metadata(document))
            case _:
                others.append(item)
    return Configuration(
        store=store,
        version=version,
        device=devices[0] if devices else None,
        channels=tuple(sorted(channels, key=lambda c: c.number)),
        function_refs=refs,
        functions=functions,
        sensors=sensors,
        outputs=outputs,
        scenes=scenes,
        sectors=sectors,
        metadata=metadata[0] if metadata else None,
        others=tuple(others),
    )


@dataclass(frozen=True, slots=True)
class _Document:
    root: ET.Element
    xml: str
    # The id the item's identifier ends with, for an entity without an Id of its own.
    number: int


def _document(item: StoreItem) -> _Document:
    xml = item.text()
    try:
        root = ET.fromstring(xml.encode())
    except (ET.ParseError, LookupError) as error:
        raise ValueError(f"Item {item.identifier} is not readable: {error}") from error
    found = _ITEM_NUMBER.search(item.identifier or "")
    return _Document(root, xml, int(found.group(1)) if found else 0)


def _child(element: ET.Element, tag: str) -> ET.Element | None:
    found = element.find(tag)
    if found is None or found.get(f"{_XSI}nil") == "true":
        return None
    return found


def _text(element: ET.Element, tag: str) -> str | None:
    found = _child(element, tag)
    return None if found is None else found.text or ""


def _str(element: ET.Element, tag: str, default: str = "") -> str:
    found = _text(element, tag)
    return default if found is None else found


def _number(text: str, tag: str) -> int:
    try:
        return int(text)
    except ValueError as error:
        raise ValueError(f"{tag} is not a number: {text!r}") from error


def _int(element: ET.Element, tag: str, default: int = 0) -> int:
    found = _text(element, tag)
    return default if found is None or not found.strip() else _number(found, tag)


def _optional_int(element: ET.Element, tag: str) -> int | None:
    found = _text(element, tag)
    return None if found is None or not found.strip() else _number(found, tag)


def _bool(element: ET.Element, tag: str, default: bool = False) -> bool:
    found = _text(element, tag)
    return default if found is None else found.strip() == "true"


def _ints(element: ET.Element, tag: str) -> tuple[int, ...]:
    found = _child(element, tag)
    if found is None:
        return ()
    return tuple(_number(e.text or "", tag) for e in found)


def _id(document: _Document) -> int:
    return _int(document.root, "Id", document.number)


def _optional[T](
    element: ET.Element, tag: str, parse: Callable[[ET.Element], T]
) -> T | None:
    found = _child(element, tag)
    return None if found is None else parse(found)


def _field(element: ET.Element) -> Field:
    if element.get(f"{_XSI}nil") == "true":
        return None
    children = list(element)
    if not children:
        return element.text or ""
    tags = {c.tag for c in children}
    if len(tags) == 1 and (len(children) > 1 or children[0].tag in _LIST_ITEMS):
        return tuple(_field(c) for c in children)
    return _fields(element)


def _fields(element: ET.Element) -> dict[str, Field]:
    found: dict[str, Field] = {}
    kind = element.get(f"{_XSI}type")
    if kind is not None:
        found["xsi:type"] = kind
    for child in element:
        found[child.tag] = _field(child)
    return found


def _variant(element: ET.Element) -> Variant:
    fields = _fields(element)
    fields.pop("xsi:type", None)
    return Variant(kind=element.get(f"{_XSI}type") or element.tag, fields=fields)


def _storage_version(document: _Document) -> StorageVersion:
    root = document.root
    hash_text = "".join(_str(root, "DcaConfigHash").split())
    try:
        config_hash = base64.b64decode(hash_text, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError(f"DcaConfigHash is not base64: {hash_text!r}") from error
    return StorageVersion(
        id=_id(document),
        version=_int(root, "Version"),
        dca_version=_text(root, "DcaVersion"),
        dca_config_version=_text(root, "DcaConfigVersion"),
        config_app=_text(root, "ConfigApp"),
        dca_config_hash=config_hash,
        xml=document.xml,
    )


def _device_settings(element: ET.Element) -> DeviceSettings:
    return DeviceSettings(
        description=_text(element, "Description"),
        device_led_state=_str(element, "DeviceLedState"),
        limit_underparts=_str(element, "LimitUnderparts"),
        control_philosophy=_str(element, "ControlPhilosophy"),
        logging_config=_str(element, "LoggingConfig", "Active"),
        is_debug_logging_active=_bool(element, "IsDebugLoggingActive"),
    )


def _device(document: _Document) -> JaxDevice:
    root = document.root
    return JaxDevice(
        id=_id(document),
        external_id=_text(root, "ExternalId"),
        last_download_date=_optional_int(root, "LastDownloadDate"),
        settings=_optional(root, "Settings", _device_settings),
        channel_ids=_ints(root, "ChannelIds"),
        output_ids=_ints(root, "OutputIds"),
        sensor_ids=_ints(root, "SensorIds"),
        xml=document.xml,
    )


def _channel(document: _Document) -> Channel:
    root = document.root
    return Channel(
        id=_id(document),
        number=_int(root, "Number"),
        name=_text(root, "Name"),
        is_active=_bool(root, "IsActive", True),
        output_ids=_ints(root, "OutputIds"),
        sensor_ids=_ints(root, "SensorIds"),
        root_function_ref_id=_int(root, "RootFunctionRefId"),
        scene_ids=_ints(root, "SceneIds"),
        xml=document.xml,
    )


def _function_ref(document: _Document) -> FunctionRef:
    root = document.root
    return FunctionRef(
        id=_id(document),
        priority_row=_int(root, "PriorityRow"),
        function_id=_int(root, "FunctionId"),
        xml=document.xml,
    )


def _lock_set(element: ET.Element) -> LockSet:
    return LockSet(trigger_event=_int(element, "TriggerEvent"))


def _lock_limit(element: ET.Element) -> LockLimit:
    return LockLimit(
        is_used=_bool(element, "IsUsed"),
        limit_type=_str(element, "LimitType"),
        angle_free_from=_int(element, "AngleFreeFrom"),
        angle_free_to=_int(element, "AngleFreeTo"),
        height_free_from=_int(element, "HeightFreeFrom"),
        height_free_to=_int(element, "HeightFreeTo"),
        position_free_from=_str(element, "PositionFreeFrom"),
        position_free_to=_str(element, "PositionFreeTo"),
    )


def _lock_reset(element: ET.Element) -> LockReset:
    return LockReset(
        trigger_event=_int(element, "TriggerEvent"),
        reset_timeout=_int(element, "ResetTimeout"),
        underparts=_str(element, "Underparts"),
    )


def _command_behaviour(element: ET.Element) -> CommandBehaviour:
    return CommandBehaviour(
        is_used=_bool(element, "IsUsed"),
        usage=_str(element, "Usage"),
        command_repeating_after_lock=_str(element, "CommandRepeatingAfterLock"),
        command_reset_trigger=_str(element, "CommandResetTrigger", "OnLockReset"),
    )


class _FunctionFields(TypedDict):
    id: int
    kind: str
    description: str | None
    semantic_id: str | None
    lock_set: LockSet | None
    lock_limit: LockLimit | None
    lock_reset: LockReset | None
    command_behaviour: CommandBehaviour | None
    sensor_ids: tuple[int, ...]
    output_ids: tuple[int, ...]
    fields: Mapping[str, Field]
    xml: str


_CONTAINERS: dict[str, type[ContainerFunction]] = {
    "VerticalContainerFunction": VerticalContainerFunction,
    "HorizontalContainerFunction": HorizontalContainerFunction,
}
_OPERATIONS = frozenset({"OperationFunction", "OperationAutomaticFunction"})
_COMMANDS = frozenset({"NormalCommandFunction", "SecureCommandFunction"})


def _function(document: _Document) -> Function:
    root = document.root
    kind = root.get(f"{_XSI}type") or ""
    common = _FunctionFields(
        id=_id(document),
        kind=kind,
        description=_text(root, "Description"),
        semantic_id=_text(root, "SemanticId"),
        lock_set=_optional(root, "LockSet", _lock_set),
        lock_limit=_optional(root, "LockLimit", _lock_limit),
        lock_reset=_optional(root, "LockReset", _lock_reset),
        command_behaviour=_optional(root, "CommandBehaviour", _command_behaviour),
        sensor_ids=_ints(root, "SensorIds"),
        output_ids=_ints(root, "OutpuIds"),
        fields=_fields(root),
        xml=document.xml,
    )
    if kind == "ChannelSettingsFunction":
        return _channel_settings(root, common)
    if kind in _OPERATIONS | _COMMANDS:
        wired = OperationFunction if kind in _OPERATIONS else WireChannelFunction
        return wired(
            **common,
            wire_sensor_id=_optional_int(root, "WireSensorId"),
            contact_one=_text(root, "ContactOne"),
            contact_two=_text(root, "ContactTwo"),
            send_to_led_type=_str(root, "SendToLedType"),
            led_output_id=_optional_int(root, "LedOutputId"),
            input_type=_str(root, "InputType"),
            sensor_knx_objects=_str(root, "SensorKnxObjects"),
        )
    if root.find("ChildrenIds") is not None:
        container = _CONTAINERS.get(kind, ContainerFunction)
        return container(**common, children_ids=_ints(root, "ChildrenIds"))
    return Function(**common)


def _shutter_settings(element: ET.Element) -> ShutterSettings:
    return ShutterSettings(
        manufacturer_id=_int(element, "ManufacturerId"),
        product_family_id=_int(element, "ProductFamilyId"),
        product_type_id=_int(element, "ProductTypeId"),
        product_id=_int(element, "ProductId"),
        real_product_id=_int(element, "RealProductId"),
        strain_textil=_str(element, "StrainTextil"),
        slat_turnover_time_unit=_int(element, "SlatTurnoverTimeUnit"),
        slat_turnover_time_unit_open=_int(element, "SlatTurnoverTimeUnitOpen"),
        step_duration_time=_int(element, "StepDurationTime"),
        step_behaviour=_str(element, "StepBehaviour"),
        move_strategy=_str(element, "MoveStrategy"),
        strike_out_time_up=_int(element, "StrikeOutTimeUp"),
        strike_out_time_down=_int(element, "StrikeOutTimeDown"),
        play_turnover=_int(element, "PlayTurnover"),
        murks_close_start_down_time=_int(element, "MurksCloseStartDownTime"),
        murks_close_start_up_time=_int(element, "MurksCloseStartUpTime"),
        murks_close_stop_time=_int(element, "MurksCloseStopTime"),
        murks_open_start_time=_int(element, "MurksOpenStartTime"),
    )


def _motor_diagnostic_settings(element: ET.Element) -> MotorDiagnosticSettings:
    return MotorDiagnosticSettings(
        movetime_limit_tol=_int(element, "MovetimeLimitTol", 50),
        heatup_duration=_int(element, "HeatupDuration", 240),
        cooldown_duration=_int(element, "CooldownDuration", 2400),
        thermal_protection_threshold=_int(element, "ThermalProtectionThreshold"),
        diagnostic_reverse_movement_duration=_int(
            element, "DiagnosticReverseMovementDuration", 30
        ),
    )


def _motor_settings(element: ET.Element) -> MotorSettings:
    return MotorSettings(
        model=_str(element, "Model"),
        edition=_str(element, "Edition"),
        motor_id=_int(element, "MotorId"),
        relay_switch_duration=_int(element, "RelaySwitchDuration"),
        transit_time_measurement=_str(element, "TransitTimeMeasurement"),
        transit_time_up_duration=_int(element, "TransitTimeUpDuration"),
        transit_time_down_duration=_int(element, "TransitTimeDownDuration"),
        shutdown_follow_up_duration_up=_int(element, "ShutdownFollowUpDurationUp"),
        shutdown_follow_up_duration_down=_int(element, "ShutdownFollowUpDurationDown"),
        warmup_delay_duration=_int(element, "WarmupDelayDuration"),
        motor_input_inversion=_str(element, "MotorInputInversion"),
        diagnostic_settings=_optional(
            element, "DiagnosticSettings", _motor_diagnostic_settings
        ),
    )


def _p_position_settings(element: ET.Element) -> PPositionSettings:
    return PPositionSettings(
        shading_position=_str(element, "ShadingPosition"),
        p1_duration=_int(element, "P1Duration"),
        p1_dependency=_str(element, "P1Dependency"),
        p2_duration=_int(element, "P2Duration"),
        p2_dependency=_str(element, "P2Dependency"),
        p3_duration=_int(element, "P3Duration"),
        p3_dependency=_str(element, "P3Dependency"),
        p4_duration=_int(element, "P4Duration"),
        p4_dependency=_str(element, "P4Dependency"),
        position_correction=_int(element, "PositionCorrection", 100),
    )


def _initial_reaction(element: ET.Element) -> InitialReaction:
    return InitialReaction(
        reaction=_str(element, "Reaction"),
        angle=_int(element, "Angle"),
        height=_int(element, "Height"),
        pn_position=_str(element, "PnPosition"),
    )


def _initial_behaviour(element: ET.Element) -> InitialBehaviour:
    return InitialBehaviour(
        bus_interrupt=_optional(element, "BusInterrupt", _initial_reaction),
        bus_return=_optional(element, "BusReturn", _initial_reaction),
        power_return=_optional(element, "PowerReturn", _initial_reaction),
        system_reset=_optional(element, "SystemReset", _initial_reaction),
    )


def _feedback(element: ET.Element) -> Feedback:
    return Feedback(
        send_position=_str(element, "SendPosition"),
        feedback_preventable=_str(element, "FeedbackPreventable"),
        resend=_str(element, "Resend"),
        send_at_percentage=_str(element, "SendAtPercentage"),
    )


_COLOUR_FIELDS = frozenset({"InactiveRgbColor", "InactiveRgbColorAvailability"})


def _channel_feedback(element: ET.Element) -> ChannelFeedback:
    return ChannelFeedback(
        inactive_rgb_color=_int(element, "InactiveRgbColor"),
        inactive_rgb_color_availability=_int(element, "InactiveRgbColorAvailability"),
        statuses={
            child.tag: StatusFeedback(
                feedback=_str(child, "Feedback"),
                active_rgb_value=_int(child, "ActiveRgbValue"),
            )
            for child in element
            if child.tag not in _COLOUR_FIELDS
        },
    )


def _feedback_limit(element: ET.Element) -> FeedbackLimit:
    return FeedbackLimit(
        feedback=_str(element, "Feedback"),
        limit=_int(element, "Limit"),
        resend=_bool(element, "Resend"),
    )


def _feedback_statistic(element: ET.Element) -> FeedbackStatistic:
    return FeedbackStatistic(
        operating_hours_motor=_optional(
            element, "OperatingHoursMotor", _feedback_limit
        ),
        operating_hours_shutter=_optional(
            element, "OperatingHoursShutter", _feedback_limit
        ),
        operation_cycle_motor=_optional(
            element, "OperationCycleMotor", _feedback_limit
        ),
        operation_cycle_relay=_optional(
            element, "OperationCycleRelay", _feedback_limit
        ),
        motor_overcurrent=_str(element, "MotorOvercurrent"),
        motor_power=_str(element, "MotorPower"),
        device_voltage=_str(element, "DeviceVoltage"),
    )


def _feedback_glt(element: ET.Element) -> FeedbackGlt:
    return FeedbackGlt(
        glt_object_send=_str(element, "GltObjectSend"),
        glt_coding=_str(element, "GltCoding"),
    )


def _channel_settings(
    root: ET.Element, common: _FunctionFields
) -> ChannelSettingsFunction:
    return ChannelSettingsFunction(
        **common,
        shutter_settings=_optional(root, "ShutterSettings", _shutter_settings),
        motor_settings=_optional(root, "MotorSettings", _motor_settings),
        p_position_settings=_optional(root, "PPositionSettings", _p_position_settings),
        initial_behaviour=_optional(root, "InitialBehaviour", _initial_behaviour),
        feedback=_optional(root, "Feedback", _feedback),
        channel_feedback=_optional(root, "ChannelFeedback", _channel_feedback),
        feedback_statistic=_optional(root, "FeedbackStatistic", _feedback_statistic),
        feedback_glt=_optional(root, "FeedbackGlt", _feedback_glt),
    )


def _com_object(element: ET.Element) -> ComObjectRef:
    return ComObjectRef(
        number=_int(element, "Number"),
        group_identifier=_text(element, "GroupIdentifier"),
        com_object_type=_str(element, "ComObjectType"),
    )


def _sensor(document: _Document) -> Sensor:
    root = document.root
    kind = root.get(f"{_XSI}type") or ""
    if kind == "KnxSensor":
        return KnxSensor(
            id=_id(document),
            kind=kind,
            description=_text(root, "Description"),
            com_object=_optional(root, "ComObjectRef", _com_object),
            xml=document.xml,
        )
    if kind == "WireSensor":
        return WireSensor(
            id=_id(document),
            kind=kind,
            description=_text(root, "Description"),
            number=_int(root, "Number"),
            contact_mask=_str(root, "ContactMask"),
            settings=_optional(root, "Settings", _variant),
            output_ids=_ints(root, "OutputIds"),
            xml=document.xml,
        )
    return Sensor(
        id=_id(document),
        kind=kind,
        description=_text(root, "Description"),
        xml=document.xml,
    )


def _output(document: _Document) -> Output:
    root = document.root
    kind = root.get(f"{_XSI}type") or ""
    if kind == "KnxOutput":
        return KnxOutput(
            id=_id(document),
            kind=kind,
            com_object=_optional(root, "ComObjectRef", _com_object),
            xml=document.xml,
        )
    if kind == "LedOutput":
        return LedOutput(
            id=_id(document),
            kind=kind,
            number=_int(root, "Number"),
            settings=_optional(root, "Settings", _variant),
            sensor_ids=_ints(root, "SensorIds"),
            xml=document.xml,
        )
    return Output(id=_id(document), kind=kind, xml=document.xml)


def _scene_move_command(element: ET.Element) -> SceneMoveCommand:
    return SceneMoveCommand(
        type=_str(element, "Type"),
        angle=_int(element, "Angle"),
        height=_int(element, "Height"),
        position=_str(element, "Position"),
    )


def _scene(document: _Document) -> Scene:
    root = document.root
    lock = _child(root, "Lock")
    return Scene(
        id=_id(document),
        number=_int(root, "Number"),
        description=_text(root, "Description"),
        move_command=_optional(root, "MoveCommand", _scene_move_command),
        lock_active=None if lock is None else _text(lock, "Active"),
        xml=document.xml,
    )


def _sector(document: _Document) -> GrObjSector:
    return GrObjSector(
        id=_id(document),
        sector_address=_int(document.root, "SectorAddress"),
        xml=document.xml,
    )


def _metadata(document: _Document) -> Metadata:
    return Metadata(
        id=_id(document),
        selection=_optional(document.root, "PersistedSelection", _variant),
        xml=document.xml,
    )
