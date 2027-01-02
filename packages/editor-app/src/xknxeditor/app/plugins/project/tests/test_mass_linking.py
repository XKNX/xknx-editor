"""The rules of the Mass Linker, without its window."""

import pytest

from xknxeditor.app.device import ComObject, ComObjectFlags
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.plugins.project.mass_linking import (
    LinkAddress,
    LinkStatus,
    ObjectPair,
    dpt_label,
    first_free_values,
    link_status,
    object_text,
    sequential_targets,
    start_value,
    suggest_links,
    suggest_pairs,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle

READY = LinkStatus.READY
AMBIGUOUS = LinkStatus.AMBIGUOUS
INCOMPATIBLE = LinkStatus.INCOMPATIBLE
UNMATCHED = LinkStatus.UNMATCHED


def _object(name: str, token: str | None, function: str = "") -> ComObject:
    return ComObject(name, name, dpt_from_token(token), ComObjectFlags(), function)


def _address(ga_id: int, name: str, token: str | None) -> LinkAddress:
    return LinkAddress(ga_id, ga_id, f"0/0/{ga_id}", name, dpt_from_token(token))


def _suggested(co: ComObject, *addresses: LinkAddress) -> tuple[int | None, LinkStatus]:
    [(address, status)] = suggest_links([co], addresses)
    return address.ga_id if address is not None else None, status


# -- an object and an existing group address -------------------------------


def test_a_name_match_is_constrained_by_the_main_type() -> None:
    addresses = (
        _address(1, "Kitchen light", "DPT-1"),
        _address(2, "Kitchen light", "DPT-3"),
        _address(3, "Temperature", "DPT-9"),
    )
    # main type 1 -> picks the name match with the matching main type (id 1), ready
    assert _suggested(_object("Kitchen light", "DPT-1"), *addresses) == (1, READY)
    # main type 5, only name matches of another main type -> blocked
    assert _suggested(_object("Kitchen light", "DPT-5"), *addresses) == (
        None,
        INCOMPATIBLE,
    )
    # unknown type of the address among matches -> ambiguous (assigns it)
    assert _suggested(
        _object("Temperature", "DPT-9"), _address(3, "Temperature", None)
    ) == (3, AMBIGUOUS)
    # unknown type of the object -> assign first name match, ambiguous
    assert _suggested(_object("Kitchen light", None), *addresses) == (1, AMBIGUOUS)
    # no name match -> unmatched
    assert _suggested(_object("Blinds", "DPT-1"), *addresses) == (None, UNMATCHED)


@pytest.mark.parametrize(
    ("name", "addresses", "expected"),
    [
        # A blank address name must not match everything, nor a blank object name.
        ("Light", [""], (None, UNMATCHED)),
        ("-", ["-", "Light"], (None, UNMATCHED)),
        # Short object name: no substring matching (would otherwise match half the project).
        ("on", ["on/off switch"], (None, UNMATCHED)),
        ("on", ["On"], (1, READY)),
        # Neither for a short address name, which many object names contain ("a" is in "status").
        ("Switching status", ["A"], (None, UNMATCHED)),
        ("WC switching", ["WC"], (1, READY)),
        # An exact name wins over one that holds it.
        ("Light", ["Hall light", "light"], (2, READY)),
        # Several equally valid compatible targets -> ambiguous (assigns the first).
        ("Light", ["Light", "Light"], (1, AMBIGUOUS)),
    ],
)
def test_which_names_match(
    name: str, addresses: list[str], expected: tuple[int | None, LinkStatus]
) -> None:
    listed = [_address(i, text, "DPT-1") for i, text in enumerate(addresses, 1)]
    assert _suggested(_object(name, "DPT-1"), *listed) == expected


def test_the_function_tells_the_objects_of_a_channel_apart() -> None:
    """#446: the switching and the status object of one channel share its name. Their function
    tells them apart, and punctuation does not count."""
    address = _address(10, "+UV1-DA3-B: Kanal B-Schalten", "DPST-1-1")
    switch = _object("B: Kanal B", "DPST-1-1", "Schalten")
    status = _object("B: Kanal B", "DPST-1-11", "Status Ein/Aus")
    assert _suggested(switch, address) == (10, READY)
    assert _suggested(status, address) == (None, UNMATCHED)
    # An object whose name holds its function already is matched by that name alone.
    same = _object("Kitchen light", "DPST-1-1", "Kitchen light")
    assert _suggested(same, _address(1, "Kitchen light", "DPST-1-1")) == (1, READY)


def test_another_subtype_of_the_same_main_type_is_not_ok() -> None:
    status = _object("Light", "DPST-1-11")
    switching = _address(1, "Light", "DPST-1-1")
    plain = _address(3, "Light", "DPT-1")
    # The object's own subtype wins over another one of the same main type, and over none.
    own = _address(2, "Light", "DPST-1-11")
    assert _suggested(status, switching, plain, own) == (2, READY)
    # A target without a subtype still fits.
    assert _suggested(status, switching, plain) == (3, READY)
    # Only another subtype (a status 1.011 for a switching 1.001): assigned, but to decide.
    assert _suggested(status, switching) == (1, AMBIGUOUS)
    # It still comes before an address of an unknown type.
    assert _suggested(status, _address(4, "Light", None), switching) == (1, AMBIGUOUS)


@pytest.mark.parametrize(
    ("ours", "theirs", "expected"),
    [
        ("DPST-1-11", "DPST-1-1", AMBIGUOUS),
        ("DPST-1-1", "DPST-1-1", READY),
        ("DPST-1-11", "DPT-1", READY),
        ("DPT-1", "DPST-1-11", READY),
        ("DPST-16-0", "DPST-16-1", AMBIGUOUS),
        ("DPST-1-1", "DPST-5-1", INCOMPATIBLE),
        ("DPST-1-1", None, AMBIGUOUS),
        (None, "DPST-1-1", AMBIGUOUS),
    ],
)
def test_the_status_of_a_chosen_address(
    ours: str | None, theirs: str | None, expected: LinkStatus
) -> None:
    assert link_status(_object("A", ours), _address(1, "B", theirs)) is expected
    assert link_status(_object("A", ours), None) is UNMATCHED


def test_sequential_targets_assigns_ascending_from_start() -> None:
    # existing GAs (raw value, id), unordered; assign 3 rows starting at value 2.
    existing = [(5, 105), (2, 102), (3, 103), (1, 101)]
    assert sequential_targets(existing, 2, 3) == [102, 103, 105]


def test_sequential_targets_runs_out_returns_none() -> None:
    assert sequential_targets([(10, 1)], 0, 3) == [1, None, None]
    assert sequential_targets([], 0, 2) == [None, None]
    assert sequential_targets([(1, 1)], 5, 1) == [None]  # none >= start


# -- a pair of objects and a new group address -----------------------------


def test_first_free_values_skips_used_and_zero() -> None:
    assert first_free_values({2, 3}, 1, 3) == [1, 4, 5]  # 2,3 used -> 1,4,5
    assert first_free_values(set(), 0, 1) == [1]  # 0 excluded, starts at 1
    assert first_free_values(set(), 5, 2) == [5, 6]  # honours start
    used = {1, 2}
    assert first_free_values(used, 1, 2) == [3, 4]
    assert used == {1, 2}  # caller's set is not mutated


def test_first_free_values_respects_upper_bound() -> None:
    # never returns a value above the 16-bit maximum; returns fewer when exhausted.
    assert first_free_values(set(), 65535, 3) == [65535]
    assert first_free_values(set(), 65535, 3, limit=65535) == [65535]
    assert first_free_values({65535}, 65535, 1) == []  # last slot used -> nothing free


def test_a_start_address_is_none_while_it_is_no_group_address() -> None:
    style = GroupAddressStyle.THREE_LEVEL
    assert start_value(" ", 0, style) == 0
    assert start_value("0/1/2", 1, style) == 0x102
    assert start_value("0/9/2", 1, style) is None
    assert start_value("x", 1, style) is None


def test_pairs_get_free_addresses_and_names_of_their_own() -> None:
    def pair(
        source: str,
        target: str | None = "T",
        address: str = "",
        name: str = "",
        linked: bool = False,
    ) -> ObjectPair:
        return ObjectPair(source, target, address, name, linked)

    pairs = [
        pair("Light"),
        pair("Light"),
        pair("No target", target=None),
        pair("Linked", address="0/0/5", linked=True),
        pair("Light", address="0/0/4"),
        pair("Blind", name="Typed"),
        pair("typed"),
    ]
    existing = [(3, "light (2)"), (9, "")]
    style = GroupAddressStyle.THREE_LEVEL
    assert suggest_pairs(pairs, existing, "0/0/2", "", style) == {
        0: ("0/0/2", "Light"),
        1: ("0/0/5", "Light (3)"),
        4: ("", "Light (4)"),
        5: ("0/0/6", ""),
        6: ("0/0/7", "typed (2)"),
    }
    # The last address there is goes to the first pair.
    last = suggest_pairs(pairs, existing, "31/7/255", "{n} {target}", style)
    assert [address for address, _name in last.values()] == ["31/7/255", "", "", "", ""]
    assert [name for _address, name in last.values()] == [
        "1 T",
        "2 T",
        "4 T",
        "",
        "6 T",
    ]


# -- texts -----------------------------------------------------------------


def test_types_are_shown_short_and_unknown_ones_not_at_all() -> None:
    labels = {None: "", "DPT-5": "5", "DPST-10-1": "10.1", "DPST-16-0": "16.0"}
    assert {token: dpt_label(dpt_from_token(token)) for token in labels} == labels


def test_an_object_shows_what_tells_it_apart() -> None:
    co = _object("Hall", "DPST-1-1", "Switch")
    co.number = 7
    assert object_text(co) == "#7  Hall  Switch  1.1"
    assert object_text(_object("", None)) == "#0  ?"
    assert object_text(_object("Switch", None, "Switch")) == "#0  Switch"
