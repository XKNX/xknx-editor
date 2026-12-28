"""The software modules of the UP controller: the room temperature controller and the
logic controllers."""

from __future__ import annotations

from dataclasses import dataclass

from xknxeditor.vendor.lkext.records import RecordType
from xknxeditor.vendor.lkext.smartsensor.model import Text

from .recover_base import NO_OBJECT, Context, Failed, Rec, View, modules, signed

__all__ = ["software_modules"]

_ROOT = "Raumtemperaturregler-Funktion"
_CONTROLLER_MODULE = 0x10
_LOGIC_MODULE = 0x11
_CONTROLLER_SIZE = 0xDE
_LOGIC_SIZE = 0x6C
_GATES = 4
_GATE_SIZE = 0x1A
_LOCK = "Sperrfunktion, EIS 1"
_MODE = "Betriebsmodusumschaltung, EIS 1"
_KNX_MODE = "KONNEX Betriebsmodusumschaltung"
_SETPOINT = "Temperaturvorgabe, EIS 5"
_TEMPERATURE = "Temperaturwert, EIS 5"
_REPORT = "Meldung, EIS 1"
_HEATING = "Heizen"
_OFF = "Deaktiviert"
_NO = "Nein"
_CONTINUOUS = "Stetige Stellgroesse, EIS 6"
_PWM = "PWM Stellgroesse, EIS 1"
_PWM_VALUE = "PWM Stellgroesse, EIS 6"
_SWITCHING = "Schaltende Stellgroesse, EIS 1"
_HEATING_VARIANTS = (0, 2, 3, 5)
_COOLING_VARIANTS = (1, 2, 4, 5)
# The fields of the controller's four records set before anything is read.
_INITIAL = (
    {0x4C: 20},
    {
        **{0x20: 50, 0x24: 150, 0x28: 5, 0x2C: 50, 0x30: 240, 0x34: 5},
        **{0x38: -5, 0x3C: -5, 0x44: 2, 0x50: 1},
    },
    {0x20: 50, 0x24: 150, 0x28: 5, 0x2C: -5, 0x30: 50, 0x34: 240, 0x38: 5, 0x3C: -5},
    {0x30: 50, 0x34: 150, 0x38: 5, 0x3C: -5, 0x40: 50, 0x44: 240, 0x48: 5, 0x4C: -5},
)

# A field of one of the controller's records: record (0 the main record, 1..3 the ones
# continuing it) and offset.
type _Field = tuple[int, int]


@dataclass(frozen=True)
class _Stage:
    """A heating or cooling stage: where its type of regulation is (byte, shift) and goes,
    the constant kind of heating or cooling, the proportional band (byte, field, default,
    whether only its lower bound is checked) and reset time (byte, field) of the PI
    controller, the upper and lower hysteresis (byte, field) of the 2-point controller,
    and its objects: name, numbers (the second one for a PWM value object) and BCU
    object words (continuous or PWM, PWM value, switching)."""

    selector: tuple[int, int]
    target: _Field
    parameter: str
    kind: tuple[_Field, int]
    band: tuple[int, _Field, int, bool]
    band_text: str
    reset: tuple[int, _Field]
    upper: tuple[int, _Field]
    lower: tuple[int, _Field]
    hysteresis: str
    name: str
    numbers: tuple[int, int]
    words: tuple[int, int, int]


def _stage(
    selector: tuple[int, int],
    target: _Field,
    regulation: str,
    kind: tuple[_Field, int],
    band: tuple[int, _Field, int, bool],
    stage: str,
    fields: tuple[tuple[int, _Field], tuple[int, _Field], tuple[int, _Field]],
    name: str,
    numbers: tuple[int, int],
    words: tuple[int, int, int],
) -> _Stage:
    reset, upper, lower = fields
    return _Stage(
        selector,
        target,
        regulation,
        kind,
        band,
        f"Proportionalbereich {stage} (10..127) * 0.1 K",
        reset,
        upper,
        lower,
        stage,
        name,
        numbers,
        words,
    )


_HEAT = _stage(
    (0x56, 0),
    (0, 0x58),
    "Art der Heizregelung",
    ((0, 0x5C), 5),
    (0x57, (1, 0x20), 50, False),
    "Heizen",
    ((0x58, (1, 0x24)), (0x5C, (1, 0x28)), (0x5B, (1, 0x38))),
    "Heizen (Regelkreis 1)",
    (0x2A, 0x2E),
    (0xC2, 0xCA, 0xC2),
)
_COOL = _stage(
    (0x56, 2),
    (0, 0x60),
    "Art der Kühlregelung",
    ((0, 0x64), 3),
    (0x59, (1, 0x2C), 50, False),
    "Kühlen",
    ((0x5A, (1, 0x30)), (0x5E, (1, 0x34)), (0x5D, (1, 0x3C))),
    "Kühlen (Regelkreis 1)",
    (0x2C, 0x30),
    (0xC6, 0xCE, 0xC6),
)
_HEAT_EXTRA = _stage(
    (0x7C, 0),
    (1, 0x40),
    "Art der Zusatzstufe Heizen",
    ((1, 0x48), 5),
    (0x7D, (2, 0x20), 50, False),
    "Zusatzheizen",
    ((0x7E, (2, 0x24)), (0x82, (2, 0x28)), (0x81, (2, 0x2C))),
    "Zusatzheizen (Regelkreis 1)",
    (0x2B, 0x2F),
    (0xC4, 0xCC, 0xC4),
)
_COOL_EXTRA = _stage(
    (0x7C, 2),
    (1, 0x44),
    "Art der Zusatzstufe Kühlen",
    ((1, 0x4C), 3),
    (0x7F, (2, 0x30), 50, False),
    "Zusatzkühlen",
    ((0x80, (2, 0x34)), (0x84, (2, 0x38)), (0x83, (2, 0x3C))),
    "Zusatzkühlen (Regelkreis 1)",
    (0x2D, 0x31),
    (0xC8, 0xD0, 0xC8),
)
_HEAT_2 = _stage(
    (0x8C, 0),
    (3, 0x20),
    "Art der Heizregelung",
    ((3, 0x28), 5),
    (0x8D, (3, 0x30), 40, True),
    "Heizen",
    ((0x8E, (3, 0x34)), (0x92, (3, 0x38)), (0x91, (3, 0x3C))),
    "Heizen (Regelkreis 2)",
    (0x2E, 0),
    (0xCA, 0, 0xCA),
)
_COOL_2 = _stage(
    (0x8C, 2),
    (3, 0x24),
    "Art der Kühlregelung",
    ((3, 0x2C), 5),
    (0x8F, (3, 0x40), 40, True),
    "Kühlen",
    ((0x90, (3, 0x44)), (0x94, (3, 0x48)), (0x93, (3, 0x4C))),
    "Kühlen (Regelkreis 2)",
    (0x30, 0),
    (0xCE, 0, 0xCE),
)
# The object definitions of a stage: continuous, PWM, PWM value (none in the second
# control circuit), switching.
type _Ids = tuple[int, int, int | None, int]
_HEAT_IDS: tuple[_Ids, _Ids, _Ids, _Ids] = (
    (0x62, 0x61, 0x7B, 0x60),
    (0x65, 0x64, 0x7D, 0x63),
    (0x68, 0x67, 0x7C, 0x66),
    (0x6B, 0x6A, 0x7E, 0x69),
)
_COOL_IDS: tuple[_Ids, _Ids] = ((0x74, 0x73, 0x84, 0x72), (0x77, 0x76, 0x85, 0x75))


def software_modules(ctx: Context) -> None:
    """The room temperature controller and the logic controllers after it."""
    root = ctx.db.create(RecordType.SOFTWARE_MODULE_FOLDER, 1, _ROOT)
    root[0x1C] = 0x28
    base = next(modules(ctx.upc, ctx.konfig, _CONTROLLER_MODULE), None)
    if base is None:
        return
    _Controller(ctx, ctx.upc.sub(base, _CONTROLLER_SIZE), root.handle).reconstruct()
    for number, base in enumerate(modules(ctx.upc, ctx.konfig, _LOGIC_MODULE), 1):
        _logic(ctx, ctx.upc.sub(base, _LOGIC_SIZE), number, root.handle)


def _hundredths(raw: int) -> int:
    """A 2-byte float as 100 times its value, in 16 bits."""
    mantissa = raw & 0x7FF
    negative = raw & 0x8000
    if negative:
        mantissa = -(mantissa | 0xF800) & 0xFFFF
    mantissa = mantissa << ((raw & 0x7800) >> 11) & 0xFFFF
    return -mantissa & 0xFFFF if negative else mantissa


def _temperature(dm: View, offset: int) -> int:
    """The 2-byte float at ``offset``, stored most significant byte first, as 100 times
    its value."""
    word = dm.word(offset)
    return _hundredths((word & 0xFF) << 8 | word >> 8)


def _in_range(
    ctx: Context,
    unit: str,
    value: int,
    low: int,
    high: int,
    initial: int,
    parameter: str,
    text: str | None = None,
) -> int:
    """``value`` when it lies in ``low``..``high``, else ``initial`` with a default line
    (``text``, or ``initial`` written out)."""
    if low <= value <= high:
        return value
    ctx.default(unit, parameter, str(initial) if text is None else text)
    return initial


class _Part:
    """A part of the controller: its module bytes, its name and the record its objects
    belong to."""

    def __init__(self, ctx: Context, dm: View, unit: str, parent: int) -> None:
        self.ctx = ctx
        self.dm = dm
        self.unit = unit
        self.parent = parent

    def object(
        self, word: int, name: str, text: str, function: int, number: int
    ) -> None:
        self.ctx.objects.create(
            self.dm.word(word),
            self.parent,
            name,
            text,
            100 * number - 10000,
            function,
            update=True,
        )

    def bounded(
        self,
        value: int,
        low: int,
        high: int,
        initial: int,
        parameter: str,
        text: str | None = None,
    ) -> int:
        return _in_range(
            self.ctx, self.unit, value, low, high, initial, parameter, text
        )


class _Controller(_Part):
    def __init__(self, ctx: Context, dm: View, parent: int) -> None:
        main = ctx.db.create(RecordType.CONTROLLER_FUNCTION, parent, _ROOT)
        super().__init__(ctx, dm, _ROOT, main.handle)
        main[0x1C] = 3
        self.records = (main, *ctx.db.chain(main, 3, _ROOT))
        for rec, fields in zip(self.records, _INITIAL, strict=True):
            for offset, value in fields.items():
                rec[offset] = value

    def set(self, target: _Field, value: int) -> None:
        self.records[target[0]][target[1]] = value

    def reconstruct(self) -> None:
        ctx, dm, main = self.ctx, self.dm, self.records[0]
        switching = dm.bits(0x6C, 6, 1)
        main[0x24] = switching
        if switching:
            for index, name in enumerate(
                (
                    "Komfortbetrieb",
                    "Standby-Betrieb",
                    "Nachtbetrieb",
                    "Frost-/Hitzeschutz",
                )
            ):
                self.object(0xA6 + 2 * index, name, _MODE, 0x50 + index, 0x1C + index)
        else:
            self.object(0xA6, "Betriebsmodusumsch.", _KNX_MODE, 0x4E, 0x1C)
            self.object(0xAE, "Zwangsobjekt-Betriebsmodus", _KNX_MODE, 0x4F, 0x20)
        circuits = dm.bits(0x50, 4, 1)
        main[0x54] = circuits
        if circuits:
            self.object(0xC0, "2. Regelkreis sperren", _LOCK, 0x5F, 0x29)
        variant = self._variant(bool(circuits))
        locked = dm.bits(0x50, 6, 2)
        if locked == 3:
            locked = 0
            ctx.default(_ROOT, "Bedienung Regler sperrbar", _NO)
        main[0x2C] = locked
        if locked == 2:
            self.object(0xBC, "Reglerbedienung sperren", _LOCK, 0x5C, 0x27)
        off = dm.bits(0x50, 5, 1)
        main[0x30] = off
        if off:
            self.object(0xBE, "Regler sperren", _LOCK, 0x5D, 0x28)
        window = dm.word(0xB2) != NO_OBJECT
        self.records[1][0x50] = window
        if window:
            main[0x48] = dm.byte(0x51)
            self.object(0xB2, "Fensterstatus", "Fensterkontakt, EIS 1", 0x55, 0x22)
        else:
            main[0x44] = ctx.pick(
                _ROOT,
                dm.bits(0x53, 4, 4),
                {0: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5},
                0,
                "Frostschutz Automatik",
                "Aus",
            )
            main[0x4C] = self.bounded(
                dm.byte(0x52),
                1,
                255,
                20,
                "Frostschutzdauer Automatik Betrieb (0..255) * 1 min; 0 = inaktiv",
            )
        if variant in (2, 5) and not circuits:
            self._heating_or_cooling()
        main[0x6A] = dm.bits(0x56, 6, 1)
        self.object(0xA0, "Ist-Temperatur", "Gemessener/angepasster Wert", 0x8F, 0x35)
        _setpoints(ctx, dm, main)
        _functions(ctx, dm, main.handle)
        _outputs(ctx, dm, main)

    def _variant(self, two_circuits: bool) -> int:
        """The operating mode (heating, cooling, with an additional stage or a second
        control circuit) and its stages."""
        ctx, dm, main = self.ctx, self.dm, self.records[0]
        raw = dm.bits(0x50, 0, 4)
        valid = raw in (1, 2) if two_circuits else 1 <= raw <= 6
        variant = raw - 1 if valid else 0
        main[0x28] = variant
        shared = 0
        if not two_circuits:
            if variant in (3, 4, 5):
                extra = dm.bits(0x7C, 7, 1)
                main[0x6C] = extra
                if extra:
                    self.object(0xC0, "Zusatzstufe sperren", _LOCK, 0x5E, 0x29)
            if variant in (2, 5):
                shared = dm.bits(0x56, 7, 1)
                main[0x6B] = shared
        if variant in _HEATING_VARIANTS:
            row = (2 if variant in (3, 5) else 0) + shared
            self._regulation(_HEAT, _HEAT_IDS[row])
            if variant in (3, 5):
                self._regulation(_HEAT_EXTRA, (0x6E, 0x6D, 0x82, 0x6C))
            if two_circuits:
                self._regulation(_HEAT_2, (0x81, 0x80, None, 0x7F))
        if variant in _COOLING_VARIANTS:
            self._regulation(_COOL, _COOL_IDS[1 if variant >= 4 else 0], not shared)
            if variant in (4, 5):
                self._regulation(_COOL_EXTRA, (0x7A, 0x79, 0x89, 0x78))
            if two_circuits:
                self._regulation(_COOL_2, (0x88, 0x87, None, 0x86))
        if not valid:
            ctx.default(_ROOT, "Betriebsart", _HEATING)
        return variant

    def _regulation(self, stage: _Stage, ids: _Ids, objects: bool = True) -> None:
        """A stage: continuous or switching PI control, or 2-point control, and its
        objects."""
        raw = self.dm.bits(stage.selector[0], stage.selector[1], 2)
        kind = raw if raw < 3 else 0
        self.set(stage.target, kind)
        if kind < 2:
            self._pi(stage)
        else:
            self._two_point(stage)
        if objects:
            continuous, pwm, pwm_value, switching = ids
            number, value_number = stage.numbers
            word, value_word, switching_word = stage.words
            if kind == 0:
                self.object(word, stage.name, _CONTINUOUS, continuous, number)
            elif kind == 1:
                self.object(word, stage.name, _PWM, pwm, number)
                if pwm_value is not None:
                    self.object(
                        value_word, stage.name, _PWM_VALUE, pwm_value, value_number
                    )
            else:
                self.object(switching_word, stage.name, _SWITCHING, switching, number)
        if raw == 3:
            self.ctx.default(_ROOT, stage.parameter, "Stetige PI-Regelung")

    def _pi(self, stage: _Stage) -> None:
        dm = self.dm
        target, value = stage.kind
        self.set(target, value)
        offset, target, initial, lower_only = stage.band
        band = dm.byte(offset)
        if band < 10 or (band > 127 and not lower_only):
            band = initial
            self.ctx.default(_ROOT, stage.band_text, str(initial))
        self.set(target, band)
        offset, target = stage.reset
        self.set(target, dm.byte(offset))

    def _two_point(self, stage: _Stage) -> None:
        dm = self.dm
        text = f"Hysteresegrenze des 2-Punkt-Reglers {stage.hysteresis}"
        offset, target = stage.upper
        self.set(
            target,
            self.bounded(dm.byte(offset), 5, 127, 5, f"Obere {text} (5..127) * 0.1 K"),
        )
        offset, target = stage.lower
        self.set(
            target,
            self.bounded(
                signed(dm.byte(offset)),
                -128,
                -5,
                -5,
                f"Untere {text} (-128..-5) * 0.1 K",
            ),
        )

    def _heating_or_cooling(self) -> None:
        """How the controller switches between heating and cooling."""
        dm, main = self.dm, self.records[0]
        automatic = dm.bits(0x53, 1, 1)
        main[0x38] = automatic
        if not automatic:
            main[0x40] = dm.bits(0x53, 0, 1)
            main[0x50] = dm.byte(0x54)
        else:
            main[0x3C] = self.ctx.pick(
                _ROOT,
                dm.bits(0x53, 2, 2),
                {0: 1, 1: 0, 2: 2},
                0,
                "Betriebsart Heizen/Kühlen nach Reset",
                _HEATING,
            )
        self.object(0xB4, "Heizen/Kühlen Umschaltung", _MODE, 0x56, 0x23)


def _setpoints(ctx: Context, dm: View, main: Rec) -> None:
    unit = "Sollwerte"
    rec = ctx.db.create(RecordType.CONTROLLER_SETPOINTS, main.handle, unit)
    rec[0x1C] = 1
    (more,) = ctx.db.chain(rec, 1, unit)
    part = _Part(ctx, dm, unit, rec.handle)
    for target, value in (
        (rec, {0x24: 210, 0x60: 2, 0x30: 7, 0x34: 35, 0x3C: 20, 0x40: 1, 0x48: 3}),
        (rec, {0x4C: -3, 0x50: -20, 0x54: -40, 0x58: 20, 0x5C: 40}),
        (
            more,
            {0x20: 210, 0x1C: 2, 0x24: 20, 0x28: -20, 0x2C: -40, 0x30: 20, 0x34: 40},
        ),
    ):
        for offset, initial in value.items():
            target[offset] = initial
    variant, two_circuits = main[0x28], main[0x54]
    own = 0
    if two_circuits:
        own = dm.bits(0x85, 4, 1)
        more[0x68] = own
        if own:
            part.object(0xD4, "Soll-Temperatur 2. Regelkreis", _TEMPERATURE, 0x8B, 0x33)
    base = "Basistemperatur {}nach Reset (7,0..40,0) * 1 °C"
    rec[0x24] = part.bounded(
        _temperature(dm, 0x6E) // 10, 70, 400, 210, base.format(""), "21"
    )
    if own:
        more[0x20] = part.bounded(
            _temperature(dm, 0x86) // 10,
            70,
            400,
            210,
            base.format("2. Regelkreis "),
            "21",
        )
    rec[0x6B] = dm.bits(0x6C, 7, 1)
    change = dm.bits(0x70, 6, 2)
    rec[0x60] = change
    if change >= 2:
        part.object(0xA2, "Basis-Sollwert", _SETPOINT, 0x4B, 0x1A)
    if own:
        # Compared with a byte value, so a word is never found missing.
        present = dm.word(0xA4) != 0xFF
        more[0x1C] = 2 if present else 0
        if present:
            part.object(0xA4, "Basis-Sollwert 2. Rk", _SETPOINT, 0x4C, 0x1A)
    rec[0x6A] = dm.bits(0x70, 5, 1)
    for shift, target, word, name, function, number, text in (
        (2, 0x2C, 0xD8, "Standby-Temperatur", 0x8C, 0x46, "Standby"),
        (0, 0x28, 0xDA, "Nacht-Temperatur", 0x8D, 0x47, "Nacht"),
    ):
        value = ctx.pick(
            unit,
            dm.bits(0x70, shift, 2),
            {0: 0, 1: 2},
            0,
            f"Änderung der {text}-Temperatur des 1. Regelkreises",
            _OFF,
        )
        rec[target] = value
        if value:
            part.object(word, name, _SETPOINT, function, number)
    heating, cooling = variant in _HEATING_VARIANTS, variant in _COOLING_VARIANTS
    protection = "Solltemperatur {} (7..{}) * 1 °C"
    if heating:
        rec[0x30] = part.bounded(
            _temperature(dm, 0x76) // 100,
            7,
            40,
            7,
            protection.format("Frostschutz", 40),
        )
    if cooling:
        rec[0x34] = part.bounded(
            _temperature(dm, 0x78) // 100,
            7,
            45,
            35,
            protection.format("Hitzeschutz", 45),
        )
    if variant in (2, 5):
        rec[0x38] = dm.bits(0x70, 4, 1)
        rec[0x3C] = part.bounded(
            dm.byte(0x7A),
            0,
            127,
            20,
            "Totzone zwischen Heizen und Kühlen (0..127) * 0.1 K",
        )
        shift = ctx.pick(
            unit, dm.bits(0x62, 2, 2), {0: 0, 1: 2}, 0, "Totzonenverschiebung", _OFF
        )
        rec[0x64] = shift
        if shift:
            part.object(0xDC, "Totzonenverschiebung", _SETPOINT, 0x8E, 0x48)
    if variant in (3, 4, 5):
        more[0x24] = part.bounded(
            dm.byte(0x7B),
            0,
            127,
            20,
            "Stufenabstand von der Grund- zur Zusatzstufe (0..127) * 0.1 K",
        )
    rec[0x40] = dm.byte(0x6A)
    rec[0x44] = dm.byte(0x69)
    adjust = "Verstellung der Basis-Solltemperatur nach {} ({}) * 1 K"
    rec[0x48] = part.bounded(
        dm.bits(0x6B, 4, 4), 0, 10, 3, adjust.format("oben", "0..10")
    )
    rec[0x4C] = part.bounded(
        -dm.bits(0x6B, 0, 4), -10, 0, -3, adjust.format("unten", "-10..0")
    )
    lower = "Absenken der Solltemperatur im {}-Betrieb (Heizen{}) (-128..0) * 0.1 K"
    raise_ = "Anheben der Solltemperatur im {}-Betrieb (Kühlen{}) (0..127) * 0.1 K"
    if heating:
        _offsets(part, rec, ((0x71, 0x50, -20), (0x73, 0x54, -40)), lower, "", True)
    if cooling:
        _offsets(part, rec, ((0x72, 0x58, 20), (0x74, 0x5C, 40)), raise_, "", False)
    if two_circuits and own:
        if variant == 0:
            fields = ((0x88, 0x28, -20), (0x8A, 0x2C, -40))
            _offsets(part, more, fields, lower, " - 2. Rk", True)
        elif variant == 1:
            fields = ((0x89, 0x30, 20), (0x8B, 0x34, 40))
            _offsets(part, more, fields, raise_, " - 2. Rk", False)
    part.object(0xD2, "Soll-Temperatur", _TEMPERATURE, 0x8A, 0x32)
    part.object(
        0xD6,
        "Basis-Sollwertverschiebung",
        "Basis-Sollwertverschiebung, EIS 5",
        0x4D,
        0x34,
    )


def _offsets(
    part: _Part,
    rec: Rec,
    fields: tuple[tuple[int, int, int], tuple[int, int, int]],
    text: str,
    circuit: str,
    lower: bool,
) -> None:
    """The setpoint lowered (heating) or raised (cooling) in standby and night mode."""
    for (offset, target, initial), mode in zip(
        fields, ("Standby", "Nacht"), strict=True
    ):
        parameter = text.format(mode, circuit)
        if lower:
            rec[target] = part.bounded(
                signed(part.dm.byte(offset)), -128, 0, initial, parameter
            )
        else:
            rec[target] = part.bounded(part.dm.byte(offset), 0, 127, initial, parameter)


def _functions(ctx: Context, dm: View, parent: int) -> None:
    unit = "Funktionalität"
    rec = ctx.db.create(RecordType.CONTROLLER_FUNCTIONALITY, parent, unit)
    rec[0x1C] = 2
    rec[0x6A] = 1
    rec[0x2C] = 30
    rec[0x24] = ctx.pick(
        unit,
        dm.bits(0x6C, 0, 4),
        {0: 1, 1: 2, 2: 3, 3: 4, 15: 0},
        1,
        "Betriebsmodus nach Reset",
        Text("Convenience operation", "Komfortbetrieb"),
    )
    presence = dm.bits(0x6C, 4, 2)
    if presence == 3:
        presence = 0
        ctx.default(unit, "Anwesenheitserfassung", "Keine")
    rec[0x28] = 1 if presence else 0
    if presence:
        rec[0x30] = presence - 1
        extension = dm.byte(0x6D)
        rec[0x2C] = extension
        rec[0x6A] = extension != 0
        _Part(ctx, dm, unit, rec.handle).object(
            0xB0, "Präsenzobjekt", "Präsenztaster/-melder, EIS 1", 0x54, 0x21
        )


def _outputs(ctx: Context, dm: View, main: Rec) -> None:
    unit = "Stellgrößen- und Status-Ausgabe"
    rec = ctx.db.create(RecordType.CONTROLLER_OUTPUT_STATUS, main.handle, unit)
    rec[0x1C] = 3
    for offset in (0x30, 0x34, 0x40, 0x44, 0x48, 0x4C, 0x50, 0x54):
        rec[offset] = 1
    rec[0x6A] = 1
    part = _Part(ctx, dm, unit, rec.handle)
    rec[0x24] = part.bounded(
        dm.byte(0x61),
        0,
        100,
        3,
        "Automatisches Senden bei Änderung um  (0..100) * 1%; 0 = inaktiv",
    )
    rec[0x28] = dm.byte(0x5F)
    rec[0x2C] = dm.byte(0x60)
    variant, two_circuits, shared = main[0x28], main[0x54], main[0x6B]

    def direction(offset: int, shift: int, *targets: int) -> None:
        # Stored the other way round: 1 is normal, 0 inverted.
        for target in targets:
            rec[target] = 1 - dm.bits(offset, shift, 1)

    single = variant == 2 and not shared
    if variant == 0 or single:
        direction(0x62, 1, 0x30)
    if two_circuits and variant == 0:
        direction(0x8C, 5, 0x40)
    if variant == 1 or single:
        direction(0x62, 0, 0x34)
    if two_circuits and variant == 1:
        direction(0x8C, 4, 0x44)
    if variant == 2 and shared:
        direction(0x62, 1, 0x30, 0x34)
    if variant == 3 or (variant == 5 and not shared):
        direction(0x62, 1, 0x48)
        direction(0x7C, 5, 0x4C)
    if variant == 4 or (variant == 5 and not shared):
        direction(0x62, 0, 0x50)
        direction(0x7C, 4, 0x54)
    if variant == 5 and shared:
        direction(0x62, 1, 0x48, 0x50)
        direction(0x7C, 5, 0x4C, 0x54)
    for variants, shift, target, word, name, function, number in (
        (_HEATING_VARIANTS, 5, 0x6B, 0xB8, "Meldung Heizen", 0x5A, 0x25),
        (_COOLING_VARIANTS, 4, 0x6C, 0xBA, "Meldung Kühlen", 0x5B, 0x26),
    ):
        if variant in variants:
            report = dm.bits(0x56, shift, 1)
            rec[target] = report
            if report:
                part.object(word, name, _REPORT, function, number)
    status = dm.bits(0x55, 4, 4)
    if status >= 3:
        status = 0
        ctx.default(unit, "Status Regler", "Kein Status")
    rec[0x38] = status
    if status == 1:
        part.object(0xB6, "Reglerstatus", "Statusmeldung allgemein", 0x58, 0x24)
    elif status == 2:
        rec[0x3C] = ctx.pick(
            unit,
            dm.bits(0x55, 0, 4),
            {value: value for value in range(8)},
            0,
            "Einzel Status",
            "Komfortbetrieb aktiv",
        )
        part.object(0xB6, "Reglerstatus", "Statusmeldung einzeln, EIS 1", 0x59, 0x24)


def _logic(ctx: Context, dm: View, number: int, parent: int) -> None:
    """Logic controller ``number`` and its four logic gates."""
    unit = "Verknüpfungs-Kontroller"
    rec = ctx.db.create(RecordType.LOGIC_FOLDER, parent, unit)
    rec[0x1C] = number + 4
    for gate in range(1, _GATES + 1):
        start = (gate - 1) * _GATE_SIZE + 4
        if dm.byte(start) == 0xFF:
            raise Failed(f"Logic gate {gate} of logic controller {number} is not set")
        _gate(ctx, dm, unit, start, gate, rec.handle)


def _logic_object(
    ctx: Context, number: int, parent: int, name: str, text: str, function: int
) -> None:
    ctx.objects.create(number, parent, name, text, number - 10, function)


def _gate(
    ctx: Context, dm: View, unit: str, start: int, number: int, parent: int
) -> None:
    rec = ctx.db.create(RecordType.LOGIC_GATE, parent, "Logikgatter")
    rec[0x1C] = number
    inputs = dm.bits(start, 4, 4)
    if not 1 <= inputs <= 8:
        raise Failed(f"Logic gate {number} has {inputs} inputs")
    rec[0x2C] = ctx.pick(
        unit, dm.bits(start, 0, 4), {1: 2, 2: 1, 3: 3}, 2, "Art der Verknüpfung", "ODER"
    )
    lock = dm.word(start + 0x16)
    rec[0x30] = lock != NO_OBJECT
    if lock != NO_OBJECT:
        _logic_object(ctx, lock, rec.handle, "Logikgatter", "Sperrobjekt", 0x19)
    rec[0x34] = dm.bits(start + 2, 2, 1) + 1
    rec[0x3C] = dm.bits(start + 2, 0, 1) + 1
    rec[0x40] = ctx.pick(
        unit, dm.bits(start + 3, 4, 2), {0: 1, 1: 3, 2: 2}, 1, "Filtern", _NO
    )
    rec[0x28] = number
    for index in range(1, inputs + 1):
        entry = ctx.db.create(RecordType.LOGIC_GATE_INPUT, rec.handle, "Eingang")
        entry[0x1C] = index
        entry[0x28] = index
        entry[0x2C] = dm.bits(start + 1, index - 1, 1) + 1
        word = dm.word(start + 4 + 2 * (index - 1))
        _logic_object(ctx, word, entry.handle, "Eingang", "Logikgatter-Eingang", 0x1A)
    output = ctx.db.create(RecordType.LOGIC_GATE_OUTPUT, rec.handle, "Ausgang")
    output[0x1C] = 9
    output[0x28] = 1
    output[0x2C] = dm.bits(start + 2, 1, 1) + 1
    _logic_object(
        ctx,
        dm.word(start + 0x14),
        output.handle,
        "Ausgang",
        "Logikgatter-Ausgang",
        0x1B,
    )
