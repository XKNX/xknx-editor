"""Pure project-diff engine tests (no imgui, no database)."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest

from xknxeditor.app.plugins.project.project_diff import (
    HIDDEN_SETTINGS,
    LINKS,
    DetailRow,
    DeviceSnap,
    FieldChange,
    GaSnap,
    ProjectSnapshot,
    StoredSettings,
    diff_projects,
    match_devices,
)
from xknxeditor.app.plugins.project.project_items import Item, Member


def _set(value: str) -> StoredSettings:
    return StoredSettings({"parameter": value})


def _snap(name, devices, gas, project_id=""):
    return ProjectSnapshot(
        name=name,
        devices=tuple(devices),
        group_addresses={g.address: g for g in gas},
        project_id=project_id,
    )


def test_added_removed_and_changed_devices():
    base = _snap(
        "A",
        [
            DeviceSnap("1.1.1", "Switch", "Prod", "ORD1"),
            DeviceSnap("1.1.2", "Dimmer", "Prod", "ORD2"),
        ],
        [],
    )
    other = _snap(
        "B",
        [
            DeviceSnap("1.1.1", "Switch renamed", "Prod", "ORD1"),  # changed name
            DeviceSnap("1.1.3", "New", "Prod", "ORD3"),  # added
        ],
        [],
    )
    result = diff_projects(base, other)
    kinds = {e.key: e.kind for e in result.devices}
    assert kinds == {"1.1.1": "changed", "1.1.2": "removed", "1.1.3": "added"}
    changed = next(e for e in result.devices if e.key == "1.1.1")
    assert "name" in changed.detail and "Switch renamed" in changed.detail


def test_a_device_with_another_address_is_one_changed_device():
    base = _snap("A", [DeviceSnap("1.1.5", "Switch", "P", "O", source_id="DI-1")], [])
    other = _snap("B", [DeviceSnap("1.1.7", "Switch", "P", "O", source_id="DI-1")], [])
    (entry,) = diff_projects(base, other).devices
    # Named by its address in the open project.
    assert (entry.key, entry.kind) == ("1.1.5", "changed")
    assert entry.detail == "address '1.1.5' -> '1.1.7'"


def test_devices_added_in_the_editor_match_by_id_within_one_project():
    base = [DeviceSnap("1.1.5", "Switch", "P", "O", id=3)]
    other = [DeviceSnap("1.1.7", "Switch", "P", "O", id=3)]
    assert match_devices(base, other, same_project=True) == [(base[0], other[0])]
    # Ids of two different projects say nothing.
    assert match_devices(base, other) == [(base[0], None), (None, other[0])]
    result = diff_projects(_snap("A", base, [], "P-1"), _snap("B", other, [], "P-1"))
    assert [e.kind for e in result.devices] == ["changed"]


def test_an_id_given_again_matches_only_at_the_same_address():
    base = (
        DeviceSnap("1.1.1", "New", "", "", id=7),
        DeviceSnap("1.1.2", "", "", "", 8),
    )
    other = (
        DeviceSnap("1.1.3", "Old", "", "", id=7),
        DeviceSnap("1.1.2", "", "", "", 8),
    )
    assert match_devices(base, other, same_project=True, reused={7, 8}) == [
        (base[1], other[1]),
        (base[0], None),
        (None, other[0]),
    ]


def test_an_imported_device_is_not_matched_by_the_id_of_another():
    base = [DeviceSnap("1.1.5", "A", "P", "O", id=3, source_id="DI-1")]
    other = [DeviceSnap("1.1.9", "B", "P", "O", id=3, source_id="DI-2")]
    pairs = match_devices(base, other, same_project=True)
    assert pairs == [(base[0], None), (None, other[0])]


def test_an_address_two_devices_share_matches_neither():
    base = [DeviceSnap("1.1.5", "A", "P", "O"), DeviceSnap("1.1.5", "B", "P", "O")]
    other = [DeviceSnap("1.1.5", "A", "P", "O")]
    pairs = match_devices(base, other)
    assert (None, other[0]) in pairs and len(pairs) == 3


def test_location_and_application_changes_are_named():
    base = _snap(
        "A",
        [
            DeviceSnap(
                "1.1.1", "S", "P", "O", application="A-1", location="House > Hall"
            )
        ],
        [],
    )
    other = _snap(
        "B",
        [
            DeviceSnap(
                "1.1.1", "S", "P", "O", application="A-2", location="House > Room"
            )
        ],
        [],
    )
    (entry,) = diff_projects(base, other).devices
    assert entry.detail == (
        "application 'A-1' -> 'A-2', location 'House > Hall' -> 'House > Room'"
    )


def test_parameters_and_group_objects_of_a_device_whose_settings_differ():
    rows = [DetailRow("parameter", "Mode", "changed", "On", "Off")]
    asked: list[tuple[str, str]] = []

    def details(b: DeviceSnap, o: DeviceSnap) -> list[DetailRow]:
        asked.append((b.settings.chosen["parameter"], o.settings.chosen["parameter"]))
        return rows

    same = DeviceSnap("1.1.2", "S", "P", "O", settings=_set("x"))
    base = _snap(
        "A", [DeviceSnap("1.1.1", "S", "P", "O", settings=_set("a")), same], []
    )
    other = _snap(
        "B", [DeviceSnap("1.1.1", "S", "P", "O", settings=_set("b")), same], []
    )
    (entry,) = diff_projects(base, other, details).devices
    assert (entry.key, entry.detail, entry.rows) == ("1.1.1", "", tuple(rows))
    # Only a device whose settings differ is compared in detail.
    assert asked == [("a", "b")]


def test_progress_counts_the_devices_compared_in_detail():
    calls: list[tuple[int, int]] = []
    base = _snap(
        "A",
        [
            DeviceSnap("1.1.1", "S", "P", "O", settings=_set("a")),
            DeviceSnap("1.1.2", "S", "P", "O", settings=_set("x")),
            DeviceSnap("1.1.3", "S", "P", "O", settings=_set("c")),
        ],
        [],
    )
    other = _snap(
        "B",
        [
            DeviceSnap("1.1.1", "S", "P", "O", settings=_set("b")),
            DeviceSnap("1.1.2", "S", "P", "O", settings=_set("x")),
            DeviceSnap("1.1.3", "S", "P", "O", settings=_set("d")),
        ],
        [],
    )
    diff_projects(
        base, other, lambda _b, _o: [], lambda done, total: calls.append((done, total))
    )
    # The unchanged device is not counted.
    assert calls == [(0, 2), (1, 2), (2, 2)]


def test_devices_of_one_application_are_compared_one_after_the_other():
    """Their entries stay in the order of the devices, also of those that share an address."""

    def project(name: str, value: str) -> ProjectSnapshot:
        return _snap(
            name,
            [
                DeviceSnap(
                    "",
                    f"Device {i}",
                    "P",
                    "O",
                    source_id=f"DI-{i}",
                    application=application,
                    settings=_set(value),
                )
                for i, application in enumerate(("A-2", "A-1", "A-2", "A-1"))
            ],
            [],
        )

    asked: list[str] = []

    def details(b: DeviceSnap, _o: DeviceSnap) -> list[DetailRow]:
        asked.append(b.name)
        return [DetailRow("parameter", b.name, "changed", "a", "b")]

    result = diff_projects(project("A", "a"), project("B", "b"), details)
    assert asked == ["Device 1", "Device 3", "Device 0", "Device 2"]
    assert [(e.key, e.rows[0].label) for e in result.devices] == [
        ("-", f"Device {i}") for i in range(4)
    ]


def test_a_comparison_can_be_stopped():
    import pytest

    from xknxeditor.app.plugins.project.project_diff import DiffCanceled, DiffJob

    job = DiffJob()

    def details(_b: DeviceSnap, _o: DeviceSnap) -> list[DetailRow]:
        if job.cancel_requested:
            raise DiffCanceled
        return []

    job.cancel()
    base = _snap("A", [DeviceSnap("1.1.1", "S", "P", "O", settings=_set("a"))], [])
    other = _snap("B", [DeviceSnap("1.1.1", "S", "P", "O", settings=_set("b"))], [])
    with pytest.raises(DiffCanceled):
        diff_projects(base, other, details, job.progress)
    assert (job.done, job.total) == (0, 1)


def test_settings_that_differ_where_nothing_shows_them_are_named():
    base = _snap("A", [DeviceSnap("1.1.1", "S", "P", "O", settings=_set("a"))], [])
    other = _snap("B", [DeviceSnap("1.1.1", "S", "P", "O", settings=_set("b"))], [])
    (entry,) = diff_projects(base, other, lambda _b, _o: []).devices
    assert (entry.kind, entry.detail) == ("changed", HIDDEN_SETTINGS)


def test_group_address_diff_name_and_dpt():
    base = _snap("A", [], [GaSnap("1/0/1", "Light", "DPST-1-1")])
    other = _snap("B", [], [GaSnap("1/0/1", "Light", "DPST-5-1")])  # DPT changed
    result = diff_projects(base, other)
    assert len(result.group_addresses) == 1
    entry = result.group_addresses[0]
    assert entry.kind == "changed"
    assert "DPT" in entry.detail


def test_identical_projects_have_no_differences():
    gas = [GaSnap("1/0/1", "Light", "DPST-1-1")]
    devs = [DeviceSnap("1.1.1", "Switch", "Prod", "ORD1", settings=_set("x"))]
    result = diff_projects(_snap("A", devs, gas), _snap("B", devs, gas))
    assert result.total == 0


def test_entries_sorted_by_key():
    base = _snap("A", [], [])
    other = _snap(
        "B",
        [DeviceSnap("1.1.3", "c", "", ""), DeviceSnap("1.1.1", "a", "", "")],
        [GaSnap("1/0/3", "c", ""), GaSnap("1/0/1", "a", ""), GaSnap("1/0/2", "b", "")],
    )
    result = diff_projects(base, other)
    assert [e.key for e in result.group_addresses] == ["1/0/1", "1/0/2", "1/0/3"]
    assert [e.key for e in result.devices] == ["1.1.1", "1.1.3"]


@pytest.mark.parametrize(
    ("a", "b", "differs"),
    [
        (StoredSettings({"x": "1"}), StoredSettings({"x": "1"}), False),
        (StoredSettings({"x": "1"}), StoredSettings({"x": "2"}), True),
        # A chosen value only one has counts, a derived one does not.
        (StoredSettings({"x": "1"}), StoredSettings(), True),
        (StoredSettings({}, {"x": "1"}), StoredSettings(), False),
        # Where both have the value it counts, however each came by it.
        (StoredSettings({}, {"x": "1"}), StoredSettings({}, {"x": "2"}), True),
        (StoredSettings({}, {"x": "1"}), StoredSettings({"x": "2"}), True),
        (StoredSettings({}, {"x": "1"}), StoredSettings({"x": "1"}), False),
    ],
)
def test_stored_settings_differ(
    a: StoredSettings, b: StoredSettings, differs: bool
) -> None:
    assert a.differs(b) is differs
    assert b.differs(a) is differs


def test_devices_without_an_address_are_paired_by_what_they_are():
    base = [
        DeviceSnap("", "Switch", "P", "O", id=1, settings=_set("a")),
        DeviceSnap("", "Switch", "P", "O", id=2, settings=_set("b")),
        DeviceSnap("", "Dimmer", "P", "O", id=3),
    ]
    other = [
        DeviceSnap("", "Switch", "P", "O", id=7, settings=_set("b")),
        DeviceSnap("", "Switch", "P", "O", id=8, settings=_set("c")),
        DeviceSnap("", "Blind", "P", "O", id=9),
    ]
    pairs = {
        (b.id if b else None, o.id if o else None)
        for b, o in match_devices(base, other)
    }
    # The one with the same settings first, then the remaining one of the same name.
    assert pairs == {(2, 7), (1, 8), (3, None), (None, 9)}


def test_the_same_product_in_another_language_is_no_difference():
    def project(product: str, ref: str) -> ProjectSnapshot:
        return _snap("A", [DeviceSnap("1.1.1", "S", product, "O", product_ref=ref)], [])

    german, english = project("Schalter", "H-1_P-1"), project("Switch", "H-1_P-1")
    assert diff_projects(german, english).total == 0
    (entry,) = diff_projects(german, project("Switch", "H-2_P-1")).devices
    assert entry.detail == "product 'Schalter' -> 'Switch'"


_RTF = r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0 %s\par}"


@pytest.mark.parametrize(
    ("current", "other", "changes"),
    [
        ({"description": "a"}, {"description": "b"}, ("description", "a", "b")),
        ({"comment": "a"}, {"comment": "b"}, ("comment", "a", "b")),
        ({"comment": _RTF % "a"}, {"comment": "b"}, ("comment", "a", "b")),
        ({"comment": _RTF % r"{\b a}"}, {"comment": "a"}, ("comment_format",)),
        ({"security": "On"}, {}, ("security", "On", "Auto")),
        # A group above forces the same mode on both: their own ones still differ.
        (
            {"security": "Off", "own_security": "On"},
            {"security": "Off"},
            ("security", "On", "Auto"),
        ),
        ({"central": True}, {}, ("central", True, False)),
        ({}, {"unfiltered": True}, ("unfiltered", False, True)),
        ({"key_digest": "1"}, {"key_digest": "2"}, ("key",)),
    ],
)
def test_each_field_of_a_group_address_is_compared(
    current: dict[str, Any], other: dict[str, Any], changes: tuple[Any, ...]
) -> None:
    base = _snap("A", [], [GaSnap("1/0/1", "Light", "DPST-1-1", **current)])
    theirs = _snap("B", [], [GaSnap("1/0/1", "Light", "DPST-1-1", **other)])
    (entry,) = diff_projects(base, theirs).group_addresses
    assert entry.changes == (FieldChange(*changes),)


def test_the_same_comment_stored_differently_is_no_difference():
    plain = _snap("A", [], [GaSnap("1/0/1", "L", "", comment="a")])
    rich = _snap("B", [], [GaSnap("1/0/1", "L", "", comment=_RTF % "a")])
    assert diff_projects(plain, rich).total == 0


def test_a_key_only_one_project_has_is_no_difference():
    """A project file has the key only while it is in use, the editor keeps it."""
    base = _snap("A", [], [GaSnap("1/0/1", "L", "", key_digest="1")])
    assert diff_projects(base, _snap("B", [], [GaSnap("1/0/1", "L", "")])).total == 0


def test_an_application_an_older_project_does_not_name_is_no_difference():
    def project(application: str, ref: str = "H-1_P-1") -> ProjectSnapshot:
        device = DeviceSnap(
            "1.1.1", "S", "P", "O", application=application, product_ref=ref
        )
        return _snap("A", [device], [])

    assert diff_projects(project(""), project("A-1")).total == 0
    assert diff_projects(project("A-1"), project("")).total == 0
    assert diff_projects(project("A-2"), project("A-1")).total == 1
    assert diff_projects(project(""), project("A-1", "H-2_P-1")).total == 1


def test_a_key_is_only_said_to_differ():
    base = GaSnap("1/0/1", "L", "", key_digest="secret-1")
    other = GaSnap("1/0/1", "L", "", key_digest="secret-2")
    (entry,) = diff_projects(
        _snap("A", [], [base]), _snap("B", [], [other])
    ).group_addresses
    assert entry.detail == "security key differs"
    assert "secret" not in repr((entry, base, other))


def _addresses(*gas: GaSnap) -> ProjectSnapshot:
    return _snap("A", [], list(gas))


def test_a_group_address_is_matched_by_the_id_from_the_file_first():
    base = _addresses(GaSnap("1/1/9", "L", "", source_id="GA-1", number=0x0909))
    other = _addresses(
        GaSnap("1/1/10", "L", "", source_id="GA-1", number=0x090A),
        GaSnap("1/1/9", "New", "", source_id="GA-2", number=0x0909),
    )
    entries = diff_projects(base, other).group_addresses
    assert [(e.key, e.kind, e.detail) for e in entries] == [
        ("1/1/9", "changed", "address '1/1/9' -> '1/1/10'"),
        ("1/1/9", "added", "New"),
    ]


def test_another_group_address_style_is_one_difference():
    """The group addresses are the same, though they are written differently."""

    def project(style: str, address: str) -> ProjectSnapshot:
        links = StoredSettings({f"{LINKS}O-1": f'[["{address}", true, false]]'})
        return replace(
            _snap(
                "A",
                [DeviceSnap("1.1.1", "S", "P", "O", settings=links)],
                [GaSnap(address, "L", "", number=0x0901)],
            ),
            info={"name": "House", "style": style},
        )

    result = diff_projects(project("ThreeLevel", "1/1/1"), project("Free", "2305"))
    assert result.total == 1
    assert result.project[0].detail == "group address style 'ThreeLevel' -> 'Free'"


def test_a_new_group_address_does_not_pass_for_the_one_that_had_its_number():
    def project(linked: str, *gas: GaSnap) -> ProjectSnapshot:
        links = StoredSettings({f"{LINKS}O-1": f'[["{linked}", true, false]]'})
        return _snap("A", [DeviceSnap("1.1.1", "S", "P", "O", settings=links)], [*gas])

    base = project("1/1/1", GaSnap("1/1/1", "L", "", source_id="GA-1"))
    moved = GaSnap("1/1/2", "L", "", source_id="GA-1")
    new = GaSnap("1/1/1", "N", "", source_id="GA-2")
    assert diff_projects(base, project("1/1/2", moved, new)).devices == []
    (device,) = diff_projects(base, project("1/1/1", moved, new)).devices
    assert device.detail == HIDDEN_SETTINGS


def test_addresses_are_sorted_by_number():
    other = _snap(
        "B",
        [DeviceSnap(ia, "", "", "") for ia in ("1.1.10", "1.1.2", "", "1.10.1")],
        [GaSnap(ga, "", "") for ga in ("1/1/10", "10/0/1", "1/1/2", "2/0/1")],
    )
    result = diff_projects(_snap("A", [], []), other)
    assert [e.key for e in result.devices] == ["-", "1.1.2", "1.1.10", "1.10.1"]
    assert [e.key for e in result.group_addresses] == [
        "1/1/2",
        "1/1/10",
        "2/0/1",
        "10/0/1",
    ]


def _room(name: str, id: int, **values: Any) -> Item:
    return Item(key=name, place=name, fields={"name": name}, id=id, **values)


def test_a_device_in_a_renamed_room_is_in_the_same_place():
    def project(room: Item, device_in: int, location: str) -> ProjectSnapshot:
        device = DeviceSnap("1.1.1", "S", "P", "O", location=location, space=device_in)
        return replace(_snap("A", [device], []), spaces=(room, _room("Attic", 99)))

    base = project(_room("Hall", 1, source_id="BP-1"), 1, "Hall")
    renamed = diff_projects(
        base, project(_room("Entrance", 7, source_id="BP-1"), 7, "Entrance")
    )
    assert ([e.detail for e in renamed.spaces], renamed.devices) == (
        ["name 'Hall' -> 'Entrance'"],
        [],
    )
    moved = diff_projects(
        base, project(_room("Hall", 7, source_id="BP-1"), 99, "Attic")
    )
    assert [e.detail for e in moved.devices] == ["location 'Hall' -> 'Attic'"]


def test_items_without_an_id_are_matched_by_their_place_from_the_top_down():
    def rooms(first: int, *names: str) -> tuple[Item, ...]:
        house = _room("House", first)
        return (
            house,
            *(
                Item(
                    key=f"House > {name}",
                    place=name,
                    fields={"name": name, "number": str(number)},
                    id=first + 1 + number,
                    parent=first,
                )
                for number, name in enumerate(names)
            ),
        )

    base = replace(_snap("A", [], []), spaces=rooms(1, "Room", "Room", "Bath"))
    same = replace(_snap("B", [], []), spaces=rooms(50, "Room", "Room", "Bath"))
    assert diff_projects(base, same).total == 0
    fewer = replace(
        same, spaces=tuple(s for s in same.spaces if s.fields.get("number") != "0")
    )
    (removed,) = diff_projects(base, fewer).spaces
    # The other room of the name is still there, with its number.
    assert (removed.key, removed.kind) == ("House > Room", "removed")


def test_what_a_file_without_segments_cannot_have_is_no_difference():
    line = Item("1.1", "1", {"name": "L"}, id=1, type="line", numbered=True)

    def project(name: str, medium: str, project_id: str = "", **values: Any):
        segment = Item(
            "1.1 (TP)",
            "0",
            {"name": name, "medium": medium},
            type="segment",
            id=1,
            parent=1,
            **values,
        )
        return replace(
            _snap("A", [], [], project_id), lines=(line,), segments=(segment,)
        )

    texts = frozenset({"name"})
    base = project("Cable", "TP")
    assert diff_projects(base, project("", "TP", not_stored=texts)).total == 0
    (entry,) = diff_projects(base, project("", "RF", not_stored=texts)).topology
    assert entry.detail == "medium 'TP' -> 'RF'"
    # Two states of one project: there it was named since.
    base = project("Cable", "TP", "P-1", not_stored=texts)
    assert diff_projects(base, project("", "TP", "P-1", not_stored=texts)).total == 1


def test_an_added_line_is_listed_without_its_segments():
    line = Item("1.1", "1", {"name": "L"}, id=1, type="line", label="L")
    segment = Item("1.1 (TP)", "0", {"name": ""}, id=1, type="segment", parent=1)
    other = replace(_snap("B", [], []), lines=(line,), segments=(segment,))
    empty = _snap("A", [], [])
    for result, kind in (
        (diff_projects(empty, other), "added"),
        (diff_projects(other, empty), "removed"),
    ):
        assert [(e.type, e.kind, e.detail) for e in result.topology] == [
            ("line", kind, "L")
        ]


def test_a_group_address_with_several_roles_in_a_function():
    def project(*members: tuple[int, str]) -> ProjectSnapshot:
        lamp = Item(
            "Lamp",
            "Lamp",
            {"name": "Lamp"},
            id=1,
            members=tuple(
                Member(ga, f"GA {ga}", f"1/1/{ga} ({role})", role)
                for ga, role in members
            ),
        )
        return replace(
            _snap("A", [], [GaSnap(f"1/1/{i}", "", "", id=i) for i in (1, 2, 3)]),
            functions=(lamp,),
        )

    both = project((1, "Switch"), (1, "State"), (2, "Dim"))
    assert (
        diff_projects(both, project((2, "Dim"), (1, "State"), (1, "Switch"))).total == 0
    )
    (entry,) = diff_projects(
        both, project((1, "Value"), (1, "Switch"), (3, "Dim"))
    ).functions
    assert [(r.label, r.kind, r.current, r.other) for r in entry.rows] == [
        ("GA 1", "changed", "1/1/1 (State)", "1/1/1 (Value)"),
        ("GA 2", "removed", "1/1/2 (Dim)", ""),
        ("GA 3", "added", "", "1/1/3 (Dim)"),
    ]
    assert [r.roles for r in entry.rows] == [
        ("State", "Value"),
        ("Dim", ""),
        ("", "Dim"),
    ]


def test_the_parameters_only_one_side_has_stored() -> None:
    def stored(*values: str | None) -> str:
        return json.dumps(values)

    here = StoredSettings(
        {
            "parameter P-1": stored("1", None, None),
            "parameter P-2": stored("2", None, "false"),
            "parameter P-3": stored("3", "Kitchen", None),
            "parameter P-4": stored("4", None, "true"),
            "parameter P-5": stored("5", None, None),
            "group object O-1": "{}",
        },
        {"parameter P-6": stored("6", None, None)},
    )
    there = StoredSettings({"parameter P-5": stored("9", None, None)})
    assert here.parameters_only_here(there) == {"P-1": "1", "P-2": "2"}
    assert there.parameters_only_here(here) == {}
    left = here.without_parameters(["P-1", "P-2"])
    assert set(here.chosen) - set(left.chosen) == {"parameter P-1", "parameter P-2"}
    assert left.derived == here.derived
