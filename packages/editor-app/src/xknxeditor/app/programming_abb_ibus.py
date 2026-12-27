"""Operations of the ABB i-bus tab and MCP tools: a page read or an action of a device."""

from __future__ import annotations

import logging
import os
import zipfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from xknxeditor.vendor.ibus import (
    clear_descriptions,
    description_files,
    device_for,
    manufacturers,
    parse_application,
    set_descriptions,
)
from xknxeditor.vendor.ibus.bus import Bus, Programmer
from xknxeditor.vendor.ibus.model import Device as IbusDevice
from xknxeditor.vendor.ibus.model import (
    Label,
    PageState,
    ParamValue,
    Report,
    Row,
    Table,
    Value,
    Values,
)

# Project generation, node id, application id and individual address.
Target = tuple[int, int, str, str]

if TYPE_CHECKING:
    from xknxeditor.app.dali_lamps import LampNumbers
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService


# The device descriptions read from a file of the i-bus Tool, kept in the config folder.
DESCRIPTIONS_FILE = "ibus_descriptions.zip"

logger = logging.getLogger(__name__)


def ibus_device(app_id: str | None) -> IbusDevice | None:
    """The device of the ABB i-bus Tool behind an application, None for others."""
    return device_for(app_id)


def restore_descriptions(folder: Path) -> tuple[str, ...]:
    """Load the device descriptions kept in ``folder`` by :func:`keep_descriptions`; the
    families. A damaged file is reported in the log and left alone."""
    path = folder / DESCRIPTIONS_FILE
    if not path.is_file():
        return ()
    try:
        with zipfile.ZipFile(path) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        return set_descriptions(files)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        logger.warning("The device descriptions in %s are not readable: %s", path, exc)
        return ()


def keep_descriptions(files: Mapping[str, bytes], folder: Path) -> tuple[str, ...]:
    """Load device descriptions read with ``read_descriptions`` and keep every loaded one in
    ``folder`` for the next start; the families of ``files``."""
    previous = description_files()
    families = set_descriptions(files)
    path = folder / DESCRIPTIONS_FILE
    temporary = path.with_suffix(".tmp")
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in description_files().items():
                archive.writestr(name, data)
        os.replace(temporary, path)
    except OSError:
        # Not kept, so not loaded either: the next start would lack them.
        clear_descriptions()
        if previous:
            set_descriptions(previous)
        temporary.unlink(missing_ok=True)
        raise
    return families


@dataclass(frozen=True)
class GuardedOperation:
    """An operation bound to its project and device while the connection is set up."""

    project: ProjectService
    target: Target
    execute: Callable[[Programmer], Awaitable[PageState | Report | None]]

    def validate_device(self, device: Device) -> None:
        from xknxeditor.app.plugins.project.abb_ibus.strings import S

        generation, node_id, app_id, address = self.target
        current = self.project.find_device_by_node_id(node_id)
        if (
            self.project.generation != generation
            or current is None
            or any(
                d.node_id != node_id
                or d.individual_address != address
                or d.app is None
                or d.app.id != app_id
                for d in (device, current)
            )
        ):
            raise ValueError(S.DEVICE_CHANGED)

    async def __call__(self, programmer: Programmer) -> PageState | Report | None:
        return await self.execute(programmer)


@dataclass(frozen=True)
class Operation:
    """A page read (no ``action``) or an action, its arguments checked."""

    device: IbusDevice
    page: str
    channel: int
    action: str | None = None
    args: Mapping[str, ParamValue] = field(default_factory=dict[str, ParamValue])
    row: str | None = None
    edits: Mapping[str, Mapping[str, ParamValue]] = field(
        default_factory=dict[str, Mapping[str, ParamValue]]
    )
    item: ParamValue | None = None
    # Its rows may stand for other devices afterwards (swapped addresses).
    renumbers: bool = False
    # The project's application number and version, which the device has to run, and
    # the manufacturers whose application it may be.
    number: int = field(kw_only=True)
    version: int = field(kw_only=True)
    manufacturers: frozenset[int] = field(kw_only=True)

    @property
    def writes(self) -> bool:
        # Every request is written into a request property of the device, reads too.
        return True

    async def __call__(self, programmer: Programmer) -> PageState | Report | None:
        bus = Bus(programmer)
        await self.device.identify(bus, self.number, self.version, self.manufacturers)
        if self.action is None:
            return await self.device.read(bus, self.page, self.channel, item=self.item)
        return await self.device.run(
            bus,
            self.page,
            self.action,
            self.channel,
            self.args,
            row=self.row,
            edits=self.edits,
            item=self.item,
        )


def prepare_operation(
    app_id: str | None,
    page: str,
    *,
    channel: int = 0,
    action: str | None = None,
    args: Mapping[str, object] | None = None,
    row: str | None = None,
    edits: Mapping[str, Mapping[str, object]] | None = None,
    item: object = None,
) -> Operation:
    """Check the application, the page, the channel and every argument before queuing or
    connecting."""
    device = ibus_device(app_id)
    parsed = parse_application(app_id)
    if device is None or parsed is None:
        raise ValueError("Not a device of the ABB i-bus Tool")
    _, number, version = parsed
    makers = manufacturers(number, version)
    found = device.page(page)
    device.check_channel(channel)
    if found.item is None and item is not None:
        raise ValueError(f"{page} is not about one item")
    checked_item = (
        None
        if found.item is None
        else found.item.check(found.item.default if item is None else item)
    )
    if action is None:
        if args or row is not None or edits:
            raise ValueError("Reading a page takes no arguments, row or changes")
        return Operation(
            device,
            page,
            channel,
            item=checked_item,
            number=number,
            version=version,
            manufacturers=makers,
        )
    target, table = found.action(action)
    checked_args = target.check(args or {})
    applies = table is not None and target is table.apply
    on_row = table is not None and not applies
    if on_row and not row:
        raise ValueError(f"{action} needs a row of {table.key if table else ''}")
    if not on_row and row is not None:
        raise ValueError(f"{action} does not run on a row")
    if not applies and edits:
        raise ValueError(f"{action} does not write changed cells")
    checked_edits: dict[str, dict[str, ParamValue]] = {}
    if table is not None and applies:
        checked_edits = _check_edits(table, edits or {})
        if not checked_edits:
            raise ValueError("No changes to write")
    return Operation(
        device,
        page,
        channel,
        action,
        checked_args,
        row if on_row else None,
        checked_edits,
        checked_item,
        target.renumbers,
        number=number,
        version=version,
        manufacturers=makers,
    )


def with_lamp_numbers(
    lamps: LampNumbers, node_id: int, operation: Operation, version: int
) -> Callable[[Programmer], Awaitable[PageState | Report | None]]:
    """``operation`` for the addresses of ``version``: an action on a row, an item or changed
    cells is refused when the DALI devices may have got other addresses since, and one that
    gives them other addresses makes what was read before old."""
    from xknxeditor.app.plugins.project.abb_ibus.strings import S

    line = operation.channel
    run: Callable[[Programmer], Awaitable[PageState | Report | None]] = operation
    if operation.renumbers:
        run = lamps.renumbering(node_id, line, run)
    if operation.action is not None and (
        operation.row is not None or operation.edits or operation.item is not None
    ):
        run = lamps.expecting(node_id, line, version, run, S.ADDRESSES_CHANGED)
    return run


def _check_edits(
    table: Table, edits: Mapping[str, Mapping[str, object]]
) -> dict[str, dict[str, ParamValue]]:
    columns = {c.key: c.edit for c in table.columns if c.edit is not None}
    checked: dict[str, dict[str, ParamValue]] = {}
    for row, cells in edits.items():
        if type(row) is not str:
            raise ValueError("A row key must be text")
        for column, value in cells.items():
            edit = columns.get(column)
            if edit is None:
                raise ValueError(f"{column} of {table.key} cannot be changed")
            checked.setdefault(row, {})[column] = edit.check(value)
    return checked


def format_value(value: Value, translate: Callable[[str], str], unit: str = "") -> str:
    """A value as the ABB i-bus tab shows it, its texts translated by ``translate``
    (``str`` for English)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        from xknxeditor.app.plugins.project.abb_ibus.strings import yes_no

        return yes_no(value, translate)
    if isinstance(value, Label):
        return translate(value.text)
    if isinstance(value, float):
        text = f"{value:.6f}".rstrip("0").rstrip(".")
    else:
        text = str(value)
    return f"{text} {unit}" if unit else text


def report_text(
    report: Report,
    translate: Callable[[str], str],
    device_name: str,
    address: str,
) -> str:
    """A report as a text file: the device, then each part under its heading, values as
    lines and tables as aligned columns; the labels translated by ``translate``."""
    from xknxeditor.app.plugins.project.abb_ibus.strings import individual_address

    lines = [device_name] if device_name else []
    lines.append(f"{individual_address(translate)}: {address}")
    for part in report.parts:
        lines += ["", translate(part.heading.text)]
        lines += [translate(note.text) for note in part.state.notes]
        for block in part.page.blocks:
            lines += ["", translate(block.title)]
            if isinstance(block, Values):
                values = part.state.values.get(block.key, {})
                lines += [
                    f"{translate(f.label)}: {format_value(values[f.key], translate, f.unit)}"
                    for f in block.fields
                    if f.key in values
                ]
            else:
                lines += _columns(block, part.state.rows.get(block.key, []), translate)
    return "\n".join(lines) + "\n"


def _columns(
    table: Table, rows: list[Row], translate: Callable[[str], str]
) -> list[str]:
    header = [
        "#",
        *(
            translate(c.label) + (f" ({c.unit})" if c.unit else "")
            for c in table.columns
        ),
    ]
    cells = [
        [
            format_value(row.label, translate),
            *(format_value(row.cells.get(c.key), translate) for c in table.columns),
        ]
        for row in rows
    ]
    widths = [
        max(len(line[i]) for line in (header, *cells)) for i in range(len(header))
    ]
    return [
        "  ".join(t.ljust(w) for t, w in zip(line, widths, strict=True)).rstrip()
        for line in (header, *cells)
    ]
