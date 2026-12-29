"""Import and export of an ETS group-address export (``ga-export/01``).

An ETS GA export is only the group-address tree - main/middle group folders and the
group addresses under them, with their names and datapoint types. It carries no
devices, topology, parameters or product data. :func:`import_ga_export` reads one and
writes it as a new project whose group-address tree mirrors the export; the rest of the
project is the default skeleton (:func:`seed_new_project`). :func:`write_ga_export` is
the inverse: it reads a project and emits its group-address tree as such an .xml.

The export's own ``<GroupRange>`` nesting is kept (folder names and address windows), so
the imported tree looks like it did in ETS. Group addresses are placed into the leaf range
that contains their address; the groups the file does not have are made, as the import into
an open project does.

:func:`read_group_address_file` also reads the CSV exports (tab, semicolon or comma
separated; the 9-column form with central, unfiltered, description, datapoint type and
security, and the 4-column form with names and address only), and a table with a header line
that names its columns (see :func:`read_ga_csv`).
"""

import csv
import io
import logging
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Collection, Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import uuid4

from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from xknxeditor.namespaces.xml_text import clean_xml_text
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
    RangeNames,
    format_ga,
    parse_ga,
)
from xknxeditor.proj.core.control_characters import CleanedText, log_cleaned, xml_bytes
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.group_range_search import GroupRangeSearch, innermost_search
from xknxeditor.proj.core.import_folders import ImportFolders
from xknxeditor.proj.core.skeleton import DEFAULT_INSTALLATION, seed_new_project
from xknxeditor.proj.core.whole_file import write_whole
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import GroupAddress, GroupRange, Installation, Project

logger = logging.getLogger(__name__)

# The encoding of a CSV that is not Unicode, as the exports have it on a Western European Windows.
DEFAULT_CSV_ENCODING = "cp1252"

_NS = "http://knx.org/xml/ga-export/01"
_ROOT_TAG = f"{{{_NS}}}GroupAddress-Export"
_RANGE_TAG = f"{{{_NS}}}GroupRange"
_ADDRESS_TAG = f"{{{_NS}}}GroupAddress"


class GroupAddressStyleMismatch(ValueError):
    """A group address file uses another address style than the project it is imported into."""

    def __init__(
        self, file_style: GroupAddressStyle, project_style: GroupAddressStyle
    ) -> None:
        super().__init__(
            f"The file uses {file_style.value} addresses, the project {project_style.value}."
        )
        self.file_style = file_style
        self.project_style = project_style


# What a column of a CSV can hold. A header line can name the first four.
CsvColumn = Literal[
    "name",
    "address",
    "description",
    "datapoint_type",
    "central",
    "unfiltered",
    "security",
]
# The words that name a column in a header line, in any language.
CsvHeadings = Mapping[CsvColumn, Collection[str]]


class GaCsvError(ValueError):
    """A CSV that could not be read. ``encoding`` as in :class:`GaExport`."""

    encoding: str | None = None


class GaCsvNoAddresses(GaCsvError):
    """A CSV without any group address where the file should have them."""


class GaCsvMisfit(GaCsvError):
    """A CSV read by the position of its columns has something else in the place of ``column``:
    ``value``, the first cell that does not fit."""

    def __init__(self, column: CsvColumn, value: str) -> None:
        super().__init__(f"{value!r} is in the place of the column {column}")
        self.column: CsvColumn = column
        self.value = value


@dataclass(frozen=True)
class GaRange:
    """A ``<GroupRange>`` folder: its name, address window and nested child ranges, its
    Security (``On``/``Off``; ``None`` for the default ``Auto`` or when not given) and its
    description. ``in_file`` is ``False`` for a main group a CSV has no row for, only for a
    middle group of it."""

    name: str
    range_start: int
    range_end: int
    children: tuple["GaRange", ...] = ()
    security: str | None = None
    description: str = ""
    in_file: bool = True


@dataclass
class GaAddress:
    """A group address: raw 16-bit value, name, datapoint-type token, description, and the
    security mode (``On``/``Off``; ``None`` for the default ``Auto`` or when not given).
    ``central`` and ``unfiltered`` are ``None`` when the file does not carry them."""

    address: int
    name: str
    datapoint_type: str | None
    description: str
    security: str | None = None
    central: bool | None = None
    unfiltered: bool | None = None


@dataclass
class GaExport:
    """A parsed GA export: the detected style plus the range tree and flat address list.
    ``invalid`` are the addresses, as written in the file, of the entries (group addresses, and
    in a CSV also main and middle groups) left out because their address is not valid.
    ``left_out`` are the headings of the columns of a CSV that were not taken over (``#5`` for
    the fifth column when it has none), ``unknown_types`` the texts that are no datapoint type,
    so that their addresses have none from the file. ``swallowed`` are the addresses of the
    entries left out because a stray quotation mark in a CSV made them part of another cell.
    ``encoding`` is the one a CSV was read with: ``utf-8`` (also for plain ASCII), ``utf-16`` or
    a code page such as ``cp1250``, which a file does not name; ``None`` for an XML. ``sample``
    is then a name in which a wrong code page shows: the first with a character beyond ASCII."""

    style: GroupAddressStyle
    ranges: tuple[GaRange, ...] = ()
    addresses: tuple[GaAddress, ...] = field(default=())
    invalid: tuple[str, ...] = ()
    left_out: tuple[str, ...] = ()
    unknown_types: tuple[str, ...] = ()
    swallowed: tuple[str, ...] = ()
    encoding: str | None = None
    sample: str | None = None

    @property
    def has_security(self) -> bool:
        """Whether the file gives a group address or a group a Security (``On``/``Off``)."""
        ranges = list(self.ranges)
        for group_range in ranges:
            ranges += group_range.children
        return any(entry.security for entry in (*self.addresses, *ranges))


@dataclass(frozen=True)
class NewGaProject:
    """What :func:`import_ga_export` made: the project's id and its number of group addresses,
    the addresses as written in the file that were left out because they are not valid, and those
    that are in the file more than once. ``left_out``, ``unknown_types``, ``swallowed``,
    ``encoding`` and ``sample`` as in :class:`GaExport`."""

    project_id: str
    added: int
    invalid: tuple[str, ...] = ()
    repeated: tuple[str, ...] = ()
    left_out: tuple[str, ...] = ()
    unknown_types: tuple[str, ...] = ()
    swallowed: tuple[str, ...] = ()
    encoding: str | None = None
    sample: str | None = None


def repeated_addresses(export: GaExport) -> list[str]:
    """The addresses that are in the file more than once."""
    rows = Counter(addr.address for addr in export.addresses)
    return [format_ga(address, export.style) for address, n in rows.items() if n > 1]


def is_ga_export(path: Path | str) -> bool:
    """Return whether ``path`` is a group-address export (its root is the export element).

    Cheap and tolerant: a parse failure or any other root means "not a GA export" so the
    caller can fall through to the other open/import paths rather than crash.
    """
    try:
        for _event, elem in ET.iterparse(path, events=("start",)):
            return elem.tag == _ROOT_TAG
    except (ET.ParseError, LookupError):
        # LookupError: an encoding that is not known.
        return False
    return False


def read_ga_export(path: Path | str) -> GaExport:
    """Parse a GA export into its style, range tree and address list.

    The style is inferred from the address notation (``1/2/3`` is three-level, ``1/3``
    two-level, a bare number free); addresses are parsed against it. A ``<GroupAddress>``
    with an unparsable datapoint type keeps ``None`` rather than failing the whole import.
    """
    root = ET.parse(path).getroot()
    if root.tag != _ROOT_TAG:
        raise ValueError(f"{path} is not a group-address export (root {root.tag!r})")

    style = _detect_style(root)
    ranges = tuple(_read_range(child) for child in root.findall(_RANGE_TAG))
    addresses, invalid = _read_addresses(root, style)
    return GaExport(
        style=style,
        ranges=ranges,
        addresses=tuple(addresses),
        invalid=tuple(invalid),
        unknown_types=_unknown_types(
            elem.get("DPTs") or "" for elem in root.iter(_ADDRESS_TAG)
        ),
    )


def read_group_address_file(
    path: Path | str,
    headings: CsvHeadings | None = None,
    *,
    encoding: str | None = None,
    assumed_encoding: str = DEFAULT_CSV_ENCODING,
) -> GaExport:
    """Read a group address export, XML or CSV, into its style, range tree and addresses.
    ``headings`` and the encodings, which only a CSV needs, as for :func:`read_ga_csv`."""
    if is_ga_export(path):
        return read_ga_export(path)
    return read_ga_csv(
        path, headings, encoding=encoding, assumed_encoding=assumed_encoding
    )


def read_ga_csv(
    path: Path | str,
    headings: CsvHeadings | None = None,
    *,
    encoding: str | None = None,
    assumed_encoding: str = DEFAULT_CSV_ENCODING,
) -> GaExport:
    """Parse a CSV group address export in any of its layouts (see :data:`CSV_LAYOUTS`).

    A row whose address ends in ``-`` is a main (``1/-/-``) or middle group (``1/2/-``);
    the others are group addresses. A row of a group that cannot exist (``40/-/-``, ``1/8/-``)
    is left out like an address that is not valid.

    When the header line clearly names a column with the names and one with the addresses, and
    they are not where the layout of the file has them, the columns are read by their headings:
    address, name, description and datapoint type. ``headings`` are the words for them besides
    those of the exports. Every other file is read by the position of its columns, and its header
    line, if any, is skipped.

    A quotation mark without its partner takes the text after it into its cell, up to the next
    mark or the end of the file: the addresses in it are in ``swallowed``.

    A file that is not Unicode does not say which encoding it has: it is read with
    ``assumed_encoding``. One read wrongly can be read again with ``encoding``, which then counts
    for every file without a byte order mark.

    Raises :class:`GaCsvNoAddresses` for a file without any group address, and
    :class:`GaCsvMisfit` when it is read by position and the content does not fit.
    """
    text, used = _csv_text(Path(path).read_bytes(), encoding, assumed_encoding)
    try:
        export = _read_csv_text(path, text, headings)
    except GaCsvError as exc:
        # Without a text, such as of a workbook, no other encoding helps.
        exc.encoding = used if text else None
        raise
    export.encoding = used
    if not used.startswith("utf"):
        export.sample = _first_beyond_ascii(export)
    return export


def _first_beyond_ascii(export: GaExport) -> str | None:
    names = [address.name for address in export.addresses]
    ranges = list(export.ranges)
    for group_range in ranges:
        names.append(group_range.name)
        ranges += group_range.children
    return next((name for name in names if not name.isascii()), None)


def _read_csv_text(
    path: Path | str, text: str, headings: CsvHeadings | None
) -> GaExport:
    """:func:`read_ga_csv` with the decoded content of the file ``path``."""
    table, torn = _csv_rows(text)
    layouts, layout = _csv_layouts(table)
    header = _csv_header(table, headings or {})
    if header.is_clear and not header.fits(layout):
        rows, refused = _csv_rows_by_heading(table, header)
        left_out = header.others(table)
        place = (header.columns["address"], 1)
    else:
        rows, refused = _csv_canonical_rows(table, torn, layouts, layout)
        data = [
            row
            for row, row_layout in zip(table, layouts, strict=True)
            if row_layout == layout
        ]
        _check_csv_content(rows, data, layout, header)
        left_out = _csv_unused_columns(rows, data, layout, header)
        place = _CSV_PLACES[layout][1:] if layout else (0, 1)
    addresses_text = [row[3] for row in rows if not row[3].endswith("-")]
    if not addresses_text:
        raise GaCsvNoAddresses(f"{path} contains no group addresses")
    slashes = max(text.count("/") for text in addresses_text)
    style = (
        GroupAddressStyle.THREE_LEVEL
        if slashes >= 2
        else GroupAddressStyle.TWO_LEVEL
        if slashes == 1
        else GroupAddressStyle.FREE
    )
    swallowed = _csv_swallowed(table, torn, {row[3] for row in rows}, place, slashes)
    invalid = [text for number, text in refused.items() if number not in swallowed]

    # Main group -> its row (name, security, description) and its middle groups' rows.
    mains: dict[int, tuple[_CsvGroup | None, dict[int, _CsvGroup]]] = {}
    addresses: list[GaAddress] = []
    for cells in rows:
        text = cells[3]
        parts = text.split("/")
        if parts[-1] == "-":
            main = int(parts[0])
            middle = int(parts[1]) if len(parts) == 3 and parts[1] != "-" else None
            # As with an address, a middle group that is too large would run over into the next
            # main group.
            if main > 31 or (
                style is GroupAddressStyle.THREE_LEVEL
                and middle is not None
                and middle > 7
            ):
                invalid.append(text)
                continue
            own, middles = mains.setdefault(main, (None, {}))
            if middle is not None:
                middles[middle] = _CsvGroup(
                    cells[1] or cells[0], _security(cells[8]), cells[6]
                )
            else:
                mains[main] = (
                    _CsvGroup(
                        cells[0] or (own.name if own else ""),
                        _security(cells[8]),
                        cells[6],
                    ),
                    middles,
                )
            continue
        try:
            value = parse_ga(text, style)
        except ValueError:
            invalid.append(text)
            continue
        addresses.append(
            GaAddress(
                address=value,
                name=cells[2] or cells[1] or cells[0],
                datapoint_type=_normalize_dpt(cells[7] or None),
                description=cells[6],
                security=_security(cells[8]),
                central=_flag(cells[4]),
                unfiltered=_flag(cells[5]),
            )
        )

    ranges: list[GaRange] = []
    if style is not GroupAddressStyle.FREE:
        for main in sorted(mains):
            row, middles = mains[main]
            own = row or _CsvGroup("")
            base = main << 11
            children: tuple[GaRange, ...] = ()
            if style is GroupAddressStyle.THREE_LEVEL:
                children = tuple(
                    GaRange(
                        name=middles[middle].name,
                        range_start=max(1, base + (middle << 8)),
                        range_end=base + (middle << 8) + 0xFF,
                        security=middles[middle].security,
                        description=middles[middle].description,
                    )
                    for middle in sorted(middles)
                )
            ranges.append(
                GaRange(
                    name=own.name,
                    range_start=max(1, base),
                    range_end=base + 0x7FF,
                    children=children,
                    security=own.security,
                    description=own.description,
                    in_file=row is not None,
                )
            )
    return GaExport(
        style=style,
        ranges=tuple(ranges),
        addresses=tuple(addresses),
        invalid=tuple(invalid),
        left_out=tuple(left_out),
        unknown_types=_unknown_types(
            row[7] for row in rows if not row[3].endswith("-")
        ),
        swallowed=tuple(text for texts in swallowed.values() for text in texts),
    )


@dataclass(frozen=True)
class _CsvGroup:
    """A main or middle group row of a CSV export: its name, Security and description."""

    name: str
    security: str | None = None
    description: str = ""


_CSV_ADDRESS = re.compile(r"^\d+(/(\d+|-)){0,2}$")
_CSV_NUMBER = re.compile(r"^\d*$")

# Column layouts of the CSV exports: names in one column (1/x) or one per level (3/x), the
# address as text (x/1) or one number per level (x/3). The columns after them are central,
# unfiltered, description, datapoint type and security.
CSV_LAYOUTS = ("3/1", "1/3", "1/1", "3/3")
_CSV_HEADERS = {
    "3/1": ["Main", "Middle", "Sub", "Address"],
    "1/3": ["Group name", "Main", "Middle", "Sub"],
    "1/1": ["Group name", "Address"],
    "3/3": ["Main", "Middle", "Sub", "Main", "Middle", "Sub"],
}
_CSV_TAIL = ["Central", "Unfiltered", "Description", "DatapointType", "Security"]
_CSV_TAIL_COLUMNS: tuple[CsvColumn, ...] = (
    "central",
    "unfiltered",
    "description",
    "datapoint_type",
    "security",
)
# The number of columns before them, the column of an address's name, and that of the address
# with the number of columns it takes.
_CSV_WIDTHS = {"3/1": 4, "1/3": 4, "1/1": 2, "3/3": 6}
_CSV_PLACES = {"3/1": (2, 3, 1), "1/3": (0, 1, 3), "1/1": (0, 1, 1), "3/3": (2, 3, 3)}
# The headings of the exports that name a column on their own.
_CSV_OWN_HEADINGS: CsvHeadings = {
    "name": ("Group name",),
    "address": ("Address",),
    "description": ("Description",),
    "datapoint_type": ("DatapointType",),
}


def fold_heading(text: str) -> str:
    """``text`` as headings (and yes and no) are compared: without capitals, accents (many languages leave them
    out in capitals) and spaces around it."""
    # The Turkish dotless i is no i with a mark, but its capital is a plain I.
    plain = unicodedata.normalize(
        "NFKD", text.casefold().replace("\N{LATIN SMALL LETTER DOTLESS I}", "i")
    )
    return " ".join("".join(c for c in plain if not unicodedata.combining(c)).split())


@dataclass(frozen=True)
class _CsvHeader:
    """The header line of a CSV: the row it is in, its headings, and what each of them that is a
    known word can mean."""

    row: int = -1
    cells: tuple[str, ...] = ()
    meanings: Mapping[int, frozenset[CsvColumn]] = field(
        default_factory=dict[int, frozenset[CsvColumn]]
    )

    @property
    def columns(self) -> dict[CsvColumn, int]:
        """Where each named column is, when no heading is there twice or means two things."""
        columns: dict[CsvColumn, int] = {}
        for at, meant in self.meanings.items():
            for column in meant:
                if len(meant) > 1 or column in columns:
                    return {}
                columns[column] = at
        return columns

    @property
    def is_clear(self) -> bool:
        return {"name", "address"} <= self.columns.keys()

    def fits(self, layout: str | None) -> bool:
        """Whether a clear header has the name and the address where ``layout`` has them."""
        if layout is None:
            return False
        name, address, width = _CSV_PLACES[layout]
        return (
            (self.columns["name"], self.columns["address"]) == (name, address)
            # One address over several columns: only the first one has a heading.
            and not any(self.cells[address + 1 : address + width])
        )

    def label(self, column: int) -> str:
        heading = self.cells[column] if column < len(self.cells) else ""
        return heading or f"#{column + 1}"

    def others(self, table: list[list[str]]) -> list[str]:
        """The columns with content that the headings do not name."""
        known = set(self.columns.values())
        return [
            self.label(at)
            for at in _csv_filled(table[self.row + 1 :])
            if at not in known
        ]


def _csv_header(table: list[list[str]], headings: CsvHeadings) -> _CsvHeader:
    """The first row with content, unless it is a data row."""
    words: dict[str, set[CsvColumn]] = {}
    for source in (_CSV_OWN_HEADINGS, headings):
        for column, texts in source.items():
            for text in texts:
                words.setdefault(fold_heading(text), set()).add(column)
    for number, row in enumerate(table):
        if not any(cell.strip() for cell in row):
            continue
        if _csv_layout_of(row) is not None:
            break
        folded = [fold_heading(cell) for cell in row]
        return _CsvHeader(
            number,
            tuple(cell.strip() for cell in row),
            {
                at: frozenset(words[word])
                for at, word in enumerate(folded)
                if word in words
            },
        )
    return _CsvHeader()


def _csv_filled(rows: list[list[str]]) -> list[int]:
    """The columns that have content in any of ``rows``."""
    return sorted({at for row in rows for at, cell in enumerate(row) if cell.strip()})


def _csv_rows_by_heading(
    table: list[list[str]], header: _CsvHeader
) -> tuple[list[list[str]], dict[int, str]]:
    """As :func:`_csv_canonical_rows`, with the columns where ``header`` names them. A row without
    an address is named by its name."""
    canonical: list[list[str]] = []
    invalid: dict[int, str] = {}
    columns = header.columns
    for number, row in enumerate(table):
        if number <= header.row:
            continue
        cells = {
            column: row[at].strip() if at < len(row) else ""
            for column, at in columns.items()
        }
        name, text = cells["name"], cells["address"]
        if _CSV_ADDRESS.match(text):
            canonical.append(
                [
                    *_csv_names(name, text),
                    text,
                    "",
                    "",
                    cells.get("description", ""),
                    cells.get("datapoint_type", ""),
                    "",
                ]
            )
        elif text or name:
            invalid[number] = text or name
    return canonical, invalid


def _csv_names(name: str, text: str) -> list[str]:
    """``name`` as main, middle or address name, whichever the address ``text`` is of."""
    levels = text.split("/")
    if levels[-1] != "-":
        return ["", "", name]
    if levels[1] == "-":
        return [name, "", ""]
    return ["", name, ""]


def _check_csv_content(
    rows: list[list[str]],
    data: list[list[str]],
    layout: str | None,
    header: _CsvHeader,
) -> None:
    """Raise :class:`GaCsvMisfit` when the content of a file read by position does not fit: a text
    where a yes or no belongs, or a description or datapoint type, by its heading, in the place of
    another column. ``rows`` are the canonical ones of ``data``."""
    if layout is None:
        return
    for row in rows:
        if row[3].endswith("-"):
            continue
        flags: dict[CsvColumn, str] = {"central": row[4], "unfiltered": row[5]}
        for column, value in flags.items():
            if value and fold_heading(value) not in _YES | _NO:
                raise GaCsvMisfit(column, value)
    width = _CSV_WIDTHS[layout]
    name = _CSV_PLACES[layout][0]
    names: tuple[CsvColumn, ...] = ("name",)
    addresses: tuple[CsvColumn, ...] = ("address",)
    places: tuple[CsvColumn, ...] = (
        *(names * (name + 1)),
        *(addresses * (width - name - 1)),
        *_CSV_TAIL_COLUMNS,
    )
    for at, meant in header.meanings.items():
        if at >= len(places) or places[at] in meant:
            continue
        if not meant & {"description", "datapoint_type"}:
            continue
        for row in data:
            if at < len(row) and row[at].strip():
                raise GaCsvMisfit(places[at], row[at].strip())


def _csv_unused_columns(
    rows: list[list[str]],
    data: list[list[str]],
    layout: str | None,
    header: _CsvHeader,
) -> list[str]:
    """The columns of a file read by position with a heading and content that the layout has no use
    for. ``rows`` are the canonical ones of ``data``."""
    if layout is None:
        return []
    width = _CSV_WIDTHS[layout]
    security = width + len(_CSV_TAIL) - 1
    unused = {at for at in _csv_filled(data) if at > security}
    if any(row[8] and row[8].capitalize() not in _SECURITY_MODES for row in rows):
        unused.add(security)
    if header.is_clear and layout.startswith("3/"):
        # The names of the groups, in a row of an address that has a name of its own.
        named = [
            cells[:2]
            for cells, row in zip(data, rows, strict=True)
            if row[2] and not row[3].endswith("-")
        ]
        unused.update(_csv_filled(named))
    return [
        header.cells[at]
        for at in sorted(unused)
        if at < len(header.cells) and header.cells[at]
    ]


def _csv_layout_of(row: list[str]) -> str | None:
    """The layout a data row is written in, or ``None`` for a header or other row."""
    cells = [cell.strip() for cell in row]
    if len(cells) >= 4 and _CSV_ADDRESS.match(cells[3]) and "/" in cells[3]:
        return "3/1"
    if (
        len(cells) >= 10
        and cells[3].isdigit()
        and all(_CSV_NUMBER.match(c) for c in cells[4:6])
    ):
        return "3/3"
    if (
        len(cells) >= 4
        and cells[1].isdigit()
        and all(_CSV_NUMBER.match(c) for c in cells[2:4])
    ):
        return "1/3"
    if len(cells) >= 2 and _CSV_ADDRESS.match(cells[1]):
        return "1/1"
    if len(cells) >= 4 and _CSV_ADDRESS.match(cells[3]):
        return "3/1"
    return None


def _csv_layouts(rows: list[list[str]]) -> tuple[list[str | None], str | None]:
    """The layout of each row, and that of the file: the one most rows have."""
    layouts = [_csv_layout_of(row) for row in rows]
    # Free style in layout 1/1: its empty flags look like the empty levels of 1/3. Other
    # layouts can have 7 columns too, but then some row has numbers or an address there, or
    # a description in the last column, which is Security in 1/1.
    numbered = [row for row in rows if len(row) > 1 and row[1].strip().isdigit()]
    if (
        "3/1" not in layouts
        and not any(
            cell.strip().isdigit() or "/" in cell
            for row in numbered
            for cell in row[2:4]
        )
        and all(
            row[6].strip().capitalize() in ("", "Auto", "On", "Off")
            for row in numbered
            if len(row) == 7
        )
    ):
        layouts = [
            "1/1" if layout == "1/3" and len(row) == 7 else layout
            for row, layout in zip(rows, layouts, strict=True)
        ]
    found = [layout for layout in layouts if layout is not None]
    return layouts, max(CSV_LAYOUTS, key=found.count) if found else None


def _csv_canonical_rows(
    rows: list[list[str]],
    torn: Mapping[int, "_CsvTorn"],
    layouts: list[str | None],
    layout: str | None,
) -> tuple[list[list[str]], dict[int, str]]:
    """The data rows as ``main name, middle name, address name, address text, central,
    unfiltered, description, datapoint type, security`` whatever the file's ``layout``.

    Also the addresses of the rows, by their index, that do not fit this layout. Rows without a
    digit there are a header or empty."""
    if layout is None:
        return [], {}
    width = _CSV_WIDTHS[layout]
    first = width - (3 if layout.endswith("/3") else 1)
    others = {
        number: "/".join(cell.strip() for cell in row[first:width])
        for number, (row, row_layout) in enumerate(zip(rows, layouts, strict=True))
        if row_layout != layout
    }
    invalid = {
        number: text
        for number, text in others.items()
        if any(c.isdigit() for c in text)
    }
    data = [
        [cell.strip() for cell in row]
        for row, row_layout in zip(rows, layouts, strict=True)
        if row_layout == layout
    ]
    # x/3: one number per level, empty for the levels a group range does not have.
    numbers = [
        _csv_numbers(cells[width - 3 : width]) if layout.endswith("/3") else []
        for cells in data
    ]
    levels = max((len(parts) for parts in numbers), default=0)
    if layout.endswith("/3"):
        levels = max(levels, _csv_swallowed_levels(torn, width))
    canonical: list[list[str]] = []
    for cells, parts in zip(data, numbers, strict=True):
        if layout.endswith("/1"):
            text = cells[width - 1]
        elif levels == 1:
            text = parts[0]
        else:
            text = "/".join(parts + ["-"] * (levels - len(parts)))
        names = cells[:3] if layout.startswith("3/") else _csv_names(cells[0], text)
        canonical.append([*names, text, *(cells[width:] + [""] * 5)[:5]])
    return canonical, invalid


def _csv_swallowed_levels(torn: Mapping[int, "_CsvTorn"], width: int) -> int:
    """The number of levels most addresses in the ``torn`` rows of an x/3 file have. The rows that
    were read can be groups only, which have fewer."""
    found: Counter[int] = Counter()
    for row in torn.values():
        for cells, _ in [] if row.is_clean else row.lines:
            parts = _csv_numbers([cell.strip() for cell in cells[width - 3 : width]])
            if parts and all(part.isdigit() for part in parts):
                found[len(parts)] += 1
    return max(found, key=lambda levels: (found[levels], -levels), default=0)


def _csv_numbers(cells: list[str]) -> list[str]:
    """The address numbers of an x/3 row, without the empty trailing levels."""
    parts = list(cells)
    while parts and not parts[-1]:
        parts.pop()
    return parts


@dataclass(frozen=True)
class _CsvTorn:
    """A row of a CSV that may have taken in others: ``is_clean`` when its quotation marks are
    all in their places, and each of its lines, split with and without regard to them."""

    is_clean: bool
    lines: list[tuple[list[str], list[str]]]


def _csv_text(data: bytes, encoding: str | None, assumed: str) -> tuple[str, str]:
    """Decode a CSV export, and tell the encoding used: UTF-8 or UTF-16 with a byte order mark,
    else ``encoding`` when given, else UTF-8, else ``assumed``. An empty text for a file that is
    not text, such as a workbook."""
    if data.startswith(b"\xef\xbb\xbf"):
        text, used = data[3:].decode("utf-8"), "utf-8"
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text, used = data.decode("utf-16", errors="replace"), "utf-16"
    elif encoding is not None:
        text, used = data.decode(encoding, errors="replace"), encoding
    else:
        try:
            text, used = data.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            text, used = data.decode(assumed, errors="replace"), assumed
    text = text.rstrip("\0")
    return ("" if "\0" in text else text), used


def _csv_rows(text: str) -> tuple[list[list[str]], dict[int, _CsvTorn]]:
    """Split the text of a CSV export into its rows.

    Also the rows, by their index, that a stray quotation mark may have joined with others: they
    have a line break or a separator in a cell, or an odd number of quotation marks."""
    outside = re.sub(r'"[^"]*"', "", text)
    if "\r" in outside and "\n" not in outside:
        text = re.sub(r"\r\n?", "\n", text)  # the line ends of old Macs
    # Not splitlines(), which also ends a line at the 0x0B of a line break in a cell.
    lines = re.split(r"\r\n?|\n", text)
    first = next((line for line in lines if line.strip()), "")
    delimiter = max("\t;,", key=first.count)
    # A cell can be as long as the file.
    csv.field_size_limit(max(csv.field_size_limit(), len(text)))
    lines = list(io.StringIO(text))
    try:
        rows = _csv_split(lines, delimiter)
    except csv.Error:
        # A carriage return in a cell without quotation marks.
        rows = _csv_split([re.sub(r"\r(?!\n)", " ", x) for x in lines], delimiter)
    torn: dict[int, _CsvTorn] = {}
    start = 0
    for number, (row, end) in enumerate(rows):
        own = "".join(lines[start:end]).rstrip("\r\n")
        start = end
        if (
            "\n" in own
            or "\r" in own
            or own.count('"') % 2
            or any(delimiter in cell for cell in row)
        ):
            torn[number] = _csv_torn(own, delimiter)
    # An office program writes a line break in a cell as 0x0B, which a project file cannot hold.
    return [[clean_xml_text(cell) for cell in row] for row, _end in rows], torn


def _csv_split(lines: list[str], delimiter: str) -> list[tuple[list[str], int]]:
    """The rows, each with the number of ``lines`` up to its end."""
    reader = csv.reader(lines, delimiter=delimiter, quotechar='"')
    return [(row, reader.line_num) for row in reader]


def _csv_torn(text: str, delimiter: str) -> _CsvTorn:
    """The row written as ``text``."""
    try:
        list(csv.reader(io.StringIO(text), delimiter=delimiter, strict=True))
        is_clean = text.count('"') % 2 == 0
    except csv.Error:
        is_clean = False
    lines = [line for line in re.split(r"[\r\n]+", text) if line]
    return _CsvTorn(
        is_clean,
        [
            (
                next(csv.reader([line], delimiter=delimiter)),
                line.replace('"', "").split(delimiter),
            )
            for line in lines
        ],
    )


def _csv_swallowed(
    table: list[list[str]],
    torn: dict[int, _CsvTorn],
    read: set[str],
    place: tuple[int, int],
    slashes: int,
) -> dict[int, list[str]]:
    """The addresses in the ``torn`` rows, by the index of the row, that were not read. ``read``
    are the others, ``place`` the column of the address and the number of columns it takes, and
    ``slashes`` how many an address of the file has.

    A line of a cell with correct quotation marks is text, unless it has as many columns as most
    rows, with an address where the file has them (in the free style that is just a number)."""
    column, width = place
    usual = Counter(len(row) for row in table).most_common(1)[0][0]
    swallowed: dict[int, list[str]] = {}
    for number, row in torn.items():
        is_read = _csv_address_at(table[number], column, width, slashes) in read
        is_text = is_read and row.is_clean
        if is_text and len(row.lines) == 1:
            continue
        found: list[str] = []
        for line in row.lines:
            if is_text and (slashes == 0 or len(line[1]) < usual):
                continue
            texts = [_csv_address_at(cells, column, width, slashes) for cells in line]
            if not is_text:
                # Separators in a name move the address to the right, a line break before it
                # to the left.
                moved = [*range(column + 1, len(line[1])), *range(column)]
                texts += [_csv_address_at(line[1], at, width, slashes) for at in moved]
            # A group last: an address without its first number looks like one.
            texts.sort(key=lambda text: (not text, "-" in text))
            address = texts[0]
            if address and not (is_read and address in read):
                found.append(address)
        if found:
            swallowed[number] = found
    return swallowed


def _csv_address_at(cells: list[str], column: int, width: int, slashes: int) -> str:
    """The address with ``slashes`` in the ``width`` columns from ``column`` on, or an empty text."""
    parts = _csv_numbers([cell.strip() for cell in cells[column : column + width]])
    if width > 1:
        parts += ["-"] * (slashes + 1 - len(parts))
    text = "/".join(parts)
    return text if text.count("/") == slashes and _CSV_ADDRESS.match(text) else ""


def _security(text: str | None) -> str | None:
    """``On``/``Off`` as given; ``Auto`` (the default) and anything else are ``None``."""
    value = (text or "").strip().capitalize()
    return value if value in ("On", "Off") else None


_SECURITY_MODES = ("Auto", "On", "Off")
# What spreadsheets write for TRUE and FALSE in the languages of the editor (Danish to Ukrainian;
# some write the English words): opened and saved in one, a file has its flags like this.
_SPREADSHEET_WORDS = (
    ("SAND", "FALSK"),
    ("WAHR", "FALSCH"),
    ("ΑΛΗΘΗΣ", "ΨΕΥΔΗΣ"),
    ("VERDADERO", "FALSO"),
    ("TOSI", "EPÄTOSI"),
    ("VRAI", "FAUX"),
    ("IGAZ", "HAMIS"),
    ("SATT", "ÓSATT"),
    ("VERO", "FALSO"),
    ("SANN", "USANN"),
    ("WAAR", "ONWAAR"),
    ("PRAWDA", "FAŁSZ"),
    ("VERDADEIRO", "FALSO"),
    ("ADEVĂRAT", "FALS"),
    ("ИСТИНА", "ЛОЖЬ"),
    ("PRAVDA", "NEPRAVDA"),
    ("SAKTË", "PASAKTË"),
    ("SANT", "FALSKT"),
    ("DOĞRU", "YANLIŞ"),
    ("ІСТИНА", "ХИБНІСТЬ"),
)
_YES = {"1", "true", "yes", "x", "ja", "on"} | {
    fold_heading(yes) for yes, _no in _SPREADSHEET_WORDS
}
_NO = {"0", "false", "no", "nein", "off"} | {
    fold_heading(no) for _yes, no in _SPREADSHEET_WORDS
}


def _flag(text: str) -> bool | None:
    """A yes/no column; ``None`` when empty."""
    value = fold_heading(text)
    if not value:
        return None
    return value in _YES


def import_ga_export(
    source: Path | str,
    dest: Path | str,
    *,
    project_id: str | None = None,
    project_name: str | None = None,
    range_names: RangeNames | None = None,
    headings: CsvHeadings | None = None,
    encoding: str | None = None,
    assumed_encoding: str = DEFAULT_CSV_ENCODING,
) -> NewGaProject:
    """Parse ``source`` (a GA export) and write it as a new project at ``dest``.

    An existing ``dest`` is overwritten (an import is a fresh project). The project has no
    devices - a GA export does not carry any. ``project_name`` sets the project/building name;
    the caller passes the user-chosen name because ``dest`` may be a temp file whose stem is not
    meaningful (see the GUI facade's atomic swap).

    The groups are the ones the import into an open project makes: an address the file has no
    group for gets the default ones, named by ``range_names``. Of an address that is in the file
    more than once, later entries overwrite the values of earlier ones. ``headings`` and the
    encodings as for :func:`read_ga_csv`.
    """
    export = read_group_address_file(
        source, headings, encoding=encoding, assumed_encoding=assumed_encoding
    )
    pid = project_id or f"P-{uuid4().hex[:4].upper()}"
    dest_path = Path(dest)
    dest_path.unlink(missing_ok=True)
    name = project_name or dest_path.stem or "GA export"

    folders = ImportFolders([], export.style, range_names or RangeNames())
    for file_range in export.ranges:
        folders.add_file_range(file_range, None)
    for address in {addr.address: None for addr in export.addresses}:
        folders.add_missing(address)

    engine = make_engine(url_for(dest_path))
    try:
        with Session(engine) as session:
            seed_new_project(session, pid, name, export.style, name)
            installation = (
                session.query(Installation).filter_by(index=DEFAULT_INSTALLATION).one()
            )
            ranges = _new_ranges(installation, folders)
            # A folder with the same start and end as its parent takes the addresses.
            search = (
                innermost_search(ranges, [entry[5] for entry in folders.entries])
                if export.style is GroupAddressStyle.FREE
                else GroupRangeSearch(ranges, last_of_equal=True)
            )
            added: dict[int, GroupAddress] = {}
            for addr in export.addresses:
                group_address = added.get(addr.address)
                if group_address is None:
                    group_range = search.find(addr.address)
                    assert group_range is not None  # add_missing made one
                    group_address = GroupAddress(address=addr.address)
                    group_range.group_addresses.append(group_address)
                    added[addr.address] = group_address
                _set_values(group_address, addr)
            session.commit()
    finally:
        engine.dispose()
    logger.info(
        "ga-export import done: pid=%s ranges=%d addresses=%d added=%d -> %s",
        pid,
        len(ranges),
        len(export.addresses),
        len(added),
        dest,
    )
    return NewGaProject(
        pid,
        len(added),
        export.invalid,
        tuple(repeated_addresses(export)),
        export.left_out,
        export.unknown_types,
        export.swallowed,
        export.encoding,
        export.sample,
    )


def _set_values(group_address: GroupAddress, addr: GaAddress) -> None:
    """Give ``group_address`` what the file has for it; what is empty there stays as it is."""
    values = {
        "name": addr.name or None,
        "datapoint_type": addr.datapoint_type,
        "description": addr.description or None,
        "security_mode": addr.security,
        "central": addr.central,
        "unfiltered": addr.unfiltered,
    }
    for key, value in values.items():
        if value is not None:
            setattr(group_address, key, value)


def _new_ranges(installation: Installation, folders: ImportFolders) -> list[GroupRange]:
    """The ``folders`` as new ones of ``installation``, each after its parent."""
    ranges: list[GroupRange] = []
    for position, entry in enumerate(folders.entries):
        start, end, name, _, security, parent, _ = entry
        group_range = GroupRange(
            range_start=start,
            range_end=end,
            name=name,
            description=folders.descriptions.get(position, ""),
            security_mode=security,
            parent=None if parent is None else ranges[parent],
        )
        installation.group_ranges.append(group_range)
        ranges.append(group_range)
    return ranges


@contextmanager
def _reading(source: Path | str | Connection) -> Generator[Session]:
    """A session that reads the project to export. A missing file is not made anew, as SQLite
    would."""
    if isinstance(source, Connection):
        with Session(source) as session:
            yield session
        return
    path = Path(source)
    if not path.is_file():
        raise FileNotFoundError(
            f"The project file {path} was renamed, moved or deleted"
        )
    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


def write_ga_export(
    source: Path | str | Connection,
    dest: Path | str,
    cleaned: list[CleanedText] | None = None,
) -> int:
    """Write the group-address tree of the project at ``source`` to ``dest``: a ``.xknx`` file, or
    the connection of an open project (:meth:`ProjectService.connection`).

    The inverse of :func:`import_ga_export`: only the group-address tree is written - the
    ``<GroupRange>`` folders with their address windows and the group addresses under them,
    each with name, datapoint type and description. No devices, topology or product data,
    matching what an ETS GA export carries. The range nesting is reproduced verbatim so the
    file re-imports to the same tree. Returns the number of addresses written. An existing
    ``dest`` is overwritten. The texts written without the characters XML cannot hold are added
    to ``cleaned``.
    """
    with _reading(source) as session:
        project = session.query(Project).one()
        style = GroupAddressStyle(project.group_address_style)
        roots = (
            session.query(GroupRange)
            .filter(GroupRange.parent_id.is_(None))
            .order_by(GroupRange.range_start)
            .all()
        )
        ET.register_namespace("", _NS)
        root_el = ET.Element(_ROOT_TAG)
        for note in _FORMAT_NOTES:
            root_el.append(ET.Comment(note))
        count = sum(_write_range(gr, root_el, style) for gr in roots)

    tree = ET.ElementTree(root_el)
    ET.indent(tree, space="  ")
    # Byte layout of the exports this format comes from: UTF-8 BOM, standalone declaration, CRLF.
    cleaned = [] if cleaned is None else cleaned
    body = xml_bytes(root_el, cleaned)
    declaration = b'<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n'
    write_whole(dest, b"\xef\xbb\xbf" + (declaration + body).replace(b"\n", b"\r\n"))
    log_cleaned(cleaned)
    logger.info("ga-export write done: addresses=%d -> %s", count, dest)
    return count


# The comments the exports of this format open with, describing its attributes (verbatim).
_FORMAT_NOTES = (
    "GroupRange:",
    "  @Name: The name of the group range (1 to 255 characters)",
    "  @RangeStart: The inclusive start address of the range as specified in free group "
    "address style",
    "  @RangeEnd: The inclusive end address of the range as specified in free group address "
    "style",
    "  @Description: The group ranges' description if available",
    "GroupAddress:",
    "  @Name: The name of the group range (1 to 255 characters)",
    "  @Address: The address as specified either in three-level (1/2/3 or two-level (1/3) or "
    "numeric (12345) or hexadecimal ($1Fa3 or 0x1fa3) group address value",
    "  @Central: True if the group address has the Central flag set",
    "  @Unfiltered: True if the group address has the Unfiltered flag set",
    "  @Description: The group addresses' description if available",
    "  @DTPs: The Data Point Types associated with the group address if available, comma "
    "separated, e.g. '1.001, 1.002'",
)

# The text encoding of the CSV exports this format comes from.
_CSV_ENCODING = "cp1252"
CSV_SEPARATORS = {"tab": "\t", "comma": ",", "semicolon": ";"}
# Value of the central/unfiltered columns for a set flag.
_CSV_YES = "true"


@dataclass(frozen=True)
class GaCsvExport:
    """What :func:`write_ga_csv` wrote: the number of group addresses, and how many group
    addresses and groups have characters in their texts that Windows-1252 does not have (each
    became a question mark)."""

    addresses: int
    lossy_addresses: int = 0
    lossy_groups: int = 0


def write_ga_csv(
    source: Path | str | Connection,
    dest: Path | str,
    *,
    layout: str = "3/1",
    separator: str = "\t",
    header: bool = False,
) -> GaCsvExport:
    """Write the group-address tree of the project at ``source`` (as for :func:`write_ga_export`)
    to ``dest`` as CSV.

    ``layout`` is one of :data:`CSV_LAYOUTS`; ``header`` adds a line with the column names.
    In layout 3/1 there is one row per main group (``1/-/-``), middle group (``1/2/-``) and group
    address, with the main, middle and address name in three columns, followed by address,
    central, unfiltered, description, datapoint type and security. Names are trimmed, every
    field is quoted, lines end with CRLF and the text is Windows-1252, like the exports this
    format comes from. Other characters become question marks, which the result counts;
    :func:`write_ga_export` keeps them."""
    rows: list[list[str]] = []
    with _reading(source) as session:
        project = session.query(Project).one()
        style = GroupAddressStyle(project.group_address_style)
        roots = (
            session.query(GroupRange)
            .filter(GroupRange.parent_id.is_(None))
            .order_by(GroupRange.range_start)
            .all()
        )
        count = sum(_csv_range(gr, rows, style, 0) for gr in roots)
    lossy = [row for row in rows if not _fits_csv("".join(row))]
    # The address of a group ends in a dash (``1/2/-``).
    lossy_groups = sum(row[3].endswith("-") for row in lossy)
    result = GaCsvExport(count, len(lossy) - lossy_groups, lossy_groups)
    out = [_csv_layout_row(row, layout) for row in rows]
    if header:
        out.insert(0, _CSV_HEADERS[layout] + _CSV_TAIL)
    lines = [
        separator.join('"' + cell.replace('"', '""') + '"' for cell in row)
        for row in out
    ]
    text = "".join(line + "\r\n" for line in lines)
    write_whole(dest, text.encode(_CSV_ENCODING, errors="replace"))
    logger.info(
        "ga csv write done: addresses=%d lossy=%d -> %s", count, len(lossy), dest
    )
    return result


def _fits_csv(text: str) -> bool:
    try:
        text.encode(_CSV_ENCODING)
    except UnicodeEncodeError:
        return False
    return True


def _csv_layout_row(row: list[str], layout: str) -> list[str]:
    """A 3/1 row (three names, address text, tail) in ``layout``."""
    names, text, tail = row[:3], row[3], row[4:]
    if layout == "3/1":
        return row
    numbers = [part if part != "-" else "" for part in text.split("/")]
    numbers += [""] * (3 - len(numbers))
    name = next((n for n in reversed(names) if n), "")
    if layout == "1/1":
        return [name, text, *tail]
    if layout == "1/3":
        return [name, *numbers, *tail]
    return [*names, *numbers, *tail]


def _csv_range(
    gr: GroupRange, rows: list[list[str]], style: GroupAddressStyle, depth: int
) -> int:
    if style is not GroupAddressStyle.FREE:
        main = gr.range_start >> 11
        if depth == 0:
            text = (
                f"{main}/-/-" if style is GroupAddressStyle.THREE_LEVEL else f"{main}/-"
            )
        else:
            text = f"{main}/{(gr.range_start >> 8) & 0x7}/-"
        names = ["", "", ""]
        names[min(depth, 2)] = gr.name.strip()
        rows.append(
            [*names, text, "", "", gr.description, "", gr.security_mode or "Auto"]
        )
    count = 0
    for child in sorted(gr.children, key=lambda c: c.range_start):
        count += _csv_range(child, rows, style, depth + 1)
    for ga in sorted(gr.group_addresses, key=lambda a: a.address):
        rows.append(
            [
                "",
                "",
                ga.name.strip(),
                format_ga(ga.address, style),
                _CSV_YES if ga.central else "",
                _CSV_YES if ga.unfiltered else "",
                ga.description,
                ga.datapoint_type or "",
                ga.security_mode or "Auto",
            ]
        )
        count += 1
    return count


def _write_range(
    gr: GroupRange, parent_el: ET.Element, style: GroupAddressStyle
) -> int:
    """Emit ``gr`` (and its subtree) under ``parent_el``; return addresses written below it."""
    el = ET.SubElement(parent_el, _RANGE_TAG)
    el.set("Name", gr.name)
    el.set("RangeStart", str(gr.range_start))
    el.set("RangeEnd", str(gr.range_end))
    if gr.description:
        el.set("Description", gr.description)
    if gr.security_mode and gr.security_mode != "Auto":
        el.set("Security", gr.security_mode)
    count = sum(
        _write_range(child, el, style)
        for child in sorted(gr.children, key=lambda c: c.range_start)
    )
    for ga in sorted(gr.group_addresses, key=lambda a: a.address):
        _write_address(ga, el, style)
        count += 1
    return count


def _write_address(
    ga: GroupAddress, parent_el: ET.Element, style: GroupAddressStyle
) -> None:
    el = ET.SubElement(parent_el, _ADDRESS_TAG)
    el.set("Name", ga.name)
    el.set("Address", format_ga(ga.address, style))
    if ga.central:
        el.set("Central", "true")
    if ga.unfiltered:
        el.set("Unfiltered", "true")
    if ga.datapoint_type:
        el.set("DPTs", ga.datapoint_type)
    if ga.description:
        el.set("Description", ga.description)
    if ga.security_mode and ga.security_mode != "Auto":
        el.set("Security", ga.security_mode)


def _detect_style(root: ET.Element) -> GroupAddressStyle:
    """Infer the style from the widest address notation used (default three-level).

    An export with no addresses keeps the three-level default (the common ETS case).
    """
    slashes = 0
    seen = False
    for ga in root.iter(_ADDRESS_TAG):
        if not (ga.get("Address") or ""):
            continue
        seen = True
        slashes = max(slashes, (ga.get("Address") or "").count("/"))
        if slashes >= 2:
            break
    if not seen:
        return GroupAddressStyle.THREE_LEVEL
    if slashes >= 2:
        return GroupAddressStyle.THREE_LEVEL
    if slashes == 1:
        return GroupAddressStyle.TWO_LEVEL
    return GroupAddressStyle.FREE


def _read_range(elem: ET.Element) -> GaRange:
    return GaRange(
        name=elem.get("Name", ""),
        range_start=int(elem.get("RangeStart", "0")),
        range_end=int(elem.get("RangeEnd", "0")),
        children=tuple(_read_range(child) for child in elem.findall(_RANGE_TAG)),
        security=_security(elem.get("Security")),
        description=elem.get("Description", ""),
    )


def _read_addresses(
    root: ET.Element, style: GroupAddressStyle
) -> tuple[list[GaAddress], list[str]]:
    """The group addresses, and the texts of those that are not valid."""
    addresses: list[GaAddress] = []
    invalid: list[str] = []
    for ga in root.iter(_ADDRESS_TAG):
        text = (ga.get("Address") or "").strip()
        if not text:
            continue
        try:
            value = parse_ga(text, style)
        except ValueError:
            invalid.append(text)
            continue
        central, unfiltered = ga.get("Central"), ga.get("Unfiltered")
        addresses.append(
            GaAddress(
                address=value,
                name=ga.get("Name", ""),
                datapoint_type=_normalize_dpt(ga.get("DPTs")),
                description=ga.get("Description", ""),
                security=_security(ga.get("Security")),
                central=None if central is None else _flag(central),
                unfiltered=None if unfiltered is None else _flag(unfiltered),
            )
        )
    return addresses, invalid


def _unknown_types(tokens: Iterable[str]) -> tuple[str, ...]:
    """Each of ``tokens`` that is no datapoint type, once."""
    unknown: dict[str, None] = {}
    for token in dict.fromkeys(tokens):
        try:
            normalize_datapoint_type(token)
        except ValueError:
            unknown[token] = None
    return tuple(unknown)


def _normalize_dpt(token: str | None) -> str | None:
    """ETS export tokens pass straight through; a malformed one is dropped, not fatal (the
    caller tells the user, see :attr:`GaExport.unknown_types`)."""
    try:
        return normalize_datapoint_type(token)
    except ValueError:
        logger.debug("ga-export: dropping unrecognized datapoint type %r", token)
        return None
