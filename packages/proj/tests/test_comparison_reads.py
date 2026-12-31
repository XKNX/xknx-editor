"""What a project comparison reads besides the lists: the digests of the group keys, the
acknowledged links and the Unfiltered mark."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.project_secrets import ProjectCipher
from xknxeditor.proj.models import GroupAddress

_PASSWORD = "Projekt-Passwort-9"


def _project(path: Path) -> tuple[ProjectService, str, list[int]]:
    svc = ProjectService()
    pid = svc.create(path, "P-CMP")
    svc.set_project_password(pid, _PASSWORD)
    return (
        svc,
        pid,
        [svc.create_group_address(pid, 0, 0x0801 + i, f"GA {i}") for i in range(3)],
    )


def test_group_key_digests(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    svc, pid, (first, second, third) = _project(path)
    assert svc.group_key_digests(pid) == {}
    svc.set_group_address_security(pid, first, "On")
    svc.set_group_address_security(pid, second, "On")
    keys = svc.group_keys(pid)
    digests = svc.group_key_digests(pid)
    assert digests == {
        first: hashlib.sha256(keys[0x0801]).hexdigest(),
        second: hashlib.sha256(keys[0x0802]).hexdigest(),
    }
    # The key stays stored, also while it is not in use.
    svc.set_group_address_security(pid, second, "Off")
    assert svc.group_key_digests(pid) == digests
    svc.close(pid)

    # The keys are stored encrypted; reading their digests leaves the file as it is.
    before = path.read_bytes()
    pid = svc.open(path, _PASSWORD)
    assert svc.group_key_digests(pid) == digests
    svc.close(pid)
    assert path.read_bytes() == before
    assert third not in digests


def test_stored_group_keys(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    svc, pid, (first, second, _) = _project(path)
    svc.set_group_address_security(pid, first, "On")
    svc.set_group_address_security(pid, second, "On")
    keys = svc.group_keys(pid)
    # One in use without a key, one whose key is not in use.
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    session.get_one(GroupAddress, first).security_key = None
    session.commit()
    svc.set_group_address_security(pid, second, "Off")
    svc.close(pid)
    before = path.read_bytes()
    pid = svc.open(path, _PASSWORD)
    assert svc.stored_group_keys(pid) == {0x0802: keys[0x0802]}
    svc.close(pid)
    # Only group_keys makes the missing one.
    assert path.read_bytes() == before
    pid = svc.open(path, _PASSWORD)
    assert set(svc.group_keys(pid)) == {0x0801, 0x0802}
    svc.close(pid)


@pytest.mark.parametrize("damage", ["truncated", "foreign", "bytes"])
def test_a_damaged_group_key_is_left_out_only_on_request(
    tmp_path: Path, damage: str
) -> None:
    svc, pid, (first, second, _) = _project(tmp_path / "p.xknx")
    svc.set_group_address_security(pid, first, "On")
    svc.set_group_address_security(pid, second, "On")
    keys = svc.group_keys(pid)
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    stored = session.get_one(GroupAddress, first).security_key
    assert stored is not None
    damaged = {
        "truncated": stored[:12],
        "foreign": ProjectCipher(bytes(32)).seal("AAAA"),
        "bytes": stored.encode(),
    }[damage]
    session.execute(
        text("UPDATE group_addresses SET security_key = :key WHERE id = :id"),
        {"key": damaged, "id": first},
    )
    session.commit()
    assert svc.stored_group_keys(pid, skip_damaged=True) == {0x0802: keys[0x0802]}
    # What a connection sends and receives with does not go on without it.
    with pytest.raises((ValueError, TypeError)):
        svc.stored_group_keys(pid)
    with pytest.raises((ValueError, TypeError)):
        svc.group_keys(pid)
    svc.close(pid)


def test_backbone_key_digest(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    svc, pid, _ = _project(path)
    assert svc.backbone_key_digest(pid) == ""
    svc.ensure_backbone_key(pid)
    key = svc.ip_backbone_key(pid)
    assert key is not None
    digest = svc.backbone_key_digest(pid)
    assert digest == hashlib.sha256(key).hexdigest()
    svc.close(pid)

    before = path.read_bytes()
    pid = svc.open(path, _PASSWORD)
    assert svc.backbone_key_digest(pid) == digest
    svc.close(pid)
    assert path.read_bytes() == before


def test_acknowledged_links(tmp_path: Path) -> None:
    svc, pid, (first, second, _) = _project(tmp_path / "p.xknx")
    segment = svc.topology(pid, 0).areas[0].lines[0].segments[0].id
    svc.add_device(
        pid, segment, "M-1_H-1_P-1", address=5, com_objects=[("M-1_A-1_O-1_R-1", None)]
    )
    (row,) = svc.devices(pid)
    (com_object,) = row.com_objects
    svc.link_com_object(pid, com_object.id, first, sending=True)
    svc.link_com_object(pid, com_object.id, second)
    assert svc.acknowledged_links(pid) == set()
    svc.set_com_object_acknowledgement(pid, com_object.id, second, True)
    assert svc.acknowledged_links(pid) == {(com_object.id, second)}


def test_an_address_tells_whether_it_is_unfiltered(tmp_path: Path) -> None:
    svc, pid, (first, *_) = _project(tmp_path / "p.xknx")
    assert not any(ga.unfiltered for ga in svc.group_addresses(pid))
    svc.set_fields(pid, [["group_address", first, {"unfiltered": True}]])
    assert [ga.id for ga in svc.group_addresses(pid) if ga.unfiltered] == [first]
    assert svc.group_address(pid, first).unfiltered


def test_flags_that_were_set(tmp_path: Path) -> None:
    svc, pid, _ = _project(tmp_path / "p.xknx")
    segment = svc.topology(pid, 0).areas[0].lines[0].segments[0].id
    svc.add_device(
        pid,
        segment,
        "M-1_H-1_P-1",
        address=5,
        com_objects=[("M-1_A-1_O-1_R-1", None), ("M-1_A-1_O-2_R-2", None)],
    )
    (row,) = svc.devices(pid)
    one, two = (co.id for co in row.com_objects)
    assert svc.com_object_flags_set(pid) == {}
    svc.set_com_object_flag(pid, one, "read_flag", True)
    svc.set_com_object_flag(pid, one, "write_flag", False)
    svc.set_com_object_flag(pid, two, "read_flag", True)
    assert svc.com_object_flags_set(pid) == {
        one: {"read_flag", "write_flag"},
        two: {"read_flag"},
    }
    # An undone step does not count, nor a flag left to the application again.
    svc.undo(pid)
    svc.set_com_object_flag(pid, one, "read_flag", None)
    assert svc.com_object_flags_set(pid) == {one: {"write_flag"}}


def test_group_address_source_ids(tmp_path: Path) -> None:
    svc, pid, (first, _, _) = _project(tmp_path / "p.xknx")
    assert svc.group_address_source_ids(pid) == {}
    svc.set_fields(pid, [["group_address", first, {"source_id": "GA-7"}]])
    assert svc.group_address_source_ids(pid) == {first: "GA-7"}


def test_the_contents_of_an_installation_take_no_further_reads(tmp_path: Path) -> None:
    """However many building parts, functions and trades there are."""
    path = tmp_path / "p.xknx"
    svc, pid, (first, second, _) = _project(path)
    area = svc.create_area(pid, 0, 2, "Garden")
    svc.create_line(pid, area, 1, "Shed")
    house = svc.create_space(pid, 0, "Building", "House")
    for number in range(3):
        room = svc.create_space(pid, 0, "Room", f"Room {number}", house)
        lamp = svc.create_function(pid, room, "FT-1", "Lamp")
        for address in (first, second):
            svc.add_function_group_address(pid, lamp, address)
        svc.create_trade(pid, 0, f"Trade {number}")
    svc.close(pid)

    pid = svc.open(path, _PASSWORD)
    (installation,) = svc.installations(pid, with_contents=True)
    statements: list[str] = []

    def count(*args: object) -> None:
        statements.append(str(args[2]))

    event.listen(Engine, "before_cursor_execute", count)
    try:
        assert all(line.segments for a in installation.areas for line in a.lines)
        rooms = [s for s in installation.spaces if s.parent_id == house]
        links = [len(f.group_addresses) for r in rooms for f in r.functions]
        assert links == [2, 2, 2]
        assert [t.devices for t in installation.trades] == [[], [], []]
        assert [r.name for r in installation.group_ranges]
    finally:
        event.remove(Engine, "before_cursor_execute", count)
    assert statements == []
    svc.close(pid)
