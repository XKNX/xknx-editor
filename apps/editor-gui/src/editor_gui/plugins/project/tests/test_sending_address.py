"""The group address a group object sends on is chosen among those it is linked to: one undo
step, checked like a new link, and the download writes it into the device."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService
from editor_gui.widgets.strings import S as WIDGET_S
from packages.download.tests.conftest import FakeDevice
from packages.download.tests.test_group_communication import MAPPING, mask_fixture

from .test_bulk_undo import (
    _join_group,
    _loaded_groups,
    _refused_both_ways,
    _reserve,
    _secure_pair,
)


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _output(proj: ProjectService, node_id: int) -> Any:
    """The object of the push-button that transmits."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return next(co for co in device.get_visible_com_objects() if co.flags.transmit)


def _addresses(proj: ProjectService, *names: str) -> list[int]:
    created = [proj.create_group_address(None, name) for name in names]
    return [ga for ga in created if ga is not None]


def _senders(proj: ProjectService, co_id: int) -> list[int]:
    return [
        link.group_address_id
        for link in proj.get_links_for_com_object(co_id)
        if link.is_sending
    ]


@pytest.fixture
def linked(proj: ProjectService) -> tuple[int, int, list[int]]:
    """The device, its transmitting object and three group addresses it is linked to; the
    first one is the sending one, and the device is loaded."""
    node = proj.devices[0].node_id
    co_id = _output(proj, node).db_id
    addresses = _addresses(proj, "One", "Two", "Three")
    for ga in addresses:
        assert proj.link_com_object_to_ga(co_id, ga) is not None
    proj.record_download(node, "full")
    return node, co_id, addresses


def test_the_choice_is_one_undo_step(
    proj: ProjectService, linked: tuple[int, int, list[int]]
) -> None:
    node, co_id, (one, two, three) = linked
    links = {link.id for link in proj.get_links_for_com_object(co_id)}
    cursor, devices = proj.cursor, proj.devices
    assert _senders(proj, co_id) == [one]
    assert _loaded_groups(proj, node) == [True]

    assert proj.set_com_object_sending(co_id, three)
    assert proj.cursor == cursor + 1
    number = _output(proj, node).number
    assert proj.history()[0].display_text.startswith(
        f"Set sending group address of 1.1.1 #{number} "
    )
    assert proj.history()[0].display_text.endswith(" to 0/0/3 Three")
    assert _senders(proj, co_id) == [three]
    assert {link.id for link in proj.get_links_for_com_object(co_id)} == links
    assert _loaded_groups(proj, node) == [False]
    # The built devices stay as they are, also after undo and redo.
    assert all(a is b for a, b in zip(proj.devices, devices, strict=True))

    assert proj.undo()
    assert _senders(proj, co_id) == [one]
    assert _loaded_groups(proj, node) == [True]
    assert proj.redo()
    assert _senders(proj, co_id) == [three]
    assert _loaded_groups(proj, node) == [False]
    assert all(a is b for a, b in zip(proj.devices, devices, strict=True))

    assert proj.set_com_object_sending(co_id, two)
    assert _senders(proj, co_id) == [two]


def test_undo_after_a_download_leaves_the_device_to_load(
    proj: ProjectService, linked: tuple[int, int, list[int]]
) -> None:
    """The device then holds the new choice, which the undo takes back in the project only."""
    node, co_id, (one, two, _three) = linked
    before = proj.cursor
    assert proj.set_com_object_sending(co_id, two)
    proj.record_download(node, "grp")
    assert _loaded_groups(proj, node) == [True]
    proj.jump_to(before)
    assert _senders(proj, co_id) == [one]
    assert _loaded_groups(proj, node) == [False]


def test_the_sending_address_again_is_no_edit(
    proj: ProjectService, linked: tuple[int, int, list[int]]
) -> None:
    node, co_id, (one, *_others) = linked
    history = proj.history()
    assert proj.set_com_object_sending(co_id, one)
    assert proj.history() == history
    assert _loaded_groups(proj, node) == [True]


def test_only_a_linked_address_can_be_chosen(
    proj: ProjectService, linked: tuple[int, int, list[int]]
) -> None:
    _node, co_id, (one, *_others) = linked
    (other,) = _addresses(proj, "Other")
    history = proj.history()
    with pytest.raises(ValueError, match="not linked"):
        proj.set_com_object_sending(co_id, other)
    assert proj.history() == history and _senders(proj, co_id) == [one]
    proj.close()
    assert not proj.set_com_object_sending(co_id, one)


def test_a_device_being_programmed_keeps_its_choice(
    proj: ProjectService, linked: tuple[int, int, list[int]]
) -> None:
    node, co_id, (_one, two, _three) = linked
    _refused_both_ways(proj, node, lambda: proj.set_com_object_sending(co_id, two))


def test_a_different_type_is_told_and_kept(
    proj: ProjectService,
    linked: tuple[int, int, list[int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _node, co_id, (_one, two, three) = linked
    proj.set_group_address_dpt(two, "5.001")
    warning = Mock()
    monkeypatch.setattr(proj._log, "warning", warning)  # pyright: ignore[reportPrivateUsage]
    assert proj.set_com_object_sending(co_id, two)
    assert warning.call_args.kwargs["existing"] == "DPST-5-1"
    address = proj.get_group_address(two)
    assert address is not None and address.datapoint_type == "DPST-5-1"
    warning.reset_mock()
    assert proj.set_com_object_sending(co_id, three)
    warning.assert_not_called()


# -- KNX Data Secure --------------------------------------------------------------------------


@pytest.fixture
def secured(proj: ProjectService) -> tuple[int, int, int, list[int]]:
    """Two devices commissioned securely: the first one's object sends on one group address
    and receives on another one, which the second device listens to. Both are loaded."""
    first, second = _secure_pair(proj)
    co_id = _output(proj, first).db_id
    addresses = _addresses(proj, "Own", "Shared")
    for ga in addresses:
        assert proj.link_com_object_to_ga(co_id, ga) is not None
    _join_group(proj, second, addresses[1])
    for node in (first, second):
        proj.record_download(node, "full")
    return first, second, co_id, addresses


def test_a_secure_receiver_has_to_learn_its_new_sender(
    proj: ProjectService, secured: tuple[int, int, int, list[int]]
) -> None:
    first, second, co_id, (_own, shared) = secured
    assert proj.set_com_object_sending(co_id, shared)
    assert _loaded_groups(proj, first, second) == [False, False]
    assert proj.undo()
    assert _loaded_groups(proj, first, second) == [True, True]
    _refused_both_ways(proj, second, lambda: proj.set_com_object_sending(co_id, shared))


def test_a_full_security_table_refuses_the_sender(
    proj: ProjectService, secured: tuple[int, int, int, list[int]]
) -> None:
    _first, second, co_id, (own, shared) = secured
    third = proj.clone_device(second)[0]
    device = proj.find_device_by_node_id(third)
    assert device is not None
    proj.set_secure_commissioning(device, True)
    assert proj.link_com_object_to_ga(_output(proj, third).db_id, shared) is not None
    receiver = proj.find_device_by_node_id(second)
    assert receiver is not None and receiver.app is not None
    program = receiver.app.program
    limit = program.max_security_individual_address_entries
    try:
        # The third device fills the receiver's table.
        program.max_security_individual_address_entries = 1
        history, refused = proj.history(), _reserve(proj, -1)
        assert not proj.set_com_object_sending(co_id, shared)
        (reason,) = refused
        assert reason.startswith("The security tables of ")
        assert proj.history() == history and _senders(proj, co_id) == [own]
        # Trying it out left nothing behind.
        assert proj.undo() and proj.redo()
        assert _senders(proj, co_id) == [own]
        program.max_security_individual_address_entries = 2
        assert proj.set_com_object_sending(co_id, shared)
        assert _senders(proj, co_id) == [shared]
    finally:
        program.max_security_individual_address_entries = limit


def test_a_table_too_large_already_is_no_obstacle_unless_it_grows(
    proj: ProjectService, secured: tuple[int, int, int, list[int]]
) -> None:
    """The sender changes no table of its own device, whose limit linking alone checks."""
    first, _second, co_id, (own, shared) = secured
    assert proj.set_com_object_sending(co_id, shared)
    device = proj.find_device_by_node_id(first)
    assert device is not None and device.app is not None
    program = device.app.program
    limit = program.max_security_group_key_table_entries
    try:
        program.max_security_group_key_table_entries = 1
        assert proj.set_com_object_sending(co_id, own)
        assert _senders(proj, co_id) == [own]
    finally:
        program.max_security_group_key_table_entries = limit


# -- the download -----------------------------------------------------------------------------


async def _download(proj: ProjectService, node_id: int) -> tuple[list[int], list[Any]]:
    """Download the group communication into a simulated device: the group addresses of its
    memory's address table, and its association table as (group address, object number)."""
    from xknxeditor.download.image import build_image
    from xknxeditor.download.merge import resolve_download_controls
    from xknxeditor.download.procedure import LoadProcedureRunner
    from xknxeditor.download.programmer import DeviceProgrammer
    from xknxeditor.download.scope import DownloadScope

    device = proj.find_device_by_node_id(node_id)
    assert device is not None and device.app is not None
    application, master = mask_fixture()
    scope = DownloadScope.GROUP_COMMUNICATION
    simulated = FakeDevice(MAPPING, 0x07B0)
    simulated.table_references = {1: 0x1000, 2: 0x2000, 3: 0x3000}
    await LoadProcedureRunner(
        application,
        build_image(
            device.app,
            ui=device.dynamic_ui,
            group_communication=proj.group_communication_for(device),
        ),
        DeviceProgrammer(simulated),
        controls=resolve_download_controls(application, master, scope=scope),
        scope=scope,
        object_types=MAPPING,
    ).run()

    def words(start: int) -> list[int]:
        def word(address: int) -> int:
            return simulated.memory[address] << 8 | simulated.memory[address + 1]

        return [word(start + 2 * n) for n in range(1, 1 + word(start) * width)]

    width = 1
    addresses = words(0x1000)
    width = 2
    pairs = words(0x2000)
    return addresses, [
        (addresses[index - 1], number)
        for index, number in zip(pairs[::2], pairs[1::2], strict=True)
    ]


async def test_the_download_writes_the_choice_into_the_device(
    proj: ProjectService, linked: tuple[int, int, list[int]]
) -> None:
    """A device sends on the group address of the object's first association."""
    node, co_id, (one, two, three) = linked
    raw = {ga.id: ga.raw for ga in proj.group_addresses}
    number = _output(proj, node).number
    addresses, before = await _download(proj, node)
    assert addresses == [raw[one], raw[two], raw[three]]
    assert before == [(raw[one], number), (raw[two], number), (raw[three], number)]

    assert proj.set_com_object_sending(co_id, three)
    addresses, after = await _download(proj, node)
    assert addresses == [raw[one], raw[two], raw[three]]
    assert after == [(raw[three], number), (raw[one], number), (raw[two], number)]

    assert proj.undo()
    assert await _download(proj, node) == (addresses, before)


# -- the menu ---------------------------------------------------------------------------------


def test_the_menu_of_a_linked_address_chooses_it(
    proj: ProjectService,
    linked: tuple[int, int, list[int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from imgui_bundle import imgui

    node, co_id, (one, two, _three) = linked
    items: list[tuple[Any, ...]] = []
    click = False

    def menu_item(*args: Any) -> tuple[bool, bool]:
        items.append(args)
        # A disabled item takes no click.
        return click and args[3], args[2]

    monkeypatch.setattr(imgui, "menu_item", menu_item)
    plugin: Any = SimpleNamespace(
        _api=SimpleNamespace(project=proj),
        _object_group_value=SimpleNamespace(render_menu_items=lambda *_: None),
    )

    def menu(ga: int) -> tuple[Any, ...]:
        items.clear()
        ProjectPlugin._group_object_ga_menu(plugin, ga, _output(proj, node))  # pyright: ignore[reportPrivateUsage]
        (item,) = items
        return item

    cursor = proj.cursor
    label = WIDGET_S.GA_SENDING
    # Checked and disabled on the sending one, to choose on any other.
    assert menu(one) == (label, "", True, False)
    assert menu(two) == (label, "", False, True)
    assert proj.cursor == cursor
    click = True
    menu(one)
    assert proj.cursor == cursor
    menu(two)
    assert proj.cursor == cursor + 1 and _senders(proj, co_id) == [two]
    click = False
    assert menu(one) == (label, "", False, True)
    assert menu(two) == (label, "", True, False)
