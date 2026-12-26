"""The links of a device's group objects are read together, not object by object (#1136), and are
the ones the project holds after every edit; so are the group addresses they are shown with."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import event

from editor_gui.device import Device
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.service_mixins.group_links import Assignment
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj.models import ComObjectLink

APP = "M-00FA_A-0036-01-0000"
MODE = f"{APP}_P-1_R-1"

# The group addresses the objects are linked to; the last one only by edits.
ADDRESSES = ("1/1/1", "1/1/2", "1/1/3", "1/1/4")


def _application(objects: int) -> bytes:
    """An application with ``objects`` group objects; the last one is there while Mode is 0."""
    numbers = range(1, objects + 1)
    com_objects = "".join(
        f'<ComObject Id="{APP}_O-{n}" Name="O{n}" Text="O{n}" Number="{n}"'
        ' FunctionText="Switch" ObjectSize="1 Bit" ReadFlag="Disabled"'
        ' WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled"'
        ' UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />'
        for n in numbers
    )
    refs = "".join(
        f'<ComObjectRef Id="{APP}_O-{n}_R-{n}" RefId="{APP}_O-{n}" />' for n in numbers
    )
    *shown, last = (f'<ComObjectRefRef RefId="{APP}_O-{n}_R-{n}" />' for n in numbers)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{APP}" ApplicationNumber="54" ApplicationVersion="1"
  ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Many objects"
  LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
  DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<ParameterTypes><ParameterType Id="{APP}_PT-N" Name="N">
<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="9" />
</ParameterType></ParameterTypes>
<Parameters><Parameter Id="{APP}_P-1" Name="Mode" ParameterType="{APP}_PT-N"
  Text="Mode" Value="0" /></Parameters>
<ParameterRefs><ParameterRef Id="{MODE}" RefId="{APP}_P-1" /></ParameterRefs>
<ComObjectTable>{com_objects}</ComObjectTable>
<ComObjectRefs>{refs}</ComObjectRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="Main">
<ParameterRefRef RefId="{MODE}" />{"".join(shown)}
<choose ParamRefId="{MODE}"><when test="0">{last}</when></choose>
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>""".encode()


@pytest.fixture
def new_project(tmp_path: Path) -> Iterator[Callable[..., ProjectService]]:
    opened: list[ProjectService] = []

    def new(objects: int, devices: int = 1) -> ProjectService:
        """A project whose devices have ``objects`` group objects each. Of three in a row, the
        first has two links, the second one and the third none."""
        folder = tmp_path / str(len(opened))
        folder.mkdir()
        project = ProjectService(CatalogService(folder / "c.xknxcatalog"))
        opened.append(project)
        project.set_logger(Logger(LogService(), "project"))
        project.new(folder / "p.xknx")
        app = parse_application_xml(_application(objects), "M-00FA")[0]
        for n in range(devices):
            assert project.add_device("P-1", "HP-1", f"Device {n}", app) is not None
        for address in ADDRESSES:
            assert project.create_group_address(address, f"GA {address}") is not None
        first, second, third, _ = (_address(project, a) for a in ADDRESSES)
        assert project.pid is not None
        session = project._svc._state(project.pid).session
        for position, com_object in enumerate(_object_ids(project)):
            links = [[(second, False), (first, True)], [(third, True)], []]
            for address, sending in links[position % 3]:
                session.add(
                    ComObjectLink(
                        com_object_id=com_object,
                        group_address_id=address,
                        is_sending=sending,
                    )
                )
        session.commit()
        project._bump()
        return project

    yield new
    for project in opened:
        project.close()


def _address(project: ProjectService, address: str) -> int:
    (ga_id,) = project.group_address_ids(address)
    return ga_id


def _device(project: ProjectService) -> Device:
    return min(project.devices, key=lambda device: device.node_id)


def _object_ids(project: ProjectService) -> list[int]:
    return [
        co.db_id
        for device in sorted(project.devices, key=lambda device: device.node_id)
        for co in device.com_objects
        if co.db_id is not None
    ]


@contextmanager
def _statements(project: ProjectService) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(*args: object) -> None:
        seen.append(" ".join(str(args[2]).split()))

    assert project.pid is not None
    engine = project._svc._state(project.pid).engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _stored(project: ProjectService, com_object: int) -> list[Assignment]:
    """The links of the object as a read of its own gives them."""
    assert project.pid is not None
    return [
        Assignment(link.id, link.com_object_id, link.group_address_id, link.is_sending)
        for link in project._svc.com_object_links(project.pid, com_object)
    ]


def _check(project: ProjectService) -> list[list[Assignment]]:
    """Every object has the links stored, whichever is asked first."""
    ids = _object_ids(project)
    expected = [_stored(project, i) for i in ids]
    for order in (ids, ids[::-1]):
        project._revision_cache.clear()
        shown = {i: project.get_links_for_com_object(i) for i in order}
        assert [shown[i] for i in ids] == expected
    return expected


def test_the_statements_do_not_grow_with_the_group_objects(
    new_project: Callable[..., ProjectService],
) -> None:
    counts: list[int] = []
    for objects in (10, 1000):
        project = new_project(objects)
        ids = _object_ids(project)
        assert len(ids) == objects
        with _statements(project) as statements:
            links = [project.get_links_for_com_object(i) for i in ids]
        assert [len(shown) for shown in links[:4]] == [2, 1, 0, 2]
        counts.append(len(statements))
    few, many = counts
    assert many == few > 0


def test_comparing_a_device_with_a_read_out_reads_its_links_together(
    new_project: Callable[..., ProjectService],
) -> None:
    counts: list[int] = []
    for objects in (10, 1000):
        project = new_project(objects)
        device = _device(project)
        with _statements(project) as statements:
            expected = project.expected_group_addresses(device)
        assert len(expected) == len([n for n in range(objects) if n % 3 != 2])
        counts.append(sum("com_object_links" in s for s in statements))
    few, many = counts
    assert many == few > 0


def test_an_edit_reads_the_links_of_its_object_only(
    new_project: Callable[..., ProjectService],
) -> None:
    project = new_project(30, devices=3)
    first, *_, last = _object_ids(project)
    for com_object in (first, last):
        project._bump(structural=False)
        rows = _rows_read(project, lambda i=com_object: _links(project, i))
        assert rows == (len(_stored(project, com_object)) or 1)


def test_one_object_of_each_device_reads_no_other_objects(
    new_project: Callable[..., ProjectService],
) -> None:
    project = new_project(30, devices=3)
    ids = _object_ids(project)
    firsts = ids[::30]
    assert _rows_read(project, lambda: [_links(project, i) for i in firsts]) == 3 * 2
    # The next one asked for of the second device reads the links of that device: ten objects
    # with two, ten with one and ten without any, which have a row too.
    assert _rows_read(project, lambda: _links(project, ids[31])) == 40
    assert _rows_read(project, lambda: [_links(project, i) for i in ids[30:60]]) == 0
    assert _rows_read(project, lambda: _links(project, ids[1])) == 40


def _links(project: ProjectService, com_object: int) -> list[Assignment]:
    return project.get_links_for_com_object(com_object)


def _rows_read(project: ProjectService, read: Callable[[], object]) -> int:
    """How many rows the core gives for the links ``read`` asks for."""
    rows = 0
    svc = project._svc
    real = svc.com_object_links_with_device

    def counted(*args: object) -> object:
        nonlocal rows
        device, links = real(*args)  # pyright: ignore[reportArgumentType]
        rows += sum(len(of_object) or 1 for of_object in links.values())
        return device, links

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(svc, "com_object_links_with_device", counted)
        read()
    return rows


def _link(project: ProjectService) -> None:
    unlinked = _object_ids(project)[2]
    assert project.link_com_object_to_ga(unlinked, _address(project, "1/1/4"))


def _unlink(project: ProjectService) -> None:
    receiving = _stored(project, _object_ids(project)[0])[0]
    project.unlink_com_object_from_ga(receiving.id)


def _unlink_sending(project: ProjectService) -> None:
    sending = _stored(project, _object_ids(project)[0])[1]
    assert sending.is_sending
    project.unlink_com_object_from_ga(sending.id)


def _send(project: ProjectService) -> None:
    com_object = _object_ids(project)[0]
    assert project.set_com_object_sending(com_object, _address(project, "1/1/2"))


def _replace(project: ProjectService) -> None:
    links = [(_address(project, a), a == "1/1/4") for a in ("1/1/3", "1/1/4")]
    assert project.replace_com_object_links(_object_ids(project)[1], links)


def _delete_address(project: ProjectService) -> None:
    project.remove_group_address(_address(project, "1/1/1"))


def _hide_object(project: ProjectService) -> None:
    project.set_param(_device(project), MODE, "1")


def _delete_device(project: ProjectService) -> None:
    project.remove_device(_device(project).node_id)


def _several(project: ProjectService) -> None:
    with project.one_undo_step("several", structural=False):
        for edit in (_link, _send, _replace):
            _look(project)
            edit(project)


_EDITS: dict[str, Callable[[ProjectService], None]] = {
    "link": _link,
    "unlink": _unlink,
    "unlink the sending one": _unlink_sending,
    "send on another": _send,
    "replace": _replace,
    "delete a group address": _delete_address,
    "hide a group object": _hide_object,
    "delete a device": _delete_device,
    "several in one step": _several,
}


def _look(project: ProjectService) -> None:
    """Show all objects, as the window does between two edits."""
    for com_object in _object_ids(project):
        project.get_links_for_com_object(com_object)


def _shown(project: ProjectService) -> list[list[Assignment]]:
    """What a view shows after an edit, with nothing forgotten for it; the same as stored."""
    ids = _object_ids(project)
    shown = [project.get_links_for_com_object(i) for i in ids]
    assert shown == [_stored(project, i) for i in ids]
    return shown


@pytest.mark.parametrize("name", _EDITS)
def test_the_links_shown_are_those_stored_with_undo_and_redo(
    new_project: Callable[..., ProjectService], name: str
) -> None:
    project = new_project(12, devices=2)
    before = _check(project)
    assert _shown(project) == before

    _EDITS[name](project)
    after = _shown(project)
    assert after != before

    assert project.undo()
    assert _shown(project) == before
    assert project.redo()
    assert _shown(project) == after
    assert _check(project) == after


def test_steps_made_before_the_revision_moves_are_seen(
    new_project: Callable[..., ProjectService],
) -> None:
    project = new_project(12)
    ids = _object_ids(project)
    # The second one reads the links of the whole device.
    for com_object in ids[:2]:
        project.get_links_for_com_object(com_object)
    assert project.pid is not None
    revision = project.revision
    address = _address(project, "1/1/4")
    project._svc.link_com_object(project.pid, ids[5], address)
    assert project.revision == revision
    (link,) = project.get_links_for_com_object(ids[5])
    assert link.group_address_id == address


def test_while_an_import_runs_nothing_is_read_or_kept(
    new_project: Callable[..., ProjectService],
) -> None:
    project = new_project(12)
    ids = _object_ids(project)
    shown: list[list[Assignment]] = []

    def look() -> None:
        shown.extend(project.get_links_for_com_object(i) for i in ids)

    with project._io_lock, _statements(project) as statements:
        window = Thread(target=look)
        window.start()
        window.join()
        assert statements == []
        # The thread that imports reads the links.
        assert _shown(project)[0]
    assert shown == [[]] * len(ids)
    look()
    assert shown[len(ids) :] == [_stored(project, i) for i in ids]


def test_another_project_does_not_show_the_links_of_the_one_before(
    new_project: Callable[..., ProjectService], tmp_path: Path
) -> None:
    project = new_project(12)
    ids = _object_ids(project)
    assert _shown(project)[0]
    project.new(tmp_path / "empty.xknx")
    assert [project.get_links_for_com_object(i) for i in ids] == [[]] * len(ids)
    project.close()
    assert project.get_links_for_com_object(ids[0]) == []


def _own_addresses(project: ProjectService, per_object: int = 1) -> None:
    """Link every group object to ``per_object`` more group addresses of its own."""
    ids = _object_ids(project)
    with project.one_undo_step("own addresses", structural=False):
        for n in range(len(ids) * per_object):
            address = project.create_group_address_value(0x1000 + n, f"Own {n}")
            assert address is not None
            assert project.link_com_object_to_ga(ids[n % len(ids)], address)


def _texts(
    project: ProjectService, com_objects: list[int] | None = None
) -> list[list[tuple[int, int, str, bool]]]:
    """What the Group Objects table shows of the links of the objects (default: all)."""
    plugin: Any = SimpleNamespace(_api=SimpleNamespace(project=project))
    return [
        ProjectPlugin._links_for_com_object(plugin, com_object)
        for com_object in com_objects or _object_ids(project)
    ]


def _stored_texts(project: ProjectService) -> list[list[tuple[int, int, str, bool]]]:
    """The same from a read of its own for each link and each group address."""
    assert project.pid is not None
    texts: list[list[tuple[int, int, str, bool]]] = []
    for com_object in _object_ids(project):
        shown: list[tuple[int, int, str, bool]] = []
        for link in _stored(project, com_object):
            ga = project._svc.group_address(project.pid, link.group_address_id)
            text = f"{ga.text}  {ga.name}" if ga.name else ga.text
            shown.append((link.id, ga.id, text, link.is_sending))
        texts.append(shown)
    return texts


def test_the_statements_do_not_grow_with_the_linked_addresses(
    new_project: Callable[..., ProjectService],
) -> None:
    counts: list[int] = []
    for objects in (10, 60):
        project = new_project(objects)
        _own_addresses(project)
        # As after any edit: nothing read before counts any more.
        project._bump(structural=False)
        with _statements(project) as statements:
            texts = _texts(project)
        assert len({text for shown in texts for _l, _g, text, _s in shown}) > objects
        counts.append(len(statements))
    few, many = counts
    assert many == few > 0


def test_the_linked_addresses_of_several_devices_are_read_once_each(
    new_project: Callable[..., ProjectService],
) -> None:
    project = new_project(12, devices=3)
    _own_addresses(project)
    project._bump(structural=False)
    with _statements(project) as statements:
        first = _texts(project)
    assert sum("group_addresses" in s for s in statements) == 3
    # Devices open side by side do not take what was read from each other.
    with _statements(project) as statements:
        assert _texts(project) == first
    assert statements == []


def _rename_address(project: ProjectService) -> None:
    project.rename_group_address(_address(project, "1/1/1"), "Renamed")


def _clear_name(project: ProjectService) -> None:
    project.rename_group_address(_address(project, "1/1/1"), "")


def _renumber(project: ProjectService) -> None:
    assert project.set_group_address_address(_address(project, "1/1/1"), "1/1/9")


def _link_new_address(project: ProjectService) -> None:
    with project.one_undo_step("new", structural=False):
        address = project.create_group_address("2/1/1", "New")
        assert address is not None
        assert project.link_com_object_to_ga(_object_ids(project)[2], address)


_ADDRESS_EDITS: dict[str, Callable[[ProjectService], None]] = {
    "rename": _rename_address,
    "clear the name": _clear_name,
    "renumber": _renumber,
    "link a new one": _link_new_address,
}


@pytest.mark.parametrize("name", (_EDITS | _ADDRESS_EDITS))
def test_the_addresses_shown_are_those_stored_with_undo_and_redo(
    new_project: Callable[..., ProjectService], name: str
) -> None:
    project = new_project(12, devices=2)
    before = _texts(project)
    assert before == _stored_texts(project)
    assert before[0][1][2] == "1/1/1  GA 1/1/1"

    (_EDITS | _ADDRESS_EDITS)[name](project)
    after = _texts(project)
    assert after == _stored_texts(project) != before

    assert project.undo()
    assert _texts(project) == _stored_texts(project) == before
    assert project.redo()
    assert _texts(project) == _stored_texts(project) == after


def test_an_address_renamed_before_the_revision_moves_is_shown_as_it_is(
    new_project: Callable[..., ProjectService],
) -> None:
    project = new_project(12)
    first, second, *_ = _object_ids(project)
    _texts(project, [first])
    assert project.pid is not None
    revision = project.revision
    project._svc.rename_group_address(project.pid, _address(project, "1/1/3"), "Later")
    assert project.revision == revision
    ((shown,),) = _texts(project, [second])
    assert shown[2] == "1/1/3  Later"


def test_an_address_renamed_after_an_undo_is_shown_as_it_is(
    new_project: Callable[..., ProjectService],
) -> None:
    project = new_project(12)
    address = _address(project, "1/1/1")
    project.rename_group_address(address, "First")
    _texts(project)
    # Not looked at in between: the new step has the number of the one undone.
    assert project.undo()
    project.rename_group_address(address, "Second")
    assert _texts(project) == _stored_texts(project)


def test_an_import_that_starts_after_the_links_were_read_leaves_them_out(
    new_project: Callable[..., ProjectService],
) -> None:
    project = new_project(12)
    com_object = _object_ids(project)[0]
    links = project.get_links_for_com_object(com_object)
    assert links
    api = SimpleNamespace(
        project=SimpleNamespace(
            get_links_for_com_object=lambda _id: links,
            linked_group_address=project.linked_group_address,
        )
    )
    plugin: Any = SimpleNamespace(_api=api)
    shown: list[object] = []
    with project._io_lock, _statements(project) as statements:
        window = Thread(
            target=lambda: shown.append(
                ProjectPlugin._links_for_com_object(plugin, com_object)
            )
        )
        window.start()
        window.join()
        assert statements == []
    assert shown == [[]]
    # That is not kept.
    assert _texts(project) == _stored_texts(project)


def test_another_project_shows_its_own_addresses(
    new_project: Callable[..., ProjectService], tmp_path: Path
) -> None:
    project = new_project(1)
    com_objects, address = _object_ids(project), _address(project, "1/1/1")
    while project.revision < 20:
        project._bump(structural=False)
    assert _texts(project)[0][1][1:3] == (address, "1/1/1  GA 1/1/1")
    app = parse_application_xml(_application(1), "M-00FA")[0]

    # Every project counts its ids from the start: the same ones mean another address here.
    project.new(tmp_path / "other.xknx")
    assert project.add_device("P-1", "HP-1", "Other", app) is not None
    assert project.create_group_address("3/3/3", "Other") == address
    assert _object_ids(project) == com_objects
    assert project.link_com_object_to_ga(com_objects[0], address)
    # The revisions start again too.
    while project.revision < 20:
        project._bump(structural=False)
    assert project.revision == 20
    ((shown,),) = _texts(project)
    assert shown[1:] == (address, "3/3/3  Other", True)
