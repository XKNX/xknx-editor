"""The KNX Secure menu, its password dialogs and the window with a keyring's contents, drawn
headless and used with the mouse and the keyboard."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.connection.strings import S as CONNECTION_S
from editor_gui.plugins.keyring import ui as ui_mod
from editor_gui.plugins.keyring.plugin import KeyringPlugin
from editor_gui.plugins.keyring.strings import S
from editor_gui.plugins.logger import LogService
from editor_gui.strings import S as APP_S
from editor_gui.widgets import dialog
from editor_gui.widgets.tests.screen import Screen
from xknxeditor.app.device import UnloadedDevice, device_label
from xknxeditor.app.plugins.base import API_VERSION, Logger, PluginAPI
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.keyring.tests.rings import (
    KEYS,
    PASSWORD,
    PASSWORDS,
    PROJECT,
    material,
    secrets_in,
    write_keyring,
)
from xknxeditor.app.plugins.logger.service import log_text
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.datasecure import DecryptedKeyring, load_and_decrypt
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.fdsk import Fdsk
from xknxeditor.proj.core.service import IpBusInterface, IpSecrets

_needs_permissions = pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permissions do not stop this user from writing",
)

_NEW = "new-Password"
_IMPORT_FIELD = "##keyring_pw"
_EXPORT_FIELD = "##keyring_export_pw"
_PALETTE = "Command palette"


class _FileDialog:
    """A file dialog the user answers with :meth:`_Editor.pick`; ``None`` until then."""

    def __init__(self, name: str) -> None:
        self.name = name  # the file name it suggests
        self.answer: Any = None

    def ready(self, timeout: int = 0) -> bool:
        return self.answer is not None

    def kill(self) -> bool:
        return True

    def result(self) -> Any:
        return self.answer


class _Editor:
    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, project: ProjectService
    ) -> None:
        self.log = LogService()
        self.project = project
        project.set_logger(Logger(self.log, "project"))
        self.plugin = KeyringPlugin(
            PluginAPI(
                api_version=API_VERSION,
                project=project,
                catalog=CatalogService.__new__(CatalogService),
                connection=ConnectionService(),
                log=self.log,
                warn=lambda text: self.warnings.append(text),
            )
        )
        self.warnings: list[str] = []  # the toasts
        self.open_palette = False
        self.dialogs: list[_FileDialog] = []
        self.shown: list[str] = []  # every text drawn so far

        def ask_open(title: str, name: str, filters: list[str]) -> _FileDialog:
            self.dialogs.append(_FileDialog(name))
            return self.dialogs[-1]

        monkeypatch.setattr(file_dialogs, "open_file", ask_open)
        monkeypatch.setattr(file_dialogs, "save_file", ask_open)
        self.screen = Screen(monkeypatch, self._render)
        self.screen.record_item(monkeypatch, imgui, "menu_item", "menu ")
        self.screen.record_item(monkeypatch, ui_mod, "collapsing_header")

    def _render(self) -> None:
        # The app's menu, always open here.
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.begin("menu", None, imgui.WindowFlags_.always_auto_resize)
        self.plugin.render_menu()
        imgui.end()
        self.plugin.render_window()
        # Another popup of the app that takes the place of the dialog.
        if self.open_palette:
            imgui.open_popup("palette")
            self.open_palette = False
        if imgui.begin_popup("palette"):
            imgui.text(_PALETTE)
            imgui.end_popup()
        self.shown += self.screen.texts

    @property
    def loaded(self) -> DecryptedKeyring | None:
        return self.plugin.service.decrypted

    def menu(self) -> set[str]:
        self.screen.frames(2)
        return {
            label.removeprefix("menu ")
            for label in self.screen.rects
            if label.startswith("menu ")
        }

    def choose(self, item: str) -> _FileDialog:
        """Click ``item`` in the menu, which opens a file dialog."""
        before = len(self.dialogs)
        self.screen.click(f"menu {item}")
        assert len(self.dialogs) == before + 1
        return self.dialogs[-1]

    def pick(self, answer: Path | None) -> None:
        """Answer the open file dialog with a file, or ``None``: cancel it."""
        is_open = self.dialogs[-1].name == ""
        text = "" if answer is None else str(answer)
        self.dialogs[-1].answer = ([text] if text else []) if is_open else text
        self.screen.frames(4)

    def asks(self) -> bool:
        """Whether a password dialog is shown."""
        self.screen.frames(2)
        return bool(self.screen.rects.keys() & {_IMPORT_FIELD, _EXPORT_FIELD})

    def press(self, key: imgui.Key) -> None:
        self.screen.frames(4)
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.screen.frames(2)

    def load(self, path: Path) -> None:
        self.choose(S.KEYRING_IMPORT)
        self.pick(path)
        self.screen.type(PASSWORD)
        self.screen.click(S.KEYRING_LOAD)
        assert self.loaded is not None and not self.asks()

    def keeps(self, *passwords: str) -> bool:
        """Whether the window still has one of the ``passwords`` typed in."""
        state = str(vars(self.plugin._panel))  # pyright: ignore[reportPrivateUsage]
        return any(password in state for password in passwords)


@pytest.fixture(autouse=True)
def _imgui(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # Each test counts its frames from 0: a key press of an earlier test is not this one's.
    monkeypatch.setattr(dialog, "_enter_frame", [-1])
    monkeypatch.setattr(dialog, "_escape_frame", [-1])
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1400, 900)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard  # as the app does
    io.set_ini_filename("")
    io.config_mac_osx_behaviors = False  # Ctrl+A selects all on every system
    yield
    imgui.destroy_context(ctx)


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Editor:
    """The editor without a project."""
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    return _Editor(monkeypatch, ProjectService(catalog))


@pytest.fixture
def ring(tmp_path: Path) -> Path:
    return write_keyring(tmp_path / "house.knxkeys")


def _opened(path: Path, password: str) -> tuple[object, ...]:
    return material(load_and_decrypt(path, password))


# --- import -----------------------------------------------------------------------------


@pytest.mark.parametrize("enter", [False, True])
def test_import_loads_the_keyring_and_shows_it(
    editor: _Editor, ring: Path, enter: bool
) -> None:
    assert editor.menu() == {S.KEYRING_IMPORT}
    editor.choose(S.KEYRING_IMPORT)
    assert not editor.asks()  # the file first
    editor.pick(ring)
    assert editor.asks() and ring.name in editor.screen.texts
    editor.screen.type(PASSWORD)
    if enter:
        editor.press(imgui.Key.enter)
    else:
        editor.screen.click(S.KEYRING_LOAD)

    assert editor.loaded is not None
    assert material(editor.loaded) == _opened(ring, PASSWORD)
    assert not editor.asks() and not editor.keeps(PASSWORD)
    assert editor.menu() == {S.MENU_SHOW_WINDOW, S.KEYRING_EXPORT, S.KEYRING_CLOSE}
    header = S.KEYRING_HEADER.format(project=PROJECT, by="XKNX Editor")
    assert header in editor.screen.texts


def _wrong_password(ring: Path) -> str:
    return "wrong-Password"


def _damaged(ring: Path) -> str:
    ring.write_bytes(ring.read_bytes()[:-40])
    return PASSWORD


def _changed(ring: Path) -> str:
    ring.write_bytes(ring.read_bytes().replace(b'"1.0.5"', b'"1.0.7"'))
    return PASSWORD


def _no_keyring(ring: Path) -> str:
    ring.write_bytes(b"\xff\xd8\xff\xe0 a photo")
    return PASSWORD


def _missing(ring: Path) -> str:
    ring.unlink()
    return PASSWORD


@pytest.mark.parametrize(
    ("spoil", "message"),
    [
        (_wrong_password, "Wrong password, or the file was changed."),
        (_changed, "Wrong password, or the file was changed."),
        (_damaged, "The file is damaged or is not a keyring file."),
        (_no_keyring, "The file is damaged or is not a keyring file."),
        (_missing, "The file could not be read: No such file or directory"),
    ],
)
def test_a_failed_import_says_why_and_asks_again(
    editor: _Editor, ring: Path, spoil: Callable[[Path], str], message: str
) -> None:
    good = ring.read_bytes()
    password = spoil(ring)
    editor.choose(S.KEYRING_IMPORT)
    editor.pick(ring)
    editor.screen.type(password)
    editor.screen.click(S.KEYRING_LOAD)
    assert editor.loaded is None and editor.asks()
    assert message in editor.screen.texts
    # The log has the technical reason.
    assert "keyring not loaded" in log_text(editor.log.get_records())

    # Corrected in the same dialog.
    ring.write_bytes(good)
    editor.screen.click(_IMPORT_FIELD)
    editor.screen.type(PASSWORD, replace=True)
    editor.screen.click(S.KEYRING_LOAD)
    assert editor.loaded is not None and not editor.asks()


def test_a_failed_or_canceled_import_leaves_the_keyring_loaded_meanwhile(
    editor: _Editor, ring: Path
) -> None:
    """An MCP client loads one while the file or the password of another is asked for."""
    other = write_keyring(ring.with_name("other.knxkeys"))
    editor.choose(S.KEYRING_IMPORT)
    editor.plugin.service.load(ring, PASSWORD)
    loaded = editor.loaded
    editor.pick(None)
    assert editor.loaded is loaded
    editor.plugin.service.clear()

    editor.choose(S.KEYRING_IMPORT)
    editor.pick(other)
    editor.plugin.service.load(ring, PASSWORD)
    loaded = editor.loaded
    editor.screen.type("wrong-Password")
    editor.screen.click(S.KEYRING_LOAD)
    assert S.KEYRING_WRONG_PASSWORD in editor.screen.texts
    assert editor.loaded is loaded and editor.plugin.service.path == ring
    editor.screen.click(S.BTN_CANCEL)
    assert editor.loaded is loaded and not editor.asks()


def test_canceling_the_import_changes_nothing(editor: _Editor, ring: Path) -> None:
    editor.choose(S.KEYRING_IMPORT)
    editor.pick(None)
    assert not editor.asks()
    for cancel in (
        lambda: editor.screen.click(S.BTN_CANCEL),
        lambda: editor.press(imgui.Key.escape),
    ):
        editor.choose(S.KEYRING_IMPORT)
        editor.pick(ring)
        editor.screen.type(PASSWORD)
        assert editor.keeps(PASSWORD)
        cancel()
        assert not editor.asks()
        assert editor.loaded is None and not editor.keeps(PASSWORD)
    # The next dialog does not have the password of the canceled one.
    editor.choose(S.KEYRING_IMPORT)
    editor.pick(ring)
    editor.screen.click(S.KEYRING_LOAD)
    assert editor.loaded is None and editor.asks()


# --- export -----------------------------------------------------------------------------


@pytest.mark.parametrize("enter", [False, True])
def test_export_writes_the_same_keys_under_the_new_password(
    editor: _Editor, ring: Path, tmp_path: Path, enter: bool
) -> None:
    editor.load(ring)
    assert editor.choose(S.KEYRING_EXPORT).name == "keyring.knxkeys"
    editor.pick(tmp_path / "copy")
    # Not without a password.
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert editor.asks() and not (tmp_path / "copy.knxkeys").exists()
    editor.screen.click(_EXPORT_FIELD)
    editor.screen.type(_NEW)
    if enter:
        editor.press(imgui.Key.enter)
    else:
        editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert not editor.asks() and not editor.keeps(_NEW)
    assert _opened(tmp_path / "copy.knxkeys", _NEW) == _opened(ring, PASSWORD)
    assert editor.plugin.service.path == ring


def _no_folder(folder: Path) -> None:
    folder.rmdir()


def _read_only(folder: Path) -> None:
    folder.chmod(0o500)


@pytest.mark.parametrize(
    "block", [_no_folder, pytest.param(_read_only, marks=_needs_permissions)]
)
@pytest.mark.parametrize("from_project", [False, True])
def test_an_export_that_cannot_be_written(
    secured: _Editor,
    ring: Path,
    tmp_path: Path,
    from_project: bool,
    block: Callable[[Path], None],
) -> None:
    editor = secured
    editor.load(ring)
    loaded = editor.loaded
    folder = tmp_path / "target"
    folder.mkdir()
    editor.choose(S.KEYRING_EXPORT_PROJECT if from_project else S.KEYRING_EXPORT)
    editor.pick(folder / "copy.knxkeys")
    block(folder)
    editor.screen.type(_NEW)
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert editor.asks()
    # The reason is in the words of the system, without the name of the Python error.
    written, reason = CONNECTION_S.CONFIGURED_EXPORT_FAILED.split("{error}")
    (failed,) = (t for t in editor.screen.texts if t.startswith(written))
    assert len(failed) > len(written + reason) and "Error" not in failed
    assert editor.loaded is loaded

    # Possible again, the same dialog writes it.
    if folder.exists():
        folder.chmod(0o700)
    else:
        folder.mkdir()
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert not editor.asks() and not editor.keeps(_NEW)
    assert load_and_decrypt(folder / "copy.knxkeys", _NEW).devices


def test_canceling_the_export_writes_nothing(
    editor: _Editor, ring: Path, tmp_path: Path
) -> None:
    editor.load(ring)
    loaded = editor.loaded
    files = sorted(tmp_path.iterdir())
    editor.choose(S.KEYRING_EXPORT)
    editor.pick(None)
    assert not editor.asks()
    for cancel in (
        lambda: editor.screen.click(S.BTN_CANCEL),
        lambda: editor.press(imgui.Key.escape),
    ):
        editor.choose(S.KEYRING_EXPORT)
        editor.pick(tmp_path / "copy.knxkeys")
        editor.screen.type(_NEW)
        assert editor.keeps(_NEW)
        cancel()
        assert not editor.asks() and not editor.keeps(_NEW)
    # The next dialog does not have the password of the canceled one.
    editor.choose(S.KEYRING_EXPORT)
    editor.pick(tmp_path / "copy.knxkeys")
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert editor.asks()
    assert sorted(tmp_path.iterdir()) == files
    assert editor.loaded is loaded


def test_an_export_of_a_keyring_closed_meanwhile(
    editor: _Editor, ring: Path, tmp_path: Path
) -> None:
    """An MCP client closes it while the password is asked for."""
    editor.load(ring)
    editor.choose(S.KEYRING_EXPORT)
    editor.pick(tmp_path / "copy.knxkeys")
    editor.plugin.service.clear()
    editor.screen.type(_NEW)
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert editor.asks() and S.KEYRING_EMPTY in editor.screen.texts
    editor.screen.click(S.BTN_CANCEL)
    assert not editor.asks() and not (tmp_path / "copy.knxkeys").exists()


# --- another popup in the place of the password dialog ----------------------------------


@pytest.mark.parametrize("item", [S.KEYRING_IMPORT, S.KEYRING_EXPORT])
def test_the_password_dialog_comes_back_after_the_command_palette(
    editor: _Editor, ring: Path, tmp_path: Path, item: str
) -> None:
    out = tmp_path / "copy.knxkeys"
    importing = item == S.KEYRING_IMPORT
    if not importing:
        editor.load(ring)

    for _ in range(2):  # not only the first time
        editor.choose(item)
        editor.pick(ring if importing else out)
        editor.screen.type(PASSWORD[:4])
        editor.open_palette = True
        # The palette stays until it is closed.
        assert not editor.asks() and _PALETTE in editor.screen.texts
        editor.press(imgui.Key.escape)
        assert editor.asks() and _PALETTE not in editor.screen.texts
        # With what was typed before.
        editor.screen.type(PASSWORD[4:])
        editor.screen.click(S.KEYRING_LOAD if importing else S.KEYRING_EXPORT_SAVE)
        assert not editor.asks() and not editor.keeps(PASSWORD)
        if importing:
            assert editor.loaded is not None
            assert material(editor.loaded) == _opened(ring, PASSWORD)
            editor.plugin.service.clear()
        else:
            assert _opened(out, PASSWORD) == _opened(ring, PASSWORD)
            out.unlink()


# --- export from the project ------------------------------------------------------------


@pytest.fixture
def secured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Editor]:
    """The editor with a project that has a secured device, group address and backbone."""
    _, project, _ = _project_with_device(tmp_path)
    project.set_project_name("Office")
    project.set_project_password("project-Password")
    certificate = Fdsk(bytes.fromhex("00FA12345678"), bytes(range(100, 116)))
    project.add_device_certificate(certificate.label)
    (device,) = project.devices
    project.set_secure_commissioning(device, True)
    project.set_backbone_security("On")
    group = project.create_group_address("1/0/1", "Light")
    assert group is not None
    project.set_group_address_security(group, "On")
    yield _Editor(monkeypatch, project)
    project.close()


def _project_keys(project: ProjectService) -> tuple[bytes, bytes, dict[int, bytes]]:
    """The backbone key, the device's Tool Key and the group keys of the project."""
    (device,) = project.devices
    keys = project.device_keys(device)
    backbone = project.secure_backbone()
    tables = project.data_secure_tables()
    assert keys is not None and keys.tool_key is not None
    assert backbone is not None and tables is not None
    return backbone[0], keys.tool_key, tables[0]


def test_export_from_the_project(secured: _Editor, tmp_path: Path) -> None:
    editor = secured
    # Without a keyring loaded.
    assert editor.menu() == {S.KEYRING_IMPORT, S.KEYRING_EXPORT_PROJECT}
    assert editor.choose(S.KEYRING_EXPORT_PROJECT).name == "Office.knxkeys"
    editor.pick(tmp_path / "Office")
    editor.screen.type(_NEW)
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert not editor.asks() and not editor.keeps(_NEW)

    backbone, tool_key, group_keys = _project_keys(editor.project)
    exported = load_and_decrypt(tmp_path / "Office.knxkeys", _NEW)
    assert exported.backbone_key == backbone
    (device,) = editor.project.devices
    assert [(d.individual_address, d.tool_key) for d in exported.devices] == [
        (device.individual_address, tool_key)
    ]
    assert exported.group_keys == group_keys and list(group_keys) == [0x0801]
    assert editor.loaded is None

    # The file can be imported again.
    editor.choose(S.KEYRING_IMPORT)
    editor.pick(tmp_path / "Office.knxkeys")
    editor.screen.type(_NEW)
    editor.screen.click(S.KEYRING_LOAD)
    assert editor.loaded is not None
    assert material(editor.loaded) == material(exported)


def _without_product_data(project: ProjectService) -> UnloadedDevice:
    """Lose the product data of the project's device."""
    catalog = project._catalog  # pyright: ignore[reportPrivateUsage]
    (product,) = catalog.get_products()
    deletion = catalog.delete_product(product.product_ref_id)
    assert deletion is not None
    project.forget_deleted_product(deletion, rebuild=True)
    (device,) = project.unloaded_devices
    assert project.devices == []
    return device


def _export_project(editor: _Editor, path: Path) -> DecryptedKeyring:
    editor.choose(S.KEYRING_EXPORT_PROJECT)
    editor.pick(path)
    editor.screen.type(_NEW)
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert not editor.asks()
    return load_and_decrypt(path, _NEW)


def test_a_device_without_product_data_is_exported_with_its_key(
    secured: _Editor, tmp_path: Path
) -> None:
    editor = secured
    _, tool_key, _ = _project_keys(editor.project)
    device = _without_product_data(editor.project)
    exported = _export_project(editor, tmp_path / "Office.knxkeys")
    assert [(d.individual_address, d.tool_key) for d in exported.devices] == [
        (device.individual_address, tool_key)
    ]
    # Nothing is missing: it has no tunnels.
    assert editor.warnings == []


def test_the_export_says_which_tunnels_and_devices_it_leaves_out(
    secured: _Editor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = secured
    device = _without_product_data(editor.project)
    label = device_label(device)
    core = editor.project._svc  # pyright: ignore[reportPrivateUsage]
    secrets = IpSecrets(
        device_authentication_code="code",
        management_password="management",
        bus_interfaces=[IpBusInterface("M-1_A-1_BI-1", "tunnel")],
    )
    monkeypatch.setattr(core, "ip_secrets", lambda _pid, _node: secrets)
    exported = _export_project(editor, tmp_path / "Office.knxkeys")
    (written,) = exported.devices
    assert (written.management_password, written.authentication) == (
        "management",
        "code",
    )
    assert exported.interfaces == []
    assert editor.warnings == [S.KEYRING_WITHOUT_TUNNELS.format(devices=label)]

    editor.warnings.clear()
    unaddressed = replace(device, individual_address="")
    monkeypatch.setattr(editor.project, "_unloaded_devices", [unaddressed])
    exported = _export_project(editor, tmp_path / "again.knxkeys")
    assert exported.devices == []
    assert editor.warnings == [
        S.KEYRING_WITHOUT_ADDRESS.format(devices=device_label(unaddressed))
    ]


def _refused(path: Path) -> list[str]:
    return [APP_S.EXPORT_OTHER_PROJECT.format(path=path)]


@pytest.mark.parametrize("closed", [False, True])
@pytest.mark.parametrize("password_asked", [False, True])
def test_another_project_is_not_exported(
    secured: _Editor, tmp_path: Path, password_asked: bool, closed: bool
) -> None:
    """Opened by an MCP client, or the project closed, while the file or the password is asked
    for."""
    editor, out = secured, tmp_path / "Office.knxkeys"

    def switch() -> None:
        if closed:
            editor.project.close()
        else:
            editor.project.new(tmp_path / "other.xknx", name="Other")

    editor.choose(S.KEYRING_EXPORT_PROJECT)
    if password_asked:
        editor.pick(out)
        editor.screen.type(_NEW)
        switch()
    else:
        switch()
        editor.pick(out)
    assert not editor.asks() and not editor.keeps(_NEW)
    # The dialog is really gone: nothing is left that takes the clicks of the other windows.
    assert not imgui.get_current_context().open_popup_stack
    assert editor.warnings == _refused(out) and not out.exists()


def test_a_project_opened_while_the_export_waits_for_it_is_not_exported(
    secured: _Editor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another thread has the project when Export is pressed, and has opened another one once
    the export gets it."""
    editor, out = secured, tmp_path / "Office.knxkeys"
    real = ui_mod.dialog_buttons
    threads: list[threading.Thread] = []

    def pressed(*labels: str) -> int | None:
        clicked = real(*labels)
        if clicked == 0:
            locked = threading.Event()

            def work() -> None:
                with editor.project.io_lock:
                    locked.set()
                    time.sleep(0.2)
                    editor.project.new(tmp_path / "other.xknx", name="Other")

            threads.append(threading.Thread(target=work, daemon=True))
            threads[-1].start()
            assert locked.wait(timeout=60)
        return clicked

    editor.choose(S.KEYRING_EXPORT_PROJECT)
    editor.pick(out)
    editor.screen.type(_NEW)
    monkeypatch.setattr(ui_mod, "dialog_buttons", pressed)
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    (thread,) = threads
    thread.join(timeout=60)
    assert not editor.asks() and not editor.keeps(_NEW)
    assert editor.warnings == _refused(out) and not out.exists()


def test_the_export_goes_on_after_save_as(secured: _Editor, tmp_path: Path) -> None:
    editor, out = secured, tmp_path / "Office.knxkeys"
    editor.choose(S.KEYRING_EXPORT_PROJECT)
    editor.pick(out)
    editor.screen.type(_NEW)
    editor.project.save_as(tmp_path / "saved.xknx")
    assert editor.asks()
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert load_and_decrypt(out, _NEW).group_keys == _project_keys(editor.project)[2]
    assert not editor.asks() and editor.warnings == []


def test_the_export_of_the_loaded_keyring_goes_on_with_another_project(
    secured: _Editor, ring: Path, tmp_path: Path
) -> None:
    editor, out = secured, tmp_path / "copy.knxkeys"
    editor.load(ring)
    editor.choose(S.KEYRING_EXPORT)
    editor.pick(out)
    editor.screen.type(_NEW)
    editor.project.close()
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert _opened(out, _NEW) == _opened(ring, PASSWORD)
    assert not editor.asks() and editor.warnings == []


def test_each_export_writes_its_own_keys(
    secured: _Editor, ring: Path, tmp_path: Path
) -> None:
    """With a keyring loaded both are offered, also one after the other was canceled."""
    editor = secured
    editor.load(ring)
    editor.choose(S.KEYRING_EXPORT_PROJECT)
    editor.pick(None)
    editor.choose(S.KEYRING_EXPORT)
    editor.pick(tmp_path / "ring.knxkeys")
    editor.screen.type(_NEW)
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert _opened(tmp_path / "ring.knxkeys", _NEW) == _opened(ring, PASSWORD)
    editor.choose(S.KEYRING_EXPORT_PROJECT)
    editor.pick(tmp_path / "project.knxkeys")
    editor.screen.type(_NEW)
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    exported = load_and_decrypt(tmp_path / "project.knxkeys", _NEW)
    assert exported.group_keys == _project_keys(editor.project)[2]


def test_a_project_without_secured_devices_has_no_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, project, _ = _project_with_device(tmp_path)
    assert _Editor(monkeypatch, project).menu() == {S.KEYRING_IMPORT}
    project.close()


# --- the window -------------------------------------------------------------------------


def _open_all(editor: _Editor) -> None:
    for header in (
        S.KEYRING_DEVICES.format(count=4),
        S.KEYRING_GROUP_ADDRESSES.format(count=1),
        S.KEYRING_INTERFACES.format(count=2),
    ):
        editor.screen.click(header)


def test_the_window_shows_the_keyring_but_no_whole_key(
    secured: _Editor, ring: Path
) -> None:
    editor = secured
    editor.load(ring)
    _open_all(editor)
    texts = editor.screen.texts
    backbone = S.BACKBONE_KEY.format(address="224.0.23.12", key="00112233…")
    assert backbone in texts
    tunnels = texts.index("1.0.1")
    assert texts[tunnels - 1 : tunnels + 3] == ["Tunneling", "1.0.1", "1.0.0", "2"]
    group = texts.index("1/0/1")
    # 1/0/1 is secured in the project too.
    assert texts[group : group + 3] == ["1/0/1", "c0c1c2c3…", "✓"]
    # By address, the device without one and its key included.
    assert texts[texts.index("1.0.5") : texts.index("1.0.5") + 4] == [
        "1.0.5",
        "a0a1a2a3…",
        "1.0.6",
        "-",
    ]
    assert secrets_in("\n".join(editor.shown)) == []


@pytest.mark.parametrize(
    ("style", "address"),
    [
        (GroupAddressStyle.THREE_LEVEL, "1/0/1"),
        (GroupAddressStyle.TWO_LEVEL, "1/1"),
        (GroupAddressStyle.FREE, "2049"),
    ],
)
@pytest.mark.parametrize("security", ["On", "Off"])
def test_a_secured_address_is_found_in_every_style(
    editor: _Editor,
    ring: Path,
    tmp_path: Path,
    style: GroupAddressStyle,
    address: str,
    security: str,
) -> None:
    project = editor.project
    project.new(tmp_path / "style.xknx", group_address_style=style)
    project.set_project_password("project-Password")
    group = project.create_group_address(address, "Light")
    assert group is not None
    project.set_group_address_security(group, security)
    editor.load(ring)
    editor.screen.click(S.KEYRING_GROUP_ADDRESSES.format(count=1))
    texts = editor.screen.texts
    row = texts.index("c0c1c2c3…")
    assert texts[row - 1] == address
    assert ("✓" in texts) == (security == "On")
    project.close()


def test_the_window_shows_three_levels_without_a_project(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ring: Path
) -> None:
    project = ProjectService(CatalogService(tmp_path / "catalog.db"))
    editor = _Editor(monkeypatch, project)
    editor.load(ring)
    editor.screen.click(S.KEYRING_GROUP_ADDRESSES.format(count=1))
    texts = editor.screen.texts
    assert texts[texts.index("c0c1c2c3…") - 1] == "1/0/1"
    assert "✓" not in texts


def test_the_window_is_hidden_shown_and_closed(editor: _Editor, ring: Path) -> None:
    header = S.KEYRING_HEADER.format(project=PROJECT, by="XKNX Editor")

    def shown() -> bool:
        editor.screen.frames(2)
        return header in editor.screen.texts

    editor.load(ring)
    assert shown()
    editor.screen.click(f"menu {S.MENU_SHOW_WINDOW}")
    assert not shown() and editor.loaded is not None
    editor.screen.click(f"menu {S.MENU_SHOW_WINDOW}")
    assert shown()

    # Closed in the window, or in the menu: the keys are gone.
    editor.screen.click(S.KEYRING_CLOSE)
    assert not shown() and editor.loaded is None
    editor.load(ring)
    assert shown()
    editor.screen.click(f"menu {S.KEYRING_CLOSE}")
    assert not shown() and editor.loaded is None
    assert editor.menu() == {S.KEYRING_IMPORT}


def test_the_export_button_of_the_window(
    editor: _Editor, ring: Path, tmp_path: Path
) -> None:
    editor.load(ring)
    editor.screen.click(S.KEYRING_EXPORT)
    editor.pick(tmp_path / "copy.knxkeys")
    editor.screen.type(_NEW)
    editor.screen.click(S.KEYRING_EXPORT_SAVE)
    assert _opened(tmp_path / "copy.knxkeys", _NEW) == _opened(ring, PASSWORD)


# --- what gets out ----------------------------------------------------------------------


def test_no_password_or_key_is_shown_or_logged(
    secured: _Editor,
    ring: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """Import and both exports, successful and not."""
    caplog.set_level(logging.DEBUG)
    editor = secured
    editor.choose(S.KEYRING_IMPORT)
    editor.pick(ring)
    editor.screen.type("wrong-Password")
    editor.screen.click(S.KEYRING_LOAD)
    editor.screen.click(S.BTN_CANCEL)
    editor.load(ring)
    _open_all(editor)
    for item in (S.KEYRING_EXPORT, S.KEYRING_EXPORT_PROJECT):
        for folder in (tmp_path, tmp_path / "none"):
            editor.choose(item)
            editor.pick(folder / "copy.knxkeys")
            editor.screen.type(_NEW)
            editor.screen.click(S.KEYRING_EXPORT_SAVE)
            if editor.asks():
                editor.screen.click(S.BTN_CANCEL)
    log = log_text(editor.log.get_records())
    assert "keyring loaded" in log and log.count("keyring exported") == 2
    backbone, tool_key, group_keys = _project_keys(editor.project)
    more = ("wrong-Password", _NEW, "project-Password", backbone, tool_key)
    printed = "".join(capfd.readouterr())
    for text in ("\n".join(editor.shown), log, caplog.text, printed):
        assert secrets_in(text, *more, *group_keys.values()) == []


def test_a_secret_would_be_found() -> None:
    """The search of the tests above finds each password and key, however a key is written."""
    for password in PASSWORDS:
        assert secrets_in(f"loaded with {password}") == [password]
    for key in KEYS:
        for text in (key.hex(), key.hex().upper(), repr(key), str(list(key))):
            assert secrets_in(text)
