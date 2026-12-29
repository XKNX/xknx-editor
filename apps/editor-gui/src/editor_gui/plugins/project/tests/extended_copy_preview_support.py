from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from editor_gui.plugins.project.tests.extended_copy_support import _plugin, _row
from xknxeditor.app.plugins.project.extended_copy import (
    ExtendedCopyOptions,
    General,
    SourceKind,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga
from xknxeditor.proj.models import Device, GroupRange, Installation

_FREE = GroupAddressStyle.FREE


def _installation(proj: ProjectService) -> Installation:
    return proj._installation()  # pyright: ignore[reportPrivateUsage]


@dataclass
class _Site:
    """A project and what can be copied in it: ``sources`` per kind (one or more sets of ids)
    with the ``targets`` offered for them."""

    proj: ProjectService
    sources: dict[SourceKind, list[list[int]]]
    targets: dict[SourceKind, int]


_Rows = dict[str, dict[int, dict[str, Any]]]


def _everything(proj: ProjectService) -> _Rows:
    """Every element of the project by kind and id, with its name, address and place."""
    inst = _installation(proj)
    style = proj.group_address_style

    def range_text(group: GroupRange) -> str:
        if style is _FREE:
            return f"{group.range_start}-{group.range_end}"
        if group.parent_id is None:
            return str(group.range_start >> 11)
        return f"{group.range_start >> 11}/{(group.range_start >> 8) & 7}"

    lines = [line for area in inst.areas for line in area.lines]
    segments = [segment for line in lines for segment in line.segments]
    functions = [fn for space in inst.spaces for fn in space.functions]
    devices = [_row(proj, Device, d.node_id) for d in proj.devices]
    gas = [ga for group in inst.group_ranges for ga in group.group_addresses]
    return {
        "areas": {
            a.id: {"name": a.name, "address": str(a.address)} for a in inst.areas
        },
        "lines": {
            ln.id: {
                "name": ln.name,
                "address": f"{ln.area.address}.{ln.address}",
                "parent": ln.area_id,
            }
            for ln in lines
        },
        "segments": {s.id: {"name": s.name, "parent": s.line_id} for s in segments},
        "building_parts": {
            s.id: {"name": s.name, "parent": s.parent_id} for s in inst.spaces
        },
        "trades": {t.id: {"name": t.name, "parent": t.parent_id} for t in inst.trades},
        "functions": {
            fn.id: {
                "name": fn.name,
                "parent": fn.space_id,
                "links": [(r.role, r.group_address_id) for r in fn.group_addresses],
            }
            for fn in functions
        },
        "devices": {
            d.id: {
                "name": d.name,
                "description": d.description,
                "address": proj._svc.individual_address(proj._pid, d.id),  # pyright: ignore[reportPrivateUsage]
                "segment": d.segment_id,
                "space": d.space_id,
                "trades": [link.trade_id for link in d.trade_links],
                "links": {
                    co.ref_id: [
                        (link.group_address_id, link.is_sending)
                        for link in sorted(co.links, key=lambda link: link.id)
                    ]
                    for co in d.com_objects
                    if co.links
                },
            }
            for d in devices
        },
        "group_ranges": {
            r.id: {"name": r.name, "address": range_text(r), "parent": r.parent_id}
            for r in inst.group_ranges
        },
        "group_addresses": {
            ga.id: {
                "name": ga.name,
                "address": format_ga(ga.address, style),
                "parent": ga.group_range_id,
            }
            for ga in gas
        },
    }


def _made(before: _Rows, after: _Rows, kind: str) -> list[dict[str, Any]]:
    """The elements of ``kind`` made in between, in the order they were made."""
    return [
        after[kind][ident] for ident in sorted(after[kind]) if ident not in before[kind]
    ]


def _check(site: _Site, ids: list[int], options: ExtendedCopyOptions) -> dict[str, Any]:
    """Preview and copy ``ids``, compare the two and take the copy back; the preview."""
    proj = site.proj
    plugin = _plugin(proj)
    before = _everything(proj)
    preview, errors = plugin.tools_extended_copy_preview(ids, options)
    assert preview is not None, errors
    # The preview changes nothing.
    assert _everything(proj) == before
    told_before = proj.extended_copy_keeps_group_addresses(ids, options)
    steps = proj._svc.cursor(proj._pid)  # pyright: ignore[reportPrivateUsage]

    copied, errors = plugin.tools_extended_copy(ids, options, accept_losses=True)
    after = _everything(proj)
    assert errors == []

    for kind, shown in preview.items():
        if kind == "kept_group_addresses":
            continue
        expected = [row for row in shown if row.get("created", True)]
        if kind == "segments":
            # The main segments are made with their lines, before the others.
            expected.sort(key=lambda row: not row["main"])
        made = _made(before, after, kind)
        assert [row["name"] for row in made] == [row["name"] for row in expected], kind
        if kind == "devices":
            assert [row["description"] for row in made] == [
                row["description"] for row in expected
            ]
            assert [row["address"] or None for row in made] == [
                row["individual_address"] for row in expected
            ]
        elif "address" in (expected[0] if expected else {}):
            assert [row["address"] for row in made] == [
                row["address"] for row in expected
            ], kind
        # What was there is as it was.
        assert {i: after[kind][i] for i in before[kind]} == before[kind], kind
    _check_links(before, after, preview, options)
    _check_shared(before, after, preview)
    assert list(plugin.extended_copy_shared) == (
        preview["kept_group_addresses"] if copied else []
    )
    # The window tells it before the copy exactly when "Keep" is why.
    if options.associations is not General.KEEP:
        assert not told_before
    elif preview["devices"]:
        assert told_before == bool(preview["kept_group_addresses"])

    if copied:
        assert proj.undo()
    assert _everything(proj) == before
    assert proj._svc.cursor(proj._pid) == steps  # pyright: ignore[reportPrivateUsage]
    return preview


def _check_shared(before: _Rows, after: _Rows, preview: dict[str, Any]) -> None:
    """The group addresses shown as shared are those of the project the copied devices and
    functions really link."""
    linked = {
        ga
        for device in _made(before, after, "devices")
        for links in device["links"].values()
        for ga, _sending in links
    } | {
        ga
        for function in _made(before, after, "functions")
        for _role, ga in function["links"]
    }
    shared = sorted(linked & before["group_addresses"].keys())
    texts = {before["group_addresses"][ga]["address"] for ga in shared}
    assert set(preview["kept_group_addresses"]) == texts
    assert len(preview["kept_group_addresses"]) == len(texts)


def _check_links(
    before: _Rows,
    after: _Rows,
    preview: dict[str, Any],
    options: ExtendedCopyOptions,
) -> None:
    """Each device copy links, object by object, what its source links: the same group
    addresses, nothing, or those the preview shows for its copy."""
    ids = {row["address"]: ident for ident, row in after["group_addresses"].items()}
    texts = {ident: row["address"] for ident, row in before["group_addresses"].items()}
    new = {
        (row["copy"], row["source_group_address"]): (
            ids[row["address"]] if row["created"] else None
        )
        for row in preview["group_addresses"]
    }
    kept = {ids[address] for address in preview["kept_group_addresses"]}

    def target(copy: int, ga: int) -> int | None:
        if options.associations is General.LOSE:
            return None
        if options.associations is General.KEEP or ga in kept:
            return ga
        return new[(copy, texts[ga])]

    shown = [row for row in preview["devices"] if row["created"]]
    for row, made in zip(shown, _made(before, after, "devices"), strict=True):
        source = before["devices"][row["source_node_id"]]
        expected = {
            ref: linked
            for ref, links in source["links"].items()
            if (
                linked := [
                    (ga, sending)
                    for source_ga, sending in links
                    if (ga := target(row["copy"], source_ga)) is not None
                ]
            )
        }
        assert made["links"] == expected
        _check_place(before, source, made, options.effective())


def _check_place(
    before: _Rows,
    source: dict[str, Any],
    made: dict[str, Any],
    options: ExtendedCopyOptions,
) -> None:
    """A device copy is in the building part and the trade of its source, in new ones or in
    none, as the options say."""
    space, trades = options.building_parts.general, options.trades
    if options.source is SourceKind.BUILDING_PARTS:
        space = General.CREATE
    if options.source is SourceKind.TRADES:
        trades = General.CREATE
    if space is General.CREATE and source["space"] is not None:
        assert made["space"] is not None
        assert made["space"] not in before["building_parts"]
    else:
        assert made["space"] == (source["space"] if space is General.KEEP else None)
    if trades is General.CREATE:
        assert len(made["trades"]) == 1 and made["trades"][0] not in before["trades"]
    else:
        assert made["trades"] == (source["trades"] if trades is General.KEEP else [])
