"""The descriptions of main and middle groups, imported into an open project."""

from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.events import (
    CompositeEvent,
    ImportGroupAddresses,
    deserialize_event,
)
from xknxeditor.proj.core.ga_export import (
    import_ga_export,
    read_group_address_file,
    write_ga_csv,
    write_ga_export,
)
from xknxeditor.proj.models import Event, GroupRange

_Groups = dict[tuple[int, int], tuple[str, str]]

# start, end, name, description; the middle group is below the main group.
_MAIN = (2048, 4095, "Light", "All lamps")
_MIDDLE = (2048, 2303, "Ground floor", "Kitchen and hall")


def _xml(main: str, middle: str) -> str:
    return (
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        f'<GroupRange Name="Light" RangeStart="2048" RangeEnd="4095"{main}>'
        f'<GroupRange Name="Ground floor" RangeStart="2048" RangeEnd="2303"{middle}>'
        '<GroupAddress Name="Lamp" Address="1/0/1" Description="Ceiling" />'
        "</GroupRange></GroupRange></GroupAddress-Export>"
    )


def _csv(main: str, middle: str) -> str:
    rows = [
        ("Light", "", "", "1/-/-", "", "", main, "", "Auto"),
        ("", "Ground floor", "", "1/0/-", "", "", middle, "", "Auto"),
        ("", "", "Lamp", "1/0/1", "", "", "Ceiling", "", "Auto"),
    ]
    return "".join("\t".join(f'"{cell}"' for cell in row) + "\n" for row in rows)


def _source(folder: Path, kind: str, main: str, middle: str) -> Path:
    path = folder / f"in.{kind}"
    if kind == "xml":
        texts = [f' Description="{text}"' if text else "" for text in (main, middle)]
        path.write_text(_xml(*texts), encoding="utf-8")
    else:
        path.write_text(_csv(main, middle), encoding="utf-8")
    return path


def _groups(svc: ProjectService, pid: str) -> _Groups:
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    return {
        (group.range_start, group.range_end): (group.name, group.description)
        for group in session.query(GroupRange)
    }


def _import(svc: ProjectService, pid: str, source: Path) -> ImportGroupAddresses:
    return svc.import_group_addresses(
        pid, 0, read_group_address_file(source), label="Import"
    )


@pytest.fixture(name="project")
def fixture_project(tmp_path: Path) -> tuple[ProjectService, str]:
    svc = ProjectService()
    return svc, svc.create(tmp_path / "p.xknx", "P-0001")


def _with_groups(
    svc: ProjectService, pid: str, main: str = "", middle: str = ""
) -> None:
    parent = None
    for number, name, text in ((1, _MAIN[2], main), (0, _MIDDLE[2], middle)):
        parent = svc.create_group_range(pid, 0, parent, name, number)
        assert parent is not None
        svc.set_group_description(pid, "group_range", parent, text)


@pytest.mark.parametrize("there", [False, True])
@pytest.mark.parametrize("kind", ["csv", "xml"])
def test_an_open_project_gets_the_descriptions_a_new_one_gets(
    tmp_path: Path, project: tuple[ProjectService, str], kind: str, there: bool
) -> None:
    svc, pid = project
    if there:
        _with_groups(svc, pid, "Old", "Old too")
    source = _source(tmp_path, kind, _MAIN[3], _MIDDLE[3])
    before = _groups(svc, pid)
    steps = len(svc.history(pid))

    event = _import(svc, pid, source)

    after = _groups(svc, pid)
    assert after == {g[:2]: g[2:] for g in (_MAIN, _MIDDLE)}
    new = tmp_path / "new.xknx"
    import_ga_export(source, new)
    assert _groups(svc, svc.open(new)) == after
    assert event.described == (2 if there else 0)
    assert len(svc.history(pid)) == steps + 1

    for _ in range(2):
        svc.undo(pid)
        assert _groups(svc, pid) == before
        svc.redo(pid)
        assert _groups(svc, pid) == after


@pytest.mark.parametrize("kind", ["csv", "xml"])
def test_an_empty_description_keeps_the_one_of_the_project(
    tmp_path: Path, project: tuple[ProjectService, str], kind: str
) -> None:
    svc, pid = project
    _with_groups(svc, pid, "Mine", "Old")
    event = _import(svc, pid, _source(tmp_path, kind, "", "New"))
    assert event.described == 1
    assert _groups(svc, pid) == {
        _MAIN[:2]: ("Light", "Mine"),
        _MIDDLE[:2]: ("Ground floor", "New"),
    }
    svc.undo(pid)
    assert _groups(svc, pid)[_MIDDLE[:2]] == ("Ground floor", "Old")


def test_the_same_file_again_changes_no_description(
    tmp_path: Path, project: tuple[ProjectService, str]
) -> None:
    svc, pid = project
    source = _source(tmp_path, "csv", "Main", "Middle")
    _import(svc, pid, source)
    before = _groups(svc, pid)
    assert _import(svc, pid, source).described == 0
    svc.undo(pid)
    assert _groups(svc, pid) == before


def test_a_group_twice_in_the_file_counts_once_and_is_undone(
    tmp_path: Path, project: tuple[ProjectService, str]
) -> None:
    """The later row counts, as for the names."""
    svc, pid = project
    _with_groups(svc, pid, "Old", "Old too")
    before = _groups(svc, pid)
    source = tmp_path / "in.csv"
    source.write_text(_csv("First", "") + _csv("Second", ""), encoding="utf-8")
    assert _import(svc, pid, source).described == 1
    assert _groups(svc, pid)[_MAIN[:2]] == ("Light", "Second")
    svc.undo(pid)
    assert _groups(svc, pid) == before


def test_undone_and_redone_after_opening_again(
    tmp_path: Path, project: tuple[ProjectService, str]
) -> None:
    svc, pid = project
    _with_groups(svc, pid, "Old", "")
    before = _groups(svc, pid)
    _import(svc, pid, _source(tmp_path, "xml", "Main", "Middle"))
    after = _groups(svc, pid)
    for undone in (True, False):
        svc.close(pid)
        pid = svc.open(tmp_path / "p.xknx")
        (svc.undo if undone else svc.redo)(pid)
        assert _groups(svc, pid) == (before if undone else after)


def test_the_step_is_stored_as_two_an_earlier_version_knows(
    tmp_path: Path, project: tuple[ProjectService, str]
) -> None:
    """No field and no kind of step 0.19.0 cannot read, so it can undo and redo it too."""
    svc, pid = project
    _with_groups(svc, pid)
    _import(svc, pid, _source(tmp_path, "csv", "Main", "Middle"))
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    stored = session.query(Event).order_by(Event.id.desc()).first()
    assert stored is not None
    assert (stored.type, stored.data["label"]) == ("Composite", "Import")
    assert stored.data.keys() == {"events", "label"}
    imported, texts = stored.data["events"]
    assert (imported["type"], texts["type"]) == ("ImportGroupAddresses", "SetFields")
    assert imported["data"].keys() == {
        "installation_id",
        "ranges",
        "addresses",
        "range_ids",
        "created_ranges",
        "renamed",
        "ga_ids",
        "created_gas",
        "old_values",
        "resecured",
        "cleared",
        "label",
    }
    assert type(deserialize_event(stored.type, stored.data)) is CompositeEvent


def test_a_step_of_an_earlier_version_is_undone_and_redone(
    tmp_path: Path, project: tuple[ProjectService, str]
) -> None:
    """It knows no descriptions of groups, and leaves those of the project alone."""
    svc, pid = project
    _with_groups(svc, pid, "Mine", "")
    svc._state(pid).store.append(  # pyright: ignore[reportPrivateUsage]
        ImportGroupAddresses(
            installation_id=1,
            ranges=[
                [2048, 4095, "Lamps", None, None],
                [2048, 2303, "Cellar", 2048, None],
                [2304, 2559, "Attic", 2048, None],
            ],
            addresses=[{"address": 2049, "name": "Lamp"}],
        )
    )
    after = {
        _MAIN[:2]: ("Lamps", "Mine"),
        _MIDDLE[:2]: ("Cellar", ""),
        (2304, 2559): ("Attic", ""),
    }
    assert _groups(svc, pid) == after
    svc.close(pid)
    pid = svc.open(tmp_path / "p.xknx")
    svc.undo(pid)
    assert _groups(svc, pid) == {
        _MAIN[:2]: ("Light", "Mine"),
        _MIDDLE[:2]: ("Ground floor", ""),
    }
    svc.redo(pid)
    assert _groups(svc, pid) == after


@pytest.mark.parametrize("kind", ["csv", "xml"])
@pytest.mark.parametrize("style", list(GroupAddressStyle))
def test_an_export_brings_the_descriptions_into_another_project(
    tmp_path: Path, style: GroupAddressStyle, kind: str
) -> None:
    if (style, kind) == (GroupAddressStyle.FREE, "csv"):
        pytest.skip("the CSV of ETS has no groups in the Free style")
    svc = ProjectService()
    one = svc.create(tmp_path / "one.xknx", "P-0001", group_address_style=style)
    svc.create_group_address(one, 0, 2049, "Lamp")
    session = svc._state(one).session  # pyright: ignore[reportPrivateUsage]
    for (group_id,) in session.query(GroupRange.id).all():
        svc.set_group_description(one, "group_range", group_id, f"Text {group_id}")
    groups = _groups(svc, one)
    svc.close(one)
    exported = tmp_path / f"out.{kind}"
    if kind == "xml":
        write_ga_export(tmp_path / "one.xknx", exported)
    else:
        write_ga_csv(tmp_path / "one.xknx", exported)

    other = svc.create(tmp_path / "other.xknx", "P-0002", group_address_style=style)
    _import(svc, other, exported)
    assert _groups(svc, other) == groups
