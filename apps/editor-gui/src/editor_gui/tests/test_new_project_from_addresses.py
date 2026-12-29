"""A group address file opened as a new project: a dialog tells how many addresses were taken over
and which were left out."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui.plugins.project.strings import S as PROJECT_S
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.project.ui import group_addresses
from editor_gui.plugins.project.ui.group_addresses import GroupAddressesPanel
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.project_switch_dialogs_support import _App, _FileDialog
from editor_gui.widgets.toasts import log_toast
from xknxeditor.proj.core.addressing import RangeNames

# pyright: reportPrivateUsage=false


class _AddressApp(_App):
    def __init__(self, folder: Path, clicks: Clicks) -> None:
        super().__init__(folder, clicks)
        self._network_consent_requested = False
        self._mirror_notice = None
        self._progress_requested = self._progress_running = False
        self._progress_fraction = None
        self._progress_text = self._progress_note = self._progress_stage = ""
        self._progress_started_at = 0.0
        self.panel = GroupAddressesPanel(
            get_range_tree=list,
            get_assignments_for_ga=lambda _n: [],
            get_devices=list,
            on_create_ga_in=lambda *_a: None,
            on_remove_ga=lambda _n: None,
        )
        self._project_plugin.show_group_address_project_result = (
            self.panel.show_new_project_result
        )

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Window")
            self._poll_dialogs()
            self.panel.render_import()
            if self._progress_requested:
                imgui.open_popup(S.PROGRESS_TITLE)
                self._progress_requested = False
            if imgui.begin_popup_modal(S.PROGRESS_TITLE)[0]:
                if not self._progress_running:
                    imgui.close_current_popup()
                imgui.end_popup()
            self._render_overwrite_modal()
            imgui.end()
            imgui.end_frame()

    def open_as_new_project(self, addresses: list[str]) -> str:
        """Open a CSV with ``addresses`` and no groups as a new project, and return the text of
        the dialog."""
        source = self.folder / "in.csv"
        source.write_text("".join(f'"";"";"n";"{a}"\n' for a in addresses))
        dialog = _FileDialog()
        dialog.answer = str(self.folder / "new.xknx")
        self._import_ga_export_source = str(source)
        self._import_ga_export_save_dialog = dialog  # pyright: ignore[reportAttributeAccessIssue]
        self.frames()
        return self.panel._import_message

    @property
    def shows_result(self) -> bool:
        imgui.new_frame()
        imgui.begin("Window")
        shown = imgui.is_popup_open(PROJECT_S.GA_IMPORT_TITLE)
        imgui.end()
        imgui.end_frame()
        return shown


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_AddressApp]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = _AddressApp(tmp_path, Clicks(monkeypatch, main, group_addresses))
    patch_app_global(monkeypatch, "dialog_buttons", main.dialog_buttons)
    yield made
    made._project_service.close()
    imgui.destroy_context(context)


def _addresses(app: _AddressApp) -> list[str]:
    return sorted(ga.address for ga in app._project_service.group_addresses)


def test_every_address_is_taken_over_and_counted(app: _AddressApp) -> None:
    text = app.open_as_new_project(["1/0/1", "1/2/3"])
    assert text == "2 group addresses added."
    assert app._project_service.path == app.folder / "new.xknx"
    assert _addresses(app) == ["1/0/1", "1/2/3"]
    assert app.shows_result
    assert app.press(S.BTN_OK)
    app.frames()
    assert not app.shows_result


def test_the_groups_made_are_named_in_the_language_of_the_window(
    app: _AddressApp,
) -> None:
    names = RangeNames("Haupt {main}", "Mittel {main}/{middle}", "Alle")
    app._project_service._svc.range_names = lambda: names
    app.open_as_new_project(["1/2/3"])
    (main_group,) = app._project_service.get_group_range_tree()
    assert main_group.name == "Haupt 1"
    assert [middle.name for middle in main_group.children] == ["Mittel 1/2"]


def test_what_is_left_out_is_named_with_the_reason(app: _AddressApp) -> None:
    invalid = [f"32/0/{sub}" for sub in range(1, 14)]
    text = app.open_as_new_project(["1/0/1", "1/0/1", *invalid])
    assert text.splitlines() == [
        "1 group address added.",
        "13 entries left out, as their addresses are not valid: "
        + ", ".join(invalid[:10])
        + " + 3 more",
        "More than once in the file (later entries overwrite earlier ones): 1/0/1",
    ]
    assert _addresses(app) == ["1/0/1"]
    # The log has all of them, and no toast says it beside the dialog.
    (warning,) = [r for r in app.log.get_records() if r.level == "warning"]
    assert warning.payload["addresses"] == ", ".join(invalid)
    assert (
        log_toast(warning.level, warning.plugin, warning.event, warning.payload) is None
    )


def test_the_result_waits_for_the_progress_window(app: _AddressApp) -> None:
    """The import can end before the progress window has opened, which then takes the place."""
    app._progress_requested = app._progress_running = True
    app.open_as_new_project(["1/0/1"])
    assert not app.shows_result
    app._progress_running = False
    app.frames()
    assert app.shows_result


def test_a_file_that_cannot_be_read_shows_no_result(app: _AddressApp) -> None:
    assert app.open_as_new_project([]) == ""
    assert not app.shows_result
    assert app.open_project == "A"
    assert [r.level for r in app.log.get_records()].count("error") == 1


def test_groups_that_cannot_exist_are_named(app: _AddressApp) -> None:
    text = app.open_as_new_project(["1/7/-", "1/7/1", "1/8/-", "40/-/-"])
    assert text.splitlines() == [
        "1 group address added.",
        "2 entries left out, as their addresses are not valid: 1/8/-, 40/-/-",
    ]
    (main_group,) = app._project_service.get_group_range_tree()
    assert [middle.range_start for middle in main_group.children] == [3840]
