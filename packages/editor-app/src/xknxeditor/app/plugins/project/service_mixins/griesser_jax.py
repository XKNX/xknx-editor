"""The configuration Griesser's JAX app keeps for a JAX actuator, read only: what it stores in
the device's binary data, whether the parameters (which the normal download programs) still
hold it, the group objects it uses and the firmware modules it needs."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.app.concurrency import revision_cached_by_args
from xknxeditor.app.plugins.project.griesser_jax.strings import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.vendor.griesser import jax

if TYPE_CHECKING:
    from xknxeditor.app.device import Device

# The fields every function has, shown by settings of their own or not at all.
_COMMON_FIELDS = frozenset(
    {
        "xsi:type",
        "Id",
        "Description",
        "SemanticId",
        "LockSet",
        "LockLimit",
        "LockReset",
        "CommandBehaviour",
        "SensorIds",
        "OutpuIds",
        "ChildrenIds",
    }
)
_PERCENTAGES = {"Ten": 10, "Twenty": 20, "TwentyFive": 25, "Fifty": 50}


@dataclass(frozen=True, slots=True)
class JaxSetting:
    """A setting: ``key`` names a known one ("motor.up"; its first part the group it is in),
    or with ``known`` False the stored name of a field the model does not know ("Times.Day").
    ``value`` is a number, a flag, a text or a stored choice ("LimitSwitch2"), ``unit`` "ms"
    or "%" for a number with one, ``detail`` what goes with a choice (a height, a limit)."""

    key: str
    value: str | int | bool | None
    unit: str = ""
    detail: str = ""
    known: bool = True


@dataclass(frozen=True, slots=True)
class JaxIo:
    """An input (sensor) or output: ``kind`` as stored ("KnxSensor", "WireSensor",
    "KnxOutput", "LedOutput", ...), ``number`` a local input's or LED's, ``group_object`` the
    number of the group object of one on the bus with its ``object_type`` and the ``name`` the
    parameters give that object."""

    id: int
    kind: str
    description: str
    number: int | None
    group_object: int | None
    object_type: str
    name: str
    settings: tuple[JaxSetting, ...]


@dataclass(frozen=True, slots=True)
class JaxFunction:
    """A function in a channel's stack: ``kind`` as stored ("OperationFunction", ...),
    ``priority`` its row (the higher, the higher in the stack), ``shared`` when more than one
    reference uses it, ``channels`` the channels whose stacks hold it, ``inputs`` and
    ``outputs`` those it uses (of another channel left out), ``children`` a container's
    functions, highest priority first."""

    ref_id: int
    function_id: int
    kind: str
    description: str
    priority: int
    shared: bool
    channels: tuple[int, ...]
    settings: tuple[JaxSetting, ...]
    inputs: tuple[JaxIo, ...]
    outputs: tuple[JaxIo, ...]
    children: tuple[JaxFunction, ...]


@dataclass(frozen=True, slots=True)
class JaxChannel:
    number: int
    name: str
    active: bool
    # Highest priority first.
    functions: tuple[JaxFunction, ...]


@dataclass(frozen=True, slots=True)
class JaxGroupObject:
    """A group object the parameters make active: its size in bits, text, function text and
    channels (none for an object of the device)."""

    number: int
    bit_size: int
    name: str
    function: str
    channels: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class JaxCapability:
    bit: int
    name: str


@dataclass(frozen=True, slots=True)
class JaxSummary:
    """The device's configuration as the Griesser JAX tab shows it.

    ``app_mode``: the parameters put the device into the app's mode (else its configuration
    is the ordinary parameters). ``stored``: the device has the app's binary data.
    ``storage_version`` and ``app_version`` are those it was saved with, ``config_app`` the
    app that saved it ("DCA" for the JAX app). ``error`` tells why the stored configuration
    cannot be read. ``in_sync`` whether the parameters hold the stored configuration, None
    when that is not checked (not in the app's mode or nothing readable stored);
    ``parameters_error`` why the parameters cannot be read (the configuration, the group
    objects or the firmware modules)."""

    app_mode: bool
    stored: bool
    storage_version: int | None
    app_version: str | None
    config_app: str | None
    error: str | None
    in_sync: bool | None
    parameters_error: str | None
    device_settings: tuple[JaxSetting, ...]
    local_inputs: tuple[JaxIo, ...]
    leds: tuple[JaxIo, ...]
    channels: tuple[JaxChannel, ...]
    group_objects: tuple[JaxGroupObject, ...]
    capabilities: tuple[JaxCapability, ...]


def is_griesser_jax(device: Device | None) -> bool:
    app = None if device is None else device.app
    return app is not None and jax.is_jax(app.id)


def _storage_version(data: bytes) -> int | None:
    """The storage version stored data names (0 for none), None when it cannot be told."""
    try:
        item = jax.parse_store(data).get(jax.VERSION_ITEM)
        if item is None:
            return 0
        return int(ET.fromstring(item.text().encode()).findtext("Version") or "0")
    except (ValueError, ET.ParseError, LookupError):
        return None


def _flat(name: str, value: jax.Field) -> Iterator[JaxSetting]:
    """A field read without a model as settings by their stored names."""
    if isinstance(value, Mapping):
        for key, inner in value.items():
            yield from _flat(f"{name}.{key}" if name else key, inner)
    elif isinstance(value, tuple):
        if all(v is None or isinstance(v, str) for v in value):
            texts = (v for v in value if isinstance(v, str))
            yield JaxSetting(name, ", ".join(texts), known=False)
        else:
            for index, inner in enumerate(value):
                yield from _flat(f"{name}[{index}]", inner)
    else:
        yield JaxSetting(name, value, known=False)


def _generic(fields: Mapping[str, jax.Field]) -> tuple[JaxSetting, ...]:
    return tuple(
        setting
        for key, value in fields.items()
        if key not in _COMMON_FIELDS
        for setting in _flat(key, value)
    )


def _variant(variant: jax.Variant | None) -> tuple[JaxSetting, ...]:
    return () if variant is None else tuple(_flat("", dict(variant.fields)))


def _ms(key: str, value: int) -> JaxSetting:
    return JaxSetting(key, value, unit="ms")


def _common(function: jax.Function) -> list[JaxSetting]:
    found: list[JaxSetting] = []
    if function.lock_reset is not None:
        found.append(_ms("lock.reset", function.lock_reset.reset_timeout))
    limit = function.lock_limit
    if limit is not None and limit.is_used:
        found.append(JaxSetting("limit.type", limit.limit_type))
        if limit.limit_type == "PnPosition":
            span = f"{limit.position_free_from}-{limit.position_free_to}"
            found.append(JaxSetting("limit.positions", span))
        if limit.limit_type in ("Height", "Position"):
            span = f"{limit.height_free_from}-{limit.height_free_to}"
            found.append(JaxSetting("limit.height", span, unit="%"))
        if limit.limit_type in ("Angle", "Position"):
            span = f"{limit.angle_free_from}-{limit.angle_free_to}"
            found.append(JaxSetting("limit.angle", span))
    command = function.command_behaviour
    if command is not None and command.is_used:
        found += [
            JaxSetting("command.usage", command.usage),
            JaxSetting("command.repeat", command.command_repeating_after_lock),
            JaxSetting("command.reset", command.command_reset_trigger),
        ]
    return found


def _operation(function: jax.OperationFunction) -> list[JaxSetting]:
    contacts = " ".join(c for c in (function.contact_one, function.contact_two) if c)
    found = [JaxSetting("operation.input", function.input_type)]
    if contacts:
        found.append(JaxSetting("operation.contacts", contacts))
    return [
        *found,
        JaxSetting("operation.led", function.send_to_led_type),
        JaxSetting("operation.objects", function.sensor_knx_objects),
    ]


def _reaction(key: str, reaction: jax.InitialReaction | None) -> list[JaxSetting]:
    if reaction is None:
        return []
    detail = {
        "Height": f"{reaction.height} %",
        "Angle": str(reaction.angle),
        "Position": f"{reaction.height} %, {reaction.angle}",
        "PnPosition": reaction.pn_position,
    }.get(reaction.reaction, "")
    return [JaxSetting(key, reaction.reaction, detail=detail)]


def _limit_feedback(key: str, limit: jax.FeedbackLimit | None) -> list[JaxSetting]:
    if limit is None:
        return []
    detail = str(limit.limit) if limit.feedback == "OnLimit" else ""
    return [JaxSetting(key, limit.feedback, detail=detail)]


def _channel_settings(function: jax.ChannelSettingsFunction) -> list[JaxSetting]:
    found: list[JaxSetting] = []
    if (shutter := function.shutter_settings) is not None:
        found += [
            JaxSetting("product.id", shutter.real_product_id),
            JaxSetting("product.family", shutter.product_family_id),
            JaxSetting("product.type", shutter.product_type_id),
            _ms("product.slat_turnover", shutter.slat_turnover_time_unit),
            _ms("product.slat_turnover_open", shutter.slat_turnover_time_unit_open),
            _ms("product.step", shutter.step_duration_time),
            JaxSetting("product.step_behaviour", shutter.step_behaviour),
            JaxSetting("product.move_strategy", shutter.move_strategy),
            _ms("product.play", shutter.play_turnover),
        ]
    if (motor := function.motor_settings) is not None:
        found += [
            JaxSetting("motor.id", motor.motor_id),
            JaxSetting("motor.model", motor.model),
            JaxSetting("motor.edition", motor.edition),
            _ms("motor.relay", motor.relay_switch_duration),
            JaxSetting("motor.measurement", motor.transit_time_measurement),
            _ms("motor.up", motor.transit_time_up_duration),
            _ms("motor.down", motor.transit_time_down_duration),
            _ms("motor.follow_up_up", motor.shutdown_follow_up_duration_up),
            _ms("motor.follow_up_down", motor.shutdown_follow_up_duration_down),
            _ms("motor.warm_up", motor.warmup_delay_duration),
            JaxSetting("motor.inversion", motor.motor_input_inversion),
        ]
    if (positions := function.p_position_settings) is not None:
        found.append(JaxSetting("positions.shading", positions.shading_position))
        for n, (duration, start) in enumerate(
            (
                (positions.p1_duration, positions.p1_dependency),
                (positions.p2_duration, positions.p2_dependency),
                (positions.p3_duration, positions.p3_dependency),
                (positions.p4_duration, positions.p4_dependency),
            ),
            start=1,
        ):
            found.append(_ms(f"positions.p{n}", duration))
            found.append(JaxSetting(f"positions.p{n}_start", start))
        found.append(
            JaxSetting("positions.correction", positions.position_correction, unit="%")
        )
    if (initial := function.initial_behaviour) is not None:
        found += [
            *_reaction("initial.bus_failure", initial.bus_interrupt),
            *_reaction("initial.bus_return", initial.bus_return),
            *_reaction("initial.power_return", initial.power_return),
            *_reaction("initial.reset", initial.system_reset),
        ]
    if (feedback := function.feedback) is not None:
        percentage = _PERCENTAGES.get(feedback.send_at_percentage)
        found += [
            JaxSetting("feedback.send_position", feedback.send_position),
            JaxSetting("feedback.preventable", feedback.feedback_preventable),
            JaxSetting("feedback.resend", feedback.resend),
            JaxSetting(
                "feedback.percentage",
                feedback.send_at_percentage if percentage is None else percentage,
                unit="" if percentage is None else "%",
            ),
        ]
    if (channel := function.channel_feedback) is not None:
        found += [
            JaxSetting(f"status.{name}", status.feedback)
            for name, status in channel.statuses.items()
            if status.feedback != "Deactivated"
        ]
    if (statistic := function.feedback_statistic) is not None:
        found += [
            *_limit_feedback("statistics.hours_motor", statistic.operating_hours_motor),
            *_limit_feedback(
                "statistics.hours_blind", statistic.operating_hours_shutter
            ),
            *_limit_feedback(
                "statistics.cycles_motor", statistic.operation_cycle_motor
            ),
            *_limit_feedback(
                "statistics.cycles_relay", statistic.operation_cycle_relay
            ),
            JaxSetting("statistics.overcurrent", statistic.motor_overcurrent),
            JaxSetting("statistics.power", statistic.motor_power),
            JaxSetting("statistics.voltage", statistic.device_voltage),
        ]
    if (bms := function.feedback_glt) is not None:
        found += [
            JaxSetting("bms.send", bms.glt_object_send),
            JaxSetting("bms.coding", bms.glt_coding),
        ]
    return found


def _settings(function: jax.Function) -> tuple[JaxSetting, ...]:
    if isinstance(function, jax.ChannelSettingsFunction):
        own = _channel_settings(function)
    elif isinstance(function, jax.OperationFunction):
        own = _operation(function)
    elif isinstance(
        function, jax.VerticalContainerFunction | jax.HorizontalContainerFunction
    ):
        own = []
    else:
        own = list(_generic(function.fields))
    return (*own, *_common(function))


def _device_settings(device: jax.JaxDevice | None) -> tuple[JaxSetting, ...]:
    settings = None if device is None else device.settings
    if settings is None:
        return ()
    found = (
        JaxSetting("device.description", settings.description),
        JaxSetting("device.led", settings.device_led_state),
        JaxSetting("device.child_limitations", settings.limit_underparts),
        JaxSetting("device.philosophy", settings.control_philosophy),
        JaxSetting("device.logging", settings.logging_config),
        JaxSetting("device.debug_logging", settings.is_debug_logging_active),
    )
    # Those the app did not store are left out.
    return tuple(s for s in found if s.value not in ("", None))


def _io(entity: jax.Sensor | jax.Output, names: Mapping[int, str]) -> JaxIo:
    com_object = (
        entity.com_object if isinstance(entity, jax.KnxSensor | jax.KnxOutput) else None
    )
    number: int | None = None
    settings: tuple[JaxSetting, ...] = ()
    if isinstance(entity, jax.WireSensor | jax.LedOutput):
        number = entity.number
        settings = _variant(entity.settings)
    if isinstance(entity, jax.WireSensor) and entity.contact_mask:
        settings = (JaxSetting("operation.contacts", entity.contact_mask), *settings)
    return JaxIo(
        id=entity.id,
        kind=entity.kind,
        description=(entity.description if isinstance(entity, jax.Sensor) else None)
        or "",
        number=number,
        group_object=None if com_object is None else com_object.number,
        object_type="" if com_object is None else com_object.com_object_type,
        name="" if com_object is None else names.get(com_object.number, ""),
        settings=settings,
    )


class _Builder:
    """Builds the channels of a configuration, the names of the group objects at hand."""

    def __init__(self, config: jax.Configuration, names: Mapping[int, str]) -> None:
        self._config = config
        self._names = names
        # The channels each input and output belongs to; one may serve several.
        self._sensor_channels: dict[int, set[int]] = {}
        self._output_channels: dict[int, set[int]] = {}
        for c in config.channels:
            for i in c.sensor_ids:
                self._sensor_channels.setdefault(i, set()).add(c.number)
            for i in c.output_ids:
                self._output_channels.setdefault(i, set()).add(c.number)

    def channel(self, channel: jax.Channel) -> JaxChannel:
        return JaxChannel(
            number=channel.number,
            name=channel.name or "",
            active=channel.is_active,
            functions=tuple(
                self._function(e, channel.number)
                for e in self._config.stack(channel)
                if e.function is not None
            ),
        )

    def _function(self, entry: jax.StackEntry, channel: int) -> JaxFunction:
        function = entry.function
        assert function is not None
        return JaxFunction(
            ref_id=entry.ref.id,
            function_id=function.id,
            kind=function.kind,
            description=function.description or "",
            priority=entry.ref.priority_row,
            shared=entry.shared,
            channels=entry.channels,
            settings=_settings(function),
            inputs=tuple(
                _io(s, self._names)
                for s in entry.sensors
                if channel in self._sensor_channels.get(s.id, {channel})
            ),
            outputs=tuple(
                _io(o, self._names)
                for o in entry.outputs
                if channel in self._output_channels.get(o.id, {channel})
            ),
            children=tuple(
                self._function(child, channel)
                for child in entry.children
                if child.function is not None
            ),
        )


def _local(
    config: jax.Configuration, names: Mapping[int, str]
) -> tuple[tuple[JaxIo, ...], tuple[JaxIo, ...]]:
    """The device's local inputs and LEDs, by number."""
    device = config.device
    if device is None:
        return (), ()
    inputs = [config.sensors[i] for i in device.sensor_ids if i in config.sensors]
    leds = [config.outputs[i] for i in device.output_ids if i in config.outputs]
    return (
        tuple(_io(s, names) for s in sorted(inputs, key=_number)),
        tuple(_io(o, names) for o in sorted(leds, key=_number)),
    )


def _number(entity: jax.Sensor | jax.Output) -> int:
    return entity.number if isinstance(entity, jax.WireSensor | jax.LedOutput) else 0


class GriesserJaxMixin(Declared):
    @staticmethod
    def is_griesser_jax(device: Device | None) -> bool:
        return is_griesser_jax(device)

    @revision_cached_by_args
    def griesser_jax(self, node_id: int) -> JaxSummary:
        """The configuration of the JAX app of the device and whether its parameters hold it.
        Shared by every caller until the next change: do not change it."""
        device = self.find_device_by_node_id(node_id)
        if device is None or device.app is None or not is_griesser_jax(device):
            raise ValueError(S.NOT_A_JAX)
        dyn = device.dynamic_ui
        values = jax.named_values(
            device.app, {} if dyn is None else dyn.explicit_values()
        )
        # Each part of the parameters is read on its own; what fails is reported.
        problems: list[str] = []
        try:
            slots = jax.group_object_slots(values)
        except ValueError as exc:
            problems.append(str(exc))
            slots = ()
        bits: tuple[int, ...] = ()
        try:
            bits = jax.capabilities(values)
        except ValueError as exc:
            problems.append(str(exc))
        names = {slot.number: slot.name for slot in slots}
        app_mode = jax.dca_mode(values)
        data = self.device_binary_data(device, jax.CONFIG_STORE)
        config: jax.Configuration | None = None
        error: str | None = None
        if data:
            try:
                config = jax.configuration(data)
            except ValueError as exc:
                error = str(exc)
        in_sync: bool | None = None
        if app_mode and config is not None:
            blob: bytes | None = None
            try:
                blob = jax.config_blob(values, jax.sector_layout(device.app))
            except ValueError as exc:
                problems.append(str(exc))
            in_sync = jax.in_sync(config.version, blob)
        channels: tuple[JaxChannel, ...] = ()
        inputs: tuple[JaxIo, ...] = ()
        leds: tuple[JaxIo, ...] = ()
        storage_version = _storage_version(data) if data else None
        version = None
        if config is not None:
            builder = _Builder(config, names)
            channels = tuple(builder.channel(c) for c in config.channels)
            inputs, leds = _local(config, names)
            version = config.version
            storage_version = version.version
        return JaxSummary(
            app_mode=app_mode,
            stored=bool(data),
            storage_version=storage_version,
            app_version=None
            if version is None
            else version.dca_config_version or version.dca_version,
            config_app=None if version is None else version.config_app,
            error=error,
            in_sync=in_sync,
            parameters_error="; ".join(problems) or None,
            device_settings=_device_settings(None if config is None else config.device),
            local_inputs=inputs,
            leds=leds,
            channels=channels,
            group_objects=tuple(
                JaxGroupObject(
                    number=slot.number,
                    bit_size=slot.bit_size,
                    name=slot.name,
                    function=slot.function,
                    channels=slot.channels,
                )
                for slot in slots
            ),
            capabilities=tuple(
                JaxCapability(bit, jax.capability_name(bit)) for bit in bits
            ),
        )
