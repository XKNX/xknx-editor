"""Another project opened while an export of the main window asks something, as an MCP client does
it: the file was chosen for the project before, so the one open now is not written there. Save As
goes on with the same project, and so does the export."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui
from sqlalchemy.orm import Session

from editor_gui import file_dialogs, main, settings
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S
from editor_gui.tests.test_project_switch_dialogs import _App, _FileDialog
from xknxeditor.proj.core.knxproj_export import ExportResult
from xknxeditor.proj.core.project_store import StoreFormat
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Project

# pyright: reportPrivateUsage=false


class _ExportApp(_App):
    """Project A is open. Its group address and that of B have the project's letter as name."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        super().__init__(folder, clicks)
        for letter in "BA":
            self.switch(letter)
            self._project_service.create_group_address("1/0/1", f"GA {letter}")
        self._ga_export_options = {}
        self._ga_export_options_requested = False
        self._ga_export_empty_requested = False
        self._export_schema = "23"
        self._export_method = "myknx"
        self._export_remove_unused = False
        self._export_preselect = False
        self._export_pending_dest = None
        self._myknx_prompt_requested = False
        self._myknx_login_thread = None
        self._myknx_username = self._myknx_password = ""
        self._myknx_products = None
        self._myknx_login_error = self._myknx_oauth_user_code = ""
        self._myknx_2fa_prompt = self._myknx_open_oauth_config = False
        self._render_signing_key_modal = MagicMock()
        self._render_myknx_oauth_modal = MagicMock()
        self._render_ets_local_tab = MagicMock()
        self._dongle_steps_wrapped = (("", 0.0), "")
        self._probe_ets = MagicMock()
        self._ets_install = None
        self._ets_backend_ok = True
        self._ets_is5 = False
        self._ets_accept_untested = False
        self._signing_warning_acknowledged = False
        self._signing_warning_requested = False
        self._signing_warning_pending = None
        self._projectstore_format = StoreFormat.ETS6
        self._projectstore_confirm = None
        self._projectstore_confirm_open = False
        self._pending_store_path = None
        self._export_summary = None
        self._export_summary_requested = False
        self._export_summary_incompat_rows = []
        # The projects written, by name.
        self.exported: list[str] = []
        # Opens B right after the next click on a dialog's button, before the click has an effect.
        self.switch_on_click = False

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Window")
            self._poll_dialogs()
            self._render_overwrite_modal()
            self._render_ga_export_options_modal()
            self._render_projectstore_confirm_modal()
            self._render_myknx_sign_modal()
            self._render_export_summary_modal()
            self._render_signing_warning_modal()
            imgui.end()
            imgui.end_frame()
            if self._myknx_thread is not None:
                self._myknx_thread.join(timeout=10)

    def wrote(self, source: Path) -> None:
        engine = make_engine(url_for(source))
        with Session(engine) as session:
            self.exported.append(session.query(Project).one().name)
        engine.dispose()


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_ExportApp]:
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: config)
    monkeypatch.setattr(main, "config_dir", lambda: config)
    monkeypatch.setattr(main, "signing_key_is_placeholder", lambda: False)
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "ProgramData"))
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = _ExportApp(tmp_path, Clicks(monkeypatch, main))

    def export(source: Path, dest: Path, **_options: Any) -> ExportResult:
        made.wrote(source)
        dest.write_bytes(b"exported")
        return ExportResult(schema="23")

    def sign(_staged: Path, dest: str, **_options: Any) -> SimpleNamespace:
        Path(dest).write_bytes(b"signed")
        return SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )

    def write_store(
        folder: Path, project: Project, *_args: Any, **_options: Any
    ) -> SimpleNamespace:
        made.exported.append(project.name)
        return SimpleNamespace(pid=folder.name)

    monkeypatch.setattr(main, "export_knxproj", export)
    monkeypatch.setattr(main, "ets_local_sign", sign)
    monkeypatch.setattr(main, "write_project_store", write_store)
    buttons = main.dialog_buttons

    def dialog_buttons(*labels: str, **options: Any) -> int | None:
        clicked = buttons(*labels, **options)
        if clicked is not None and made.switch_on_click:
            made.switch_on_click = False
            made.switch()
        return clicked

    monkeypatch.setattr(main, "dialog_buttons", dialog_buttons)
    yield made
    made._project_service.close()
    imgui.destroy_context(context)


@pytest.fixture
def dialog(monkeypatch: pytest.MonkeyPatch) -> _FileDialog:
    """Every file and folder dialog, one after the other."""
    made = _FileDialog()

    def show(*_args: Any, **_options: Any) -> _FileDialog:
        made.answer = None
        return made

    for name in ("save_file", "select_folder", "open_file"):
        monkeypatch.setattr(file_dialogs, name, show)
    return made


def _popup_open() -> bool:
    return bool(imgui.get_current_context().open_popup_stack)


def _refused(path: Path) -> list[str]:
    return [S.EXPORT_OTHER_PROJECT.format(path=path)]


# --- .knxproj ----------------------------------------------------------------------------------


@pytest.fixture
def target(tmp_path: Path) -> Path:
    return tmp_path / "chosen.knxproj"


def _choose(app: _ExportApp, dialog: _FileDialog, target: Path) -> None:
    app._export_knxproj()
    app.frames()
    dialog.answer = str(target)
    app.frames()


@pytest.mark.parametrize("exists", [False, True])
def test_a_project_opened_during_the_file_dialog_is_not_exported(
    app: _ExportApp, dialog: _FileDialog, target: Path, exists: bool
) -> None:
    if exists:
        target.write_bytes(b"kept")
    app._export_knxproj()
    app.frames()
    app.switch()
    dialog.answer = str(target)
    app.frames()
    # Neither asked to replace the file nor how to sign.
    assert not _popup_open()
    assert app.told == _refused(target)
    assert not app.press(S.MYKNX_SIGN_SKIP)
    assert app.exported == []


def test_a_project_opened_while_replacing_the_file_is_asked_is_not_exported(
    app: _ExportApp, dialog: _FileDialog, target: Path
) -> None:
    target.write_bytes(b"kept")
    _choose(app, dialog, target)
    app.switch()
    assert app.press(S.BTN_OVERWRITE)
    assert not _popup_open()
    assert not app.press(S.MYKNX_SIGN_SKIP)
    assert target.read_bytes() == b"kept"
    assert app.told == _refused(target)


@pytest.mark.parametrize("closed", [False, True], ids=["other", "closed"])
def test_the_sign_dialog_closes_with_its_project(
    app: _ExportApp, dialog: _FileDialog, target: Path, closed: bool
) -> None:
    _choose(app, dialog, target)
    assert _popup_open()
    if closed:
        app._project_service.close()
    else:
        app.switch()
    app.press(S.MYKNX_SIGN_SKIP)
    assert not _popup_open()
    assert app.exported == []
    assert app.told == _refused(target)


@pytest.mark.parametrize(
    ("method", "button"), [("myknx", "MYKNX_SIGN_SKIP"), ("ets", "MYKNX_ETS_CONFIRM")]
)
def test_a_project_opened_right_after_the_click_is_not_exported(
    app: _ExportApp, dialog: _FileDialog, target: Path, method: str, button: str
) -> None:
    app._export_method = method
    app._ets_install = MagicMock() if method == "ets" else None
    _choose(app, dialog, target)
    app.switch_on_click = True
    assert app.press(getattr(S, button))
    assert app.exported == []
    assert not target.exists()
    assert app.told == _refused(target)


@pytest.mark.parametrize(
    ("method", "button"), [("myknx", "MYKNX_SIGN_SKIP"), ("ets", "MYKNX_ETS_CONFIRM")]
)
def test_the_export_goes_on_after_save_as(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    tmp_path: Path,
    method: str,
    button: str,
) -> None:
    app._export_method = method
    app._ets_install = MagicMock() if method == "ets" else None
    app._export_knxproj()
    app.frames()
    app._project_service.save_as(tmp_path / "copy.xknx")
    dialog.answer = str(target)
    app.frames()
    app._project_service.save_as(tmp_path / "copy 2.xknx")
    app.frames()
    assert app.press(getattr(S, button))
    assert app.exported == ["A"]
    assert target.exists()


def _warned(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The warning about the signing key is open."""
    monkeypatch.setattr(main, "signing_key_is_placeholder", lambda: True)
    _choose(app, dialog, target)
    assert app.press(S.MYKNX_SIGN_SKIP)
    app.frames()
    assert _popup_open()


def test_the_signing_key_warning_closes_with_its_project(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _warned(app, dialog, target, monkeypatch)
    app.switch()
    app.press(S.SIGNING_WARNING_EXPORT_ANYWAY)
    assert not _popup_open()
    assert app.exported == []
    assert app.told == _refused(target)
    # Nobody has read it: the next export warns again.
    assert not app._signing_warning_acknowledged


def test_the_signing_key_warning_stays_after_save_as(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _warned(app, dialog, target, monkeypatch)
    app._project_service.save_as(tmp_path / "copy.xknx")
    app.frames()
    assert app.press(S.SIGNING_WARNING_EXPORT_ANYWAY)
    assert app.exported == ["A"]


class _Portal(_FileDialog):
    error = "no portal"
    selected_filter = ""

    def __init__(self, *_args: Any, **_options: Any) -> None:
        super().__init__()


@pytest.mark.parametrize("switch", [True, False])
def test_the_dialog_after_a_portal_error_belongs_to_the_same_project(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
    switch: bool,
) -> None:
    monkeypatch.setattr(main, "PortalSaveDialog", _Portal)
    monkeypatch.setattr(main.sys, "platform", "linux")
    app._export_knxproj()
    portal = app._export_knxproj_dialog
    assert isinstance(portal, _Portal)
    portal.answer = ""
    app.frames()
    assert app._export_knxproj_dialog is dialog
    if switch:
        app.switch()
    dialog.answer = str(target)
    app.frames()
    assert app.press(S.MYKNX_SIGN_SKIP) is not switch
    assert app.exported == ([] if switch else ["A"])
    assert (_refused(target)[0] in app.told) is switch


def test_no_second_file_dialog_for_a_project_that_is_not_open_any_more(
    app: _ExportApp, dialog: _FileDialog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "PortalSaveDialog", _Portal)
    monkeypatch.setattr(main.sys, "platform", "linux")
    app._export_knxproj()
    portal = app._export_knxproj_dialog
    assert isinstance(portal, _Portal)
    app.switch()
    portal.answer = ""
    app.frames()
    assert app._export_knxproj_dialog is None
    assert _refused(Path("A.knxproj"))[0] in app.told


# --- Export Complete ---------------------------------------------------------------------------


@pytest.fixture
def removed(app: _ExportApp, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The devices removed. The export says that the ETS version chosen cannot read device 7."""
    ids: list[int] = []
    monkeypatch.setattr(app._project_service, "remove_device", ids.append)
    monkeypatch.setattr(main, "devices_of_manufacturers", lambda *_: [(7, "1.1.7")])
    export = main.export_knxproj

    def incompatible(*args: Any, **options: Any) -> ExportResult:
        result = export(*args, **options)
        result.schema_incompatible_products = ["M-0001"]
        return result

    monkeypatch.setattr(main, "export_knxproj", incompatible)
    return ids


def _exported(app: _ExportApp, dialog: _FileDialog, target: Path) -> None:
    _choose(app, dialog, target)
    assert app.press(S.MYKNX_SIGN_SKIP)
    assert app.exported == ["A"]


@pytest.mark.parametrize("shown", [True, False], ids=["open", "about to open"])
def test_devices_are_not_removed_from_the_project_opened_after_the_export(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    removed: list[int],
    shown: bool,
) -> None:
    _exported(app, dialog, target)
    if shown:
        app.frames()
        assert _popup_open()
    else:
        app._export_summary_requested = True
    app.switch()
    app.press(S.EXPORT_INCOMPAT_REMOVE(1))
    app.press(S.EXPORT_INCOMPAT_REMOVE(0))
    assert removed == []
    assert app.exported == ["A"]
    # What was exported can still be read.
    assert app.press(S.EXPORT_SUMMARY_CLOSE)


def test_devices_are_not_removed_from_a_project_opened_right_after_the_click(
    app: _ExportApp, dialog: _FileDialog, target: Path, removed: list[int]
) -> None:
    _exported(app, dialog, target)
    app.frames()
    app.switch_on_click = True
    assert app.press(S.EXPORT_INCOMPAT_REMOVE(1))
    assert removed == []
    assert app.exported == ["A"]
    assert _refused(target)[0] in app.told


def test_devices_are_removed_and_exported_again_after_save_as(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    removed: list[int],
    tmp_path: Path,
) -> None:
    _exported(app, dialog, target)
    app._project_service.save_as(tmp_path / "copy.xknx")
    app.frames()
    assert app.press(S.EXPORT_INCOMPAT_REMOVE(1))
    assert removed == [7]
    assert app.exported == ["A", "A"]


# --- group addresses ---------------------------------------------------------------------------


def test_the_group_address_options_close_with_their_project(
    app: _ExportApp, dialog: _FileDialog
) -> None:
    app._export_ga_export()
    app.frames()
    assert _popup_open()
    app.switch()
    app.press(S.BTN_EXPORT)
    assert not _popup_open()
    assert app._export_ga_export_dialog is None


def test_the_group_address_options_do_not_open_for_another_project(
    app: _ExportApp, dialog: _FileDialog
) -> None:
    app._export_ga_export()
    app.switch()
    app.frames()
    assert not _popup_open()


def _ga_dialog(app: _ExportApp) -> None:
    app._export_ga_export()
    app.frames()
    assert app.press(S.BTN_EXPORT)


@pytest.mark.parametrize("exists", [False, True])
def test_group_addresses_of_a_project_opened_during_the_file_dialog_are_not_exported(
    app: _ExportApp, dialog: _FileDialog, tmp_path: Path, exists: bool
) -> None:
    target = tmp_path / "ga.xml"
    if exists:
        target.write_bytes(b"kept")
    _ga_dialog(app)
    app.switch()
    dialog.answer = str(target)
    app.frames()
    assert not _popup_open()
    assert target.exists() is exists
    assert app.told == _refused(target)


@pytest.mark.parametrize("after_click", [False, True])
def test_group_addresses_of_another_project_do_not_replace_the_file(
    app: _ExportApp, dialog: _FileDialog, tmp_path: Path, after_click: bool
) -> None:
    target = tmp_path / "ga.xml"
    target.write_bytes(b"kept")
    _ga_dialog(app)
    dialog.answer = str(target)
    app.frames()
    if after_click:
        app.switch_on_click = True
    else:
        app.switch()
    assert app.press(S.BTN_OVERWRITE)
    assert target.read_bytes() == b"kept"
    assert app.told == _refused(target)


def test_the_group_address_export_goes_on_after_save_as(
    app: _ExportApp, dialog: _FileDialog, tmp_path: Path
) -> None:
    target = tmp_path / "ga.xml"
    app._export_ga_export()
    app.frames()
    app._project_service.save_as(tmp_path / "copy.xknx")
    app.frames()
    assert app.press(S.BTN_EXPORT)
    app._project_service.save_as(tmp_path / "copy 2.xknx")
    dialog.answer = str(target)
    app.frames()
    assert "GA A" in target.read_text(encoding="utf-8")


# --- ETS ProjectStore --------------------------------------------------------------------------


def _choose_store(app: _ExportApp, dialog: _FileDialog, target: Path) -> None:
    """The way with a dongle was chosen; the folder of the ETS is asked for."""
    app._export_method = "dongle"
    _choose(app, dialog, target)
    assert app.press(S.MYKNX_DONGLE_EXPORT_STORE)
    assert app._projectstore_dialog is dialog


def _store(tmp_path: Path, *, guid: bool = True) -> Path:
    store = tmp_path / "ETS6" / "ProjectStore"
    store.mkdir(parents=True)
    if guid:
        installer = store.parent / "Installer"
        installer.mkdir()
        (installer / "installer.guid").write_text("8084aff1")
    return store


def test_a_project_opened_during_the_folder_dialog_is_not_put_in_the_store(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> None:
    store = _store(tmp_path)
    _choose_store(app, dialog, target)
    app.switch()
    dialog.answer = str(store)
    app.frames()
    assert app.exported == []
    assert app.told == _refused(store)


@pytest.mark.parametrize("switch", ["before", "during", None])
def test_the_store_export_that_asks_for_the_installer_guid(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    switch: str | None,
) -> None:
    store = _store(tmp_path, guid=False)
    guid = tmp_path / "installer.guid"
    guid.write_text("8084aff1")
    _choose_store(app, dialog, target)
    guid_dialog = _FileDialog()
    monkeypatch.setattr(file_dialogs, "open_file", lambda *_a, **_k: guid_dialog)
    monkeypatch.setattr(guid_dialog, "result", lambda: [str(guid)])
    if switch == "before":
        app.switch()
    dialog.answer = str(store)
    app.frames()
    if switch == "before":
        # Not asked for another file first.
        assert app._installer_guid_dialog is None
    else:
        assert app._installer_guid_dialog is guid_dialog
        if switch == "during":
            app.switch()
        guid_dialog.answer = str(guid)
        app.frames()
    assert app.exported == ([] if switch else ["A"])
    assert (_refused(store)[0] in app.told) is (switch is not None)


def _store_question(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> Path:
    """The store has a folder of project A already."""
    store = _store(tmp_path)
    assert app._project_service.pid is not None
    (store / app._project_service.pid).mkdir()
    _choose_store(app, dialog, target)
    dialog.answer = str(store)
    app.frames()
    assert _popup_open()
    return store


_STORE_BUTTONS = pytest.mark.parametrize(
    "button", ["MYKNX_DONGLE_OVERWRITE", "MYKNX_DONGLE_NEW_COPY"]
)


@_STORE_BUTTONS
def test_the_question_about_the_store_folder_closes_with_its_project(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path, button: str
) -> None:
    store = _store_question(app, dialog, target, tmp_path)
    app.switch()
    app.press(getattr(S, button))
    assert not _popup_open()
    assert app.exported == []
    assert app.told == _refused(store)
    # The next export can ask again.
    assert app._projectstore_confirm is None
    assert not app._projectstore_confirm_open


@_STORE_BUTTONS
def test_a_project_opened_right_after_the_click_is_not_put_in_the_store(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path, button: str
) -> None:
    store = _store_question(app, dialog, target, tmp_path)
    app.switch_on_click = True
    assert app.press(getattr(S, button))
    assert app.exported == []
    assert app.told == _refused(store)


@_STORE_BUTTONS
def test_the_store_export_goes_on_after_save_as(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path, button: str
) -> None:
    _store_question(app, dialog, target, tmp_path)
    app._project_service.save_as(tmp_path / "copy.xknx")
    app.frames()
    assert app.press(getattr(S, button))
    assert app.exported == ["A"]
