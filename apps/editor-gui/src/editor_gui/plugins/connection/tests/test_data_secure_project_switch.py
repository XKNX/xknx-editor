"""The open connection's Data Secure tables follow the open project and the loaded keyring: another
project, just opened, has the same revision as the one before it. They are built again only for a
change that can matter to them."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from xknx.telegram import GroupAddress

from editor_gui import classic as main
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.connection.group_security import ConnectionDataSecure
from xknxeditor.app.plugins.connection.service import ConnectionService, ConnectionState
from xknxeditor.app.plugins.connection.tests.conftest import FakeHIDModule
from xknxeditor.app.plugins.connection.usb import UsbTarget
from xknxeditor.app.plugins.keyring.service import KeyringService
from xknxeditor.app.plugins.keyring.tests.rings import (
    GROUP_ADDRESS,
    GROUP_KEY,
    PASSWORD,
    write_keyring,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import _secure_pair
from xknxeditor.app.plugins.project.tests.snapshot_recheck_support import (
    _from_other_code,
    _rechecked,
)
from xknxeditor.app.runtime.wiring import use_project_lookups

from .usb_connection_support import _DEVICE, _plugin

_PASSWORD = "test"
_IN_A, _IN_B = "1/1/1", "1/1/2"


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(MagicMock())
    yield service
    service.close()


def _saved(project: ProjectService, path: Path, secured: str) -> Path:
    """A closed project whose only secured group address is ``secured``."""
    project.new(path)
    project.set_project_password(_PASSWORD)
    for address in (_IN_A, _IN_B):
        ga = project.create_group_address(address, address)
        assert ga is not None
        project.set_group_address_security(ga, "On" if address == secured else "Off")
    project.close()
    return path


@pytest.fixture
def paths(project: ProjectService, tmp_path: Path) -> tuple[Path, Path]:
    return (
        _saved(project, tmp_path / "a.xknx", _IN_A),
        _saved(project, tmp_path / "b.xknx", _IN_B),
    )


async def _connected(project: ProjectService, **attributes: Any) -> Any:
    """The connection plugin with the real services, connected through the simulated interface."""
    connection = ConnectionService()
    connection.set_logger(MagicMock())
    use_project_lookups(connection, project, KeyringService())
    plugin = _plugin()
    plugin._api.connection = connection
    plugin._api.project = project
    plugin._usb_target = UsbTarget.of(_DEVICE)
    plugin._ensure_async_loop = asyncio.get_running_loop
    plugin._save_current_settings = lambda: None
    for name, value in attributes.items():
        setattr(plugin, name, value)
    await plugin._connect_async()
    assert plugin._state is ConnectionState.CONNECTED, plugin._error_message
    return plugin


def _sent_secured(plugin: Any) -> set[GroupAddress]:
    """The group addresses the open connection does not send in the clear."""
    data_secure = plugin._xknx.cemi_handler.data_secure
    if data_secure is None:
        return set()
    assert isinstance(data_secure, ConnectionDataSecure)
    return set(data_secure.sent_secured)


async def test_another_project_brings_its_own_keys(
    fake_hid: FakeHIDModule, project: ProjectService, paths: tuple[Path, Path]
) -> None:
    first, second = paths
    project.open(first, _PASSWORD)
    assert project.revision == 0
    plugin = await _connected(project)
    try:
        assert _sent_secured(plugin) == {GroupAddress(_IN_A)}
        project.open(second, _PASSWORD)
        assert project.revision == 0
        plugin._refresh_data_secure()
        assert _sent_secured(plugin) == {GroupAddress(_IN_B)}
        assert set(plugin._api.connection.secure_group_keys()) == {
            GroupAddress(_IN_B).raw
        }
        # Nothing changed since: the tables are not built again.
        tables = plugin._xknx.cemi_handler.data_secure
        plugin._refresh_data_secure()
        assert plugin._xknx.cemi_handler.data_secure is tables
        # A closed project leaves no keys behind.
        project.close()
        plugin._refresh_data_secure()
        assert _sent_secured(plugin) == set()
        assert plugin._api.connection.secure_group_keys() == {}
    finally:
        await plugin._disconnect_async()


async def test_the_first_project_after_connecting_brings_its_keys(
    fake_hid: FakeHIDModule, project: ProjectService, paths: tuple[Path, Path]
) -> None:
    plugin = await _connected(project)
    try:
        assert _sent_secured(plugin) == set()
        project.open(paths[0], _PASSWORD)
        plugin._refresh_data_secure()
        assert _sent_secured(plugin) == {GroupAddress(_IN_A)}
    finally:
        await plugin._disconnect_async()


async def test_a_project_opened_while_connecting_brings_its_keys(
    fake_hid: FakeHIDModule,
    project: ProjectService,
    paths: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = paths
    project.open(first, _PASSWORD)

    built: list[int | None] = []
    tables = project.data_secure_tables

    def counted(local_address: int | None, rf_domain_address: int | None) -> Any:
        built.append(local_address)
        return tables(local_address, rf_domain_address)

    async def on_main_thread[T](fn: Callable[[], T]) -> T:
        """The main thread opens the other project right after it built the connection's tables
        (the first ones are for the interface's setup), before the connecting task goes on."""
        result = fn()
        if len(built) == 2 and project.path == first:
            project.open(second, _PASSWORD)
        return result

    monkeypatch.setattr(project, "data_secure_tables", counted)
    plugin = await _connected(project, _on_main_thread=on_main_thread)
    try:
        assert project.path == second
        plugin._refresh_data_secure()
        assert _sent_secured(plugin) == {GroupAddress(_IN_B)}
    finally:
        await plugin._disconnect_async()


class _Site:
    """An open project with two devices commissioned securely, linked to a secured group address,
    and a connection to it."""

    def __init__(self, project: ProjectService, plugin: Any) -> None:
        self.project, self.plugin = project, plugin
        self.sender, self.receiver = _secure_pair(project)
        shared = project.create_group_address("1/1/1", "Shared")
        free = project.create_group_address("1/1/2", "Free")
        assert shared is not None and free is not None
        self.shared, self.free = shared, free
        for node in (self.sender, self.receiver):
            device = self.device(node)
            project.set_flag(device, device.com_objects[0].id, "transmit", True)
            assert project.link_com_object_to_ga(self.object_of(node), shared)
        self.built = 0
        build = plugin._api.connection.refresh_data_secure

        def counted() -> None:
            self.built += 1
            build()

        plugin._api.connection.refresh_data_secure = counted
        plugin._refresh_data_secure()

    def device(self, node_id: int) -> Any:
        device = self.project.find_device_by_node_id(node_id)
        assert device is not None
        return device

    def object_of(self, node_id: int) -> int:
        ident = self.device(node_id).com_objects[0].db_id
        assert ident is not None
        return ident

    def tables(self) -> tuple[Any, ...]:
        """What the open connection knows."""
        known = self.plugin._xknx.cemi_handler.data_secure
        if known is None:
            return ()
        return (
            {ga.raw: key for ga, key in known._group_key_table.items()},
            {ia.raw: n for ia, n in known._individual_address_table.items()},
            {ga.raw for ga in known.sent_secured},
        )

    def now(self) -> tuple[Any, ...]:
        """What it has to know."""
        plugin = self.plugin
        return (
            self.project.data_secure_tables(plugin._xknx.current_address.raw, None)
            or ()
        )


@pytest.fixture
async def house(fake_hid: FakeHIDModule, tmp_path: Path) -> AsyncIterator[_Site]:
    _cat, project, _path = _project_with_device(tmp_path)
    plugin = await _connected(project)
    try:
        yield _Site(project, plugin)
    finally:
        await plugin._disconnect_async()
        project.close()


async def test_the_tables_follow_every_edit_that_matters(house: _Site) -> None:
    project = house.project
    known = house.tables()
    assert known == house.now() and all(known)

    def flag(name: str, value: bool) -> Callable[[], object]:
        def step() -> None:
            device = house.device(house.sender)
            project.set_flag(device, device.com_objects[0].id, name, value)

        return step

    def silent() -> None:
        with project.one_undo_step():
            for name in ("transmit", "read", "read_on_init"):
                flag(name, False)()

    steps: dict[str, Callable[[], object]] = {
        "a sender that no longer sends": silent,
        "Security": lambda: project.set_group_address_security(house.shared, "Off"),
        "Security on": lambda: project.set_group_address_security(house.free, "On"),
        "a link": lambda: project.link_com_object_to_ga(
            house.object_of(house.receiver), house.free
        ),
        "an address": lambda: project.set_group_address_address(house.shared, "1/1/9"),
        "an individual address": lambda: project.set_device_individual_address(
            house.sender, house.device(house.sender).individual_address, "1.1.77"
        ),
        "commissioned in the clear": lambda: project.set_secure_commissioning(
            house.device(house.sender), False
        ),
        "a device removed": lambda: project.remove_device(house.receiver),
        "a group address removed": lambda: project.remove_group_address(house.shared),
    }
    changed: list[str] = []
    for name, step in steps.items():
        before, cursor = house.now(), project.cursor
        step()
        assert project.cursor != cursor, name
        after = house.now()
        house.plugin._refresh_data_secure()
        assert house.tables() == after, name
        if after != before:
            changed.append(name)
        project.jump_to(cursor)
        house.plugin._refresh_data_secure()
        assert house.tables() == house.now(), f"{name}, taken back"
    assert changed == list(steps)


async def test_the_tables_are_not_built_again_for_another_edit(house: _Site) -> None:
    project = house.project
    house.plugin._refresh_data_secure()
    built = house.built
    space = project.get_space_tree()[0].id
    revision = project.revision
    for step in (
        lambda: project.rename_space(space, "Kitchen"),
        lambda: project.set_comment("device", house.sender, "{\\rtf1 Text}"),
        lambda: project.set_device_name(house.sender, "Button", "Other"),
        project.undo,
    ):
        step()
        house.plugin._refresh_data_secure()
    assert project.revision >= revision + 4
    assert house.built == built
    assert house.tables() == house.now()
    project.set_group_address_security(house.shared, "Off")
    house.plugin._refresh_data_secure()
    house.plugin._refresh_data_secure()
    assert house.built == built + 1


async def test_the_tables_follow_the_products(house: _Site) -> None:
    """Another catalog may know other couplers and bus interfaces: what was worked out with the
    products before is not used again."""
    project = house.project
    contexts: list[object] = []
    use = project._svc.set_security_context

    def noted(project_id: str, context: Any) -> None:
        contexts.append(context)
        use(project_id, context)

    project._svc.set_security_context = noted  # type: ignore[method-assign]
    built = house.built
    project._catalog.refresh()
    house.plugin._refresh_data_secure()
    assert house.built == built + 1 and len(contexts) == 1
    # The list of the group addresses does not ask for the same again.
    _ = project.group_addresses
    house.plugin._refresh_data_secure()
    assert house.built == built + 1 and len(contexts) == 1


async def test_nothing_is_built_while_another_thread_has_the_project(
    house: _Site,
) -> None:
    project = house.project
    project.set_group_address_security(house.shared, "Off")
    built = house.built
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with project.io_lock:
            held.set()
            done.wait(10)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(10)
        assert project.data_secure_stamp() is None
        house.plugin._refresh_data_secure()
        assert house.built == built
    finally:
        done.set()
        thread.join()
    house.plugin._refresh_data_secure()
    assert house.built == built + 1 and house.tables() == house.now()


async def test_a_new_key_does_not_have_the_tables_built_twice(house: _Site) -> None:
    """The first tables with a secured group address store its new key."""
    project = house.project
    ga = project.create_group_address("1/1/3", "New")
    assert ga is not None
    for node in (house.sender, house.receiver):
        assert project.link_com_object_to_ga(house.object_of(node), ga)
    built = house.built
    for _ in range(3):
        house.plugin._refresh_data_secure()
    assert house.built == built + 1
    assert house.tables() == house.now() and len(house.tables()[0]) == 2


async def test_tables_that_cannot_be_built_do_not_stop_every_frame(
    house: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The key of a newly secured group address cannot be stored, as in a write-protected project:
    said once, not in each frame, which would leave out the status bar and the dialogs."""
    project = house.project
    house.plugin._refresh_data_secure()
    ga = project.create_group_address("1/1/3", "New")
    assert ga is not None
    for node in (house.sender, house.receiver):
        assert project.link_com_object_to_ga(house.object_of(node), ga)
    assert project._pid is not None
    session = project._svc._state(project._pid).session
    commit = session.commit

    def refused() -> None:
        session.flush()
        session.rollback()
        raise OSError("write-protected")

    monkeypatch.setattr(session, "commit", refused)
    built = house.built
    with pytest.raises(OSError, match="write-protected"):
        house.plugin._refresh_data_secure()
    for _ in range(3):
        house.plugin._refresh_data_secure()
    assert house.built == built + 1
    monkeypatch.setattr(session, "commit", commit)
    # The next edit that matters tries again.
    project.set_group_address_security(house.free, "On")
    house.plugin._refresh_data_secure()
    assert house.built == built + 2 and house.tables() == house.now()


@pytest.mark.parametrize("sends", [True, False])
async def test_the_senders_follow_a_device_evaluated_again(
    house: _Site, sends: bool
) -> None:
    """Opened from the snapshot of another version of the editor, whose group objects had other
    flags: what replaces it is not written to the project's group objects."""
    project, path = house.project, house.project.path
    assert path is not None
    for node in (house.sender, house.receiver):
        for name in ("transmit", "read", "read_on_init"):
            device = house.device(node)
            project.set_flag(device, device.com_objects[0].id, name, sends)
    password = project.project_password
    project.close()
    project.open(path, password)
    _ = project.devices

    def other(data: str) -> str:
        snapshot = json.loads(data)
        for com_object in snapshot["com_objects"]:
            flags = com_object["flags"]
            com_object["flags"] = (
                dict.fromkeys(flags, not sends)
                if isinstance(flags, dict)
                else [not sends] * len(flags)
            )
        return json.dumps(snapshot, separators=(",", ":"))

    _from_other_code(project, other)
    project.close()
    project.ui_busy = lambda: True
    project.open(path, password)
    house.plugin._refresh_data_secure()
    assert bool(house.tables()[1]) is not sends
    project.ui_busy = lambda: False
    _rechecked(project)
    house.plugin._refresh_data_secure()
    assert bool(house.tables()[1]) is sends
    assert house.tables() == house.now()


async def test_a_keyring_loaded_while_connected_is_used_at_once(
    fake_hid: FakeHIDModule, project: ProjectService, tmp_path: Path
) -> None:
    project.new(tmp_path / "plain.xknx")
    plugin = await _connected(project)
    try:
        connection = plugin._api.connection
        connection.keyring.set_logger(MagicMock())
        plugin._refresh_data_secure()
        assert connection.secure_group_keys() == {}
        connection.keyring.load(write_keyring(tmp_path / "a.knxkeys"), PASSWORD)
        plugin._refresh_data_secure()
        assert connection.secure_group_keys() == {GROUP_ADDRESS: GROUP_KEY}
        connection.keyring.clear()
        plugin._refresh_data_secure()
        assert connection.secure_group_keys() == {}
        assert plugin._xknx.cemi_handler.data_secure is None
    finally:
        await plugin._disconnect_async()


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    for name in ("hello_imgui", "imgui", "render_section_menus", "set_window_title"):
        patch_app_global(monkeypatch, name, MagicMock())
    app = MagicMock()
    app._gl_logged = True
    app._render_status_bar.side_effect = lambda: main.KnxGuiApp._render_status_bar(app)
    return app


async def test_project_keys_follow_with_status_bar_hidden(
    fake_hid: FakeHIDModule,
    project: ProjectService,
    paths: tuple[Path, Path],
    app: MagicMock,
) -> None:
    first, second = paths
    project.open(first, _PASSWORD)
    plugin = await _connected(project)
    try:
        app._show_status_bar = False
        app._frame_work.connection = plugin.tick
        assert _sent_secured(plugin) == {GroupAddress(_IN_A)}
        project.open(second, _PASSWORD)
        main.KnxGuiApp.render_overlays(app)
        assert _sent_secured(plugin) == {GroupAddress(_IN_B)}
    finally:
        await plugin._disconnect_async()


@pytest.mark.parametrize("visible", [True, False])
def test_connection_ticks_once_per_frame(app: MagicMock, visible: bool) -> None:
    app._show_status_bar = visible
    main.KnxGuiApp.render_overlays(app)
    app._frame_work.connection.assert_called_once_with()
    assert app.gui_status_bar.called == visible


def test_all_project_lookups_are_wired(project: ProjectService) -> None:
    connection = ConnectionService()
    keyring = KeyringService()
    use_project_lookups(connection, project, keyring)
    assert connection.keyring is keyring
    missing = [
        name
        for name, value in vars(connection).items()
        if name.startswith("project_") and not callable(value)
    ]
    assert not missing
