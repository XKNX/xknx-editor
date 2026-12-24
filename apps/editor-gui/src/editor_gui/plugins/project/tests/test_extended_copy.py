"""Extended Copy (Tools, #447) in a project: where the copies go and what they are called, what
their group objects link (the same group addresses, none, or new ones per copy, central ones
kept), how the new groups and group addresses are numbered and named, what they take over from
their source, and what happens when not everything finds an address."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.catalog.tests.test_delete_product import _APP_ID, _fixture
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.extended_copy import (
    AddressOption,
    ExtendedCopyOptions,
    Extension,
    General,
    Numbering,
    PageOptions,
    RenameOptions,
    Renaming,
)
from editor_gui.plugins.project.paste import PasteError
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.medium import MEDIUM_TP
from xknxeditor.proj.models import GroupAddress, GroupRange

_CREATE = ExtendedCopyOptions(associations=General.CREATE)


def _project(tmp_path: Path, style: GroupAddressStyle) -> ProjectService:
    cat = CatalogService(tmp_path / "c.xknxcatalog")
    cat.import_knxprod(_fixture())
    (product,) = cat.get_products()
    app = cat.get_application(_APP_ID)
    assert app is not None
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx", group_address_style=style)
    assert proj.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Button", app
    )
    return proj


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    service = _project(tmp_path, GroupAddressStyle.THREE_LEVEL)
    yield service
    service.close()


def _plugin(proj: ProjectService) -> ProjectPlugin:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=proj, log=log, run_short=None)  # type: ignore[attr-defined]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return plugin


def _source(proj: ProjectService, name: str = "+UV1-DA3 Dimmer") -> Any:
    device = proj.devices[0]
    proj.set_device_name(device.node_id, device.name, name)
    device = proj.find_device_by_node_id(device.node_id)
    assert device is not None
    return device


def _objects(device: Any) -> list[Any]:
    return [co for co in device.get_visible_com_objects() if co.db_id is not None]


def _links(proj: ProjectService, device: Any) -> dict[int, list[str]]:
    """The group addresses each object of ``device`` links, by object number."""
    names = {g.id: f"{g.address} {g.name}" for g in proj.group_addresses}
    return {
        co.number: [
            names[link.group_address_id]
            for link in proj.get_links_for_com_object(co.db_id)
        ]
        for co in _objects(device)
        if proj.get_links_for_com_object(co.db_id)
    }


def _copies(proj: ProjectService, before: set[int]) -> list[Any]:
    return sorted(
        (d for d in proj.devices if d.node_id not in before), key=lambda d: d.node_id
    )


def _new_gas(proj: ProjectService, before: set[int]) -> list[tuple[str, str]]:
    return sorted(
        (g.address, g.name) for g in proj.group_addresses if g.id not in before
    )


def _row(proj: ProjectService, model: Any, ident: int) -> Any:
    return proj._svc.row(proj._pid, model, ident)  # pyright: ignore[reportPrivateUsage]


def _set(proj: ProjectService, kind: str, ident: int, values: dict[str, Any]) -> None:
    proj._svc.set_fields(proj._pid, [[kind, ident, values]])  # pyright: ignore[reportPrivateUsage]


def _ga(proj: ProjectService, address: str, name: str, **kwargs: Any) -> int:
    ga = proj.create_group_address(address, name, **kwargs)
    assert ga is not None
    return ga


def _copy(
    proj: ProjectService,
    devices: list[Any],
    options: ExtendedCopyOptions,
    *,
    accept_losses: bool = False,
) -> tuple[int, list[str]]:
    return _plugin(proj).tools_extended_copy(
        [d.node_id for d in devices], options, accept_losses
    )


def test_by_default_the_copies_link_the_same_group_addresses(
    proj: ProjectService,
) -> None:
    source = _source(proj)
    first = _objects(source)[0]
    ga = _ga(proj, "1/1/10", "DA3 Switch")
    proj.link_com_object_to_ga(first.db_id, ga, is_sending=True)
    before = {d.node_id for d in proj.devices}
    gas_before = {g.id for g in proj.group_addresses}

    assert _copy(proj, [source], ExtendedCopyOptions(count=2)) == (2, [])

    copies = _copies(proj, before)
    assert [c.name for c in copies] == ["+UV1-DA3 Dimmer"] * 2
    assert [_links(proj, c) for c in copies] == [
        {first.number: ["1/1/10 DA3 Switch"]}
    ] * 2
    assert _new_gas(proj, gas_before) == []
    # In the source's line, at device numbers of their own.
    line = source.individual_address.rsplit(".", 1)[0]
    assert {c.individual_address.rsplit(".", 1)[0] for c in copies} == {line}
    assert len({c.individual_address for c in [source, *copies]}) == 3


def test_lose_links_nothing(proj: ProjectService) -> None:
    source = _source(proj)
    ga = _ga(proj, "1/1/10", "DA3 Switch")
    proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
    before = {d.node_id for d in proj.devices}

    options = ExtendedCopyOptions(associations=General.LOSE)
    assert _copy(proj, [source], options) == (1, [])

    (copy,) = _copies(proj, before)
    assert _links(proj, copy) == {}


def test_create_gives_each_copy_new_group_addresses_beside_the_sources(
    proj: ProjectService,
) -> None:
    source = _source(proj)
    first, second, *_ = _objects(source)
    switch = _ga(proj, "1/1/10", "DA3 Switch", dpt="1.001")
    central = _ga(proj, "0/0/1", "All Off")
    proj.set_group_address_central(central, True)
    proj.link_com_object_to_ga(first.db_id, switch, is_sending=True)
    proj.link_com_object_to_ga(second.db_id, central, is_sending=True)
    before = {d.node_id for d in proj.devices}
    gas_before = {g.id for g in proj.group_addresses}
    rename = RenameOptions(Renaming.REPLACE, "DA3", "DA4")
    options = ExtendedCopyOptions(
        count=2,
        associations=General.CREATE,
        devices=PageOptions(General.CREATE, rename=rename),
        group_addresses=PageOptions(General.CREATE, rename=rename),
    )

    preview, errors = _plugin(proj).tools_extended_copy_preview(
        [source.node_id], options
    )
    assert errors == [] and preview is not None
    # Offset 0: the source's own address is taken, so the first free one is used.
    assert [
        (g["address"], g["name"], g["fallback"]) for g in preview["group_addresses"]
    ] == [("1/1/0", "DA4 Switch", True), ("1/1/1", "DA4 Switch", True)]
    assert preview["kept_group_addresses"] == ["0/0/1"]
    assert [d["name"] for d in preview["devices"]] == ["+UV1-DA4 Dimmer"] * 2

    assert _copy(proj, [source], options) == (2, [])

    copies = _copies(proj, before)
    assert [c.name for c in copies] == ["+UV1-DA4 Dimmer", "+UV1-DA4 Dimmer"]
    new = [g for g in proj.group_addresses if g.id not in gas_before]
    # One new group address per copy for the switching one, in its middle group 1/1 at the
    # lowest free addresses, renamed and with its datapoint type; none for the central one,
    # and no new main group.
    assert sorted((g.address, g.name) for g in new) == [
        ("1/1/0", "DA4 Switch"),
        ("1/1/1", "DA4 Switch"),
    ]
    assert all(g.datapoint_type == "DPST-1-1" for g in new)
    assert [_links(proj, c) for c in copies] == [
        {first.number: ["1/1/0 DA4 Switch"], second.number: ["0/0/1 All Off"]},
        {first.number: ["1/1/1 DA4 Switch"], second.number: ["0/0/1 All Off"]},
    ]
    # The source keeps its own links.
    assert _links(proj, source) == {
        first.number: ["1/1/10 DA3 Switch"],
        second.number: ["0/0/1 All Off"],
    }

    # All of it is one undo step.
    assert proj.undo()
    assert {d.node_id for d in proj.devices} == before
    assert {g.id for g in proj.group_addresses} == gas_before


def test_without_keep_central_central_group_addresses_are_created_too(
    proj: ProjectService,
) -> None:
    source = _source(proj)
    central = _ga(proj, "0/0/1", "All Off")
    proj.set_group_address_central(central, True)
    proj.link_com_object_to_ga(_objects(source)[0].db_id, central, is_sending=True)
    gas_before = {g.id for g in proj.group_addresses}

    options = ExtendedCopyOptions(associations=General.CREATE, keep_central=False)
    assert _copy(proj, [source], options) == (1, [])

    # 0/0/0 is never given out.
    assert _new_gas(proj, gas_before) == [("0/0/2", "All Off")]


def test_new_group_addresses_take_over_the_fields_of_their_source(
    proj: ProjectService,
) -> None:
    source = _source(proj)
    ga = _ga(proj, "1/1/10", "Switch", dpt="1.001")
    _set(
        proj,
        "group_address",
        ga,
        {
            "description": "Desc",
            "comment": "Note",
            "central": True,
            "is_global": True,
            "unfiltered": True,
        },
    )
    proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
    gas_before = {g.id for g in proj.group_addresses}

    options = ExtendedCopyOptions(associations=General.CREATE, keep_central=False)
    assert _copy(proj, [source], options) == (1, [])

    (new,) = (g for g in proj.group_addresses if g.id not in gas_before)
    row = _row(proj, GroupAddress, new.id)
    assert (row.name, row.description, row.comment) == ("Switch", "Desc", "Note")
    assert (row.central, row.is_global, row.datapoint_type) == (True, True, "DPST-1-1")
    assert row.unfiltered is False


def _range_names(proj: ProjectService) -> dict[tuple[int, int | None], str]:
    """Every main and middle group by (main, middle) number."""
    names: dict[tuple[int, int | None], str] = {}
    for main in proj._svc.root_group_ranges(proj._pid, 0):  # pyright: ignore[reportPrivateUsage]
        names[(main.range_start >> 11, None)] = main.name
        for middle in main.children:
            names[(main.range_start >> 11, (middle.range_start >> 8) & 7)] = middle.name
    return names


def test_main_and_middle_groups_are_created_per_copy(proj: ProjectService) -> None:
    source = _source(proj)
    main = proj.create_group_range(None, "Lights", 1)
    assert main is not None
    middle = proj.create_group_range(main, "Ground Floor", 1)
    assert middle is not None
    ga = _ga(proj, "1/1/10", "Switch")
    proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
    gas_before = {g.id for g in proj.group_addresses}
    options = ExtendedCopyOptions(
        count=2,
        associations=General.CREATE,
        main_groups=PageOptions(
            General.CREATE,
            AddressOption.OFFSET,
            1,
            rename=RenameOptions(
                extension=Extension.SUFFIX, automatic=True, start_value="2"
            ),
        ),
        middle_groups=PageOptions(General.CREATE),
    )

    assert _copy(proj, [source], options) == (2, [])

    # Main groups 2 and 3 (source + 1 per copy), the middle group and the group address at
    # their own places in them.
    assert _new_gas(proj, gas_before) == [("2/1/10", "Switch"), ("3/1/10", "Switch")]
    names = _range_names(proj)
    assert names[(2, None)] == "Lights2"
    assert names[(3, None)] == "Lights3"
    assert names[(2, 1)] == names[(3, 1)] == "Ground Floor"


def test_main_groups_created_while_middle_groups_are_kept_stay_kept(
    proj: ProjectService,
) -> None:
    source = _source(proj)
    ga = _ga(proj, "1/1/10", "Switch")
    proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
    gas_before = {g.id for g in proj.group_addresses}
    ranges_before = _range_names(proj)
    options = ExtendedCopyOptions(
        associations=General.CREATE,
        main_groups=PageOptions(General.CREATE, AddressOption.OFFSET, 1),
    )

    assert _copy(proj, [source], options) == (1, [])

    assert _range_names(proj) == ranges_before
    assert _new_gas(proj, gas_before) == [("1/1/0", "Switch")]


def test_middle_groups_fill_up_their_main_group(proj: ProjectService) -> None:
    source = _source(proj)
    main = proj.create_group_range(None, "Lights", 1)
    assert main is not None
    assert proj.create_group_range(main, "First", 1) is not None
    ga = _ga(proj, "1/1/10", "Switch")
    proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
    gas_before = {g.id for g in proj.group_addresses}
    options = ExtendedCopyOptions(
        count=2,
        associations=General.CREATE,
        middle_groups=PageOptions(
            General.CREATE,
            AddressOption.FILL_UP,
            rename=RenameOptions(extension=Extension.PREFIX, text="Copy of "),
        ),
    )

    assert _copy(proj, [source], options) == (2, [])

    assert _new_gas(proj, gas_before) == [("1/0/10", "Switch"), ("1/2/10", "Switch")]
    names = _range_names(proj)
    assert names[(1, 0)] == names[(1, 2)] == "Copy of First"


def test_reused_middle_groups_take_the_copies_in(proj: ProjectService) -> None:
    source = _source(proj)
    main = proj.create_group_range(None, "Lights", 1)
    assert main is not None
    assert proj.create_group_range(main, "First", 1) is not None
    assert proj.create_group_range(main, "Spare", 3) is not None
    ga = _ga(proj, "1/1/10", "Switch")
    _ga(proj, "1/3/10", "Taken")
    proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
    gas_before = {g.id for g in proj.group_addresses}
    ranges_before = _range_names(proj)
    options = ExtendedCopyOptions(
        count=2,
        associations=General.CREATE,
        middle_groups=PageOptions(General.CREATE, AddressOption.FIXED, 3, reuse=True),
    )

    preview, _ = _plugin(proj).tools_extended_copy_preview([source.node_id], options)
    assert preview is not None
    assert [
        (r["address"], r["name"], r["reused"]) for r in preview["group_ranges"]
    ] == [("1/3", "Spare", True)] * 2
    assert _copy(proj, [source], options) == (2, [])

    assert _range_names(proj) == ranges_before
    # 1/3/10 is taken there: the first free addresses.
    assert _new_gas(proj, gas_before) == [("1/3/0", "Switch"), ("1/3/1", "Switch")]


@pytest.mark.parametrize(
    ("option", "value", "expected"),
    [
        (AddressOption.APPEND, 0, ["1/1/21", "1/1/22", "1/1/23"]),
        (AddressOption.START_WITH, 100, ["1/1/100", "1/1/101", "1/1/102"]),
        # 10 + 5, then 15 + 5 = 20 is taken: the first free one, and on from there.
        (AddressOption.OFFSET, 5, ["1/1/0", "1/1/15", "1/1/5"]),
        (AddressOption.FILL_UP, 0, ["1/1/0", "1/1/1", "1/1/2"]),
    ],
)
def test_group_address_options(
    proj: ProjectService, option: AddressOption, value: int, expected: list[str]
) -> None:
    source = _source(proj)
    ga = _ga(proj, "1/1/10", "Switch")
    _ga(proj, "1/1/20", "Other")
    proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
    gas_before = {g.id for g in proj.group_addresses}
    options = ExtendedCopyOptions(
        count=3,
        associations=General.CREATE,
        group_addresses=PageOptions(General.CREATE, option, value),
    )

    assert _copy(proj, [source], options) == (3, [])

    assert [address for address, _name in _new_gas(proj, gas_before)] == sorted(
        expected
    )


def test_a_full_group_drops_the_new_group_address_after_asking(
    proj: ProjectService,
) -> None:
    source = _source(proj)
    first, second, *_ = _objects(source)
    for sub in range(256):
        _ga(proj, f"2/3/{sub}", f"Taken {sub}")
    taken = next(g.id for g in proj.group_addresses if g.address == "2/3/7")
    other = _ga(proj, "1/1/10", "Switch")
    proj.link_com_object_to_ga(first.db_id, taken, is_sending=True)
    proj.link_com_object_to_ga(second.db_id, other, is_sending=True)
    before = {d.node_id for d in proj.devices}
    gas_before = {g.id for g in proj.group_addresses}

    created, errors = _copy(proj, [source], _CREATE)
    assert created == 0
    assert errors == [
        "Some associations get lost, because not all new group addresses could be "
        "created."
    ]
    assert {d.node_id for d in proj.devices} == before
    with pytest.raises(PasteError):
        proj.extended_copy([source.node_id], _CREATE)

    preview, _ = _plugin(proj).tools_extended_copy_preview([source.node_id], _CREATE)
    assert preview is not None
    assert [(g["address"], g["created"]) for g in preview["group_addresses"]] == [
        ("1/1/0", True),
        (None, False),
    ]

    assert _copy(proj, [source], _CREATE, accept_losses=True) == (1, [])
    (copy,) = _copies(proj, before)
    # The group address of the full group is not made and not linked.
    assert _new_gas(proj, gas_before) == [("1/1/0", "Switch")]
    assert _links(proj, copy) == {second.number: ["1/1/0 Switch"]}


@pytest.mark.parametrize(
    ("restart", "expected"),
    [
        (
            True,
            [
                ("1/1/0", "1Switch X"),
                ("1/1/1", "2Switch X"),
                ("1/2/0", "1Status X"),
                ("1/2/1", "2Status X"),
            ],
        ),
        (
            False,
            [
                ("1/1/0", "1Switch X"),
                ("1/1/1", "2Switch X"),
                ("1/2/0", "3Status X"),
                ("1/2/1", "4Status X"),
            ],
        ),
    ],
)
def test_names_with_regular_expression_and_counter(
    proj: ProjectService, restart: bool, expected: list[tuple[str, str]]
) -> None:
    source = _source(proj)
    first, second, *_ = _objects(source)
    proj.link_com_object_to_ga(
        first.db_id, _ga(proj, "1/1/10", "Switch"), is_sending=True
    )
    proj.link_com_object_to_ga(
        second.db_id, _ga(proj, "1/2/10", "Status"), is_sending=True
    )
    gas_before = {g.id for g in proj.group_addresses}
    rename = RenameOptions(
        Renaming.REGEX,
        r"^(\w+)$",
        "$1 X",
        Extension.PREFIX,
        automatic=True,
        numbering=Numbering.NUMERIC,
        restart=restart,
    )
    options = ExtendedCopyOptions(
        count=2,
        associations=General.CREATE,
        group_addresses=PageOptions(General.CREATE, rename=rename),
    )

    assert _copy(proj, [source], options) == (2, [])

    assert _new_gas(proj, gas_before) == expected


def test_devices_of_one_copy_share_its_new_group_addresses(
    proj: ProjectService,
) -> None:
    source = _source(proj)
    (clone,) = proj.clone_device(source.node_id)
    other = proj.find_device_by_node_id(clone)
    assert other is not None
    ga = _ga(proj, "1/1/10", "Switch")
    proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
    proj.link_com_object_to_ga(_objects(other)[0].db_id, ga, is_sending=False)
    before = {d.node_id for d in proj.devices}
    gas_before = {g.id for g in proj.group_addresses}
    number = _objects(source)[0].number

    assert _copy(
        proj, [source, other], ExtendedCopyOptions(count=2, associations=General.CREATE)
    ) == (4, [])

    # One new group address per copy, linked by both devices of that copy.
    assert _new_gas(proj, gas_before) == [("1/1/0", "Switch"), ("1/1/1", "Switch")]
    copies = _copies(proj, before)
    assert sorted(_links(proj, c)[number][0] for c in copies) == [
        "1/1/0 Switch",
        "1/1/0 Switch",
        "1/1/1 Switch",
        "1/1/1 Switch",
    ]


def test_copies_go_to_another_line_numbered_and_named_as_asked(
    proj: ProjectService,
) -> None:
    source = _source(proj, "Dimmer")
    proj.set_device_description(source.node_id, "", "Room 1")
    area = next(
        a
        for a in proj.get_areas()
        if a.area_number == int(source.individual_address.split(".")[0])
    )
    line_id = proj.create_line(area.id, 9, "Target", MEDIUM_TP)
    assert line_id is not None
    segment = next(
        ln.main_segment_id for ln in proj.get_lines(area.id) if ln.id == line_id
    )
    before = {d.node_id for d in proj.devices}
    options = ExtendedCopyOptions(
        count=2,
        target_id=segment,
        devices=PageOptions(
            General.CREATE,
            AddressOption.START_WITH,
            20,
            rename=RenameOptions(
                Renaming.REPLACE,
                "1",
                "2",
                Extension.SUFFIX,
                automatic=True,
                numbering=Numbering.ALPHABETICAL,
            ),
        ),
    )

    assert _copy(proj, [source], options) == (2, [])

    copies = _copies(proj, before)
    prefix = f"{area.area_number}.9"
    assert [(c.individual_address, c.name) for c in copies] == [
        (f"{prefix}.20", "DimmerA"),
        (f"{prefix}.21", "DimmerB"),
    ]
    rows = [proj.get_device_info(c.node_id) for c in copies]
    assert [getattr(r, "description", None) for r in rows] == ["Room 2A", "Room 2B"]


def test_two_level_style_gives_each_copy_its_own_group_addresses(
    tmp_path: Path,
) -> None:
    # Deliberately unlike creating one shared group address for all copies: with central
    # ones kept and main groups kept, each copy still gets its own new group addresses.
    proj = _project(tmp_path, GroupAddressStyle.TWO_LEVEL)
    try:
        source = _source(proj)
        ga = _ga(proj, "1/10", "Switch")
        proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
        gas_before = {g.id for g in proj.group_addresses}
        options = ExtendedCopyOptions(count=2, associations=General.CREATE)

        assert _copy(proj, [source], options) == (2, [])

        assert _new_gas(proj, gas_before) == [("1/0", "Switch"), ("1/1", "Switch")]
    finally:
        proj.close()


def test_two_level_main_groups_created_per_copy(tmp_path: Path) -> None:
    proj = _project(tmp_path, GroupAddressStyle.TWO_LEVEL)
    try:
        source = _source(proj)
        ga = _ga(proj, "1/10", "Switch")
        proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
        gas_before = {g.id for g in proj.group_addresses}
        options = ExtendedCopyOptions(
            count=2,
            associations=General.CREATE,
            main_groups=PageOptions(General.CREATE, AddressOption.APPEND),
        )

        assert _copy(proj, [source], options) == (2, [])

        assert _new_gas(proj, gas_before) == [("2/10", "Switch"), ("3/10", "Switch")]
    finally:
        proj.close()


def test_free_style_fills_the_source_range_from_its_start(tmp_path: Path) -> None:
    proj = _project(tmp_path, GroupAddressStyle.FREE)
    try:
        source = _source(proj)
        range_id = proj.create_free_group_range(None, "Lights", 100, 199)
        assert range_id is not None
        ga = proj.create_group_address_in(range_id, 110, "Switch")
        assert ga is not None
        proj.link_com_object_to_ga(_objects(source)[0].db_id, ga, is_sending=True)
        gas_before = {g.id for g in proj.group_addresses}
        options = ExtendedCopyOptions(
            count=2,
            associations=General.CREATE,
            # The value is not used in free style.
            group_addresses=PageOptions(General.CREATE, AddressOption.OFFSET, 7),
        )

        assert _copy(proj, [source], options) == (2, [])

        assert _new_gas(proj, gas_before) == [("100", "Switch"), ("101", "Switch")]
        assert all(
            _row(proj, GroupAddress, g.id).group_range_id == range_id
            for g in proj.group_addresses
        )
        assert _row(proj, GroupRange, range_id).name == "Lights"
    finally:
        proj.close()


def test_the_options_are_remembered_per_group_address_style(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored: dict[str, Any] = {}
    monkeypatch.setattr("editor_gui.settings.load_settings", lambda _name: dict(stored))
    monkeypatch.setattr(
        "editor_gui.settings.save_settings",
        lambda _name, data: stored.update(data),
    )
    plugin = _plugin(proj)
    assert plugin.extended_copy_options() == ExtendedCopyOptions()
    used = ExtendedCopyOptions(
        count=5,
        associations=General.CREATE,
        keep_central=False,
        group_addresses=PageOptions(General.CREATE, AddressOption.APPEND),
    )

    plugin.remember_extended_copy_options(used)

    assert list(stored["extended_copy"]) == ["devices.ThreeLevel"]
    assert plugin.extended_copy_options() == ExtendedCopyOptions(
        associations=General.CREATE,
        keep_central=False,
        group_addresses=PageOptions(General.CREATE, AddressOption.APPEND),
    )
    # Unreadable options give the defaults.
    stored["extended_copy"] = {"devices.ThreeLevel": {"associations": 5}}
    assert plugin.extended_copy_options() == ExtendedCopyOptions()


def test_bad_options_and_unknown_devices_are_reported(proj: ProjectService) -> None:
    source = _source(proj)
    regex = ExtendedCopyOptions(
        devices=PageOptions(General.CREATE, rename=RenameOptions(Renaming.REGEX, "("))
    )
    created, errors = _copy(proj, [source], regex)
    assert created == 0 and errors[0].startswith("Invalid regular expression")
    preview, errors = _plugin(proj).tools_extended_copy_preview([4711], _CREATE)
    assert preview is None and errors == ["No Device with id 4711"]
