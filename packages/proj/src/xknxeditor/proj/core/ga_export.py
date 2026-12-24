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
security, and the 4-column form with names and address only).
"""

import csv
import io
import logging
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
    RangeNames,
    format_ga,
    parse_ga,
)
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.group_range_search import GroupRangeSearch
from xknxeditor.proj.core.import_folders import ImportFolders
from xknxeditor.proj.core.skeleton import DEFAULT_INSTALLATION, seed_new_project
from xknxeditor.proj.core.whole_file import write_whole
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import GroupAddress, GroupRange, Installation, Project

logger = logging.getLogger(__name__)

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
    ``invalid`` are the addresses, as written in the file, of the entries left out because
    their address is not valid."""

    style: GroupAddressStyle
    ranges: tuple[GaRange, ...] = ()
    addresses: tuple[GaAddress, ...] = field(default=())
    invalid: tuple[str, ...] = ()


@dataclass(frozen=True)
class NewGaProject:
    """What :func:`import_ga_export` made: the project's id and its number of group addresses,
    the addresses as written in the file that were left out because they are not valid, and those
    that are in the file more than once."""

    project_id: str
    added: int
    invalid: tuple[str, ...] = ()
    repeated: tuple[str, ...] = ()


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
    except ET.ParseError:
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
        style=style, ranges=ranges, addresses=tuple(addresses), invalid=tuple(invalid)
    )


def read_group_address_file(path: Path | str) -> GaExport:
    """Read a group address export, XML or CSV, into its style, range tree and addresses."""
    if is_ga_export(path):
        return read_ga_export(path)
    return read_ga_csv(path)


def read_ga_csv(path: Path | str) -> GaExport:
    """Parse a CSV group address export in any of its layouts (see :data:`CSV_LAYOUTS`).

    A row whose address ends in ``-`` is a main (``1/-/-``) or middle group (``1/2/-``);
    the others are group addresses. A header line is skipped. Raises ``ValueError`` for a
    file without any group address.
    """
    rows, invalid = _csv_canonical_rows(_csv_rows(Path(path).read_bytes()))
    addresses_text = [row[3] for row in rows if not row[3].endswith("-")]
    if not addresses_text:
        raise ValueError(f"{path} contains no group addresses")
    slashes = max(text.count("/") for text in addresses_text)
    style = (
        GroupAddressStyle.THREE_LEVEL
        if slashes >= 2
        else GroupAddressStyle.TWO_LEVEL
        if slashes == 1
        else GroupAddressStyle.FREE
    )

    # Main group -> its row (name, security, description) and its middle groups' rows.
    mains: dict[int, tuple[_CsvGroup | None, dict[int, _CsvGroup]]] = {}
    addresses: list[GaAddress] = []
    for cells in rows:
        text = cells[3]
        parts = text.split("/")
        if parts[-1] == "-":
            main = int(parts[0])
            own, middles = mains.setdefault(main, (None, {}))
            if len(parts) == 3 and parts[1] != "-":
                middles[int(parts[1])] = _CsvGroup(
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


def _csv_canonical_rows(rows: list[list[str]]) -> tuple[list[list[str]], list[str]]:
    """The data rows as ``main name, middle name, address name, address text, central,
    unfiltered, description, datapoint type, security`` whatever the file's layout.

    Also the addresses of the rows that do not fit this layout. Rows without a digit there
    are a header or empty."""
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
    if not found:
        return [], []
    layout = max(CSV_LAYOUTS, key=found.count)
    width = {"3/1": 4, "1/3": 4, "1/1": 2, "3/3": 6}[layout]
    first = width - (3 if layout.endswith("/3") else 1)
    others = [
        "/".join(cell.strip() for cell in row[first:width])
        for row, row_layout in zip(rows, layouts, strict=True)
        if row_layout != layout
    ]
    invalid = [text for text in others if any(c.isdigit() for c in text)]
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
    canonical: list[list[str]] = []
    for cells, parts in zip(data, numbers, strict=True):
        if layout.endswith("/1"):
            text = cells[width - 1]
        elif levels == 1:
            text = parts[0]
        else:
            text = "/".join(parts + ["-"] * (levels - len(parts)))
        if layout.startswith("3/"):
            names = cells[:3]
        else:
            levels_of = text.split("/")
            names = ["", "", ""]
            if levels_of[-1] != "-":
                names[2] = cells[0]
            elif levels_of[1] == "-":
                names[0] = cells[0]
            else:
                names[1] = cells[0]
        canonical.append([*names, text, *(cells[width:] + [""] * 5)[:5]])
    return canonical, invalid


def _csv_numbers(cells: list[str]) -> list[str]:
    """The address numbers of an x/3 row, without the empty trailing levels."""
    parts = list(cells)
    while parts and not parts[-1]:
        parts.pop()
    return parts


def _csv_rows(data: bytes) -> list[list[str]]:
    """Decode (UTF-8 with or without BOM, else Windows-1252) and split a CSV export."""
    if data.startswith(b"\xef\xbb\xbf"):
        text = data[3:].decode("utf-8")
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    first = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = max("\t;,", key=first.count)
    return list(csv.reader(io.StringIO(text), delimiter=delimiter, quotechar='"'))


def _security(text: str | None) -> str | None:
    """``On``/``Off`` as given; ``Auto`` (the default) and anything else are ``None``."""
    value = (text or "").strip().capitalize()
    return value if value in ("On", "Off") else None


def _flag(text: str) -> bool | None:
    """A yes/no column; ``None`` when empty."""
    value = text.strip().lower()
    if not value:
        return None
    return value in ("1", "true", "yes", "x", "ja", "on")


def import_ga_export(
    source: Path | str,
    dest: Path | str,
    *,
    project_id: str | None = None,
    project_name: str | None = None,
    range_names: RangeNames | None = None,
) -> NewGaProject:
    """Parse ``source`` (a GA export) and write it as a new project at ``dest``.

    An existing ``dest`` is overwritten (an import is a fresh project). The project has no
    devices - a GA export does not carry any. ``project_name`` sets the project/building name;
    the caller passes the user-chosen name because ``dest`` may be a temp file whose stem is not
    meaningful (see the GUI facade's atomic swap).

    The groups are the ones the import into an open project makes: an address the file has no
    group for gets the default ones, named by ``range_names``. Of an address that is in the file
    more than once, later entries overwrite the values of earlier ones.
    """
    export = read_group_address_file(source)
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
            search = GroupRangeSearch(ranges, last_of_equal=True)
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
        pid, len(added), export.invalid, tuple(repeated_addresses(export))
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


def _open_source(source: Path) -> Engine:
    """The project to export. A missing file is not made anew, as SQLite would."""
    if not source.is_file():
        raise FileNotFoundError(
            f"The project file {source} was renamed, moved or deleted"
        )
    return make_engine(url_for(source))


def write_ga_export(source: Path | str, dest: Path | str) -> int:
    """Read the project at ``source`` (``.xknx``) and write its group-address tree to ``dest``.

    The inverse of :func:`import_ga_export`: only the group-address tree is written - the
    ``<GroupRange>`` folders with their address windows and the group addresses under them,
    each with name, datapoint type and description. No devices, topology or product data,
    matching what an ETS GA export carries. The range nesting is reproduced verbatim so the
    file re-imports to the same tree. Returns the number of addresses written. An existing
    ``dest`` is overwritten.
    """
    engine = _open_source(Path(source))
    try:
        with Session(engine) as session:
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
    finally:
        engine.dispose()

    tree = ET.ElementTree(root_el)
    ET.indent(tree, space="  ")
    # Byte layout of the exports this format comes from: UTF-8 BOM, standalone declaration, CRLF.
    body = ET.tostring(root_el, encoding="unicode")
    declaration = '<?xml version="1.0" encoding="utf-8" standalone="yes"?>'
    text = f"{declaration}\n{body}".replace("\n", "\r\n")
    write_whole(dest, b"\xef\xbb\xbf" + text.encode())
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
    source: Path | str,
    dest: Path | str,
    *,
    layout: str = "3/1",
    separator: str = "\t",
    header: bool = False,
) -> GaCsvExport:
    """Write the group-address tree of the project at ``source`` to ``dest`` as CSV.

    ``layout`` is one of :data:`CSV_LAYOUTS`; ``header`` adds a line with the column names.
    In layout 3/1 there is one row per main group (``1/-/-``), middle group (``1/2/-``) and group
    address, with the main, middle and address name in three columns, followed by address,
    central, unfiltered, description, datapoint type and security. Names are trimmed, every
    field is quoted, lines end with CRLF and the text is Windows-1252, like the exports this
    format comes from. Other characters become question marks, which the result counts;
    :func:`write_ga_export` keeps them."""
    rows: list[list[str]] = []
    engine = _open_source(Path(source))
    try:
        with Session(engine) as session:
            project = session.query(Project).one()
            style = GroupAddressStyle(project.group_address_style)
            roots = (
                session.query(GroupRange)
                .filter(GroupRange.parent_id.is_(None))
                .order_by(GroupRange.range_start)
                .all()
            )
            count = sum(_csv_range(gr, rows, style, 0) for gr in roots)
    finally:
        engine.dispose()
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


def _normalize_dpt(token: str | None) -> str | None:
    """ETS export tokens pass straight through; a malformed one is dropped, not fatal."""
    try:
        return normalize_datapoint_type(token)
    except ValueError:
        logger.warning("ga-export: dropping unrecognized datapoint type %r", token)
        return None
