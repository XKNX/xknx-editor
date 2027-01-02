"""What the windows remember between runs: each change stores only its own setting, and everything
else in the file stays as it is."""

from __future__ import annotations

from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from editor_gui import theme
from editor_gui.app import export_signing, ga_export, language, layout, settings_pages
from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.project import plugin as project_plugin
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.ui.configure import ConfigurePanel
from editor_gui.web import dialogs
from editor_gui.widgets import tables
from xknxeditor.app import interfaces, manufacturer_help, settings
from xknxeditor.app.plugins.health.service import HealthService

_BEFORE: dict[str, Any] = {"locale": "de", "from_later": [1]}


@pytest.fixture(autouse=True)
def _tmp_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(settings, "_problems", [])


def _app(**attributes: Any) -> Any:
    return MagicMock(**attributes)


_SETTERS: list[tuple[str, Callable[[], object], dict[str, Any]]] = [
    (
        "memory use",
        lambda: KnxGuiApp._set_memory_use(_app(), "nonsense"),
        {"memory_use": "automatic"},
    ),
    (
        "last project",
        lambda: KnxGuiApp._set_open_last_project_enabled(_app(), True),
        {"open_last_project": True},
    ),
    (
        "description first",
        lambda: KnxGuiApp._set_description_first(_app(), True),
        {"description_first": True},
    ),
    (
        "context help",
        lambda: KnxGuiApp._set_context_help(
            _app(_context_help_setting=lambda: ("show_context_help_phone", False)),
            True,
        ),
        {"show_context_help_phone": True},
    ),
    (
        "changes highlighted",
        lambda: KnxGuiApp._set_highlight_changes(_app(), False),
        {"highlight_changes": False},
    ),
    (
        "update check",
        lambda: KnxGuiApp._set_update_check_enabled(_app(), False),
        {"update_check_enabled": False},
    ),
    (
        "skipped update",
        lambda: KnxGuiApp._skip_update_version(_app(), "1.2.3"),
        {"skipped_update_version": "1.2.3"},
    ),
    (
        "language",
        lambda: KnxGuiApp._apply_language(_app(), "fr", None),
        {"locale": "fr", "product_language": None},
    ),
    (
        "product language",
        lambda: KnxGuiApp._apply_product_language(_app(), "fr-FR"),
        {"product_language": "fr-FR"},
    ),
    (
        "project log",
        lambda: KnxGuiApp._set_project_log_hidden(_app(), True),
        {"project_log_hidden": True},
    ),
    (
        "bottom section of a narrow window",
        lambda: KnxGuiApp._toggle_bottom_expanded(
            _app(_form="rows", bottom_expanded=False, _wide_layout={"docks": {}})
        ),
        {"bottom_expanded": True, "wide_layout": {"docks": {}, "expanded": True}},
    ),
    (
        "bottom section",
        lambda: KnxGuiApp._rebuild_layout(_app(bottom_expanded=False), True, {}),
        {"bottom_expanded": True},
    ),
    (
        "usual layout",
        lambda: KnxGuiApp._show_form(
            _app(
                _form="rows",
                _wide_layout={"docks": {}},
                _context_help_setting=lambda: ("show_context_help", True),
            ),
            "columns",
        ),
        {"wide_layout": {"docks": {}}},
    ),
    (
        "recent files",
        lambda: KnxGuiApp._remove_recent(
            _app(_recent_files=lambda: ["a.xknx", "b.xknx"]), "a.xknx"
        ),
        {"recent_files": ["b.xknx"]},
    ),
    (
        "My KNX user",
        lambda: KnxGuiApp._set_myknx_products(
            _app(_myknx_username="me", _myknx_selected_pid=""), []
        ),
        {"myknx_username": "me"},
    ),
    (
        "unused products",
        lambda: KnxGuiApp._render_remove_unused(_app(_export_remove_unused=False)),
        {"export_remove_unused_products": True},
    ),
    (
        "group address export",
        lambda: KnxGuiApp._render_ga_export_options_modal(
            _app(
                _ga_export_options_session=1,
                _project_service=SimpleNamespace(download_generation=1),
                _ga_export_options_requested=False,
                _ga_export_options={
                    "format": "xml",
                    "csv_layout": "3/1",
                    "csv_header": True,
                    "csv_separator": "tab",
                },
            )
        ),
        {
            "ga_export": {
                "format": "xml",
                "csv_layout": "3/1",
                "csv_header": True,
                "csv_separator": "tab",
            }
        },
    ),
    (
        "name template",
        lambda: ProjectPlugin._set_ga_name_template(_app(), "{room}"),
        {"ga_name_template": "{room}"},
    ),
    (
        "link window",
        lambda: ProjectPlugin._set_keep_link_window(_app(), True),
        {"keep_link_window": True},
    ),
    (
        "help height",
        lambda: ConfigurePanel._save_help_height(
            _app(
                _help_setting=lambda: ("help_height", 166.0),
                _help_pane_height=lambda: 200.0,
            )
        ),
        {"help_height": 200.0},
    ),
    ("text size", lambda: theme.set_font_scale(100.0), {"font_scale": 2.0}),
    ("tables", tables.reset_all_tables, {"table_generation": 5}),
    (
        "user interface",
        lambda: interfaces.choose("example", lambda _text: None),
        {"interface": "example"},
    ),
]


@pytest.fixture
def _no_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without an imgui window; languages and colours of the process stay as they are."""
    for name in ("set_locale", "set_product_language"):
        monkeypatch.setattr(language, name, MagicMock())
    monkeypatch.setattr(settings_pages, "set_highlight_changes", MagicMock())
    for name in ("hello_imgui", "create_docking_splits", "_keep_window_sections"):
        monkeypatch.setattr(layout, name, MagicMock())
    for module in (export_signing, ga_export, theme):
        monkeypatch.setattr(module, "imgui", MagicMock())
    monkeypatch.setattr(export_signing, "checkbox", lambda *_: (True, True))
    monkeypatch.setattr(export_signing, "_dim_text", MagicMock())
    monkeypatch.setattr(ga_export, "begin_dialog", lambda *_, **__: True)
    monkeypatch.setattr(ga_export, "end_dialog", MagicMock())
    monkeypatch.setattr(ga_export, "dialog_buttons", lambda *_: 0)
    monkeypatch.setattr(ga_export, "checkbox", lambda _label, value: (False, value))
    for name in ("radio_button", "wrapped_radio_button"):
        monkeypatch.setattr(ga_export, name, lambda *_: False)
    monkeypatch.setattr(
        "editor_gui.plugins.project.ui.configure.px", lambda value: value
    )
    monkeypatch.setattr(theme, "_FONT_SCALE_MAX", 2.0)
    monkeypatch.setattr(tables, "_generation", [4])


@pytest.mark.usefixtures("_no_window")
@pytest.mark.parametrize(
    ("change", "expected"),
    [pytest.param(change, expected, id=name) for name, change, expected in _SETTERS],
)
def test_a_change_is_stored_beside_the_other_settings(
    change: Callable[[], object], expected: dict[str, Any]
) -> None:
    settings.save_settings("app", _BEFORE)
    change()
    assert settings.load_settings("app") == {**_BEFORE, **expected}


def test_the_question_for_a_certificate_is_remembered() -> None:
    name = project_plugin._SECURITY_SETTINGS
    settings.save_settings(name, _BEFORE)
    ProjectPlugin._dont_ask_certificate(True)
    assert settings.load_settings(name) == {**_BEFORE, "ask_certificate_on_add": False}


def test_the_last_folder_of_the_browser_is_remembered(tmp_path: Path) -> None:
    settings.save_settings("web", _BEFORE)
    files = cast(Any, SimpleNamespace(relative=lambda folder: folder.name))
    dialogs._remember_folder(files, Path("House"))
    assert settings.load_settings("web") == {**_BEFORE, "last_folder": "House"}
    # The same one again writes nothing.
    (tmp_path / "web.json").unlink()
    dialogs._remember_folder(files, Path())
    assert not (tmp_path / "web.json").exists()


def test_an_accepted_help_file_is_remembered(tmp_path: Path) -> None:
    help_file = tmp_path / "help.chm"
    help_file.write_bytes(b"help")
    name = manufacturer_help._SETTINGS
    settings.save_settings(name, _BEFORE)
    manufacturer_help.accept(help_file)
    assert settings.load_settings(name) == {
        **_BEFORE,
        manufacturer_help._ACCEPTED: [sha256(b"help").hexdigest()],
    }


def test_the_hidden_checks_of_a_project_are_remembered() -> None:
    settings.save_settings("health", {**_BEFORE, "hidden_checks": {"other": ["a"]}})
    service = _app(project_key=lambda: "house", hidden_checks=frozenset)
    HealthService._store_hidden(service, {"c", "b"})
    assert settings.load_settings("health") == {
        **_BEFORE,
        "hidden_checks": {"other": ["a"], "house": ["b", "c"]},
    }


def test_an_interface_that_cannot_be_stored_is_not_announced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refused(*_: object) -> None:
        raise OSError

    monkeypatch.setattr(settings, "_write_whole", refused)
    told: list[str] = []
    interfaces.choose("example", told.append)
    assert told == []
    assert [problem.kind for problem in settings.take_problems()] == ["not_saved"]
