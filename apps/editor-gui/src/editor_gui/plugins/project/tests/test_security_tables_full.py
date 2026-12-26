"""Every step that would make the security tables of a device larger than its application allows
is refused, not only a new link; a copy is refused as a whole."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from editor_gui.concurrency import raise_on_refusal
from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device
from editor_gui.plugins.project.extended_copy import ExtendedCopyOptions, SourceKind
from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.paste import PasteTarget
from editor_gui.plugins.project.service import ProjectService, SecurityTablesFull
from editor_gui.plugins.project.service_mixins.security_rules import flags_let_send
from xknxeditor.proj.core.paste import GroupAddressCopy, PasteOptions

from .test_bulk_undo import _interface, _plugin, _secure_pair
from .test_sending_address import (
    _addresses,
    _full_receiver,
    _output,
    _security_table,
    _senders,
    _TableLimits,
)
from .test_tunnel_group_addresses import with_tunnels

_SENDING_FLAGS = ("transmit", "read", "read_on_init")


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


@pytest.fixture
def full(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> tuple[int, int, int]:
    """The device whose table is full, a group address it listens to and an object without
    links of another device that can send."""
    return _full_receiver(proj, monkeypatch)


def _table(proj: ProjectService, node_id: int) -> tuple[int, int]:
    """How many group keys and senders a download writes into the device, which may be none."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    if proj._group_security(device) is None:  # pyright: ignore[reportPrivateUsage]
        return 0, 0
    return _security_table(proj, node_id)


def _program(proj: ProjectService, node_id: int) -> _TableLimits:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None and device.app is not None
    return _TableLimits(device.app)


def _device_of(proj: ProjectService, co_id: int) -> Any:
    return proj._objects_by_id()[co_id][0]  # pyright: ignore[reportPrivateUsage]


def _device_objects(proj: ProjectService, node_id: int) -> list[Any]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device.get_visible_com_objects()


def _refusals(proj: ProjectService) -> list[str]:
    told: list[str] = []
    proj.set_programming_guard(lambda _node: None, told.append)
    return told


def _refused_then_made(
    proj: ProjectService,
    full: tuple[int, int, int],
    step: Callable[[], object],
    monkeypatch: pytest.MonkeyPatch,
    size: tuple[int, int] = (2, 2),
) -> None:
    """``step`` is refused with the name of the full device, in the GUI and over MCP, and leaves
    nothing behind; with room for one more sender it is made."""
    receiver = full[0]
    device = proj.find_device_by_node_id(receiver)
    assert device is not None
    history, told = proj.history(), _refusals(proj)
    before = _table(proj, receiver)
    step()
    ((reason),) = told
    assert reason.startswith("The security tables of ")
    assert f"{device.individual_address} {device.display_name}" in reason
    token = raise_on_refusal.set(True)
    try:
        with pytest.raises(ValueError, match="The security tables of "):
            step()
    finally:
        raise_on_refusal.reset(token)
    assert proj.history() == history
    assert _table(proj, receiver) == before

    monkeypatch.setattr(
        _program(proj, receiver), "max_security_individual_address_entries", 2
    )
    step()
    assert len(told) == 1 and len(proj.history()) == len(history) + 1
    assert _table(proj, receiver) == size
    assert proj.undo() and proj.redo()


# -- flags ------------------------------------------------------------------------------------


@pytest.mark.parametrize("flag", [*_SENDING_FLAGS, "communication"])
def test_a_flag_that_lets_an_object_send_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
) -> None:
    _receiver, shared, co_id = full
    device = _device_of(proj, co_id)
    ref = _output(proj, device.node_id).id
    off = ("communication",) if flag == "communication" else _SENDING_FLAGS
    for name in off:
        proj.set_flag(device, ref, name, False)
    assert proj.link_com_object_to_ga(co_id, shared) is not None

    def step() -> None:
        proj.set_flag(_device_of(proj, co_id), ref, flag, True)

    _refused_then_made(proj, full, step, monkeypatch)
    assert getattr(_device_of(proj, co_id).find_com_object(ref).flags, flag)


def test_a_refused_flag_stays_off_and_others_can_change(
    proj: ProjectService, full: tuple[int, int, int]
) -> None:
    _receiver, shared, co_id = full
    device = _device_of(proj, co_id)
    ref = _output(proj, device.node_id).id
    for name in _SENDING_FLAGS:
        proj.set_flag(device, ref, name, False)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    told = _refusals(proj)
    proj.set_flag(device, ref, "transmit", True)
    assert len(told) == 1
    flags = _device_of(proj, co_id).find_com_object(ref).flags
    assert not flags.transmit
    for name in ("write", "update"):
        value = not getattr(flags, name)
        proj.set_flag(_device_of(proj, co_id), ref, name, value)
        assert (
            getattr(_device_of(proj, co_id).find_com_object(ref).flags, name) is value
        )
    assert len(told) == 1


# -- secure commissioning -----------------------------------------------------------------------


def _plain_sender(proj: ProjectService, full: tuple[int, int, int]) -> int:
    """The other device, in the clear, sending on the address the full device listens to."""
    _receiver, shared, co_id = full
    device = _device_of(proj, co_id)
    proj.set_secure_commissioning(device, False)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    return device.node_id


def test_activating_secure_commissioning_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    node = _plain_sender(proj, full)

    def step() -> None:
        device = proj.find_device_by_node_id(node)
        assert device is not None
        proj.set_secure_commissioning(device, True)

    # One object of the full device is on both addresses: with one in the clear, both are.
    assert _table(proj, full[0]) == (0, 0)
    _refused_then_made(proj, full, step, monkeypatch)


def test_activating_is_refused_for_the_tables_of_the_device_itself(
    proj: ProjectService, full: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, shared, co_id = full
    monkeypatch.setattr(
        _program(proj, receiver), "max_security_individual_address_entries", 0
    )
    node = _plain_sender(proj, full)
    (own,) = _addresses(proj, "Own")
    assert proj.link_com_object_to_ga(co_id, own) is not None
    device = proj.find_device_by_node_id(node)
    assert device is not None and device.app is not None
    monkeypatch.setattr(
        _TableLimits(device.app), "max_security_group_key_table_entries", 1
    )
    told = _refusals(proj)
    assert proj.set_secure_commissioning(device, True) is False
    assert device.individual_address in told[0]
    assert proj.secure_commissioning(device) is False
    monkeypatch.setattr(
        _TableLimits(device.app), "max_security_group_key_table_entries", 2
    )
    # The same application: the full device has two keys as well.
    assert proj.set_secure_commissioning(device, True) is True
    assert _table(proj, node)[0] == 2
    assert shared in _senders(proj, co_id)


def test_a_refused_deactivation_is_not_followed_by_what_waits_for_it(
    proj: ProjectService, full: tuple[int, int, int]
) -> None:
    node = _device_of(proj, full[2]).node_id
    device = proj.find_device_by_node_id(node)
    assert device is not None
    refused: list[str] = []
    proj.set_programming_guard(
        lambda n: "busy" if n in (None, node) else None, refused.append
    )
    then: list[str] = []
    plugin = _plugin(proj)
    plugin._deactivate_secure_commissioning(  # pyright: ignore[reportPrivateUsage]
        device, lambda: then.append("download")
    )
    assert refused == ["busy"] and not then
    proj.set_programming_guard(lambda _node: None)
    plugin._deactivate_secure_commissioning(  # pyright: ignore[reportPrivateUsage]
        device, lambda: then.append("download")
    )
    assert then == ["download"]


# -- Security mode ------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["Auto", "On"])
def test_securing_a_group_address_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    _receiver, shared, co_id = full
    proj.set_group_address_security(shared, "Off")
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    _refused_then_made(
        proj, full, lambda: proj.set_group_address_security(shared, mode), monkeypatch
    )


def _forced_range(proj: ProjectService, ga_id: int) -> int:
    """The middle group of the address, forcing its addresses into the clear."""
    for main in proj.get_group_range_tree():
        for middle in main.children:
            if any(ga.id == ga_id for ga in middle.group_addresses):
                proj.set_group_range_security(middle.id, "Off")
                return middle.id
    raise AssertionError("no middle group")


@pytest.mark.parametrize("mode", ["Auto", "On"])
def test_securing_a_group_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    _receiver, shared, co_id = full
    range_id = _forced_range(proj, shared)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    _refused_then_made(
        proj, full, lambda: proj.set_group_range_security(range_id, mode), monkeypatch
    )


def test_importing_group_addresses_that_secures_one_is_refused(
    proj: ProjectService, full: tuple[int, int, int], tmp_path: Path
) -> None:
    receiver, shared, co_id = full
    proj.set_group_address_security(shared, "Off")
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    address = next(ga.address for ga in proj.group_addresses if ga.id == shared)
    main, middle, _ = address.split("/")
    start = (int(main) << 11) | (int(middle) << 8)
    source = tmp_path / "addresses.xml"
    source.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        f'<GroupRange Name="M" RangeStart="{int(main) << 11}" '
        f'RangeEnd="{(int(main) << 11) + 2047}">'
        f'<GroupRange Name="N" RangeStart="{start}" RangeEnd="{start + 255}">'
        f'<GroupAddress Name="Shared" Address="{address}" Security="On" />'
        "</GroupRange></GroupRange></GroupAddress-Export>",
        encoding="utf-8",
    )
    history = proj.history()
    with pytest.raises(ValueError, match="The security tables of "):
        proj.import_group_addresses(source)
    assert proj.history() == history
    _program(proj, receiver).max_security_individual_address_entries = 2
    proj.import_group_addresses(source)
    assert _table(proj, receiver) == (2, 2)


# -- tables that are too large already ----------------------------------------------------------


def test_a_table_too_large_already_is_an_obstacle_only_when_it_grows(
    proj: ProjectService, full: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, shared, co_id = full
    program = _program(proj, receiver)
    monkeypatch.setattr(program, "max_security_individual_address_entries", 2)
    monkeypatch.setattr(program, "max_security_group_key_table_entries", 1)
    assert _table(proj, receiver) == (2, 1)
    # Its two keys are one too many, but the link brings it only a sender. The other device
    # gets its first key.
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert _table(proj, receiver) == (2, 2)
    # Neither does another mode of a secured address or one more listening object.
    told = _refusals(proj)
    proj.set_group_address_security(shared, "On")
    assert not told and _table(proj, receiver) == (2, 2)
    monkeypatch.setattr(program, "max_security_individual_address_entries", 1)
    device = proj.find_device_by_node_id(receiver)
    assert device is not None
    listening = next(
        co.db_id
        for co in device.get_visible_com_objects()
        if co.db_id is not None and not proj.get_links_for_com_object(co.db_id)
    )
    assert proj.link_com_object_to_ga(listening, shared) is not None
    assert _table(proj, receiver) == (2, 2)


# -- tunnels ------------------------------------------------------------------------------------


def test_the_tunnel_of_an_interface_takes_a_place(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The download writes the tunnels of a secured interface into the table of senders."""
    _interface_node, peer = _interface(proj)
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    # The push-button stands in for a KNX IP Secure device.
    session = proj._svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    session.info["security_context"].is_tunnel = lambda *_args: True
    sizes = proj._svc.security_table_sizes(pid, [peer])  # pyright: ignore[reportPrivateUsage]
    assert sizes == {peer: (1, 1)}
    monkeypatch.setattr(
        _program(proj, peer), "max_security_individual_address_entries", 1
    )
    sender = proj.clone_device(peer)[0]
    device = proj.find_device_by_node_id(sender)
    assert device is not None
    proj.set_secure_commissioning(device, True)
    (shared,) = [ga.id for ga in proj.group_addresses if ga.name == "Shared"]
    reasons: list[str] = []
    co_id = _output(proj, sender).db_id
    assert proj.link_com_object_to_ga(co_id, shared, on_refused=reasons.append) is None
    assert reasons and reasons[0].startswith("The security tables of ")


def test_assigning_a_group_address_to_a_tunnel_is_refused(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tunnel becomes a sender on it, which each device linked to it has to know."""
    with_tunnels(monkeypatch)
    interface, peer = _interface(proj)
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    # The push-button stands in for a KNX IP Secure device.
    session = proj._svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    session.info["security_context"].is_tunnel = lambda *_args: True
    sender = proj.clone_device(peer)[0]
    device = proj.find_device_by_node_id(sender)
    assert device is not None
    proj.set_secure_commissioning(device, True)
    (shared,) = [ga.id for ga in proj.group_addresses if ga.name == "Shared"]
    assert proj.link_com_object_to_ga(_output(proj, sender).db_id, shared) is not None

    def sizes() -> tuple[int, int]:
        return proj._svc.security_table_sizes(pid, [peer])[peer]  # pyright: ignore[reportPrivateUsage]

    def change(**change: list[int]) -> set[int] | None:
        return proj.change_bus_interface_group_addresses(interface, "BI-1", **change)

    assert sizes() == (1, 2)
    program = _program(proj, peer)
    monkeypatch.setattr(program, "max_security_individual_address_entries", 1)
    # Taking it away needs no room.
    assert change(remove=[shared]) is not None
    assert sizes() == (1, 1)

    history, told = proj.history(), _refusals(proj)
    assert change(add=[shared]) is None
    full = proj.find_device_by_node_id(peer)
    assert full is not None
    assert told == [
        S.SECURE_TABLES_NO_ROOM.format(
            device=f"{full.individual_address} {full.display_name}"
        )
    ]
    assert proj.history() == history and sizes() == (1, 1)

    monkeypatch.setattr(program, "max_security_individual_address_entries", 2)
    assert change(add=[shared]) is not None
    assert len(told) == 1 and sizes() == (1, 2)


# -- copies -------------------------------------------------------------------------------------


@pytest.fixture
def source(proj: ProjectService, full: tuple[int, int, int]) -> int:
    """The other device: it sends on the address the full device listens to (which then has two
    senders, as many as it can hold) and listens to an address of its own with the same
    object, and with another one."""
    receiver, shared, co_id = full
    _program(proj, receiver).max_security_individual_address_entries = 2
    own, other = _addresses(proj, "Own", "Other")
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert proj.link_com_object_to_ga(co_id, own) is not None
    device = _device_of(proj, co_id)
    listening = next(
        co.db_id
        for co in device.get_visible_com_objects()
        if co.db_id not in (None, co_id)
        and not (co.flags.transmit or co.flags.read or co.flags.read_on_init)
    )
    assert proj.link_com_object_to_ga(listening, other) is not None
    assert _table(proj, receiver) == (2, 2)
    return device.node_id


def _segment(proj: ProjectService, node_id: int) -> int:
    return proj.device_segments()[node_id]


def _links(proj: ProjectService, node_id: int) -> dict[str, list[str]]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    names = {ga.id: ga.name for ga in proj.group_addresses}
    return {
        co.id: [names[link.group_address_id] for link in links]
        for co in device.com_objects
        if co.db_id is not None and (links := proj.get_links_for_com_object(co.db_id))
    }


def _keep(count: int = 1) -> PasteOptions:
    return PasteOptions(count=count, group_addresses=GroupAddressCopy.KEEP)


def _create_new() -> PasteOptions:
    return PasteOptions(group_addresses=GroupAddressCopy.CREATE_NEW, target_range="3/1")


def _state(proj: ProjectService) -> tuple[Any, ...]:
    """What a refused copy leaves as it was."""
    return (
        proj.history(),
        {device.node_id: _links(proj, device.node_id) for device in proj.devices},
        [(ga.id, ga.address, ga.security_mode) for ga in proj.group_addresses],
        [main.id for main in proj.get_group_range_tree()],
    )


def _full_text(proj: ProjectService, node_id: int) -> str:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return (
        f"The security tables of {device.individual_address} {device.display_name} "
        "have no room for this change."
    )


@pytest.mark.parametrize("count", [1, 2])
def test_a_paste_that_does_not_fit_is_refused_as_a_whole(
    proj: ProjectService, full: tuple[int, int, int], source: int, count: int
) -> None:
    """Also when only the second copy has no room."""
    program = _program(proj, full[0])
    program.max_security_individual_address_entries = 1 + count
    before = _state(proj)
    target = PasteTarget("segment", _segment(proj, source))
    with pytest.raises(SecurityTablesFull) as refused:
        proj.paste("device", [source], target, _keep(count))
    assert str(refused.value) == _full_text(proj, full[0])
    assert _state(proj) == before
    assert proj.undo() and proj.redo()

    program.max_security_individual_address_entries = 2 + count
    copies = proj.paste("device", [source], target, _keep(count))
    assert len(copies) == count
    assert all(_links(proj, copy) == _links(proj, source) for copy in copies)
    assert len(proj.history()) == len(before[0]) + 1


def test_a_refused_paste_leaves_no_new_group(proj: ProjectService, source: int) -> None:
    """The main and middle group for the new group addresses are made first."""
    _program(proj, source).max_security_group_key_table_entries = 1
    before = _state(proj)
    target = PasteTarget("segment", _segment(proj, source))
    with pytest.raises(SecurityTablesFull):
        proj.paste("device", [source], target, _create_new())
    assert _state(proj) == before


def test_undone_steps_can_be_made_again_after_a_refused_paste(
    proj: ProjectService, source: int
) -> None:
    assert proj.create_group_address(None, "Undone") is not None
    assert proj.undo()
    before = _state(proj)
    with pytest.raises(SecurityTablesFull):
        proj.paste(
            "device", [source], PasteTarget("segment", _segment(proj, source)), _keep()
        )
    assert _state(proj) == before
    assert proj.redo()
    assert "Undone" in {ga.name for ga in proj.group_addresses}


def test_new_group_addresses_in_the_clear_need_no_room(
    proj: ProjectService, source: int
) -> None:
    """A new address gets its source's Off only once the copy is linked to it."""
    for ga in proj.group_addresses:
        proj.set_group_address_security(ga.id, "Off")
    _program(proj, source).max_security_group_key_table_entries = 1
    (copy,) = proj.paste(
        "device",
        [source],
        PasteTarget("segment", _segment(proj, source)),
        _create_new(),
    )
    assert _links(proj, copy) == _links(proj, source)


def test_a_paste_is_checked_once_it_is_complete(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copy of the secure device comes first and is alone on the new address, which counts
    as secured until the copy of the device in the clear is on it too."""
    first, plain = _secure_pair(proj)
    device = proj.find_device_by_node_id(plain)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    addresses = _addresses(proj, "One", "Two")
    for node in (first, plain):
        objects = [
            co.db_id
            for co in _device_objects(proj, node)
            if co.flags.communication and co.db_id is not None
        ]
        for co_id, ga_id in zip(objects, addresses, strict=False):
            assert proj.link_com_object_to_ga(co_id, ga_id) is not None
    assert _table(proj, first) == (0, 0)
    monkeypatch.setattr(
        _program(proj, first), "max_security_group_key_table_entries", 1
    )
    target = PasteTarget("segment", _segment(proj, first))
    copies = proj.paste("device", [first, plain], target, _create_new())
    for copy, node in zip(copies, (first, plain), strict=True):
        assert _links(proj, copy) == _links(proj, node)
        assert _table(proj, copy) == (0, 0)
    # Alone, the copy of the secure device would be on two secured addresses. It is gone then,
    # so its address would tell nothing.
    secure = proj.find_device_by_node_id(first)
    assert secure is not None
    with pytest.raises(SecurityTablesFull) as refused:
        proj.paste("device", [first], target, _create_new())
    assert str(refused.value) == (
        f"The copy “{secure.display_name}” needs larger security tables than its"
        " application allows."
    )


def test_the_dialog_and_extended_copy_tell_why_nothing_was_copied(
    proj: ProjectService, full: tuple[int, int, int], source: int
) -> None:
    plugin = _plugin(proj)
    before, text = _state(proj), _full_text(proj, full[0])
    target = PasteTarget("segment", _segment(proj, source))
    assert (
        plugin._paste("device", [source], target, _keep())  # pyright: ignore[reportPrivateUsage]
        == text
    )
    options = ExtendedCopyOptions(source=SourceKind.DEVICES)
    assert plugin.tools_extended_copy([source], options) == (0, [text])
    assert _state(proj) == before


def test_a_duplicate_that_does_not_fit_is_refused(
    proj: ProjectService, full: tuple[int, int, int], source: int
) -> None:
    before, told = _state(proj), _refusals(proj)
    assert proj.clone_device(source, include_links=True) == []
    assert told == [_full_text(proj, full[0])] and _state(proj) == before
    # Without its links it takes no room.
    assert len(proj.clone_device(source)) == 1
    _program(proj, full[0]).max_security_individual_address_entries = 3
    (copy,) = proj.clone_device(source, include_links=True)
    assert _links(proj, copy) == _links(proj, source)


def test_a_paste_counts_the_tables_only_before_and_after(
    proj: ProjectService, source: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    core, counted = proj._svc, []  # pyright: ignore[reportPrivateUsage]
    sizes = core.security_table_sizes

    def count(*args: Any, **kwargs: Any) -> dict[int, tuple[int, int]]:
        counted.append(args)
        return sizes(*args, **kwargs)

    monkeypatch.setattr(core, "security_table_sizes", count)
    target = PasteTarget("segment", _segment(proj, source))
    proj.paste("device", [source], target, _create_new())
    assert len(counted) == 2


# -- a place or an address given later ----------------------------------------------------------


@pytest.fixture
def waiting(proj: ProjectService, full: tuple[int, int, int]) -> int:
    """A secure device on no line, sending on the address the full device listens to: without an
    individual address it is no sender in any table yet."""
    receiver, shared, co_id = full
    node = _device_of(proj, co_id).node_id
    proj.unlink_device(node)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert _table(proj, receiver) == (2, 1)
    return node


def _address(proj: ProjectService, node_id: int) -> str:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device.individual_address


def _set_address(proj: ProjectService, node_id: int, address: str) -> bool:
    return proj.set_device_individual_address(node_id, _address(proj, node_id), address)


def test_an_address_that_makes_a_device_a_sender_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    waiting: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: list[bool] = []

    def step() -> None:
        made.append(_set_address(proj, waiting, "1.1.77"))

    _refused_then_made(proj, full, step, monkeypatch)
    # Over MCP the refusal is an error.
    assert made == [False, True]
    assert _address(proj, waiting) == "1.1.77"


def test_a_parked_device_gets_no_number_without_room(
    proj: ProjectService, full: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is on its line, but only its number makes it a sender."""
    receiver, shared, co_id = full
    node = _device_of(proj, co_id).node_id
    proj.park_device(node)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert _table(proj, receiver) == (2, 1)
    _refused_then_made(
        proj, full, lambda: _set_address(proj, node, "1.1.77"), monkeypatch
    )


def test_putting_a_device_on_a_line_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    waiting: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    segment = _segment(proj, full[0])
    _refused_then_made(
        proj,
        full,
        lambda: proj.move_device_to_segment(waiting, segment),
        monkeypatch,
    )
    assert _segment(proj, waiting) == segment


def test_a_copy_without_a_line_gets_none_without_room(
    proj: ProjectService, full: tuple[int, int, int], source: int
) -> None:
    """Pasted into a building part, the copy keeps its links and is no sender yet."""
    house = proj.create_space(None, "Building", "House")
    space = proj.create_space(house, "Room", "Kitchen")
    assert space is not None
    (copy,) = proj.paste("device", [source], PasteTarget("space", space), _keep())
    assert _links(proj, copy) == _links(proj, source) and not _address(proj, copy)
    before, told = _state(proj), _refusals(proj)
    proj.move_device_to_segment(copy, _segment(proj, source))
    assert not _set_address(proj, copy, "1.1.77")
    assert told == [_full_text(proj, full[0])] * 2 and _state(proj) == before
    _program(proj, full[0]).max_security_individual_address_entries = 3
    proj.move_device_to_segment(copy, _segment(proj, source))
    assert len(told) == 2 and _address(proj, copy)


def test_a_place_is_refused_for_the_tables_of_the_device_itself(
    proj: ProjectService, full: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """On no line it has no keys for the addresses that are secured per domain."""
    receiver, _shared, _co_id = full
    segment = _segment(proj, receiver)
    proj.unlink_device(receiver)
    monkeypatch.setattr(
        _program(proj, receiver), "max_security_group_key_table_entries", 1
    )
    name = _device_name(proj, receiver)
    before, told = _state(proj), _refusals(proj)
    proj.move_device_to_segment(receiver, segment)
    assert told == [f"The security tables of - {name} have no room for this change."]
    assert _state(proj) == before and receiver not in proj.device_segments()


def _device_name(proj: ProjectService, node_id: int) -> str:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device.display_name


def _separated(proj: ProjectService, full: tuple[int, int, int]) -> dict[str, int]:
    """The other device sends on the address the full device listens to, but on a line of another
    area, whose main line has a device in the clear on the address: what is secured below does
    not get past it."""
    receiver, shared, co_id = full
    proj.create_area(2, "Two", "MT-0")
    area = next(a for a in proj.get_areas() if a.area_number == 2)
    main = next(ln for ln in proj.get_lines(area.id) if ln.line_number == 0)
    line = proj.create_line(area.id, 1, "Below", "MT-0")
    assert line is not None and main.main_segment_id is not None
    sub = proj.add_segment(main.id, "Sub", "MT-0")
    assert sub is not None
    plain = proj.clone_device(receiver)[0]
    device = proj.find_device_by_node_id(plain)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    proj.move_device_to_segment(plain, main.main_segment_id)
    listening = next(
        co.db_id
        for co in _device_objects(proj, plain)
        if co.db_id is not None
        and not (co.flags.transmit or co.flags.read or co.flags.read_on_init)
    )
    assert proj.link_com_object_to_ga(listening, shared) is not None
    node = _device_of(proj, co_id).node_id
    below = proj.find_line(line)
    assert below is not None and below.main_segment_id is not None
    proj.move_device_to_segment(node, below.main_segment_id)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert _table(proj, receiver) == (2, 1)
    home = next(a for a in proj.get_areas() if a.area_number == 1)
    return {
        "sender": node,
        "main": main.id,
        "line": line,
        "segment": sub,
        "home": home.id,
    }


@pytest.fixture
def separated(proj: ProjectService, full: tuple[int, int, int]) -> dict[str, int]:
    return _separated(proj, full)


def test_moving_a_line_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    separated: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _refused_then_made(
        proj,
        full,
        lambda: proj.move_line(separated["line"], separated["home"]),
        monkeypatch,
    )


def test_moving_a_segment_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    separated: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj.move_device_to_segment(separated["sender"], separated["segment"])
    line = next(
        ln.id for ln in proj.get_lines(separated["home"]) if ln.line_number == 1
    )
    _refused_then_made(
        proj,
        full,
        lambda: proj.move_segment(separated["segment"], line),
        monkeypatch,
    )


def test_renumbering_a_main_line_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    separated: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As a line beside them it no longer is between the two devices."""
    _refused_then_made(
        proj,
        full,
        lambda: proj.set_element_address("line", separated["main"], "5"),
        monkeypatch,
    )


def test_a_device_is_moved_while_a_table_too_large_does_not_grow(
    proj: ProjectService, full: tuple[int, int, int], source: int
) -> None:
    receiver = full[0]
    _program(proj, receiver).max_security_individual_address_entries = 1
    told = _refusals(proj)
    assert _set_address(proj, source, "1.1.77")
    line = next(ln.id for a in proj.get_areas() for ln in proj.get_lines(a.id))
    segment = proj.add_segment(line)
    assert segment is not None
    proj.move_device_to_segment(source, segment)
    assert not told and _segment(proj, source) == segment
    # Taking it off its line is never refused, and neither is another one in its place.
    proj.unlink_device(source)
    assert _table(proj, receiver) == (2, 1)
    assert proj.undo() and _table(proj, receiver) == (2, 2)
    proj.park_device(source)
    assert not told


def test_a_wrong_address_is_refused_for_what_is_wrong_with_it(
    proj: ProjectService, waiting: int, full: tuple[int, int, int]
) -> None:
    taken = _address(proj, full[0])
    told = _refusals(proj)
    for address in (taken, "9.9.1", "none"):
        assert not _set_address(proj, waiting, address)
    assert len(told) == 3 and not any("security tables" in text for text in told)


def test_a_cut_device_stays_on_the_clipboard_when_it_cannot_go_there(
    proj: ProjectService, full: tuple[int, int, int], waiting: int
) -> None:
    """The dialog takes it off the clipboard only without a reason."""
    told, before = _refusals(proj), _state(proj)
    target = PasteTarget("segment", _segment(proj, full[0]))
    assert proj.move_pasted("device", [waiting], target) == _full_text(proj, full[0])
    # The dialog tells it.
    assert not told and _state(proj) == before
    _program(proj, full[0]).max_security_individual_address_entries = 2
    assert proj.move_pasted("device", [waiting], target) is None
    assert _address(proj, waiting)


def test_a_project_without_secure_devices_counts_no_tables(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = proj.devices[0].node_id
    segment = _segment(proj, node)
    proj.unlink_device(node)

    def count(*_args: Any, **_kwargs: Any) -> dict[int, tuple[int, int]]:
        raise AssertionError("counted")

    monkeypatch.setattr(proj._svc, "security_table_sizes", count)  # pyright: ignore[reportPrivateUsage]
    proj.move_device_to_segment(node, segment)
    assert _address(proj, node)


def test_another_number_on_the_line_needs_no_count(
    proj: ProjectService, source: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shift Addresses gives many devices one. 0 is the number of a line's coupler, which can
    change what is secured where."""
    core, counted = proj._svc, []  # pyright: ignore[reportPrivateUsage]
    sizes = core.security_table_sizes

    def count(*args: Any, **kwargs: Any) -> dict[int, tuple[int, int]]:
        counted.append(args)
        return sizes(*args, **kwargs)

    monkeypatch.setattr(core, "security_table_sizes", count)
    assert _set_address(proj, source, "1.1.77")
    assert _set_address(proj, source, "1.1.78")
    assert not counted
    assert _set_address(proj, source, "1.1.0")
    assert len(counted) == 2
    assert _set_address(proj, source, "1.1.77")
    assert len(counted) == 4


def _rows(proj: ProjectService) -> list[object]:
    """The rows of the devices with their places, all read already."""
    from xknxeditor.proj.models import Device

    session = proj._svc._state(proj._pid or "").session  # pyright: ignore[reportPrivateUsage]
    rows: list[object] = []
    for row in session.query(Device):
        segment = row.segment
        rows += [row, segment]
        if segment is not None:
            rows += [segment.line, segment.line.area]
    return rows


@pytest.mark.parametrize("by", ["address", "segment"])
def test_a_new_place_counts_while_the_rows_are_in_use(
    proj: ProjectService, full: tuple[int, int, int], waiting: int, by: str
) -> None:
    """A row that is still held remembers its old place unless it is told."""
    told, rows = _refusals(proj), _rows(proj)
    if by == "address":
        assert not _set_address(proj, waiting, "1.1.77")
    else:
        proj.move_device_to_segment(waiting, _segment(proj, full[0]))
    assert told == [_full_text(proj, full[0])] and rows


@pytest.mark.parametrize("kind", ["line", "segment"])
def test_a_tried_move_gives_the_addresses_of_the_move(
    proj: ProjectService, separated: dict[str, int], kind: str
) -> None:
    """Its undo too, also while the rows are in use."""
    from xknxeditor.proj.core.service import (
        _individual_address,  # pyright: ignore[reportPrivateUsage]
    )
    from xknxeditor.proj.models import Device

    core, pid = proj._svc, proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    session = core._state(pid).session  # pyright: ignore[reportPrivateUsage]

    def addresses() -> dict[int, int | None]:
        return {row.id: _individual_address(row) for row in session.query(Device)}

    def tried(step: Callable[[], object]) -> dict[int, int | None]:
        rows = _rows(proj)
        with core.trial(pid):
            step()
            result = addresses()
        assert rows
        return result

    def move() -> None:
        if kind == "line":
            core.move_line(pid, separated["line"], separated["home"])
        else:
            core.move_segment(pid, separated["segment"], home)

    home = next(
        ln.id for ln in proj.get_lines(separated["home"]) if ln.line_number == 1
    )
    if kind == "segment":
        proj.move_device_to_segment(separated["sender"], separated["segment"])
    before, new = addresses(), tried(move)
    move()
    assert new == addresses() != before
    assert tried(lambda: core.undo(pid)) == before


def test_devices_with_the_same_address_are_told_apart_with_a_count(
    proj: ProjectService, full: tuple[int, int, int], source: int
) -> None:
    """An imported project can have them. They take one place in the table, and two once one of
    them gets another number."""
    from xknxeditor.proj.models import Device

    receiver = full[0]
    first = next(
        device.node_id
        for device in proj.devices
        if device.node_id not in (receiver, source)
    )
    session = proj._svc._state(proj._pid or "").session  # pyright: ignore[reportPrivateUsage]
    session.get_one(Device, source).address = session.get_one(Device, first).address
    session.commit()
    proj._bump()  # pyright: ignore[reportPrivateUsage]
    assert _address(proj, source) == _address(proj, first)
    assert _table(proj, receiver) == (2, 1)
    _program(proj, receiver).max_security_individual_address_entries = 1
    told = _refusals(proj)
    assert not _set_address(proj, source, "1.1.77")
    assert told == [_full_text(proj, receiver)]
    _program(proj, receiver).max_security_individual_address_entries = 2
    assert _set_address(proj, source, "1.1.77")
    assert _table(proj, receiver) == (2, 2)


# -- a replaced device --------------------------------------------------------------------------


def _replaceable(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, int, int]:
    """A secure device with room for one group key, listening to two group addresses with an
    object each; the device that keeps the second one in the clear; and a secure one to replace
    it with."""
    template, receiver = _secure_pair(proj)
    (plain,) = proj.clone_device(template)
    device = proj.find_device_by_node_id(plain)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    one, two = _addresses(proj, "One", "Two")
    objects = [
        co.db_id
        for co in _device_objects(proj, receiver)
        if co.flags.communication and co.db_id is not None
    ]
    for co_id, ga_id in zip(objects, (one, two), strict=False):
        assert proj.link_com_object_to_ga(co_id, ga_id) is not None
    assert proj.link_com_object_to_ga(_output(proj, plain).db_id, two) is not None
    monkeypatch.setattr(
        _program(proj, receiver), "max_security_group_key_table_entries", 1
    )
    assert _table(proj, receiver) == (1, 0)
    return receiver, plain, template


@pytest.fixture
def replaceable(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, int, int]:
    return _replaceable(proj, monkeypatch)


def test_a_replacement_that_secures_an_address_is_refused(
    proj: ProjectService, replaceable: tuple[int, int, int]
) -> None:
    """With the secure device in the place of the one in the clear, the receiver needs the key
    of the second address too."""
    receiver, plain, template = replaceable
    address = _address(proj, plain)
    assert proj.create_group_address(None, "Undone") is not None
    assert proj.undo()
    before, told = _state(proj), _refusals(proj)
    replace_device = _plugin(proj).tools_replace_device
    assert replace_device(plain, template) == (0, [_full_text(proj, receiver)])
    assert _state(proj) == before and _table(proj, receiver) == (1, 0)
    assert _address(proj, plain) == address
    # The window tells it, no message besides.
    assert not told
    assert proj.redo() and proj.undo()

    _program(proj, receiver).max_security_group_key_table_entries = 2
    assert replace_device(plain, template) == (1, [])
    assert _table(proj, receiver) == (2, 1)
    assert proj.undo() and _state(proj)[1:] == before[1:]


def _on_both(proj: ProjectService, node_id: int) -> None:
    """Link the device to the first address as well, with an object of its own."""
    (one,) = [ga.id for ga in proj.group_addresses if ga.name == "One"]
    free = next(
        co.db_id
        for co in _device_objects(proj, node_id)
        if co.db_id is not None and not proj.get_links_for_com_object(co.db_id)
    )
    assert proj.link_com_object_to_ga(free, one) is not None


def test_a_replacement_is_refused_for_its_own_tables(
    proj: ProjectService, replaceable: tuple[int, int, int]
) -> None:
    """The device in the clear needed no key."""
    receiver, plain, template = replaceable
    _on_both(proj, plain)
    proj.remove_device(receiver)
    name, before = _device_name(proj, plain), _state(proj)
    assert _plugin(proj).tools_replace_device(plain, template) == (
        0,
        [S.SECURE_TABLES_COPY_NO_ROOM.format(device=name)],
    )
    assert _state(proj) == before


def _too_large(proj: ProjectService, plain: int) -> None:
    """Commission the device securely with two keys, one more than there is room for."""
    _on_both(proj, plain)
    program = _program(proj, plain)
    program.max_security_group_key_table_entries = 2
    device = proj.find_device_by_node_id(plain)
    assert device is not None
    assert proj.set_secure_commissioning(device, True)
    program.max_security_group_key_table_entries = 1
    assert _table(proj, plain)[0] == 2


def test_a_device_with_a_table_too_large_already_can_be_replaced(
    proj: ProjectService, replaceable: tuple[int, int, int]
) -> None:
    """The table of the new device is as large as that of the old one."""
    _receiver, plain, template = replaceable
    _too_large(proj, plain)
    known = {device.node_id for device in proj.devices}
    assert _plugin(proj).tools_replace_device(plain, template) == (2, [])
    (new,) = {device.node_id for device in proj.devices} - known
    assert _table(proj, new)[0] == 2
    # No worse than before, so there is nothing to tell.
    assert S.SECURE_TABLES_TOO_SMALL not in str(proj.take_notices())


def test_a_replacement_with_room_for_less_is_refused(
    proj: ProjectService,
    replaceable: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The table of the old device was not too large, its application allows more."""
    from editor_gui.plugins.project.service_mixins import security

    _receiver, plain, template = replaceable
    _too_large(proj, plain)
    limits = security._limits  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(
        security,
        "_limits",
        lambda device: (2, 0) if device.node_id == plain else limits(device),
    )
    name, before = _device_name(proj, plain), _state(proj)
    assert _plugin(proj).tools_replace_device(plain, template) == (
        0,
        [S.SECURE_TABLES_COPY_NO_ROOM.format(device=name)],
    )
    assert _state(proj) == before


def test_a_replaced_sender_keeps_its_place_in_a_full_table(
    proj: ProjectService, full: tuple[int, int, int]
) -> None:
    receiver, _shared, co_id = full
    template = _device_of(proj, co_id).node_id
    (sender,) = {device.node_id for device in proj.devices} - {receiver, template}
    assert _plugin(proj).tools_replace_device(sender, template) == (1, [])
    assert _table(proj, receiver) == (2, 1)


# -- a new coupler ------------------------------------------------------------------------------

_COUPLER = "M-0001_H-1-1_HP-0001-01-0001"


def _couplers(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, program: str | None = None
) -> None:
    """The catalog lists the hardware ``program`` (None: every one) as a coupler that can be a
    Security Proxy. On a main segment only the device numbered 0 counts as its coupler."""
    catalog = proj._catalog  # pyright: ignore[reportPrivateUsage]
    media, roles = catalog.program_media, catalog.program_roles
    capabilities = catalog.coupler_capabilities

    def is_one(ref: str) -> bool:
        return program in (None, ref)

    monkeypatch.setattr(
        catalog,
        "program_media",
        lambda ref: ({"MT-0"}, True) if is_one(ref) else media(ref),
    )
    monkeypatch.setattr(
        catalog,
        "program_roles",
        lambda refs: (
            roles([ref for ref in refs if not is_one(ref)])
            | {ref: (True, "MV-0912") for ref in refs if is_one(ref)}
        ),
    )
    monkeypatch.setattr(
        catalog,
        "coupler_capabilities",
        lambda ref: {"SecurityProxy"} if is_one(ref) else capabilities(ref),
    )
    proj._bump()  # pyright: ignore[reportPrivateUsage]


def _main_segment(proj: ProjectService, line_id: int) -> int:
    line = proj.find_line(line_id)
    assert line is not None and line.main_segment_id is not None
    return line.main_segment_id


def _add_coupler(
    proj: ProjectService, like: int, segment: int, *, secure: bool = True, **place: Any
) -> int | None:
    """Add a coupler, which has the application of the device ``like``."""
    device = proj.find_device_by_node_id(like)
    assert device is not None
    row = next(
        row
        for row in proj._svc.devices(proj._pid or "")  # pyright: ignore[reportPrivateUsage]
        if row.id == like
    )
    return proj.add_device(
        row.product_ref_id,
        _COUPLER,
        "Coupler",
        device.app,
        segment_id=segment,
        secure_commissioning=secure,
        **place,
    )


def test_a_new_coupler_that_becomes_a_sender_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    separated: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The area without a coupler has the address in the clear. Its new coupler translates it
    for the full device, without a link of its own."""
    _couplers(proj, monkeypatch, _COUPLER)
    segment = _main_segment(proj, separated["main"])
    made: list[int | None] = []
    _refused_then_made(
        proj,
        full,
        lambda: made.append(_add_coupler(proj, full[0], segment)),
        monkeypatch,
    )
    refused, coupler = made
    assert refused is None and coupler is not None
    assert _address(proj, coupler) == "2.0.0"


def test_a_new_coupler_in_the_clear_that_lets_another_one_send_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    separated: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It joins the area with the backbone, where the address then is in the clear too: the
    coupler of the full device's line has to translate it from now on."""
    _couplers(proj, monkeypatch, _COUPLER)
    receiver = full[0]
    assert _add_coupler(proj, receiver, _segment(proj, receiver)) is not None
    assert _table(proj, receiver) == (2, 1)
    segment = _main_segment(proj, separated["main"])
    _refused_then_made(
        proj,
        full,
        lambda: _add_coupler(proj, receiver, segment, secure=False),
        monkeypatch,
    )


def test_a_new_segment_coupler_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    separated: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sub-segment is fed by the coupler on it, whatever its number."""
    receiver, shared, _co_id = full
    _couplers(proj, monkeypatch, _COUPLER)
    (listener,) = {
        link.device_id
        for link in proj.device_links()
        if link.group_address_id == shared
    } - {receiver, separated["sender"]}
    proj.unlink_device(separated["sender"])
    proj.move_device_to_segment(listener, separated["segment"])
    assert _table(proj, receiver) == (2, 1)
    _refused_then_made(
        proj,
        full,
        lambda: _add_coupler(proj, receiver, separated["segment"], address=9),
        monkeypatch,
    )


@pytest.mark.parametrize("links", [False, True])
@pytest.mark.parametrize("count", [1, 2])
def test_a_duplicated_coupler_that_becomes_a_sender_is_refused(
    proj: ProjectService,
    full: tuple[int, int, int],
    separated: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
    links: bool,
    count: int,
) -> None:
    """As a whole, and told once: a second copy is no coupler of the area."""
    _couplers(proj, monkeypatch, _COUPLER)
    segment = _main_segment(proj, separated["main"])
    source = _add_coupler(proj, full[0], segment, unassigned=True)
    assert source is not None
    copies: list[list[int]] = []
    _refused_then_made(
        proj,
        full,
        lambda: copies.append(
            proj.clone_device(source, count, include_links=links, segment_id=segment)
        ),
        monkeypatch,
    )
    assert [len(made) for made in copies] == [0, count]


def test_a_new_coupler_is_no_obstacle_for_a_table_that_does_not_grow(
    proj: ProjectService,
    full: tuple[int, int, int],
    separated: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The full device has a key too many already. The coupler of the other device's line sends
    to that one, not to it."""
    receiver = full[0]
    _couplers(proj, monkeypatch, _COUPLER)
    monkeypatch.setattr(
        _program(proj, receiver), "max_security_group_key_table_entries", 1
    )
    assert _table(proj, receiver) == (2, 1)
    assert _table(proj, separated["sender"]) == (1, 0)
    told = _refusals(proj)
    segment = _main_segment(proj, separated["line"])
    assert _add_coupler(proj, receiver, segment) is not None
    assert not told and _table(proj, receiver) == (2, 1)
    assert _table(proj, separated["sender"]) == (1, 1)


def test_only_a_new_device_that_can_feed_a_segment_is_counted(
    proj: ProjectService, source: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recover adds many devices one by one."""
    _couplers(proj, monkeypatch, _COUPLER)
    segment = _segment(proj, source)
    core, counted = proj._svc, []  # pyright: ignore[reportPrivateUsage]
    sizes = core.security_table_sizes

    def count(*args: Any, **kwargs: Any) -> dict[int, tuple[int, int]]:
        counted.append(args)
        return sizes(*args, **kwargs)

    monkeypatch.setattr(core, "security_table_sizes", count)
    device = proj.find_device_by_node_id(source)
    assert device is not None
    row = next(r for r in core.devices(proj._pid or "") if r.id == source)  # pyright: ignore[reportPrivateUsage]
    assert proj.add_device(
        row.product_ref_id,
        row.hardware2program_ref_id,
        "Button",
        device.app,
        segment_id=segment,
    )
    assert not counted
    assert _add_coupler(proj, source, segment) is not None
    assert len(counted) == 2


# -- what is asked for ---------------------------------------------------------------------------


def test_only_the_limits_of_tables_that_grow_are_read(
    proj: ProjectService, full: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first time, they are read from the product's file."""
    from editor_gui.plugins.project.service_mixins import security

    (unlinked,) = _addresses(proj, "Unlinked")
    read: list[int] = []
    limits = security._limits  # pyright: ignore[reportPrivateUsage]

    def limits_of(device: Any) -> tuple[int, int]:
        read.append(device.node_id)
        return limits(device)

    monkeypatch.setattr(security, "_limits", limits_of)
    proj.set_group_address_security(unlinked, "On")
    told = _refusals(proj)
    proj.set_group_address_security(full[1], "On")
    assert not read and not told
    proj.set_group_address_security(full[1], "Off")
    proj.set_group_address_security(full[1], "Auto")
    assert full[0] in read and not told
    # Not on that group address, nor on another one it shares an object with.
    assert _device_of(proj, full[2]).node_id not in read


def test_a_link_far_from_the_limits_needs_no_count(
    proj: ProjectService, full: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, shared, co_id = full
    counted: list[object] = []
    core = proj._svc  # pyright: ignore[reportPrivateUsage]
    sizes = core.security_table_sizes

    def count(*args: Any, **kwargs: Any) -> dict[int, tuple[int, int]]:
        counted.append(args)
        return sizes(*args, **kwargs)

    monkeypatch.setattr(core, "security_table_sizes", count)
    program = _program(proj, receiver)
    monkeypatch.setattr(program, "max_security_individual_address_entries", 100)
    monkeypatch.setattr(program, "max_security_group_key_table_entries", 100)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert not counted


# -- a pasted configuration ---------------------------------------------------------------------


def _silent_with_a_sending_copy(
    proj: ProjectService, full: tuple[int, int, int]
) -> tuple[int, int]:
    """The other device, whose object is linked to the address the full device listens to but
    cannot send, and a copy of it without links whose object can."""
    _receiver, shared, co_id = full
    target = _device_of(proj, co_id).node_id
    ref = _output(proj, target).id
    (copy,) = proj.clone_device(target)
    for name in _SENDING_FLAGS:
        proj.set_flag(_device_of(proj, co_id), ref, name, False)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    return target, copy


def test_pasted_flags_that_let_an_object_send_are_refused(
    proj: ProjectService, full: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    target, copy = _silent_with_a_sending_copy(proj, full)
    clip = proj.copy_device_config(copy)
    assert clip is not None
    ref = _output(proj, copy).id

    def sends() -> bool:
        return flags_let_send(_device_of(proj, full[2]).find_com_object(ref).flags)

    def step() -> None:
        proj.paste_device_config(target, clip)

    assert flags_let_send(_output(proj, copy).flags) and not sends()
    _refused_then_made(proj, full, step, monkeypatch)
    assert sends()


def test_a_pasted_configuration_is_checked_once_it_is_complete(
    proj: ProjectService, full: tuple[int, int, int]
) -> None:
    """With the pasted flags but its old link, the object would send to the full device."""
    receiver, _shared, co_id = full
    target, copy = _silent_with_a_sending_copy(proj, full)
    (own,) = _addresses(proj, "Own")
    assert proj.link_com_object_to_ga(_output(proj, copy).db_id, own) is not None
    clip = proj.copy_device_config(copy)
    assert clip is not None
    told, before = _refusals(proj), _table(proj, receiver)
    assert proj.paste_device_config(target, clip)[0]
    assert not told and _senders(proj, co_id) == [own]
    assert _table(proj, receiver) == before


# -- the group objects table --------------------------------------------------------------------


def _paste_objects(
    proj: ProjectService,
    node_id: int,
    copied: list[tuple[int, list[tuple[int, bool]], dict[str, bool]]],
    *,
    merge: bool = False,
) -> None:
    """Paste onto the device's objects (by row id) the links and flags copied for each."""
    from editor_gui.device import FLAG_LABELS
    from editor_gui.widgets.group_objects_widgets import (
        GroupObjectsTable,
        _CopiedObject,
    )

    plugin = _plugin(proj)
    plugin._api.tell_refused = proj._refuse_edit  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    table: Any = GroupObjectsTable.__new__(GroupObjectsTable)
    table._on_paste_links = plugin._paste_com_object_links  # pyright: ignore[reportPrivateUsage]
    table._paste_whole = plugin._paste_whole  # pyright: ignore[reportPrivateUsage]
    table._set_flag = plugin._handle_flag_change  # pyright: ignore[reportPrivateUsage]
    table._paste_merge = merge
    objects = {co.db_id: co for co in device.com_objects}
    targets = [objects[co_id] for co_id, _links, _flags in copied]
    table._selected = {co.id for co in targets}
    none = {name: False for name, _letter, _text in FLAG_LABELS}
    table._link_clipboard = [
        _CopiedObject(links=links, flags={**none, **flags})
        for _co_id, links, flags in copied
    ]
    table._paste_to_checked(device, targets)


def test_a_copied_object_that_only_listens_fits_onto_one_that_sends(
    proj: ProjectService, full: tuple[int, int, int]
) -> None:
    """In between, it would send with its old flags."""
    receiver, shared, co_id = full
    told = _refusals(proj)
    node = _device_of(proj, co_id).node_id
    _paste_objects(proj, node, [(co_id, [(shared, True)], {"communication": True})])
    assert not told and _senders(proj, co_id) == [shared]
    assert _table(proj, receiver) == (2, 1)


@pytest.mark.parametrize("merge", [False, True])
def test_pasted_group_objects_that_do_not_fit_change_nothing(
    proj: ProjectService, full: tuple[int, int, int], merge: bool
) -> None:
    """Neither the links nor the flags, of none of the objects."""
    _receiver, shared, co_id = full
    (own,) = _addresses(proj, "Own")
    device = _device_of(proj, co_id)
    other = next(
        co.db_id
        for co in device.get_visible_com_objects()
        if co.db_id not in (None, co_id)
    )
    before, told = _state(proj), _refusals(proj)
    # Setting a flag changes them in place.
    flags = [replace(co.flags) for co in device.com_objects]
    sends = {"communication": True, "transmit": True}
    copied = [
        (other, [(own, True)], {"communication": True, "write": True}),
        (co_id, [(own, False), (shared, True)], sends),
    ]
    _paste_objects(proj, device.node_id, copied, merge=merge)
    assert told == [_full_text(proj, full[0])]
    assert _state(proj) == before
    assert [co.flags for co in _device_of(proj, co_id).com_objects] == flags


# -- a device configured through a plug-in ------------------------------------------------------


def test_a_flag_of_a_plugin_object_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its flags are stored with the plug-in's data, on a way of their own."""
    from .test_powertool import current, native_project

    proj, node_id = native_project(tmp_path, monkeypatch)
    proj.setup_plugin(current(proj, node_id))
    ref = current(proj, node_id).com_objects[1].id
    proj.set_flag(current(proj, node_id), ref, "read", False)

    def sizes(_pid: str, *_args: object) -> dict[int, tuple[int, int]]:
        """One more sender while the object can be read, as its listeners would count it."""
        rows = proj._svc.devices(proj._pid or "")  # pyright: ignore[reportPrivateUsage]
        (row,) = [
            co
            for device in rows
            if device.id == node_id
            for co in device.com_objects
            if co.ref_id == ref
        ]
        return {node_id: (0, 2 if row.read_flag else 1)}

    monkeypatch.setattr(proj._svc, "security_table_sizes", sizes)  # pyright: ignore[reportPrivateUsage]
    program = _program(proj, node_id)
    monkeypatch.setattr(program, "max_security_individual_address_entries", 1)
    monkeypatch.setattr(program, "max_security_group_key_table_entries", 0)
    told, history = _refusals(proj), proj.history()
    proj.set_flag(current(proj, node_id), ref, "read", True)
    assert len(told) == 1 and proj.history() == history
    assert not current(proj, node_id).find_com_object(ref).flags.read
    monkeypatch.setattr(program, "max_security_individual_address_entries", 2)
    proj.set_flag(current(proj, node_id), ref, "read", True)
    assert len(told) == 1 and len(proj.history()) == len(history) + 1
    proj.close()


def test_a_link_over_the_last_place_for_a_group_key_is_refused(
    proj: ProjectService, full: tuple[int, int, int]
) -> None:
    """The new link counts before it is known whether the table can reach its limit."""
    receiver, _, _ = full
    program = _program(proj, receiver)
    program.max_security_individual_address_entries = 0
    program.max_security_group_key_table_entries = 2
    assert _security_table(proj, receiver) == (2, 1)
    (more,) = _addresses(proj, "More")
    co_id = _device_objects(proj, receiver)[0].db_id
    assert proj.link_com_object_to_ga(co_id, more) is None
    assert _security_table(proj, receiver) == (2, 1)
    program.max_security_group_key_table_entries = 3
    assert proj.link_com_object_to_ga(co_id, more) is not None
    assert _security_table(proj, receiver) == (3, 1)
