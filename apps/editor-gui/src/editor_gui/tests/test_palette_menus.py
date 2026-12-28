"""The command palette offers what the menus offer, and the tabs of the panels."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui import web
from editor_gui.app import menus
from editor_gui.app.palette_places import menu_items, recent_items, tab_items
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.widgets.menu_action import MenuAction, render_menu_actions
from editor_gui.widgets.tab_request import Tab, TabRequest
from xknxeditor.app import interfaces, settings

# The palette has these in other words: it is the palette itself, and every theme is a setting.
_NOT_LISTED = {S.MENU_COMMAND_PALETTE, S.MENU_MORE_THEMES}


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    yield
    imgui.destroy_context(ctx)


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, context: None) -> Any:
    """An app in which everything can be done, with the panels Logs and Tools."""
    windows = [
        SimpleNamespace(
            label=f"{name}###{name.lower()}",
            is_visible=False,
            can_be_closed=True,
            include_in_view_menu=True,
            focus_window_at_next_frame=False,
        )
        for name in ("Logs", "Tools")
    ]
    params = SimpleNamespace(
        imgui_window_params=SimpleNamespace(tweaked_theme=SimpleNamespace(theme=None)),
        docking_params=SimpleNamespace(dockable_windows=windows),
    )
    monkeypatch.setattr(hello_imgui, "get_runner_params", lambda: params)
    app = MagicMock()
    app.windows = windows
    app._recent_files.return_value = ["/a/House.xknx"]
    app._backups_plugin.create_label = "Create Backup…"
    app._backups_plugin.show_label = "Show Backups…"
    return app


def _menu_labels(monkeypatch: pytest.MonkeyPatch, app: Any) -> list[str]:
    """Every item of the File, Edit, View and Help menu, with those of their submenus."""
    labels: list[str] = []

    def menu_item(label: str, *_args: Any) -> tuple[bool, bool]:
        labels.append(label.split("##")[0])
        return False, False

    with monkeypatch.context() as patch:
        patch.setattr(imgui, "menu_item", menu_item)
        patch.setattr(imgui, "begin_menu", lambda *_args: True)
        patch.setattr(imgui, "is_item_hovered", lambda *_args: False)
        for name in ("end_menu", "separator"):
            patch.setattr(imgui, name, lambda: None)
        for menu in ("file", "edit", "view", "help"):
            getattr(KnxGuiApp, f"_render_{menu}_menu")(app)
    return labels


@pytest.mark.parametrize("browser", [False, True])
def test_the_palette_has_every_item_of_the_menus(
    monkeypatch: pytest.MonkeyPatch, app: Any, browser: bool
) -> None:
    if browser:
        monkeypatch.setattr(
            web, "active_hub", SimpleNamespace(zoom=1.5, client_mac=False)
        )
    monkeypatch.setattr("editor_gui.zoom.can_step", lambda _way: True)
    offered = {item.label for item in KnxGuiApp._palette_commands(app)}
    offered |= {w.label.split("##")[0] for w in app.windows}
    offered.add("House.xknx")  # see recent_items
    shown = [
        S.MENU_ZOOM_RESET if label.startswith(S.MENU_ZOOM_RESET) else label
        for label in _menu_labels(monkeypatch, app)
    ]
    assert len(shown) > 25
    assert set(shown) - offered - _NOT_LISTED == set()
    assert (S.MENU_EXIT in offered) is not browser


def _run(app: Any, label: str) -> None:
    (item,) = [i for i in KnxGuiApp._palette_commands(app) if i.label == label]
    item.action()


def test_all_panels_are_shown_and_hidden(app: Any) -> None:
    app.windows[1].can_be_closed = False
    _run(app, S.MENU_SHOW_ALL)
    assert [w.is_visible for w in app.windows] == [True, True]
    _run(app, S.MENU_HIDE_ALL)
    assert [w.is_visible for w in app.windows] == [False, True]


def test_the_status_bar_is_switched(app: Any) -> None:
    app._show_status_bar = True
    _run(app, S.MENU_STATUS_BAR)
    assert app._show_status_bar is False


def test_loading_from_an_address_asks_for_it(app: Any) -> None:
    app._url_input = "earlier"
    app._ask_load_from_url = lambda: KnxGuiApp._ask_load_from_url(app)
    _run(app, menus._load_from_url_label())
    assert app._url_input == "" and app._url_prompt_requested is True


def test_projects_of_the_same_name_show_where_they_are() -> None:
    opened: list[str] = []
    paths = ["/a/House.xknx", "/b/House.xknx", "/a/Office.xknx"]
    items = recent_items("File > Open Recent", paths, opened.append)
    assert [item.label for item in items] == [*paths[:2], "Office.xknx"]
    assert [item.is_path for item in items] == [True, True, False]
    # Found by the folder too.
    assert [item.description for item in items] == paths
    items[1].action()
    assert opened == ["/b/House.xknx"]


def test_only_what_can_run_now_is_listed() -> None:
    ran: list[str] = []
    actions = [
        MenuAction("Read", lambda: ran.append("read")),
        MenuAction("Write", lambda: ran.append("write"), enabled=False),
        MenuAction("Office", lambda: ran.append("office"), section="Connect"),
    ]
    items = menu_items("Gateway", actions)
    assert [(i.label, i.where) for i in items] == [
        ("Read", "Gateway"),
        ("Office", "Gateway > Connect"),
    ]
    items[1].action()
    assert ran == ["office"]


def test_a_menu_draws_and_runs_the_same_actions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[str] = []
    tooltips: list[str] = []
    drawn: list[tuple[str, bool]] = []

    def menu_item(
        label: str, _keys: str, _on: bool, enabled: bool
    ) -> tuple[bool, bool]:
        drawn.append((label, enabled))
        return label == "Read", False

    monkeypatch.setattr(imgui, "menu_item", menu_item)
    monkeypatch.setattr(imgui, "is_item_hovered", lambda _flags: True)
    monkeypatch.setattr(imgui, "set_tooltip", tooltips.append)
    render_menu_actions(
        [
            MenuAction("Read", lambda: ran.append("read"), hint="Reads it"),
            MenuAction("Write", list, False, "Writes it", "Not connected"),
            MenuAction("Erase", list, False, "Erases it"),
        ]
    )
    assert drawn == [("Read", True), ("Write", False), ("Erase", False)]
    assert ran == ["read"]
    assert tooltips == ["Reads it", "Not connected"]


def test_a_tab_is_brought_to_the_front_once() -> None:
    class Panel:
        def __init__(self) -> None:
            self.request = TabRequest()

        def tabs(self) -> list[Tab]:
            return [Tab("log", "Log"), Tab("diff", "Difference")]

        def open_tab(self, key: str) -> None:
            self.request.ask(key)

        def draw(self) -> list[str]:
            selected = imgui.TabItemFlags_.set_selected
            return [t.key for t in self.tabs() if self.request.flags(t.key) & selected]

    panel, shown = Panel(), []
    items = tab_items("Tools", panel, lambda: shown.append(True))
    assert [(i.label, i.where) for i in items] == [
        ("Log", "Tools"),
        ("Difference", "Tools"),
    ]
    assert panel.draw() == []
    items[1].action()
    assert shown == [True]
    assert panel.draw() == ["diff"]
    assert panel.draw() == []


@pytest.mark.parametrize("extra", [False, True])
def test_interface_choice(
    app: Any, extra: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    example = interfaces.Interface("example", lambda: "Example", lambda start: None)
    monkeypatch.setattr(
        interfaces, "installed", lambda: {"example": example} if extra else {}
    )
    general = {item.key: item for item in KnxGuiApp._general_settings(app)}
    labels = _menu_labels(monkeypatch, app)
    assert ("interface" in general) == extra
    assert (S.INTERFACE_CLASSIC in labels) == extra
    assert ("Example" in labels) == extra
    if extra:
        _run(app, "Example")
        app._flash_toast.assert_called_once_with(S.INTERFACE_NEXT_START)
        setting = general["interface"]
        assert setting.get and setting.get() == "example"
        assert setting.set
        setting.set("classic")
        app._flash_toast.assert_called_once_with(S.INTERFACE_NEXT_START)
        assert settings.load_settings("app")["interface"] == "classic"
