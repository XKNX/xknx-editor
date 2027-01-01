"""Target-kind checks for Paste Special: a refused paste leaves the project and its history as they were."""

from __future__ import annotations

from pathlib import Path
from typing import get_args

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.extended_copy import (
    CopyOptionsError,
    ExtendedCopyOptions,
    SourceKind,
)
from xknxeditor.app.plugins.project.paste import (
    _ALLOWED_TARGETS,
    PasteError,
    PasteKind,
    PasteTarget,
    TargetKind,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import GroupAddressCopy, PasteOptions

_APP_ID = "M-0008_A-7072-21-5CC3-O000A"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = (
            parent
            / "packages"
            / "prod"
            / "tests"
            / "fixtures"
            / "gira_2gang_button_interface.knxprod"
        )
        if cand.exists():
            return cand
    raise FileNotFoundError("gira_2gang_button_interface.knxprod not found")


def _addresses(proj: ProjectService) -> dict[str, str]:
    return {ga.address: ga.name for ga in proj.group_addresses}


def _state(proj: ProjectService) -> tuple[object, ...]:
    return (
        [(d.node_id, d.individual_address) for d in proj.devices],
        [
            (
                a.id,
                [(ln.id, [s.id for s in ln.segments]) for ln in proj.get_lines(a.id)],
            )
            for a in proj.get_areas()
        ],
        proj.get_trade_tree(),
        proj.get_space_tree(),
        proj.get_group_range_tree(),
        _addresses(proj),
        [entry.id for entry in proj.history()],
        proj.can_redo(),
    )


def _redo_branch(proj: ProjectService) -> None:
    """Leave an undone step, which a refused paste has to keep."""
    proj.set_project_name("undone")
    assert proj.undo()


@pytest.fixture
def project_with_all_kinds(
    tmp_path: Path,
) -> tuple[ProjectService, dict[PasteKind, int], dict[TargetKind, int]]:
    """A project where every PasteKind has a source and every TargetKind has an existing id
    that also exists in other element tables (so wrong-table lookups would succeed)."""
    cat = CatalogService(tmp_path / "c.xknxcatalog")
    cat.import_knxprod(_fixture())
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")

    product = next(p for p in cat.get_products() if p.application_id == _APP_ID)
    app = cat.get_application(_APP_ID)
    assert app is not None
    device_id = proj.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        "Switch",
        app,
    )
    assert device_id is not None

    building = proj.get_space_tree()[0].id
    floor = proj.create_space(building, "Floor", "Ground floor")
    assert floor is not None
    room = proj.create_space(floor, "Room", "Kitchen")
    assert room is not None

    trade = proj.create_trade(None, "Lighting")
    assert trade is not None
    trade_2 = proj.create_trade(None, "Shading")
    assert trade_2 is not None

    function = proj.create_function(room, "FT-1", "Ceiling light")
    assert function is not None

    ga = proj.create_group_address_value(0x0901, "Light")  # creates main=1, middle=2
    assert ga is not None
    main_group = proj.get_group_range_tree()[0]
    middle_group = main_group.children[0]

    area_2 = proj.create_area(2, "Area 2")
    assert area_2 is not None
    areas = proj.get_areas()
    line_id = proj.create_line(areas[0].id, 5, "Line 5")
    assert line_id is not None
    line = next(ln for ln in proj.get_lines(areas[0].id) if ln.id == line_id)
    segment_id = line.main_segment_id
    assert segment_id is not None

    sources: dict[PasteKind, int] = {
        "device": device_id,
        "space": floor,
        "trade": trade,
        "function": function,
        "group_address": ga,
        "group_range": middle_group.id,
        "line": line.id,
        "segment": segment_id,
    }
    # Use id 2 for every target kind (and 1 for group_range so middle_group could fit in it
    # if the target kind were ignored).
    targets: dict[TargetKind, int] = {
        "space": floor,
        "trade": trade_2,
        "segment": segment_id,
        "line": line.id,
        "area": area_2,
        "group_range": main_group.id,
    }
    return proj, sources, targets


_FITTING_PAIRS: dict[PasteKind, tuple[TargetKind, ...]] = {
    "device": ("segment", "space", "trade"),
    "space": ("space",),
    "trade": ("trade",),
    "function": ("space",),
    "group_address": ("group_range",),
    "group_range": ("group_range",),
    "line": ("area",),
    "segment": ("line",),
}

_MISMATCHED_PAIRS = [
    (kind, target_kind)
    for kind in get_args(PasteKind)
    for target_kind in get_args(TargetKind)
    if target_kind not in _FITTING_PAIRS[kind]
]


def test_every_paste_kind_is_in_allowed_targets() -> None:
    assert _ALLOWED_TARGETS == _FITTING_PAIRS


@pytest.mark.parametrize(("kind", "target_kind"), _MISMATCHED_PAIRS)
def test_mismatched_target_kind_raises_target_error(
    project_with_all_kinds: tuple[
        ProjectService, dict[PasteKind, int], dict[TargetKind, int]
    ],
    kind: PasteKind,
    target_kind: TargetKind,
) -> None:
    proj, sources, targets = project_with_all_kinds
    _redo_branch(proj)
    before = _state(proj)

    with pytest.raises(PasteError) as raised:
        proj.paste(
            kind,
            [sources[kind]],
            PasteTarget(target_kind, targets[target_kind]),
            PasteOptions(),
        )

    assert raised.value.reason == "target"
    assert "cannot go into" in raised.value.text
    for allowed in _ALLOWED_TARGETS[kind]:
        assert allowed in raised.value.text
    if kind == "device" and target_kind == "line":
        assert "main segment" in raised.value.text
    assert _state(proj) == before


@pytest.mark.parametrize(
    ("kind", "target_kind"),
    [("device", "line"), ("function", "line"), ("line", "line")],
)
def test_mismatched_target_with_create_new_group_changes_nothing(
    project_with_all_kinds: tuple[
        ProjectService, dict[PasteKind, int], dict[TargetKind, int]
    ],
    kind: PasteKind,
    target_kind: TargetKind,
) -> None:
    proj, sources, targets = project_with_all_kinds
    _redo_branch(proj)
    before = _state(proj)
    options = PasteOptions(
        group_addresses=GroupAddressCopy.CREATE_NEW,
        target_range="9/1",
    )

    with pytest.raises(PasteError) as raised:
        proj.paste(
            kind,
            [sources[kind]],
            PasteTarget(target_kind, targets[target_kind]),
            options,
        )

    assert raised.value.reason == "target"
    assert _state(proj) == before


def test_mismatched_target_without_id_refuses_target_kind_first(
    project_with_all_kinds: tuple[
        ProjectService, dict[PasteKind, int], dict[TargetKind, int]
    ],
) -> None:
    proj, sources, _ = project_with_all_kinds
    before = _state(proj)

    with pytest.raises(PasteError) as raised:
        proj.paste(
            "function",
            [sources["function"]],
            PasteTarget("line", None),
            PasteOptions(),
        )

    assert raised.value.reason == "target"
    assert "cannot go into" in raised.value.text
    assert "space" in raised.value.text
    assert _state(proj) == before


@pytest.mark.parametrize(
    ("kind", "target_kind", "place"),
    [
        ("device", "segment", "segment"),
        ("device", "space", "space"),
        ("device", "trade", "trade"),
        ("function", "space", "space"),
        ("group_address", "group_range", "group range"),
        ("line", "area", "area"),
        ("segment", "line", "line"),
    ],
)
def test_fitting_target_without_id_keeps_missing_id_message(
    project_with_all_kinds: tuple[
        ProjectService, dict[PasteKind, int], dict[TargetKind, int]
    ],
    kind: PasteKind,
    target_kind: TargetKind,
    place: str,
) -> None:
    proj, sources, _ = project_with_all_kinds
    _redo_branch(proj)
    before = _state(proj)

    with pytest.raises(PasteError, match=f"no {place} to paste into: pass its id"):
        proj.paste(
            kind,
            [sources[kind]],
            PasteTarget(target_kind, None),
            PasteOptions(),
        )

    assert _state(proj) == before


@pytest.mark.parametrize("target_kind", ["segment", "space", "trade"])
def test_device_without_target_makes_no_group_for_new_addresses(
    project_with_all_kinds: tuple[
        ProjectService, dict[PasteKind, int], dict[TargetKind, int]
    ],
    target_kind: TargetKind,
) -> None:
    proj, sources, _ = project_with_all_kinds
    _redo_branch(proj)
    before = _state(proj)
    options = PasteOptions(
        group_addresses=GroupAddressCopy.CREATE_NEW, target_range="9/1"
    )

    with pytest.raises(PasteError) as raised:
        proj.paste(
            "device", [sources["device"]], PasteTarget(target_kind, None), options
        )

    assert raised.value.reason == "target"
    assert _state(proj) == before


def test_group_addresses_are_not_pasted_into_a_main_group_of_three_levels(
    project_with_all_kinds: tuple[
        ProjectService, dict[PasteKind, int], dict[TargetKind, int]
    ],
) -> None:
    proj, sources, targets = project_with_all_kinds
    _redo_branch(proj)
    before = _state(proj)
    light, main = sources["group_address"], targets["group_range"]

    with pytest.raises(PasteError) as raised:
        proj.paste(
            "group_address", [light], PasteTarget("group_range", main), PasteOptions()
        )

    assert raised.value.reason == "target"
    assert _state(proj) == before
    # The same words as for moving it there.
    assert raised.value.text == "this group holds no group addresses"
    assert proj.move_group_address(light, main) == raised.value.text

    (copy,) = proj.paste(
        "group_address",
        [light],
        PasteTarget("group_range", sources["group_range"]),
        PasteOptions(),
    )
    info = proj.get_group_address(copy)
    assert info is not None
    assert (info.address, info.name) == ("1/1/0", "Light")


@pytest.mark.parametrize(
    ("style", "address", "copied"),
    [
        (GroupAddressStyle.TWO_LEVEL, "1/5", "1/0"),
        (GroupAddressStyle.FREE, "5", "1"),
    ],
)
def test_group_addresses_are_pasted_into_a_top_group_of_the_other_styles(
    tmp_path: Path, style: GroupAddressStyle, address: str, copied: str
) -> None:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx", group_address_style=style)
    light = proj.create_group_address(address, "Light")
    assert light is not None
    (group,) = proj.get_group_range_tree()

    (copy,) = proj.paste(
        "group_address",
        [light],
        PasteTarget("group_range", group.id),
        PasteOptions(),
    )

    info = proj.get_group_address(copy)
    assert info is not None
    assert (info.address, info.name) == (copied, "Light")


def test_an_extended_copy_follows_the_same_rule(
    project_with_all_kinds: tuple[
        ProjectService, dict[PasteKind, int], dict[TargetKind, int]
    ],
) -> None:
    proj, sources, targets = project_with_all_kinds
    before = _state(proj)
    light = sources["group_address"]

    with pytest.raises(CopyOptionsError, match="go to a middle group"):
        proj.extended_copy(
            [light],
            ExtendedCopyOptions(
                source=SourceKind.GROUP_ADDRESSES, target_id=targets["group_range"]
            ),
        )

    assert _state(proj) == before
    created = proj.extended_copy(
        [light],
        ExtendedCopyOptions(
            source=SourceKind.GROUP_ADDRESSES, target_id=sources["group_range"]
        ),
    )
    assert len(created) == 1
