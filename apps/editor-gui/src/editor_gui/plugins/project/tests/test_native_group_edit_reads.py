"""Keeping the group addresses inside a SMARTtouch or a SmartSensor up to date reads only the
number and the name of each group address, and changes the data in the device as before. Shift
Addresses changes it as renumbering one address after the other does."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from packages.vendor.tests.rcp_edit_support import editing_database
from xknxeditor.app.plugin_providers import busch_jaeger_rcp, gira_lkext
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests import gira_smartsensor_support as gira
from xknxeditor.app.plugins.project.tests.rcp_create_support import fresh_project
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.lkext.blob import read_blob
from xknxeditor.vendor.rcp.compile_model import ProjectView
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.edit import Editor
from xknxeditor.vendor.rcp.project import Project

type _Setup = Callable[[Path, pytest.MonkeyPatch], tuple[ProjectService, int, str]]


def _smarttouch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[ProjectService, int, str]:
    database = editing_database()
    panel = create_project(database, 7)
    links = [
        {"address": 2305, "name": "Light", "sending": True},
        {"address": 2306, "name": "Status"},
        {"address": 2305, "name": "Local", "internal": True},
    ]
    Editor(panel, database).apply(
        [
            {"channel": "Device+Channel", **edit}
            for edit in (
                {"action": "application", "application": "Switch"},
                {"action": "parameter", "parameter": "Mode", "value": "1"},
                {"action": "links", "object": "Switch+Output", "links": links},
            )
        ]
    )
    project, node = fresh_project(tmp_path, monkeypatch, database=database)
    name = busch_jaeger_rcp.STORED_BLOB_NAME
    project.persist_device_blob(gira.current(project, node), name, panel.stream())
    return project, node, name


def _smartsensor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, first_id: int | None = 0x10001
) -> tuple[ProjectService, int, str]:
    app = parse_application_xml(gira.application_xml(), "M-0008")[0]
    project, node = gira.sensor(tmp_path, monkeypatch, app)
    project.setup_plugin(gira.current(project, node))
    name = gira_lkext.BLOB_NAME
    stored = project.device_binary_data(gira.current(project, node), name)
    assert stored is not None
    model = gira.model(project, node)
    model.group_ids[2306] = 0x10002
    if first_id is not None:
        model.group_ids[2305] = first_id
    model.set_links(model.objects()[0].number, [2305, 2306])
    data = gira_lkext._save(read_blob(stored), model)
    project.persist_device_blob(gira.current(project, node), name, data)
    return project, node, name


def _held(project: ProjectService, node: int, name: str) -> list[int]:
    """The group addresses the data in the device holds."""
    if name == gira_lkext.BLOB_NAME:
        objects = gira.model(project, node).objects()
        return sorted(address for obj in objects for address, _ in obj.links)
    view = ProjectView(Project(_blob(project, node, name)))
    return sorted(
        view.number(action, "groupAddress")
        for action in view.actions()
        if not view.member(action, "internalAddress")
    )


def _actions(project: ProjectService, node: int, name: str) -> list[object]:
    """What the data of a SMARTtouch tells of its group addresses. The data itself also holds
    objects no longer used, one set per edit."""
    view = ProjectView(Project(_blob(project, node, name)))
    return [
        (
            view.member(action, "itemID"),
            view.number(action, "groupAddress"),
            view.text(action, "name"),
            view.member(action, "internalAddress"),
            view.member(action, "externalGroupAddressID"),
            [view.member(a, "itemID") for a in view.collection(action, "associations")],
        )
        for action in view.actions()
    ]


def _blob(project: ProjectService, node: int, name: str) -> bytes:
    data = project.device_binary_data(gira.current(project, node), name)
    assert data is not None
    return data


@pytest.fixture(params=[_smarttouch, _smartsensor], ids=["SMARTtouch", "SmartSensor"])
def panel(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[ProjectService, int, str]]:
    """A device that holds 1/1/1 and 1/1/2 in its own data only: no group object is linked to
    them in the project, which also has 1/1/3 and 2/0/1."""
    setup: _Setup = request.param
    project, node, name = setup(tmp_path, monkeypatch)
    for address in ("1/1/1", "1/1/2", "1/1/3", "2/0/1"):
        assert project.create_group_address(address, f"GA {address}") is not None
    assert not any(
        project.get_links_for_com_object(co.db_id)
        for co in gira.current(project, node).com_objects
        if co.db_id is not None
    )
    yield project, node, name
    project.close()


@contextmanager
def _statements(project: ProjectService) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(*args: object) -> None:
        seen.append(" ".join(str(args[2]).split()))

    pid = project._pid
    assert pid is not None
    engine = project._svc._state(pid).engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _whole_tables(statements: list[str]) -> list[str]:
    """The reads of every row of the group addresses, their groups or their links."""
    tables = ("group_addresses", "group_ranges", "com_object_links")
    return [
        s
        for s in statements
        if s.startswith("SELECT")
        and " WHERE " not in s
        and any(f"FROM {table}" in s for table in tables)
    ]


def _id(project: ProjectService, address: str) -> int:
    (ga_id,) = project.group_address_ids(address)
    return ga_id


def _main(project: ProjectService, address: str) -> int:
    tree = project.get_group_range_tree()
    return next(node.id for node in tree if node.address == address)


def _several(project: ProjectService) -> None:
    """Also swaps numbers: 1/1/2 gets the one 1/1/1 had."""
    first, second = _id(project, "1/1/1"), _id(project, "1/1/2")
    with project._native_group_edit():
        pid = project._pid
        assert pid is not None
        project._svc.set_group_address_address(pid, first, 2313)
        project._svc.set_group_address_address(pid, second, 2305)
        project._svc.rename_group_address(pid, second, "Swapped")
    project._bump()


# The edit, and the group addresses the device holds afterwards.
_EDITS: dict[str, tuple[Callable[[ProjectService], object], list[int]]] = {
    "rename": (
        lambda p: p.rename_group_address(_id(p, "1/1/1"), "Lamp"),
        [2305, 2306],
    ),
    "renumber": (
        lambda p: p.set_group_address_address(_id(p, "1/1/1"), "1/1/9"),
        [2306, 2313],
    ),
    "move": (
        lambda p: p.move_group_address(
            _id(p, "1/1/2"),
            next(n for n in p.get_group_range_tree() if n.address == "2")
            .children[0]
            .id,
        ),
        [2305, 4098],
    ),
    "delete": (lambda p: p.remove_group_address(_id(p, "1/1/1")), [2306]),
    "renumber the group": (
        lambda p: p.set_element_address("group_range", _main(p, "1"), "5"),
        [10497, 10498],
    ),
    "delete the group": (lambda p: p.remove_group_range(_main(p, "1")), []),
    "several": (_several, [2305, 2313]),
}


@pytest.mark.parametrize(("edit", "held"), _EDITS.values(), ids=_EDITS)
def test_the_device_gets_the_same_data_as_from_the_whole_list(
    panel: tuple[ProjectService, int, str],
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[ProjectService], object],
    held: list[int],
) -> None:
    project, node, name = panel
    original, steps = _blob(project, node, name), len(project.history())
    assert _held(project, node, name) == [2305, 2306]

    edit(project)
    changed = _blob(project, node, name)
    assert _held(project, node, name) == held
    assert len(project.history()) == steps + 1
    assert project.undo()
    assert _blob(project, node, name) == original

    # What was read before: every group address with all that is calculated for it.
    service, asked = project._svc, list[str]()

    def whole_list(project_id: str) -> dict[int, tuple[int, str]]:
        asked.append(project_id)
        return {
            ga.id: (ga.address, ga.name) for ga in service.group_addresses(project_id)
        }

    monkeypatch.setattr(service, "group_address_labels", whole_list)
    edit(project)
    assert len(asked) == 2
    assert _blob(project, node, name) == changed
    # A SmartSensor holds no names.
    renamed_only = held == [2305, 2306] and name == gira_lkext.BLOB_NAME
    assert (changed == original) == renamed_only


def test_a_rename_reads_only_numbers_and_names(
    panel: tuple[ProjectService, int, str],
) -> None:
    project, _node, _name = panel
    ga = _id(project, "1/1/1")
    _ = project.devices
    with _statements(project) as statements:
        project.rename_group_address(ga, "Lamp")
    reads = _whole_tables(statements)
    # Before and after the edit.
    assert len(reads) == 2, reads
    for column in ("comment", "security_mode", "central"):
        assert not any(f"group_addresses.{column}" in read for read in reads)


def test_a_project_without_such_a_device_reads_no_list(
    panel: tuple[ProjectService, int, str],
) -> None:
    project, node, _name = panel
    project.remove_device(node)
    ga = _id(project, "1/1/1")
    _ = project.devices
    with _statements(project) as statements:
        project.rename_group_address(ga, "Lamp")
    assert _whole_tables(statements) == []


def _shift(project: ProjectService, ids: list[int], offset: int) -> object:
    log = SimpleNamespace(info=lambda *_a, **_k: None)
    edits = BulkEdits(SimpleNamespace(project=project, log=log))  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    return edits.tools_shift_group_addresses(ids, offset)


@pytest.mark.parametrize("offset", [1, -1])
def test_a_shift_gives_the_same_data_as_one_address_after_the_other(
    panel: tuple[ProjectService, int, str], offset: int
) -> None:
    """Each address takes the number another one held before."""
    project, node, name = panel
    content = _blob if name == gira_lkext.BLOB_NAME else _actions
    original, steps = _blob(project, node, name), len(project.history())
    ids = [_id(project, address) for address in ("1/1/1", "1/1/2", "1/1/3")]
    if name == gira_lkext.BLOB_NAME:
        held = gira.model(project, node).group_ids
        assert held == {2305: 0x10001, 2306: 0x10002}

    for ga_id, number in sorted(zip(ids, (1, 2, 3), strict=True), reverse=offset > 0):
        assert project.set_group_address_address(ga_id, f"1/1/{number + offset}")
    changed = content(project, node, name)
    assert _held(project, node, name) == [2305 + offset, 2306 + offset]
    if name == gira_lkext.BLOB_NAME:
        held = gira.model(project, node).group_ids
        assert held == {2305 + offset: 0x10001, 2306 + offset: 0x10002}
    for _ in ids:
        assert project.undo()
    assert _blob(project, node, name) == original

    assert _shift(project, ids, offset) == (3, [])
    assert content(project, node, name) == changed
    assert len(project.history()) == steps + 1
    assert project.undo()
    assert _blob(project, node, name) == original


def test_an_address_without_an_id_gets_none_from_a_shift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node, _name = _smartsensor(tmp_path, monkeypatch, first_id=None)
    ids = [project.create_group_address(a, a) for a in ("1/1/1", "1/1/2")]
    assert _shift(project, [i for i in ids if i is not None], 1) == (2, [])
    assert gira.model(project, node).group_ids == {2307: 0x10002}
    project.close()


def test_a_shift_the_device_cannot_take_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node, name = _smarttouch(tmp_path, monkeypatch)
    addresses = ["1/1/1", "1/1/2", "1/1/3"]
    for address in addresses:
        project.create_group_address(address, f"GA {address}")
    ids = [_id(project, address) for address in addresses]
    original, history = _blob(project, node, name), project.history()
    # The data of a SMARTtouch holds no address from 31/0/0 on. 1/1/3 comes first, but is not
    # in the data.
    assert _shift(project, ids, 30 * 2048) == (
        0,
        ["31/1/2: failed"],
    )
    assert _blob(project, node, name) == original
    assert project.history() == history
    assert [g.address for g in project.group_addresses] == addresses
    project.close()
