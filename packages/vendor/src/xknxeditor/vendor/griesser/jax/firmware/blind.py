"""Firmware modules of the configuration blob's blind package (4): blind model, conflict resolver and motor control.

One dataclass per module version: ``encode`` writes its bit layout (:mod:`.bitstream`),
``decode`` reads it back."""

from dataclasses import dataclass, field
from enum import IntEnum, IntFlag
from typing import ClassVar, Self

from .bitstream import (
    BitReader,
    BitWriter,
    check_count,
    decode_any,
    decode_choice,
    isolated_size,
)

type BlindModelMotor = (
    BlindModelMotorEcmV0 | BlindModelMotorStandardV0 | BlindModelMotorStandardV1
)


type BlindModelShutterShutterSpecialization = (
    BlindModelShutterMurksV1
    | BlindModelShutterRolllamelleV1
    | BlindModelShutterStandardV1
)


class BlindConflictResolverSourceV1AdditionalFlags(IntFlag):
    IGNORE_STOP_WHILE_LOCKED = 1
    IGNORE_STEP_WHILE_LOCKED = 2


class BlindConflictResolverSourceV1Flags(IntFlag):
    REPEAT_POS_WHILE_UNLOCKED = 1
    REPEAT_POS_WHILE_LOCKED = 2
    EXECUTE_LOCK_WHILE_LOCKED = 4
    SLICE_POS_BY_LIMIT = 8
    REPEAT_LOCK_WHILE_UNLOCKED = 0x10
    REPEAT_LOCK_WHILE_LOCKED = 0x20
    ENABLE_REPEAT_LOCK_CONFIG = 0x40


class BlindConflictResolverV0LimitCalcModeType(IntEnum):
    SLICE_FASTENED = 0
    HIGHEST_PRIO = 1


class BlindConflictResolverV1LimitCalcModeType(IntEnum):
    SLICE_FASTENED = 0
    HIGHEST_PRIO = 1


class BlindModelMotorStandardV0Flags(IntFlag):
    HAS_DOWN1 = 2
    POWER_DETECTION = 1


class BlindModelMotorStandardV1Flags(IntFlag):
    REF_DOWN1_VALID = 0x20
    REF_DOWN1_KNOWN = 0x10
    REF_UP_VALID = 8
    REF_UP_KNOWN = 4
    HAS_DOWN1 = 2
    POWER_DETECTION = 1


class BlindModelPositionV0ReferenceType(IntEnum):
    CURRENT = 0
    UP = 1
    DOWN1 = 2
    DOWN2 = 3


class BlindModelPositionV0Type(IntEnum):
    STOP = 0
    STEP = 1
    DEFAULT = 2


class MotorControlV0Down1RelaisType(IntEnum):
    UP = 0
    DOWN1 = 1
    DOWN2 = 2
    NOT_AVAILABLE = 3


class MotorControlV0Down2RelaisType(IntEnum):
    UP = 0
    DOWN1 = 1
    DOWN2 = 2
    NOT_AVAILABLE = 3


class MotorControlV0Flags(IntFlag):
    RELAY_REVERSE_TIME_FOR_SAME_RELAIS = 0x10
    POWER_DETECTION = 1


class MotorControlV0UpRelaisType(IntEnum):
    UP = 0
    DOWN1 = 1
    DOWN2 = 2
    NOT_AVAILABLE = 3


@dataclass(kw_only=True)
class BlindConflictResolverTagsetV0Tags:
    """Example of a list without a count: it runs to the end of its window. One bit per
    tag, padded with ``False`` to whole bytes by the configuration."""

    MODULE: ClassVar[str] = "BLIND.BlindConflictResolver.Tagset.V0.Tags"

    tag_list: list[bool] = field(default_factory=list[bool])

    def encode(self, w: BitWriter) -> None:
        check_count(len(self.tag_list), 0, 64)
        for item in self.tag_list:
            w.write(item, 1, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        tag_list = r.until_end(lambda: r.flag(pack=True))
        r.check_count(len(tag_list), 0, 64)
        return cls(tag_list=tag_list)


@dataclass(kw_only=True)
class BlindConflictResolverTagsetV0:
    """Example of a module written behind its size: the size counts the bytes the module
    writes on its own (:func:`.isolated_size`); ``decode`` reads it inside a
    :meth:`.BitReader.window` of that size."""

    MODULE: ClassVar[str] = "BLIND.BlindConflictResolver.Tagset.V0.Tagset"

    tags: BlindConflictResolverTagsetV0Tags = field(
        default_factory=BlindConflictResolverTagsetV0Tags
    )

    def encode(self, w: BitWriter) -> None:
        w.write(isolated_size(self.tags), 8)
        self.tags.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        size_of_tagset = r.read(8)
        with r.window(size_of_tagset):
            tags = BlindConflictResolverTagsetV0Tags.decode(r)
        return cls(tags=tags)


@dataclass(kw_only=True)
class BlindConflictResolverSourceV1:
    MODULE: ClassVar[str] = "BLIND.BlindConflictResolver.Source.V1.Source"
    VERSION: ClassVar[int] = 1

    flags: int = field(
        default=BlindConflictResolverSourceV1Flags.ENABLE_REPEAT_LOCK_CONFIG,
        metadata={"enum": BlindConflictResolverSourceV1Flags},
    )
    assigned_tags: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )
    priority: int = 0
    column: int = 0
    additional_flags: int = field(
        default=0, metadata={"enum": BlindConflictResolverSourceV1AdditionalFlags}
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(
            self.flags | BlindConflictResolverSourceV1Flags.ENABLE_REPEAT_LOCK_CONFIG, 8
        )
        self.assigned_tags.encode(w)
        w.write(self.priority, 8)
        w.write(self.column, 8)
        w.write(self.additional_flags, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        flags = r.read(8)
        assigned_tags = BlindConflictResolverTagsetV0.decode(r)
        priority = r.read(8)
        column = r.read(8)
        additional_flags = r.read(8)
        return cls(
            flags=flags,
            assigned_tags=assigned_tags,
            priority=priority,
            column=column,
            additional_flags=additional_flags,
        )


@dataclass(kw_only=True)
class BlindConflictResolverV0:
    MODULE: ClassVar[str] = "BLIND.BlindConflictResolver.V0.BlindConflictResolver"
    VERSION: ClassVar[int] = 0
    OLD_RESET_ADD_COUNT: ClassVar[int] = 0
    OLD_RESET_REMOVE_COUNT: ClassVar[int] = 0
    OLD_LOCK_RESET_REMOVE_COUNT: ClassVar[int] = 0

    tag_count: int = 0
    limit_calc_mode: int = field(
        default=0, metadata={"enum": BlindConflictResolverV0LimitCalcModeType}
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 16)
        w.write(self.OLD_RESET_ADD_COUNT, 8)
        w.write(self.OLD_RESET_REMOVE_COUNT, 8)
        w.write(self.tag_count, 8)
        w.write(self.limit_calc_mode, 8)
        w.write(self.OLD_LOCK_RESET_REMOVE_COUNT, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 16)
        r.expect(cls.OLD_RESET_ADD_COUNT, 8)
        r.expect(cls.OLD_RESET_REMOVE_COUNT, 8)
        tag_count = r.read(8)
        limit_calc_mode = r.read(8)
        r.expect(cls.OLD_LOCK_RESET_REMOVE_COUNT, 8)
        return cls(tag_count=tag_count, limit_calc_mode=limit_calc_mode)


@dataclass(kw_only=True)
class BlindConflictResolverV1LockResetRemove:
    MODULE: ClassVar[str] = "BLIND.BlindConflictResolver.V1.LockResetRemove"

    trigger_tag: int = 0
    tags_to_clear: BlindConflictResolverTagsetV0 = field(
        default_factory=BlindConflictResolverTagsetV0
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.trigger_tag, 8)
        self.tags_to_clear.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        trigger_tag = r.read(8)
        tags_to_clear = BlindConflictResolverTagsetV0.decode(r)
        return cls(trigger_tag=trigger_tag, tags_to_clear=tags_to_clear)


@dataclass(kw_only=True)
class BlindConflictResolverV1ResetAdd:
    MODULE: ClassVar[str] = "BLIND.BlindConflictResolver.V1.ResetAdd"

    trigger_tag: int = 0
    reset_tag: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.trigger_tag, 8)
        w.write(self.reset_tag, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        trigger_tag = r.read(8)
        reset_tag = r.read(8)
        return cls(trigger_tag=trigger_tag, reset_tag=reset_tag)


@dataclass(kw_only=True)
class BlindConflictResolverV1ResetRemove:
    MODULE: ClassVar[str] = "BLIND.BlindConflictResolver.V1.ResetRemove"

    trigger_tag: int = 0
    reset_tag: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.trigger_tag, 8)
        w.write(self.reset_tag, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        trigger_tag = r.read(8)
        reset_tag = r.read(8)
        return cls(trigger_tag=trigger_tag, reset_tag=reset_tag)


@dataclass(kw_only=True)
class BlindConflictResolverV1:
    MODULE: ClassVar[str] = "BLIND.BlindConflictResolver.V1.BlindConflictResolver"
    VERSION: ClassVar[int] = 1

    tag_count: int = 0
    reset_add: list[BlindConflictResolverV1ResetAdd] = field(
        default_factory=list[BlindConflictResolverV1ResetAdd]
    )
    reset_remove: list[BlindConflictResolverV1ResetRemove] = field(
        default_factory=list[BlindConflictResolverV1ResetRemove]
    )
    limit_calc_mode: int = field(
        default=0, metadata={"enum": BlindConflictResolverV1LimitCalcModeType}
    )
    lock_reset_remove: list[BlindConflictResolverV1LockResetRemove] = field(
        default_factory=list[BlindConflictResolverV1LockResetRemove]
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(len(self.reset_add), 8)
        w.write(len(self.reset_remove), 8)
        w.write(self.tag_count, 8)
        check_count(len(self.reset_add), 0, 100)
        for item in self.reset_add:
            item.encode(w)
        check_count(len(self.reset_remove), 0, 100)
        for item in self.reset_remove:
            item.encode(w)
        w.write(self.limit_calc_mode, 8)
        w.write(len(self.lock_reset_remove), 8)
        check_count(len(self.lock_reset_remove), 0, 100)
        for item in self.lock_reset_remove:
            item.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        reset_add_count = r.read(8)
        reset_remove_count = r.read(8)
        tag_count = r.read(8)
        reset_add = r.repeat(
            reset_add_count, lambda: BlindConflictResolverV1ResetAdd.decode(r)
        )
        r.check_count(len(reset_add), 0, 100)
        reset_remove = r.repeat(
            reset_remove_count, lambda: BlindConflictResolverV1ResetRemove.decode(r)
        )
        r.check_count(len(reset_remove), 0, 100)
        limit_calc_mode = r.read(8)
        lock_reset_remove_count = r.read(8)
        lock_reset_remove = r.repeat(
            lock_reset_remove_count,
            lambda: BlindConflictResolverV1LockResetRemove.decode(r),
        )
        r.check_count(len(lock_reset_remove), 0, 100)
        return cls(
            tag_count=tag_count,
            reset_add=reset_add,
            reset_remove=reset_remove,
            limit_calc_mode=limit_calc_mode,
            lock_reset_remove=lock_reset_remove,
        )


@dataclass(kw_only=True)
class BlindModelMotorEcmV0EcmSub:
    MODULE: ClassVar[str] = "BLIND.BlindModel.Motor.ECM.V0.EcmSub"

    omega_trailingp: int = 0
    omega_slowrange: int = 0
    omega_close: int = 0
    phi_trailingp: int = 0
    phi_slowrangearea: int = 0
    phi_closearea: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.omega_trailingp, 8)
        w.write(self.omega_slowrange, 8)
        w.write(self.omega_close, 8)
        w.write(self.phi_trailingp, 24)
        w.write(self.phi_slowrangearea, 24)
        w.write(self.phi_closearea, 24)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        omega_trailingp = r.read(8)
        omega_slowrange = r.read(8)
        omega_close = r.read(8)
        phi_trailingp = r.read(24)
        phi_slowrangearea = r.read(24)
        phi_closearea = r.read(24)
        return cls(
            omega_trailingp=omega_trailingp,
            omega_slowrange=omega_slowrange,
            omega_close=omega_close,
            phi_trailingp=phi_trailingp,
            phi_slowrangearea=phi_slowrangearea,
            phi_closearea=phi_closearea,
        )


@dataclass(kw_only=True)
class BlindModelMotorStandardV0:
    MODULE: ClassVar[str] = "BLIND.BlindModel.Motor.Standard.V0.Standard"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 0

    speed: int = 0
    delay_start: int = 0
    delay_stop_up: int = 0
    delay_stop_down: int = 0
    ref_up: int = 0
    ref_down1: int = 0
    near_end_sw: int = 0
    flags: int = field(default=0, metadata={"enum": BlindModelMotorStandardV0Flags})
    loading: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.speed, 8)
        w.write(self.delay_start, 16)
        w.write(self.delay_stop_up, 16)
        w.write(self.delay_stop_down, 16)
        w.write(self.ref_up, 24)
        w.write(self.ref_down1, 24)
        w.write(self.near_end_sw, 24)
        w.write(self.flags, 8)
        w.write(self.loading, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        speed = r.read(8)
        delay_start = r.read(16)
        delay_stop_up = r.read(16)
        delay_stop_down = r.read(16)
        ref_up = r.read(24)
        ref_down1 = r.read(24)
        near_end_sw = r.read(24)
        flags = r.read(8)
        loading = r.read(16)
        return cls(
            speed=speed,
            delay_start=delay_start,
            delay_stop_up=delay_stop_up,
            delay_stop_down=delay_stop_down,
            ref_up=ref_up,
            ref_down1=ref_down1,
            near_end_sw=near_end_sw,
            flags=flags,
            loading=loading,
        )


@dataclass(kw_only=True)
class BlindModelMotorStandardV1:
    MODULE: ClassVar[str] = "BLIND.BlindModel.Motor.Standard.V1.Standard"
    ID: ClassVar[int] = 0
    VERSION: ClassVar[int] = 1

    speed_up: int = 0
    speed_down: int = 0
    delay_start: int = 0
    delay_stop_up: int = 0
    delay_stop_down: int = 0
    ref_up: int = 0
    ref_down1: int = 0
    near_end_sw: int = 0
    flags: int = field(default=0, metadata={"enum": BlindModelMotorStandardV1Flags})
    loading: int = 0
    invalidate_down2_reference_for_virtual_down1: int = 3
    movetime_limit_tol: int = 50
    heatup_duration: int = 240
    cooldown_duration: int = 2400
    thermal_protection_threshold: int = 0
    diagnostic_reverse_movement_duration: int = 30

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.speed_up, 8)
        w.write(self.speed_down, 8)
        w.write(self.delay_start, 16)
        w.write(self.delay_stop_up, 16)
        w.write(self.delay_stop_down, 16)
        w.write(self.ref_up, 24)
        w.write(self.ref_down1, 24)
        w.write(self.near_end_sw, 24)
        w.write(self.flags, 8)
        w.write(self.loading, 16)
        w.write(self.invalidate_down2_reference_for_virtual_down1, 8)
        w.write(self.movetime_limit_tol, 8)
        w.write(self.heatup_duration, 16)
        w.write(self.cooldown_duration, 16)
        w.write(self.thermal_protection_threshold, 16)
        w.write(self.diagnostic_reverse_movement_duration, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        speed_up = r.read(8)
        speed_down = r.read(8)
        delay_start = r.read(16)
        delay_stop_up = r.read(16)
        delay_stop_down = r.read(16)
        ref_up = r.read(24)
        ref_down1 = r.read(24)
        near_end_sw = r.read(24)
        flags = r.read(8)
        loading = r.read(16)
        invalidate_down2_reference_for_virtual_down1 = r.read(8)
        movetime_limit_tol = r.read(8)
        heatup_duration = r.read(16)
        cooldown_duration = r.read(16)
        thermal_protection_threshold = r.read(16)
        diagnostic_reverse_movement_duration = r.read(16)
        return cls(
            speed_up=speed_up,
            speed_down=speed_down,
            delay_start=delay_start,
            delay_stop_up=delay_stop_up,
            delay_stop_down=delay_stop_down,
            ref_up=ref_up,
            ref_down1=ref_down1,
            near_end_sw=near_end_sw,
            flags=flags,
            loading=loading,
            invalidate_down2_reference_for_virtual_down1=invalidate_down2_reference_for_virtual_down1,
            movetime_limit_tol=movetime_limit_tol,
            heatup_duration=heatup_duration,
            cooldown_duration=cooldown_duration,
            thermal_protection_threshold=thermal_protection_threshold,
            diagnostic_reverse_movement_duration=diagnostic_reverse_movement_duration,
        )


@dataclass(kw_only=True)
class BlindModelMotorEcmV0:
    MODULE: ClassVar[str] = "BLIND.BlindModel.Motor.ECM.V0.ECM"
    ID: ClassVar[int] = 1
    VERSION: ClassVar[int] = 0

    ecm_sub: BlindModelMotorEcmV0EcmSub = field(
        default_factory=BlindModelMotorEcmV0EcmSub
    )
    standard_motor: BlindModelMotorStandardV1 | BlindModelMotorStandardV0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(isolated_size(self.ecm_sub), 8)
        self.ecm_sub.encode(w)
        w.write(isolated_size(self.standard_motor), 8)
        self.standard_motor.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        config_len = r.read(8)
        with r.window(config_len):
            ecm_sub = BlindModelMotorEcmV0EcmSub.decode(r)
        size_of_standard_motor = r.read(8)
        with r.window(size_of_standard_motor):
            standard_motor = decode_any(
                r, (BlindModelMotorStandardV1, BlindModelMotorStandardV0)
            )
        return cls(ecm_sub=ecm_sub, standard_motor=standard_motor)


@dataclass(kw_only=True)
class BlindModelPositionV0:
    """Height and angle (quarter degrees) are signed, like the angles of the shutters."""

    MODULE: ClassVar[str] = "BLIND.BlindModel.Position.V0.Position"

    height: int = 0
    alpha: int = 0
    reference: int = field(
        default=0, metadata={"enum": BlindModelPositionV0ReferenceType}
    )
    height_validity: bool = False
    angle_validity: bool = False
    type: int = field(
        default=BlindModelPositionV0Type.DEFAULT,
        metadata={"enum": BlindModelPositionV0Type},
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.height, 16, pack=True)
        w.write(self.alpha, 10, pack=True)
        w.write(self.reference, 2, pack=True)
        w.write(self.height_validity, 1, pack=True)
        w.write(self.angle_validity, 1, pack=True)
        w.write(self.type, 2, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        height = r.signed(16, pack=True)
        alpha = r.signed(10, pack=True)
        reference = r.read(2, pack=True)
        height_validity = r.flag(pack=True)
        angle_validity = r.flag(pack=True)
        type = r.read(2, pack=True)
        return cls(
            height=height,
            alpha=alpha,
            reference=reference,
            height_validity=height_validity,
            angle_validity=angle_validity,
            type=type,
        )


@dataclass(kw_only=True)
class BlindModelShutterMurksV1:
    MODULE: ClassVar[str] = "BLIND.BlindModel.Shutter.Murks.V1.Murks"
    ID: ClassVar[int] = 1

    c_axis: int = 0
    a_open: int = 0
    a_work: int = 0
    a_close: int = 0
    a_to_phi: int = 0
    p1: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p2: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p3: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p4: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    phi_step: int = 0
    a_tol: int = 0
    phi_close_start_down: int = 0
    phi_close_start_up: int = 0
    phi_close_stop: int = 0
    phi_open_start: int = 0
    height_tolerance: int = 0
    angle_tolerance: int = 0
    correction_factor: int = 100
    glare_protect: int = 2
    phi_murks_margin: int = 30

    def encode(self, w: BitWriter) -> None:
        w.write(self.c_axis, 16)
        w.write(self.a_open, 16)
        w.write(self.a_work, 16)
        w.write(self.a_close, 16)
        w.write(self.a_to_phi, 16)
        self.p1.encode(w)
        self.p2.encode(w)
        self.p3.encode(w)
        self.p4.encode(w)
        w.write(self.phi_step, 16)
        w.write(self.a_tol, 16)
        w.write(self.phi_close_start_down, 16)
        w.write(self.phi_close_start_up, 16)
        w.write(self.phi_close_stop, 16)
        w.write(self.phi_open_start, 16)
        w.write(self.height_tolerance, 8)
        w.write(self.angle_tolerance, 8)
        w.write(self.correction_factor, 8)
        w.write(self.glare_protect, 8)
        w.write(self.phi_murks_margin, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        c_axis = r.read(16)
        a_open = r.signed(16)
        a_work = r.signed(16)
        a_close = r.signed(16)
        a_to_phi = r.signed(16)
        p1 = BlindModelPositionV0.decode(r)
        p2 = BlindModelPositionV0.decode(r)
        p3 = BlindModelPositionV0.decode(r)
        p4 = BlindModelPositionV0.decode(r)
        phi_step = r.read(16)
        a_tol = r.signed(16)
        phi_close_start_down = r.read(16)
        phi_close_start_up = r.read(16)
        phi_close_stop = r.read(16)
        phi_open_start = r.read(16)
        height_tolerance = r.read(8)
        angle_tolerance = r.read(8)
        correction_factor = r.read(8)
        glare_protect = r.read(8)
        phi_murks_margin = r.read(16)
        return cls(
            c_axis=c_axis,
            a_open=a_open,
            a_work=a_work,
            a_close=a_close,
            a_to_phi=a_to_phi,
            p1=p1,
            p2=p2,
            p3=p3,
            p4=p4,
            phi_step=phi_step,
            a_tol=a_tol,
            phi_close_start_down=phi_close_start_down,
            phi_close_start_up=phi_close_start_up,
            phi_close_stop=phi_close_stop,
            phi_open_start=phi_open_start,
            height_tolerance=height_tolerance,
            angle_tolerance=angle_tolerance,
            correction_factor=correction_factor,
            glare_protect=glare_protect,
            phi_murks_margin=phi_murks_margin,
        )


@dataclass(kw_only=True)
class BlindModelShutterRolllamelleV1:
    MODULE: ClassVar[str] = "BLIND.BlindModel.Shutter.Rolllamelle.V1.Rolllamelle"
    ID: ClassVar[int] = 2

    c_axis: int = 0
    a_close: int = 0
    a_open: int = 0
    a_to_phi: int = 0
    p1: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p2: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p3: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p4: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    phi_step: int = 0
    height_tolerance: int = 0
    angle_tolerance: int = 0
    correction_factor: int = 100
    glare_protect: int = 2

    def encode(self, w: BitWriter) -> None:
        w.write(self.c_axis, 16)
        w.write(self.a_close, 16)
        w.write(self.a_open, 16)
        w.write(self.a_to_phi, 16)
        self.p1.encode(w)
        self.p2.encode(w)
        self.p3.encode(w)
        self.p4.encode(w)
        w.write(self.phi_step, 16)
        w.write(self.height_tolerance, 8)
        w.write(self.angle_tolerance, 8)
        w.write(self.correction_factor, 8)
        w.write(self.glare_protect, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        c_axis = r.read(16)
        a_close = r.signed(16)
        a_open = r.signed(16)
        a_to_phi = r.signed(16)
        p1 = BlindModelPositionV0.decode(r)
        p2 = BlindModelPositionV0.decode(r)
        p3 = BlindModelPositionV0.decode(r)
        p4 = BlindModelPositionV0.decode(r)
        phi_step = r.read(16)
        height_tolerance = r.read(8)
        angle_tolerance = r.read(8)
        correction_factor = r.read(8)
        glare_protect = r.read(8)
        return cls(
            c_axis=c_axis,
            a_close=a_close,
            a_open=a_open,
            a_to_phi=a_to_phi,
            p1=p1,
            p2=p2,
            p3=p3,
            p4=p4,
            phi_step=phi_step,
            height_tolerance=height_tolerance,
            angle_tolerance=angle_tolerance,
            correction_factor=correction_factor,
            glare_protect=glare_protect,
        )


@dataclass(kw_only=True)
class BlindModelShutterStandardV0:
    MODULE: ClassVar[str] = "BLIND.BlindModel.Shutter.Standard.V0.Standard"
    VERSION: ClassVar[int] = 0

    d_layer: int = 0
    c_axis: int = 0
    a_lift: int = 0
    a_work: int = 0
    a_close: int = 0
    a_to_phi: int = 0
    p1: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p2: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p3: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p4: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    phi_step: int = 0
    phi_margin: int = 0
    a_tol: int = 0
    height_tolerance: int = 0
    angle_tolerance: int = 0
    has_down1: int = 0
    correction_factor: int = 100
    glare_protect: int = 2

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.d_layer, 8)
        w.write(self.c_axis, 16)
        w.write(self.a_lift, 16)
        w.write(self.a_work, 16)
        w.write(self.a_close, 16)
        w.write(self.a_to_phi, 16)
        self.p1.encode(w)
        self.p2.encode(w)
        self.p3.encode(w)
        self.p4.encode(w)
        w.write(self.phi_step, 16)
        w.write(self.phi_margin, 16)
        w.write(self.a_tol, 16)
        w.write(self.height_tolerance, 8)
        w.write(self.angle_tolerance, 8)
        w.write(self.has_down1, 8)
        w.write(self.correction_factor, 8)
        w.write(self.glare_protect, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        d_layer = r.read(8)
        c_axis = r.read(16)
        a_lift = r.signed(16)
        a_work = r.signed(16)
        a_close = r.signed(16)
        a_to_phi = r.signed(16)
        p1 = BlindModelPositionV0.decode(r)
        p2 = BlindModelPositionV0.decode(r)
        p3 = BlindModelPositionV0.decode(r)
        p4 = BlindModelPositionV0.decode(r)
        phi_step = r.read(16)
        phi_margin = r.read(16)
        a_tol = r.signed(16)
        height_tolerance = r.read(8)
        angle_tolerance = r.read(8)
        has_down1 = r.read(8)
        correction_factor = r.read(8)
        glare_protect = r.read(8)
        return cls(
            d_layer=d_layer,
            c_axis=c_axis,
            a_lift=a_lift,
            a_work=a_work,
            a_close=a_close,
            a_to_phi=a_to_phi,
            p1=p1,
            p2=p2,
            p3=p3,
            p4=p4,
            phi_step=phi_step,
            phi_margin=phi_margin,
            a_tol=a_tol,
            height_tolerance=height_tolerance,
            angle_tolerance=angle_tolerance,
            has_down1=has_down1,
            correction_factor=correction_factor,
            glare_protect=glare_protect,
        )


@dataclass(kw_only=True)
class BlindModelShutterStandardV1:
    MODULE: ClassVar[str] = "BLIND.BlindModel.Shutter.Standard.V1.Standard"
    ID: ClassVar[int] = 0

    c_axis: int = 0
    a_open: int = 0
    a_work: int = 0
    a_close: int = 0
    a_to_phi: int = 0
    p1: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p2: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p3: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    p4: BlindModelPositionV0 = field(default_factory=BlindModelPositionV0)
    phi_step: int = 0
    phi_margin: int = 0
    a_tol: int = 0
    height_tolerance: int = 0
    angle_tolerance: int = 0
    correction_factor: int = 100
    glare_protect: int = 2

    def encode(self, w: BitWriter) -> None:
        w.write(self.c_axis, 16)
        w.write(self.a_open, 16)
        w.write(self.a_work, 16)
        w.write(self.a_close, 16)
        w.write(self.a_to_phi, 16)
        self.p1.encode(w)
        self.p2.encode(w)
        self.p3.encode(w)
        self.p4.encode(w)
        w.write(self.phi_step, 16)
        w.write(self.phi_margin, 16)
        w.write(self.a_tol, 16)
        w.write(self.height_tolerance, 8)
        w.write(self.angle_tolerance, 8)
        w.write(self.correction_factor, 8)
        w.write(self.glare_protect, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        c_axis = r.read(16)
        a_open = r.signed(16)
        a_work = r.signed(16)
        a_close = r.signed(16)
        a_to_phi = r.signed(16)
        p1 = BlindModelPositionV0.decode(r)
        p2 = BlindModelPositionV0.decode(r)
        p3 = BlindModelPositionV0.decode(r)
        p4 = BlindModelPositionV0.decode(r)
        phi_step = r.read(16)
        phi_margin = r.read(16)
        a_tol = r.signed(16)
        height_tolerance = r.read(8)
        angle_tolerance = r.read(8)
        correction_factor = r.read(8)
        glare_protect = r.read(8)
        return cls(
            c_axis=c_axis,
            a_open=a_open,
            a_work=a_work,
            a_close=a_close,
            a_to_phi=a_to_phi,
            p1=p1,
            p2=p2,
            p3=p3,
            p4=p4,
            phi_step=phi_step,
            phi_margin=phi_margin,
            a_tol=a_tol,
            height_tolerance=height_tolerance,
            angle_tolerance=angle_tolerance,
            correction_factor=correction_factor,
            glare_protect=glare_protect,
        )


@dataclass(kw_only=True)
class BlindModelShutterV0:
    MODULE: ClassVar[str] = "BLIND.BlindModel.Shutter.V0.Shutter"

    shutter_config: BlindModelShutterStandardV0 = field(
        default_factory=BlindModelShutterStandardV0
    )

    def encode(self, w: BitWriter) -> None:
        self.shutter_config.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        shutter_config = BlindModelShutterStandardV0.decode(r)
        return cls(shutter_config=shutter_config)


@dataclass(kw_only=True)
class BlindModelShutterV1:
    MODULE: ClassVar[str] = "BLIND.BlindModel.Shutter.V1.Shutter"
    VERSION: ClassVar[int] = 1

    shutter_specialization: BlindModelShutterShutterSpecialization

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.shutter_specialization.ID, 8)
        self.shutter_specialization.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        shutter_type = r.read(8)
        shutter_specialization = decode_choice(
            r, shutter_type, _BLIND_MODEL_SHUTTER_SHUTTER_SPECIALIZATION
        )
        return cls(shutter_specialization=shutter_specialization)


@dataclass(kw_only=True)
class BlindModelV0MotorConfig:
    MODULE: ClassVar[str] = "BLIND.BlindModel.V0.MotorConfig"
    MOTOR_VERSION: ClassVar[int] = 0

    motor: BlindModelMotor

    def encode(self, w: BitWriter) -> None:
        w.write(self.MOTOR_VERSION, 8)
        w.write(self.motor.ID, 8)
        w.write(isolated_size(self.motor), 8)
        self.motor.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.MOTOR_VERSION, 8)
        motor_type = r.read(8)
        motor_sub_size = r.read(8)
        with r.window(motor_sub_size):
            motor = decode_choice(r, motor_type, _BLIND_MODEL_MOTOR)
        return cls(motor=motor)


@dataclass(kw_only=True)
class BlindModelV0:
    MODULE: ClassVar[str] = "BLIND.BlindModel.V0.BlindModel"
    VERSION: ClassVar[int] = 0

    motor_config: BlindModelV0MotorConfig
    shutter: BlindModelShutterV1 | BlindModelShutterV0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(isolated_size(self.motor_config), 8)
        self.motor_config.encode(w)
        w.write(isolated_size(self.shutter), 8)
        self.shutter.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        motor_config_size = r.read(8)
        with r.window(motor_config_size):
            motor_config = BlindModelV0MotorConfig.decode(r)
        shutter_size = r.read(8)
        with r.window(shutter_size):
            shutter = decode_any(r, (BlindModelShutterV1, BlindModelShutterV0))
        return cls(motor_config=motor_config, shutter=shutter)


@dataclass(kw_only=True)
class MotorControlV0EndSwitchMatrix:
    MODULE: ClassVar[str] = "BLIND.MotorControl.V0.EndSwitchMatrix"
    RES: ClassVar[int] = 0

    up_relais: int = field(default=0, metadata={"enum": MotorControlV0UpRelaisType})
    down1_relais: int = field(
        default=0, metadata={"enum": MotorControlV0Down1RelaisType}
    )
    down2_relais: int = field(
        default=0, metadata={"enum": MotorControlV0Down2RelaisType}
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.RES, 2, pack=True)
        w.write(self.up_relais, 2, pack=True)
        w.write(self.down1_relais, 2, pack=True)
        w.write(self.down2_relais, 2, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RES, 2, pack=True)
        up_relais = r.read(2, pack=True)
        down1_relais = r.read(2, pack=True)
        down2_relais = r.read(2, pack=True)
        return cls(
            up_relais=up_relais, down1_relais=down1_relais, down2_relais=down2_relais
        )


@dataclass(kw_only=True)
class MotorControlV0:
    MODULE: ClassVar[str] = "BLIND.MotorControl.V0.MotorControl"
    VERSION: ClassVar[int] = 0

    flags: int = field(default=0, metadata={"enum": MotorControlV0Flags})
    relay_reverse_time: int = 0
    end_switch_matrix: MotorControlV0EndSwitchMatrix = field(
        default_factory=MotorControlV0EndSwitchMatrix
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.flags, 8)
        w.write(self.relay_reverse_time, 16)
        self.end_switch_matrix.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        flags = r.read(8)
        relay_reverse_time = r.read(16)
        end_switch_matrix = MotorControlV0EndSwitchMatrix.decode(r)
        return cls(
            flags=flags,
            relay_reverse_time=relay_reverse_time,
            end_switch_matrix=end_switch_matrix,
        )


_BLIND_MODEL_MOTOR = (
    BlindModelMotorEcmV0,
    BlindModelMotorStandardV0,
    BlindModelMotorStandardV1,
)
_BLIND_MODEL_SHUTTER_SHUTTER_SPECIALIZATION = (
    BlindModelShutterMurksV1,
    BlindModelShutterRolllamelleV1,
    BlindModelShutterStandardV1,
)
