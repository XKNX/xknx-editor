"""Part 9: the parameters of the room temperature controller (block UserParameterRTR)."""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass

from xknxeditor.vendor.lkext.records import Record, RecordType
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import (
    RTR,
    CompilerError,
    Context,
    Module,
    Step,
    enum_text,
)

__all__ = ["encode_dpt9", "rtr"]

_UNUSED = 0xFFFF
_TIMER_SLOTS = 12
_VARIABLE_SLOTS = 26
_OBJECT_SLOTS = 31
_MAX_OBJECTS = 27
_RESERVED = 36
_ZERO = Record(0, "", 0)


def _slots(*groups: tuple[int, ...]) -> dict[int, int]:
    return {function: slot for slot, group in enumerate(groups) for function in group}


# Object slot by object function (Param9).
_OBJECT_SLOT = _slots(
    (143,),
    (75,),
    (76,),
    (78, 80),
    (81,),
    (82,),
    (83,),
    (79,),
    (84,),
    (85,),
    (86, 87),
    (88, 89),
    (90,),
    (91,),
    (92,),
    (93,),
    (94,),
    tuple(range(96, 108)),
    tuple(range(108, 114)),
    tuple(range(114, 120)),
    tuple(range(120, 123)),
    tuple(range(123, 130)),
    (130, 131),
    tuple(range(132, 137)),
    (137,),
    (138,),
    (139,),
    (77,),
    (140,),
    (141,),
    (142,),
)

_BOOL = {0: 0, 1: 1}
_INVERTED = {0: 1, 1: 0}
_THREE = {0: 0, 1: 1, 2: 2}
_TEMPERATURE_CHANGE = {0: 0, 2: 1}


def rtr(ctx: Context) -> Mapping[str, Step]:
    """Reads the first controller record and its records; step ``rtr`` fills the
    ``UserParameterRTR`` block (the last controller module's) and claims the controller's
    objects, timers and variables for the first controller module."""
    modules = ctx.modules_of(RTR)
    if not modules:
        return {}
    return {"rtr": _Controller.read(ctx, modules[0]).build}


def encode_dpt9(value: float) -> int:
    """The plug-in's 2-byte float of ``value`` (taken as a 32-bit float): clamped to the
    range, ``100 * value`` moved 0.3 away from zero and truncated, then halved (truncating)
    until it fits the 12-bit mantissa."""
    value = _float32(value)
    negative = value < 0
    if value < -671088.64:
        value = -671088.625
    if value > 670760.96:
        value = 670760.9375
    mantissa = int(100.0 * value - 0.3 if negative else 100.0 * value + 0.3)
    exponent = 0
    while not -2048 <= mantissa <= 2047:
        mantissa = int(mantissa / 2)
        exponent += 1
    return (mantissa & 0x7FF | negative << 15 | exponent << 11) & 0xFFFF


def _float32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


@dataclass(eq=False)
class _Controller:
    """The controller record, its additional record and its setpoint, functionality and
    output records (a missing one reads as all zero)."""

    ctx: Context
    module: Module
    function: Record
    extra: Record
    setpoints: Record
    functionality: Record
    output: Record

    @classmethod
    def read(cls, ctx: Context, module: Module) -> _Controller:
        children = ctx.source.children(module.handle)

        def child(record_type: int) -> Record | None:
            return next((c for c in children if c.record_type == record_type), None)

        extra = child(RecordType.CONTINUATION)
        if extra is None:
            raise CompilerError(
                f"Controller {module.handle} has no additional record",
                "dmParent->Find<int>(ncNebenDatensatz)",
            )
        return cls(
            ctx,
            module,
            module.record,
            extra,
            child(RecordType.CONTROLLER_SETPOINTS) or _ZERO,
            child(RecordType.CONTROLLER_FUNCTIONALITY) or _ZERO,
            child(RecordType.CONTROLLER_OUTPUT_STATUS) or _ZERO,
        )

    def build(self) -> None:
        objects = self._objects()
        timers = self._timers()
        variables = self._variables()
        block = self.ctx.blocks["UserParameterRTR"]
        descriptor = self.ctx.descriptor(RTR)
        block.add_word(descriptor.module_type)
        block.add_byte(descriptor.byte2)
        block.add_byte(descriptor.byte3)
        for number in (*timers, *variables):
            block.add_word(number)
        block.add(self._parameters())
        for number in objects:
            block.add_word(number)

    def _objects(self) -> list[int]:
        owners = {
            self.function.handle,
            self.setpoints.handle,
            self.functionality.handle,
            self.output.handle,
        }
        owned = [o for o in self.ctx.objects if o.record.parent in owners]
        if len(owned) > _MAX_OBJECTS:
            raise CompilerError(
                f"The controller has more than {_MAX_OBJECTS} objects",
                "Zu viele Objekte für Regler allgemein",
            )
        slots = [_UNUSED] * _OBJECT_SLOTS
        for obj in owned:
            slot = _OBJECT_SLOT.get(obj.function)
            if slot is None:
                raise CompilerError(
                    f"Controller object {obj.number} has the unknown function "
                    f"{obj.function}",
                    "Ungültiger Objekttyp!",
                )
            slots[slot] = obj.number
            obj.module_index = self.module.index
            obj.value = slot
        return slots

    def _timers(self) -> list[int]:
        owned = [t for t in self.ctx.timers if t.record.parent == self.function.handle]
        if len(owned) > _TIMER_SLOTS:
            raise CompilerError(
                f"The controller has more than {_TIMER_SLOTS} timers",
                "Zu viele Timer für Regler allgemein",
            )
        slots = [_UNUSED] * _TIMER_SLOTS
        for timer in owned:
            if timer.kind >= _TIMER_SLOTS:
                raise CompilerError(
                    f"Controller timer {timer.record.handle} has the unknown function "
                    f"{timer.kind}",
                    "Ungültige TimerFunktionID!",
                )
            slots[timer.kind] = timer.index
            timer.module_index = self.module.index
        return slots

    def _variables(self) -> list[int]:
        owned = [
            v for v in self.ctx.variables if v.record.parent == self.function.handle
        ]
        if len(owned) > _VARIABLE_SLOTS:
            raise CompilerError(
                f"The controller has more than {_VARIABLE_SLOTS} variables",
                "Zu viele Variablen für Regler allgemein",
            )
        slots = [_UNUSED] * _VARIABLE_SLOTS
        for variable in owned:
            if variable.kind >= _VARIABLE_SLOTS:
                raise CompilerError(
                    f"Controller variable {variable.record.handle} has the unknown "
                    f"function {variable.kind}",
                    "Ungültige VariablenFunktionID!",
                )
            slots[variable.kind] = variable.index
            variable.module_index = self.module.index
        return slots

    def _parameters(self) -> bytes:
        """Bytes 0x50 to 0x9F; the checks run in byte order."""
        f, x = self.function.params, self.extra.params
        s, fn, o = self.setpoints.params, self.functionality.params, self.output.params
        out = bytearray()
        out.append(
            _enum("TEnumReglerBedienungSperrbar", f[4], _THREE) << 6
            | _enum("TEnumReglerAbschalten", f[5], _BOOL) << 5
            | _enum("TEnumRegelkreise", f[14], _BOOL) << 4
            | _enum("TEnumReglerBetriebsart", f[3], {v: v + 1 for v in range(6)})
        )
        out.append(_checked("nVerzoegerungFensterstatus", f[11], 0, 255))
        out.append(0)
        out.append(
            _enum(
                "TEnumFrostschutzAutomatik",
                f[10],
                {0: 0, 1: 2, 2: 3, 3: 4, 4: 5, 5: 6},
            )
            << 4
            | _enum("TEnumBetriebsartHeizenKuehlenReset", f[8], {0: 1, 1: 0, 2: 2}) << 2
            | _enum("TEnumHeizenKuehlenUmschaltung", f[7], _BOOL) << 1
            | _enum("TEnumAutoSendUmschaltung", f[9], _BOOL)
        )
        out.append(_checked("nZyklischesSendenUmschaltung", f[13], 0, 255))
        out.append(
            _enum("TEnumStatusRegler", o[7], _THREE) << 4
            | _enum("TEnumEinzelStatus", o[8], {v: v for v in range(8)})
        )
        bools = self.function.bools[3] << 7 | self.function.bools[2] << 6
        bools |= self.output.bools[3] << 5 | self.output.bools[4] << 4
        out.append(
            bools
            | _enum("TEnumArtRegelung", f[17], _THREE) << 2
            | _enum("TEnumArtRegelung", f[15], _THREE)
        )
        out += bytes(
            (
                _checked("nProportionalbereichHeizen", x[1], 10, 127),
                _checked("nNachstellzeitHeizen", x[2], 0, 255),
                _checked("nProportionalbereichKuehlen", x[4], 10, 127),
                _checked("nNachstellzeitKuehlen", x[5], 0, 255),
                _checked("nUntereHysteresegrenze2PunktReglerHeizen", x[7], -128, -5),
                _checked("nObereHysteresegrenze2PunktReglerHeizen", x[3], 5, 127),
                _checked("nUntereHysteresegrenze2PunktReglerKuehlen", x[8], -128, -5),
                _checked("nObereHysteresegrenze2PunktReglerKuehlen", x[6], 5, 127),
                _checked("nZykluszeitSchaltendeStellgroesse", o[3], 1, 255),
                _checked("nZykluszeitAutoSenden", o[4], 0, 255),
                _checked("nAutoSendenAenderungUm", o[2], 0, 100),
            )
        )
        out.append(
            _enum("TEnumTempAenderung", s[18], _TEMPERATURE_CHANGE) << 2
            | _enum("TEnumPolaritaet", o[5], _INVERTED) << 1
            | _enum("TEnumPolaritaet", o[6], _INVERTED)
        )
        # The temperature measurement settings are not read: byte 0x63 and 0x64..0x68.
        out += bytes((0x01, 0, 0, 0, 0, 0))
        out.append(_checked("nZyklischesSendenSolltemp", s[10], 0, 255))
        out.append(_checked("nSendenSolltempAenderungUm", s[9], 0, 255))
        upper = _checked("nVerstellungBasisSolltempOben", s[11], 0, 10)
        lower = _checked("nVerstellungBasisSolltempUnten", s[12], -10, 0)
        out.append(upper << 4 & 0xF0 | -lower & 0x0F)
        out.append(self._operating_mode())
        if self.functionality.bools[2]:
            out.append(_checked("nDauerKomfortVerlaengerung", fn[4], 0, 255))
        else:
            out.append(0)
        base = encode_dpt9(_float32(_float32(s[2]) * 0.1))
        out += base.to_bytes(2, "big")
        out.append(
            _enum("TEnumAenderungSollwertBasisTemp", s[17], {v: v for v in range(4)})
            << 6
            | self.setpoints.bools[2] << 5
            | _enum("TEnumTotzonenPosition", s[7], _BOOL) << 4
            | _enum("TEnumTempAenderung", s[4], _TEMPERATURE_CHANGE) << 2
            | _enum("TEnumTempAenderung", s[3], _TEMPERATURE_CHANGE)
        )
        out += bytes(
            (
                _checked("nAbsenkenSolltempStandbyHeizen", s[13], -128, 127),
                _checked("nAnhebenSolltempStandbyKuehlen", s[15], -128, 127),
                _checked("nAbsenkenSolltempNachtHeizen", s[14], -128, 127),
                _checked("nAnhebenSolltempNachtKuehlen", s[16], -128, 127),
                0xFF,
            )
        )
        out += encode_dpt9(s[5]).to_bytes(2, "big")
        out += encode_dpt9(s[6]).to_bytes(2, "big")
        out.append(_checked("nTotzoneHeizenKuehlen", s[8], 0, 127))
        out += bytes(_RESERVED) + b"\xff"
        return bytes(out)

    def _operating_mode(self) -> int:
        """Byte 0x6C: setpoint flag, mode switching, presence, operating mode after reset."""
        fn = self.functionality.params
        byte = self.setpoints.bools[3] << 7
        byte |= (
            _enum("TEnumBetriebsmodusUmschaltung", self.function.params[2], _BOOL) << 6
        )
        detection = _s8(fn[3])
        if detection == 1:
            byte |= _enum("TEnumArtPraesenz", fn[5], {0: 1, 1: 2}) << 4
        elif detection != 0:
            raise _enum_error("TEnumAnwesenheitsErfassung", detection)
        after_reset = _enum(
            "TEnumBetriebsmodusNachReset", fn[2], {0: 0xFF, 1: 0, 2: 1, 3: 2, 4: 3}
        )
        return byte | ((fn[2] & 0xFF) == 0) << 3 | after_reset & 0x07


def _s8(value: int) -> int:
    value &= 0xFF
    return value - 0x100 if value & 0x80 else value


def _enum(name: str, value: int, mapping: Mapping[int, int]) -> int:
    """The field value of the setting ``name`` (the low byte of its parameter)."""
    value = _s8(value)
    if value not in mapping:
        raise _enum_error(name, value)
    return mapping[value]


def _enum_error(name: str, value: int) -> CompilerError:
    return CompilerError(
        f"Controller setting {name} has the unsupported value {value}",
        enum_text(name, value),
    )


def _checked(name: str, value: int, low: int, high: int) -> int:
    """The low byte of the parameter ``name`` once it is within ``low``..``high``."""
    if not low <= value <= high:
        bound = f"< {low}" if value < low else f"> {high}"
        raise CompilerError(
            f"Controller parameter {name} = {value} is outside {low}..{high}",
            f"{name}={value} {bound}",
        )
    return value & 0xFF
