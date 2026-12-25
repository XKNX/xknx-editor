"""Running inside another program: Home Assistant, and an MCP server its launcher sets up."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui import host, main
from editor_gui.host import HostOptions, host_options
from editor_gui.main import KnxGuiApp
from editor_gui.plugins.mcp.plugin import DISCOVERY_TOKENS
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets.markdown import COMPACT, Layout
from editor_gui.widgets.text_selection import TextSelection


@pytest.fixture(autouse=True)
def standalone() -> Iterator[None]:
    """Every test starts from a standalone editor and leaves one behind."""
    host.set_current(HostOptions())
    yield
    host.set_current(HostOptions())


def test_options_from_the_command_line() -> None:
    options = host_options(
        [
            "editor",
            "--web=127.0.0.1:9000",
            "--home-assistant",
            "--mcp=127.0.0.1:41000",
            "--mcp-url=https://ha.example/api/xknx_editor/mcp",
            "--language=pt-BR",
            "project.xknx",
        ]
    )
    assert options == HostOptions(
        True, "127.0.0.1", 41000, "https://ha.example/api/xknx_editor/mcp", "pt-BR"
    )
    assert options.mcp_managed


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        # Standalone: nothing set.
        (["editor"], HostOptions()),
        # A port alone listens on this machine only.
        (["editor", "--mcp=41000"], HostOptions(mcp_host="127.0.0.1", mcp_port=41000)),
        (["editor", "--home-assistant"], HostOptions(home_assistant=True)),
        # Unknown values are ignored: the flag takes none.
        (["editor", "--home-assistant=app", "--mcp=host:port"], HostOptions()),
        # A language without a code is none.
        (["editor", "--language="], HostOptions()),
    ],
)
def test_defaults_and_unknown_values(argv: list[str], expected: HostOptions) -> None:
    assert host_options(argv) == expected
    assert expected.mcp_managed == (expected.mcp_port is not None)


def test_home_assistant() -> None:
    assert host.home_assistant() is False
    host.set_current(HostOptions(home_assistant=True))
    assert host.home_assistant() is True


def _app(**fields: Any) -> SimpleNamespace:
    stub = SimpleNamespace(
        _mcp_host="127.0.0.1",
        _mcp_port="8765",
        _mcp_token="own-token",
        _mcp_url=lambda: KnxGuiApp._mcp_url(stub),  # type: ignore[arg-type]
    )
    stub.__dict__.update(fields)
    return stub


def test_mcp_url_and_token_standalone() -> None:
    stub = _app()
    assert KnxGuiApp._mcp_url(stub) == "http://127.0.0.1:8765/mcp"  # type: ignore[arg-type]
    assert KnxGuiApp._mcp_command_token(stub) == "own-token"  # type: ignore[arg-type]
    assert KnxGuiApp._mcp_managed_text() == S.MCP_MANAGED
    host.set_current(HostOptions(True, "127.0.0.1", 41000))
    assert KnxGuiApp._mcp_managed_text() == S.MCP_HOME_ASSISTANT


def test_mcp_url_and_token_in_home_assistant() -> None:
    host.set_current(
        HostOptions(True, "127.0.0.1", 41000, "https://ha.example/api/xknx_editor/mcp")
    )
    stub = _app()
    # Clients reach the server through Home Assistant, signed in with their own token.
    assert KnxGuiApp._mcp_url(stub) == "https://ha.example/api/xknx_editor/mcp"  # type: ignore[arg-type]
    assert KnxGuiApp._mcp_command_token(stub) == host.HOME_ASSISTANT_TOKEN_PLACEHOLDER  # type: ignore[arg-type]


def test_mcp_token_of_another_launcher(monkeypatch: pytest.MonkeyPatch) -> None:
    host.set_current(HostOptions(mcp_host="127.0.0.1", mcp_port=41000))
    monkeypatch.setenv("XKNX_MCP_AUTH_TOKEN", "launcher-token")
    assert KnxGuiApp._mcp_command_token(_app()) == "launcher-token"  # type: ignore[arg-type]


def test_managed_mcp_settings_are_not_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        "editor_gui.app.settings_pages.save_changed_settings",
        lambda name, value, _defaults: saved.append((name, value)),
    )
    stub = _app()
    KnxGuiApp._save_mcp_settings(stub, running=True)  # type: ignore[arg-type]
    assert saved == [
        (
            "mcp",
            {
                "host": "127.0.0.1",
                "port": "8765",
                "token": "own-token",
                "running": True,
            },
        )
    ]
    host.set_current(HostOptions(mcp_host="127.0.0.1", mcp_port=41000))
    KnxGuiApp._save_mcp_settings(stub, running=False)  # type: ignore[arg-type]
    assert len(saved) == 1


@pytest.mark.parametrize(
    ("managed", "stored", "starts"),
    [(True, False, True), (False, False, False), (False, True, True)],
)
def test_session_starts_the_managed_mcp_server(
    monkeypatch: pytest.MonkeyPatch, managed: bool, stored: bool, starts: bool
) -> None:
    if managed:
        host.set_current(HostOptions(mcp_host="127.0.0.1", mcp_port=41000))
    patch_app_global(
        monkeypatch,
        "load_settings",
        lambda name: {"running": stored} if name == "mcp" else {},
    )
    started: list[bool] = []
    stub = SimpleNamespace(
        _connection_plugin=SimpleNamespace(autostart=lambda: None),
        no_connect=False,
        _start_mcp=lambda *, save: started.append(save),
        startup_file=None,
        _last_project_to_reopen=lambda: None,
    )
    KnxGuiApp._start_session(stub)  # type: ignore[arg-type]
    # Started without storing anything.
    assert started == ([False] if starts else [])


_NOTES = "## New\n\n- **Things**"


def test_update_found_inside_home_assistant(monkeypatch: pytest.MonkeyPatch) -> None:
    """The new version and its notes, and where to update; no install or download."""
    host.set_current(HostOptions(home_assistant=True))
    shown: list[str] = []
    buttons: list[tuple[str, ...]] = []
    skipped: list[str] = []

    def dialog_buttons(*labels: str, **_: Any) -> int:
        buttons.append(labels)
        return 0

    patch_app_global(monkeypatch, "begin_dialog", lambda *a, **k: True)
    patch_app_global(monkeypatch, "end_dialog", lambda: None)
    patch_app_global(monkeypatch, "dialog_buttons", dialog_buttons)
    patch_app_global(monkeypatch, "px_vec2", lambda *a: None)
    for name in (
        "open_popup",
        "close_current_popup",
        "spacing",
        "separator",
        "end_child",
    ):
        monkeypatch.setattr(main.imgui, name, lambda *a, **k: None)
    monkeypatch.setattr(main.imgui, "text_disabled", lambda *a, **k: None)
    monkeypatch.setattr(main.imgui, "begin_child", lambda *a, **k: True)
    monkeypatch.setattr(main.imgui, "text_wrapped", shown.append)
    notes: list[tuple[str, Layout]] = []
    patch_app_global(
        monkeypatch,
        "render_markdown",
        lambda text, layout, *_selection: notes.append((text, layout)),
    )
    stub = SimpleNamespace(
        _update_prompt_requested=False,
        _update_info=SimpleNamespace(version="9.9.0", notes=_NOTES, url="", assets=[]),
        _update_notes_selection=TextSelection("update_notes"),
        _skip_update_version=skipped.append,
    )

    KnxGuiApp._render_update_modal(stub)  # type: ignore[arg-type]

    assert S.UPDATE_HOME_ASSISTANT_INTEGRATION in shown
    # The release notes are Markdown, rendered as such and laid out closer than a help page.
    assert notes == [(_NOTES, COMPACT)]
    # Only informs: one button; closed, the check at start does not show it again.
    assert buttons == [(S.BTN_CLOSE,)]
    assert skipped == ["9.9.0"]


def test_the_home_assistant_menu_only_inside_home_assistant() -> None:
    app = KnxGuiApp.__new__(KnxGuiApp)
    app._connection_plugin = cast(  # pyright: ignore[reportPrivateUsage]
        Any, SimpleNamespace(menu_label="Gateway", render_menu=lambda: None)
    )
    app._keyring_plugin = cast(  # pyright: ignore[reportPrivateUsage]
        Any, SimpleNamespace(menu_label="KNX Secure", render_menu=lambda: None)
    )
    home_assistant = SimpleNamespace(
        active=False, menu_label="Home Assistant", render_menu=lambda: None
    )
    app._home_assistant_plugin = cast(Any, home_assistant)  # pyright: ignore[reportPrivateUsage]
    labels = [label for label, _render in app._menus()]  # pyright: ignore[reportPrivateUsage]
    assert "Home Assistant" not in labels
    home_assistant.active = True
    labels = [label for label, _render in app._menus()]  # pyright: ignore[reportPrivateUsage]
    # A menu of its own, after the MCP menu.
    assert labels[labels.index(S.MENU_MCP) + 1] == "Home Assistant"


@pytest.mark.parametrize("managed", [False, True])
@pytest.mark.parametrize("mode", ["all", "search", "catalog"])
def test_tool_discovery_is_stored_on_its_own(
    monkeypatch: pytest.MonkeyPatch, managed: bool, mode: str
) -> None:
    saved: list[tuple[str, dict[str, Any]]] = []
    patch_app_global(
        monkeypatch, "save_settings", lambda name, value: saved.append((name, value))
    )
    if managed:
        host.set_current(HostOptions(mcp_host="127.0.0.1", mcp_port=41000))

    def nothing(*_args: Any, **_kwargs: Any) -> Any:
        return None

    stub = _app(
        _mcp_discovery="all",
        _mcp_plugin=SimpleNamespace(is_running=False),
        _render_mcp_status_setting=nothing,
        _render_mcp_host_setting=nothing,
        _render_mcp_clients=nothing,
        _copy_row=nothing,
        _persist_mcp_fields=nothing,
        _set_mcp_host=nothing,
        _mcp_managed_text=lambda: "",
        _mcp_client_commands=lambda placeholder=False: [],
    )
    settings = {s.key: s for s in KnxGuiApp._mcp_settings(stub)}  # type: ignore[arg-type]
    setting = settings["mcp_tool_discovery"]
    assert setting.get is not None and setting.set is not None
    assert setting.choices is not None
    assert setting.get() == "all"
    size = DISCOVERY_TOKENS
    assert setting.choices() == [
        ("all", f"{S.MCP_DISCOVERY_ALL} (~{size['all']}k tokens)"),
        ("search", f"{S.MCP_DISCOVERY_SEARCH} (~{size['search']}k tokens)"),
        ("catalog", f"{S.MCP_DISCOVERY_CATALOG} (~{size['catalog']}k tokens)"),
    ]
    setting.set(mode)
    # Kept also where the launcher sets up the server, whose other fields are not stored.
    assert stub._mcp_discovery == mode
    assert saved == [("mcp_tools", {"discovery": mode})]
    with pytest.raises(ValueError):
        setting.set("everything")
    assert stub._mcp_discovery == mode
