"""The group address a group object sends on is chosen among those it is linked to: one undo
step, checked like a new link, and the download writes it into the device."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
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
from xknxeditor.prod import Application

from .test_bulk_undo import (
    _join_group,
    _loaded_groups,
    _plugin,
    _refused_both_ways,
    _reserve,
    _secure_pair,
)


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _limit(name: str) -> property:
    def write(limits: _TableLimits, value: int) -> None:
        app = limits.app
        app._facts = replace(app.facts, **{name: value})  # pyright: ignore[reportPrivateUsage]

    return property(lambda limits: getattr(limits.app.facts, name), write)


class _TableLimits:
    """How large an application lets the security tables be, to be read and set."""

    max_security_group_key_table_entries = _limit(
        "max_security_group_key_table_entries"
    )
    max_security_individual_address_entries = _limit(
        "max_security_individual_address_entries"
    )

    def __init__(self, app: Application) -> None:
        self.app = app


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
    program = _TableLimits(receiver.app)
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
    program = _TableLimits(device.app)
    limit = program.max_security_group_key_table_entries
    try:
        program.max_security_group_key_table_entries = 1
        assert proj.set_com_object_sending(co_id, own)
        assert _senders(proj, co_id) == [own]
    finally:
        program.max_security_group_key_table_entries = limit


def _security_table(proj: ProjectService, node_id: int) -> tuple[int, int]:
    """How many group keys and senders a download writes into the device."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    security = proj._group_security(device)  # pyright: ignore[reportPrivateUsage]
    assert security is not None
    return len(security.keys), len(security.senders)


def _full_receiver(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, int, int]:
    """A device whose table has room for one sender and holds one already, the group address
    it listens to besides, and an object without links of another device that can send."""
    first, receiver = _secure_pair(proj)
    other = proj.clone_device(receiver)[0]
    device = proj.find_device_by_node_id(other)
    assert device is not None and device.app is not None
    proj.set_secure_commissioning(device, True)
    heard, shared = _addresses(proj, "Heard", "Shared")
    assert proj.link_com_object_to_ga(_output(proj, other).db_id, heard) is not None
    _join_group(proj, receiver, heard)
    _join_group(proj, receiver, shared)
    assert _security_table(proj, receiver) == (2, 1)
    monkeypatch.setattr(
        _TableLimits(device.app), "max_security_individual_address_entries", 1
    )
    return receiver, shared, _output(proj, first).db_id


@pytest.fixture
def full_receiver(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, int, int]:
    return _full_receiver(proj, monkeypatch)


def _refused_as_full(proj: ProjectService, step: Callable[[], object]) -> None:
    """``step`` is refused because of a full security table and leaves nothing behind."""
    history, errors = proj.history(), Mock()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(proj._log, "error", errors)  # pyright: ignore[reportPrivateUsage]
        assert step() is None
    ((reason,), _) = errors.call_args
    assert reason.startswith("The security tables of ")
    assert proj.history() == history
    assert proj.undo() and proj.redo()


def test_a_full_security_table_refuses_the_first_link_of_an_object(
    proj: ProjectService,
    full_receiver: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The object sends on its first group address without being asked to."""
    receiver, shared, co_id = full_receiver
    _refused_as_full(proj, lambda: proj.link_com_object_to_ga(co_id, shared))
    assert not proj.get_links_for_com_object(co_id)

    device = proj.find_device_by_node_id(receiver)
    assert device is not None and device.app is not None
    monkeypatch.setattr(
        _TableLimits(device.app), "max_security_individual_address_entries", 2
    )
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert _senders(proj, co_id) == [shared]
    assert _security_table(proj, receiver) == (2, 2)


def test_the_project_can_be_copied_after_a_refused_link(
    proj: ProjectService, full_receiver: tuple[int, int, int], tmp_path: Path
) -> None:
    """A backup is made of such a copy when the project's file is not in its place."""
    _receiver, shared, co_id = full_receiver
    assert proj.link_com_object_to_ga(co_id, shared) is None
    assert proj._pid is not None  # pyright: ignore[reportPrivateUsage]
    state = proj._svc._state(proj._pid)  # pyright: ignore[reportPrivateUsage]
    connection = state.session.connection().connection.driver_connection
    assert isinstance(connection, sqlite3.Connection)
    # The copy would wait for its end forever.
    assert not connection.in_transaction
    proj.copy_to(tmp_path / "copy.xknx")


def test_a_full_security_table_refuses_a_further_link_only_if_it_sends(
    proj: ProjectService, full_receiver: tuple[int, int, int]
) -> None:
    receiver, shared, co_id = full_receiver
    (own,) = _addresses(proj, "Own")
    assert proj.link_com_object_to_ga(co_id, own) is not None
    _refused_as_full(
        proj, lambda: proj.link_com_object_to_ga(co_id, shared, is_sending=True)
    )
    assert _senders(proj, co_id) == [own]
    # Listening there takes no place in the table.
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert _senders(proj, co_id) == [own]
    assert _security_table(proj, receiver) == (2, 1)


def test_a_link_of_an_object_that_cannot_send_needs_no_room(
    proj: ProjectService, full_receiver: tuple[int, int, int]
) -> None:
    """Its first link is its sending one too, but no telegram comes from it."""
    receiver, shared, co_id = full_receiver
    device, _ = proj._objects_by_id()[co_id]  # pyright: ignore[reportPrivateUsage]
    silent = next(
        co.db_id
        for co in device.get_visible_com_objects()
        if not (co.flags.transmit or co.flags.read or co.flags.read_on_init)
    )
    assert silent is not None
    assert proj.link_com_object_to_ga(silent, shared) is not None
    assert _senders(proj, silent) == [shared]
    assert _security_table(proj, receiver) == (2, 1)


def _replace_links(proj: ProjectService, source: int, _target: int) -> int:
    co_id = _output(proj, source).db_id
    links = proj.get_links_for_com_object(co_id)
    assert proj.replace_com_object_links(
        co_id, [(link.group_address_id, link.is_sending) for link in links]
    )
    return source


def _paste_config(proj: ProjectService, source: int, target: int) -> int:
    clip = proj.copy_device_config(source)
    assert clip is not None
    assert proj.paste_device_config(target, clip) == (True, 0, 1)
    return target


def _clone(proj: ProjectService, source: int, _target: int) -> int:
    return proj.clone_device(source, include_links=True)[0]


def _merge_links(proj: ProjectService, source: int, target: int) -> int:
    links = proj.get_links_for_com_object(_output(proj, source).db_id)
    _plugin(proj)._paste_com_object_links(  # pyright: ignore[reportPrivateUsage]
        _output(proj, target).db_id,
        [(link.group_address_id, link.is_sending) for link in links],
        False,
    )
    return target


def _replace_device(proj: ProjectService, source: int, target: int) -> int:
    before = {device.node_id for device in proj.devices}
    assert _plugin(proj).tools_replace_device(source, target) == (1, [])
    (node,) = {device.node_id for device in proj.devices} - before
    return node


def _raw_links(proj: ProjectService, source: int) -> list[tuple[int, bool]]:
    raw = {ga.id: ga.raw for ga in proj.group_addresses}
    return [
        (raw[link.group_address_id], link.is_sending)
        for link in proj.get_links_for_com_object(_output(proj, source).db_id)
    ]


def _import_panel(proj: ProjectService, source: int, target: int) -> int:
    from xknxeditor.vendor.smarttouch.blob import Connector, GroupObjectRefValue

    connectors = tuple(Connector(ga, send) for ga, send in _raw_links(proj, source))
    entry = GroupObjectRefValue(_output(proj, target).id, connectors)
    counts = proj._smarttouch_assign(target, [entry])  # pyright: ignore[reportPrivateUsage]
    assert counts["linked"] == 2
    return target


def _recover(proj: ProjectService, source: int, target: int) -> int:
    from editor_gui.plugins.recover.service import RecoverService
    from xknxeditor.recover.tables_decode import DecodedLink

    links = [DecodedLink(ga, 1, sending) for ga, sending in _raw_links(proj, source)]
    service: Any = SimpleNamespace(_api=SimpleNamespace(project=proj), _log=None)
    recovered: Any = SimpleNamespace(address="1.1.9", links=links)
    RecoverService._apply_links(  # pyright: ignore[reportPrivateUsage]
        service,
        proj.find_device_by_node_id(target),
        recovered,
        {1: _output(proj, target).id},
    )
    return target


@pytest.mark.parametrize(
    "link_again",
    [
        _replace_links,
        _paste_config,
        _clone,
        _merge_links,
        _replace_device,
        _import_panel,
        _recover,
    ],
)
def test_links_made_again_need_no_room_for_a_passing_sender(
    proj: ProjectService,
    full_receiver: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
    link_again: Callable[[ProjectService, int, int], int],
) -> None:
    """The object was linked to the shared group address first and sends on its own one: made
    again in this order, it would send on the shared one until the next link."""
    receiver, shared, co_id = full_receiver
    device, _ = proj._objects_by_id()[co_id]  # pyright: ignore[reportPrivateUsage]
    assert device.app is not None
    (own,) = _addresses(proj, "Own")
    with monkeypatch.context() as patch:
        patch.setattr(
            _TableLimits(device.app), "max_security_individual_address_entries", 2
        )
        assert proj.link_com_object_to_ga(co_id, shared) is not None
        assert proj.link_com_object_to_ga(co_id, own, is_sending=True) is not None
    target = proj.clone_device(device.node_id)[0]

    linked = _output(proj, link_again(proj, device.node_id, target)).db_id
    links = proj.get_links_for_com_object(linked)
    assert {link.group_address_id for link in links} == {shared, own}
    assert _senders(proj, linked) == [own]
    assert _security_table(proj, receiver) == (2, 1)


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
