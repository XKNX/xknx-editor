"""Another project opened while an export of the main window asks something, as an MCP client does
it: the file was chosen for the project before, so the one open now is not written there. Save As
goes on with the same project, and so does the export."""

from __future__ import annotations

import base64
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui import file_dialogs
from editor_gui.app import knxproj_export
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.project_switch_dialogs_support import _FileDialog
from editor_gui.tests.project_switch_exports_support import (
    _ETS_FOUND,
    _choose,
    _ExportApp,
    _popup_open,
    app,
    dialog,
    dialogs,
    target,
)
from xknxeditor.app import export_snapshot
from xknxeditor.proj.core.knxproj_export import ExportResult
from xknxeditor.proj.core.project_store_left_out import (
    LeftOut,
    LeftOutGroup,
    LeftOutKind,
)
from xknxeditor.proj.models import GroupAddress

# pyright: reportPrivateUsage=false

__all__ = ["app", "dialog", "dialogs", "target"]  # the fixtures


def _refused(path: Path) -> list[str]:
    return [S.EXPORT_OTHER_PROJECT.format(path=path)]


# --- .knxproj ----------------------------------------------------------------------------------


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
    assert not app.press(S.BTN_EXPORT)
    assert app.exported == []


def test_a_project_opened_while_replacing_the_file_is_asked_is_not_exported(
    app: _ExportApp, dialog: _FileDialog, target: Path
) -> None:
    target.write_bytes(b"kept")
    _choose(app, dialog, target)
    app.switch()
    assert app.press(S.BTN_OVERWRITE)
    assert not _popup_open()
    assert not app.press(S.BTN_EXPORT)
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
    app.frames(1)
    assert not _popup_open()
    assert app.told == _refused(target)
    app.press(S.BTN_EXPORT)
    assert app.exported == []


@pytest.mark.parametrize("method", ["none", "ets"])
def test_a_project_opened_right_after_the_click_is_not_exported(
    app: _ExportApp, dialog: _FileDialog, target: Path, method: str
) -> None:
    app._export_method = method
    app._ets_detection = _ETS_FOUND
    _choose(app, dialog, target)
    app.switch_on_click = True
    assert app.press(S.BTN_EXPORT)
    assert app.exported == []
    assert not target.exists()
    assert app.told == _refused(target)


@pytest.mark.parametrize("method", ["none", "ets"])
def test_the_export_goes_on_after_save_as(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    tmp_path: Path,
    method: str,
) -> None:
    app._export_method = method
    app._ets_detection = _ETS_FOUND
    app._export_knxproj()
    app.frames()
    app._project_service.save_as(tmp_path / "copy.xknx")
    dialog.answer = str(target)
    app.frames()
    app._project_service.save_as(tmp_path / "copy 2.xknx")
    app.frames()
    assert app.press(S.BTN_EXPORT)
    assert app.exported == ["A"]
    assert target.exists()


def _warned(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The warning about the signing key is open."""
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: True)
    _choose(app, dialog, target)
    assert app.press(S.BTN_EXPORT)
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
    app.frames(1)
    assert not _popup_open()
    app.press(S.SIGNING_WARNING_EXPORT_ANYWAY)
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


def _with_the_key_dialog(app: _ExportApp) -> None:
    """The warning opens the real Signing Key dialog (its content is not drawn)."""
    app._render_signing_key_modal = partial(KnxGuiApp._render_signing_key_modal, app)


def test_the_signing_key_warning_names_the_setting(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    texts: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", texts.append)
    _warned(app, dialog, target, monkeypatch)
    (warning,) = {text for text in texts if S.SIGNING_KEY_PLACE in text}
    app._settings_page_list = None
    monkeypatch.setattr(hello_imgui, "get_runner_params", MagicMock())
    general = next(page for page in app._settings_pages() if page.key == "general")
    setting = next(s for s in general.settings if s.key == "signing_key")
    assert (
        f"{S.SETTINGS_TITLE} > {general.title()} > {setting.label()}"
        == S.SIGNING_KEY_PLACE
    )
    assert "{" not in warning


def test_the_signing_key_warning_exports_once_a_key_is_set(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _with_the_key_dialog(app)
    _warned(app, dialog, target, monkeypatch)
    assert app.press(S.SIGNING_KEY_BUTTON)
    app._signing_plugin.render_contents.assert_called()
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: False)
    app.frames()
    # Not before the dialog is closed: another key may still be entered.
    assert app.exported == []
    assert app.press(S.SIGNING_KEY_CLOSE)
    assert app.exported == ["A"]
    # Nobody chose to export without a key: without one, the next export warns again.
    assert not app._signing_warning_acknowledged


def test_the_signing_key_warning_stays_when_no_key_was_set(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _with_the_key_dialog(app)
    _warned(app, dialog, target, monkeypatch)
    # Not even tried again, which would close the warning and open it anew.
    app._do_export_knxproj = MagicMock()
    assert app.press(S.SIGNING_KEY_BUTTON)
    assert app.press(S.SIGNING_KEY_CLOSE)
    app._do_export_knxproj.assert_not_called()
    assert _popup_open()
    assert app.press(S.BTN_CANCEL)
    assert app.exported == []
    assert not _popup_open()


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
    patch_app_global(monkeypatch, "PortalSaveDialog", _Portal)
    patch_app_global(monkeypatch, "sys", SimpleNamespace(platform="linux"))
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
    assert app.press(S.BTN_EXPORT) is not switch
    assert app.exported == ([] if switch else ["A"])
    assert (_refused(target)[0] in app.told) is switch


def test_no_second_file_dialog_for_a_project_that_is_not_open_any_more(
    app: _ExportApp, dialog: _FileDialog, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch_app_global(monkeypatch, "PortalSaveDialog", _Portal)
    patch_app_global(monkeypatch, "sys", SimpleNamespace(platform="linux"))
    app._export_knxproj()
    portal = app._export_knxproj_dialog
    assert isinstance(portal, _Portal)
    app.switch()
    portal.answer = ""
    app.frames()
    assert app._export_knxproj_dialog is None
    assert _refused(Path("A.knxproj"))[0] in app.told


@pytest.mark.parametrize("switch", [True, False])
def test_a_file_chosen_in_the_portal_is_exported_only_from_its_project(
    app: _ExportApp,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
    switch: bool,
) -> None:
    target.write_bytes(b"kept")
    monkeypatch.setattr(_Portal, "error", "")
    monkeypatch.setattr(_Portal, "selected_filter", S.FILE_DIALOG_ETS5_FILTER)
    patch_app_global(monkeypatch, "PortalSaveDialog", _Portal)
    patch_app_global(monkeypatch, "sys", SimpleNamespace(platform="linux"))
    app._export_knxproj()
    portal = app._export_knxproj_dialog
    assert isinstance(portal, _Portal)
    if switch:
        app.switch()
    portal.answer = str(target)
    app.frames()
    # The portal has asked already whether to replace the file.
    assert app.press(S.BTN_EXPORT) is not switch
    assert app.exported == ([] if switch else ["A"])
    assert (target.read_bytes() == b"kept") is switch
    assert (_refused(target)[0] in app.told) is switch
    if not switch:
        assert app._export_schema == "20"


# --- Export Complete (opened later: see test_project_switch_dialogs.py) -------------------------


@pytest.fixture
def incompatible(app: _ExportApp, monkeypatch: pytest.MonkeyPatch) -> None:
    """The export says that the ETS version chosen cannot read device 7."""
    patch_app_global(monkeypatch, "devices_of_manufacturers", lambda *_: [(7, "1.1.7")])
    export = export_snapshot.export_knxproj

    def export_incompatible(*args: Any, **options: Any) -> ExportResult:
        result = export(*args, **options)
        result.schema_incompatible_products = ["M-0001"]
        return result

    monkeypatch.setattr(export_snapshot, "export_knxproj", export_incompatible)


def _exported(app: _ExportApp, dialog: _FileDialog, target: Path) -> None:
    _choose(app, dialog, target)
    assert app.press(S.BTN_EXPORT)
    assert app.exported == ["A"]


@pytest.mark.usefixtures("incompatible")
def test_a_project_opened_right_after_the_click_is_not_exported_without_devices(
    app: _ExportApp, dialog: _FileDialog, target: Path
) -> None:
    _exported(app, dialog, target)
    app.frames()
    app.switch_on_click = True
    assert app.press(S.EXPORT_INCOMPAT_LEAVE_OUT(1))
    assert app.exported == ["A"]
    assert _refused(target)[0] in app.told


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


def test_the_question_about_the_store_folder_closes_with_its_project(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> None:
    store = _store_question(app, dialog, target, tmp_path)
    app.switch()
    app.frames(1)
    assert not _popup_open()
    assert app.told == _refused(store)
    app.press(S.MYKNX_DONGLE_OVERWRITE)
    assert app.exported == []


@pytest.mark.parametrize("switch", [True, False])
def test_the_question_about_the_store_folder_opens_again_after_another_dialog(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path, switch: bool
) -> None:
    store = _store_question(app, dialog, target, tmp_path)
    app.replace_popup()
    if switch:
        app.switch()
        app.frames()
        assert app.told == _refused(store)
        assert not _popup_open()
        # B asks about its own folder.
        assert app._project_service.pid is not None
        (store / app._project_service.pid).mkdir(exist_ok=True)
        _choose_store(app, dialog, target)
        dialog.answer = str(store)
    app.frames()
    assert _popup_open()
    assert app.press(S.MYKNX_DONGLE_OVERWRITE)
    assert app.exported == ["B" if switch else "A"]


@_STORE_BUTTONS
def test_a_project_opened_right_after_the_click_is_not_put_in_the_store(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path, button: str
) -> None:
    store = _store_question(app, dialog, target, tmp_path)
    app.switch_on_click = True
    assert app.press(getattr(S, button))
    assert app.exported == []
    assert app.told == _refused(store)


@pytest.mark.parametrize("in_the_store", [True, False])
@_STORE_BUTTONS
def test_the_store_export_goes_on_after_save_as(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    tmp_path: Path,
    button: str,
    in_the_store: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _store_question(app, dialog, target, tmp_path)
    if in_the_store:
        monkeypatch.setattr(knxproj_export, "_projectstore_dir", lambda _format: store)
    app._project_service.save_as(tmp_path / "copy.xknx")
    app.frames()
    assert app.press(getattr(S, button))
    assert app.exported == ["A"]
    # Also after this way the user is told whether ETS opens it, and what is left to do.
    result = app._ets_result
    assert result is not None
    opens, _, left_to_do = result.partition("\n\n")
    assert opens == S.EXPORT_OPENS.format(ets="ETS 6")
    if in_the_store:
        assert left_to_do == S.MYKNX_DONGLE_DONE
    else:
        start, end = S.MYKNX_DONGLE_COPY.split("{folder}")
        assert left_to_do.startswith(f"{start}P-") and left_to_do.endswith(end)


def test_an_open_installer_guid_dialog_belongs_to_the_export_it_was_opened_for(
    app: _ExportApp,
    dialogs: list[_FileDialog],
    target: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _store(tmp_path, guid=False)
    guid = tmp_path / "installer.guid"
    guid.write_text("8084aff1")
    app._export_method = "dongle"

    def choose() -> None:
        app._export_knxproj()
        dialogs[-1].answer = str(target)
        app.frames()
        assert app.press(S.MYKNX_DONGLE_EXPORT_STORE)

    choose()
    dialogs[-1].answer = str(store)
    app.frames()
    guid_dialog = app._installer_guid_dialog
    assert guid_dialog is dialogs[-1]
    app.switch()
    choose()
    assert app._projectstore_dialog is dialogs[-1]
    monkeypatch.setattr(guid_dialog, "result", lambda: [str(guid)])
    guid_dialog.answer = str(guid)
    app.frames()
    assert app.exported == []
    assert app.told == _refused(store)


# --- what the ProjectStore leaves out -----------------------------------------------------------


def _ask_left_out(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> Path:
    """Project A has two trades, and the store is chosen."""
    for name in ("Lighting", "Heating"):
        app._project_service.create_trade(None, name)
    store = _store(tmp_path)
    _choose_store(app, dialog, target)
    dialog.answer = str(store)
    app.frames()
    return store


def test_the_user_reads_what_is_left_out_before_anything_is_written(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> None:
    shown: list[str] = []
    wrapped = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        shown.append(text)
        wrapped(text)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(imgui, "text_wrapped", text_wrapped)
        _ask_left_out(app, dialog, target, tmp_path)
    assert _popup_open()
    assert S.PROJECTSTORE_LEFT_OUT_PROMPT in shown
    assert "Project\n- Trades (2)" in shown
    assert app.exported == []
    assert app.press(S.SIGNING_WARNING_EXPORT_ANYWAY)
    assert app.exported == ["A"]


def test_cancel_writes_nothing(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> None:
    store = _ask_left_out(app, dialog, target, tmp_path)
    assert app.press(S.BTN_CANCEL)
    app.frames()
    assert not _popup_open()
    assert app.exported == []
    assert list(store.iterdir()) == []


def test_the_question_about_what_is_left_out_closes_with_its_project(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> None:
    store = _ask_left_out(app, dialog, target, tmp_path)
    app.switch()
    app.frames()
    assert not _popup_open()
    assert app.told == _refused(store)
    assert app.exported == []


def test_the_other_questions_follow_the_one_about_what_is_left_out(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> None:
    app._project_service.create_trade(None, "Lighting")
    _store_question(app, dialog, target, tmp_path)
    assert app.press(S.SIGNING_WARNING_EXPORT_ANYWAY)
    assert app.exported == []
    assert app.press(S.MYKNX_DONGLE_OVERWRITE)
    assert app.exported == ["A"]


def test_the_list_has_a_heading_per_group_and_numbers_only_where_they_tell_something() -> (
    None
):
    left_out = [
        LeftOut(LeftOutKind.SERIAL_NUMBER, 12),
        LeftOut(LeftOutKind.SECURITY, 3),
        LeftOut(LeftOutKind.IP_ROUTING, 1),
        LeftOut(LeftOutKind.BCU_KEY, 1),
    ]
    assert knxproj_export.left_out_notice(left_out) == (
        "Devices\n"
        "- Devices with a serial number (12)\n"
        "- Devices with keys or passwords of KNX Secure (3)\n\n"
        "Topology\n"
        "- Multicast address or key of the IP routing\n\n"
        "Project\n"
        "- The project's own BCU key"
    )


def test_every_kind_has_a_text() -> None:
    assert list(S.PROJECTSTORE_LEFT_OUT_KINDS) == list(LeftOutKind)
    assert list(S.PROJECTSTORE_LEFT_OUT_GROUPS) == list(LeftOutGroup)


# --- two exports at once -----------------------------------------------------------------------


@pytest.mark.parametrize("confirmed", [False, True])
def test_an_open_group_address_dialog_belongs_to_the_export_it_was_opened_for(
    app: _ExportApp, dialogs: list[_FileDialog], tmp_path: Path, confirmed: bool
) -> None:
    target = tmp_path / "ga.xml"
    _ga_dialog(app)
    first = dialogs[-1]
    app.switch()
    app._export_ga_export()
    app.frames()
    if confirmed:
        assert app.press(S.BTN_EXPORT)
        assert dialogs[-1] is not first
        first = dialogs[-1]
    first.answer = str(target)
    app.frames()
    if confirmed:
        assert "GA B" in target.read_text(encoding="utf-8")
    else:
        assert not target.exists()
        assert app.told == _refused(target)


def test_refusing_the_export_of_one_project_does_not_refuse_that_of_the_next(
    app: _ExportApp, dialogs: list[_FileDialog], target: Path, tmp_path: Path
) -> None:
    target.write_bytes(b"kept")
    app._export_knxproj()
    dialogs[-1].answer = str(target)
    app.frames()
    assert _popup_open()
    app.switch()
    app._export_knxproj()
    assert app.press(S.BTN_OVERWRITE)
    assert app.told == _refused(target)
    dialogs[-1].answer = str(tmp_path / "b.knxproj")
    app.frames()
    assert app.press(S.BTN_EXPORT)
    assert app.exported == ["B"]
    assert target.read_bytes() == b"kept"
    assert app.told == _refused(target)


def test_the_sign_dialog_keeps_its_project_when_the_next_export_is_chosen(
    app: _ExportApp, dialogs: list[_FileDialog], target: Path
) -> None:
    app._export_knxproj()
    dialogs[-1].answer = str(target)
    app.frames()
    app.switch()
    app._export_knxproj()
    app.press(S.BTN_EXPORT)
    assert app.exported == []
    assert app.told == _refused(target)


def test_save_as_is_not_refused_for_an_export_answered_at_the_same_time(
    app: _ExportApp, dialogs: list[_FileDialog], target: Path, tmp_path: Path
) -> None:
    copy = tmp_path / "copy.xknx"
    copy.write_bytes(b"replaced")
    app._export_knxproj()
    app.switch()
    app._save_as()
    dialogs[0].answer, dialogs[1].answer = str(target), str(copy)
    app.frames()
    assert app.press(S.BTN_OVERWRITE)
    assert app._project_service.path == copy
    assert app.told == [*_refused(target), S.SAVE_AS_OK.format(name=copy.name)]


# --- a dialog closed by another one ------------------------------------------------------------


def test_the_sign_dialog_opens_again_after_another_dialog(
    app: _ExportApp, dialog: _FileDialog, target: Path
) -> None:
    _choose(app, dialog, target)
    app.replace_popup()
    app.frames()
    assert app.press(S.BTN_EXPORT)
    assert app.exported == ["A"]
    # Nothing is left that a later project would be told about.
    app.switch()
    app.frames()
    assert app.told == []


def test_the_signing_key_warning_opens_again_after_another_dialog(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _warned(app, dialog, target, monkeypatch)
    app.replace_popup()
    app.frames()
    assert app.press(S.SIGNING_WARNING_EXPORT_ANYWAY)
    assert app.exported == ["A"]


@pytest.mark.parametrize("key", [imgui.Key.enter, imgui.Key.escape])
def test_the_key_that_closed_the_other_dialog_does_not_answer_the_warning(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    monkeypatch: pytest.MonkeyPatch,
    key: imgui.Key,
) -> None:
    _warned(app, dialog, target, monkeypatch)
    app.replace_popup()
    imgui.get_io().add_key_event(key, True)
    app.frames()
    assert _popup_open()
    assert app.exported == []
    assert not app._signing_warning_acknowledged


@pytest.mark.parametrize("switch", [True, False])
def test_the_question_whether_to_replace_a_file_opens_again_after_another_dialog(
    app: _ExportApp, dialog: _FileDialog, target: Path, switch: bool
) -> None:
    target.write_bytes(b"kept")
    _choose(app, dialog, target)
    app.replace_popup()
    if switch:
        app.switch()
    app.frames()
    assert app.press(S.BTN_OVERWRITE)
    assert app.told == (_refused(target) if switch else [])
    # The next export is asked about too.
    _choose(app, dialog, target)
    if not switch:
        assert app.press(S.BTN_EXPORT)
        assert app.exported == ["A"]
        return
    assert app.press(S.BTN_OVERWRITE)
    assert app.press(S.BTN_EXPORT)
    assert app.exported == ["B"]


# --- the project lock --------------------------------------------------------------------------


def test_an_export_waiting_for_the_lock_does_not_write_the_project_opened_meanwhile(
    app: _ExportApp, dialog: _FileDialog, target: Path
) -> None:
    _choose(app, dialog, target)
    app.switch_while_waiting = True
    assert app.press(S.BTN_EXPORT)
    assert app.exported == []
    assert app.told == _refused(target)


def test_group_addresses_waiting_for_the_lock_are_not_those_of_the_project_opened_meanwhile(
    app: _ExportApp, dialog: _FileDialog, tmp_path: Path
) -> None:
    target = tmp_path / "ga.xml"
    target.write_bytes(b"kept")
    _ga_dialog(app)
    dialog.answer = str(target)
    app.frames()
    app.switch_while_waiting = True
    assert app.press(S.BTN_OVERWRITE)
    assert target.read_bytes() == b"kept"
    assert app.told == _refused(target)


@pytest.mark.usefixtures("incompatible")
def test_an_export_without_devices_waiting_for_the_lock_is_not_of_another_project(
    app: _ExportApp, dialog: _FileDialog, target: Path
) -> None:
    _exported(app, dialog, target)
    app.frames()
    app.switch_while_waiting = True
    assert app.press(S.EXPORT_INCOMPAT_LEAVE_OUT(1))
    assert app.exported == ["A"]


def _with_group_keys(app: _ExportApp, password: str | None = "secret") -> None:
    """The group address of the open project is secured, so it has a key."""
    project = app._project_service
    if password is not None:
        project.set_project_password(password)
    pid = project.pid
    assert pid is not None
    session = project._svc._state(pid).session
    session.query(GroupAddress).update(
        {GroupAddress.security_key: base64.b64encode(bytes(range(16))).decode()}
    )
    session.commit()
    project._bump(structural=False)


def test_a_protected_project_is_not_put_in_the_store_unasked(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> None:
    """The folder has the group keys in the clear, which the project password protects."""
    _with_group_keys(app)
    store = _store(tmp_path)
    _choose_store(app, dialog, target)
    dialog.answer = str(store)
    app.frames()
    assert _popup_open()
    assert app.exported == []
    assert app.press(S.BTN_CANCEL)
    assert not _popup_open()
    assert app.exported == []

    _choose_store(app, dialog, target)
    dialog.answer = str(store)
    app.frames()
    assert app.press(S.SIGNING_WARNING_EXPORT_ANYWAY)
    assert not _popup_open()
    assert app.exported == ["A"]


def test_the_question_about_the_keys_comes_before_that_about_the_folder(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> None:
    _with_group_keys(app)
    _store_question(app, dialog, target, tmp_path)
    assert not app.press(S.MYKNX_DONGLE_OVERWRITE)
    assert app.press(S.SIGNING_WARNING_EXPORT_ANYWAY)
    assert app.exported == []
    assert app.press(S.MYKNX_DONGLE_OVERWRITE)
    assert app.exported == ["A"]


def test_the_question_about_the_keys_closes_with_its_project(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path
) -> None:
    _with_group_keys(app)
    store = _store(tmp_path)
    _choose_store(app, dialog, target)
    dialog.answer = str(store)
    app.frames()
    assert _popup_open()
    app.switch()
    app.frames()
    assert not _popup_open()
    assert app.told == _refused(store)
    assert app.exported == []


@pytest.mark.parametrize("keys", [False, True])
def test_a_store_export_that_reveals_nothing_is_not_asked_about(
    app: _ExportApp, dialog: _FileDialog, target: Path, tmp_path: Path, keys: bool
) -> None:
    """A password without keys, or keys that no password protects."""
    if keys:
        _with_group_keys(app, password=None)
    else:
        app._project_service.set_project_password("secret")
    store = _store(tmp_path)
    _choose_store(app, dialog, target)
    dialog.answer = str(store)
    app.frames()
    assert not _popup_open()
    assert app.exported == ["A"]
