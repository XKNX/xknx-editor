"""What a project comparison reads besides the lists: the digests of the group keys, the
acknowledged links and the Unfiltered mark."""

from __future__ import annotations

import hashlib
from pathlib import Path

from xknxeditor.proj import ProjectService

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
