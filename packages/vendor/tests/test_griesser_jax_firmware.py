import dataclasses
import types
import typing
from collections import Counter
from functools import cache
from typing import Any

import pytest

from packages.vendor.tests.griesser_jax_support import (
    DCA_DEVICE,
    application,
    device_values,
)
from xknxeditor.vendor.griesser.jax import (
    config_blob,
    fplib,
    named_values,
    sector_layout,
)
from xknxeditor.vendor.griesser.jax.firmware import (
    MODULES,
    BlindType,
    DecodeError,
    FunctionalityType,
    OutputType,
    Package,
    PackageContainer,
    RawNode,
    SensorType,
    ServiceType,
    TypeContainer,
    blind,
    decode,
    decode_node,
    describe,
    encode,
    functionality,
    output,
    parse_blob,
    sensor,
    serialize_blob,
    service,
)

FAMILIES = (service, sensor, output, blind, functionality)
MODULE_CLASSES = [
    kind
    for family in FAMILIES
    for kind in vars(family).values()
    if isinstance(kind, type)
    and dataclasses.is_dataclass(kind)
    and kind.__module__ == family.__name__
]


def _fixed(kind: Any, values: dict[str, Any], number: int) -> None:
    """Sets the fields the layout ties to other fields, so a sample can be read back."""
    if kind is blind.BlindConflictResolverSourceV1:
        values["flags"] |= (
            blind.BlindConflictResolverSourceV1Flags.ENABLE_REPEAT_LOCK_CONFIG
        )
    elif kind is sensor.AnalogIntegerKnxV0Flags and number:
        values["initialization_mode"] = (
            sensor.AnalogIntegerKnxV0InitializationModeType.READ
        )
    elif kind is output.SwitchBlindV1 and number:
        values["feature_flags"] = 0xF
    elif kind is output.GriesserObjectMoveCommandBlindV1 and number:
        values["feature_flags"] = (
            output.GriesserObjectMoveCommandBlindV1FeatureFlags.CLEAR_OTHER_LOCKS_ON_MV_CMD
        )
    elif kind is output.SystemEventBlindV0 and not number:
        values["event_specs"] = []
    elif kind is output.SystemEventBlindV0EventFlags and number:
        values["position"] = output.SystemEventBlindV0PositionType.PX
    elif kind is output.SystemEventBlindV0EventSpec and not number:
        values["parameters"] = []
    elif kind is service.SceneStorageSceneV0LockAndCmd and number:
        values["operator"] = service.SceneStorageSceneV0OperatorType.HEIGHT
    elif kind is service.SceneStorageSceneV0 and not number:
        values["params"] = []
    elif kind is output.OperatingModeBlindV0:
        values["modes"] *= 2
    elif kind is output.SceneV0SceneActivity:
        values["activity_array"] = [bool(number)] * 64


def sample(kind: Any, number: int) -> Any:
    """An instance of ``kind`` with ``number`` (0 or 1) in every number field, one item in
    every list (eight in a list of bits) and its optional modules present for 1. A field
    holding one of several modules gets the first of them."""
    if isinstance(kind, typing.TypeAliasType):
        kind = kind.__value__
    if typing.get_origin(kind) is types.UnionType:
        return sample(
            next(a for a in typing.get_args(kind) if a is not type(None)), number
        )
    if typing.get_origin(kind) is list:
        (item,) = typing.get_args(kind)
        return [sample(item, number) for _ in range(8 if item is bool else 1)]
    if kind is bool:
        return bool(number)
    if kind is int:
        return number
    values: dict[str, Any] = {}
    for f in dataclasses.fields(kind):
        optional = types.NoneType in typing.get_args(f.type)
        values[f.name] = None if optional and not number else sample(f.type, number)
    _fixed(kind, values, number)
    return kind(**values)


@pytest.mark.parametrize("number", [0, 1])
@pytest.mark.parametrize(
    "kind",
    MODULE_CLASSES,
    ids=lambda k: f"{k.__module__.split('.')[-1]}.{k.__name__}",
)
def test_every_module_comes_back(kind: Any, number: int):
    item = sample(kind, number)
    data = encode(item)
    assert decode(kind, data) == item
    assert encode(decode(kind, data)) == data


def _choices() -> list[tuple[Any, str, Any]]:
    """Every field that holds one of several modules, with each of them."""
    found: list[tuple[Any, str, Any]] = []
    for kind in MODULE_CLASSES:
        for f in dataclasses.fields(kind):
            union = f.type
            if isinstance(union, typing.TypeAliasType):
                union = union.__value__
            members = [m for m in typing.get_args(union) if m is not type(None)]
            if typing.get_origin(union) is types.UnionType and len(members) > 1:
                found += [(kind, f.name, m) for m in members]
    return found


@pytest.mark.parametrize(
    ("kind", "name", "member"),
    [c for c in _choices() if c[0] is not output.UniversalKnxEventsV0],
    ids=lambda x: getattr(x, "__name__", x),
)
def test_every_choice_comes_back(kind: Any, name: str, member: Any):
    item = dataclasses.replace(sample(kind, 1), **{name: sample(member, 1)})
    assert decode(kind, encode(item)) == item


def test_the_source_flags_always_enable_the_repeat_lock_config():
    source = blind.BlindConflictResolverSourceV1(flags=0)
    assert (
        encode(source)[1]
        == blind.BlindConflictResolverSourceV1Flags.ENABLE_REPEAT_LOCK_CONFIG
    )


def test_counts_are_checked():
    with pytest.raises(ValueError, match="0 items, not between 1 and 7"):
        encode(output.OperationKnxV0())


# A source with its defaults: version, flags, empty tag set, priority, column, flags.
_SOURCE = "01 40 00 00 00 00"


def test_the_feature_flags_of_a_switch_announce_its_parts():
    lock = output.SwitchBlindLockV0(
        flags=output.SwitchBlindLockV0Flags(lock_on_on=1, lock_on_off=2), own_tag=7
    )
    item = output.SwitchBlindV1(
        feature_flags=output.SwitchBlindV1FeatureFlags.HAS_LOCK, channel=2, lock=lock
    )
    # Version, flags, channel, the lock, the size of the source and the source.
    data = bytes.fromhex(f"01 04 02 12 07 00 06 {_SOURCE}")
    assert encode(item) == data
    assert decode(output.SwitchBlindV1, data) == item
    plain = output.SwitchBlindV1(channel=2)
    assert encode(plain) == bytes.fromhex(f"01 00 02 06 {_SOURCE}")
    assert decode(output.SwitchBlindV1, encode(plain)) == plain


def test_a_knx_switch_sensor_has_the_timeouts_its_initialization_enables():
    monitored = sensor.SwitchKnxV1(
        initialization=sensor.SwitchKnxV1Initialization(enable_monitoring=True),
        knxs=1,
        co_num=0x0102,
        co_timeout_container=sensor.SwitchKnxV1CoTimeoutContainer(co_timeout=300),
    )
    assert encode(monitored) == bytes.fromhex("01 01 01 0102 012c")
    read = sensor.SwitchKnxV1(
        initialization=sensor.SwitchKnxV1Initialization(enable_bus_read=True),
        co_num=0x0102,
        read_timeout_container=sensor.SwitchKnxV1ReadTimeoutContainer(read_timeout=5),
    )
    assert encode(read) == bytes.fromhex("01 02 00 0102 05")
    for item in (monitored, read):
        assert decode(sensor.SwitchKnxV1, encode(item)) == item


def test_an_analog_sensor_has_a_read_timeout_only_when_it_reads_at_start():
    mode = sensor.AnalogIntegerKnxV0InitializationModeType
    flags = sensor.AnalogIntegerKnxV0Flags(
        initialization_mode=mode.READ, enable_maximum_value=True
    )
    item = sensor.AnalogIntegerKnxV0(
        co_type=1,
        co_num=3,
        flags=flags,
        read_timeout_container=sensor.AnalogIntegerKnxV0ReadTimeoutContainer(
            read_timeout=50
        ),
        maximum_value_container=sensor.AnalogIntegerKnxV0MaximumValueContainer(
            maximum_value=4
        ),
    )
    # Mode 11, initial value 00, auto select 0, maximum value 1, reserved 00.
    assert encode(item) == bytes.fromhex("00 01 0003 c4 32 04")
    fixed = dataclasses.replace(
        item,
        flags=dataclasses.replace(flags, initialization_mode=mode.FIXED),
        read_timeout_container=None,
    )
    assert encode(fixed) == bytes.fromhex("00 01 0003 84 04")
    for sample_item in (item, fixed):
        assert decode(sensor.AnalogIntegerKnxV0, encode(sample_item)) == sample_item


def test_a_lock_has_tags_to_clear_only_with_its_flag():
    tags = blind.BlindConflictResolverTagsetV0(
        tags=blind.BlindConflictResolverTagsetV0Tags(tag_list=[True] + [False] * 7)
    )
    item = output.GriesserObjectLockBlindV1(
        channel_id=1,
        feature_flags=output.GriesserObjectLockBlindV1FeatureFlags.CLEAR_OTHER_LOCKS_ON_UNLOCK,
        own_lock_tag_number=5,
        tags_to_clear_on_unlock=tags,
    )
    assert encode(item) == bytes.fromhex(f"01 01 01 05 01 80 {_SOURCE}")
    plain = output.GriesserObjectLockBlindV1(channel_id=1, own_lock_tag_number=5)
    assert encode(plain) == bytes.fromhex(f"01 01 00 05 {_SOURCE}")
    for sample_item in (item, plain):
        assert (
            decode(output.GriesserObjectLockBlindV1, encode(sample_item)) == sample_item
        )


def test_the_own_tag_of_a_move_command_is_not_announced():
    with_tag = output.GriesserObjectMoveCommandBlindV1(channel_id=1, own_tag_list=[9])
    without = output.GriesserObjectMoveCommandBlindV1(channel_id=1)
    assert encode(with_tag) == bytes.fromhex(f"01 01 00 09 {_SOURCE}")
    assert encode(without) == bytes.fromhex(f"01 01 00 {_SOURCE}")
    for item in (with_tag, without):
        assert decode(output.GriesserObjectMoveCommandBlindV1, encode(item)) == item


def test_a_system_event_has_one_spec_per_event_flag():
    flags = output.SystemEventBlindV0Flags
    position = output.SystemEventBlindV0PositionType
    spec = output.SystemEventBlindV0EventSpec
    event = output.SystemEventBlindV0EventFlags
    item = output.SystemEventBlindV0(
        flags=flags.BUS_INTERRUPT | flags.POWER_RETURN,
        event_specs=[
            spec(
                event_flags=event(
                    lock_spec=output.SystemEventBlindV0LockSpecType.SET,
                    position=position.HEIGHT,
                ),
                parameters=[0x80],
            ),
            spec(event_flags=event(position=position.UP)),
        ],
        channel_id=3,
        my_tag=4,
    )
    # Two specs: lock 01, reserved 00, position 0100 with one parameter; position 0001.
    data = bytes.fromhex(f"00 0a 44 80 01 03 04 06 {_SOURCE} 00")
    assert encode(item) == data
    assert decode(output.SystemEventBlindV0, data) == item


def test_an_event_strategy_is_written_without_its_id():
    strategies = [
        output.UniversalKnxEventsShortLongDoubleV0(enum=2),
        output.UniversalKnxEventsShortLongV0(enum=2),
        output.UniversalKnxEventsSlopeV0(enum=2),
    ]
    actions = [
        output.UniversalKnxBitV0Action(
            event=output.UniversalKnxEventsV0(strategy=strategy), enum=1
        )
        for strategy in strategies
    ]
    assert {encode(action) for action in actions} == {b"\x21"}
    back = decode(output.UniversalKnxBitV0Action, b"\x21")
    assert back.event.strategy == output.UniversalKnxEventsShortLongDoubleV0(enum=2)


def test_a_module_layout_byte_by_byte():
    log = service.LogV0(
        flags=service.LogV0Flags(log_level=service.LogV0LogLevelType.INFO),
        maximum_number_of_log_files=96,
        state_logs_gap=4096,
    )
    # Version, 3 + 5 packed bits, two 16-bit numbers.
    assert encode(log) == bytes.fromhex("00 2f 0060 1000")
    with pytest.raises(DecodeError, match="Expected 0"):
        decode(service.LogV0, bytes.fromhex("01 2f 0060 1000"))


def test_a_position_keeps_negative_heights_and_angles():
    position = blind.BlindModelPositionV0(height=-500, alpha=-32)
    # Height -500 in 16 bits, then angle -32 in 10 bits, then reference, validity, type.
    assert encode(position) == bytes.fromhex("fe 0c f8 02")
    assert decode(blind.BlindModelPositionV0, encode(position)) == position
    # The bits of 992 are those of -32.
    unsigned = encode(blind.BlindModelPositionV0(alpha=992))
    assert decode(blind.BlindModelPositionV0, unsigned).alpha == -32


# The angles are signed; the factor from angle to motor rotation (times 1280, up to 65535)
# and the angle tolerance are not.
@pytest.mark.parametrize(
    "shutter",
    [
        blind.BlindModelShutterStandardV0(
            a_lift=-32, a_work=-4, a_close=511, a_to_phi=39936, a_tol=32768
        ),
        blind.BlindModelShutterStandardV1(
            a_open=-512, a_work=-8, a_close=-1, a_to_phi=65535, a_tol=40000
        ),
        blind.BlindModelShutterMurksV1(
            a_open=-360, a_work=-2, a_close=-3, a_to_phi=39936, a_tol=65535
        ),
        blind.BlindModelShutterRolllamelleV1(a_close=-6, a_open=-512, a_to_phi=39936),
    ],
    ids=lambda shutter: type(shutter).__name__,
)
def test_the_angles_of_a_shutter_can_be_negative(shutter: Any):
    shutter.p1 = blind.BlindModelPositionV0(height=-1, alpha=-512)
    data = encode(shutter)
    back = decode(type(shutter), data)
    assert back == shutter
    assert encode(back) == data


def test_the_factor_from_angle_to_rotation_is_unsigned():
    # Product 19 with a 26 rpm motor: 80 degrees in 16 s of turnover.
    shutter = blind.BlindModelShutterStandardV0(a_to_phi=39936)
    data = encode(shutter)
    # Version, layer, axis, three angles, then the factor with its high bit set.
    assert data[10:12] == bytes.fromhex("9c00")
    assert decode(blind.BlindModelShutterStandardV0, data).a_to_phi == 39936


def test_a_size_prefixed_module_counts_its_own_bytes():
    tags = blind.BlindConflictResolverTagsetV0Tags(tag_list=[True] + [False] * 15)
    tagset = blind.BlindConflictResolverTagsetV0(tags=tags)
    assert encode(tagset) == bytes.fromhex("02 8000")
    assert (
        decode(blind.BlindConflictResolverTagsetV0, bytes.fromhex("02 8000")) == tagset
    )


def test_the_module_of_a_choice_follows_its_id():
    knx = output.OperationKnxV0(cos=[5])
    item = output.OperationV1(functionality_number=4, media=knx)
    data = encode(item)
    assert data[:3] == bytes([1, output.OperationKnxV0.ID, 4])
    assert decode(output.OperationV1, data) == item


def _node(nodes: list[bytes]) -> bytes:
    return b"".join(bytes([len(n)]) + n for n in nodes)


def _container(ident: int, content: bytes) -> bytes:
    return bytes([ident]) + len(content).to_bytes(2, "big") + content


def test_containers_and_nodes():
    blob = _container(
        Package.SERVICE,
        _container(7, _node([b"\x01\x02", b""])) + _container(9, _node([b"\xff"])),
    ) + _container(Package.BIOS, b"")
    packages = parse_blob(blob)
    assert [p.package for p in packages] == [Package.SERVICE, Package.BIOS]
    assert [t.type for t in packages[0].types] == [7, 9]
    assert packages[0].types[0].nodes == [
        RawNode(payload=b"\x01\x02"),
        RawNode(payload=b""),
    ]
    # Written in the order of the ids.
    assert serialize_blob(packages) == _container(Package.BIOS, b"") + blob[:-3]


@pytest.mark.parametrize(
    "blob",
    [b"\x01\x00", b"\x01\x00\x05\x00", b"\x01\x00\x04\x07\x00\x01\x05"],
    ids=["header", "container", "node"],
)
def test_truncated_blobs_are_refused(blob: bytes):
    with pytest.raises(DecodeError):
        parse_blob(blob)


def test_a_node_has_at_most_255_bytes():
    node = TypeContainer(type=1, nodes=[RawNode(payload=bytes(256))])
    with pytest.raises(ValueError, match="255 bytes"):
        serialize_blob([PackageContainer(package=Package.BLIND, types=[node])])


def test_nodes_decode_to_their_module():
    channel = service.ChannelV0(
        channel_id=3, blind_model_number=3, bcr_number=3, mc_number=3
    )
    payload = encode(channel)
    assert decode_node(Package.SERVICE, ServiceType.CHFA_CH_CHANNEL, payload) == channel
    # A type without modules, and bytes that are no module of the type.
    assert decode_node(Package.SERVICE, ServiceType.US, payload) == RawNode(
        payload=payload
    )
    assert decode_node(Package.SERVICE, ServiceType.LOG, payload) == RawNode(
        payload=payload
    )


def test_a_node_that_would_not_come_back_the_same_stays_raw():
    source = blind.BlindConflictResolverSourceV1()
    media = output.OperationBlindV1(bcr_source_config=source)
    payload = bytearray(encode(output.OperationV1(media=media)))
    # Operation: version, media id, functionality; media: version, channel, lock tag,
    # 16-bit size of the source; source: version, flags.
    assert payload[8:10] == bytes([source.VERSION, source.flags])
    payload[9] = 0
    assert decode(output.OperationV1, bytes(payload)) is not None
    node = decode_node(Package.OUTPUT, OutputType.O_OP, bytes(payload))
    assert node == RawNode(payload=bytes(payload))


def test_the_registered_modules_are_nodes_of_their_package():
    families = {
        Package.SERVICE: service,
        Package.SENSOR: sensor,
        Package.OUTPUT: output,
        Package.BLIND: blind,
        Package.FUNCTIONALITY: functionality,
    }
    for (package, _), kinds in MODULES.items():
        assert all(k.__module__ == families[Package(package)].__name__ for k in kinds)


def test_describe_names_packages_types_and_fields():
    blob = serialize_blob(
        [
            PackageContainer(
                package=Package.SERVICE,
                types=[
                    TypeContainer(type=ServiceType.LOG, nodes=[service.LogV0()]),
                    TypeContainer(
                        type=ServiceType.KNXS, nodes=[RawNode(payload=b"\x01")]
                    ),
                ],
            )
        ]
    )
    text = "\n".join(e.text() for e in describe(blob))
    assert text.splitlines()[:5] == [
        "SERVICE",
        "  KNXS: 1 nodes",
        "    [0]: raw 01",
        "  LOG: 1 nodes",
        "    [0]: Service.LOG.V0.LOG",
    ]
    assert "        log_level: DEBUG (0)" in text
    assert "      maximum_number_of_log_files: 96" in text


@cache
def _di1_blob() -> bytes:
    app = application()
    blob = config_blob(named_values(app, device_values(DCA_DEVICE)), sector_layout(app))
    assert blob is not None
    return blob


@pytest.fixture
def di1() -> bytes:
    application()
    device_values(DCA_DEVICE)
    return _di1_blob()


def test_the_dca_blob_comes_back_byte_for_byte(di1: bytes):
    packages = parse_blob(di1)
    assert len(di1) == 2305
    assert serialize_blob(packages) == di1
    assert not [
        n for p in packages for t in p.types for n in t.nodes if isinstance(n, RawNode)
    ]


def test_the_containers_of_the_dca_blob(di1: bytes):
    packages = parse_blob(di1)
    sizes: dict[int, int] = {}
    pos = 0
    while pos < len(di1):
        size = int.from_bytes(di1[pos + 1 : pos + 3], "big")
        sizes[di1[pos]] = size
        pos += 3 + size
    assert sizes == {
        Package.SERVICE: 67,
        Package.SENSOR: 558,
        Package.OUTPUT: 1374,
        Package.BLIND: 155,
        Package.FUNCTIONALITY: 136,
    }
    counts = {
        (Package(p.package), t.type): Counter(type(n).__name__ for n in t.nodes)
        for p in packages
        for t in p.types
    }
    assert counts == {
        (Package.SERVICE, ServiceType.CHFA_CH_CHANNEL): {"ChannelV0": 9},
        (Package.SERVICE, ServiceType.LOG): {"LogV0": 1},
        (Package.SENSOR, SensorType.S_OP): {"OperationV0": 37},
        (Package.OUTPUT, OutputType.O_CHST): {
            "ChannelStatusV1": 18,
            "ChannelStatusV3": 18,
        },
        (Package.OUTPUT, OutputType.O_OP): {"OperationV1": 27},
        (Package.BLIND, BlindType.BM): {"BlindModelV0": 1},
        (Package.BLIND, BlindType.BCR): {"BlindConflictResolverV1": 9},
        (Package.BLIND, BlindType.MC): {"MotorControlV0": 1},
        (Package.FUNCTIONALITY, FunctionalityType.F_OP): {"OperationV1": 19},
    }


def _nodes(di1: bytes, package: Package, type_: int) -> list[Any]:
    for p in parse_blob(di1):
        for t in p.types:
            if p.package == package and t.type == type_:
                return t.nodes
    raise AssertionError((package, type_))


def test_the_blind_model_of_the_dca_blob(di1: bytes):
    (model,) = _nodes(di1, Package.BLIND, BlindType.BM)
    assert len(encode(model)) == 76
    motor = model.motor_config.motor
    assert isinstance(motor, blind.BlindModelMotorStandardV1)
    assert (motor.speed_up, motor.speed_down, motor.ref_down1) == (26, 26, 180)
    assert (motor.near_end_sw, motor.loading) == (4, 4000)
    assert motor.flags == blind.BlindModelMotorStandardV1Flags.POWER_DETECTION
    shutter = model.shutter.shutter_config
    assert isinstance(shutter, blind.BlindModelShutterStandardV0)
    assert shutter.c_axis == 220
    assert [p.height for p in (shutter.p1, shutter.p2, shutter.p3, shutter.p4)] == [
        953
    ] * 4
    assert (shutter.phi_step, shutter.height_tolerance) == (624, 2)


def test_the_blind_model_of_the_dca_blob_follows_the_product_library(di1: bytes):
    (model,) = _nodes(di1, Package.BLIND, BlindType.BM)
    product = fplib.PRODUCTS[22]
    shutter = model.shutter.shutter_config
    assert product.c_axis is not None and round(product.c_axis) == shutter.c_axis
    heights = (
        product.p1_height,
        product.p2_height,
        product.p3_height,
        product.p4_height,
    )
    assert [round(h or 0) for h in heights] == [shutter.p1.height] * 4
    assert (
        product.phi_step is not None and int(product.phi_step * 10) == shutter.phi_step
    )
    assert product.height_tolerance == shutter.height_tolerance
    assert 1 in fplib.MOTOR_GROUPS[product.motor_group_id].motor_ids
    motor = fplib.MOTORS[1]
    standard = model.motor_config.motor
    assert (motor.speed, motor.ref_down1, motor.near_end_sw) == (
        standard.speed_up,
        standard.ref_down1,
        standard.near_end_sw,
    )
    assert motor.power_detection and motor.ecm is None


def test_the_motor_control_of_the_dca_blob(di1: bytes):
    (control,) = _nodes(di1, Package.BLIND, BlindType.MC)
    assert control.relay_reverse_time == 1000
    assert control.flags == blind.MotorControlV0Flags.POWER_DETECTION
    assert encode(control.end_switch_matrix) == b"\x0a"


def test_the_service_nodes_of_the_dca_blob(di1: bytes):
    channels = _nodes(di1, Package.SERVICE, ServiceType.CHFA_CH_CHANNEL)
    assert [c.channel_id for c in channels] == list(range(9))
    (log,) = _nodes(di1, Package.SERVICE, ServiceType.LOG)
    assert log == service.LogV0(
        flags=service.LogV0Flags(log_level=service.LogV0LogLevelType.INFO),
        maximum_number_of_log_files=96,
        state_logs_gap=4096,
    )


def test_describe_the_dca_blob(di1: bytes):
    entries = describe(di1)
    assert [e.name for e in entries] == [
        "SERVICE",
        "SENSOR",
        "OUTPUT",
        "BLIND",
        "FUNCTIONALITY",
    ]
    text = "\n".join(e.text() for e in entries)
    assert "  MC: 1 nodes" in text
    assert "relay_reverse_time: 1000" in text
    assert "raw" not in text
