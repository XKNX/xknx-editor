"""Commands from the menu bar and the settings shared by the GUI and MCP."""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from editor_mcp.settings import McpSettings
from imgui_bundle import hello_imgui, imgui

from editor_gui import host, web
from editor_gui.app import settings_pages
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from xknxeditor.app import settings
from xknxeditor.app.settings_model import SettingsModel


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Any]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    folder = tmp_path / "config"
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(settings_pages, "config_dir", lambda: folder)
    params = hello_imgui.RunnerParams()
    monkeypatch.setattr(hello_imgui, "get_runner_params", lambda: params)
    app: Any = object.__new__(KnxGuiApp)
    app._settings_page_list = None
    app._menu_widths = {}
    app._settings_window = Mock()
    app._project_service = Mock(is_open=True)
    app._mcp_config = McpSettings()
    app._mcp = Mock(is_running=False)
    app._mcp_error = None
    app._integrations = ()
    for plugin in ("catalog", "monitor", "connection", "backups", "keyring"):
        stub = Mock(menu_label=plugin)
        stub.settings.return_value = []
        setattr(app, f"_{plugin}_plugin", stub)
    app._poll_background = app._poll_dialogs = app._count_idle_frames = Mock()
    app._recent_files = Mock(return_value=["/a/Home.xknx", "/b/Home.xknx"])
    app._can_compact = app._can_export_ga = app._can_undo = app._can_redo = lambda: True
    yield app
    imgui.destroy_context(ctx)


def _menu(app: Any, patch: pytest.MonkeyPatch, menus: list[str], item: str) -> None:
    """Choose one enabled item by label in a frame of the main menu bar."""

    def choose(
        label: str, shortcut: str, selected: bool, enabled: bool = True
    ) -> tuple[bool, bool]:
        imgui.dummy(imgui.ImVec2(1, 1))
        clicked = enabled and label == item
        return clicked, not selected if clicked else selected

    def begin(label: str, enabled: bool = True) -> bool:
        imgui.dummy(imgui.calc_text_size(label))
        if not enabled or label not in menus:
            return False
        imgui.begin(label)
        return True

    patch.setattr(imgui, "begin_menu", begin)
    patch.setattr(imgui, "end_menu", imgui.end)
    patch.setattr(imgui, "menu_item", choose)
    imgui.new_frame()
    assert imgui.begin_main_menu_bar()
    app.gui_menu()
    imgui.end_main_menu_bar()
    imgui.end_frame()


@pytest.mark.parametrize(
    ("menu", "item", "command"),
    [
        (S.MENU_FILE, S.MENU_NEW_PROJECT, "_new_project"),
        (S.MENU_FILE, S.MENU_OPEN_PROJECT, "_open_project"),
        (S.MENU_FILE, S.MENU_SAVE_AS, "_save_as"),
        (S.MENU_FILE, S.MENU_EXPORT_KNXPROJ, "_export_knxproj"),
        (S.MENU_FILE, S.MENU_COMPACT_PROJECT, "_start_compact_analysis"),
        (S.MENU_FILE, S.MENU_EXPORT_GA_EXPORT, "_export_ga_export"),
        (S.MENU_FILE, S.MENU_IMPORT_GA, "_import_group_addresses"),
        (S.MENU_FILE, S.MENU_LOAD_PRODUCT, "_choose_product_file"),
        (S.MENU_EDIT, S.MENU_UNDO, "_undo"),
        (S.MENU_EDIT, S.MENU_REDO, "_redo"),
        (S.MENU_EDIT, S.MENU_COMMAND_PALETTE, "_open_palette"),
    ],
)
def test_menu_runs_command(
    app: Any, monkeypatch: pytest.MonkeyPatch, menu: str, item: str, command: str
) -> None:
    run = Mock()
    setattr(app, command, run)
    _menu(app, monkeypatch, [menu], item)
    run.assert_called_once_with()


def test_recent_files_with_the_same_name(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    app._do_open_project = Mock()
    _menu(
        app, monkeypatch, [S.MENU_FILE, S.MENU_OPEN_RECENT], "Home.xknx##/b/Home.xknx"
    )
    app._do_open_project.assert_called_once_with("/b/Home.xknx")


def test_view_toggles_context_help_and_closable_panels(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    app._project_plugin = Mock(show_context_help=True)
    app._highlight_changes = app._show_status_bar = True
    docking = hello_imgui.get_runner_params().docking_params
    panels = [hello_imgui.DockableWindow() for _ in range(3)]
    for window, label in zip(panels, ("Project", "Logs", "Tool"), strict=True):
        window.label = label
        window.is_visible = True
    panels[0].can_be_closed = False
    panels[2].include_in_view_menu = False
    docking.dockable_windows = panels
    app._form = "desktop"
    _menu(app, monkeypatch, [S.MENU_VIEW], S.MENU_CONTEXT_HELP)
    assert app._project_plugin.show_context_help is False
    assert settings.load_settings("app")["show_context_help"] is False
    menus = [S.MENU_VIEW, S.MENU_PANELS]
    _menu(app, monkeypatch, menus, S.MENU_HIDE_ALL)
    assert [w.is_visible for w in docking.dockable_windows] == [True, False, True]
    _menu(app, monkeypatch, menus, "Logs")
    assert docking.dockable_windows[1].is_visible
    docking.dockable_windows[2].is_visible = False
    _menu(app, monkeypatch, menus, S.MENU_SHOW_ALL)
    assert [w.is_visible for w in docking.dockable_windows] == [True, True, False]
    _menu(app, monkeypatch, menus, S.MENU_MORE_THEMES)
    app._settings_window.open.assert_called_once_with("general")


def test_mcp_menu_starts_and_stops_server(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    app._start_mcp = Mock()
    app._stop_mcp = Mock()

    def press(label: str) -> bool:
        return label == button

    button = ""
    monkeypatch.setattr(imgui, "button", press)
    _menu(app, monkeypatch, [S.MENU_MCP], S.MENU_SETTINGS)
    app._settings_window.open.assert_called_once_with("mcp")
    button = S.SETTINGS_MCP_START
    _menu(app, monkeypatch, [S.MENU_MCP], "")
    app._start_mcp.assert_called_once_with()
    app._mcp.is_running = True
    button = S.SETTINGS_MCP_STOP
    _menu(app, monkeypatch, [S.MENU_MCP], "")
    app._stop_mcp.assert_called_once_with()


def test_general_settings_persist_together(app: Any) -> None:
    general = {s.key: s for s in SettingsModel(app._settings_pages).pages()[0].settings}
    app._export_method = app._export_method_ets5 = ""
    for key, value in (
        ("open_last_project", True),
        ("export_format", "20"),
        ("export_method", "ets"),
        ("export_method", "auto"),
        ("export_method_ets5", "myknx"),
        ("export_format", "editor"),
    ):
        setting = general[key]
        assert setting.set and setting.get
        setting.set(value)
        assert setting.get() == value
    saved = settings.load_settings("app")
    assert saved["open_last_project"] is True
    assert saved["export_schema"] == "23"
    assert saved["export_for_editor"] is True
    assert saved["export_method"] == ""
    assert saved["export_method_ets5"] == "myknx"


@pytest.mark.parametrize("managed", [False, True])
def test_mcp_client_commands_and_endpoint(
    app: Any, monkeypatch: pytest.MonkeyPatch, managed: bool
) -> None:
    if managed:
        monkeypatch.setattr(
            host,
            "current",
            lambda: host.HostOptions(mcp_port=9000, mcp_url="https://proxy/mcp"),
        )
        monkeypatch.setenv("XKNX_MCP_AUTH_TOKEN", "launcher-token")
    model = SettingsModel(app._settings_pages)
    page = next(p for p in model.pages() if p.key == "mcp")
    controls = {s.key: s for s in page.settings}
    for key in ("mcp_host", "mcp_port", "mcp_token"):
        assert (key in controls) is not managed
    if not managed:
        for key, value in (("mcp_port", "9123"), ("mcp_token", "local-token")):
            change = controls[key].set
            assert change
            change(value)
        assert McpSettings().port == "9123"
    url = "https://proxy/mcp" if managed else "http://127.0.0.1:9123/mcp"
    clients = controls["mcp_clients"]
    assert clients.get and clients.render
    texts = clients.get()
    assert list(texts) == [
        "ChatGPT (Codex)",
        "Grok Build (Cursor)",
        "VS Code",
        "Claude Code",
    ]
    copied: list[str] = []

    def copy_button(ident: str, text: str) -> bool:
        copied.append(text)
        return False

    monkeypatch.setattr(settings_pages, "text_with_copy_button", copy_button)
    token = "launcher-token" if managed else "local-token"
    for name, text in texts.items():
        app._ai_app = name
        copied.clear()
        imgui.new_frame()
        clients.render()
        imgui.end_frame()
        # Only the chosen app, with the token that MCP clients do not get to see.
        (snippet,) = copied
        assert url in snippet and token in snippet
        assert token not in text
        assert f"\n{snippet.replace(token, '<token>')}" in text


def test_chatgpt_and_codex_are_one_app_with_a_command_too(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app, "_mcp_url", lambda: "http://pc:1/mcp", raising=False)
    monkeypatch.setattr(app, "_mcp_command_token", lambda: "", raising=False)
    controls = {s.key: s for s in app._mcp_settings()}
    clients = controls["mcp_clients"]
    copied: list[str] = []
    monkeypatch.setattr(
        settings_pages, "text_with_copy_button", lambda _id, text: copied.append(text)
    )
    app._ai_app = "ChatGPT (Codex)"
    imgui.new_frame()
    clients.render()
    imgui.end_frame()
    assert copied == [
        "http://pc:1/mcp",
        "codex mcp add xknx-editor --url http://pc:1/mcp",
    ]
    told = clients.get()["ChatGPT (Codex)"]
    assert all(text in told for text in copied)


def test_an_ai_app_is_opened_with_its_link(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    messages: list[str] = []
    opened: list[str] = []
    monkeypatch.setattr(app, "_flash_toast", messages.append, raising=False)
    cursor = next(a for a in app._ai_apps() if "Cursor" in a.name)
    for installed in (True, False):

        def open_url(url: str, found: bool = installed) -> bool:
            opened.append(url)
            return found

        monkeypatch.setattr(settings_pages, "open_app_link", open_url)
        app._open_ai_app(cursor)
    assert opened == [cursor.link] * 2
    assert messages == [S.MCP_APP_NOT_OPENED.format(app=cursor.name)]


@pytest.mark.parametrize(
    ("url", "browser", "container", "links"),
    [
        ("http://127.0.0.1:8080/mcp", False, False, True),
        ("http://127.0.0.1:8080/mcp", True, False, False),
        ("http://192.0.2.1:8080/mcp", True, False, True),
        ("http://172.17.0.2:8080/mcp", True, True, False),
    ],
)
def test_an_app_gets_no_address_that_is_not_the_editors_there(
    app: Any,
    monkeypatch: pytest.MonkeyPatch,
    url: str,
    browser: bool,
    container: bool,
    links: bool,
) -> None:
    monkeypatch.setattr(app, "_mcp_url", lambda: url, raising=False)
    monkeypatch.setattr(settings_pages, "_in_container", lambda: container)
    monkeypatch.setattr(web, "active_hub", object() if browser else None)
    assert any(a.link for a in app._ai_apps()) == links


def test_home_assistants_token_is_the_users_own(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    options = host.HostOptions(
        home_assistant=True, mcp_port=9000, mcp_url="https://ha/mcp"
    )
    monkeypatch.setattr(host, "current", lambda: options)
    monkeypatch.setattr(host, "home_assistant", lambda: True)
    apps = app._ai_apps()
    # A link would register the placeholder instead of a token.
    assert all(a.link is None for a in apps)
    assert all(host.HOME_ASSISTANT_TOKEN_PLACEHOLDER in a.snippet for a in apps)


def test_example_questions_can_be_copied_and_read(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    questions = SettingsModel(app._settings_pages).setting("mcp_questions")
    assert questions is not None
    _page, setting = questions
    assert setting.get and setting.render
    messages: list[str] = []
    copied: list[str] = []

    def copy_button(ident: str, text: str) -> bool:
        copied.append(text)
        return len(copied) == 1

    monkeypatch.setattr(app, "_flash_toast", messages.append, raising=False)
    monkeypatch.setattr(settings_pages, "text_with_copy_button", copy_button)
    imgui.new_frame()
    setting.render()
    imgui.end_frame()
    assert copied == setting.get() == list(S.MCP_QUESTIONS.values())
    assert messages == [S.COPIED]


def test_browser_hides_idling_and_opens_config_folder_for_download(
    app: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    folder = tmp_path / "config"
    hub = Mock()
    monkeypatch.setattr(web, "active_hub", hub)

    def open_folder(label: str) -> bool:
        return label.startswith(S.BTN_OPEN_FOLDER)

    monkeypatch.setattr(imgui, "button", open_folder)
    model = SettingsModel(app._settings_pages)
    assert model.setting("idling") is None
    found = model.setting("config_folder")
    assert found and found[1].render
    imgui.new_frame()
    found[1].render()
    imgui.end_frame()
    assert folder.is_dir()
    hub.show_folder.assert_called_once_with(folder)


def test_typing_during_ctrl_s_continues_after_the_saved_text(app: Any) -> None:
    io = imgui.get_io()
    app._project_service.is_untitled = False
    app._project_service.refused_inputs.return_value = []
    app._toasts = SimpleNamespace(items=[])
    saved: list[tuple[str, str]] = []
    text = stored = ""

    def toast(message: str) -> None:
        saved.append((message, stored))

    app._flash_toast = toast

    def frame(*, focus: bool = False) -> None:
        nonlocal text, stored
        app.hold_input_back()
        imgui.new_frame()
        app.return_held_input()
        app._handle_shortcuts()
        imgui.begin("Project")
        if focus:
            imgui.set_keyboard_focus_here()
        _, text = imgui.input_text("Name", text)
        if imgui.is_item_deactivated_after_edit():
            stored = text
        imgui.end()
        app._finish_open_edits()
        imgui.end_frame()

    frame(focus=True)
    frame()
    io.add_input_characters_utf8("Hall")
    frame()
    assert text == "Hall" and stored == ""
    io.add_key_event(imgui.Key.mod_ctrl, True)
    io.add_key_event(imgui.Key.s, True)
    frame()
    assert not saved
    io.add_key_event(imgui.Key.s, False)
    io.add_key_event(imgui.Key.mod_ctrl, False)
    io.add_input_characters_utf8("way")
    for _ in range(6):
        frame()
    assert saved == [(S.SAVED_AUTOMATICALLY, "Hall")]
    assert text == "Hallway"


def test_theme_choice_applies_to_the_running_editor(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = SettingsModel(app._settings_pages).setting("theme")
    assert found
    theme = found[1]
    assert theme.render and theme.get and theme.choices
    current = theme.get()
    name, title = next(
        (name, title) for name, title in theme.choices() if name != current
    )

    def select(label: str, selected: bool) -> tuple[bool, bool]:
        return label == title, selected

    monkeypatch.setattr(settings_pages, "begin_combo", Mock(return_value=True))
    monkeypatch.setattr(settings_pages, "end_combo", lambda: None)
    monkeypatch.setattr(imgui, "selectable", select)
    imgui.new_frame()
    theme.render()
    imgui.end_frame()
    assert theme.get() == name
    assert (
        hello_imgui.get_runner_params().imgui_window_params.tweaked_theme.theme.name
        == name
    )


@pytest.mark.parametrize(
    ("key", "command"),
    [
        (imgui.Key.p, "_open_palette"),
        (imgui.Key.z, "_undo"),
        (imgui.Key.y, "_redo"),
        (imgui.Key.o, "_open_project"),
        (imgui.Key.n, "_new_project"),
        (imgui.Key.e, "_export_knxproj"),
    ],
)
def test_control_shortcuts(app: Any, key: imgui.Key, command: str) -> None:
    run = Mock()
    setattr(app, command, run)
    io = imgui.get_io()
    io.add_key_event(imgui.Key.mod_ctrl, True)
    io.add_key_event(key, True)
    imgui.new_frame()
    assert imgui.begin_main_menu_bar()
    app.gui_menu()
    imgui.end_main_menu_bar()
    imgui.end_frame()
    run.assert_called_once_with()


def test_export_requires_an_open_project(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    app._project_service.is_open = False
    app._export_knxproj = Mock()
    _menu(app, monkeypatch, [S.MENU_FILE], S.MENU_EXPORT_KNXPROJ)
    app._export_knxproj.assert_not_called()


@pytest.mark.parametrize("answer", [S.BTN_YES, S.BTN_NO, S.BTN_CANCEL])
def test_language_question_controls_product_texts(
    app: Any, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    from xknxeditor.app.languages import culture, product_language

    def choose(*buttons: str) -> int:
        return buttons.index(answer)

    monkeypatch.setattr(settings_pages, "dialog_buttons", choose)
    app._switch_language = Mock()
    found = SettingsModel(app._settings_pages).setting("language")
    assert found
    language = found[1]
    assert language.get and language.choices and language.on_select
    current = language.get()
    product = product_language()
    code = next(
        c
        for c, _ in language.choices()
        if c in ("de", "fr", "it") and c != current and culture(c) != product
    )
    language.on_select(code)
    imgui.new_frame()
    app._render_language_question()
    imgui.end_frame()
    if answer == S.BTN_CANCEL:
        app._switch_language.assert_not_called()
    else:
        app._switch_language.assert_called_once_with(
            code, None if answer == S.BTN_YES else product
        )
