"""The buildings as Home Assistant's floors and areas: what becomes what, and what Home
Assistant has already."""

from __future__ import annotations

from dataclasses import replace

from xknxeditor.home_assistant.areas import (
    AreaRow,
    AreaState,
    compare,
    old_space_key,
    plan_spaces,
    request,
    space_key,
)
from xknxeditor.proj.core.service import SpaceInfo


def _space(
    space_id: int,
    name: str,
    space_type: str,
    *children: SpaceInfo,
    number: str = "",
    numbered: bool = True,
) -> SpaceInfo:
    return SpaceInfo(
        id=space_id,
        name=name,
        space_type=space_type,
        number=number,
        usage_text="",
        description="",
        children=list(children),
        devices=[],
        functions=[],
        puid=100 + space_id if numbered else None,
    )


def _house(space_id: int = 1, name: str = "House") -> SpaceInfo:
    return _space(
        space_id,
        name,
        "Building",
        _space(
            space_id + 1,
            "Ground Floor",
            "Floor",
            _space(
                space_id + 2,
                "Kitchen",
                "Room",
                _space(space_id + 3, "Cabinet", "DistributionBoard"),
            ),
            _space(space_id + 4, "Hall", "Corridor"),
            number="0",
        ),
        _space(
            space_id + 5,
            "Wing",
            "BuildingPart",
            _space(space_id + 6, "Stairs", "Stairway"),
        ),
    )


def test_floors_and_the_areas_on_them() -> None:
    planned = plan_spaces([_house()], "g")
    assert [(p.kind, p.name, p.path, p.floor_key, p.level) for p in planned] == [
        ("floor", "Ground Floor", "House / Ground Floor", None, 0),
        ("area", "Kitchen", "House / Ground Floor / Kitchen", "g:p102", None),
        ("area", "Hall", "House / Ground Floor / Hall", "g:p102", None),
        # A stairway on no floor.
        ("area", "Stairs", "House / Wing / Stairs", None, None),
    ]
    assert planned[0].key == space_key("g", 102)
    assert planned[0].old_key == old_space_key("g", 2)


def test_with_several_buildings_a_floor_names_its_building() -> None:
    planned = plan_spaces([_house(1, "House"), _house(10, "Garage")], "g")
    floors = [p.name for p in planned if p.kind == "floor"]
    assert floors == ["House Ground Floor", "Garage Ground Floor"]
    # Areas keep their names.
    assert "Kitchen" in [p.name for p in planned if p.kind == "area"]


def test_what_home_assistant_has_already() -> None:
    planned = plan_spaces([_house()], "g")
    state = {
        "floors": [{"floor_id": "f1", "name": "Ground Floor", "level": 0}],
        "areas": [
            {"area_id": "kitchen", "name": "kitchen", "floor_id": None},
            {"area_id": "corridor", "name": "Corridor", "floor_id": "f1"},
            # Not an area of Home Assistant's shape: left out.
            {"name": "Stairs"},
        ],
        "links": {"g:p102": "f1", "g:p105": "corridor", "g:p107": "gone"},
    }
    rows = compare(planned, state)
    assert [(r.planned.name, r.state, r.current_name) for r in rows] == [
        ("Ground Floor", AreaState.LINKED, "Ground Floor"),
        # Matched by its name, whatever the case.
        ("Kitchen", AreaState.MATCH, "kitchen"),
        # Linked, but renamed in the project since.
        ("Hall", AreaState.RENAMED, "Corridor"),
        # Linked to an area Home Assistant no longer has.
        ("Stairs", AreaState.NEW, ""),
    ]
    assert [r.state for r in compare(planned, None)] == [AreaState.NEW] * 4


def test_what_is_unclear_when_the_names_differ() -> None:
    """With links of an earlier version of the editor."""
    planned = plan_spaces([_house()], "g")

    def unclear(floor: str) -> dict[str, str | None]:
        state = {
            "floors": [{"floor_id": "f1", "name": floor}],
            "areas": [{"area_id": "a1", "name": "Hall"}],
            "links": {"g:2": "f1", "g:5": "a1"},
        }
        return {r.planned.name: r.unclear for r in compare(planned, state)}

    assert unclear("Attic") == {
        "Ground Floor": "link",
        "Kitchen": "floor",
        # Linked with its name: it stays on the floor it is on.
        "Hall": None,
        # On no floor.
        "Stairs": None,
    }
    # The same name in another case.
    assert set(unclear("ground floor").values()) == {None}


def test_what_is_sent_for_the_chosen_ones() -> None:
    planned = plan_spaces([_house()], "g")
    rows = [AreaRow(p, AreaState.NEW) for p in planned[:2]]
    assert request(rows) == {
        "floors": [{"key": "g:p102", "name": "Ground Floor", "level": 0}],
        "areas": [{"key": "g:p103", "name": "Kitchen", "floor_key": "g:p102"}],
    }


def test_a_floors_level_from_its_number_or_its_name() -> None:
    floors = [
        _space(2, "Ground Floor", "Floor", number="0"),
        _space(3, "1 - EG", "Floor"),
        _space(4, "-1 Keller", "Floor"),
        _space(5, "Attic", "Floor"),
        # A number with a fraction, or a name not starting with one: no level.
        _space(6, "1.5 Mezzanine", "Floor"),
        _space(7, "Floor 2", "Floor"),
    ]
    planned = plan_spaces([_space(1, "House", "Building", *floors)], "g")
    assert [p.level for p in planned] == [0, 1, -1, None, None, None]


def _state(links: dict[str, str], *areas: str, floors: str = "") -> dict[str, object]:
    return {
        "floors": [{"floor_id": f.lower(), "name": f} for f in floors.split()],
        "areas": [{"area_id": a.lower(), "name": a} for a in areas],
        "links": links,
    }


def _room(name: str, space_id: int = 1, puid: int | None = None) -> SpaceInfo:
    room = _space(space_id, name, "Room", numbered=False)
    return replace(room, puid=puid)


def test_a_lasting_link_tells_a_renamed_space() -> None:
    (row,) = compare(
        plan_spaces([_room("Studio", puid=7)], "g"),
        _state({"g:p7": "office"}, "Office"),
    )
    assert (row.state, row.current_name) == (AreaState.RENAMED, "Office")
    assert (row.unclear, row.linked_id, row.old_link) == (None, "office", False)


def test_an_old_link_is_taken_over_with_the_same_name_only() -> None:
    planned = plan_spaces([_room("Office", puid=7)], "g")
    (row,) = compare(planned, _state({"g:1": "office"}, "Office"))
    # Applying it gives it the lasting link; entities go to the area already.
    assert (row.state, row.unclear) == (AreaState.MATCH, None)
    assert (row.linked_id, row.old_link) == ("office", True)
    (row,) = compare(planned, _state({"g:1": "hall"}, "Hall"))
    assert (row.state, row.unclear) == (AreaState.RENAMED, "link")
    # The number is that of another room now: this one is found by its name.
    (row,) = compare(planned, _state({"g:1": "hall"}, "Hall", "Office"))
    assert (row.state, row.current_name) == (AreaState.MATCH, "Office")
    assert (row.linked_id, row.old_link) == (None, False)


def test_an_old_link_does_not_count_beside_a_lasting_one() -> None:
    # Its own area is gone in Home Assistant.
    links = {"g:p7": "office", "g:1": "hall"}
    (row,) = compare(plan_spaces([_room("Office", puid=7)], "g"), _state(links, "Hall"))
    assert (row.state, row.unclear) == (AreaState.NEW, None)
    # The area is that of another room by its lasting link.
    rooms = [_room("Hall", 2, 8), _room("Office", 1, 7)]
    links = {"g:p8": "hall", "g:1": "hall"}
    rows = compare(plan_spaces(rooms, "g"), _state(links, "Hall"))
    assert [(r.state, r.unclear) for r in rows] == [
        (AreaState.LINKED, None),
        (AreaState.NEW, None),
    ]


def test_a_link_of_the_other_kind_is_unclear() -> None:
    planned = plan_spaces([_room("Attic", puid=7)], "g")
    links = {"g:p7": "roof"}
    (row,) = compare(planned, _state(links, floors="Roof"))
    assert (row.state, row.unclear, row.linked_id) == (AreaState.NEW, "link", None)
    (row,) = compare(planned, _state(links, "Attic", floors="Roof"))
    assert (row.state, row.unclear) == (AreaState.MATCH, "link")
    # The id is that of a floor and of an area: only certain with the same name.
    (row,) = compare(planned, _state(links, "Roof", floors="Roof"))
    assert (row.state, row.unclear) == (AreaState.RENAMED, "link")


def _states(
    rooms: list[SpaceInfo], state: dict[str, object]
) -> list[tuple[AreaState, str | None, str | None]]:
    rows = compare(plan_spaces(rooms, "g"), state)
    return [(r.state, r.unclear, r.linked_id) for r in rows]


def test_a_linked_area_is_not_suggested_for_another_room() -> None:
    rooms = [_room("Kitchen", 1, 7), _room("kitchen", 2, 8)]
    # Whichever of the two is linked.
    assert _states(rooms, _state({"g:p7": "kitchen"}, "Kitchen")) == [
        (AreaState.LINKED, None, "kitchen"),
        (AreaState.MATCH, "name", None),
    ]
    assert _states(rooms, _state({"g:p8": "kitchen"}, "Kitchen")) == [
        (AreaState.MATCH, "name", None),
        (AreaState.RENAMED, None, "kitchen"),
    ]
    # Linked by an earlier version of the editor.
    assert _states(rooms, _state({"g:2": "kitchen"}, "Kitchen")) == [
        (AreaState.MATCH, "name", None),
        (AreaState.MATCH, None, "kitchen"),
    ]
    # Such a link does not count beside a lasting one of another room.
    links = {"g:p7": "kitchen", "g:2": "kitchen"}
    assert _states(rooms, _state(links, "Kitchen")) == [
        (AreaState.LINKED, None, "kitchen"),
        (AreaState.MATCH, "name", None),
    ]


def test_an_area_of_a_renamed_room_is_not_suggested_for_another_one() -> None:
    # Not renamed in Home Assistant yet: a new room has the name the area still has there.
    rooms = [_room("Kitchen", 1, 7), _room("Studio", 2, 8)]
    assert _states(rooms, _state({"g:p8": "kitchen"}, "Kitchen")) == [
        (AreaState.MATCH, "name", None),
        (AreaState.RENAMED, None, "kitchen"),
    ]
    # Or the name the area is about to get.
    assert _states(rooms[::-1], _state({"g:p7": "office"}, "Office")) == [
        (AreaState.NEW, None, None),
        (AreaState.RENAMED, None, "office"),
    ]
    rooms = [_room("Kitchen", 1, 7), _room("Kitchen", 2, 8)]
    assert _states(rooms, _state({"g:p8": "office"}, "Office")) == [
        (AreaState.NEW, "name", None),
        (AreaState.RENAMED, None, "office"),
    ]


def test_only_one_of_two_rooms_gets_the_area_of_their_name() -> None:
    rooms = [_room("Kitchen", 1, 7), _room("Kitchen", 2, 8), _room("Hall", 3, 9)]
    assert _states(rooms, _state({}, "Kitchen")) == [
        (AreaState.MATCH, None, None),
        (AreaState.MATCH, "name", None),
        (AreaState.NEW, None, None),
    ]
    # Also when Home Assistant has none yet: the second would get that of the first.
    assert [s[:2] for s in _states(rooms, _state({}))] == [
        (AreaState.NEW, None),
        (AreaState.NEW, "name"),
        (AreaState.NEW, None),
    ]
    # One that may be linked to another area does not hold the name.
    assert _states(rooms, _state({"g:1": "attic"}, "Attic"))[:2] == [
        (AreaState.RENAMED, "link", "attic"),
        (AreaState.NEW, None, None),
    ]


def test_a_room_that_is_certain_goes_before_one_on_an_unclear_floor() -> None:
    floor = _space(1, "Ground", "Floor", _room("Kitchen", 2, 7), numbered=False)
    planned = plan_spaces([floor, _room("Kitchen", 3, 8)], "g")
    state = _state({"g:1": "attic"}, floors="Attic")
    assert [(r.planned.space_id, r.unclear) for r in compare(planned, state)] == [
        (1, "link"),
        (2, "name"),
        (3, None),
    ]


def test_rooms_that_share_an_area_already_stay_linked() -> None:
    rooms = [_room("Kitchen", 1, 7), _room("Kitchen", 2, 8)]
    links = {"g:p7": "kitchen", "g:p8": "kitchen"}
    assert (
        _states(rooms, _state(links, "Kitchen"))
        == [(AreaState.LINKED, None, "kitchen")] * 2
    )


def test_spaces_without_a_number_of_their_own_keep_the_old_key() -> None:
    # The same number twice tells none of them.
    rooms = [_room("A", 1), _room("B", 2, 7), _room("C", 3, 7), _room("D", 4, 8)]
    planned = plan_spaces(rooms, "g")
    assert [p.key for p in planned] == ["g:1", "g:2", "g:3", "g:p8"]


def test_renaming_with_an_old_link_links_it_first() -> None:
    rows = compare(
        plan_spaces([_room("Office", puid=7)], "g"), _state({"g:1": "hall"}, "Hall")
    )
    entry = {"key": "g:p7", "name": "Office", "floor_key": None}
    assert request(rows)["areas"] == [{**entry, "area_id": "hall"}, entry]


def test_an_area_is_sent_with_the_key_its_floor_is_known_by() -> None:
    planned = plan_spaces([_house()], "g")
    rows = compare(planned, _state({"g:2": "ground floor"}))
    assert request(rows[1:2])["areas"][0]["floor_key"] == "g:p102"
    state = _state({"g:2": "gf"})
    state["floors"] = [{"floor_id": "gf", "name": "Ground Floor"}]
    rows = compare(planned, state)
    # The floor has its old link alone, unless it is sent too.
    assert request(rows[1:2])["areas"][0]["floor_key"] == "g:2"
    assert request(rows[:2])["areas"][0]["floor_key"] == "g:p102"
