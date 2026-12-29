"""Building-function edits: create/rename/set-type/remove and group-address assignment, each an
event with a working undo/redo round-trip. Spaces come from import, so the test inserts one space
directly, then drives everything through the public service methods."""

from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.models import Function, Installation, Space


def _new(tmp_path: Path) -> tuple[ProjectService, str]:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0001")
    return svc, pid


def _space(svc: ProjectService, pid: str, name: str = "Flur") -> int:
    session = svc._state(pid).session  # type: ignore[attr-defined]
    inst = session.query(Installation).first()
    assert inst is not None
    space = Space(installation_id=inst.id, name=name, space_type="Room")
    session.add(space)
    session.flush()
    return space.id


def _insert_function(
    svc: ProjectService, pid: str, space_id: int, name: str, order: int
) -> int:
    session = svc._state(pid).session  # type: ignore[attr-defined]
    function = Function(space_id=space_id, function_type="FT-1", name=name, order=order)
    session.add(function)
    session.flush()
    return function.id


def _order(svc: ProjectService, pid: str, space_id: int) -> list[int]:
    session = svc._state(pid).session  # type: ignore[attr-defined]
    return [
        function.order
        for function in session.query(Function)
        .filter(Function.space_id == space_id)
        .order_by(Function.order, Function.id)
    ]


def _create(
    svc: ProjectService,
    pid: str,
    space_id: int,
    name: str,
    with_addresses: bool,
) -> int:
    if not with_addresses:
        return svc.create_function(pid, space_id, "FT-1", name)
    ga = svc.create_group_address(pid, 0, 1, "Schalten")
    return svc.create_function_with_group_addresses(
        pid, space_id, "FT-1", name, [(ga, "")]
    )


def _functions(svc: ProjectService, pid: str, space_id: int):
    def walk(spaces):
        for s in spaces:
            if s.id == space_id:
                return s.functions
            hit = walk(s.children)
            if hit is not None:
                return hit
        return None

    return walk(svc.space_tree(pid, 0)) or []


def _find_space(svc: ProjectService, pid: str, name: str):
    def walk(spaces):
        for s in spaces:
            if s.name == name:
                return s
            hit = walk(s.children)
            if hit is not None:
                return hit
        return None

    return walk(svc.space_tree(pid, 0))


def test_create_rename_set_type_with_undo(tmp_path: Path) -> None:
    svc, pid = _new(tmp_path)
    sid = _space(svc, pid)

    fid = svc.create_function(pid, sid, "FT-1", "Deckenlicht")
    fns = _functions(svc, pid, sid)
    assert [(f.id, f.name, f.function_type) for f in fns] == [
        (fid, "Deckenlicht", "FT-1")
    ]

    svc.rename_function(pid, fid, "Deckenlicht Flur")
    svc.set_function_type(pid, fid, "FT-6")
    f = _functions(svc, pid, sid)[0]
    assert f.name == "Deckenlicht Flur" and f.function_type == "FT-6"

    svc.undo(pid)  # undo set_type
    assert _functions(svc, pid, sid)[0].function_type == "FT-1"
    svc.undo(pid)  # undo rename
    assert _functions(svc, pid, sid)[0].name == "Deckenlicht"
    svc.undo(pid)  # undo create
    assert _functions(svc, pid, sid) == []
    svc.redo(pid)  # redo create
    assert _functions(svc, pid, sid)[0].name == "Deckenlicht"


def test_function_group_address_assign_and_remove(tmp_path: Path) -> None:
    svc, pid = _new(tmp_path)
    sid = _space(svc, pid)
    fid = svc.create_function(pid, sid, "FT-1", "Licht")
    ga = svc.create_group_address(pid, 0, 1, "Schalten")

    link = svc.add_function_group_address(pid, fid, ga, role="DR-1")
    gas = _functions(svc, pid, sid)[0].group_addresses
    assert [(g.id, g.group_address_id, g.role) for g in gas] == [(link, ga, "DR-1")]

    svc.undo(pid)  # undo assign
    assert _functions(svc, pid, sid)[0].group_addresses == []
    svc.redo(pid)  # redo assign
    assert len(_functions(svc, pid, sid)[0].group_addresses) == 1

    svc.remove_function_group_address(pid, link)
    assert _functions(svc, pid, sid)[0].group_addresses == []
    svc.undo(pid)  # undo remove -> link back with same id + role
    gas = _functions(svc, pid, sid)[0].group_addresses
    assert [(g.id, g.role) for g in gas] == [(link, "DR-1")]


def test_remove_function_restores_on_undo(tmp_path: Path) -> None:
    svc, pid = _new(tmp_path)
    sid = _space(svc, pid)
    fid = svc.create_function(pid, sid, "FT-6", "Dimmer")
    ga = svc.create_group_address(pid, 0, 2, "Wert")
    svc.add_function_group_address(pid, fid, ga, role="DR-4")

    svc.remove_function(pid, fid)
    assert _functions(svc, pid, sid) == []

    svc.undo(pid)  # undo remove -> function AND its group-address link come back
    fns = _functions(svc, pid, sid)
    assert len(fns) == 1
    assert fns[0].id == fid and fns[0].name == "Dimmer"
    assert [(g.group_address_id, g.role) for g in fns[0].group_addresses] == [
        (ga, "DR-4")
    ]


@pytest.mark.parametrize("with_addresses", [False, True], ids=["plain", "addresses"])
def test_new_function_goes_last(tmp_path: Path, with_addresses: bool) -> None:
    svc, pid = _new(tmp_path)
    sid = _space(svc, pid)
    for order, name in enumerate(("A", "B", "C")):
        _insert_function(svc, pid, sid, name, order)

    fid = _create(svc, pid, sid, "New", with_addresses)
    assert _order(svc, pid, sid) == [0, 1, 2, 3]
    fns = _functions(svc, pid, sid)
    assert [f.name for f in fns] == ["A", "B", "C", "New"]
    assert fns[-1].id == fid

    svc.undo(pid)
    assert [f.name for f in _functions(svc, pid, sid)] == ["A", "B", "C"]
    svc.redo(pid)
    assert _order(svc, pid, sid) == [0, 1, 2, 3]
    fns = _functions(svc, pid, sid)
    assert [f.name for f in fns] == ["A", "B", "C", "New"]
    assert fns[-1].id == fid


@pytest.mark.parametrize("with_addresses", [False, True], ids=["plain", "addresses"])
def test_new_function_in_an_empty_space_has_order_zero(
    tmp_path: Path, with_addresses: bool
) -> None:
    svc, pid = _new(tmp_path)
    sid = _space(svc, pid)

    _create(svc, pid, sid, "Only", with_addresses)
    assert _order(svc, pid, sid) == [0]
    assert [f.name for f in _functions(svc, pid, sid)] == ["Only"]


@pytest.mark.parametrize("with_addresses", [False, True], ids=["plain", "addresses"])
def test_new_function_after_move_goes_last(
    tmp_path: Path, with_addresses: bool
) -> None:
    svc, pid = _new(tmp_path)
    sid = _space(svc, pid)
    other = _space(svc, pid, "Küche")
    for order, name in enumerate(("A", "B", "C")):
        _insert_function(svc, pid, sid, name, order)
    moved = _insert_function(svc, pid, other, "Moved", 0)
    svc.move_function(pid, moved, sid)
    assert _order(svc, pid, sid) == [0, 1, 2, 3]
    assert [f.name for f in _functions(svc, pid, sid)] == ["A", "B", "C", "Moved"]

    _create(svc, pid, sid, "New", with_addresses)
    assert _order(svc, pid, sid) == [0, 1, 2, 3, 4]
    assert [f.name for f in _functions(svc, pid, sid)] == [
        "A",
        "B",
        "C",
        "Moved",
        "New",
    ]

    svc.undo(pid)
    assert [f.name for f in _functions(svc, pid, sid)] == ["A", "B", "C", "Moved"]
    svc.redo(pid)
    assert _order(svc, pid, sid) == [0, 1, 2, 3, 4]
    assert [f.name for f in _functions(svc, pid, sid)] == [
        "A",
        "B",
        "C",
        "Moved",
        "New",
    ]


def test_new_function_order_survives_knxproj_round_trip(tmp_path: Path) -> None:
    svc, pid = _new(tmp_path)
    house = svc.space_tree(pid, 0)[0].id
    sid = svc.create_space(pid, 0, "Room", "Flur", parent_id=house)
    for order, name in enumerate(("A", "B", "C")):
        _insert_function(svc, pid, sid, name, order)
    svc.create_function(pid, sid, "FT-1", "New")
    assert [f.name for f in _functions(svc, pid, sid)] == ["A", "B", "C", "New"]
    svc.close(pid)

    out = tmp_path / "out.knxproj"
    export_knxproj(tmp_path / "p.xknx", out, schema="23")
    imported = tmp_path / "imported.xknx"
    import_knxproj(out, imported)
    svc2 = ProjectService()
    pid2 = svc2.open(imported)
    try:
        room = _find_space(svc2, pid2, "Flur")
        assert room is not None
        assert [f.name for f in room.functions] == ["A", "B", "C", "New"]
        assert _order(svc2, pid2, room.id) == [0, 1, 2, 3]
    finally:
        svc2.close(pid2)


def _roles(svc: ProjectService, pid: str, space_id: int) -> list[tuple[int, str, str]]:
    """The group addresses of the only function: their ids, chosen roles and those that count."""
    (function,) = _functions(svc, pid, space_id)
    return [
        (g.group_address_id, g.role, g.effective_role) for g in function.group_addresses
    ]


def test_choosing_a_role_keeps_the_place_and_is_one_undo_step(tmp_path: Path) -> None:
    svc, pid = _new(tmp_path)
    sid = _space(svc, pid)
    fid = svc.create_function(pid, sid, "FT-1", "Light")
    state = svc.create_group_address(pid, 0, 1, "State")
    switch = svc.create_group_address(pid, 0, 2, "Switch")
    first = svc.add_function_group_address(pid, fid, state)
    svc.add_function_group_address(pid, fid, switch)
    derived = [(state, "", "SwitchOnOff"), (switch, "", "InfoOnOff")]
    assert _roles(svc, pid, sid) == derived

    svc.set_function_group_address_role(pid, first, "InfoOnOff")
    chosen = [(state, "InfoOnOff", "InfoOnOff"), (switch, "", "SwitchOnOff")]
    assert _roles(svc, pid, sid) == chosen
    svc.undo(pid)
    assert _roles(svc, pid, sid) == derived
    svc.redo(pid)
    assert _roles(svc, pid, sid) == chosen

    # The same one again is no step.
    steps = len(svc.history(pid))
    svc.set_function_group_address_role(pid, first, "InfoOnOff")
    assert len(svc.history(pid)) == steps
    # None: derived again.
    svc.set_function_group_address_role(pid, first, "")
    assert _roles(svc, pid, sid) == derived
    with pytest.raises(KeyError):
        svc.set_function_group_address_role(pid, 999, "InfoOnOff")


def test_two_group_addresses_can_have_the_same_role(tmp_path: Path) -> None:
    svc, pid = _new(tmp_path)
    sid = _space(svc, pid)
    fid = svc.create_function(pid, sid, "FT-1", "Light")
    gas = [svc.create_group_address(pid, 0, n, f"GA {n}") for n in (1, 2)]
    for ga in gas:
        link = svc.add_function_group_address(pid, fid, ga)
        svc.set_function_group_address_role(pid, link, "InfoOnOff")
    assert _roles(svc, pid, sid) == [(ga, "InfoOnOff", "InfoOnOff") for ga in gas]


def test_a_role_not_known_is_kept(tmp_path: Path) -> None:
    svc, pid = _new(tmp_path)
    sid = _space(svc, pid)
    fid = svc.create_function(pid, sid, "FT-0", "Mine")
    ga = svc.create_group_address(pid, 0, 1, "GA")
    link = svc.add_function_group_address(pid, fid, ga, "Special")
    assert _roles(svc, pid, sid) == [(ga, "Special", "Special")]
    # In a type with roles of its own another one counts, as in the export.
    svc.set_function_type(pid, fid, "FT-1")
    assert _roles(svc, pid, sid) == [(ga, "Special", "SwitchOnOff")]
    svc.set_function_group_address_role(pid, link, "InfoOnOff")
    svc.undo(pid)
    assert _roles(svc, pid, sid) == [(ga, "Special", "SwitchOnOff")]


@pytest.mark.parametrize("state_first", [True, False])
def test_the_chosen_roles_are_exported_in_both_orders(
    tmp_path: Path, state_first: bool
) -> None:
    svc, pid = _new(tmp_path)
    room = svc.create_space(pid, 0, "Building", "House")
    fid = svc.create_function(pid, room, "FT-1", "Light")
    roles = {"State": "InfoOnOff", "Switch": "SwitchOnOff"}
    for number, name in enumerate(sorted(roles, reverse=not state_first), 1):
        ga = svc.create_group_address(pid, 0, number, name)
        svc.set_group_address_datapoint_type(pid, ga, "DPST-1-1")
        link = svc.add_function_group_address(pid, fid, ga)
        svc.set_function_group_address_role(pid, link, roles[name])

    # Exported, imported, and exported and imported once more.
    project = tmp_path / "p.xknx"
    for turn in (1, 2):
        path = tmp_path / f"{turn}.knxproj"
        svc.close(pid)
        export_knxproj(project, path)
        project = tmp_path / f"{turn}.xknx"
        import_knxproj(path, project)
        pid = svc.open(project)
        (function,) = _find_space(svc, pid, "House").functions
        assert {g.name: g.role for g in function.group_addresses} == roles
    svc.close(pid)
