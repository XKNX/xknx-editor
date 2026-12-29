"""Compare two devices: header, parameters and group objects — added / removed / changed.

:func:`diff_devices` is pure over :class:`DeviceSnapshot` (no imgui, no DB), so it is unit-tested
directly. :func:`snapshot_device` builds a snapshot from a live UI ``Device`` plus the project
service's link resolvers. Parameters and com-objects are keyed by their application ref id, so two
instances of the SAME application line up and two different applications fall out as all
added/removed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace

from xknxeditor.app.device import (
    ComObject,
    ComObjectFlags,
    Device,
    com_object_display_name,
    flag_letter,
    priority_text,
)
from xknxeditor.app.device_channels import instance_label, repeated_labels
from xknxeditor.app.device_info import application_version_text
from xknxeditor.app.float_format import same_number
from xknxeditor.app.messages import S
from xknxeditor.app.parameter_search import is_decimal, shows_as_text, value_display
from xknxeditor.app.time_format import time_pattern, unit_ms
from xknxeditor.prod.parser_v2.ui import (
    UiNode,
    UiParameter,
    UiParameterBlock,
    UiTab,
)
from xknxeditor.prod.parser_v2.ui.parameter import TimeWidget

# A single group-object link as the resolvers return it: a group-address id and the sending flag.
LinkInfo = tuple[int, bool]
LinksResolver = Callable[[int], Iterable[LinkInfo]]
AddressResolver = Callable[[int], str]


@dataclass(frozen=True)
class ParamCell:
    label: str
    value: str  # as stored
    text: str | None = None  # as the parameter page shows it, None: like ``value``
    decimal: bool = False  # whether the value is a decimal number

    @property
    def shown(self) -> str:
        return self.value if self.text is None else self.text


@dataclass(frozen=True)
class CoCell:
    name: str
    dpt: str
    flags: str  # letters, e.g. "C R - T - -"
    priority: str
    links: tuple[tuple[str, bool], ...]  # (group address, is_sending), sending first


@dataclass(frozen=True)
class DeviceSnapshot:
    header: dict[
        str, str
    ]  # field label -> value (Name / Address / Product / Application)
    parameters: dict[str, ParamCell]  # keyed by parameter ref id
    com_objects: dict[str, CoCell]  # keyed by com-object ref id


@dataclass(frozen=True)
class DiffRow:
    key: str
    label: str  # human label shown in the first column
    kind: str  # "added" | "removed" | "changed" | "same"
    a: str  # value on device A ("" when absent)
    b: str  # value on device B ("" when absent)
    # The values of a parameter as they are stored, where ``a`` and ``b`` are what is shown.
    stored: tuple[str, str] | None = None


@dataclass(frozen=True)
class DeviceDiffResult:
    header: list[DiffRow]
    parameters: list[DiffRow]
    com_objects: list[DiffRow]

    @property
    def sections(self) -> list[list[DiffRow]]:
        return [self.header, self.parameters, self.com_objects]

    @property
    def difference_count(self) -> int:
        return sum(1 for s in self.sections for r in s if r.kind != "same")


def diff_devices(a: DeviceSnapshot, b: DeviceSnapshot) -> DeviceDiffResult:
    """Report how device ``b`` differs from device ``a`` across header, parameters and com-objects."""
    return DeviceDiffResult(
        header=_rows(a.header, b.header, lambda key, _v: key, lambda v: v),
        parameters=_parameter_rows(a.parameters, b.parameters),
        com_objects=_rows(a.com_objects, b.com_objects, lambda _k, v: v.name, _co_text),
    )


def _rows[T](
    a: dict[str, T],
    b: dict[str, T],
    label_for: Callable[[str, T], str],
    text_for: Callable[[T], str],
) -> list[DiffRow]:
    """Diff two keyed dicts into rows, in sorted key order (present-only = added/removed)."""
    rows: list[DiffRow] = []
    for key in sorted(a.keys() | b.keys()):
        va, vb = a.get(key), b.get(key)
        at = text_for(va) if va is not None else ""
        bt = text_for(vb) if vb is not None else ""
        label = label_for(key, va if va is not None else vb)  # type: ignore[arg-type]
        if va is None:
            kind = "added"
        elif vb is None:
            kind = "removed"
        elif at == bt:
            # Compare the VALUE only; the label may legitimately differ between the two devices
            # (it carries the per-device channel/section name) without that being a difference.
            kind = "same"
        else:
            kind = "changed"
        rows.append(DiffRow(key, label, kind, at, bt))
    return rows


def _parameter_rows(a: dict[str, ParamCell], b: dict[str, ParamCell]) -> list[DiffRow]:
    """The rows of the parameters: their values as shown, but whether one differs is told by what
    is stored. Different values with the same text have the stored value after it."""
    rows: list[DiffRow] = []
    for row in _rows(a, b, lambda _k, v: v.label, lambda v: v.shown):
        va, vb = a.get(row.key), b.get(row.key)
        row = replace(row, stored=(va.value if va else "", vb.value if vb else ""))
        if va is not None and vb is not None:
            if _same_parameter_value(va, vb):
                row = replace(row, kind="same")
            elif row.a == row.b:
                row = replace(
                    row,
                    kind="changed",
                    a=f"{row.a} ({va.value})",
                    b=f"{row.b} ({vb.value})",
                )
            else:
                row = replace(row, kind="changed")
        rows.append(row)
    return rows


def _same_parameter_value(a: ParamCell, b: ParamCell) -> bool:
    if a.decimal and b.decimal:
        return same_number(a.value, b.value)
    return a.value == b.value


def _co_text(cell: CoCell) -> str:
    """One-line summary of a com-object cell for the diff column; the group addresses it sends
    on carry the letter of the Transmit flag."""
    priority = priority_text(cell.priority) if cell.priority else ""
    parts = [p for p in (cell.dpt, cell.flags, priority) if p]
    if cell.links:
        letter = flag_letter("transmit")
        parts.append(
            "-> "
            + " ".join(
                f"{addr} ({letter})" if sending else addr
                for addr, sending in cell.links
            )
        )
    return "  ·  ".join(parts)


# --- snapshot building (from a live UI Device) -----------------------------------------------


def snapshot_device(
    device: Device, get_links: LinksResolver, get_address: AddressResolver
) -> DeviceSnapshot:
    """Build a :class:`DeviceSnapshot` from a UI ``Device``. ``get_links`` maps a com-object's
    ``db_id`` to its ``(group_address_id, is_sending)`` links; ``get_address`` maps a group-address
    id to its formatted address."""
    header = {
        "Name": device.name or "",
        "Address": device.individual_address or "",
        "Product": device.product_name or "",
        "Application": _app_label(device),
    }
    # Key parameters by their application-relative ref (strip the app-program prefix): two devices
    # of the same product but a different application version qualify their refs with different
    # program ids, so without this their parameters never line up (all added/removed instead of
    # changed). Com-objects use the object number for the same reason (see below).
    prog = getattr(device.app, "program", None)
    app_prefix = f"{prog.id}_" if prog is not None and getattr(prog, "id", "") else ""
    parameters = {
        _strip_prefix(p.ref_id, app_prefix): ParamCell(
            label=" > ".join([*path, p.label]) if path else p.label,
            value=p.value,
            text=_parameter_text(p),
            decimal=is_decimal(p),
        )
        for p, path in walk_parameters(device.get_ui(), [])
    }
    # Key com-objects by their object number (zero-padded so the sort is numeric), not the ref id:
    # the number is the stable per-device object identity, so the SAME object lines up across two
    # devices even when they carry different channel names / group addresses (then the row is a
    # "changed" one showing both sides, instead of two unmatched added/removed rows).
    com_objects = {
        f"{co.number:05d}": CoCell(
            name=com_object_display_name(co) or co.name,
            dpt=(co.dpt.code if co.dpt.major else ""),
            flags=_flag_letters(co.flags),
            priority=co.priority or "",
            links=_device_links(co, get_links, get_address),
        )
        for co in device.get_visible_com_objects()
    }
    return DeviceSnapshot(header=header, parameters=parameters, com_objects=com_objects)


def _parameter_text(param: UiParameter) -> str:
    """The value of ``param`` as the parameter page shows it, with the text after its field and
    the unit of a time that has no display format. A parameter the page shows as text has no
    unit there."""
    text = value_display(param, param.value)
    widget = param.widget
    if text and isinstance(widget, TimeWidget) and not shows_as_text(param):
        unit = widget.unit.value
        hint = widget.hint.value if widget.hint is not None else None
        if unit_ms(unit) is None or time_pattern(hint) is None:
            text = f"{text} {S.time_unit(unit)}"
    return f"{text} {param.suffix}" if text and param.suffix else text


def _app_label(device: Device) -> str:
    app = device.app
    if app is None:
        return ""
    version = application_version_text(app.facts.application_version)
    return f"{app.name} ({version})" if app.name else version


def _strip_prefix(ref_id: str, prefix: str) -> str:
    return ref_id[len(prefix) :] if prefix and ref_id.startswith(prefix) else ref_id


def walk_parameters(
    nodes: Iterable[UiNode], path: list[str], *, once: bool = False, inside: str = ""
) -> Iterator[tuple[UiParameter, list[str]]]:
    """Yield ``(UiParameter, section_path)`` for every parameter leaf, carrying the names of the
    enclosing tabs/blocks so a label that repeats across channels (e.g. "Description of objects")
    can be shown with its section ("Channel 1 > Description of objects"). With ``once`` a block
    named as the one it is in (``inside``: that name, as the application has it) is left out."""
    nodes = tuple(nodes)
    for node, name in zip(nodes, _section_names(nodes), strict=True):
        if isinstance(node, UiParameter):
            yield node, path
        elif isinstance(node, UiTab | UiParameterBlock):
            own = _own_name(node)
            told = once and name == own == inside
            yield from walk_parameters(
                node.children,
                [*path, name] if name and not told else path,
                once=once,
                inside=own or inside,
            )


def _own_name(node: UiTab | UiParameterBlock) -> str:
    return (node.text or node.name or "").strip()


def _section_names(nodes: tuple[UiNode, ...]) -> list[str]:
    """What each of the siblings ``nodes`` is called, "" for one without a name: as on the
    parameter page. Where that calls blocks of separate modules the same, as each module counts
    its instances from 1, they are numbered in their order: "Channel 1 (1)", "Channel 1 (2)"."""
    repeated = repeated_labels(nodes)
    names: list[str] = []
    modules: dict[str, list[str]] = {}
    for node in nodes:
        name = ""
        if isinstance(node, UiTab | UiParameterBlock) and _own_name(node):
            name = instance_label(node, repeated).strip()
            module = _module_instance(node)
            if module not in (alike := modules.setdefault(name, [])):
                alike.append(module)
        names.append(name)
    return [
        f"{name} ({modules[name].index(_module_instance(node)) + 1})"
        if isinstance(node, UiTab | UiParameterBlock) and len(modules.get(name, ())) > 1
        else name
        for node, name in zip(nodes, names, strict=True)
    ]


def _module_instance(node: UiTab | UiParameterBlock) -> str:
    """The id of the module instance ``node`` is from, "" for one of the application itself."""
    match = re.match(r".*_MI-[\d-]+", node.id or "")
    return match.group() if match else ""


_FLAG_LETTERS = (
    ("communication", "C"),
    ("read", "R"),
    ("write", "W"),
    ("transmit", "T"),
    ("update", "U"),
    ("read_on_init", "I"),
)


def _flag_letters(flags: ComObjectFlags) -> str:
    """``C R - T - -`` style flag summary; an unset flag shows ``-``."""
    return " ".join(
        flag_letter(attr) if getattr(flags, attr, False) else "-"
        for attr, _letter in _FLAG_LETTERS
    )


def _device_links(
    co: ComObject, get_links: LinksResolver, get_address: AddressResolver
) -> tuple[tuple[str, bool], ...]:
    """Linked group addresses as ``(address, is_sending)``, sending first, else by address (the
    order they were linked in is no difference); empty when unlinked."""
    if co.db_id is None:
        return ()
    links = [
        (addr, sending)
        for ga_id, sending in get_links(co.db_id)
        if (addr := get_address(ga_id))
    ]
    return tuple(
        sorted(
            links,
            key=lambda link: (not link[1], [int(part) for part in link[0].split("/")]),
        )
    )
