"""Running inside another program: Home Assistant, and an MCP server its launcher sets up."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from editor_mcp.plugin import DISCOVERY_TOKENS
from editor_mcp.settings import McpSettings

from editor_gui import classic as main
from editor_gui import host
from editor_gui.classic import KnxGuiApp
from editor_gui.host import HostOptions, host_options
from editor_gui.integration_plugin import IntegrationPlugin
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets.markdown import COMPACT, Layout
from editor_gui.widgets.menu_action import MenuAction
from editor_gui.widgets.text_selection import TextSelection
from xknxeditor.app.plugins.project.program_queue import (
    ORIGIN_MCP,
    OperationState,
    ProgramQueue,
    QueueItem,
)
from xknxeditor.app.plugins.project.service import (
    BusInterfaceInfo,
    SuggestedGroupAddresses,
)
from xknxeditor.app.ports import (
    AddressNotFoundError,
    AddressNotLocalError,
    PortInUseError,
    PortNotAllowedError,
)
from xknxeditor.download.scope import DownloadScope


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
        _mcp_config=McpSettings(),
        _mcp_url=lambda: KnxGuiApp._mcp_url(stub),  # type: ignore[arg-type]
    )
    stub._mcp_config.token = "own-token"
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


def test_mcp_start_uses_the_current_settings() -> None:
    app = MagicMock()
    app._mcp_config = McpSettings(managed_endpoint=("localhost", 41000))
    KnxGuiApp._start_mcp(app, save=False)  # pyright: ignore[reportPrivateUsage]
    app._mcp.start.assert_called_once_with("localhost", 41000, "")
    app._mcp_config.port = ""
    app._mcp_config.token = "changed"
    KnxGuiApp._start_mcp(app, save=False)  # pyright: ignore[reportPrivateUsage]
    app._mcp.start.assert_called_with("localhost", 8765, "changed")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (PortInUseError(9100), S.MCP_PORT_IN_USE.format(port=9100)),
        (
            AddressNotLocalError("192.0.2.7"),
            S.MCP_START_FAILED.format(
                error=S.SERVER_ADDRESS_NOT_LOCAL.format(host="192.0.2.7")
            ),
        ),
        (
            AddressNotFoundError("nowhere"),
            S.MCP_START_FAILED.format(
                error=S.SERVER_ADDRESS_NOT_FOUND.format(host="nowhere")
            ),
        ),
        (
            PortNotAllowedError(80),
            S.MCP_START_FAILED.format(error=S.SERVER_PORT_NOT_ALLOWED.format(port=80)),
        ),
        (OSError("offline"), S.MCP_START_FAILED.format(error="offline")),
    ],
)
def test_mcp_start_failure_is_shown_and_not_saved(
    error: OSError, expected: str
) -> None:
    app = MagicMock()
    app._mcp.start.side_effect = error
    KnxGuiApp._start_mcp(app)  # pyright: ignore[reportPrivateUsage]
    assert app._mcp_error == expected
    app._flash_toast.assert_called_once_with(expected)
    app._mcp_config.save.assert_not_called()


def test_managed_mcp_settings_are_not_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        "editor_mcp.settings.save_changed_settings",
        lambda name, value, _defaults: saved.append((name, value)),
    )
    config = McpSettings()
    config.token = "own-token"
    config.save(running=True)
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
    managed = McpSettings(managed_endpoint=("127.0.0.1", 41000))
    assert (managed.host, managed.port, managed.token) == ("127.0.0.1", "41000", "")
    managed.save(running=False)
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
        _connection_session=SimpleNamespace(autostart=lambda: None),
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


class _Integration(IntegrationPlugin):
    def __init__(self, label: str) -> None:
        self.label = label

    @property
    def menu_label(self) -> str:
        return self.label

    def menu_actions(self) -> list[MenuAction]:
        return [MenuAction(f"Show {self.label}", lambda: None)]


def test_integration_menus_and_palette() -> None:
    app = cast(Any, KnxGuiApp.__new__(KnxGuiApp))
    other = SimpleNamespace(
        menu_label="Other", render_menu=lambda: None, menu_actions=lambda: []
    )
    app._connection_plugin = app._keyring_plugin = app._monitor_plugin = other
    app._integrations = ()
    labels = [label for label, _ in app._menus()]
    assert labels[labels.index(S.MENU_MCP) + 1] == "Other"
    assert app._palette_plugin_menus() == []

    app._integrations = (_Integration("Example"), _Integration("Second"))
    labels = [label for label, _ in app._menus()]
    start = labels.index(S.MENU_MCP) + 1
    assert labels[start : start + 3] == ["Example", "Second", "Other"]
    assert [(item.where, item.label) for item in app._palette_plugin_menus()] == [
        ("Example", "Show Example"),
        ("Second", "Show Second"),
    ]

    palette_only = _Integration("Palette")
    palette_only.in_menu_bar = False
    app._integrations = (palette_only,)
    assert "Palette" not in [label for label, _ in app._menus()]
    assert [(item.where, item.label) for item in app._palette_plugin_menus()] == [
        ("Palette", "Show Palette")
    ]


def test_all_group_address_details_and_first_tunnel_suggestion() -> None:
    rendered: list[tuple[str, int]] = []

    class Suggestion(_Integration):
        def __init__(self, label: str) -> None:
            super().__init__(label)
            self.suggestion = SuggestedGroupAddresses({})

        def render_group_address(self, raw: int) -> None:
            rendered.append((self.label, raw))

        def addresses_for_tunnel(
            self, interface: BusInterfaceInfo
        ) -> SuggestedGroupAddresses:
            return self.suggestion

    app = cast(Any, KnxGuiApp.__new__(KnxGuiApp))
    first = Suggestion("First")
    app._integrations = (_Integration("Menu only"), first, Suggestion("Second"))
    app._render_group_address_extras(42)
    assert rendered == [("First", 42), ("Second", 42)]
    tunnel = BusInterfaceInfo("BI-1", "Tunneling", 1, None, "", [])
    assert app._addresses_for_tunnel(tunnel) is first.suggestion


@pytest.mark.parametrize("managed", [False, True])
@pytest.mark.parametrize("mode", ["all", "search", "catalog"])
def test_tool_discovery_is_stored_on_its_own(
    monkeypatch: pytest.MonkeyPatch, managed: bool, mode: str
) -> None:
    saved: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        "editor_mcp.settings.save_settings",
        lambda name, value: saved.append((name, value)),
    )
    if managed:
        host.set_current(HostOptions(mcp_host="127.0.0.1", mcp_port=41000))

    from editor_gui.app.settings_pages import SettingsPagesMixin

    stub = SettingsPagesMixin()
    stub._mcp_config = McpSettings(  # pyright: ignore[reportPrivateUsage]
        managed_endpoint=("127.0.0.1", 41000) if managed else None
    )
    settings = {s.key: s for s in stub._mcp_settings()}  # pyright: ignore[reportPrivateUsage]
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
    assert stub._mcp_config.discovery == mode
    assert [(name, value["discovery"]) for name, value in saved] == [
        ("mcp_tools", mode)
    ]
    with pytest.raises(ValueError):
        setting.set("everything")
    assert stub._mcp_config.discovery == mode


@pytest.mark.parametrize("managed", [False, True])
def test_read_only_is_a_switch_only_the_user_turns_off(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
    managed: bool,
) -> None:
    """The settings in a folder of its own: they are kept from one test to the next."""
    for name in ("XDG_DATA_HOME", "WIN_PD_OVERRIDE_LOCAL_APPDATA"):
        monkeypatch.setenv(name, str(tmp_path_factory.mktemp("settings")))
    if managed:
        host.set_current(HostOptions(mcp_host="127.0.0.1", mcp_port=41000))

    from editor_gui.app.settings_pages import SettingsPagesMixin

    stub = SettingsPagesMixin()
    stub._mcp_config = McpSettings(  # pyright: ignore[reportPrivateUsage]
        managed_endpoint=("127.0.0.1", 41000) if managed else None
    )
    queue = ProgramQueue(is_busy=lambda: False, start=lambda item: Future())
    stub._operations = cast(Any, SimpleNamespace(program_queue=queue))  # pyright: ignore[reportPrivateUsage]
    running, waiting, mine = (
        QueueItem(node, f"1.1.{node}", "", DownloadScope.FULL, origin=origin)
        for node, origin in ((1, ORIGIN_MCP), (2, ORIGIN_MCP), (3, None))
    )
    for item in (running, waiting, mine):
        queue.enqueue(item)
    settings = {s.key: s for s in stub._mcp_settings()}  # pyright: ignore[reportPrivateUsage]
    setting = settings["mcp_read_only"]
    assert setting.kind == "bool" and setting.shown() and not setting.read_only()
    assert setting.get is not None and setting.set is not None
    assert setting.get() is False
    assert setting.mcp_may_set(True) and not setting.mcp_may_set(False)
    # Nor does an AI tool make the server reachable from the network, or take its token away.
    stub._mcp_config.token = "mine"  # pyright: ignore[reportPrivateUsage]
    assert not settings["mcp_host"].mcp_may_set("0.0.0.0")
    assert not settings["mcp_token"].mcp_may_set("")
    setting.set(True)
    assert setting.get() is True and stub._mcp_config.read_only  # pyright: ignore[reportPrivateUsage]
    # What an AI tool had waiting does not start any more; the rest goes on.
    assert queue.active == [running, mine]
    assert waiting.state is OperationState.CANCELED
    setting.set(False)
    assert setting.get() is False
