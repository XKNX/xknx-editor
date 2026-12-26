"""One click is one undo step: "Create & Link" in the window for linking, the certificate of a
device without a serial number, and a tool that sets a device's name and description."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from editor_gui.device import ComObject
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from xknxeditor.proj.core.fdsk import Fdsk

from .test_bulk_undo import _device, _join_group, _reserve, _secure_pair
from .test_bulk_undo import proj as proj
from .test_duplicate_group_addresses import _objects, _telling
from .test_sending_address import _TableLimits

type _Create = Callable[[Any, ComObject, str, str], str | None]


def _create(plugin: ProjectPlugin) -> _Create:
    return plugin._create_and_link_ga  # pyright: ignore[reportPrivateUsage]


def _state(proj: ProjectService) -> Any:
    """The group addresses with their groups, the links and the history, undone steps included."""
    return (
        [(ga.address, ga.name, ga.datapoint_type) for ga in proj.group_addresses],
        [(main.name, len(main.children)) for main in proj.get_group_range_tree()],
        [(link.com_object_id, link.is_sending) for link in proj.device_links()],
        proj.cursor,
        proj.history(),
    )


def _with_undone_step(proj: ProjectService) -> None:
    assert proj.create_group_address("5/5/5", "Redo me") is not None
    assert proj.undo()


def _assert_undone_step_kept(proj: ProjectService) -> None:
    assert proj.redo()
    assert [ga.name for ga in proj.group_addresses][-1] == "Redo me"


def test_create_and_link_is_one_step(proj: ProjectService) -> None:
    plugin, told = _telling(proj)
    device, co = _device(proj), _objects(proj)[0]
    assert co.db_id is not None and co.dpt.token is not None
    before, steps = _state(proj), len(proj.history())

    assert _create(plugin)(device, co, "1/1/4", "Blind") is None
    assert told == []
    made = _state(proj)
    ((address, name, datapoint_type),) = made[0]
    assert (address, name, datapoint_type) == ("1/1/4", "Blind", co.dpt.token)
    assert made[2] == [(co.db_id, True)]
    entries = proj.history()
    assert len(entries) == steps + 1
    target = f"{device.individual_address or device.display_name} #{co.number}"
    assert entries[0].display_text.startswith(
        S.HISTORY_EV_CREATE_AND_LINK_GA.format(address="1/1/4", target=target)
    )

    assert proj.undo()
    assert _state(proj)[:4] == before[:4]
    assert proj.redo()
    assert _state(proj) == made


def test_create_and_link_names_the_address_it_chose(proj: ProjectService) -> None:
    """Without an address it takes the next free one, and without a name the object's."""
    plugin, _told = _telling(proj)
    co = _objects(proj)[0]
    assert _create(plugin)(_device(proj), co, " ", " ") is None
    (ga,) = proj.group_addresses
    assert ga.name == co.name
    assert ga.address in proj.history()[0].display_text


def test_a_second_address_does_not_send(proj: ProjectService) -> None:
    plugin, _told = _telling(proj)
    device, co = _device(proj), _objects(proj)[0]
    assert co.db_id is not None
    for address in ("1/1/4", "1/1/5"):
        assert _create(plugin)(device, co, address, "Blind") is None
    sends = {
        ga.address: link.is_sending
        for link in proj.get_links_for_com_object(co.db_id)
        if (ga := proj.get_group_address(link.group_address_id)) is not None
    }
    assert sends == {"1/1/4": True, "1/1/5": False}


def _needs_security(proj: ProjectService, _patch: pytest.MonkeyPatch) -> str:
    """The object requires KNX Secure, and its device is commissioned in the clear."""
    proj.com_object_requires_security = lambda _: True  # type: ignore[method-assign]
    return M.GA_SECURE_REQUIRED


def _table_full(proj: ProjectService, patch: pytest.MonkeyPatch) -> str:
    """The device has no room for the key of one more group address."""
    _secure_pair(proj)
    device = _device(proj)
    ga_id = proj.create_group_address("0/0/1", "Takes the only place")
    assert ga_id is not None
    _join_group(proj, device.node_id, ga_id)
    patch.setattr(_TableLimits(device.app), "max_security_group_key_table_entries", 1)
    name = f"{device.individual_address} {device.display_name}"
    return M.GA_SECURE_TABLES_FULL.format(device=name)


def _being_programmed(proj: ProjectService, _patch: pytest.MonkeyPatch) -> str:
    _reserve(proj, _device(proj).node_id)
    return "busy"


@pytest.mark.parametrize("obstacle", [_needs_security, _table_full, _being_programmed])
def test_a_refused_link_leaves_nothing_behind(
    proj: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    obstacle: Callable[[ProjectService, pytest.MonkeyPatch], str],
) -> None:
    plugin, told = _telling(proj)
    reason = obstacle(proj, monkeypatch)
    _with_undone_step(proj)
    before = _state(proj)
    device, co = _device(proj), _objects(proj)[0]
    # The reason keeps the dialog open; the user is told it once.
    assert _create(plugin)(device, co, "1/1/4", "Blind") == reason
    assert told == [reason]
    assert _state(proj) == before
    _assert_undone_step_kept(proj)


@pytest.mark.parametrize("address", ["1/1/3", "32/0/1"])
def test_a_refused_address_leaves_nothing_behind(
    proj: ProjectService, address: str
) -> None:
    """One in use, and one that does not exist."""
    plugin, told = _telling(proj)
    assert proj.create_group_address("1/1/3", "Light") is not None
    _with_undone_step(proj)
    before = _state(proj)
    reason = _create(plugin)(_device(proj), _objects(proj)[0], address, "Blind")
    assert reason is not None and told == [reason]
    assert _state(proj) == before
    _assert_undone_step_kept(proj)


def test_a_certificate_with_its_serial_number_is_one_step(proj: ProjectService) -> None:
    plugin, _told = _telling(proj)
    proj.set_project_password("test")
    node = _device(proj).node_id
    operations: Any = OperationsService.__new__(OperationsService)
    operations._api = plugin._api  # pyright: ignore[reportPrivateUsage]
    owner: Any = plugin
    owner.operations = operations
    owner._certificate_device = _device(proj)
    owner._certificate_target = None

    def state() -> Any:
        return operations.project_serial(node), proj.device_certificate_list()

    before, steps = state(), len(proj.history())
    assert before == (None, [])
    assert owner._add_certificate(Fdsk(b"123456", bytes(16)).label) is None
    made = state()
    assert made[0] == b"123456" and len(made[1]) == 1
    assert len(proj.history()) == steps + 1
    assert proj.history()[0].display_text == M.HISTORY_EV_SET_CERTIFICATES
    assert proj.undo()
    assert state() == before
    assert proj.redo()
    assert state() == made


def test_name_and_description_of_a_device_are_one_step(proj: ProjectService) -> None:
    device = _device(proj)
    node = device.node_id

    def texts() -> list[tuple[str, str]]:
        info = proj.get_device_info(node)
        shown = proj.find_device_by_node_id(node)
        assert info is not None and shown is not None
        return [(info.name, info.description), (shown.name, shown.description)]

    before, steps = texts(), len(proj.history())
    proj.set_device_text(node, name="Hall", description="Beside the door")
    made = texts()
    assert made == [("Hall", "Beside the door")] * 2
    assert len(proj.history()) == steps + 1
    assert "Hall" in proj.history()[0].display_text
    assert proj.undo()
    assert texts() == before
    assert proj.redo()
    assert texts() == made
