"""The role of each group address of a building function, from its type."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import permutations

import pytest

from xknxeditor.proj.core.function_roles import (
    FUNCTION_POINTS,
    LinkRole,
    function_roles,
    link_roles,
)


def test_roles_follow_the_function_points_by_datapoint_type() -> None:
    # Dimmable light: switching, dimming, value, status, dimming value.
    links = [
        ("", "DPST-3-7"),
        ("", "DPST-1-1"),
        ("", "DPST-1-1"),
        ("", "DPST-5-1"),
        ("", "DPST-5-1"),
    ]
    assert function_roles("FT-6", links) == [
        "DimmingControl",
        "SwitchOnOff",
        "InfoOnOff",
        "DimmingValue",
        "InfoDimmingValue",
    ]


def test_without_a_datapoint_type_the_points_are_taken_in_order() -> None:
    assert function_roles("FT-1", [("", None), ("", "")]) == [
        "SwitchOnOff",
        "InfoOnOff",
    ]


def test_a_stored_role_of_the_type_stays_and_others_are_replaced() -> None:
    assert function_roles("FT-1", [("InfoOnOff", None), ("Old", None)]) == [
        "InfoOnOff",
        "SwitchOnOff",
    ]


def test_the_same_main_type_matches_and_no_point_left_gives_none() -> None:
    # 1.002 (boolean) takes a 1.001 point; a third group address finds none, nor does 9.001.
    links = [("", "DPST-1-2"), ("", "DPT-1"), ("", "DPST-1-1"), ("", "DPST-9-1")]
    assert function_roles("FT-1", links) == ["SwitchOnOff", "InfoOnOff", "", ""]


@pytest.mark.parametrize("function_type", ["FT-1", "FT-2", "FT-6", "FT-10"])
def test_a_state_never_gets_the_role_of_a_command(function_type: str) -> None:
    state, switch = ("", "DPST-1-11"), ("", "DPST-1-1")
    for links in permutations([(state, "InfoOnOff"), (switch, "SwitchOnOff")]):
        assert function_roles(function_type, [link for link, _role in links]) == [
            role for _link, role in links
        ]
    assert function_roles(function_type, [state]) == ["InfoOnOff"]
    assert function_roles(function_type, [state, state]) == ["InfoOnOff", ""]
    assert function_roles(function_type, [("InfoOnOff", None), state]) == [
        "InfoOnOff",
        "",
    ]
    assert function_roles(function_type, [("SwitchOnOff", "DPST-1-11")]) == [
        "SwitchOnOff"
    ]


def test_custom_and_unknown_types_keep_the_stored_roles() -> None:
    assert function_roles("FT-0", [("Mine", None), ("", "DPST-1-1")]) == ["Mine", ""]
    assert function_roles(None, [("", None)]) == [""]
    assert function_roles("FT-99", [("X", None)]) == ["X"]


# --- which roles are certain ---

# (what the address is for, stored role, datapoint type, roles its group objects tell)
type _Link = tuple[str, str, str | None, tuple[str, ...]]


def _in_every_order(function_type: str, links: Sequence[_Link]) -> dict[str, LinkRole]:
    """The role of each link by what it is for. What is certain does not depend on the order."""
    found: list[dict[str, LinkRole]] = []
    for order in permutations(links):
        roles = link_roles(
            function_type,
            [(stored, dpt) for _for, stored, dpt, _told in order],
            [told for _for, _stored, _dpt, told in order],
        )
        found.append({link[0]: role for link, role in zip(order, roles, strict=True)})
    for name, role in found[0].items():
        assert {f[name].certain for f in found} == {role.certain}
        if role.certain:
            assert {f[name].role for f in found} == {role.role}
    return found[0]


@pytest.mark.parametrize("function_type", [t for t in FUNCTION_POINTS if t != "FT-0"])
@pytest.mark.parametrize("told", [False, True])
@pytest.mark.parametrize("dpt", ["exact", "main", "none"])
def test_in_no_order_a_wrong_role_is_certain(
    function_type: str, told: bool, dpt: str
) -> None:
    """Every function point linked, in every order: a role is right, or not certain."""
    points = FUNCTION_POINTS[function_type]
    main = {name: f"DPT-{point.split('-')[1]}" for name, point in points}
    found = _in_every_order(
        function_type,
        [
            (
                name,
                "",
                {"exact": point, "main": main[name], "none": None}[dpt],
                (name,) if told else (),
            )
            for name, point in points
        ],
    )
    types = [main[n] if dpt == "main" else p for n, p in points]
    for (name, _point), own in zip(points, types, strict=True):
        role = found[name]
        only = dpt != "none" and types.count(own) == 1
        if dpt == "main":
            only = [main[n] for n, _p in points].count(own) == 1
        assert role.certain == (told or only)
        assert not role.certain or role.role == name
        assert role.certain or name in role.possible


@pytest.mark.parametrize("state_type", ["DPST-1-1", "DPST-1-2", "DPT-1", None])
def test_a_switched_light_is_unclear_without_a_hint(state_type: str | None) -> None:
    links: list[_Link] = [("switch", "", "DPST-1-1", ()), ("state", "", state_type, ())]
    assert not any(r.certain for r in _in_every_order("FT-1", links).values())
    # Nor is a single one.
    assert not _in_every_order("FT-1", links[:1])["switch"].certain


def test_the_type_of_a_state_tells_both() -> None:
    links: list[_Link] = [
        ("switch", "", "DPST-1-1", ()),
        ("state", "", "DPST-1-11", ()),
    ]
    found = _in_every_order("FT-1", links)
    assert found["switch"] == LinkRole("SwitchOnOff", True)
    assert found["state"] == LinkRole("InfoOnOff", True)


def test_what_is_left_beside_a_stored_role_is_certain_for_one_link_only() -> None:
    stored: _Link = ("stored", "InfoOnOff", None, ())
    one: _Link = ("one", "", "DPST-1-1", ())
    assert _in_every_order("FT-1", [stored, one])["one"] == LinkRole(
        "SwitchOnOff", True
    )
    for other in ("DPST-1-1", "DPST-1-3", "DPT-1", None):
        found = _in_every_order("FT-1", [stored, one, ("two", "", other, ())])
        assert not found["one"].certain
        assert not found["two"].certain


@pytest.mark.parametrize("dpt", ["DPST-9-7", "DPST-1-1", None])
def test_another_subtype_or_none_is_never_certain(dpt: str | None) -> None:
    """A humidity (9.007) is no setpoint because the room temperature is known."""
    links: list[_Link] = [("room", "TempRoom", "DPST-9-1", ()), ("other", "", dpt, ())]
    assert not _in_every_order("FT-9", links)["other"].certain


def test_an_unknown_type_does_not_make_a_type_that_fits_once_unclear() -> None:
    links: list[_Link] = [("move", "", "DPST-1-8", ()), ("other", "", None, ())]
    found = _in_every_order("FT-3", links)
    assert found["move"] == LinkRole("MoveUpDown", True)
    assert not found["other"].certain


def test_group_objects_that_contradict_make_nothing_certain() -> None:
    both = ("SwitchOnOff", "InfoOnOff")
    command = ("SwitchOnOff",)
    # Told both, two commands, and a command on the type of a state.
    for links in (
        [("a", "", "DPST-1-1", both), ("b", "", "DPST-1-1", ())],
        [("a", "", "DPST-1-1", command), ("b", "", "DPST-1-1", command)],
        [("a", "", "DPST-1-11", command), ("b", "", "DPST-1-1", ())],
    ):
        assert not any(r.certain for r in _in_every_order("FT-1", links).values())


def test_a_second_address_for_a_stored_role_is_not_used() -> None:
    links: list[_Link] = [
        ("lamp", "SwitchOnOff", "DPST-1-1", ()),
        ("all off", "", "DPST-1-1", ("SwitchOnOff",)),
    ]
    assert _in_every_order("FT-1", links)["all off"] == LinkRole("", True)


def test_the_stored_roles_of_custom_types_are_certain() -> None:
    assert link_roles("FT-0", [("Mine", None), ("", None)]) == [
        LinkRole("Mine", True),
        LinkRole("", True),
    ]
