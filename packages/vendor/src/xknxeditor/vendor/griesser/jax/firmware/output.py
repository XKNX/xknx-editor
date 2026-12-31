"""Firmware modules of the configuration blob's output package (3).

One dataclass per module version: ``encode`` writes its bit layout (:mod:`.bitstream`),
``decode`` reads it back."""

from dataclasses import dataclass, field
from enum import IntEnum, IntFlag
from typing import ClassVar, Self

from .bitstream import (
    BitReader,
    BitWriter,
    DecodeError,
    check_count,
    decode_any,
    decode_choice,
    isolated_size,
)
from .blind import BlindConflictResolverSourceV1, BlindConflictResolverTagsetV0

type BinaryMultiplexerMedia = BinaryMultiplexerLedV0


type ChannelStatusMedia = (
    ChannelStatusGltknxV0
    | ChannelStatusHmiV1
    | ChannelStatusKnxV1
    | ChannelStatusKnxV2
    | ChannelStatusLedV1
)


type ChannelStatusMediaWithRGB = (
    ChannelStatusGltknxV0
    | ChannelStatusHmiV1
    | ChannelStatusKnxV1
    | ChannelStatusKnxV2
    | ChannelStatusLedV1
    | ChannelStatusRgbknxV0
)


type GltMedia = GltBlindV0


type GriesserObjectCorrectionMedia = GriesserObjectCorrectionBlindV0


type GriesserObjectLimitMedia = GriesserObjectLimitBlindV0 | GriesserObjectLimitBlindV1


type GriesserObjectLockMedia = GriesserObjectLockBlindV1


type GriesserObjectMoveCommandMedia = GriesserObjectMoveCommandBlindV1


type OperatingModeMedia = OperatingModeBlindV0


type OperationMedia = OperationBlindV1 | OperationKnxV0


type SceneMedia = SceneBlindV0


type StatisticsMedia = StatisticsKnxV0


type SwitchMedia = SwitchBlindV0 | SwitchBlindV1 | SwitchKnxV0


type SystemEventMedia = SystemEventBlindV0


type UniversalKnxEventsStrategy = (
    UniversalKnxEventsShortLongDoubleV0
    | UniversalKnxEventsShortLongV0
    | UniversalKnxEventsSlopeV0
)


type UniversalKnxOutputVariant = (
    UniversalKnxBitV0 | UniversalKnxByteV0 | UniversalKnxWordV0
)


class ChannelStatusGltknxV0ObjectIncernationType(IntEnum):
    GRIESSER = 0
    STANDARD = 1


class ChannelStatusGltknxV0SendControlType(IntEnum):
    READ_ONLY = 0
    SEND_ERROR = 1
    SEND = 2


class ChannelStatusKnxV2Flags(IntFlag):
    LIMITATION_ACTIVE = 0x2000
    HEIGHT_LIMITED = 0x1000
    ANGLE_LIMITED = 0x800
    HEIGHT_FEEDBACK = 0x400
    ANGLE_FEEDBACK = 0x200
    LOCK_SECURITY = 0x100
    LOCK_OPERATION = 0x80
    LOCK_AUTO = 0x40
    CIRC_INTERRUPT = 0x20
    POSITION_UNKNOWN = 0x10
    POSITION_REACHED = 8
    POSITION_IN_SHADING_RANGE = 4
    POSITION_DOWN = 2
    POSITION_UP = 1


class ChannelStatusRgbknxV0Flags(IntFlag):
    LIMITATION_ACTIVE = 0x2000
    HEIGHT_LIMITED = 0x1000
    ANGLE_LIMITED = 0x800
    LOCK_SECURITY = 0x100
    LOCK_OPERATION = 0x80
    LOCK_AUTO = 0x40
    CIRC_INTERRUPT = 0x20
    POSITION_UNKNOWN = 0x10
    POSITION_REACHED = 8
    POSITION_IN_SHADING_RANGE = 4
    POSITION_DOWN = 2
    POSITION_UP = 1


class ChannelStatusV1PosSendCtrlType(IntEnum):
    OFF = 0
    READ_ONLY = 1
    ON_DESTINATION = 2
    ON_POSITION_CHANGE = 3


class ChannelStatusV2PosSendCtrlType(IntEnum):
    OFF = 0
    READ_ONLY = 1
    ON_DESTINATION = 2
    ON_POSITION_CHANGE = 3


class ChannelStatusV3PosSendCtrlType(IntEnum):
    OFF = 0
    READ_ONLY = 1
    ON_DESTINATION = 2
    ON_POSITION_CHANGE = 3


class GltV0ClearType(IntEnum):
    NEVER = 0
    GLT_LOCK_FLAG = 1
    LOCAL_COMMAND = 2
    CENTRAL_COMMAND = 3
    EVERY_COMMAND = 4


class GltV0FeatureFlags(IntFlag):
    ENABLE_POSITIONING = 4
    CONNECT_LOCAL = 2
    CONNECT_CENTRAL = 1


class GltV0SetType(IntEnum):
    NEVER = 0
    GLT_LOCK_FLAG = 1
    LOCAL_COMMAND = 2
    CENTRAL_COMMAND = 3
    EVERY_COMMAND = 4


class GriesserObjectLimitBlindV0FilterFlags(IntFlag):
    SECURITY_MOVEMENT = 1
    SECURITY_OPERATION = 2
    AUTOMATION_OPERATION = 4


class GriesserObjectLockBlindV1FeatureFlags(IntFlag):
    CLEAR_OTHER_LOCKS_ON_UNLOCK = 1


class GriesserObjectLockV1ProcessedLockType(IntEnum):
    MOVE_COMMAND = 0
    OPERATION = 1


class GriesserObjectMoveCommandBlindV1FeatureFlags(IntFlag):
    CLEAR_OTHER_LOCKS_ON_MV_CMD = 4
    CLEAR_OWN_LOCK_ON_MV_CMD = 2
    REVOKE_POS_ON_MV_CMD_LOCK_CLEAR = 1


class GriesserObjectMoveCommandV0PriorityFilterFlags(IntFlag):
    BORDER = 0x20
    AUTOMATION = 0x10
    PRIORITY = 8
    WARNING = 4
    SECURITY = 2
    DANGER = 1


class OperatingModeBlindV0OperationType(IntEnum):
    NONE = 0
    UP = 1
    DOWN = 2
    SHADE_POSITION = 3
    HEIGHT = 4
    ANGLE = 5
    POSITION = 6


class OperatingModeV0InitModeType(IntEnum):
    INIT_TO_MODE0 = 0
    INIT_TO_MODE1 = 1
    INIT_TO_MODE2 = 2
    INIT_TO_MODE3 = 3
    AWAIT_MODE_CHANGE_EVENT = 15


class OperationBlindV1LockFilterFlags(IntFlag):
    ACCEPT_LOCK_SETS = 2
    ACCEPT_LOCK_CLEARS = 1


class OperationBlindV1LockStrategyType(IntEnum):
    DONT_INTERPRETE_OPERATION = 0
    CLEAR_ON_OPERATION = 1
    CLEAR_ON_UP = 2
    SET_ON_OPERATION = 3
    SET_ON_OPERATION_CLEAR_ON_UP = 4


class OperationKnxV0CoAvailabilityFlags(IntFlag):
    ANGLE = 0x40
    HEIGHT = 0x20
    HEIGHT_ANGLE = 0x10
    STEP_STOP = 8
    STOP = 4
    UP_GLARE = 2
    UP_DOWN = 1


class SwitchBlindCommandV0OperatorType(IntEnum):
    UP = 0
    DOWN = 1
    STOP = 2
    PREDEFINED_POSITION = 3
    HEIGHT = 4
    ANGLE = 5
    POSITION = 6
    GLARE_PROTECTION = 7


class SwitchBlindLimitV0OperatorType(IntEnum):
    SHADE_POSITION = 0
    HEIGHT = 1
    ANGLE = 2
    ANGLE_HEIGHT = 3


class SwitchBlindLockV0LockOnOffType(IntEnum):
    NONE = 0
    SET = 1
    CLEAR = 2


class SwitchBlindLockV0LockOnOnType(IntEnum):
    NONE = 0
    SET = 1
    CLEAR = 2


class SwitchBlindV0CmdSwitchOffType(IntEnum):
    NONE = 0
    UP = 1
    DOWN = 2
    STOP = 3
    HEIGHT = 4
    ANGLE = 5
    POSITION = 6
    GLARE_PROTECT = 7


class SwitchBlindV0CmdSwitchOnType(IntEnum):
    NONE = 0
    UP = 1
    DOWN = 2
    STOP = 3
    HEIGHT = 4
    ANGLE = 5
    POSITION = 6
    GLARE_PROTECT = 7


class SwitchBlindV0LockSwitchOffType(IntEnum):
    NONE = 0
    SET = 1
    CLEAR = 2


class SwitchBlindV0LockSwitchOnType(IntEnum):
    NONE = 0
    SET = 1
    CLEAR = 2


class SwitchBlindV1FeatureFlags(IntFlag):
    LIMIT_ON_ON_OR_OFF = 0x10
    HAS_LIMIT = 8
    HAS_LOCK = 4
    HAS_CMD_ON_ON = 2
    HAS_CMD_ON_OFF = 1


class SwitchKnxV0Flags(IntFlag):
    SEND_ON_INITIALIZE = 1


class SwitchV2Flags(IntFlag):
    CONNECT_FUNCTIONALITY = 1


class SystemEventBlindV0Flags(IntFlag):
    SYSTEM_RESET = 1
    BUS_INTERRUPT = 2
    BUS_RETURN = 4
    POWER_RETURN = 8


class SystemEventBlindV0LockSpecType(IntEnum):
    KEEP = 0
    SET = 1
    CLEAR = 2


class SystemEventBlindV0PositionType(IntEnum):
    NONE = 0
    UP = 1
    DOWN = 2
    PX = 3
    HEIGHT = 4
    ANGLE = 5
    POSITION = 6


class UniversalKnxBitV0EnumType(IntEnum):
    VALUE0 = 0
    VALUE1 = 1
    TOGGLE = 2


class UniversalKnxEventsShortLongDoubleV0EnumType(IntEnum):
    SHORT = 1
    LONG = 2
    LONG_RELEASE = 3
    DOUBLE = 4


class UniversalKnxEventsShortLongV0EnumType(IntEnum):
    SHORT = 1
    LONG = 2
    LONG_RELEASE = 3


class UniversalKnxEventsSlopeV0EnumType(IntEnum):
    PRESS = 1
    RELEASE = 2


# Parameters of a system event's position, and of a scene's command.
_POSITION_PARAMETERS: dict[int, int] = {
    SystemEventBlindV0PositionType.PX: 1,
    SystemEventBlindV0PositionType.HEIGHT: 1,
    SystemEventBlindV0PositionType.ANGLE: 1,
    SystemEventBlindV0PositionType.POSITION: 2,
}


@dataclass(kw_only=True)
class BinaryMultiplexerLedV0PatternGroup:
    MODULE: ClassVar[str] = "OUTPUT.BinaryMultiplexer.LED.V0.PatternGroup"

    sensor_number: int = 0
    led_pattern: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.sensor_number, 8)
        w.write(self.led_pattern, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        sensor_number = r.read(8)
        led_pattern = r.read(32)
        return cls(sensor_number=sensor_number, led_pattern=led_pattern)


@dataclass(kw_only=True)
class BinaryMultiplexerLedV0:
    MODULE: ClassVar[str] = "OUTPUT.BinaryMultiplexer.LED.V0.LED"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    fo_service_number: int = 0
    pattern_array: list[BinaryMultiplexerLedV0PatternGroup] = field(
        default_factory=list[BinaryMultiplexerLedV0PatternGroup]
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.fo_service_number, 8)
        w.write(len(self.pattern_array), 8)
        check_count(len(self.pattern_array), 1, 3)
        for item in self.pattern_array:
            item.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        fo_service_number = r.read(8)
        number_of_patterns = r.read(8)
        pattern_array = r.repeat(
            number_of_patterns, lambda: BinaryMultiplexerLedV0PatternGroup.decode(r)
        )
        r.check_count(len(pattern_array), 1, 3)
        return cls(fo_service_number=fo_service_number, pattern_array=pattern_array)


@dataclass(kw_only=True)
class BinaryMultiplexerV0InputGroup:
    MODULE: ClassVar[str] = "OUTPUT.BinaryMultiplexer.V0.InputGroup"

    id: int = 0
    sensor_number: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.id, 8)
        w.write(self.sensor_number, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        id = r.read(8)
        sensor_number = r.read(8)
        return cls(id=id, sensor_number=sensor_number)


@dataclass(kw_only=True)
class BinaryMultiplexerV0:
    MODULE: ClassVar[str] = "OUTPUT.BinaryMultiplexer.V0.BinaryMultiplexer"
    VERSION: ClassVar[int] = 0

    input_array: list[BinaryMultiplexerV0InputGroup] = field(
        default_factory=list[BinaryMultiplexerV0InputGroup]
    )
    media: BinaryMultiplexerMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.media.ID, 8)
        w.write(len(self.input_array), 8)
        check_count(len(self.input_array), 1, 3)
        for item in self.input_array:
            item.encode(w)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        media_identifier = r.read(8)
        number_of_inputs = r.read(8)
        input_array = r.repeat(
            number_of_inputs, lambda: BinaryMultiplexerV0InputGroup.decode(r)
        )
        r.check_count(len(input_array), 1, 3)
        media = decode_choice(r, media_identifier, _BINARY_MULTIPLEXER_MEDIA)
        return cls(input_array=input_array, media=media)


@dataclass(kw_only=True)
class ChannelStatusGltknxV0FeatureFlags:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.GLTKNX.V0.FeatureFlags"
    RES: ClassVar[int] = 0

    send_control: int = field(
        default=0, metadata={"enum": ChannelStatusGltknxV0SendControlType}
    )
    object_incernation: int = field(
        default=0, metadata={"enum": ChannelStatusGltknxV0ObjectIncernationType}
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.RES, 5, pack=True)
        w.write(self.send_control, 2, pack=True)
        w.write(self.object_incernation, 1, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RES, 5, pack=True)
        send_control = r.read(2, pack=True)
        object_incernation = r.read(1, pack=True)
        return cls(send_control=send_control, object_incernation=object_incernation)


@dataclass(kw_only=True)
class ChannelStatusGltknxV0:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.GLTKNX.V0.GLTKNX"
    ID: ClassVar[int] = 3
    VERSION: ClassVar[int] = 0

    knxs: int = 0
    feature_flags: ChannelStatusGltknxV0FeatureFlags = field(
        default_factory=ChannelStatusGltknxV0FeatureFlags
    )
    co_number: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.knxs, 8)
        self.feature_flags.encode(w)
        w.write(self.co_number, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        knxs = r.read(8)
        feature_flags = ChannelStatusGltknxV0FeatureFlags.decode(r)
        co_number = r.read(16)
        return cls(knxs=knxs, feature_flags=feature_flags, co_number=co_number)


@dataclass(kw_only=True)
class ChannelStatusHmiV1:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.HMI.V1.HMI"
    ID: ClassVar[int] = 2
    VERSION: ClassVar[int] = 1

    channel_index: int = 0
    pattern_overcurrent: int = 0
    pattern_interrupt: int = 0
    pattern_operation: int = 0
    pattern_auto: int = 0
    pattern_idle: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel_index, 8)
        w.write(self.pattern_overcurrent, 32)
        w.write(self.pattern_interrupt, 32)
        w.write(self.pattern_operation, 32)
        w.write(self.pattern_auto, 32)
        w.write(self.pattern_idle, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel_index = r.read(8)
        pattern_overcurrent = r.read(32)
        pattern_interrupt = r.read(32)
        pattern_operation = r.read(32)
        pattern_auto = r.read(32)
        pattern_idle = r.read(32)
        return cls(
            channel_index=channel_index,
            pattern_overcurrent=pattern_overcurrent,
            pattern_interrupt=pattern_interrupt,
            pattern_operation=pattern_operation,
            pattern_auto=pattern_auto,
            pattern_idle=pattern_idle,
        )


@dataclass(kw_only=True)
class ChannelStatusKnxV1Flags:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.KNX.V1.Flags"
    RESERVED_BITS: ClassVar[int] = 0

    lock_security: bool = False
    lock_operation: bool = False
    lock_auto: bool = False
    circ_interrupt: bool = False
    position_unknown: bool = False
    position_reached: bool = False
    position_in_shading_range: bool = False
    position_down: bool = False
    position_up: bool = False

    def encode(self, w: BitWriter) -> None:
        w.write(self.RESERVED_BITS, 7, pack=True)
        w.write(self.lock_security, 1, pack=True)
        w.write(self.lock_operation, 1, pack=True)
        w.write(self.lock_auto, 1, pack=True)
        w.write(self.circ_interrupt, 1, pack=True)
        w.write(self.position_unknown, 1, pack=True)
        w.write(self.position_reached, 1, pack=True)
        w.write(self.position_in_shading_range, 1, pack=True)
        w.write(self.position_down, 1, pack=True)
        w.write(self.position_up, 1, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RESERVED_BITS, 7, pack=True)
        lock_security = r.flag(pack=True)
        lock_operation = r.flag(pack=True)
        lock_auto = r.flag(pack=True)
        circ_interrupt = r.flag(pack=True)
        position_unknown = r.flag(pack=True)
        position_reached = r.flag(pack=True)
        position_in_shading_range = r.flag(pack=True)
        position_down = r.flag(pack=True)
        position_up = r.flag(pack=True)
        return cls(
            lock_security=lock_security,
            lock_operation=lock_operation,
            lock_auto=lock_auto,
            circ_interrupt=circ_interrupt,
            position_unknown=position_unknown,
            position_reached=position_reached,
            position_in_shading_range=position_in_shading_range,
            position_down=position_down,
            position_up=position_up,
        )


@dataclass(kw_only=True)
class ChannelStatusKnxV1:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.KNX.V1.KNX"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 1

    knxs: int = 0
    co_angle: int = 0
    co_height: int = 0
    flags: ChannelStatusKnxV1Flags = field(default_factory=ChannelStatusKnxV1Flags)
    co_position_up: int = 0
    co_position_down: int = 0
    co_position_in_shading_range: int = 0
    co_position_reached: int = 0
    co_position_unknown: int = 0
    co_circ_interrupt: int = 0
    co_lock_auto: int = 0
    co_lock_operation: int = 0
    co_lock_security: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.knxs, 32)
        w.write(self.co_angle, 16)
        w.write(self.co_height, 16)
        self.flags.encode(w)
        w.write(self.co_position_up, 16)
        w.write(self.co_position_down, 16)
        w.write(self.co_position_in_shading_range, 16)
        w.write(self.co_position_reached, 16)
        w.write(self.co_position_unknown, 16)
        w.write(self.co_circ_interrupt, 16)
        w.write(self.co_lock_auto, 16)
        w.write(self.co_lock_operation, 16)
        w.write(self.co_lock_security, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        knxs = r.read(32)
        co_angle = r.read(16)
        co_height = r.read(16)
        flags = ChannelStatusKnxV1Flags.decode(r)
        co_position_up = r.read(16)
        co_position_down = r.read(16)
        co_position_in_shading_range = r.read(16)
        co_position_reached = r.read(16)
        co_position_unknown = r.read(16)
        co_circ_interrupt = r.read(16)
        co_lock_auto = r.read(16)
        co_lock_operation = r.read(16)
        co_lock_security = r.read(16)
        return cls(
            knxs=knxs,
            co_angle=co_angle,
            co_height=co_height,
            flags=flags,
            co_position_up=co_position_up,
            co_position_down=co_position_down,
            co_position_in_shading_range=co_position_in_shading_range,
            co_position_reached=co_position_reached,
            co_position_unknown=co_position_unknown,
            co_circ_interrupt=co_circ_interrupt,
            co_lock_auto=co_lock_auto,
            co_lock_operation=co_lock_operation,
            co_lock_security=co_lock_security,
        )


@dataclass(kw_only=True)
class ChannelStatusKnxV2:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.KNX.V2.KNX"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 2

    knxs: int = 0
    flags: int = field(default=0, metadata={"enum": ChannelStatusKnxV2Flags})
    cos: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.knxs, 8)
        w.write(self.flags, 16)
        check_count(len(self.cos), 1, None)
        for item in self.cos:
            w.write(item, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        knxs = r.read(8)
        flags = r.read(16)
        cos = r.until_end(lambda: r.read(16))
        r.check_count(len(cos), 1, None)
        return cls(knxs=knxs, flags=flags, cos=cos)


@dataclass(kw_only=True)
class ChannelStatusLedV1:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.LED.V1.LED"
    ID: ClassVar[int] = 1
    VERSION: ClassVar[int] = 1

    output_instance: int = 0
    pattern_operation: int = 0
    pattern_auto: int = 0
    pattern_idle: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.output_instance, 8)
        w.write(self.pattern_operation, 32)
        w.write(self.pattern_auto, 32)
        w.write(self.pattern_idle, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        output_instance = r.read(8)
        pattern_operation = r.read(32)
        pattern_auto = r.read(32)
        pattern_idle = r.read(32)
        return cls(
            output_instance=output_instance,
            pattern_operation=pattern_operation,
            pattern_auto=pattern_auto,
            pattern_idle=pattern_idle,
        )


@dataclass(kw_only=True)
class ChannelStatusRgbknxV0StateDescriptor:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.RGBKNX.V0.StateDescriptor"

    red_active: int = 0
    green_active: int = 0
    blue_active: int = 0
    red_inactive: int = 0
    green_inactive: int = 0
    blue_inactive: int = 0
    co_number: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.red_active, 8)
        w.write(self.green_active, 8)
        w.write(self.blue_active, 8)
        w.write(self.red_inactive, 8)
        w.write(self.green_inactive, 8)
        w.write(self.blue_inactive, 8)
        w.write(self.co_number, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        red_active = r.read(8)
        green_active = r.read(8)
        blue_active = r.read(8)
        red_inactive = r.read(8)
        green_inactive = r.read(8)
        blue_inactive = r.read(8)
        co_number = r.read(16)
        return cls(
            red_active=red_active,
            green_active=green_active,
            blue_active=blue_active,
            red_inactive=red_inactive,
            green_inactive=green_inactive,
            blue_inactive=blue_inactive,
            co_number=co_number,
        )


@dataclass(kw_only=True)
class ChannelStatusRgbknxV0:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.RGBKNX.V0.RGBKNX"
    ID: ClassVar[int] = 4
    VERSION: ClassVar[int] = 0

    flags: int = field(default=0, metadata={"enum": ChannelStatusRgbknxV0Flags})
    states: list[ChannelStatusRgbknxV0StateDescriptor] = field(
        default_factory=list[ChannelStatusRgbknxV0StateDescriptor]
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.flags, 16)
        check_count(len(self.states), 1, None)
        for item in self.states:
            item.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        flags = r.read(16)
        states = r.until_end(lambda: ChannelStatusRgbknxV0StateDescriptor.decode(r))
        r.check_count(len(states), 1, None)
        return cls(flags=flags, states=states)


@dataclass(kw_only=True)
class ChannelStatusV1:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.V1.ChannelStatus"
    VERSION: ClassVar[int] = 1
    RESERVED: ClassVar[int] = 0

    channel_id: int = 0
    pos_send_ctrl: int = field(
        default=0, metadata={"enum": ChannelStatusV1PosSendCtrlType}
    )
    pos_delta: int = 0
    tag_lock_op: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    tag_lock_auto: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    tag_lock_sec: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    media: ChannelStatusMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8, pack=True)
        w.write(self.media.ID, 8, pack=True)
        w.write(self.channel_id, 8, pack=True)
        w.write(self.RESERVED, 6, pack=True)
        w.write(self.pos_send_ctrl, 2, pack=True)
        w.write(self.pos_delta, 8, pack=True)
        self.tag_lock_op.encode(w)
        self.tag_lock_auto.encode(w)
        self.tag_lock_sec.encode(w)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8, pack=True)
        media_identifier = r.read(8, pack=True)
        channel_id = r.read(8, pack=True)
        r.expect(cls.RESERVED, 6, pack=True)
        pos_send_ctrl = r.read(2, pack=True)
        pos_delta = r.read(8, pack=True)
        tag_lock_op = BlindConflictResolverTagsetV0.decode(r)
        tag_lock_auto = BlindConflictResolverTagsetV0.decode(r)
        tag_lock_sec = BlindConflictResolverTagsetV0.decode(r)
        media = decode_choice(r, media_identifier, _CHANNEL_STATUS_MEDIA)
        return cls(
            channel_id=channel_id,
            pos_send_ctrl=pos_send_ctrl,
            pos_delta=pos_delta,
            tag_lock_op=tag_lock_op,
            tag_lock_auto=tag_lock_auto,
            tag_lock_sec=tag_lock_sec,
            media=media,
        )


@dataclass(kw_only=True)
class ChannelStatusV2:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.V2.ChannelStatus"
    VERSION: ClassVar[int] = 2
    RESERVED: ClassVar[int] = 0

    channel_id: int = 0
    pos_send_ctrl: int = field(
        default=0, metadata={"enum": ChannelStatusV2PosSendCtrlType}
    )
    pos_delta: int = 0
    tag_lock_op: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    tag_lock_auto: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    tag_lock_sec: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    sensor_array: list[int] = field(default_factory=list[int])
    media: ChannelStatusMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8, pack=True)
        w.write(self.media.ID, 8, pack=True)
        w.write(self.channel_id, 8, pack=True)
        w.write(self.RESERVED, 5, pack=True)
        w.write(len(self.sensor_array), 1, pack=True)
        w.write(self.pos_send_ctrl, 2, pack=True)
        w.write(self.pos_delta, 8, pack=True)
        self.tag_lock_op.encode(w)
        self.tag_lock_auto.encode(w)
        self.tag_lock_sec.encode(w)
        check_count(len(self.sensor_array), 0, 1)
        for item in self.sensor_array:
            w.write(item, 8, pack=True)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8, pack=True)
        media_identifier = r.read(8, pack=True)
        channel_id = r.read(8, pack=True)
        r.expect(cls.RESERVED, 5, pack=True)
        number_of_sensors = r.read(1, pack=True)
        pos_send_ctrl = r.read(2, pack=True)
        pos_delta = r.read(8, pack=True)
        tag_lock_op = BlindConflictResolverTagsetV0.decode(r)
        tag_lock_auto = BlindConflictResolverTagsetV0.decode(r)
        tag_lock_sec = BlindConflictResolverTagsetV0.decode(r)
        sensor_array = r.repeat(number_of_sensors, lambda: r.read(8, pack=True))
        r.check_count(len(sensor_array), 0, 1)
        media = decode_choice(r, media_identifier, _CHANNEL_STATUS_MEDIA)
        return cls(
            channel_id=channel_id,
            pos_send_ctrl=pos_send_ctrl,
            pos_delta=pos_delta,
            tag_lock_op=tag_lock_op,
            tag_lock_auto=tag_lock_auto,
            tag_lock_sec=tag_lock_sec,
            sensor_array=sensor_array,
            media=media,
        )


@dataclass(kw_only=True)
class ChannelStatusV3:
    MODULE: ClassVar[str] = "OUTPUT.ChannelStatus.V3.ChannelStatus"
    VERSION: ClassVar[int] = 3
    RESERVED: ClassVar[int] = 0

    channel_id: int = 0
    pos_send_ctrl: int = field(
        default=0, metadata={"enum": ChannelStatusV3PosSendCtrlType}
    )
    pos_delta: int = 0
    tag_lock_op: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    tag_lock_auto: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    tag_lock_sec: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    sensor_array: list[int] = field(default_factory=list[int])
    media_with_rgb: ChannelStatusMediaWithRGB
    drive_in_limit_tagset_array: list[BlindConflictResolverTagsetV0] = field(
        default_factory=list[BlindConflictResolverTagsetV0]
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8, pack=True)
        w.write(self.media_with_rgb.ID, 8, pack=True)
        w.write(self.channel_id, 8, pack=True)
        w.write(self.RESERVED, 4, pack=True)
        w.write(len(self.drive_in_limit_tagset_array), 1, pack=True)
        w.write(len(self.sensor_array), 1, pack=True)
        w.write(self.pos_send_ctrl, 2, pack=True)
        w.write(self.pos_delta, 8, pack=True)
        self.tag_lock_op.encode(w)
        self.tag_lock_auto.encode(w)
        self.tag_lock_sec.encode(w)
        check_count(len(self.sensor_array), 0, 1)
        for item in self.sensor_array:
            w.write(item, 8, pack=True)
        w.write(isolated_size(self.media_with_rgb), 8, pack=True)
        self.media_with_rgb.encode(w)
        check_count(len(self.drive_in_limit_tagset_array), 0, 1)
        for item in self.drive_in_limit_tagset_array:
            item.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8, pack=True)
        media_identifier = r.read(8, pack=True)
        channel_id = r.read(8, pack=True)
        r.expect(cls.RESERVED, 4, pack=True)
        drive_in_limit_enable = r.read(1, pack=True)
        number_of_sensors = r.read(1, pack=True)
        pos_send_ctrl = r.read(2, pack=True)
        pos_delta = r.read(8, pack=True)
        tag_lock_op = BlindConflictResolverTagsetV0.decode(r)
        tag_lock_auto = BlindConflictResolverTagsetV0.decode(r)
        tag_lock_sec = BlindConflictResolverTagsetV0.decode(r)
        sensor_array = r.repeat(number_of_sensors, lambda: r.read(8, pack=True))
        r.check_count(len(sensor_array), 0, 1)
        media_length = r.read(8, pack=True)
        with r.window(media_length):
            media_with_rgb = decode_choice(
                r, media_identifier, _CHANNEL_STATUS_MEDIA_WITH_RGB
            )
        drive_in_limit_tagset_array = r.repeat(
            drive_in_limit_enable, lambda: BlindConflictResolverTagsetV0.decode(r)
        )
        r.check_count(len(drive_in_limit_tagset_array), 0, 1)
        return cls(
            channel_id=channel_id,
            pos_send_ctrl=pos_send_ctrl,
            pos_delta=pos_delta,
            tag_lock_op=tag_lock_op,
            tag_lock_auto=tag_lock_auto,
            tag_lock_sec=tag_lock_sec,
            sensor_array=sensor_array,
            media_with_rgb=media_with_rgb,
            drive_in_limit_tagset_array=drive_in_limit_tagset_array,
        )


@dataclass(kw_only=True)
class GltBlindV0:
    MODULE: ClassVar[str] = "OUTPUT.GLT.Blind.V0.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    channel_id: int = 0
    my_tag: int = 0
    bcr_source: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )
    tagset: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel_id, 8)
        w.write(self.my_tag, 8)
        w.write(isolated_size(self.bcr_source), 8)
        self.bcr_source.encode(w)
        self.tagset.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel_id = r.read(8)
        my_tag = r.read(8)
        length_of_bcr_source = r.read(8)
        with r.window(length_of_bcr_source):
            bcr_source = BlindConflictResolverSourceV1.decode(r)
        tagset = BlindConflictResolverTagsetV0.decode(r)
        return cls(
            channel_id=channel_id, my_tag=my_tag, bcr_source=bcr_source, tagset=tagset
        )


@dataclass(kw_only=True)
class GltV0Locking:
    MODULE: ClassVar[str] = "OUTPUT.GLT.V0.Locking"
    RESERVED_BITS: ClassVar[int] = 0

    set: int = field(default=0, metadata={"enum": GltV0SetType})
    clear: int = field(default=0, metadata={"enum": GltV0ClearType})

    def encode(self, w: BitWriter) -> None:
        w.write(self.RESERVED_BITS, 2, pack=True)
        w.write(self.set, 3, pack=True)
        w.write(self.clear, 3, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RESERVED_BITS, 2, pack=True)
        set = r.read(3, pack=True)
        clear = r.read(3, pack=True)
        return cls(set=set, clear=clear)


@dataclass(kw_only=True)
class GltV0:
    MODULE: ClassVar[str] = "OUTPUT.GLT.V0.GLT"
    VERSION: ClassVar[int] = 0

    sensor_id: int = 0
    feature_flags: int = field(default=0, metadata={"enum": GltV0FeatureFlags})
    locking: GltV0Locking = field(default_factory=GltV0Locking)
    media: GltMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_id, 8)
        w.write(self.feature_flags, 8)
        self.locking.encode(w)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_id = r.read(8)
        feature_flags = r.read(8)
        locking = GltV0Locking.decode(r)
        media_identifier = r.read(8)
        media = decode_choice(r, media_identifier, _GLT_MEDIA)
        return cls(
            sensor_id=sensor_id,
            feature_flags=feature_flags,
            locking=locking,
            media=media,
        )


@dataclass(kw_only=True)
class GriesserObjectCorrectionBlindV0:
    MODULE: ClassVar[str] = "OUTPUT.GriesserObject.Correction.Blind.V0.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    channel_id: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 16)
        w.write(self.channel_id, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 16)
        channel_id = r.read(8)
        return cls(channel_id=channel_id)


@dataclass(kw_only=True)
class GriesserObjectCorrectionV0:
    MODULE: ClassVar[str] = "OUTPUT.GriesserObject.Correction.V0.Correction"
    VERSION: ClassVar[int] = 0

    sensor_num: int = 0
    media: GriesserObjectCorrectionMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 16)
        w.write(self.sensor_num, 32)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 16)
        sensor_num = r.read(32)
        media_identifier = r.read(8)
        media = decode_choice(r, media_identifier, _GRIESSER_OBJECT_CORRECTION_MEDIA)
        return cls(sensor_num=sensor_num, media=media)


@dataclass(kw_only=True)
class GriesserObjectLimitBlindV0:
    MODULE: ClassVar[str] = "OUTPUT.GriesserObject.Limit.Blind.V0.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    channel_id: int = 0
    filter: int = field(
        default=0, metadata={"enum": GriesserObjectLimitBlindV0FilterFlags}
    )
    source_config: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel_id, 8)
        w.write(self.filter, 8)
        self.source_config.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel_id = r.read(8)
        filter = r.read(8)
        source_config = BlindConflictResolverSourceV1.decode(r)
        return cls(channel_id=channel_id, filter=filter, source_config=source_config)


@dataclass(kw_only=True)
class GriesserObjectLimitBlindV1:
    MODULE: ClassVar[str] = "OUTPUT.GriesserObject.Limit.Blind.V1.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 1

    channel_id: int = 0
    bcr_source_config: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel_id, 8)
        w.write(isolated_size(self.bcr_source_config), 8)
        self.bcr_source_config.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel_id = r.read(8)
        bcr_source_config_length = r.read(8)
        with r.window(bcr_source_config_length):
            bcr_source_config = BlindConflictResolverSourceV1.decode(r)
        return cls(channel_id=channel_id, bcr_source_config=bcr_source_config)


@dataclass(kw_only=True)
class GriesserObjectLimitV0:
    MODULE: ClassVar[str] = "OUTPUT.GriesserObject.Limit.V0.Limit"
    VERSION: ClassVar[int] = 0

    sensor_num: int = 0
    media: GriesserObjectLimitMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 32)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(32)
        media_identifier = r.read(8)
        media = decode_choice(r, media_identifier, _GRIESSER_OBJECT_LIMIT_MEDIA)
        return cls(sensor_num=sensor_num, media=media)


@dataclass(kw_only=True)
class GriesserObjectLockBlindV1:
    MODULE: ClassVar[str] = "OUTPUT.GriesserObject.Lock.Blind.V1.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 1

    channel_id: int = 0
    feature_flags: int = field(
        default=0, metadata={"enum": GriesserObjectLockBlindV1FeatureFlags}
    )
    own_lock_tag_number: int = 0
    tags_to_clear_on_unlock: BlindConflictResolverTagsetV0 | None = None
    source_config: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel_id, 8)
        w.write(self.feature_flags, 8)
        w.write(self.own_lock_tag_number, 8)
        if self.tags_to_clear_on_unlock is not None:
            self.tags_to_clear_on_unlock.encode(w)
        self.source_config.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel_id = r.read(8)
        feature_flags = r.read(8)
        own_lock_tag_number = r.read(8)
        tags_to_clear_on_unlock = (
            BlindConflictResolverTagsetV0.decode(r)
            if bool(
                feature_flags
                & GriesserObjectLockBlindV1FeatureFlags.CLEAR_OTHER_LOCKS_ON_UNLOCK
            )
            else None
        )
        source_config = BlindConflictResolverSourceV1.decode(r)
        return cls(
            channel_id=channel_id,
            feature_flags=feature_flags,
            own_lock_tag_number=own_lock_tag_number,
            tags_to_clear_on_unlock=tags_to_clear_on_unlock,
            source_config=source_config,
        )


@dataclass(kw_only=True)
class GriesserObjectLockV1:
    MODULE: ClassVar[str] = "OUTPUT.GriesserObject.Lock.V1.Lock"
    VERSION: ClassVar[int] = 1

    sensor_num: int = 0
    processed_lock_type: int = field(
        default=0, metadata={"enum": GriesserObjectLockV1ProcessedLockType}
    )
    media: GriesserObjectLockMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 32)
        w.write(self.processed_lock_type, 8)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(32)
        processed_lock_type = r.read(8)
        media_identifier = r.read(8)
        media = decode_choice(r, media_identifier, _GRIESSER_OBJECT_LOCK_MEDIA)
        return cls(
            sensor_num=sensor_num, processed_lock_type=processed_lock_type, media=media
        )


@dataclass(kw_only=True)
class GriesserObjectMoveCommandBlindV1:
    MODULE: ClassVar[str] = "OUTPUT.GriesserObject.MoveCommand.Blind.V1.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 1

    channel_id: int = 0
    feature_flags: int = field(
        default=0, metadata={"enum": GriesserObjectMoveCommandBlindV1FeatureFlags}
    )
    own_tag_list: list[int] = field(default_factory=list[int])
    tags_to_clear_on_unlock: BlindConflictResolverTagsetV0 | None = None
    source_config: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel_id, 8)
        w.write(self.feature_flags, 8)
        check_count(len(self.own_tag_list), 0, 1)
        for item in self.own_tag_list:
            w.write(item, 8)
        if self.tags_to_clear_on_unlock is not None:
            self.tags_to_clear_on_unlock.encode(w)
        self.source_config.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel_id = r.read(8)
        feature_flags = r.read(8)
        # The flags do not always announce the own tag; the rest of the node tells.
        for count in (1, 0):
            mark = r.mark()
            try:
                own_tag_list = r.repeat(count, lambda: r.read(8))
                tags_to_clear_on_unlock = (
                    BlindConflictResolverTagsetV0.decode(r)
                    if feature_flags
                    & GriesserObjectMoveCommandBlindV1FeatureFlags.CLEAR_OTHER_LOCKS_ON_MV_CMD
                    else None
                )
                source_config = BlindConflictResolverSourceV1.decode(r)
                if r.remaining():
                    raise DecodeError("Bytes after the source")
            except DecodeError:
                r.reset(mark)
                continue
            return cls(
                channel_id=channel_id,
                feature_flags=feature_flags,
                own_tag_list=own_tag_list,
                tags_to_clear_on_unlock=tags_to_clear_on_unlock,
                source_config=source_config,
            )
        raise DecodeError("No own tag count matches")


@dataclass(kw_only=True)
class GriesserObjectMoveCommandV0:
    MODULE: ClassVar[str] = "OUTPUT.GriesserObject.MoveCommand.V0.MoveCommand"
    VERSION: ClassVar[int] = 0

    sensor_num: int = 0
    priority_filter: int = field(
        default=0, metadata={"enum": GriesserObjectMoveCommandV0PriorityFilterFlags}
    )
    media: GriesserObjectMoveCommandMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 32)
        w.write(self.priority_filter, 8)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(32)
        priority_filter = r.read(8)
        media_identifier = r.read(8)
        media = decode_choice(r, media_identifier, _GRIESSER_OBJECT_MOVE_COMMAND_MEDIA)
        return cls(sensor_num=sensor_num, priority_filter=priority_filter, media=media)


@dataclass(kw_only=True)
class OperatingModeBlindV0Command:
    MODULE: ClassVar[str] = "OUTPUT.OperatingMode.Blind.V0.Command"

    operation: int = field(
        default=0, metadata={"enum": OperatingModeBlindV0OperationType}
    )
    params: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        w.write(len(self.params), 2, pack=True)
        w.write(self.operation, 6, pack=True)
        check_count(len(self.params), 0, 2)
        for item in self.params:
            w.write(item, 8, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        param_count = r.read(2, pack=True)
        operation = r.read(6, pack=True)
        params = r.repeat(param_count, lambda: r.read(8, pack=True))
        r.check_count(len(params), 0, 2)
        return cls(operation=operation, params=params)


@dataclass(kw_only=True)
class OperatingModeBlindV0Mode:
    MODULE: ClassVar[str] = "OUTPUT.OperatingMode.Blind.V0.Mode"

    tag_to_set_on_enter: int = 0
    tags_to_clear_on_enter: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    command: OperatingModeBlindV0Command = field(
        default_factory=OperatingModeBlindV0Command
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.tag_to_set_on_enter, 8)
        self.tags_to_clear_on_enter.encode(w)
        self.command.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        tag_to_set_on_enter = r.read(8)
        tags_to_clear_on_enter = BlindConflictResolverTagsetV0.decode(r)
        command = OperatingModeBlindV0Command.decode(r)
        return cls(
            tag_to_set_on_enter=tag_to_set_on_enter,
            tags_to_clear_on_enter=tags_to_clear_on_enter,
            command=command,
        )


@dataclass(kw_only=True)
class OperatingModeBlindV0:
    MODULE: ClassVar[str] = "OUTPUT.OperatingMode.Blind.V0.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    channel: int = 0
    bcr_source_config: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )
    modes: list[OperatingModeBlindV0Mode] = field(
        default_factory=list[OperatingModeBlindV0Mode]
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel, 8)
        w.write(isolated_size(self.bcr_source_config), 8)
        self.bcr_source_config.encode(w)
        w.write(len(self.modes), 8)
        check_count(len(self.modes), 2, 4)
        for item in self.modes:
            item.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel = r.read(8)
        bcr_config_length = r.read(8)
        with r.window(bcr_config_length):
            bcr_source_config = BlindConflictResolverSourceV1.decode(r)
        mode_count = r.read(8)
        modes = r.repeat(mode_count, lambda: OperatingModeBlindV0Mode.decode(r))
        r.check_count(len(modes), 2, 4)
        return cls(channel=channel, bcr_source_config=bcr_source_config, modes=modes)


@dataclass(kw_only=True)
class OperatingModeV0:
    MODULE: ClassVar[str] = "OUTPUT.OperatingMode.V0.OperatingMode"
    VERSION: ClassVar[int] = 0

    functionality_number: int = 0
    init_mode: int = field(default=0, metadata={"enum": OperatingModeV0InitModeType})
    media: OperatingModeMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.media.ID, 8)
        w.write(self.functionality_number, 8)
        w.write(self.init_mode, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        media_identifier = r.read(8)
        functionality_number = r.read(8)
        init_mode = r.read(8)
        media = decode_choice(r, media_identifier, _OPERATING_MODE_MEDIA)
        return cls(
            functionality_number=functionality_number, init_mode=init_mode, media=media
        )


@dataclass(kw_only=True)
class OperationBlindV1FeatureFlags:
    MODULE: ClassVar[str] = "OUTPUT.Operation.Blind.V1.FeatureFlags"
    RES: ClassVar[int] = 0

    lock_filter: int = field(
        default=0, metadata={"enum": OperationBlindV1LockFilterFlags}
    )
    lock_strategy: int = field(
        default=0, metadata={"enum": OperationBlindV1LockStrategyType}
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.RES, 3, pack=True)
        w.write(self.lock_filter, 2, pack=True)
        w.write(self.lock_strategy, 3, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RES, 3, pack=True)
        lock_filter = r.read(2, pack=True)
        lock_strategy = r.read(3, pack=True)
        return cls(lock_filter=lock_filter, lock_strategy=lock_strategy)


@dataclass(kw_only=True)
class OperationBlindV1:
    MODULE: ClassVar[str] = "OUTPUT.Operation.Blind.V1.Blind"
    ID: ClassVar[int] = 1
    VERSION: ClassVar[int] = 1

    channel_id: int = 0
    own_lock_tag_number: int = 0
    bcr_source_config: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )
    additional_tags_to_unlock: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    feature_flags: OperationBlindV1FeatureFlags | None = None

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel_id, 8)
        w.write(self.own_lock_tag_number, 8)
        w.write(isolated_size(self.bcr_source_config), 16)
        self.bcr_source_config.encode(w)
        self.additional_tags_to_unlock.encode(w)
        if self.feature_flags is not None:
            self.feature_flags.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel_id = r.read(8)
        own_lock_tag_number = r.read(8)
        bcr_config_length = r.read(16)
        with r.window(bcr_config_length):
            bcr_source_config = BlindConflictResolverSourceV1.decode(r)
        additional_tags_to_unlock = BlindConflictResolverTagsetV0.decode(r)
        feature_flags = (
            OperationBlindV1FeatureFlags.decode(r) if r.remaining() > 0 else None
        )
        return cls(
            channel_id=channel_id,
            own_lock_tag_number=own_lock_tag_number,
            bcr_source_config=bcr_source_config,
            additional_tags_to_unlock=additional_tags_to_unlock,
            feature_flags=feature_flags,
        )


@dataclass(kw_only=True)
class OperationKnxV0:
    MODULE: ClassVar[str] = "OUTPUT.Operation.KNX.V0.KNX"
    ID: ClassVar[int] = 2
    VERSION: ClassVar[int] = 0

    co_availability: int = field(
        default=0, metadata={"enum": OperationKnxV0CoAvailabilityFlags}
    )
    cos: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.co_availability, 8)
        check_count(len(self.cos), 1, 7)
        for item in self.cos:
            w.write(item, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        co_availability = r.read(8)
        cos = r.until_end(lambda: r.read(16))
        r.check_count(len(cos), 1, 7)
        return cls(co_availability=co_availability, cos=cos)


@dataclass(kw_only=True)
class OperationV0:
    MODULE: ClassVar[str] = "OUTPUT.Operation.V0.Operation"
    VERSION: ClassVar[int] = 0

    functionality_number: int = 0
    media: OperationMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.media.ID, 8)
        w.write(self.functionality_number, 32)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        media_identifier = r.read(8)
        functionality_number = r.read(32)
        media = decode_choice(r, media_identifier, _OPERATION_MEDIA)
        return cls(functionality_number=functionality_number, media=media)


@dataclass(kw_only=True)
class OperationV1:
    """Example of a choice: ``media`` is one of several modules, written as its ``ID``
    and its own fields; ``decode`` picks the module by that id (:func:`.decode_choice`)."""

    MODULE: ClassVar[str] = "OUTPUT.Operation.V1.Operation"
    VERSION: ClassVar[int] = 1

    functionality_number: int = 0
    media: OperationMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.media.ID, 8)
        w.write(self.functionality_number, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        media_identifier = r.read(8)
        functionality_number = r.read(8)
        media = decode_choice(r, media_identifier, _OPERATION_MEDIA)
        return cls(functionality_number=functionality_number, media=media)


@dataclass(kw_only=True)
class SceneBlindV0:
    MODULE: ClassVar[str] = "OUTPUT.Scene.Blind.V0.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    channel_id: int = 0
    own_lock_tag_number: int = 0
    bcr_source_config: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )
    additional_tags_to_unlock: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel_id, 8)
        w.write(self.own_lock_tag_number, 8)
        w.write(isolated_size(self.bcr_source_config), 8)
        self.bcr_source_config.encode(w)
        self.additional_tags_to_unlock.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel_id = r.read(8)
        own_lock_tag_number = r.read(8)
        bcr_config_length = r.read(8)
        with r.window(bcr_config_length):
            bcr_source_config = BlindConflictResolverSourceV1.decode(r)
        additional_tags_to_unlock = BlindConflictResolverTagsetV0.decode(r)
        return cls(
            channel_id=channel_id,
            own_lock_tag_number=own_lock_tag_number,
            bcr_source_config=bcr_source_config,
            additional_tags_to_unlock=additional_tags_to_unlock,
        )


@dataclass(kw_only=True)
class SceneV0SceneActivity:
    MODULE: ClassVar[str] = "OUTPUT.Scene.V0.SceneActivity"

    activity_array: list[bool] = field(default_factory=list[bool])

    def encode(self, w: BitWriter) -> None:
        check_count(len(self.activity_array), 64, 64)
        for item in self.activity_array:
            w.write(item, 1, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        activity_array = r.repeat(64, lambda: r.flag(pack=True))
        r.check_count(len(activity_array), 64, 64)
        return cls(activity_array=activity_array)


@dataclass(kw_only=True)
class SceneV0:
    MODULE: ClassVar[str] = "OUTPUT.Scene.V0.Scene"
    VERSION: ClassVar[int] = 0

    sensor_num: int = 0
    store_id: int = 0
    scene_activity: SceneV0SceneActivity = field(default_factory=SceneV0SceneActivity)
    media: SceneMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 8)
        w.write(self.store_id, 8)
        self.scene_activity.encode(w)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(8)
        store_id = r.read(8)
        scene_activity = SceneV0SceneActivity.decode(r)
        media_id = r.read(8)
        media = decode_choice(r, media_id, _SCENE_MEDIA)
        return cls(
            sensor_num=sensor_num,
            store_id=store_id,
            scene_activity=scene_activity,
            media=media,
        )


@dataclass(kw_only=True)
class StatisticsKnxV0BlindHours:
    MODULE: ClassVar[str] = "OUTPUT.Statistics.KNX.V0.BlindHours"

    co_number: int = 0
    trigger: int = 0
    retrigger: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.co_number, 16)
        w.write(self.trigger, 16)
        w.write(self.retrigger, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        co_number = r.read(16)
        trigger = r.read(16)
        retrigger = r.read(8)
        return cls(co_number=co_number, trigger=trigger, retrigger=retrigger)


@dataclass(kw_only=True)
class StatisticsKnxV0MotorCycles:
    MODULE: ClassVar[str] = "OUTPUT.Statistics.KNX.V0.MotorCycles"

    co_number: int = 0
    trigger: int = 0
    retrigger: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.co_number, 16)
        w.write(self.trigger, 16)
        w.write(self.retrigger, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        co_number = r.read(16)
        trigger = r.read(16)
        retrigger = r.read(8)
        return cls(co_number=co_number, trigger=trigger, retrigger=retrigger)


@dataclass(kw_only=True)
class StatisticsKnxV0MotorHours:
    MODULE: ClassVar[str] = "OUTPUT.Statistics.KNX.V0.MotorHours"

    co_number: int = 0
    trigger: int = 0
    retrigger: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.co_number, 16)
        w.write(self.trigger, 16)
        w.write(self.retrigger, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        co_number = r.read(16)
        trigger = r.read(16)
        retrigger = r.read(8)
        return cls(co_number=co_number, trigger=trigger, retrigger=retrigger)


@dataclass(kw_only=True)
class StatisticsKnxV0Overcurrent:
    MODULE: ClassVar[str] = "OUTPUT.Statistics.KNX.V0.Overcurrent"

    co_number: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.co_number, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        co_number = r.read(16)
        return cls(co_number=co_number)


@dataclass(kw_only=True)
class StatisticsKnxV0:
    MODULE: ClassVar[str] = "OUTPUT.Statistics.KNX.V0.KNX"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    motor_hours: StatisticsKnxV0MotorHours = field(
        default_factory=StatisticsKnxV0MotorHours
    )
    motor_cycles: StatisticsKnxV0MotorCycles = field(
        default_factory=StatisticsKnxV0MotorCycles
    )
    blind_hours: StatisticsKnxV0BlindHours = field(
        default_factory=StatisticsKnxV0BlindHours
    )
    overcurrent: StatisticsKnxV0Overcurrent = field(
        default_factory=StatisticsKnxV0Overcurrent
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        self.motor_hours.encode(w)
        self.motor_cycles.encode(w)
        self.blind_hours.encode(w)
        self.overcurrent.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        motor_hours = StatisticsKnxV0MotorHours.decode(r)
        motor_cycles = StatisticsKnxV0MotorCycles.decode(r)
        blind_hours = StatisticsKnxV0BlindHours.decode(r)
        overcurrent = StatisticsKnxV0Overcurrent.decode(r)
        return cls(
            motor_hours=motor_hours,
            motor_cycles=motor_cycles,
            blind_hours=blind_hours,
            overcurrent=overcurrent,
        )


@dataclass(kw_only=True)
class StatisticsV0:
    MODULE: ClassVar[str] = "OUTPUT.Statistics.V0.Statistics"
    VERSION: ClassVar[int] = 0

    channel: int = 0
    sensor_num: int = 0
    media: StatisticsMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel, 8)
        w.write(self.sensor_num, 8)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel = r.read(8)
        sensor_num = r.read(8)
        media_id = r.read(8)
        media = decode_choice(r, media_id, _STATISTICS_MEDIA)
        return cls(channel=channel, sensor_num=sensor_num, media=media)


@dataclass(kw_only=True)
class SwitchBlindCommandV0Cmd:
    MODULE: ClassVar[str] = "OUTPUT.Switch.Blind.Command.V0.Cmd"

    operator: int = field(
        default=0, metadata={"enum": SwitchBlindCommandV0OperatorType}
    )
    params: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        w.write(len(self.params), 4, pack=True)
        w.write(self.operator, 4, pack=True)
        check_count(len(self.params), 0, 2)
        for item in self.params:
            w.write(item, 8, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        param_count = r.read(4, pack=True)
        operator = r.read(4, pack=True)
        params = r.repeat(param_count, lambda: r.read(8, pack=True))
        r.check_count(len(params), 0, 2)
        return cls(operator=operator, params=params)


@dataclass(kw_only=True)
class SwitchBlindCommandV0:
    MODULE: ClassVar[str] = "OUTPUT.Switch.Blind.Command.V0.Command"

    cmd: SwitchBlindCommandV0Cmd = field(default_factory=SwitchBlindCommandV0Cmd)

    def encode(self, w: BitWriter) -> None:
        self.cmd.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        cmd = SwitchBlindCommandV0Cmd.decode(r)
        return cls(cmd=cmd)


@dataclass(kw_only=True)
class SwitchBlindLimitV0Command:
    MODULE: ClassVar[str] = "OUTPUT.Switch.Blind.Limit.V0.Command"

    operator: int = field(default=0, metadata={"enum": SwitchBlindLimitV0OperatorType})
    params: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        w.write(len(self.params), 4, pack=True)
        w.write(self.operator, 4, pack=True)
        check_count(len(self.params), 1, 4)
        for item in self.params:
            w.write(item, 8, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        param_count = r.read(4, pack=True)
        operator = r.read(4, pack=True)
        params = r.repeat(param_count, lambda: r.read(8, pack=True))
        r.check_count(len(params), 1, 4)
        return cls(operator=operator, params=params)


@dataclass(kw_only=True)
class SwitchBlindLimitV0:
    MODULE: ClassVar[str] = "OUTPUT.Switch.Blind.Limit.V0.Limit"

    command: SwitchBlindLimitV0Command = field(
        default_factory=SwitchBlindLimitV0Command
    )

    def encode(self, w: BitWriter) -> None:
        self.command.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        command = SwitchBlindLimitV0Command.decode(r)
        return cls(command=command)


@dataclass(kw_only=True)
class SwitchBlindLockV0Flags:
    MODULE: ClassVar[str] = "OUTPUT.Switch.Blind.Lock.V0.Flags"

    lock_on_on: int = field(default=0, metadata={"enum": SwitchBlindLockV0LockOnOnType})
    lock_on_off: int = field(
        default=0, metadata={"enum": SwitchBlindLockV0LockOnOffType}
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.lock_on_on, 4, pack=True)
        w.write(self.lock_on_off, 4, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        lock_on_on = r.read(4, pack=True)
        lock_on_off = r.read(4, pack=True)
        return cls(lock_on_on=lock_on_on, lock_on_off=lock_on_off)


@dataclass(kw_only=True)
class SwitchBlindLockV0:
    MODULE: ClassVar[str] = "OUTPUT.Switch.Blind.Lock.V0.Lock"

    flags: SwitchBlindLockV0Flags = field(default_factory=SwitchBlindLockV0Flags)
    own_tag: int = 0
    tags_to_clear_on_unlock: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )

    def encode(self, w: BitWriter) -> None:
        self.flags.encode(w)
        w.write(self.own_tag, 8)
        self.tags_to_clear_on_unlock.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        flags = SwitchBlindLockV0Flags.decode(r)
        own_tag = r.read(8)
        tags_to_clear_on_unlock = BlindConflictResolverTagsetV0.decode(r)
        return cls(
            flags=flags,
            own_tag=own_tag,
            tags_to_clear_on_unlock=tags_to_clear_on_unlock,
        )


@dataclass(kw_only=True)
class SwitchBlindV0:
    MODULE: ClassVar[str] = "OUTPUT.Switch.Blind.V0.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    cmd_switch_off: int = field(
        default=0, metadata={"enum": SwitchBlindV0CmdSwitchOffType}
    )
    angle_switch_off: int = 0
    height_switch_off: int = 0
    lock_switch_off: int = field(
        default=0, metadata={"enum": SwitchBlindV0LockSwitchOffType}
    )
    cmd_switch_on: int = field(
        default=0, metadata={"enum": SwitchBlindV0CmdSwitchOnType}
    )
    angle_switch_on: int = 0
    height_switch_on: int = 0
    lock_switch_on: int = field(
        default=0, metadata={"enum": SwitchBlindV0LockSwitchOnType}
    )
    channel_id: int = 0
    my_tag: int = 0
    bcr_source: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )
    tagset: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.cmd_switch_off, 8)
        w.write(self.angle_switch_off, 8)
        w.write(self.height_switch_off, 8)
        w.write(self.lock_switch_off, 8)
        w.write(self.cmd_switch_on, 8)
        w.write(self.angle_switch_on, 8)
        w.write(self.height_switch_on, 8)
        w.write(self.lock_switch_on, 8)
        w.write(self.channel_id, 8)
        w.write(self.my_tag, 8)
        w.write(isolated_size(self.bcr_source), 8)
        self.bcr_source.encode(w)
        self.tagset.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        cmd_switch_off = r.read(8)
        angle_switch_off = r.read(8)
        height_switch_off = r.read(8)
        lock_switch_off = r.read(8)
        cmd_switch_on = r.read(8)
        angle_switch_on = r.read(8)
        height_switch_on = r.read(8)
        lock_switch_on = r.read(8)
        channel_id = r.read(8)
        my_tag = r.read(8)
        length_of_bcr_source = r.read(8)
        with r.window(length_of_bcr_source):
            bcr_source = BlindConflictResolverSourceV1.decode(r)
        tagset = BlindConflictResolverTagsetV0.decode(r)
        return cls(
            cmd_switch_off=cmd_switch_off,
            angle_switch_off=angle_switch_off,
            height_switch_off=height_switch_off,
            lock_switch_off=lock_switch_off,
            cmd_switch_on=cmd_switch_on,
            angle_switch_on=angle_switch_on,
            height_switch_on=height_switch_on,
            lock_switch_on=lock_switch_on,
            channel_id=channel_id,
            my_tag=my_tag,
            bcr_source=bcr_source,
            tagset=tagset,
        )


@dataclass(kw_only=True)
class SwitchBlindV1:
    MODULE: ClassVar[str] = "OUTPUT.Switch.Blind.V1.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 1

    feature_flags: int = field(default=0, metadata={"enum": SwitchBlindV1FeatureFlags})
    channel: int = 0
    cmd_on_off: SwitchBlindCommandV0 | None = None
    cmd_on_on: SwitchBlindCommandV0 | None = None
    lock: SwitchBlindLockV0 | None = None
    limit: SwitchBlindLimitV0 | None = None
    bcr_source_data: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.feature_flags, 8)
        w.write(self.channel, 8)
        if self.cmd_on_off is not None:
            self.cmd_on_off.encode(w)
        if self.cmd_on_on is not None:
            self.cmd_on_on.encode(w)
        if self.lock is not None:
            self.lock.encode(w)
        if self.limit is not None:
            self.limit.encode(w)
        w.write(isolated_size(self.bcr_source_data), 8)
        self.bcr_source_data.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        feature_flags = r.read(8)
        channel = r.read(8)
        cmd_on_off = (
            SwitchBlindCommandV0.decode(r)
            if bool(feature_flags & SwitchBlindV1FeatureFlags.HAS_CMD_ON_OFF)
            else None
        )
        cmd_on_on = (
            SwitchBlindCommandV0.decode(r)
            if bool(feature_flags & SwitchBlindV1FeatureFlags.HAS_CMD_ON_ON)
            else None
        )
        lock = (
            SwitchBlindLockV0.decode(r)
            if bool(feature_flags & SwitchBlindV1FeatureFlags.HAS_LOCK)
            else None
        )
        limit = (
            SwitchBlindLimitV0.decode(r)
            if bool(feature_flags & SwitchBlindV1FeatureFlags.HAS_LIMIT)
            else None
        )
        bcr_source_length = r.read(8)
        with r.window(bcr_source_length):
            bcr_source_data = BlindConflictResolverSourceV1.decode(r)
        return cls(
            feature_flags=feature_flags,
            channel=channel,
            cmd_on_off=cmd_on_off,
            cmd_on_on=cmd_on_on,
            lock=lock,
            limit=limit,
            bcr_source_data=bcr_source_data,
        )


@dataclass(kw_only=True)
class SwitchKnxV0:
    MODULE: ClassVar[str] = "OUTPUT.Switch.KNX.V0.KNX"
    ID: ClassVar[int] = 1
    VERSION: ClassVar[int] = 0

    knx_service: int = 0
    co_number: int = 0
    flags: int = field(default=0, metadata={"enum": SwitchKnxV0Flags})
    retrigger: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.knx_service, 8)
        w.write(self.co_number, 16)
        w.write(self.flags, 8)
        w.write(self.retrigger, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        knx_service = r.read(8)
        co_number = r.read(16)
        flags = r.read(8)
        retrigger = r.read(32)
        return cls(
            knx_service=knx_service,
            co_number=co_number,
            flags=flags,
            retrigger=retrigger,
        )


@dataclass(kw_only=True)
class SwitchV0:
    MODULE: ClassVar[str] = "OUTPUT.Switch.V0.Switch"
    VERSION: ClassVar[int] = 0

    sensor_num: int = 0
    media: SwitchMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 32)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(32)
        media_identifier = r.read(8)
        media = decode_choice(r, media_identifier, _SWITCH_MEDIA)
        return cls(sensor_num=sensor_num, media=media)


@dataclass(kw_only=True)
class SwitchV1:
    MODULE: ClassVar[str] = "OUTPUT.Switch.V1.Switch"
    VERSION: ClassVar[int] = 1

    sensor_num: int = 0
    media: SwitchMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 8)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(8)
        media_identifier = r.read(8)
        media = decode_choice(r, media_identifier, _SWITCH_MEDIA)
        return cls(sensor_num=sensor_num, media=media)


@dataclass(kw_only=True)
class SwitchV2:
    MODULE: ClassVar[str] = "OUTPUT.Switch.V2.Switch"
    VERSION: ClassVar[int] = 2

    flags: int = field(default=0, metadata={"enum": SwitchV2Flags})
    connection_num: int = 0
    media: SwitchMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.flags, 8)
        w.write(self.connection_num, 8)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        flags = r.read(8)
        connection_num = r.read(8)
        media_identifier = r.read(8)
        media = decode_choice(r, media_identifier, _SWITCH_MEDIA)
        return cls(flags=flags, connection_num=connection_num, media=media)


@dataclass(kw_only=True)
class SystemEventBlindV0EventFlags:
    MODULE: ClassVar[str] = "OUTPUT.SystemEvent.Blind.V0.EventFlags"
    RESERVED: ClassVar[int] = 0

    lock_spec: int = field(default=0, metadata={"enum": SystemEventBlindV0LockSpecType})
    position: int = field(default=0, metadata={"enum": SystemEventBlindV0PositionType})

    def encode(self, w: BitWriter) -> None:
        w.write(self.lock_spec, 2, pack=True)
        w.write(self.RESERVED, 2, pack=True)
        w.write(self.position, 4, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        lock_spec = r.read(2, pack=True)
        r.expect(cls.RESERVED, 2, pack=True)
        position = r.read(4, pack=True)
        return cls(lock_spec=lock_spec, position=position)


@dataclass(kw_only=True)
class SystemEventBlindV0EventSpec:
    MODULE: ClassVar[str] = "OUTPUT.SystemEvent.Blind.V0.EventSpec"

    event_flags: SystemEventBlindV0EventFlags = field(
        default_factory=SystemEventBlindV0EventFlags
    )
    parameters: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        self.event_flags.encode(w)
        check_count(len(self.parameters), 0, 2)
        for item in self.parameters:
            w.write(item, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        event_flags = SystemEventBlindV0EventFlags.decode(r)
        parameters = r.repeat(
            _POSITION_PARAMETERS.get(event_flags.position, 0), lambda: r.read(8)
        )
        r.check_count(len(parameters), 0, 2)
        return cls(event_flags=event_flags, parameters=parameters)


@dataclass(kw_only=True)
class SystemEventBlindV0:
    MODULE: ClassVar[str] = "OUTPUT.SystemEvent.Blind.V0.Blind"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    flags: int = field(default=0, metadata={"enum": SystemEventBlindV0Flags})
    event_specs: list[SystemEventBlindV0EventSpec] = field(
        default_factory=list[SystemEventBlindV0EventSpec]
    )
    channel_id: int = 0
    my_tag: int = 0
    bcr_source: BlindConflictResolverSourceV1 = field(
        default_factory=BlindConflictResolverSourceV1
    )
    tagset: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.flags, 8)
        check_count(len(self.event_specs), 0, 4)
        for item in self.event_specs:
            item.encode(w)
        w.write(self.channel_id, 8)
        w.write(self.my_tag, 8)
        w.write(isolated_size(self.bcr_source), 8)
        self.bcr_source.encode(w)
        self.tagset.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        flags = r.read(8)
        event_specs = r.repeat(
            (flags & 0xF).bit_count(), lambda: SystemEventBlindV0EventSpec.decode(r)
        )
        r.check_count(len(event_specs), 0, 4)
        channel_id = r.read(8)
        my_tag = r.read(8)
        length_of_bcr_source = r.read(8)
        with r.window(length_of_bcr_source):
            bcr_source = BlindConflictResolverSourceV1.decode(r)
        tagset = BlindConflictResolverTagsetV0.decode(r)
        return cls(
            flags=flags,
            event_specs=event_specs,
            channel_id=channel_id,
            my_tag=my_tag,
            bcr_source=bcr_source,
            tagset=tagset,
        )


@dataclass(kw_only=True)
class SystemEventV0:
    MODULE: ClassVar[str] = "OUTPUT.SystemEvent.V0.SystemEvent"
    VERSION: ClassVar[int] = 0

    sensor_num: int = 0
    media: SystemEventMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 8)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(8)
        media_id = r.read(8)
        media = decode_choice(r, media_id, _SYSTEM_EVENT_MEDIA)
        return cls(sensor_num=sensor_num, media=media)


@dataclass(kw_only=True)
class SystemEventV1:
    MODULE: ClassVar[str] = "OUTPUT.SystemEvent.V1.SystemEvent"
    VERSION: ClassVar[int] = 1

    functionality_num: int = 0
    media: SystemEventMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.functionality_num, 8)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        functionality_num = r.read(8)
        media_id = r.read(8)
        media = decode_choice(r, media_id, _SYSTEM_EVENT_MEDIA)
        return cls(functionality_num=functionality_num, media=media)


@dataclass(kw_only=True)
class UniversalKnxEventsV0:
    """The strategy is written without its id, and each strategy writes one 4-bit value,
    so a read cannot tell them apart: it gives :class:`UniversalKnxEventsShortLongDoubleV0`
    with the same value and the same bytes."""

    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.Events.V0.Events"

    strategy: UniversalKnxEventsStrategy

    def encode(self, w: BitWriter) -> None:
        self.strategy.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        strategy = decode_any(
            r,
            (
                UniversalKnxEventsShortLongDoubleV0,
                UniversalKnxEventsShortLongV0,
                UniversalKnxEventsSlopeV0,
            ),
        )
        return cls(strategy=strategy)


@dataclass(kw_only=True)
class UniversalKnxBitV0Action:
    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.Bit.V0.Action"

    event: UniversalKnxEventsV0
    enum: int = field(default=0, metadata={"enum": UniversalKnxBitV0EnumType})

    def encode(self, w: BitWriter) -> None:
        self.event.encode(w)
        w.write(self.enum, 4, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        event = UniversalKnxEventsV0.decode(r)
        enum = r.read(4, pack=True)
        return cls(event=event, enum=enum)


@dataclass(kw_only=True)
class UniversalKnxBitV0:
    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.Bit.V0.Bit"
    ID: ClassVar[int] = 0

    actions: list[UniversalKnxBitV0Action] = field(
        default_factory=list[UniversalKnxBitV0Action]
    )

    def encode(self, w: BitWriter) -> None:
        w.write(len(self.actions), 8)
        check_count(len(self.actions), 1, 3)
        for item in self.actions:
            item.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        action_count = r.read(8)
        actions = r.repeat(action_count, lambda: UniversalKnxBitV0Action.decode(r))
        r.check_count(len(actions), 1, 3)
        return cls(actions=actions)


@dataclass(kw_only=True)
class UniversalKnxByteV0Action:
    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.Byte.V0.Action"
    RESERVED_BITS: ClassVar[int] = 0

    event: UniversalKnxEventsV0
    value: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.RESERVED_BITS, 4, pack=True)
        self.event.encode(w)
        w.write(self.value, 8, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RESERVED_BITS, 4, pack=True)
        event = UniversalKnxEventsV0.decode(r)
        value = r.read(8, pack=True)
        return cls(event=event, value=value)


@dataclass(kw_only=True)
class UniversalKnxByteV0:
    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.Byte.V0.Byte"
    ID: ClassVar[int] = 1

    actions: list[UniversalKnxByteV0Action] = field(
        default_factory=list[UniversalKnxByteV0Action]
    )

    def encode(self, w: BitWriter) -> None:
        w.write(len(self.actions), 8)
        check_count(len(self.actions), 1, 3)
        for item in self.actions:
            item.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        action_count = r.read(8)
        actions = r.repeat(action_count, lambda: UniversalKnxByteV0Action.decode(r))
        r.check_count(len(actions), 1, 3)
        return cls(actions=actions)


@dataclass(kw_only=True)
class UniversalKnxEventsShortLongDoubleV0:
    MODULE: ClassVar[str] = (
        "OUTPUT.Universal.KNX.Events.ShortLongDouble.V0.ShortLongDouble"
    )
    ID: ClassVar[int] = 3

    enum: int = field(
        default=0, metadata={"enum": UniversalKnxEventsShortLongDoubleV0EnumType}
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.enum, 4, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        enum = r.read(4, pack=True)
        return cls(enum=enum)


@dataclass(kw_only=True)
class UniversalKnxEventsShortLongV0:
    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.Events.ShortLong.V0.ShortLong"
    ID: ClassVar[int] = 1

    enum: int = field(
        default=0, metadata={"enum": UniversalKnxEventsShortLongV0EnumType}
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.enum, 4, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        enum = r.read(4, pack=True)
        return cls(enum=enum)


@dataclass(kw_only=True)
class UniversalKnxEventsSlopeV0:
    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.Events.Slope.V0.Slope"
    ID: ClassVar[int] = 0

    enum: int = field(default=0, metadata={"enum": UniversalKnxEventsSlopeV0EnumType})

    def encode(self, w: BitWriter) -> None:
        w.write(self.enum, 4, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        enum = r.read(4, pack=True)
        return cls(enum=enum)


@dataclass(kw_only=True)
class UniversalKnxV0:
    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.V0.KNX"
    VERSION: ClassVar[int] = 0

    destination_co: int = 0
    send_repeat: int = 0
    output_variant: UniversalKnxOutputVariant

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.destination_co, 16)
        w.write(self.send_repeat, 32)
        w.write(self.output_variant.ID, 8)
        self.output_variant.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        destination_co = r.read(16)
        send_repeat = r.read(32)
        output_variant_id = r.read(8)
        output_variant = decode_choice(
            r, output_variant_id, _UNIVERSAL_KNX_OUTPUT_VARIANT
        )
        return cls(
            destination_co=destination_co,
            send_repeat=send_repeat,
            output_variant=output_variant,
        )


@dataclass(kw_only=True)
class UniversalKnxV1:
    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.V1.KNX"
    VERSION: ClassVar[int] = 1
    RESERVED: ClassVar[int] = 0

    destination_co: int = 0
    send_repeat: int = 0
    suppress_initialization: bool = False
    output_variant: UniversalKnxOutputVariant

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8, pack=True)
        w.write(self.destination_co, 16, pack=True)
        w.write(self.send_repeat, 32, pack=True)
        w.write(self.RESERVED, 4, pack=True)
        w.write(self.suppress_initialization, 1, pack=True)
        w.write(self.output_variant.ID, 3, pack=True)
        self.output_variant.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8, pack=True)
        destination_co = r.read(16, pack=True)
        send_repeat = r.read(32, pack=True)
        r.expect(cls.RESERVED, 4, pack=True)
        suppress_initialization = r.flag(pack=True)
        output_variant_id = r.read(3, pack=True)
        output_variant = decode_choice(
            r, output_variant_id, _UNIVERSAL_KNX_OUTPUT_VARIANT
        )
        return cls(
            destination_co=destination_co,
            send_repeat=send_repeat,
            suppress_initialization=suppress_initialization,
            output_variant=output_variant,
        )


@dataclass(kw_only=True)
class UniversalKnxWordV0Action:
    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.Word.V0.Action"
    RESERVED_BITS: ClassVar[int] = 0

    event: UniversalKnxEventsV0
    value: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.RESERVED_BITS, 4, pack=True)
        self.event.encode(w)
        w.write(self.value, 16, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RESERVED_BITS, 4, pack=True)
        event = UniversalKnxEventsV0.decode(r)
        value = r.read(16, pack=True)
        return cls(event=event, value=value)


@dataclass(kw_only=True)
class UniversalKnxWordV0:
    MODULE: ClassVar[str] = "OUTPUT.Universal.KNX.Word.V0.Word"
    ID: ClassVar[int] = 2

    actions: list[UniversalKnxWordV0Action] = field(
        default_factory=list[UniversalKnxWordV0Action]
    )

    def encode(self, w: BitWriter) -> None:
        w.write(len(self.actions), 8)
        check_count(len(self.actions), 1, 3)
        for item in self.actions:
            item.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        action_count = r.read(8)
        actions = r.repeat(action_count, lambda: UniversalKnxWordV0Action.decode(r))
        r.check_count(len(actions), 1, 3)
        return cls(actions=actions)


@dataclass(kw_only=True)
class UniversalV0:
    MODULE: ClassVar[str] = "OUTPUT.Universal.V0.Universal"
    VERSION: ClassVar[int] = 0

    sensor_number: int = 0
    knx_output: UniversalKnxV1 | UniversalKnxV0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_number, 8)
        self.knx_output.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_number = r.read(8)
        knx_output = decode_any(r, (UniversalKnxV1, UniversalKnxV0))
        return cls(sensor_number=sensor_number, knx_output=knx_output)


_BINARY_MULTIPLEXER_MEDIA = (BinaryMultiplexerLedV0,)
_CHANNEL_STATUS_MEDIA = (
    ChannelStatusGltknxV0,
    ChannelStatusHmiV1,
    ChannelStatusKnxV1,
    ChannelStatusKnxV2,
    ChannelStatusLedV1,
)
_CHANNEL_STATUS_MEDIA_WITH_RGB = (
    ChannelStatusGltknxV0,
    ChannelStatusHmiV1,
    ChannelStatusKnxV1,
    ChannelStatusKnxV2,
    ChannelStatusLedV1,
    ChannelStatusRgbknxV0,
)
_GLT_MEDIA = (GltBlindV0,)
_GRIESSER_OBJECT_CORRECTION_MEDIA = (GriesserObjectCorrectionBlindV0,)
_GRIESSER_OBJECT_LIMIT_MEDIA = (
    GriesserObjectLimitBlindV0,
    GriesserObjectLimitBlindV1,
)
_GRIESSER_OBJECT_LOCK_MEDIA = (GriesserObjectLockBlindV1,)
_GRIESSER_OBJECT_MOVE_COMMAND_MEDIA = (GriesserObjectMoveCommandBlindV1,)
_OPERATING_MODE_MEDIA = (OperatingModeBlindV0,)
_OPERATION_MEDIA = (
    OperationBlindV1,
    OperationKnxV0,
)
_SCENE_MEDIA = (SceneBlindV0,)
_STATISTICS_MEDIA = (StatisticsKnxV0,)
_SWITCH_MEDIA = (
    SwitchBlindV0,
    SwitchBlindV1,
    SwitchKnxV0,
)
_SYSTEM_EVENT_MEDIA = (SystemEventBlindV0,)
_UNIVERSAL_KNX_EVENTS_STRATEGY = (
    UniversalKnxEventsShortLongDoubleV0,
    UniversalKnxEventsShortLongV0,
    UniversalKnxEventsSlopeV0,
)
_UNIVERSAL_KNX_OUTPUT_VARIANT = (
    UniversalKnxBitV0,
    UniversalKnxByteV0,
    UniversalKnxWordV0,
)
