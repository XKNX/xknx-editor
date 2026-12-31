"""Firmware modules of the configuration blob's sensor package (2).

One dataclass per module version: ``encode`` writes its bit layout (:mod:`.bitstream`),
``decode`` reads it back."""

from dataclasses import dataclass, field
from enum import IntEnum, IntFlag
from typing import ClassVar, Self

from .bitstream import (
    BitReader,
    BitWriter,
    check_count,
    decode_choice,
    isolated_size,
)
from .service import (
    BbspsPinStrategyShortLongDoubleV0,
    BbspsPinStrategyShortLongV0,
    BbspsPinStrategySlopeV0,
    ButtonBoardV0,
)

type AnalogIntegerMedia = AnalogIntegerKnxV0


type GltMedia = GltKnxV0


type GriesserObjectMedia = GriesserObjectKnxV0


type OperationMedia = (
    OperationButtonBoardV0
    | OperationGriesserObjectV0
    | OperationGriesserObjectV1
    | OperationHmiV0
    | OperationKnxV0
    | OperationRadioV0
    | OperationSOpV0
)


type SceneMedia = SceneKnxV0


type StatisticsMedia = StatisticsKnxV0


type SwitchMedia = SwitchButtonBoardV0 | SwitchKnxV0 | SwitchKnxV1 | SwitchLogicGateV0


type SystemEventMedia = SystemEventPhyV0


type UniversalButtonboardButtonStrategy = (
    BbspsPinStrategyShortLongDoubleV0
    | BbspsPinStrategyShortLongV0
    | BbspsPinStrategySlopeV0
)


type UniversalMedia = UniversalButtonboardV0


class AnalogIntegerKnxV0CoType(IntEnum):
    UINT2 = 0
    UINT8 = 2
    UINT16 = 4


class AnalogIntegerKnxV0InitializationModeType(IntEnum):
    NONE = 0
    FIXED = 2
    READ = 3


class OperationButtonBoardV0OperationPhilosophyType(IntEnum):
    LOCAL = 0
    GROUP = 1
    HMI = 2
    LOCAL_NO_LOCK_DEPRECATED = 3
    KNX = 4


class OperationGriesserObjectV1CommandFlags(IntFlag):
    LOCAL = 1
    CENTRAL = 2


class OperationGriesserObjectV1LockClearFlags(IntFlag):
    LOCAL = 1
    CENTRAL = 2


class OperationGriesserObjectV1LockSetFlags(IntFlag):
    LOCAL = 1
    CENTRAL = 2


class OperationV0OperationPhilosophyType(IntEnum):
    GRIESSER = 0
    KNX = 1


class SwitchButtonBoardV0KeyType(IntEnum):
    UP = 0
    DOWN = 1
    GLARE_PROTECT = 2
    SELECT = 3


class SwitchKnxV0ControlRegisterFlags(IntFlag):
    INITIAL_VALUE_SOURCE = 1
    ENABLE_BUS_READ = 2
    ENABLE_MONITORING = 4


class SwitchKnxV0ValidityInitType(IntEnum):
    VALID = 1
    NOT_VALID = 0


class SwitchKnxV1ValidityInitType(IntEnum):
    NOT_VALID = 0
    VALID = 1
    OBSOLETE = 2


class SwitchLogicGateV0GateType(IntEnum):
    OR = 0


class UniversalButtonboardV0KeyType(IntEnum):
    UP = 0
    DOWN = 1
    GLARE_PROTECT = 2
    SELECT = 3


@dataclass(kw_only=True)
class AnalogIntegerKnxV0Flags:
    MODULE: ClassVar[str] = "SENSOR.AnalogInteger.KNX.V0.Flags"
    RESERVED: ClassVar[int] = 0

    initialization_mode: int = field(
        default=0, metadata={"enum": AnalogIntegerKnxV0InitializationModeType}
    )
    initial_value: int = 0
    zero_means_auto_select: bool = False
    enable_maximum_value: bool = False

    def encode(self, w: BitWriter) -> None:
        w.write(self.initialization_mode, 2, pack=True)
        w.write(self.initial_value, 2, pack=True)
        w.write(self.zero_means_auto_select, 1, pack=True)
        w.write(self.enable_maximum_value, 1, pack=True)
        w.write(self.RESERVED, 2, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        initialization_mode = r.read(2, pack=True)
        initial_value = r.read(2, pack=True)
        zero_means_auto_select = r.flag(pack=True)
        enable_maximum_value = r.flag(pack=True)
        r.expect(cls.RESERVED, 2, pack=True)
        return cls(
            initialization_mode=initialization_mode,
            initial_value=initial_value,
            zero_means_auto_select=zero_means_auto_select,
            enable_maximum_value=enable_maximum_value,
        )


@dataclass(kw_only=True)
class AnalogIntegerKnxV0MaximumValueContainer:
    MODULE: ClassVar[str] = "SENSOR.AnalogInteger.KNX.V0.MaximumValueContainer"

    maximum_value: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.maximum_value, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        maximum_value = r.read(8)
        return cls(maximum_value=maximum_value)


@dataclass(kw_only=True)
class AnalogIntegerKnxV0ReadTimeoutContainer:
    MODULE: ClassVar[str] = "SENSOR.AnalogInteger.KNX.V0.ReadTimeoutContainer"

    read_timeout: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.read_timeout, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        read_timeout = r.read(8)
        return cls(read_timeout=read_timeout)


@dataclass(kw_only=True)
class AnalogIntegerKnxV0:
    MODULE: ClassVar[str] = "SENSOR.AnalogInteger.KNX.V0.KNX"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    co_type: int = field(default=0, metadata={"enum": AnalogIntegerKnxV0CoType})
    co_num: int = 0
    flags: AnalogIntegerKnxV0Flags = field(default_factory=AnalogIntegerKnxV0Flags)
    read_timeout_container: AnalogIntegerKnxV0ReadTimeoutContainer | None = None
    maximum_value_container: AnalogIntegerKnxV0MaximumValueContainer | None = None

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.co_type, 8)
        w.write(self.co_num, 16)
        self.flags.encode(w)
        if self.read_timeout_container is not None:
            self.read_timeout_container.encode(w)
        if self.maximum_value_container is not None:
            self.maximum_value_container.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        co_type = r.read(8)
        co_num = r.read(16)
        flags = AnalogIntegerKnxV0Flags.decode(r)
        read_timeout_container = (
            AnalogIntegerKnxV0ReadTimeoutContainer.decode(r)
            if flags.initialization_mode
            == AnalogIntegerKnxV0InitializationModeType.READ
            else None
        )
        maximum_value_container = (
            AnalogIntegerKnxV0MaximumValueContainer.decode(r)
            if flags.enable_maximum_value
            else None
        )
        return cls(
            co_type=co_type,
            co_num=co_num,
            flags=flags,
            read_timeout_container=read_timeout_container,
            maximum_value_container=maximum_value_container,
        )


@dataclass(kw_only=True)
class AnalogIntegerV0:
    MODULE: ClassVar[str] = "SENSOR.AnalogInteger.V0.AnalogInteger"
    VERSION: ClassVar[int] = 0

    media: AnalogIntegerMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        media_identifier = r.read(8)
        media = decode_choice(r, media_identifier, _ANALOG_INTEGER_MEDIA)
        return cls(media=media)


@dataclass(kw_only=True)
class GltKnxV0:
    MODULE: ClassVar[str] = "SENSOR.GLT.KNX.V0.KNX"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    knxs: int = 0
    co: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.knxs, 8)
        w.write(self.co, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        knxs = r.read(8)
        co = r.read(16)
        return cls(knxs=knxs, co=co)


@dataclass(kw_only=True)
class GltV0:
    MODULE: ClassVar[str] = "SENSOR.GLT.V0.GLT"
    VERSION: ClassVar[int] = 0

    media: GltMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.media.ID, 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        media_identifier = r.read(8)
        media = decode_choice(r, media_identifier, _GLT_MEDIA)
        return cls(media=media)


@dataclass(kw_only=True)
class GriesserObjectKnxV0:
    MODULE: ClassVar[str] = "SENSOR.GriesserObject.KNX.V0.KNX"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    knxs: int = 0
    co: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 16)
        w.write(self.knxs, 32)
        w.write(self.co, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 16)
        knxs = r.read(32)
        co = r.read(16)
        return cls(knxs=knxs, co=co)


@dataclass(kw_only=True)
class GriesserObjectV0:
    MODULE: ClassVar[str] = "SENSOR.GriesserObject.V0.GriesserObject"
    VERSION: ClassVar[int] = 0

    sector_address: int = 0
    media: GriesserObjectMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 16)
        w.write(self.media.ID, 8)
        w.write(isolated_size(self.media), 16)
        w.write(self.sector_address, 16)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 16)
        media_identifier = r.read(8)
        media_size = r.read(16)
        sector_address = r.read(16)
        with r.window(media_size):
            media = decode_choice(r, media_identifier, _GRIESSER_OBJECT_MEDIA)
        return cls(sector_address=sector_address, media=media)


@dataclass(kw_only=True)
class OperationButtonBoardV0:
    MODULE: ClassVar[str] = "SENSOR.Operation.ButtonBoard.V0.ButtonBoard"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    operation_philosophy: int = field(
        default=0, metadata={"enum": OperationButtonBoardV0OperationPhilosophyType}
    )
    buttonboard_config: ButtonBoardV0 = field(default_factory=ButtonBoardV0)

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.operation_philosophy, 8)
        w.write(isolated_size(self.buttonboard_config), 16)
        self.buttonboard_config.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        operation_philosophy = r.read(8)
        buttonboard_config_length = r.read(16)
        with r.window(buttonboard_config_length):
            buttonboard_config = ButtonBoardV0.decode(r)
        return cls(
            operation_philosophy=operation_philosophy,
            buttonboard_config=buttonboard_config,
        )


@dataclass(kw_only=True)
class OperationGriesserObjectV0:
    MODULE: ClassVar[str] = "SENSOR.Operation.GriesserObject.V0.GriesserObject"
    ID: ClassVar[int] = 1
    VERSION: ClassVar[int] = 0

    grobj_instance: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.grobj_instance, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        grobj_instance = r.read(32)
        return cls(grobj_instance=grobj_instance)


@dataclass(kw_only=True)
class OperationGriesserObjectV1Flags:
    MODULE: ClassVar[str] = "SENSOR.Operation.GriesserObject.V1.Flags"
    RESERVED: ClassVar[int] = 0

    command: int = field(
        default=0, metadata={"enum": OperationGriesserObjectV1CommandFlags}
    )
    lock_set: int = field(
        default=0, metadata={"enum": OperationGriesserObjectV1LockSetFlags}
    )
    lock_clear: int = field(
        default=0, metadata={"enum": OperationGriesserObjectV1LockClearFlags}
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.RESERVED, 2, pack=True)
        w.write(self.command, 2, pack=True)
        w.write(self.lock_set, 2, pack=True)
        w.write(self.lock_clear, 2, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RESERVED, 2, pack=True)
        command = r.read(2, pack=True)
        lock_set = r.read(2, pack=True)
        lock_clear = r.read(2, pack=True)
        return cls(command=command, lock_set=lock_set, lock_clear=lock_clear)


@dataclass(kw_only=True)
class OperationGriesserObjectV1:
    MODULE: ClassVar[str] = "SENSOR.Operation.GriesserObject.V1.GriesserObject"
    ID: ClassVar[int] = 1
    VERSION: ClassVar[int] = 1

    grobj_instance: int = 0
    flags: OperationGriesserObjectV1Flags = field(
        default_factory=OperationGriesserObjectV1Flags
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.grobj_instance, 8)
        self.flags.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        grobj_instance = r.read(8)
        flags = OperationGriesserObjectV1Flags.decode(r)
        return cls(grobj_instance=grobj_instance, flags=flags)


@dataclass(kw_only=True)
class OperationHmiV0:
    MODULE: ClassVar[str] = "SENSOR.Operation.HMI.V0.HMI"
    ID: ClassVar[int] = 3
    VERSION: ClassVar[int] = 0

    channel_nr: int = 0
    func_nr: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channel_nr, 8)
        w.write(self.func_nr, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channel_nr = r.read(8)
        func_nr = r.read(8)
        return cls(channel_nr=channel_nr, func_nr=func_nr)


@dataclass(kw_only=True)
class OperationKnxV0CoBitmask:
    MODULE: ClassVar[str] = "SENSOR.Operation.KNX.V0.CoBitmask"
    RESERVED: ClassVar[int] = 0

    position: bool = False
    angle: bool = False
    height: bool = False
    step_stop: bool = False
    up_glare_protect: bool = False
    up_down: bool = False

    def encode(self, w: BitWriter) -> None:
        w.write(self.RESERVED, 2, pack=True)
        w.write(self.position, 1, pack=True)
        w.write(self.angle, 1, pack=True)
        w.write(self.height, 1, pack=True)
        w.write(self.step_stop, 1, pack=True)
        w.write(self.up_glare_protect, 1, pack=True)
        w.write(self.up_down, 1, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RESERVED, 2, pack=True)
        position = r.flag(pack=True)
        angle = r.flag(pack=True)
        height = r.flag(pack=True)
        step_stop = r.flag(pack=True)
        up_glare_protect = r.flag(pack=True)
        up_down = r.flag(pack=True)
        return cls(
            position=position,
            angle=angle,
            height=height,
            step_stop=step_stop,
            up_glare_protect=up_glare_protect,
            up_down=up_down,
        )


@dataclass(kw_only=True)
class OperationKnxV0:
    MODULE: ClassVar[str] = "SENSOR.Operation.KNX.V0.KNX"
    ID: ClassVar[int] = 2
    VERSION: ClassVar[int] = 0

    knxs: int = 0
    co_bitmask: OperationKnxV0CoBitmask = field(default_factory=OperationKnxV0CoBitmask)
    cos: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.knxs, 32)
        self.co_bitmask.encode(w)
        check_count(len(self.cos), 1, 6)
        for item in self.cos:
            w.write(item, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        knxs = r.read(32)
        co_bitmask = OperationKnxV0CoBitmask.decode(r)
        cos = r.until_end(lambda: r.read(16))
        r.check_count(len(cos), 1, 6)
        return cls(knxs=knxs, co_bitmask=co_bitmask, cos=cos)


@dataclass(kw_only=True)
class OperationRadioV0Group:
    MODULE: ClassVar[str] = "SENSOR.Operation.Radio.V0.Group"
    RESERVED: ClassVar[int] = 0

    switch_up_and_down: bool = False

    def encode(self, w: BitWriter) -> None:
        w.write(self.RESERVED, 7, pack=True)
        w.write(self.switch_up_and_down, 1, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RESERVED, 7, pack=True)
        switch_up_and_down = r.flag(pack=True)
        return cls(switch_up_and_down=switch_up_and_down)


@dataclass(kw_only=True)
class OperationRadioV0:
    MODULE: ClassVar[str] = "SENSOR.Operation.Radio.V0.Radio"
    ID: ClassVar[int] = 4
    VERSION: ClassVar[int] = 0

    radio_channel: int = 0
    group: OperationRadioV0Group | None = None

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.radio_channel, 8)
        if self.group is not None:
            self.group.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        radio_channel = r.read(8)
        group = OperationRadioV0Group.decode(r) if r.remaining() > 0 else None
        return cls(radio_channel=radio_channel, group=group)


@dataclass(kw_only=True)
class OperationSOpV0:
    MODULE: ClassVar[str] = "SENSOR.Operation.SOp.V0.SOp"
    ID: ClassVar[int] = 5
    VERSION: ClassVar[int] = 0

    sensor_array: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(len(self.sensor_array), 8)
        check_count(len(self.sensor_array), 1, 10)
        for item in self.sensor_array:
            w.write(item, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        count = r.read(8)
        sensor_array = r.repeat(count, lambda: r.read(8))
        r.check_count(len(sensor_array), 1, 10)
        return cls(sensor_array=sensor_array)


@dataclass(kw_only=True)
class OperationV0:
    MODULE: ClassVar[str] = "SENSOR.Operation.V0.Operation"
    VERSION: ClassVar[int] = 0

    media: OperationMedia
    operation_philosophy: int = field(
        default=0, metadata={"enum": OperationV0OperationPhilosophyType}
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.media.ID, 8)
        w.write(isolated_size(self.media), 16)
        self.media.encode(w)
        w.write(self.operation_philosophy, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        media_identifier = r.read(8)
        media_size = r.read(16)
        with r.window(media_size):
            media = decode_choice(r, media_identifier, _OPERATION_MEDIA)
        operation_philosophy = r.read(8)
        return cls(media=media, operation_philosophy=operation_philosophy)


@dataclass(kw_only=True)
class SceneKnxV0:
    MODULE: ClassVar[str] = "SENSOR.Scene.KNX.V0.KNX"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    co_num: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.co_num, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        co_num = r.read(16)
        return cls(co_num=co_num)


@dataclass(kw_only=True)
class SceneV0:
    MODULE: ClassVar[str] = "SENSOR.Scene.V0.Scene"
    VERSION: ClassVar[int] = 0

    media: SceneMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 4, pack=True)
        w.write(self.media.ID, 4, pack=True)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 4, pack=True)
        media_id = r.read(4, pack=True)
        media = decode_choice(r, media_id, _SCENE_MEDIA)
        return cls(media=media)


@dataclass(kw_only=True)
class StatisticsKnxV0:
    MODULE: ClassVar[str] = "SENSOR.Statistics.KNX.V0.KNX"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    motor_reset_co_num: int = 0
    blind_reset_co_num: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.motor_reset_co_num, 16)
        w.write(self.blind_reset_co_num, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        motor_reset_co_num = r.read(16)
        blind_reset_co_num = r.read(16)
        return cls(
            motor_reset_co_num=motor_reset_co_num, blind_reset_co_num=blind_reset_co_num
        )


@dataclass(kw_only=True)
class StatisticsV0:
    MODULE: ClassVar[str] = "SENSOR.Statistics.V0.Statistics"
    VERSION: ClassVar[int] = 0

    media: StatisticsMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 4, pack=True)
        w.write(self.media.ID, 4, pack=True)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 4, pack=True)
        media_id = r.read(4, pack=True)
        media = decode_choice(r, media_id, _STATISTICS_MEDIA)
        return cls(media=media)


@dataclass(kw_only=True)
class SwitchButtonBoardV0:
    MODULE: ClassVar[str] = "SENSOR.Switch.ButtonBoard.V0.ButtonBoard"
    ID: ClassVar[int] = 1
    VERSION: ClassVar[int] = 0

    debounce_timeout: int = 0
    service_instance: int = 0
    key: int = field(default=0, metadata={"enum": SwitchButtonBoardV0KeyType})

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.debounce_timeout, 16)
        w.write(self.service_instance, 8)
        w.write(self.key, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        debounce_timeout = r.read(16)
        service_instance = r.read(8)
        key = r.read(8)
        return cls(
            debounce_timeout=debounce_timeout,
            service_instance=service_instance,
            key=key,
        )


@dataclass(kw_only=True)
class SwitchKnxV0:
    MODULE: ClassVar[str] = "SENSOR.Switch.KNX.V0.KNX"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    control_register: int = field(
        default=0, metadata={"enum": SwitchKnxV0ControlRegisterFlags}
    )
    sensor_value_init: int = 0
    validity_init: int = field(
        default=0, metadata={"enum": SwitchKnxV0ValidityInitType}
    )
    monitoring_state_init: int = 0
    knxs: int = 0
    co_num: int = 0
    co_timeout: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.control_register, 8)
        w.write(self.sensor_value_init, 8)
        w.write(self.validity_init, 8)
        w.write(self.monitoring_state_init, 8)
        w.write(self.knxs, 32)
        w.write(self.co_num, 16)
        w.write(self.co_timeout, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        control_register = r.read(8)
        sensor_value_init = r.read(8)
        validity_init = r.read(8)
        monitoring_state_init = r.read(8)
        knxs = r.read(32)
        co_num = r.read(16)
        co_timeout = r.read(32)
        return cls(
            control_register=control_register,
            sensor_value_init=sensor_value_init,
            validity_init=validity_init,
            monitoring_state_init=monitoring_state_init,
            knxs=knxs,
            co_num=co_num,
            co_timeout=co_timeout,
        )


@dataclass(kw_only=True)
class SwitchKnxV1CoTimeoutContainer:
    MODULE: ClassVar[str] = "SENSOR.Switch.KNX.V1.CoTimeoutContainer"

    co_timeout: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.co_timeout, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        co_timeout = r.read(16)
        return cls(co_timeout=co_timeout)


@dataclass(kw_only=True)
class SwitchKnxV1Initialization:
    MODULE: ClassVar[str] = "SENSOR.Switch.KNX.V1.Initialization"

    disable_retrigger_on_on: bool = False
    disable_retrigger_on_off: bool = False
    disable_retrigger: bool = False
    validity_init: int = field(
        default=0, metadata={"enum": SwitchKnxV1ValidityInitType}
    )
    sensor_value_init: bool = False
    enable_bus_read: bool = False
    enable_monitoring: bool = False

    def encode(self, w: BitWriter) -> None:
        w.write(self.disable_retrigger_on_on, 1, pack=True)
        w.write(self.disable_retrigger_on_off, 1, pack=True)
        w.write(self.disable_retrigger, 1, pack=True)
        w.write(self.validity_init, 2, pack=True)
        w.write(self.sensor_value_init, 1, pack=True)
        w.write(self.enable_bus_read, 1, pack=True)
        w.write(self.enable_monitoring, 1, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        disable_retrigger_on_on = r.flag(pack=True)
        disable_retrigger_on_off = r.flag(pack=True)
        disable_retrigger = r.flag(pack=True)
        validity_init = r.read(2, pack=True)
        sensor_value_init = r.flag(pack=True)
        enable_bus_read = r.flag(pack=True)
        enable_monitoring = r.flag(pack=True)
        return cls(
            disable_retrigger_on_on=disable_retrigger_on_on,
            disable_retrigger_on_off=disable_retrigger_on_off,
            disable_retrigger=disable_retrigger,
            validity_init=validity_init,
            sensor_value_init=sensor_value_init,
            enable_bus_read=enable_bus_read,
            enable_monitoring=enable_monitoring,
        )


@dataclass(kw_only=True)
class SwitchKnxV1ReadTimeoutContainer:
    MODULE: ClassVar[str] = "SENSOR.Switch.KNX.V1.ReadTimeoutContainer"

    read_timeout: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.read_timeout, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        read_timeout = r.read(8)
        return cls(read_timeout=read_timeout)


@dataclass(kw_only=True)
class SwitchKnxV1:
    MODULE: ClassVar[str] = "SENSOR.Switch.KNX.V1.KNX"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 1

    initialization: SwitchKnxV1Initialization = field(
        default_factory=SwitchKnxV1Initialization
    )
    knxs: int = 0
    co_num: int = 0
    co_timeout_container: SwitchKnxV1CoTimeoutContainer | None = None
    read_timeout_container: SwitchKnxV1ReadTimeoutContainer | None = None

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        self.initialization.encode(w)
        w.write(self.knxs, 8)
        w.write(self.co_num, 16)
        if self.co_timeout_container is not None:
            self.co_timeout_container.encode(w)
        if self.read_timeout_container is not None:
            self.read_timeout_container.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        initialization = SwitchKnxV1Initialization.decode(r)
        knxs = r.read(8)
        co_num = r.read(16)
        co_timeout_container = (
            SwitchKnxV1CoTimeoutContainer.decode(r)
            if initialization.enable_monitoring
            else None
        )
        read_timeout_container = (
            SwitchKnxV1ReadTimeoutContainer.decode(r)
            if initialization.enable_bus_read
            else None
        )
        return cls(
            initialization=initialization,
            knxs=knxs,
            co_num=co_num,
            co_timeout_container=co_timeout_container,
            read_timeout_container=read_timeout_container,
        )


@dataclass(kw_only=True)
class SwitchLogicGateV0:
    MODULE: ClassVar[str] = "SENSOR.Switch.LogicGate.V0.LogicGate"
    ID: ClassVar[int] = 2
    VERSION: ClassVar[int] = 0

    gate_type: int = field(default=0, metadata={"enum": SwitchLogicGateV0GateType})
    input_array: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.gate_type, 8)
        w.write(len(self.input_array), 8)
        check_count(len(self.input_array), 1, 4)
        for item in self.input_array:
            w.write(item, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        gate_type = r.read(8)
        number_of_inputs = r.read(8)
        input_array = r.repeat(number_of_inputs, lambda: r.read(8))
        r.check_count(len(input_array), 1, 4)
        return cls(gate_type=gate_type, input_array=input_array)


@dataclass(kw_only=True)
class SwitchV0:
    MODULE: ClassVar[str] = "SENSOR.Switch.V0.Switch"
    VERSION: ClassVar[int] = 0

    media: SwitchMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.media.ID, 8)
        w.write(isolated_size(self.media), 8)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        medium_identifier = r.read(8)
        media_length = r.read(8)
        with r.window(media_length):
            media = decode_choice(r, medium_identifier, _SWITCH_MEDIA)
        return cls(media=media)


@dataclass(kw_only=True)
class SystemEventPhyV0:
    MODULE: ClassVar[str] = "SENSOR.SystemEvent.Phy.V0.Phy"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        return cls()


@dataclass(kw_only=True)
class SystemEventV0:
    MODULE: ClassVar[str] = "SENSOR.SystemEvent.V0.SystemEvent"
    VERSION: ClassVar[int] = 0

    media: SystemEventMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 4, pack=True)
        w.write(self.media.ID, 4, pack=True)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 4, pack=True)
        media_id = r.read(4, pack=True)
        media = decode_choice(r, media_id, _SYSTEM_EVENT_MEDIA)
        return cls(media=media)


@dataclass(kw_only=True)
class UniversalButtonboardV0:
    MODULE: ClassVar[str] = "SENSOR.Universal.Buttonboard.V0.Buttonboard"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    bbsps_service: int = 0
    key: int = field(default=0, metadata={"enum": UniversalButtonboardV0KeyType})
    button_strategy: UniversalButtonboardButtonStrategy

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 4, pack=True)
        w.write(self.button_strategy.ID, 4, pack=True)
        w.write(self.bbsps_service, 8, pack=True)
        w.write(self.key, 8, pack=True)
        self.button_strategy.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 4, pack=True)
        buttonstrategy_id = r.read(4, pack=True)
        bbsps_service = r.read(8, pack=True)
        key = r.read(8, pack=True)
        button_strategy = decode_choice(
            r, buttonstrategy_id, _UNIVERSAL_BUTTONBOARD_BUTTON_STRATEGY
        )
        return cls(
            bbsps_service=bbsps_service, key=key, button_strategy=button_strategy
        )


@dataclass(kw_only=True)
class UniversalV0:
    MODULE: ClassVar[str] = "SENSOR.Universal.V0.Universal"
    VERSION: ClassVar[int] = 0

    media: UniversalMedia

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 4, pack=True)
        w.write(self.media.ID, 4, pack=True)
        self.media.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 4, pack=True)
        media_id = r.read(4, pack=True)
        media = decode_choice(r, media_id, _UNIVERSAL_MEDIA)
        return cls(media=media)


_ANALOG_INTEGER_MEDIA = (AnalogIntegerKnxV0,)
_GLT_MEDIA = (GltKnxV0,)
_GRIESSER_OBJECT_MEDIA = (GriesserObjectKnxV0,)
_OPERATION_MEDIA = (
    OperationButtonBoardV0,
    OperationGriesserObjectV0,
    OperationGriesserObjectV1,
    OperationHmiV0,
    OperationKnxV0,
    OperationRadioV0,
    OperationSOpV0,
)
_SCENE_MEDIA = (SceneKnxV0,)
_STATISTICS_MEDIA = (StatisticsKnxV0,)
_SWITCH_MEDIA = (
    SwitchButtonBoardV0,
    SwitchKnxV0,
    SwitchKnxV1,
    SwitchLogicGateV0,
)
_SYSTEM_EVENT_MEDIA = (SystemEventPhyV0,)
_UNIVERSAL_BUTTONBOARD_BUTTON_STRATEGY = (
    BbspsPinStrategyShortLongDoubleV0,
    BbspsPinStrategyShortLongV0,
    BbspsPinStrategySlopeV0,
)
_UNIVERSAL_MEDIA = (UniversalButtonboardV0,)
