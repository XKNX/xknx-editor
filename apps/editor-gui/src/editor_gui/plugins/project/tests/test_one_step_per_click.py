"""One click is one undo step: "Create & Link" in the window for linking, the certificate of a
device without a serial number, and a tool that sets a device's name and description."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.one_step_per_click_support import (
    _assert_undone_step_kept,
    _state,
    _with_undone_step,
)
from xknxeditor.app.device import ComObject
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import (
    _device,
    _join_group,
    _secure_pair,
)
from xknxeditor.app.plugins.project.tests.sending_address_support import _TableLimits
from xknxeditor.proj.core.fdsk import Fdsk
from xknxeditor.proj.core.text_limits import MAX_NAME

from .bulk_undo_support import _reserve
from .bulk_undo_support import proj as proj
from .duplicate_group_addresses_support import _objects, _telling

type _Create = Callable[[Any, ComObject, str, str], str | None]


def _create(plugin: ProjectPlugin) -> _Create:
    return plugin._create_and_link_ga  # pyright: ignore[reportPrivateUsage]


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


def test_without_a_free_address_nothing_is_left_behind(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin, told = _telling(proj)
    _with_undone_step(proj)
    before = _state(proj)
    monkeypatch.setattr(
        proj._svc,  # pyright: ignore[reportPrivateUsage]
        "used_group_addresses",
        lambda *_: set(range(1, 0x10000)),
    )
    reason = "no free group address available"
    assert _create(plugin)(_device(proj), _objects(proj)[0], "", "Blind") == reason
    assert told == [reason]
    assert _state(proj) == before
    _assert_undone_step_kept(proj)


def test_an_object_the_project_does_not_have_gets_no_address(
    proj: ProjectService,
) -> None:
    plugin, told = _telling(proj)
    before = _state(proj)
    co = replace(_objects(proj)[0], db_id=None)
    assert _create(plugin)(_device(proj), co, "1/1/4", "Blind") is None
    assert told == []
    assert _state(proj) == before


def test_create_and_link_cuts_a_name_that_is_too_long(proj: ProjectService) -> None:
    plugin, told = _telling(proj)
    device, co = _device(proj), _objects(proj)[0]
    assert _create(plugin)(device, co, "1/1/4", "x" * (MAX_NAME + 1)) is None
    assert told == []
    assert [ga.name for ga in proj.group_addresses] == ["x" * MAX_NAME]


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
