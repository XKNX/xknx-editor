"""Firmware modules of the configuration blob's functionality package (5).

One dataclass per module version: ``encode`` writes its bit layout (:mod:`.bitstream`),
``decode`` reads it back."""

from dataclasses import dataclass, field
from enum import IntEnum, IntFlag
from typing import ClassVar, Self

from .bitstream import BitReader, BitWriter, check_count


class HmiV0ChannelsAvailableFlags(IntFlag):
    CHANNEL8_ACTIVE = 0x8000
    CHANNEL7_ACTIVE = 0x4000
    CHANNEL6_ACTIVE = 0x2000
    CHANNEL5_ACTIVE = 0x1000
    CHANNEL4_ACTIVE = 0x800
    CHANNEL3_ACTIVE = 0x400
    CHANNEL2_ACTIVE = 0x200
    CHANNEL1_ACTIVE = 0x100
    CHANNEL16_ACTIVE = 0x80
    CHANNEL15_ACTIVE = 0x40
    CHANNEL14_ACTIVE = 0x20
    CHANNEL13_ACTIVE = 0x10
    CHANNEL12_ACTIVE = 8
    CHANNEL11_ACTIVE = 4
    CHANNEL10_ACTIVE = 2
    CHANNEL9_ACTIVE = 1


class HmiV0HardwareVariantType(IntEnum):
    JAX3 = 3
    JAX6 = 6
    JAX9 = 9


class ModeV0OperationModeType(IntEnum):
    SINGLE_BIT = 0
    SINGLE_BIT_MULTI = 1
    ANALOGUE = 2


class SwitchV0ModeType(IntEnum):
    S_SWIN_NOCHANGETIMEOUT = 0
    S_GROBJ_BUSSUPERVISION = 1


@dataclass(kw_only=True)
class HmiV0:
    MODULE: ClassVar[str] = "FUNCTIONALITY.HMI.V0.HMI"
    VERSION: ClassVar[int] = 0

    channels_available: int = field(
        default=0, metadata={"enum": HmiV0ChannelsAvailableFlags}
    )
    bb_sensor: int = 0
    knxs_sensor: int = 0
    operation_timeout: int = 0
    display_timeout: int = 0
    reset_timeout: int = 0
    hardware_variant: int = field(
        default=0, metadata={"enum": HmiV0HardwareVariantType}
    )
    knx_service_num: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.channels_available, 16)
        w.write(self.bb_sensor, 16)
        w.write(self.knxs_sensor, 16)
        w.write(self.operation_timeout, 32)
        w.write(self.display_timeout, 32)
        w.write(self.reset_timeout, 32)
        w.write(self.hardware_variant, 8)
        w.write(self.knx_service_num, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        channels_available = r.read(16)
        bb_sensor = r.read(16)
        knxs_sensor = r.read(16)
        operation_timeout = r.read(32)
        display_timeout = r.read(32)
        reset_timeout = r.read(32)
        hardware_variant = r.read(8)
        knx_service_num = r.read(32)
        return cls(
            channels_available=channels_available,
            bb_sensor=bb_sensor,
            knxs_sensor=knxs_sensor,
            operation_timeout=operation_timeout,
            display_timeout=display_timeout,
            reset_timeout=reset_timeout,
            hardware_variant=hardware_variant,
            knx_service_num=knx_service_num,
        )


@dataclass(kw_only=True)
class ModeV0:
    MODULE: ClassVar[str] = "FUNCTIONALITY.Mode.V0.Mode"
    VERSION: ClassVar[int] = 0

    operation_mode: int = field(default=0, metadata={"enum": ModeV0OperationModeType})
    sensor_array: list[int] = field(default_factory=list[int])
    error_mode_number: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8, pack=True)
        w.write(self.operation_mode, 4, pack=True)
        w.write(len(self.sensor_array), 4, pack=True)
        check_count(len(self.sensor_array), 1, 4)
        for item in self.sensor_array:
            w.write(item, 8, pack=True)
        w.write(self.error_mode_number, 8, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8, pack=True)
        operation_mode = r.read(4, pack=True)
        number_of_inputs = r.read(4, pack=True)
        sensor_array = r.repeat(number_of_inputs, lambda: r.read(8, pack=True))
        r.check_count(len(sensor_array), 1, 4)
        error_mode_number = r.read(8, pack=True)
        return cls(
            operation_mode=operation_mode,
            sensor_array=sensor_array,
            error_mode_number=error_mode_number,
        )


@dataclass(kw_only=True)
class OperationV0:
    MODULE: ClassVar[str] = "FUNCTIONALITY.Operation.V0.Operation"
    VERSION: ClassVar[int] = 0

    sensor_num: int = 0
    timeout: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 32)
        w.write(self.timeout, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(32)
        timeout = r.read(32)
        return cls(sensor_num=sensor_num, timeout=timeout)


@dataclass(kw_only=True)
class OperationV1:
    MODULE: ClassVar[str] = "FUNCTIONALITY.Operation.V1.Operation"
    VERSION: ClassVar[int] = 1

    sensor_num: int = 0
    timeout: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 8)
        w.write(self.timeout, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(8)
        timeout = r.read(32)
        return cls(sensor_num=sensor_num, timeout=timeout)


@dataclass(kw_only=True)
class SwitchV0FeatureFlags:
    MODULE: ClassVar[str] = "FUNCTIONALITY.Switch.V0.FeatureFlags"
    RESERVED: ClassVar[int] = 0

    mode: int = field(default=0, metadata={"enum": SwitchV0ModeType})

    def encode(self, w: BitWriter) -> None:
        w.write(self.mode, 1, pack=True)
        w.write(self.RESERVED, 7, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        mode = r.read(1, pack=True)
        r.expect(cls.RESERVED, 7, pack=True)
        return cls(mode=mode)


@dataclass(kw_only=True)
class SwitchV0:
    MODULE: ClassVar[str] = "FUNCTIONALITY.Switch.V0.Switch"
    VERSION: ClassVar[int] = 0

    sensor_num: int = 0
    timeout: int = 0
    feature_flags: SwitchV0FeatureFlags = field(default_factory=SwitchV0FeatureFlags)

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 8)
        w.write(self.timeout, 32)
        self.feature_flags.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(8)
        timeout = r.read(32)
        feature_flags = SwitchV0FeatureFlags.decode(r)
        return cls(sensor_num=sensor_num, timeout=timeout, feature_flags=feature_flags)


@dataclass(kw_only=True)
class SystemEventV0:
    MODULE: ClassVar[str] = "FUNCTIONALITY.SystemEvent.V0.SystemEvent"
    VERSION: ClassVar[int] = 0

    sensor_num: int = 0
    timeout: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.sensor_num, 8)
        w.write(self.timeout, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sensor_num = r.read(8)
        timeout = r.read(32)
        return cls(sensor_num=sensor_num, timeout=timeout)
