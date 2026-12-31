"""The texts of the monitor columns: names and building structure from the project, DPT and
value decoding, and the cached cells of each record."""

from __future__ import annotations

import enum
import math
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal
from ipaddress import IPv6Address
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol, cast

from xknx.dpt.dpt import DPTBase, DPTComplex, DPTComplexData
from xknx.dpt.payload import DPTArray, DPTBinary

from xknxeditor.app import local_time
from xknxeditor.app.dpt import lookup_or_make_dpt, transcoder_for
from xknxeditor.app.dpt_formats import BitFormat as BitFormat
from xknxeditor.app.dpt_formats import (
    CompositeFormat,
    SubtypeFormat,
    TypeNames,
    type_name,
)
from xknxeditor.app.dpt_formats import DptFormat as DptFormat
from xknxeditor.app.dpt_formats import EnumFormat as EnumFormat
from xknxeditor.app.dpt_formats import NumberFormat as NumberFormat
from xknxeditor.app.dpt_formats import master_formats as master_formats
from xknxeditor.app.float_format import general_float
from xknxeditor.app.i18n import in_english, shown_locale
from xknxeditor.app.plugins.monitor.frames import (
    MESSAGE_CODE_NAMES,
    FrameInfo,
    ack_name,
    individual_address_text,
)
from xknxeditor.app.plugins.monitor.keys import key_removed, record_without_key
from xknxeditor.app.plugins.monitor.messages import S
from xknxeditor.app.plugins.monitor.raw_reason import RawReason, no_type_reason
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    MonitorRecord,
    RecordKind,
)
from xknxeditor.app.plugins.project.project_items import natural_key
from xknxeditor.app.regional import regional_format
from xknxeditor.app.title_case import field_title, option_text
from xknxeditor.app.value_texts import translated_forced_value, translated_value
from xknxeditor.app.word_search import search_text

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service_mixins.linked_objects import ValueType
    from xknxeditor.proj.core.service import SpaceInfo


@dataclass(frozen=True, slots=True)
class Column:
    key: str
    # Optional columns are hidden until switched on in the header's context menu.
    optional: bool
    # Initial width in pixels at 100 % scaling.
    width: float

    @property
    def label(self) -> str:
        return getattr(S, f"COL_{self.key.upper()}")


COLUMNS: tuple[Column, ...] = (
    Column("number", False, 48),
    Column("time", False, 54),
    Column("date", False, 84),
    Column("service", False, 60),
    Column("type_short", True, 46),
    Column("flags", False, 36),
    Column("prio", False, 48),
    Column("source_address", False, 56),
    Column("source_name", False, 160),
    Column("destination_address", False, 63),
    Column("destination_name", False, 181),
    Column("building_function", False, 80),
    Column("building_part", False, 80),
    Column("hop_count", False, 30),
    Column("type", False, 127),
    Column("dpt", False, 130),
    Column("info", False, 103),
    Column("iack", True, 40),
    Column("raw_data", True, 220),
    Column("raw_value", True, 90),
    Column("message_code", True, 80),
    Column("repeated", True, 50),
    Column("security", True, 50),
    Column("frame_format", True, 70),
    Column("system_broadcast", True, 60),
    Column("interface", True, 160),
    Column("medium_info", True, 80),
    Column("source_description", True, 160),
    Column("destination_description", True, 160),
)
COLUMN_INDEX = {column.key: index for index, column in enumerate(COLUMNS)}
# The columns of a printout, in this order.
PRINT_COLUMNS = tuple(
    index for index, column in enumerate(COLUMNS) if not column.optional
)
PRINT_WEIGHTS = (
    3.2,
    6.0,
    5.5,
    4.5,
    2.8,
    3.4,
    5.0,
    11.0,
    5.4,
    11.0,
    6.5,
    6.5,
    2.6,
    8.5,
    8.5,
    12.0,
)


# --- project index ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GroupAddressEntry:
    address: str
    name: str
    # The type the address itself has: only this one is taken for sending.
    dpt: str | None = None
    building_part: str = ""
    building_function: str = ""
    description: str = ""
    # Without one, the type all linked group objects have: for showing values.
    object_dpt: str | None = None
    # Without either, whether the linked group objects have different types.
    objects_differ: bool = False

    @property
    def value_dpt(self) -> str | None:
        """The type the values of the address are shown in."""
        return self.dpt or self.object_dpt


@dataclass(frozen=True, slots=True)
class DeviceEntry:
    name: str
    building_part: str = ""
    description: str = ""


# Value texts of common 1-bit types when the master data is not available.
_BIT_TEXTS = {
    1: ("Off", "On"),
    2: ("False", "True"),
    3: ("Disable", "Enable"),
    5: ("No alarm", "Alarm"),
    8: ("Up", "Down"),
    9: ("Open", "Close"),
    10: ("Stop", "Start"),
    11: ("Inactive", "Active"),
    19: ("Closed", "Open"),
}
# Scaled 8-bit types when the master data is not available.
_SCALED = {
    (5, 1): NumberFormat("%", 100 / 255),
    (5, 3): NumberFormat("°", 360 / 255),
}
# Fraction digits of float types.
_FLOAT_DIGITS = {9: 2, 14: 3}


# How many bits each part of a group address has, by the number of parts.
_GROUP_ADDRESS_BITS = {3: (5, 3, 8), 2: (5, 11), 1: (16,)}


@dataclass(slots=True)
class ProjectIndex:
    """What the monitor shows about the project's addresses; rebuilt when the project changes."""

    revision: object = None
    group_addresses: dict[int, GroupAddressEntry] = field(
        default_factory=dict[int, GroupAddressEntry]
    )
    devices: dict[int, DeviceEntry] = field(default_factory=dict[int, DeviceEntry])
    # Formats a group address of the project's style; ``None`` = three levels.
    ga_style: Any = None
    formats: dict[str, DptFormat] = field(default_factory=dict[str, DptFormat])
    decimal: str = ","
    # The names of the data point types by token, for those shown in another language.
    type_names: Mapping[str, str] = field(default_factory=dict[str, str])
    # Whether this is a project, which can also be one without group addresses.
    project_open: bool = False

    def group_address_text(self, raw: int) -> str:
        entry = self.group_addresses.get(raw)
        if entry is not None:
            return entry.address
        if self.ga_style is not None:
            from xknxeditor.proj.core.addressing import format_ga

            return format_ga(raw, self.ga_style)
        return f"{raw >> 11}/{(raw >> 8) & 0x07}/{raw & 0xFF}"

    def group_address_raw(self, text: str) -> int | None:
        """The 16 bits of a group address in any of the three styles, whichever the project
        uses; ``None`` when ``text`` is no group address, also when a part is too large."""
        text = text.strip()
        for raw, entry in self.group_addresses.items():
            if entry.address == text:
                return raw
        parts = [part.strip() for part in text.split("/")]
        bits = _GROUP_ADDRESS_BITS.get(len(parts))
        # Only plain digits: int() also takes "-1", "+1" and "1_0".
        if bits is None or not all(p.isascii() and p.isdigit() for p in parts):
            return None
        raw = 0
        for part, size in zip(parts, bits, strict=True):
            # Not cut off: "1/1/300" would become another address. The length first, as int()
            # refuses thousands of digits.
            digits = part.lstrip("0") or "0"
            if len(digits) > 5 or (number := int(digits)) >= 1 << size:
                return None
            raw = raw << size | number
        return raw or None  # 0/0/0 is the broadcast address


class _GroupAddressLike(Protocol):
    @property
    def id(self) -> int: ...
    @property
    def address(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def datapoint_type(self) -> str | None: ...
    @property
    def raw(self) -> int: ...
    @property
    def description(self) -> str: ...


class _DeviceLike(Protocol):
    @property
    def node_id(self) -> int: ...
    @property
    def individual_address(self) -> str: ...
    @property
    def display_name(self) -> str: ...


def build_index(
    *,
    revision: object,
    group_addresses: Iterable[_GroupAddressLike],
    devices: Iterable[_DeviceLike],
    spaces: Sequence[SpaceInfo],
    ga_style: Any = None,
    formats: dict[str, DptFormat] | None = None,
    decimal: str = ",",
    type_names: Mapping[str, str] | None = None,
    value_types: Mapping[int, ValueType] | None = None,
    differing: Collection[int] = (),
    project_open: bool = False,
) -> ProjectIndex:
    """Index the project's group addresses and devices with their building part and function.
    ``value_types``: see ``ProjectService.value_types``; ``differing``: the ids of
    ``ProjectService.addresses_with_differing_objects``.
    ``type_names`` are those of ``shown_master_names``; without them the types are in English."""
    ga_place: dict[int, tuple[str, str]] = {}
    device_place: dict[int, str] = {}

    def walk(nodes: Sequence[SpaceInfo]) -> None:
        for space in nodes:
            for function in space.functions:
                for link in function.group_addresses:
                    ga_place.setdefault(
                        link.group_address_id, (space.name, function.name)
                    )
            for device in space.devices:
                device_place.setdefault(device.id, space.name)
            walk(space.children)

    walk(spaces)
    gas: dict[int, GroupAddressEntry] = {}
    for ga in group_addresses:
        part, function = ga_place.get(ga.id, ("", ""))
        shown = value_types.get(ga.id) if value_types else None
        gas[ga.raw] = GroupAddressEntry(
            address=ga.address,
            name=ga.name,
            dpt=ga.datapoint_type,
            building_part=part,
            building_function=function,
            description=ga.description,
            object_dpt=shown.token if shown and shown.from_objects else None,
            objects_differ=ga.id in differing,
        )
    entries: dict[int, DeviceEntry] = {}
    for device in devices:
        raw = parse_individual_address(device.individual_address)
        if raw is None or raw in entries:
            continue
        entries[raw] = DeviceEntry(
            name=device.display_name,
            building_part=device_place.get(device.node_id, ""),
            # Devices whose application could not be loaded have no description.
            description=str(getattr(device, "description", "")),
        )
    return ProjectIndex(
        revision=revision,
        group_addresses=gas,
        devices=entries,
        ga_style=ga_style,
        formats=formats or {},
        decimal=decimal,
        type_names=type_names or {},
        project_open=project_open,
    )


def parse_individual_address(text: str | None) -> int | None:
    try:
        area, line, number = (int(part) for part in (text or "").split("."))
    except ValueError:
        return None
    return (area & 0x0F) << 12 | (line & 0x0F) << 8 | number & 0xFF


# --- DPT and values --------------------------------------------------------------------------


def dpt_numbers(token: str | None) -> tuple[int, int | None] | None:
    """``(main, sub)`` of ``DPST-5-1`` / ``DPT-5`` / ``5.001``; ``sub`` is ``None`` without one."""
    if not token:
        return None
    try:
        if token.startswith("DPST-"):
            _, main, sub = token.split("-")[:3]
            return int(main), int(sub)
        if token.startswith("DPT-"):
            return int(token.split("-")[1]), None
        if "." in token:
            main, sub = token.split(".")[:2]
            return int(main), int(sub)
        return int(token), None
    except ValueError:
        return None


def dpt_code(token: str | None) -> str:
    """The number of a DPT as people write it, e.g. ``1.001``, ``5.xxx`` for a main type."""
    numbers = dpt_numbers(token)
    if numbers is None:
        return ""
    main, sub = numbers
    return f"{main}.xxx" if sub is None else f"{main}.{sub:03d}"


def dpt_text(token: str | None, names: Mapping[str, str] | None = None) -> str:
    """Number and name of a DPT, e.g. ``1.001 Switch``; in the language of ``names`` where they
    have a translation, and with their English name for a type xknx does not know."""
    numbers = dpt_numbers(token)
    if numbers is None:
        return ""
    main, sub = numbers
    if sub is None:
        dpt = lookup_or_make_dpt(str(main))
        return f"{dpt_code(token)} {type_name(dpt, names or {})}".strip()
    dpt = lookup_or_make_dpt(f"{main}.{sub}")
    return f"{dpt.code} {type_name(dpt, names or {})}".strip()


def type_origin_text(text: str, *, from_objects: bool) -> str:
    """The type ``text`` as it is, or marked as that of the linked group objects."""
    return S.TYPE_FROM_OBJECTS.format(type=text) if from_objects and text else text


def raw_value_text(payload: Any) -> str:
    """``$XX`` for values of up to one octet, space-separated hex octets otherwise."""
    value = getattr(payload, "value", None)
    if isinstance(value, int):
        return f"${value:02X}"
    if isinstance(value, (tuple, list, bytes, bytearray)):
        octets = [int(octet) & 0xFF for octet in cast("Sequence[Any]", value)]
        if len(octets) == 1:
            return f"${octets[0]:02X}"
        return " ".join(f"{octet:02X}" for octet in octets)
    return ""


def hex_text(data: bytes) -> str:
    if len(data) == 1:
        return f"${data[0]:02X}"
    return " ".join(f"{octet:02X}" for octet in data)


def format_number(value: float, digits: int | None, decimal: str) -> str:
    if not math.isfinite(value):
        return str(value)
    # "z": no "-0.00" for a value rounded to zero.
    text = f"{value:z.{digits}f}" if digits is not None else general_float(value)
    return text.replace(".", decimal)


def with_unit(text: str, unit: str) -> str:
    if not unit:
        return text
    return f"{text}{unit}" if unit.startswith("%") else f"{text} {unit}"


def decoded_value_text(
    payload: Any,
    token: str | None,
    formats: Mapping[str, DptFormat] | None = None,
    decimal: str = ",",
) -> str:
    """The value of ``payload`` in its DPT, with unit; empty when it cannot be decoded."""
    return with_unit(*decoded_value(payload, token, formats or {}, decimal))


def group_value_text(
    payload: Any,
    token: str | None,
    formats: Mapping[str, DptFormat] | None = None,
    decimal: str = ",",
) -> str:
    """The value of ``payload`` as every window shows it: decoded with its unit, or the raw octets
    in hex when it is not a value of the DPT."""
    text = decoded_value_text(payload, token, formats, decimal)
    return text or raw_value_text(payload)


class DecodedValue(NamedTuple):
    """A value in its DPT, or why it has none (``reason``). ``unit`` is empty when there is none;
    the fields of a compound type have theirs in the text."""

    text: str
    unit: str = ""
    reason: RawReason | None = None


def decoded_value(
    payload: Any, token: str | None, formats: Mapping[str, DptFormat], decimal: str
) -> tuple[str, str]:
    """The text and the unit of :func:`explained_value`; both are empty when the value cannot be
    decoded."""
    value = explained_value(payload, token, formats, decimal)
    return value.text, value.unit


def explained_value(
    payload: Any, token: str | None, formats: Mapping[str, DptFormat], decimal: str
) -> DecodedValue:
    """The value of ``payload`` in its DPT, or the reason why it is none. An empty text without a
    reason is the value itself, as of a text type."""
    numbers = dpt_numbers(token)
    if numbers is None:
        return DecodedValue("", reason=RawReason.NO_TYPE)
    main, sub = numbers
    if sub is None:
        sub = _written_subtype(main, formats)
    fmt = formats.get(f"DPST-{main}-{sub}") if sub is not None else None
    if fmt is None and sub is not None:
        fmt = _SCALED.get((main, sub))
    transcoder = transcoder_for(
        f"DPST-{main}-{sub}" if sub is not None else f"DPT-{main}"
    )
    if not _fits(payload, transcoder, fmt):
        return DecodedValue("", reason=RawReason.WRONG_LENGTH)
    raw = getattr(payload, "value", None)
    if main == 285 and isinstance(raw, tuple):
        # KNX sends the address in network byte order.
        octets = bytes(cast("tuple[int, ...]", raw))
        if len(octets) != 16:
            return DecodedValue("", reason=RawReason.WRONG_LENGTH)
        return DecodedValue(str(IPv6Address(octets)))
    raw_int = _payload_int(raw)
    if (
        main in (1, 20)
        and raw_int is not None
        and (fmt is not None or transcoder is not None)
        and (text := translated_value(main, sub, raw_int)) is not None
    ):
        return DecodedValue(text)
    if isinstance(fmt, BitFormat) and raw_int is not None:
        return DecodedValue(fmt.set if raw_int & 0x01 else fmt.cleared)
    if isinstance(fmt, EnumFormat) and raw_int is not None:
        return DecodedValue(fmt.texts.get(raw_int, str(raw_int)))
    if (
        isinstance(fmt, NumberFormat)
        and fmt.coefficient is not None
        and raw_int is not None
    ):
        if fmt.signed and isinstance(raw, tuple):
            bits = 8 * len(cast("tuple[int, ...]", raw))
            raw_int -= (raw_int >> (bits - 1)) << bits
        digits = 2 if fmt.coefficient < 0.1 else 1
        return DecodedValue(
            format_number(raw_int * fmt.coefficient, digits, decimal), fmt.unit
        )
    if isinstance(fmt, CompositeFormat) and (
        transcoder is None or transcoder.dpt_sub_number != sub
    ):
        # A type of several fields xknx does not know: not to be read as its main type.
        used = [item for item in fmt.fields if item.kind != "reserved"]
        if len(used) > 1:
            text = _composite_text(payload, fmt, decimal)
            return DecodedValue(text, reason=None if text else RawReason.NOT_SUPPORTED)
    if transcoder is None:
        return DecodedValue("", reason=RawReason.NOT_SUPPORTED)
    try:
        value = transcoder.from_knx(payload)
    except Exception:
        return DecodedValue("", reason=RawReason.NOT_VALID)
    if isinstance(value, DPTComplexData):
        data = value.as_dict()
        if main == 2:
            return DecodedValue(
                _forced_text(sub, data, bool((raw_int or 0) & 0x01), fmt)
            )
        return DecodedValue(_compound_text(main, sub, data, decimal))
    unit = (fmt.unit if isinstance(fmt, NumberFormat) else "") or (
        transcoder.unit or ""
    )
    if isinstance(value, bool):
        cleared, set_ = (
            _BIT_TEXTS.get(sub or 0, ("0", "1")) if main == 1 else ("0", "1")
        )
        return DecodedValue(set_ if value else cleared)
    if isinstance(value, int):
        return DecodedValue(str(value), unit)
    if isinstance(value, float):
        return DecodedValue(
            format_number(value, _FLOAT_DIGITS.get(main), decimal), unit
        )
    if isinstance(value, enum.Enum):
        return DecodedValue(str(value.name).replace("_", " ").title())
    # Anything else has no text a person can read: its raw octets are shown.
    if isinstance(value, str):
        return DecodedValue(value)
    return DecodedValue("", reason=RawReason.NOT_SUPPORTED)


# Orders the values of one type: whether it has no number, the number, the text, the octets.
type ValueOrder = tuple[bool, float, tuple[tuple[int, int, str], ...], tuple[int, ...]]


def value_order(
    payload: Any, token: str | None, formats: Mapping[str, DptFormat]
) -> tuple[bool, int, int, ValueOrder]:
    """What a table of values is sorted by: values of the same type stand together and are ordered
    by their number (or date, or text); those shown as raw octets come after all others."""
    raw = getattr(payload, "value", None)
    octets = (
        tuple(int(octet) for octet in cast("Sequence[int]", raw))
        if isinstance(raw, tuple | list | bytes)
        else (int(raw or 0),)
    )
    numbers = dpt_numbers(token)
    if (
        numbers is None
        or explained_value(payload, token, formats, ".").reason is not None
    ):
        return True, 0, 0, (True, 0.0, (), octets)
    main, sub = numbers
    place = (False, main, -1 if sub is None else sub)
    if sub is None:
        sub = _written_subtype(main, formats)
    if main == 11 and len(octets) == 3:
        day, month, year = octets
        return *place, (True, 0.0, (), (year + 100 * (year < 90), month, day))
    fmt = formats.get(f"DPST-{main}-{sub}") if sub is not None else None
    raw_int = _payload_int(raw)
    if (
        isinstance(fmt, NumberFormat)
        and fmt.coefficient is not None
        and raw_int is not None
    ):
        if fmt.signed and isinstance(raw, tuple):
            bits = 8 * len(octets)
            raw_int -= (raw_int >> (bits - 1)) << bits
        return *place, (False, raw_int * fmt.coefficient, (), octets)
    transcoder = transcoder_for(
        f"DPST-{main}-{sub}" if sub is not None else f"DPT-{main}"
    )
    try:
        value = transcoder.from_knx(payload) if transcoder is not None else None
    except Exception:
        # A type of several fields that only its main type is known of.
        value = None
    if isinstance(value, str):
        return *place, (True, 0.0, tuple(natural_key(value)), octets)
    if isinstance(value, int | float) and not math.isnan(value):
        # The octets tell values apart that xknx rounds to the same number.
        return *place, (False, value, (), octets)
    return *place, (True, 0.0, (), octets)


def _written_subtype(main: int, formats: Mapping[str, DptFormat]) -> int | None:
    """The subtype the values of a compound main type (``DPT-10``) are written in, None for a
    simple type and one with several layouts. Main type 1 too has the one its values are entered
    in (On and Off), so that both have the same words."""
    fmt = formats.get(f"DPT-{main}")
    numbers = dpt_numbers(fmt.subtype) if isinstance(fmt, SubtypeFormat) else None
    if main == 1:
        return numbers[1] if numbers is not None else None
    sub = numbers[1] if numbers is not None else _MAIN_SUBTYPES.get(main)
    if sub is None:
        return None
    transcoder = transcoder_for(f"DPST-{main}-{sub}")
    compound = transcoder is not None and issubclass(transcoder, DPTComplex)
    return sub if compound else None


def _format_width(fmt: DptFormat | None) -> int:
    """How many bits a value of the format has, 0 when not known."""
    if isinstance(fmt, BitFormat):
        return 1
    if isinstance(fmt, EnumFormat | NumberFormat):
        return fmt.width
    if isinstance(fmt, CompositeFormat):
        return sum(item.width for item in fmt.fields)
    return 0


def _fits(
    payload: Any, transcoder: type[DPTBase] | None, fmt: DptFormat | None
) -> bool:
    """Whether ``payload`` has the length of its type, as far as that is known."""
    if transcoder is not None:
        try:
            transcoder.validate_payload(payload)
        except Exception:
            return False
        return True
    width = _format_width(fmt)
    if not width:
        return True
    if isinstance(payload, DPTBinary):
        return width <= 6 and payload.value < 1 << width
    return isinstance(payload, DPTArray) and 8 * len(payload.value) == width


def _width(token: str | None, formats: Mapping[str, DptFormat]) -> int:
    """How many bits a value of a type has, 0 when not known."""
    numbers = dpt_numbers(token)
    if numbers is None:
        return 0
    main, sub = numbers
    if main == 285:
        return 128
    if sub is None:
        sub = _written_subtype(main, formats)
    transcoder = transcoder_for(
        f"DPST-{main}-{sub}" if sub is not None else f"DPT-{main}"
    )
    if transcoder is not None:
        octets = transcoder.payload_type is DPTArray
        return transcoder.payload_length * (8 if octets else 1)
    fmt = formats.get(f"DPST-{main}-{sub}") if sub is not None else None
    return _format_width(fmt)


def _length_text(payload: Any, width: int) -> str:
    """``Wrong length: 3 bytes received, 2 bytes needed`` for a value of ``width`` bits."""
    small = 0 < width <= 6
    if isinstance(payload, DPTArray):
        received = S.count_bytes(len(payload.value))
    elif small:
        # As many as the value takes: it does not tell with how many it was sent.
        received = S.count_bits(int(payload.value).bit_length())
    else:
        received = S.LENGTH_SMALL
    needed = S.count_bits(width) if small else S.count_bytes(width // 8)
    return S.REASON_WRONG_LENGTH.format(received=received, needed=needed)


def _payload_int(raw: Any) -> int | None:
    if isinstance(raw, int):
        return raw
    if isinstance(raw, tuple) and 0 < len(cast("tuple[Any, ...]", raw)) <= 4:
        number = 0
        for octet in cast("tuple[int, ...]", raw):
            number = number << 8 | (int(octet) & 0xFF)
        return number
    return None


# --- compound values -------------------------------------------------------------------------

# How a compound main type is written without the master data.
_MAIN_SUBTYPES = {2: 1, 3: 7, 10: 1, 11: 1, 18: 1, 19: 1, 232: 600, 251: 600}
_FIELD_SEPARATOR = "; "
# Units of the fields of xknx's compound types, which only names them in its documentation.
_FIELD_UNITS = {
    **dict.fromkeys(
        (
            "relative_power",
            "power_reduction",
            "relative_demand",
            "position",
            "lighting_level",
            "percent",
            "height_position",
            "slats_position",
            "probability",
        ),
        "%",
    ),
    **dict.fromkeys(("delay_time", "duration_test_discharge_time"), "min"),
    **dict.fromkeys(("fade_time", "test_execution_time"), "s"),
    **dict.fromkeys(
        (
            "automated_test_interval",
            "lamp_emergency_time",
            "lamp_total_operation_time",
        ),
        "h",
    ),
    "time_period": "ms",
    "color_temperature": "K",
    "energy": "Wh",
    "longitude": "°",
    "latitude": "°",
}
# The unit of all numbers of a type, by main type.
_TEMPERATURES = (222, 275)
# The unit of the forecast values (273.x), by subtype.
_FORECAST_UNITS = {
    1: "°C",
    2: "m/s",
    3: "%",
    4: "g/m³",
    5: "ppm",
    6: "μg/m³",
    7: "W/m²",
}
# Fraction digits of the fields with a fraction, 2 for any other.
_FIELD_DIGITS = {
    "x_axis": 5,
    "y_axis": 5,
    "longitude": 5,
    "latitude": 5,
    "fade_time": 1,
}
# The units of a metering value (229.001).
_METERING_UNITS = {
    "energy_wh": "Wh",
    "energy_j": "J",
    "volume_m3": "m³",
    "mass_kg": "kg",
    "power_w": "W",
    "power_j_per_h": "J/h",
    "volume_flow_m3_per_h": "m³/h",
    "volume_flow_m3_per_min": "m³/min",
    "volume_flow_m3_per_s": "m³/s",
    "mass_flow_kg_per_h": "kg/h",
}


def _compound_text(
    main: int,
    sub: int | None,
    data: Mapping[str, Any],
    decimal: str,
) -> str:
    """The fields ``data`` of a compound value (see :func:`xknxeditor.app.dpt_fields.decode_fields`):
    in the short form of the common types, else each with its name and unit."""
    match main:
        case 3:
            return _step_text(data, decimal)
        case 10:
            moment = time(data["hour"], data["minutes"], data["seconds"])
            return _joined(S.weekday(data["day"]), local_time.time_text(moment))
        case 11:
            return _date_part(data)
        case 18:
            text = S.VALUE_LEARN_SCENE if data["learn"] else S.VALUE_SCENE
            return text.format(number=data["scene_number"])
        case 19:
            return _date_time_text(data)
        case 232 | 251:
            colors = (
                f"{name[0].upper()} {value}"
                for name, value in data.items()
                if value is not None
            )
            return ", ".join(colors) or S.VALUE_NOT_VALID
        case _:
            return _fields_text(main, sub, data, decimal)


def _joined(*parts: str) -> str:
    return ", ".join(part for part in parts if part)


def _forced_text(
    sub: int | None, data: Mapping[str, Any], on: bool, fmt: DptFormat | None
) -> str:
    """A value with priority (2.x); without control its value bit means nothing."""
    if not data["control"]:
        return S.VALUE_NOT_FORCED
    translated = translated_forced_value(sub, on)
    if translated is not None:
        text = translated
    elif isinstance(fmt, CompositeFormat) and len(fmt.fields) == 2:
        text = fmt.fields[1].set if on else fmt.fields[1].cleared
    elif sub in _BIT_TEXTS:
        # 2.001 to 2.012 are 1.001 to 1.012 with priority.
        text = _BIT_TEXTS[sub][on]
    else:
        text = option_text(data["value"])
    return S.VALUE_FORCED.format(value=text)


def _step_text(data: Mapping[str, Any], decimal: str) -> str:
    """A dimming or blind step (3.x): which way, and the part of the range it covers."""
    code = int(data["step_code"])
    if not code:
        return S.VALUE_STOP
    step = with_unit(format_number(round(100 / 2 ** (code - 1), 2), None, decimal), "%")
    return f"{S.direction(data['control'])} {step}"


def _date_part(data: Mapping[str, Any]) -> str:
    """The date of ``data`` in the regional format, or what is valid of it."""
    year, month, day = data["year"], data["month"], data["day"]
    if month is None or day is None:
        return "" if year is None else str(year)
    # Without a year, a leap year: February 29 is a date too.
    stored = f"{2000 if year is None else year:04d}-{month:02d}-{day:02d}"
    return local_time.format_date(stored, year is not None, regional_format())


def _date_time_text(data: Mapping[str, Any]) -> str:
    """Date and time (19.001) without the parts that are not valid."""
    clock = ""
    if data["hour"] == 24:  # the end of the day, which Python's time does not know
        clock = "24:00:00"
    elif data["hour"] is not None:
        clock = local_time.time_text(
            time(data["hour"], data["minutes"], data["seconds"])
        )
    moment = " ".join(part for part in (_date_part(data), clock) if part)
    text = _joined(S.weekday(data["day_of_week"]), moment) or S.VALUE_NOT_VALID
    return _joined(text, S.VALUE_FAULT if data["fault"] else "")


def _fields_text(
    main: int, sub: int | None, data: Mapping[str, Any], decimal: str
) -> str:
    """``Comfort: 21,00 °C; Standby: Not valid``: the fields of any other compound type."""
    parts: list[str] = []
    for name, value in data.items():
        if main == 229 and name in ("unit", "exponent"):
            continue  # shown with the counter value
        if main == 229 and name == "counter_value":
            number = Decimal(value).scaleb(data["exponent"])
            text = with_unit(
                f"{number:f}".replace(".", decimal),
                _METERING_UNITS.get(data["unit"], ""),
            )
        elif value is None:
            text = S.VALUE_NOT_VALID
        elif isinstance(value, bool):
            text = S.YES if value else S.NO
        elif isinstance(value, int | float):
            unit = _FIELD_UNITS.get(name, "")
            if main in _TEMPERATURES:
                unit = "°C"
            elif main == 273 and name.endswith("_value"):
                unit = _FORECAST_UNITS.get(sub or 0, "")
            if isinstance(value, float):
                digits = _FIELD_DIGITS.get(name, 2)
                text = with_unit(format_number(value, digits, decimal), unit)
            else:
                text = with_unit(str(value), unit)
        else:
            text = option_text(str(value))
        parts.append(f"{field_title(name)}: {text}")
    return _FIELD_SEPARATOR.join(parts)


def _composite_text(payload: Any, fmt: CompositeFormat, decimal: str) -> str:
    """The fields of a type only the master data describes (6.020), in the form of
    :func:`_fields_text`; empty when it has one that cannot be read."""
    raw = getattr(payload, "value", None)
    if isinstance(raw, tuple):
        number = int.from_bytes(bytes(cast("tuple[int, ...]", raw)), "big")
    elif isinstance(raw, int):
        number = raw
    else:
        return ""
    rest = sum(item.width for item in fmt.fields)
    parts: list[str] = []
    for item in fmt.fields:
        rest -= item.width
        value = number >> rest & ((1 << item.width) - 1)
        if item.kind == "reserved":
            continue
        if item.kind == "bit":
            text = option_text(item.set if value else item.cleared)
        elif item.kind == "enum":
            text = option_text(dict(item.texts).get(value, str(value)))
        elif item.kind in ("unsigned", "signed"):
            if item.kind == "signed":
                value -= (value >> (item.width - 1)) << item.width
            shown = value * (item.coefficient or 1) + (item.offset or 0)
            digits = None if isinstance(shown, int) or shown.is_integer() else 2
            text = with_unit(format_number(shown, digits, decimal), item.unit)
        else:
            return ""
        parts.append(f"{field_title(item.name)}: {text}" if item.name else text)
    return _FIELD_SEPARATOR.join(parts)


def _undecrypted(frame: FrameInfo) -> bool:
    """A KNX Data Secure telegram of a group address that could not be read."""
    return frame.group_value and frame.data_secure and not frame.decrypted


def _with_reason(raw: str, reason: str) -> str:
    return f"{raw} – {reason}" if raw else reason  # noqa: RUF001


def _telegram_value(
    frame: FrameInfo, index: ProjectIndex
) -> tuple[str, RawReason | None]:
    """Decoded value of a group telegram, e.g. ``On``, or its raw octets with the reason when it
    can't be decoded; the APDU data of other services."""
    payload = frame.value_payload
    if payload is None:
        if frame.is_group_value_service or not frame.apdu_data:
            return "", None
        text = hex_text(frame.apdu_data)
        if index.project_open and _undecrypted(frame):
            return _with_reason(
                text, S.reason(RawReason.ENCRYPTED)
            ), RawReason.ENCRYPTED
        return text, None
    entry = index.group_addresses.get(frame.destination or 0) if frame.group else None
    token = entry.value_dpt if entry is not None else None
    value = explained_value(payload, token, index.formats, index.decimal)
    if value.text:
        return with_unit(value.text, value.unit), None
    raw = raw_value_text(payload)
    if value.reason is None or not index.project_open:
        return raw, None
    match value.reason:
        case RawReason.WRONG_LENGTH:
            text = _length_text(payload, _width(token, index.formats))
            return _with_reason(raw, text), value.reason
        case RawReason.NO_TYPE:
            reason = no_type_reason(
                project_open=frame.group,
                in_project=entry is not None,
                objects_differ=entry is not None and entry.objects_differ,
            )
        case _:
            reason = value.reason
    return (_with_reason(raw, S.reason(reason)) if reason else raw), reason


# --- cells -----------------------------------------------------------------------------------


def time_text(ticks: int) -> str:
    """Local time of day in the regional time format with milliseconds, e.g. ``19:41:18,824``."""
    seconds, fraction = divmod(ticks, TICKS_PER_SECOND)
    moment = datetime.fromtimestamp(seconds).replace(microsecond=fraction // 10)
    return local_time.time_text(moment, millis=True)


def date_text(ticks: int) -> str:
    """Local date in the regional short date format, e.g. ``12.10.2026``."""
    return local_time.date_text(datetime.fromtimestamp(ticks // TICKS_PER_SECOND))


def sample_text(key: str) -> str | None:
    """The widest text of the time or date column (``key``); None for other columns."""
    if key == "time":
        return local_time.time_text(local_time.WIDEST, millis=True)
    if key == "date":
        return local_time.date_text(local_time.WIDEST)
    return None


def medium_info_text(raw: bytes) -> str:
    """The PL or RF medium information of a cEMI frame's additional information."""
    if len(raw) < 2 or not raw[1]:
        return ""
    info = raw[2 : 2 + raw[1]]
    position = 0
    while position + 2 <= len(info):
        kind, length = info[position], info[position + 1]
        data = info[position + 2 : position + 2 + length]
        if kind in (0x01, 0x02):
            return data.hex(" ").upper()
        position += 2 + length
    return ""


def priority_text(priority: int | None) -> str:
    if priority is None:
        return ""
    return (S.PRIO_SYSTEM, S.PRIO_NORMAL, S.PRIO_URGENT, S.PRIO_LOW)[priority]


def short_type_name(name: str) -> str:
    """A compact service name, e.g. ``GroupValueWrite`` -> ``Write``."""
    return name[len("GroupValue") :] if name.startswith("GroupValue") else name


def format_cells(record: MonitorRecord, index: ProjectIndex) -> tuple[str, ...]:
    """The texts of all columns for ``record``, in :data:`COLUMNS` order."""
    return _cells_and_reason(record, index)[0]


def raw_reason(record: MonitorRecord, index: ProjectIndex) -> RawReason | None:
    """Why the value of ``record`` is shown raw; None for a decoded one and for other records."""
    return _cells_and_reason(record, index)[1]


def _cells_and_reason(
    record: MonitorRecord, index: ProjectIndex
) -> tuple[tuple[str, ...], RawReason | None]:
    idx = COLUMN_INDEX
    cells = [""] * len(COLUMNS)
    cells[idx["number"]] = str(record.number)
    cells[idx["time"]] = time_text(record.ticks)
    cells[idx["date"]] = date_text(record.ticks)
    kind = record.kind
    if kind is RecordKind.START:
        cells[idx["service"]] = S.ROW_START
        connection = record.connection_name or _option(
            record.connection_options, "Name"
        )
        cells[idx["info"]] = S.INFO_STARTED.format(
            host=record.host, connection=connection, mode=record.mode.value
        )
        return tuple(cells), None
    if kind is RecordKind.STOP:
        cells[idx["service"]] = S.ROW_STOP
        cells[idx["info"]] = S.INFO_STOPPED
        return tuple(cells), None
    if kind is RecordKind.CONNECTION_ESTABLISHED:
        cells[idx["service"]] = S.ROW_CONNECTION
        cells[idx["info"]] = S.INFO_ESTABLISHED
        return tuple(cells), None
    if kind is RecordKind.CONNECTION_LOST:
        cells[idx["service"]] = S.ROW_CONNECTION
        cells[idx["info"]] = S.INFO_LOST
        return tuple(cells), None
    if kind is RecordKind.COMMENT:
        cells[idx["service"]] = S.ROW_COMMENT
        cells[idx["info"]] = record.text
        return tuple(cells), None
    if not record.raw:
        cells[idx["service"]] = S.ROW_INVALID_FRAME
        return tuple(cells), None
    cells[idx["service"]] = S.ROW_FROM_BUS if record.from_bus else S.ROW_TO_BUS
    cells[idx["interface"]] = record.connection_name
    cells[idx["medium_info"]] = medium_info_text(record.raw)
    cells[idx["raw_data"]] = record.raw.hex(" ").upper()
    cells[idx["message_code"]] = MESSAGE_CODE_NAMES.get(
        record.raw[0], f"${record.raw[0]:02X}"
    )
    if record.iack is not None:
        cells[idx["iack"]] = ack_name(record.iack)
    frame = record.frame
    if frame is None:
        # Not a frame the editor sends, so it was received; the message code tells which.
        cells[idx["service"]] = S.ROW_FROM_BUS
        return tuple(cells), None
    if frame.rf is not None and not cells[idx["medium_info"]]:
        # A KNX RF frame of the bus monitor: its RF fields, as an RF medium information
        cells[idx["medium_info"]] = frame.rf.medium_info.hex(" ").upper()
    if frame.malformed or frame.checksum_error:
        cells[idx["service"]] = S.ROW_INVALID_FRAME
    cells[idx["flags"]] = frame.link_flags
    cells[idx["type"]] = frame.type_name
    cells[idx["type_short"]] = short_type_name(frame.type_name)
    if not frame.is_data:
        return tuple(cells), None
    cells[idx["prio"]] = priority_text(frame.priority)
    source = frame.source or 0
    cells[idx["source_address"]] = individual_address_text(source)
    device = index.devices.get(source)
    if device is not None:
        cells[idx["source_name"]] = device.name
        cells[idx["source_description"]] = device.description
    destination = frame.destination or 0
    dpt: str | None = None
    from_objects = False
    if frame.group:
        cells[idx["destination_address"]] = index.group_address_text(destination)
        entry = index.group_addresses.get(destination)
        if entry is not None:
            cells[idx["destination_name"]] = entry.name
            cells[idx["building_function"]] = entry.building_function
            cells[idx["building_part"]] = entry.building_part
            cells[idx["destination_description"]] = entry.description
            dpt = entry.value_dpt
            from_objects = not entry.dpt
    else:
        cells[idx["destination_address"]] = individual_address_text(destination)
        target = index.devices.get(destination)
        if target is not None:
            cells[idx["destination_name"]] = target.name
            cells[idx["building_part"]] = target.building_part
            cells[idx["destination_description"]] = target.description
    cells[idx["hop_count"]] = str(frame.hop_count)
    if frame.value_payload is not None:
        cells[idx["dpt"]] = type_origin_text(
            dpt_text(dpt, index.type_names), from_objects=from_objects
        )
        cells[idx["raw_value"]] = raw_value_text(frame.value_payload)
    info, reason = _telegram_value(frame, index)
    cells[idx["info"]] = (
        S.INFO_KEY_REMOVED.format(data=info) if key_removed(record.raw) else info
    )
    if frame.repeated:
        cells[idx["repeated"]] = S.YES
    if frame.data_secure:
        cells[idx["security"]] = S.YES
    cells[idx["frame_format"]] = (
        S.FRAME_STANDARD if frame.standard_frame else S.FRAME_EXTENDED
    )
    if frame.system_broadcast:
        cells[idx["system_broadcast"]] = S.YES
    return tuple(cells), reason


def _english_type(
    record: MonitorRecord, cells: tuple[str, ...], index: ProjectIndex
) -> str:
    """The type of a telegram in English when its cell shows it in another language, so that a
    search finds it by both names."""
    frame = record.frame
    if not index.type_names or frame is None or not cells[COLUMN_INDEX["dpt"]]:
        return ""
    entry = index.group_addresses.get(frame.destination or 0)
    names = index.type_names
    english = names.english if isinstance(names, TypeNames) else names
    return dpt_text(entry.value_dpt, english) if entry is not None else ""


def _english_value(record: MonitorRecord, index: ProjectIndex) -> str:
    """The value of a telegram in English when the window shows another language, so that a
    search finds it by both words."""
    frame = record.frame
    if shown_locale() == "en" or frame is None:
        return ""
    if frame.value_payload is None and record.raw_reason is None:
        return ""
    with in_english():
        return _telegram_value(frame, index)[0]


def record_cells(
    record: MonitorRecord, index: ProjectIndex, key: object
) -> tuple[str, ...]:
    """The cached cells of ``record``, formatted again when ``key`` changed."""
    cells = record.cells
    if cells is None or record.cells_key != key:
        cells, record.raw_reason = _cells_and_reason(record, index)
        record.cells = cells
        record.cells_key = key
        record.haystack = search_text(
            (*cells, _english_type(record, cells, index), _english_value(record, index))
        )
    return cells


def shared_cells(record: MonitorRecord, index: ProjectIndex) -> tuple[str, ...]:
    """The cells of ``record`` for a copy or a printout: without a key its telegram holds, which
    the window shows."""
    return format_cells(record_without_key(record), index)


def _option(options: str, name: str) -> str:
    for part in options.split(";"):
        key, _, value = part.partition("=")
        if key == name:
            return value.strip('"')
    return ""
