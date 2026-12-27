"""Building functions as entities of Home Assistant's KNX integration."""

from __future__ import annotations

from xknxeditor.app.integrations.home_assistant.entities import (
    SOURCE_EDITOR,
    SOURCE_HOME_ASSISTANT,
    addresses_differ,
    entity_candidates,
    entity_request,
    existing_entities,
    function_key,
    suggestion_candidates,
)
from xknxeditor.proj.core.service import (
    FunctionGroupAddressInfo,
    FunctionInfo,
    SpaceInfo,
)

# Group address id -> (printed address, datapoint type, raw).
_ADDRESSES = {
    1: ("1/1/1", "DPST-1-1", 0x0901),
    2: ("1/1/2", "DPST-5-1", 0x0902),
    3: ("1/1/3", "DPST-1-8", 0x0903),
    4: ("1/1/4", "DPST-1-7", 0x0904),
    5: ("1/1/5", "DPST-5-1", 0x0905),
    6: ("1/2/1", "DPST-9-1", 0x0A01),
    7: ("1/2/2", "DPST-9-1", 0x0A02),
    8: ("1/2/3", "DPST-20-102", 0x0A03),
    9: ("1/2/4", "DPST-1-1", 0x0A04),
}


def _lookup(ga_id: int) -> tuple[str | None, int] | None:
    found = _ADDRESSES.get(ga_id)
    return (found[1], found[2]) if found else None


def _function(
    function_id: int, name: str, kind: str, *links: tuple[int, str]
) -> FunctionInfo:
    return FunctionInfo(
        id=function_id,
        name=name,
        function_type=kind,
        usage_text="",
        group_addresses=[
            FunctionGroupAddressInfo(
                id=index, group_address_id=ga, text=_ADDRESSES[ga][0], role=role
            )
            for index, (ga, role) in enumerate(links)
        ],
    )


def _room(*functions: FunctionInfo) -> list[SpaceInfo]:
    room = SpaceInfo(
        id=7,
        name="Kitchen",
        space_type="Room",
        number="",
        usage_text="",
        description="",
        children=[],
        devices=[],
        functions=list(functions),
    )
    house = SpaceInfo(
        id=1,
        name="House",
        space_type="Building",
        number="",
        usage_text="",
        description="",
        children=[room],
        devices=[],
        functions=[],
    )
    return [house]


def test_each_type_and_its_configuration() -> None:
    tree = _room(
        _function(10, "Ceiling", "FT-6", (1, "SwitchOnOff"), (2, "DimmingValue")),
        _function(11, "Socket", "FT-10", (1, "SwitchOnOff")),
        _function(
            12,
            "Blind",
            "FT-7",
            (3, "MoveUpDown"),
            (4, "StopStepUpDown"),
            (5, "CurrentAbsolutePositionBlindsPercentage"),
        ),
        # No entity for heating without its temperatures, nor for a light without its
        # switching address.
        _function(13, "Heating", "FT-9", (2, "ValvePosition"), (7, "TempRoomSetpoint")),
        _function(14, "Lamp", "FT-1", (2, "")),
    )
    found = entity_candidates(tree, "g", _lookup)
    assert [(c.name, c.platform) for c in found] == [
        ("Ceiling", "light"),
        ("Socket", "switch"),
        ("Blind", "cover"),
    ]
    ceiling, socket, blind = found
    assert ceiling.knx == {
        "ga_switch": {"write": "1/1/1", "state": None, "passive": []},
        "ga_brightness": {"write": "1/1/2", "state": None, "passive": []},
    }
    assert ceiling.group_addresses == ("1/1/1", "1/1/2")
    assert ceiling.key == function_key("g", 10)
    assert ceiling.space_key == "g:7"
    assert ceiling.path == "House / Kitchen / Ceiling"
    assert ceiling.main_raw == 0x0901
    assert socket.knx == {"ga_switch": {"write": "1/1/1", "state": None, "passive": []}}
    assert blind.knx == {
        "ga_up_down": {"write": "1/1/3", "state": None, "passive": []},
        "ga_step": {"write": "1/1/4", "state": None, "passive": []},
        "ga_position_state": {"write": None, "state": "1/1/5", "passive": []},
    }


def test_heating_becomes_a_climate_entity() -> None:
    tree = _room(
        _function(
            20,
            "Radiator",
            "FT-9",
            (6, "TempRoom"),
            (7, "TempRoomSetpoint"),
            (2, "ValvePosition"),
            (8, "HVACMode"),
        ),
        # Roles from the datapoint types: the first temperature is the room's.
        _function(21, "Floor", "FT-8", (6, ""), (7, ""), (9, "")),
    )
    radiator, floor = entity_candidates(tree, "g", _lookup)
    assert radiator.platform == "climate"
    assert radiator.knx == {
        # The setpoint is written and read back on its address.
        "target_temperature": {
            "ga_temperature_target": {"write": "1/2/2", "state": "1/2/2", "passive": []}
        },
        "ga_temperature_current": {"write": None, "state": "1/2/1", "passive": []},
        "ga_operation_mode": {"write": "1/2/3", "state": "1/2/3", "passive": []},
        "ga_valve": {"write": None, "state": "1/1/2", "passive": []},
    }
    # Known by its setpoint: the room temperature has a sensor of its own often.
    assert radiator.main_raw == 0x0A02
    assert radiator.group_addresses == ("1/2/2", "1/2/1", "1/2/3", "1/1/2")
    # A switching valve tells whether the room is being heated.
    assert floor.knx["ga_active"] == {"write": None, "state": "1/2/4", "passive": []}
    assert "ga_valve" not in floor.knx


def test_roles_not_stored_come_from_the_datapoint_types() -> None:
    tree = _room(_function(10, "Ceiling", "FT-1", (1, ""), (1, "")))
    (light,) = entity_candidates(tree, "g", _lookup)
    # The first 1.001 address switches, the next reports.
    assert light.knx == {
        "ga_switch": {"write": "1/1/1", "state": "1/1/1", "passive": []}
    }
    assert light.group_addresses == ("1/1/1",)


def test_the_first_of_two_addresses_with_the_same_role_is_used() -> None:
    """As in the KNX integration's suggestions: the others are left out."""
    tree = _room(
        _function(
            10,
            "Ceiling",
            "FT-1",
            (4, "InfoOnOff"),
            (1, "SwitchOnOff"),
            (9, "SwitchOnOff"),
            (3, "InfoOnOff"),
        )
    )
    (light,) = entity_candidates(tree, "g", _lookup)
    assert light.knx == {
        "ga_switch": {"write": "1/1/1", "state": "1/1/4", "passive": []}
    }
    assert light.main_raw == 0x0901
    # Nor are the devices of the others waited for.
    assert set(light.group_address_ids) == {4, 1}


def test_what_is_sent_and_what_exists_already() -> None:
    (light,) = entity_candidates(
        _room(_function(10, "Ceiling", "FT-1", (1, "SwitchOnOff"))), "g", _lookup
    )
    assert entity_request(light, "kitchen") == {
        "key": light.key,
        "platform": "light",
        "name": "Ceiling",
        "knx": light.knx,
        "area_id": "kitchen",
    }
    users = {
        0x0901: [
            {"kind": "entity", "entity_id": "light.old"},
            {"kind": "expose", "name": "sensor.sun state"},
        ]
    }
    assert existing_entities(light, users) == ["light.old"]
    assert existing_entities(light, {}) == []


def test_whether_an_entity_has_other_addresses_than_its_function() -> None:
    wanted = {"ga_switch": {"write": "1/1/1", "state": "1/1/2", "passive": []}}
    assert not addresses_differ(wanted, None)
    # Keys added in Home Assistant (colour, a passive address) do not count.
    assert not addresses_differ(
        wanted,
        {
            "ga_switch": {"write": "1/1/1", "state": "1/1/2", "passive": ["1/1/9"]},
            "ga_color": {"write": "1/1/5"},
            "sync_state": True,
        },
    )
    assert addresses_differ(wanted, {"ga_switch": {"write": "1/1/3", "state": "1/1/2"}})
    assert addresses_differ(wanted, {"ga_switch": {"write": "1/1/1"}})
    assert addresses_differ(wanted, {})


def test_addresses_in_a_part_of_the_configuration() -> None:
    target = {
        "ga_temperature_target": {"write": "1/2/2", "state": "1/2/2", "passive": []}
    }
    wanted = {"target_temperature": target}
    # The limits set in Home Assistant do not count.
    assert not addresses_differ(
        wanted,
        {"target_temperature": {**target, "min_temp": 5.0, "max_temp": 30.0}},
    )
    assert addresses_differ(
        wanted,
        {
            "target_temperature": {
                "ga_temperature_target": {"write": "1/2/9", "state": "1/2/2"}
            }
        },
    )
    assert addresses_differ(wanted, {"target_temperature": None})


def _suggestion(function_id: str, **changes: object) -> dict[str, object]:
    """A suggestion of the KNX integration for a building function (``fn`` provider)."""
    suggestion: dict[str, object] = {
        "id": f"fn_{function_id}",
        "suggested_name": "Kitchen Ceiling",
        "group_id": "P-0001-0_BP-7",
        "group_name": "Kitchen",
        "platform_options": ["light"],
        "suggestions": {
            "light": {
                "knx": {
                    "ga_switch": {"write": "1/1/1", "state": "1/1/1", "passive": []}
                },
                "matched_group_addresses": [
                    {"address": "1/1/1", "name": "Ceiling"},
                    {"address": "9/9/9", "name": "Not in the project"},
                    {"address": "1/1/1", "name": "Ceiling"},
                ],
                "unmatched": ["DimmingControl"],
            }
        },
        "metadata": {"function_type": "FT-1", "roles": {"SwitchOnOff": "stored"}},
    }
    suggestion.update(changes)
    return suggestion


def test_the_knx_integrations_suggestions_become_the_candidates() -> None:
    imported = FunctionInfo(
        id=3,
        name="Ceiling",
        function_type="FT-1",
        usage_text="",
        group_addresses=[],
        source_id="P-0001-0_F-12",
    )
    created = _function(4, "Wall", "FT-1", (9, "SwitchOnOff"))
    unsuggested = _function(5, "Socket", "FT-10", (1, "SwitchOnOff"))
    addresses = {"1/1/1": (0x0901, 1)}

    candidates = suggestion_candidates(
        _room(imported, created, unsuggested),
        "guid",
        {
            "F-12": _suggestion("F-12"),
            # A function created in the editor is known by its row id.
            "F-x4": _suggestion("F-x4", suggested_name=""),
        },
        addresses,
    )

    first, second = candidates
    assert first.key == function_key("guid", 3)
    assert (first.name, first.platform, first.source) == (
        "Kitchen Ceiling",
        "light",
        SOURCE_HOME_ASSISTANT,
    )
    assert first.knx == {
        "ga_switch": {"write": "1/1/1", "state": "1/1/1", "passive": []}
    }
    assert first.group_addresses == ("1/1/1", "9/9/9")
    assert (first.main_raw, first.group_address_ids) == (0x0901, (1,))
    assert first.unmatched == ("DimmingControl",)
    assert first.path == "House / Kitchen / Ceiling"
    # Without a suggested name: the function's.
    assert second.name == "Wall"


def test_a_function_without_a_suggestion_keeps_the_editors_candidate() -> None:
    imported = FunctionInfo(
        id=3,
        name="Ceiling",
        function_type="FT-1",
        usage_text="",
        group_addresses=[],
        source_id="P-0001-0_F-12",
    )
    unsuggested = _function(5, "Socket", "FT-10", (1, "SwitchOnOff"))
    tree = _room(imported, unsuggested)
    own = {c.function_id: c for c in entity_candidates(tree, "guid", _lookup)}
    assert set(own) == {5}

    first, second = suggestion_candidates(
        tree, "guid", {"F-12": _suggestion("F-12")}, {"1/1/1": (0x0901, 1)}, own
    )

    # In tree order: the suggested one, then the editor's own for the other function.
    assert (first.function_id, first.source) == (3, SOURCE_HOME_ASSISTANT)
    assert second == own[5]
    assert second.source == SOURCE_EDITOR
    # A suggestion that makes no candidate falls back as well.
    (only,) = suggestion_candidates(
        _room(unsuggested),
        "guid",
        {"F-x5": _suggestion("F-x5", platform_options=[])},
        {},
        own,
    )
    assert only == own[5]


def test_suggestions_of_another_form_make_no_candidate() -> None:
    function = FunctionInfo(
        id=3,
        name="Ceiling",
        function_type="FT-1",
        usage_text="",
        group_addresses=[],
        source_id="P-0001-0_F-12",
    )
    for broken in (
        _suggestion("F-12", platform_options=[]),
        _suggestion("F-12", suggestions=[]),
        _suggestion("F-12", platform_options=["cover"]),
        _suggestion("F-12", suggestions={"light": {"knx": []}}),
    ):
        assert suggestion_candidates(_room(function), "g", {"F-12": broken}, {}) == []
    # No addresses it uses known: none to switch with.
    (candidate,) = suggestion_candidates(
        _room(function),
        "g",
        {"F-12": _suggestion("F-12", suggestions={"light": {"knx": {}}})},
        {},
    )
    assert (candidate.group_addresses, candidate.main_raw) == ((), None)
    assert candidate.unmatched == ()
