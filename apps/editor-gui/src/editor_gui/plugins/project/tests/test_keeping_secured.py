"""No edit puts a secured installation in the clear without a word, loses a key or leaves a device
that cannot be loaded: secure commissioning, links, security tables, certificates, tunnels and the
project password. Tested with a real project."""

from __future__ import annotations

import base64
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.secure_commissioning import (
    SecureCommissioningDialog,
)
from editor_gui.widgets.group_objects_widgets import PasteNotes
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.object_linking import link_object_pairs
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.application_change_tunnels_support import (
    _PASSWORD,
    _Interface,
    interface,
)
from xknxeditor.app.plugins.project.tests.bulk_undo_support import (
    _interface as _tunnel_pair,
)
from xknxeditor.app.plugins.project.tests.bulk_undo_support import (
    _join_group,
    _secure_pair,
)
from xknxeditor.app.plugins.project.tests.keeping_secured_support import (
    device_without_product_data,
)
from xknxeditor.app.plugins.project.tests.security_tables_full_support import (
    _set_address,
    _table,
)
from xknxeditor.app.plugins.project.tests.sending_address_support import (
    _addresses,
    _full_receiver,
    _output,
    _TableLimits,
)
from xknxeditor.app.plugins.project.tests.tunnel_group_addresses_support import (
    with_tunnels,
)
from xknxeditor.download.errors import SerialNumberTakenOver
from xknxeditor.proj import ProjectPasswordRequired
from xknxeditor.proj.core.fdsk import Fdsk
from xknxeditor.proj.models import Project

from .bulk_undo_support import _plugin
from .secured_group_moves_support import _group, _shift

__all__ = ["interface"]

_SERIAL, _OTHER_SERIAL = bytes.fromhex("00FA12345678"), bytes.fromhex("00FA87654321")
_FDSK = Fdsk(_SERIAL, bytes(range(16)))


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _device(proj: ProjectService, node_id: int) -> Any:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _secured(proj: ProjectService) -> set[str]:
    return {ga.name for ga in proj.group_addresses if ga.data_secure}


def _errors(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the user is told as an error (a toast of the log)."""
    told: list[str] = []
    monkeypatch.setattr(
        proj._log,  # pyright: ignore[reportPrivateUsage]
        "error",
        lambda text, **_: told.append(text),
    )
    return told


# -- secure commissioning ---------------------------------------------------------------------


@pytest.fixture
def pair(proj: ProjectService) -> tuple[int, int]:
    """Two devices commissioned securely, both on "Auto" and on "On" (Security On)."""
    first, second = _secure_pair(proj)
    for ga in _addresses(proj, "Auto", "On"):
        _join_group(proj, first, ga)
        _join_group(proj, second, ga)
    proj.set_group_address_security(_id(proj, "On"), "On")
    assert _secured(proj) == {"Auto", "On"}
    return first, second


def _id(proj: ProjectService, name: str) -> int:
    return next(ga.id for ga in proj.group_addresses if ga.name == name)


def _security(proj: ProjectService, *nodes: int) -> Any:
    """Everything secure commissioning decides: the keys of the devices and of the secured group
    addresses, the links and what is secured."""
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    return (
        [proj.device_keys(_device(proj, node)) for node in nodes],
proj._svc.secured_group_keys(pid),  # pyright: ignore[reportPrivateUsage]
        sorted((link.com_object_id, link.group_address_id, link.is_sending)
               for link in proj.device_links()),
        _secured(proj),
    )  # fmt: skip


def test_deactivating_tells_what_changes_and_undo_restores_it(
    proj: ProjectService, pair: tuple[int, int]
) -> None:
    first, second = pair
    before, history = _security(proj, first, second), len(proj.history())
    plugin: Any = _plugin(proj)
    asked: list[Any] = []
    dialog = SecureCommissioningDialog()
    dialog.open = lambda *args, **_: asked.append(args)  # type: ignore[method-assign]
    plugin._secure_commissioning_dialog = dialog
    plugin._change_secure_commissioning(_device(proj, first), False)
    ((label, unsecured, removed, confirm, assignments),) = asked
    device = _device(proj, first)
    assert label == f"{device.individual_address} {device.display_name}"
    assert [text.split()[-1] for text in unsecured] == ["Auto"]
    assert [text.split()[-1] for text in removed] == ["On"]
    assert assignments == []
    # Nothing is changed before the answer.
    assert _security(proj, first, second) == before

    confirm()
    keys, _group_keys, links, secured = after = _security(proj, first, second)
    assert keys[0] is None or keys[0].tool_key is None
    assert keys[1] == before[0][1]
    # The other device keeps its links; "On" stays secured with it.
    assert secured == {"On"}
    assert len(links) == len(before[2]) - 1
    assert len(proj.history()) == history + 1
    assert proj.undo()
    assert _security(proj, first, second) == before
    assert proj.redo()
    assert _security(proj, first, second) == after


def test_activating_secures_and_the_key_comes_back_with_redo(
    proj: ProjectService, pair: tuple[int, int]
) -> None:
    first, second = pair
    plugin: Any = _plugin(proj)
    assert proj.set_secure_commissioning(_device(proj, first), False)
    plain = _security(proj, first, second)
    old_key = plain[0][0]
    plugin._change_secure_commissioning(_device(proj, first), True)
    secure = _security(proj, first, second)
    assert secure[3] == {"Auto", "On"}
    assert secure[0][0].tool_key is not None and secure[0][0] != old_key
    assert proj.undo()
    assert _security(proj, first, second) == plain
    assert proj.redo()
    # The same key: the device may have been loaded with it.
    assert _security(proj, first, second) == secure


def test_activating_without_a_password_is_told_and_changes_nothing(
    proj: ProjectService,
) -> None:
    plugin: Any = _plugin(proj)
    told: list[str] = []
    plugin._api.log.error = lambda *_a, **_k: None
    plugin._api.tell_refused = told.append
    history = proj.history()
    plugin._change_secure_commissioning(proj.devices[0], True)
    assert told == [M.SECURE_DOWNLOAD_PASSWORD_REQUIRED]
    assert proj.secure_commissioning(proj.devices[0]) is False
    assert proj.history() == history


# -- links ------------------------------------------------------------------------------------


@pytest.fixture
def plain(proj: ProjectService) -> tuple[int, int, int]:
    """A device commissioned in the clear without links, one commissioned securely, both on the
    same application, and the group address "Shared" two secure devices share. The secure
    object is on "Other" too."""
    first, second = _secure_pair(proj)
    for ga in _addresses(proj, "Shared", "Other"):
        _join_group(proj, first, ga)
    _join_group(proj, second, _id(proj, "Shared"))
    third = proj.clone_device(second)[0]
    proj.set_secure_commissioning(_device(proj, third), False)
    assert _secured(proj) == {"Shared", "Other"}
    assert proj.take_notices() == []
    return third, second, _id(proj, "Shared")


def _paste_configuration(
    proj: ProjectService, plain: int, secure: int, _ga: int
) -> None:
    clip = proj.copy_device_config(secure)
    assert clip is not None
    proj.paste_device_config(plain, clip, include_links=True)


def _mass_link(proj: ProjectService, plain: int, _secure: int, ga: int) -> None:
    plugin: Any = _plugin(proj)
    plugin.mass_link_group_addresses([(_output(proj, plain), ga)])


def _paste_links(replace: bool) -> Callable[[ProjectService, int, int, int], None]:
    def paste(proj: ProjectService, plain: int, _secure: int, ga: int) -> None:
        plugin: Any = _plugin(proj)
        target = _output(proj, plain).db_id
        plugin._paste_whole(
            lambda: PasteNotes(
                1, 1, plugin._paste_com_object_links(target, [(ga, True)], replace)
            )
        )

    return paste


def _pick(proj: ProjectService, plain: int, _secure: int, ga: int) -> None:
    plugin: Any = _plugin(proj)
    plugin._link_com_object(_output(proj, plain).db_id, ga)


_LINKING: dict[str, Callable[[ProjectService, int, int, int], None]] = {
    "group objects": _pick,
    "merged links": _paste_links(False),
    "replaced links": _paste_links(True),
    "pasted configuration": _paste_configuration,
    "mass linker": _mass_link,
}


@pytest.mark.parametrize("how", _LINKING)
def test_a_link_that_puts_group_addresses_in_the_clear_is_told(
    proj: ProjectService, plain: tuple[int, int, int], how: str
) -> None:
    node, secure, shared = plain
    _LINKING[how](proj, node, secure, shared)
    # The secure object on "Shared" is on "Other" too, which goes with it.
    assert _secured(proj) == set()
    addresses = {ga.name: ga.address for ga in proj.group_addresses}
    ((level, text),) = proj.take_notices()
    assert level == "warning"
    assert text.splitlines() == [
        M.GA_NO_LONGER_SECURED(2).format(count=2),
        f"{addresses['Shared']} Shared",
        f"{addresses['Other']} Other",
    ]
    # Told once, and what is in the clear already is nothing new.
    assert proj.take_notices() == []
    for co in _device(proj, node).com_objects:
        for link in proj.get_links_for_com_object(co.db_id):
            proj.unlink_com_object_from_ga(link.id)
    assert _secured(proj) == {"Shared", "Other"}


@pytest.mark.parametrize("requires", ["the new object", "the linked objects"])
@pytest.mark.parametrize("how", _LINKING)
def test_a_link_an_object_that_requires_security_forbids_is_refused(
    proj: ProjectService,
    plain: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    requires: str,
) -> None:
    node, secure, shared = plain
    own = {co.db_id for co in _device(proj, node).com_objects}
    told = _errors(proj, monkeypatch)
    monkeypatch.setattr(
        proj,
        "com_object_requires_security",
        lambda co_id: (co_id in own) is (requires == "the new object"),
    )
    links = proj.device_links()
    _LINKING[how](proj, node, secure, shared)
    assert told and set(told) == {M.GA_SECURE_REQUIRED}
    assert proj.device_links() == links and _secured(proj) == {"Shared", "Other"}
    assert proj.take_notices() == []


@pytest.mark.parametrize("how", _LINKING)
def test_a_link_to_security_on_is_refused(
    proj: ProjectService,
    plain: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    node, secure, shared = plain
    proj.set_group_address_security(shared, "On")
    told = _errors(proj, monkeypatch)
    links = proj.device_links()
    _LINKING[how](proj, node, secure, shared)
    assert told and set(told) == {M.GA_SECURE_LINK_REFUSED}
    assert proj.device_links() == links and _secured(proj) == {"Shared", "Other"}
    assert proj.take_notices() == []


def test_the_mass_linker_tells_it_for_two_objects(
    proj: ProjectService, plain: tuple[int, int, int]
) -> None:
    """Their new group address is in the clear, and with it the others of the secure object."""
    node, secure, _shared = plain
    first = next(
        co for co in _device(proj, secure).get_visible_com_objects() if co.db_id
    )
    made = link_object_pairs(proj, [(_output(proj, node), first, "", "New")])
    assert made == (1, [])
    ((_level, text),) = proj.take_notices()
    assert [line.split()[-1] for line in text.splitlines()[1:]] == ["Shared", "Other"]


def test_only_what_stays_in_the_clear_is_told(
    proj: ProjectService, plain: tuple[int, int, int]
) -> None:
    node, secure, shared = plain
    # Undone before the next frame.
    _pick(proj, node, secure, shared)
    assert proj.undo()
    assert proj.take_notices() == []
    # A device commissioned securely takes nothing away.
    third = proj.clone_device(secure)[0]
    _pick(proj, third, secure, shared)
    assert _secured(proj) == {"Shared", "Other"} and proj.take_notices() == []
    # The project it is about is no longer open.
    _pick(proj, node, secure, shared)
    path = proj.path
    assert path is not None
    proj.close()
    proj.open(path, "test")
    assert proj.take_notices() == []


def _unlink_all(proj: ProjectService) -> None:
    for co_id in {link.com_object_id for link in proj.device_links()}:
        for link in proj.get_links_for_com_object(co_id):
            proj.unlink_com_object_from_ga(link.id)


def _looks(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> list[None]:
    """One entry each time it is worked out from now on which group addresses are secured."""
    made: list[None] = []
    look = proj._svc.secured_group_addresses  # pyright: ignore[reportPrivateUsage]

    def counted(project_id: str) -> set[int]:
        made.append(None)
        return look(project_id)

    monkeypatch.setattr(proj._svc, "secured_group_addresses", counted)  # pyright: ignore[reportPrivateUsage]
    return made


@pytest.mark.parametrize("secured", [True, False])
def test_many_links_in_one_step_look_once_before_and_once_after(
    proj: ProjectService,
    plain: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
    secured: bool,
) -> None:
    node, secure, shared = plain
    if not secured:
        _unlink_all(proj)
        assert _secured(proj) == set()
    free = _addresses(proj, *(f"Free{n}" for n in range(8)))
    target = _output(proj, node).db_id
    made = _looks(proj, monkeypatch)
    with proj.one_undo_step(atomic=True, structural=False):
        for ga in [*free, shared]:
            # A step within the step does not end it.
            with proj.one_undo_step():
                assert proj.link_com_object_to_ga(target, ga) is not None
    # With nothing secured before, there is nothing to compare at the end.
    assert len(made) == (2 if secured else 1)
    # Told as for a single link, and once.
    notices = proj.take_notices()
    assert [text.splitlines()[0] for _level, text in notices] == (
        [M.GA_NO_LONGER_SECURED(2).format(count=2)] if secured else []
    )
    # The next edit looks again.
    assert proj.undo()
    _pick(proj, node, secure, shared)
    assert len(proj.take_notices()) == (1 if secured else 0)


@pytest.mark.parametrize("secured", [True, False])
def test_links_noticed_together_look_once_without_an_undo_step(
    proj: ProjectService,
    plain: tuple[int, int, int],
    monkeypatch: pytest.MonkeyPatch,
    secured: bool,
) -> None:
    """As Recover makes them. Also with nothing secured, as in most projects with a password."""
    node, _secure, shared = plain
    if not secured:
        _unlink_all(proj)
    free = _addresses(proj, "First", "Second", "Third")
    target = _output(proj, node).db_id
    made = _looks(proj, monkeypatch)
    with proj.noticing_unsecured() as unsecured:
        for ga in [*free, shared]:
            assert proj.link_com_object_to_ga(target, ga) is not None
    assert len(made) == (2 if secured else 1)
    assert unsecured == ({shared, _id(proj, "Other")} if secured else set())


def test_a_step_that_fails_tells_nothing(
    proj: ProjectService, plain: tuple[int, int, int]
) -> None:
    node, secure, shared = plain
    history, links = proj.history(), proj.device_links()
    with pytest.raises(ValueError, match="stop"), proj.one_undo_step(atomic=True):
        _pick(proj, node, secure, shared)
        assert _secured(proj) == set()
        raise ValueError("stop")
    assert proj.history() == history and proj.device_links() == links
    assert _secured(proj) == {"Shared", "Other"} and proj.take_notices() == []
    # What stays of a step that is not atomic is told.
    with pytest.raises(ValueError, match="stop"), proj.one_undo_step():
        _pick(proj, node, secure, shared)
        raise ValueError("stop")
    assert _secured(proj) == set() and len(proj.take_notices()) == 1


def test_links_taken_away_in_a_step_are_not_told(
    proj: ProjectService, plain: tuple[int, int, int]
) -> None:
    """A group address without links is not secured, but nothing communicates in the clear."""
    node, _secure, _shared = plain
    (free,) = _addresses(proj, "Free")
    with proj.one_undo_step():
        _unlink_all(proj)
        assert proj.link_com_object_to_ga(_output(proj, node).db_id, free)
    assert _secured(proj) == set() and proj.take_notices() == []


def test_a_long_list_is_cut(proj: ProjectService, plain: tuple[int, int, int]) -> None:
    node, secure, shared = plain
    for ga in _addresses(proj, *(f"More{n}" for n in range(5))):
        _join_group(proj, secure, ga)
    _pick(proj, node, secure, shared)
    ((_level, text),) = proj.take_notices()
    lines = text.splitlines()
    assert lines[0] == M.GA_NO_LONGER_SECURED(7).format(count=7)
    assert len(lines) == 7
    assert lines[-1] == M.PARAMETER_REMOVED_LINKS_MORE.format(count=2)


def test_the_notice_waits_while_another_thread_has_the_project(
    proj: ProjectService, plain: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    node, secure, shared = plain
    _pick(proj, node, secure, shared)
    with monkeypatch.context() as patch:
        busy = SimpleNamespace(acquire=lambda **_: False)
        patch.setattr(proj, "_io_lock", busy)
        assert proj.take_notices() == []
    assert len(proj.take_notices()) == 1


def test_an_unsecured_tunnel_is_told_too(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    interface, _peer = _tunnel_pair(proj)
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    proj._svc.set_ip_secrets(pid, interface, secure_tunnelling=False)  # pyright: ignore[reportPrivateUsage]
    proj.change_bus_interface_group_addresses(
        interface, "BI-1", remove=[_id(proj, "Shared")]
    )
    assert _secured(proj) == {"Shared"} and proj.take_notices() == []
    proj.change_bus_interface_group_addresses(
        interface, "BI-1", add=[_id(proj, "Shared")]
    )
    assert _secured(proj) == set()
    ((_level, text),) = proj.take_notices()
    assert [line.split()[-1] for line in text.splitlines()[1:]] == ["Shared"]


# -- security tables --------------------------------------------------------------------------


_MOVES: dict[str, Callable[[ProjectService, int], object]] = {
    "move": lambda p, ga: p.move_group_address(ga, _group(p, "3/0")),
    "renumber": lambda p, ga: p.set_element_address("group_address", ga, "3/0/9"),
    "cut": lambda p, ga: p.move_pasted(
        "group_address", [ga], PasteTarget("group_range", _group(p, "3/0"))
    ),
    "move group": lambda p, _ga: p.move_group_range(_group(p, "2/1"), _group(p, "3")),
    "shift": lambda p, ga: _shift(p, ga),
}


def _listens_with_another_object(proj: ProjectService, node_id: int, ga: int) -> None:
    objects = [
        co.db_id
        for co in _device(proj, node_id).get_visible_com_objects()
        if co.db_id is not None and not co.flags.transmit
    ]
    linked = {co: proj.get_links_for_com_object(co) for co in objects}
    for links in linked.values():
        for link in links:
            if link.group_address_id == ga:
                proj.unlink_com_object_from_ga(link.id)
    free = next(co for co, links in linked.items() if not links)
    assert proj.link_com_object_to_ga(free, ga) is not None


@pytest.mark.parametrize("how", _MOVES)
def test_a_group_address_that_becomes_secured_needs_a_free_place(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """Out of a group with Security Off, the address is secured, and its sender takes a place in
    the table of the device that listens to it."""
    receiver, shared, co_id = _full_receiver(proj, monkeypatch)
    assert proj.create_group_address("2/1/9", "Off") is not None
    assert proj.create_group_address("3/0/5", "Free") is not None
    proj.set_group_range_security(_group(proj, "2"), "Off")
    assert proj.set_element_address("group_address", shared, "2/1/1") is None
    # Another object listens to it: one on both would be in the clear on both.
    _listens_with_another_object(proj, receiver, shared)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert _table(proj, receiver) == (1, 1)
    history = proj.history()
    device = _device(proj, receiver)
    reason = _MOVES[how](proj, shared)
    assert reason == M.SECURE_TABLES_NO_ROOM.format(
        device=f"{device.individual_address} {device.display_name}"
    )
    assert proj.history() == history and _table(proj, receiver) == (1, 1)

    # With one free place it fits, and then the table is full.
    _TableLimits(device.app).max_security_individual_address_entries = 2
    assert _MOVES[how](proj, shared) is None
    assert _table(proj, receiver) == (2, 2)
    assert proj.undo()
    assert _table(proj, receiver) == (1, 1)


def test_only_a_forced_security_is_counted_on_moving(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _receiver, shared, _co_id = _full_receiver(proj, monkeypatch)
    monkeypatch.setattr(
        proj, "_tables_full_reason", lambda _step: pytest.fail("counted")
    )
    assert proj.set_element_address("group_address", shared, "2/1/1") is None


def test_securing_tunnels_needs_a_free_place(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A secured tunnel is a sender on the group addresses assigned to it, which an unsecured one
    puts in the clear."""
    node, peer = _tunnel_pair(proj)
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    core = proj._svc  # pyright: ignore[reportPrivateUsage]
    context = core._state(pid).session.info["security_context"]  # pyright: ignore[reportPrivateUsage]
    context.is_tunnel = lambda *_args: True
    # The next change of the devices would put another one in its place.
    monkeypatch.setattr(core, "set_security_context", lambda *_: None)
    sender = proj.clone_device(peer)[0]
    assert proj.link_com_object_to_ga(_output(proj, sender).db_id, _id(proj, "Shared"))
    device = _device(proj, peer)
    limits = _TableLimits(device.app)
    monkeypatch.setattr(limits, "max_security_individual_address_entries", 2)

    def sizes() -> tuple[int, int] | None:
        return core.security_table_sizes(pid, [peer]).get(peer)

    def secured() -> bool:
        secrets = core.ip_secrets(pid, node)
        return all(b.secure for b in secrets.bus_interfaces)

    assert sizes() == (1, 2)
    proj.set_ip_secure_settings(_device(proj, node), secure_tunnelling=False)
    assert not secured() and sizes() == (0, 0)
    limits.max_security_individual_address_entries = 1
    told: list[str] = []
    proj.set_programming_guard(lambda _node: None, told.append)
    proj.set_ip_secure_settings(_device(proj, node), secure_tunnelling=True)
    assert told == [
        M.SECURE_TABLES_NO_ROOM.format(
            device=f"{device.individual_address} {device.display_name}"
        )
    ]
    # Trying it out left nothing behind.
    assert not secured() and sizes() == (0, 0)
    limits.max_security_individual_address_entries = 2
    proj.set_ip_secure_settings(_device(proj, node), secure_tunnelling=True)
    assert len(told) == 1 and secured() and sizes() == (1, 2)


# -- device certificates ----------------------------------------------------------------------


@pytest.fixture
def certificates(proj: ProjectService) -> Any:
    """The plug-in with its certificate dialog open for the project's device."""
    proj.set_project_password("test")
    plugin: Any = _plugin(proj)
    operations: Any = OperationsService.__new__(OperationsService)
    operations._api = plugin._api
    plugin.operations = operations
    plugin._certificate_session = plugin._api.project.download_generation
    plugin._certificate_device = proj.devices[0]
    plugin._certificate_target = None
    return plugin


def _serials(proj: ProjectService) -> list[str]:
    infos = [proj.get_device_info(d.node_id) for d in proj.devices]
    return [info.serial_number or "" for info in infos if info is not None]


def test_a_certificate_and_its_serial_number_are_one_step(
    proj: ProjectService, certificates: Any
) -> None:
    history = len(proj.history())
    assert certificates._add_certificate(_FDSK.label) is None
    (device,) = proj.devices
    assert proj.device_certificate_list() == [
        (_SERIAL, f"{device.individual_address} {device.display_name}")
    ]
    assert _serials(proj) == [serial_to_project(_SERIAL)]
    assert len(proj.history()) == history + 1
    assert proj.undo()
    assert proj.device_certificate_list() == [] and _serials(proj) == [""]
    assert proj.redo()
    assert len(proj.device_certificate_list()) == 1
    assert _serials(proj) == [serial_to_project(_SERIAL)]


@pytest.mark.parametrize("place", [0, 20, 39])
def test_a_damaged_code_changes_nothing(
    proj: ProjectService, certificates: Any, place: int
) -> None:
    code = _FDSK.label
    damaged = code[:place] + ("A" if code[place] != "A" else "B") + code[place + 1 :]
    history = proj.history()
    assert certificates._add_certificate(damaged) == S.DEVICE_CERTIFICATE_INVALID
    assert certificates._add_certificate(code[:-1]) == S.DEVICE_CERTIFICATE_INVALID
    assert proj.history() == history and proj.device_certificate_list() == []


def test_the_certificate_of_another_device_is_refused(
    proj: ProjectService, certificates: Any
) -> None:
    (first,) = proj.devices
    second = _device(proj, proj.clone_device(first.node_id)[0])
    assert certificates._add_certificate(_FDSK.label) is None
    cursor, serials = proj.cursor, _serials(proj)
    # The second device has no serial number: it does not get that of the first one.
    certificates._certificate_session = certificates._api.project.download_generation
    certificates._certificate_device = second
    owner = f"{first.individual_address} {first.name}"
    assert certificates._add_certificate(
        _FDSK.label
    ) == M.SERIAL_NUMBER_ALREADY_USED.format(device=owner)
    # It has another one.
    proj.set_device_commissioning(
        second.node_id, serial_number=serial_to_project(_OTHER_SERIAL)
    )
    assert "00FA:12345678" in certificates._add_certificate(_FDSK.label)
    assert len(proj.device_certificate_list()) == 1
    assert proj.undo()
    assert proj.cursor == cursor and _serials(proj) == serials


def test_the_certificate_of_a_device_without_product_data_is_refused(
    proj: ProjectService, certificates: Any
) -> None:
    device_without_product_data(proj, _SERIAL)
    (owner,) = proj.unloaded_devices
    history = proj.history()
    assert certificates._add_certificate(
        _FDSK.label
    ) == M.SERIAL_NUMBER_ALREADY_USED.format(
        device=f"{owner.individual_address} Old sensor"
    )
    assert _serials(proj) == [""] and proj.device_certificate_list() == []
    assert proj.history() == history


def test_a_download_is_not_repeated_for_the_address_of_a_device_without_product_data(
    proj: ProjectService, certificates: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = device_without_product_data(proj, _SERIAL)
    item = SimpleNamespace(node_id=proj.devices[0].node_id)
    held = certificates.operations._held_by_other
    found = SerialNumberTakenOver(_SERIAL, has_address=True)
    assert not held(item, found)  # it has no Tool Key of its own
    asked: list[int] = []

    def keys(device: Any) -> Any:
        asked.append(device.node_id)
        return SimpleNamespace(loaded_tool_key=bytes(16))

    monkeypatch.setattr(proj, "device_keys", keys)
    assert held(item, found) and asked == [other]


def test_a_certificate_added_twice_is_there_once(
    proj: ProjectService, certificates: Any
) -> None:
    (device,) = proj.devices
    assert certificates._add_certificate(_FDSK.label) is None
    replaced = Fdsk(_SERIAL, bytes(16))
    for code, key in ((_FDSK, _FDSK.key), (replaced, bytes(16))):
        certificates._certificate_session = (
            certificates._api.project.download_generation
        )
        certificates._certificate_device = device
        assert certificates._add_certificate(code.label) is None
        assert len(proj.device_certificate_list()) == 1
        pid = proj._pid  # pyright: ignore[reportPrivateUsage]
        assert pid is not None
        (stored,) = proj._svc.device_certificates(pid).values()  # pyright: ignore[reportPrivateUsage]
        assert stored.key == key
        # None is left behind in the project file either.
        session = proj._svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
        subtrees = session.query(Project).one().info_subtrees or {}
        assert subtrees["DeviceCertificates"].count("<DeviceCertificate ") == 1


def test_a_certificate_removed_while_in_use_leaves_the_loaded_key(
    proj: ProjectService, certificates: Any
) -> None:
    assert certificates._add_certificate(_FDSK.label) is None
    device = proj.devices[0]
    proj.set_secure_commissioning(device, True)
    stored = proj.device_keys(device)
    assert stored is not None and stored.tool_key is not None
    proj.set_tool_key_loaded(device, stored.tool_key)
    before = proj.device_keys(device)
    assert before is not None and before.fdsk == _FDSK.key
    assert before.loaded_tool_key is not None
    assert proj.device_certificate_state(device) == (_SERIAL, True)
    assert proj.remove_device_certificate(_SERIAL)
    after = proj.device_keys(device)
    # The device is still reached with the key it holds.
    assert after is not None and after.fdsk is None
    assert (after.tool_key, after.loaded_tool_key) == (
        before.tool_key,
        before.loaded_tool_key,
    )
    assert proj.undo()
    assert proj.device_keys(device) == before


# -- KNX IP Secure ----------------------------------------------------------------------------


def _hosts(interface: _Interface) -> list[tuple[str | None, str | None]]:
    address = interface.device.individual_address
    return [
        (t.individual_address, t.password)
        for t in interface.project.secure_tunnels(address)
    ]


def test_tunnels_follow_a_new_address_of_their_interface(interface: _Interface) -> None:
    project, device = interface.project, interface.device
    project.assign_additional_addresses(device)
    old, before = device.individual_address, _hosts(interface)
    assert len(before) == 2 and all(password for _, password in before)
    assert _set_address(project, device.node_id, "1.1.77")
    assert interface.device.individual_address == "1.1.77" != old
    assert _hosts(interface) == before
    # Nothing answers at the old address.
    assert project.secure_tunnels(old) == []
    assert project.undo()
    assert interface.device.individual_address == old and _hosts(interface) == before


def test_whether_the_tunnels_of_an_interface_are_secured(
    interface: _Interface,
) -> None:
    project, address = interface.project, interface.device.individual_address
    for secured in (False, True):
        project.set_ip_secure_settings(interface.device, secure_tunnelling=secured)
        assert project.secures_tunnels(address) is secured
    project.set_secure_commissioning(interface.device, False)
    assert not project.secures_tunnels(address)
    assert project.secures_tunnels("1.1.99")  # not in the project


def test_a_deleted_interface_comes_back_with_its_passwords(
    interface: _Interface,
) -> None:
    project = interface.project
    project.assign_additional_addresses(interface.device)
    stored = project.device_keys(interface.device)
    assert stored is not None and stored.tool_key is not None
    project.set_tool_key_loaded(interface.device, stored.tool_key)
    address, before = interface.device.individual_address, _hosts(interface)
    settings = project.ip_secure_settings(interface.device)
    keys = project.device_keys(interface.device)
    assert keys is not None and keys.loaded_tool_key is not None
    project.remove_device(interface.device.node_id)
    assert project.devices == [] and project.secure_tunnels(address) == []
    assert project.undo()
    assert _hosts(interface) == before
    assert project.ip_secure_settings(interface.device) == settings
    assert project.device_keys(interface.device) == keys


def test_the_backbone_key_outlasts_the_interface(interface: _Interface) -> None:
    project = interface.project
    project.set_backbone_security("On")
    backbone = project.secure_backbone()
    assert backbone is not None
    project.remove_device(interface.device.node_id)
    # Routers installed already hold it.
    assert project.secure_backbone() == backbone
    project.set_backbone_security("Off")
    assert project.secure_backbone() is None
    project.set_backbone_security(None)
    assert project.secure_backbone() == backbone


# -- the project password ---------------------------------------------------------------------


@pytest.mark.parametrize("password", [None, "", "wrong"])
def test_a_protected_project_shows_and_changes_nothing_without_its_password(
    interface: _Interface, password: str | None
) -> None:
    project, path = interface.project, interface.path
    project.set_backbone_security("On")
    keys, backbone = project.device_keys(interface.device), project.secure_backbone()
    passwords = [password for _address, password in interface.tunnels().values()]
    assert keys is not None and keys.tool_key is not None and backbone is not None
    project.close()
    content = path.read_bytes()
    secrets = [base64.b64encode(key) for key in (keys.tool_key, backbone[0])]
    for secret in [*secrets, *(p.encode() for p in passwords), _PASSWORD.encode()]:
        assert secret and secret not in content
    with pytest.raises(ValueError):
        project.open(path, password)
    assert not project.is_open
    assert project.devices == [] and project.group_addresses == []
    assert project.secure_backbone() is None and project.project_password is None
    assert path.read_bytes() == content
    project.open(path, _PASSWORD)
    assert project.device_keys(interface.device) == keys


def test_an_unprotected_project_with_secure_data_needs_a_password_first(
    tmp_path: Path,
) -> None:
    _, project, _ = _project_with_device(tmp_path)
    project.create_group_address("1/0/1", "Secure")
    path = project.path
    assert path is not None
    assert not project.needs_password_setup()
    project.close()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE group_addresses SET data_secure = 1")
    project.open(path)
    assert project.needs_password_setup()
    # No new secret goes into it before.
    for step in (
        lambda: project.set_secure_commissioning(project.devices[0], True),
        lambda: project.add_device_certificate(_FDSK.label),
        lambda: project.set_backbone_security("On"),
    ):
        with pytest.raises(ProjectPasswordRequired):
            step()
    assert not project.device_certificate_list() and project.secure_backbone() is None
    project.set_project_password("test")
    assert not project.needs_password_setup()
    project.close()
