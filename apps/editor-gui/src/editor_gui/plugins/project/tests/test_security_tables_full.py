"""Every step that would make the security tables of a device larger than its application allows
is refused, not only a new link; a pasted device comes without the links that do not fit."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui.concurrency import raise_on_refusal
from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device
from editor_gui.plugins.project.extended_copy import ExtendedCopyOptions, SourceKind
from editor_gui.plugins.project.paste import PasteTarget
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.proj.core.paste import GroupAddressCopy, PasteOptions

from .test_bulk_undo import _interface, _plugin, _secure_pair
from .test_sending_address import (
    _addresses,
    _full_receiver,
    _output,
    _security_table,
    _senders,
)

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


def _program(proj: ProjectService, node_id: int) -> Any:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None and device.app is not None
    return device.app.program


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
    monkeypatch.setattr(device.app.program, "max_security_group_key_table_entries", 1)
    told = _refusals(proj)
    assert proj.set_secure_commissioning(device, True) is False
    assert device.individual_address in told[0]
    assert proj.secure_commissioning(device) is False
    monkeypatch.setattr(device.app.program, "max_security_group_key_table_entries", 2)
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


# -- paste --------------------------------------------------------------------------------------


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


def test_a_pasted_device_comes_without_the_links_that_do_not_fit(
    proj: ProjectService, full: tuple[int, int, int], source: int
) -> None:
    receiver = full[0]
    told: list[str] = []
    history = len(proj.history())
    (copy,) = proj.paste(
        "device",
        [source],
        PasteTarget("segment", _segment(proj, source)),
        _keep(),
        on_dropped=told.append,
    )
    # The object sends on none of its addresses then, rather than on one it listens to.
    assert sorted(_links(proj, copy).values()) == [["Other"]]
    device = proj.find_device_by_node_id(receiver)
    assert device is not None
    ((text),) = told
    assert text.startswith("2 links were not copied")
    assert f"{device.individual_address} {device.display_name}" in text
    assert _table(proj, receiver) == (2, 2)
    assert len(proj.history()) == history + 1
    assert proj.undo() and proj.redo()


def test_a_pasted_device_keeps_its_links_while_there_is_room(
    proj: ProjectService, full: tuple[int, int, int], source: int
) -> None:
    """Two copies, room for one more sender: the second one goes without."""
    _program(proj, full[0]).max_security_individual_address_entries = 3
    told: list[str] = []
    first, second = proj.paste(
        "device",
        [source],
        PasteTarget("segment", _segment(proj, source)),
        _keep(2),
        on_dropped=told.append,
    )
    assert _links(proj, first) == _links(proj, source)
    assert sorted(_links(proj, second).values()) == [["Other"]]
    assert len(told) == 1 and _table(proj, full[0]) == (2, 3)


def test_a_listening_link_that_does_not_fit_is_dropped_alone(
    proj: ProjectService, full: tuple[int, int, int], source: int
) -> None:
    """Here the copy's own table of keys has no room: the object keeps its sending link."""
    _program(proj, full[0]).max_security_individual_address_entries = 0
    _program(proj, source).max_security_group_key_table_entries = 1
    told: list[str] = []
    (copy,) = proj.paste(
        "device",
        [source],
        PasteTarget("segment", _segment(proj, source)),
        _keep(),
        on_dropped=told.append,
    )
    linked = [names for names in _links(proj, copy).values()]
    assert len(linked) == 1 and len(linked[0]) == 1
    device = proj.find_device_by_node_id(copy)
    assert device is not None
    assert len(told) == 1 and told[0].startswith("2 links were not copied")
    assert device.individual_address in told[0]


def test_new_group_addresses_in_the_clear_need_no_room(
    proj: ProjectService, source: int
) -> None:
    """A new address is set to its source's Off before the copy links it."""
    for ga in proj.group_addresses:
        proj.set_group_address_security(ga.id, "Off")
    _program(proj, source).max_security_group_key_table_entries = 1
    told: list[str] = []
    (copy,) = proj.paste(
        "device",
        [source],
        PasteTarget("segment", _segment(proj, source)),
        PasteOptions(group_addresses=GroupAddressCopy.CREATE_NEW, target_range="3/1"),
        on_dropped=told.append,
    )
    assert not told
    assert _links(proj, copy) == _links(proj, source)


def test_the_dialog_and_extended_copy_tell_the_dropped_links(
    proj: ProjectService, source: int
) -> None:
    plugin = _plugin(proj)
    text = plugin._paste(  # pyright: ignore[reportPrivateUsage]
        "device", [source], PasteTarget("segment", _segment(proj, source)), _keep()
    )
    assert text is not None and text.startswith("2 links were not copied")
    copied, errors = plugin.tools_extended_copy(
        [source], ExtendedCopyOptions(source=SourceKind.DEVICES)
    )
    assert copied == 1 and errors == [text]


def test_a_link_is_checked_against_what_the_paste_leaves(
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
    options = PasteOptions(
        group_addresses=GroupAddressCopy.CREATE_NEW, target_range="3/1"
    )
    told: list[str] = []
    target = PasteTarget("segment", _segment(proj, first))
    copies = proj.paste(
        "device", [first, plain], target, options, on_dropped=told.append
    )
    assert not told
    for copy, node in zip(copies, (first, plain), strict=True):
        assert _links(proj, copy) == _links(proj, node)
        assert _table(proj, copy) == (0, 0)
    # Alone, the copy of the secure device is left with secured addresses, one too many.
    (alone,) = proj.paste("device", [first], target, options, on_dropped=told.append)
    assert len(told) == 1 and told[0].startswith("1 link was not copied")
    assert _table(proj, alone) == (1, 0)


def test_a_duplicate_does_not_send_on_an_address_its_source_listens_to(
    proj: ProjectService, source: int
) -> None:
    refused: list[str] = []
    (copy,) = proj.clone_device(source, include_links=True, on_refused=refused.append)
    assert sorted(_links(proj, copy).values()) == [["Other"]]
    assert len(refused) == 1 and refused[0].startswith("The security tables of ")


# -- what is asked for ---------------------------------------------------------------------------


def test_only_the_applications_of_tables_that_grow_are_read(
    proj: ProjectService, full: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading the limits loads an application program, which can take seconds."""
    from xknxeditor.prod import Application

    (unlinked,) = _addresses(proj, "Unlinked")
    read: list[str] = []
    program = Application.program
    assert isinstance(program, property) and program.fget is not None
    fget = program.fget
    monkeypatch.setattr(
        Application, "program", property(lambda app: read.append(app.id) or fget(app))
    )
    proj.set_group_address_security(unlinked, "On")
    assert not read
    told = _refusals(proj)
    proj.set_group_address_security(full[1], "On")
    assert not read and not told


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


# -- the group objects table --------------------------------------------------------------------


def test_a_copied_object_is_linked_between_its_flags(
    proj: ProjectService, full: tuple[int, int, int]
) -> None:
    """An object that only listens fits onto one that sends, and with a mix of both objects'
    flags none sends in between."""
    from editor_gui.device import FLAG_LABELS
    from editor_gui.widgets.group_objects_widgets import (
        GroupObjectsTable,
        _CopiedObject,
    )

    _receiver, shared, co_id = full
    device = _device_of(proj, co_id)
    ref = _output(proj, device.node_id).id
    inner: Any = GroupObjectsTable.__new__(GroupObjectsTable)
    steps: list[object] = []

    def set_flag(_device: Any, reference: str, flag: str, value: bool) -> None:
        steps.append((flag, value))
        proj.set_flag(_device_of(proj, co_id), reference, flag, value)

    def paste_links(target: int, links: list[tuple[int, bool]], _replace: bool) -> None:
        steps.append("links")
        assert proj.replace_com_object_links(target, links)

    inner._on_paste_links = paste_links
    inner._paste_merge = False
    inner._set_flag = set_flag
    proj.set_flag(device, ref, "update", False)
    device = _device_of(proj, co_id)
    target = device.find_com_object(ref)
    flags = {name: False for name, _letter, _text in FLAG_LABELS}
    told = _refusals(proj)
    inner._apply(
        device,
        target,
        _CopiedObject(
            links=[(shared, True)],
            flags={**flags, "communication": True, "update": True},
        ),
    )
    assert not told and _senders(proj, co_id) == [shared]
    assert ("transmit", False) in steps[: steps.index("links")]
    assert steps[-1] == ("update", True) and steps[-2] == "links"


def test_links_merged_into_an_object_do_not_make_it_send_elsewhere(
    proj: ProjectService, full: tuple[int, int, int]
) -> None:
    _receiver, shared, co_id = full
    own, before = _addresses(proj, "Own", "Before")
    plugin = _plugin(proj)
    copied = [(own, False), (shared, True)]
    plugin._paste_com_object_links(co_id, copied, False)  # pyright: ignore[reportPrivateUsage]
    assert not proj.get_links_for_com_object(co_id)
    # An object that sends on an address of its own only listens to the copied ones.
    assert proj.link_com_object_to_ga(co_id, before) is not None
    plugin._paste_com_object_links(co_id, copied, False)  # pyright: ignore[reportPrivateUsage]
    assert _senders(proj, co_id) == [before]
    assert len(proj.get_links_for_com_object(co_id)) == 3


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
    monkeypatch.setattr(
        program, "max_security_individual_address_entries", 1, raising=False
    )
    monkeypatch.setattr(
        program, "max_security_group_key_table_entries", 0, raising=False
    )
    told, history = _refusals(proj), proj.history()
    proj.set_flag(current(proj, node_id), ref, "read", True)
    assert len(told) == 1 and proj.history() == history
    assert not current(proj, node_id).find_com_object(ref).flags.read
    monkeypatch.setattr(program, "max_security_individual_address_entries", 2)
    proj.set_flag(current(proj, node_id), ref, "read", True)
    assert len(told) == 1 and len(proj.history()) == len(history) + 1
    proj.close()
