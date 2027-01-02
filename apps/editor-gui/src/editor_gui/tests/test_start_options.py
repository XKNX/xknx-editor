"""What the editor makes of a command line it does not fully understand."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui import classic as main
from editor_gui import cli, start_options
from editor_gui import main as launcher
from editor_gui.app import wiring
from editor_gui.classic import KnxGuiApp, no_bus_writes, no_connect, startup_file
from editor_gui.host import host_options
from editor_gui.web import web_options
from xknxeditor.app.interfaces import Start


def check(*arguments: str) -> Start:
    return start_options.check(["XKNX-Editor", *arguments], exists=lambda _path: False)


def _example(name: str, option: cli.Option) -> str:
    return name if option.value == "none" else f"{name}=8080"


def test_every_option_of_the_help_is_known() -> None:
    arguments = [_example(name, option) for name, option in cli.options().items()]
    checked = check(*arguments, "--web", "Haus.xknx")
    assert checked.argv[1:] == [*arguments, "--web", "Haus.xknx"]
    assert checked.messages == []


@pytest.mark.parametrize(
    "typed",
    [
        "--no-bus-write",
        "--no-bus-writes=1",
        "--no-bus-writes=0",
        "--no-bus-writes:1",
        "--No-Bus-Writes",
        "--no_bus_writes",
        "--no-bus-wirtes",
        "--no-bus",
        "--block-bus-writes",
        "-no-bus-writes",
        "—no-bus-writes",
        "/no-bus-writes",
        "no-bus-writes",
    ],
)
def test_a_mistyped_write_protection_protects(typed: str) -> None:
    checked = check(typed, "Haus.xknx")
    assert no_bus_writes(checked.argv)
    assert not no_connect(checked.argv)
    assert checked.argv[-1] == "Haus.xknx"
    (message,) = checked.messages
    assert "--no-bus-writes" in message
    assert "nothing is written to the bus" in message


@pytest.mark.parametrize(
    "typed",
    ["--no-conect", "--no-connect=1", "--No-Connect", "--no-connection", "-no-connect"],
)
def test_a_mistyped_no_connect_connects_to_nothing(typed: str) -> None:
    checked = check(typed)
    assert no_connect(checked.argv)
    assert not no_bus_writes(checked.argv)
    (message,) = checked.messages
    assert "connects to no KNX interface" in message


@pytest.mark.parametrize(
    "typed", ["--no-bus-writes --no-connect", "--no-bus-writes,--no-connect"]
)
def test_both_protections_in_one_argument(typed: str) -> None:
    checked = check(typed)
    assert no_bus_writes(checked.argv) and no_connect(checked.argv)


def test_no_other_option_counts_as_a_protection() -> None:
    for name, option in cli.options().items():
        if name in ("--no-bus-writes", "--no-connect"):
            continue
        # Also mistyped: without a letter, and with a value it does not take.
        for typed in (name[:-1], f"{name}=1", name.upper()):
            argv = check(typed).argv
            assert not no_bus_writes(argv) and not no_connect(argv), typed
        assert option.form.startswith(name)


@pytest.mark.parametrize(
    ("typed", "meant"),
    [
        ("--web-pasword-file=/x", "--web-password-file=FILE"),
        ("--new-instanc", "--new-instance"),
        ("--no-tray", "--web-no-tray"),
        ("--Log-Frames", "--log-frames"),
        ("--languag=de", "--language=CODE"),
    ],
)
def test_an_unknown_option_is_named_with_the_one_meant(typed: str, meant: str) -> None:
    checked = check(typed)
    assert checked.argv == ["XKNX-Editor"]
    name = typed.partition("=")[0]
    assert checked.messages == [
        f"unknown option {name} is ignored, did you mean {meant}?"
    ]


def test_an_option_of_a_newer_launcher_is_only_named_once() -> None:
    checked = check("--theme=dark", "--home-assistant", "--theme=light", "Haus.xknx")
    assert checked.messages == ["unknown option --theme is ignored"]
    assert checked.argv[1:] == ["--home-assistant", "Haus.xknx"]


def test_an_option_that_takes_no_value_is_named_with_the_right_form() -> None:
    checked = check("--log-frames=1")
    assert checked.argv == ["XKNX-Editor"]
    assert checked.messages == [
        "--log-frames takes no value and is ignored: write --log-frames"
    ]


@pytest.mark.parametrize(
    "arguments",
    [
        ("--password=secret",),
        ("--password", "secret"),
        ("--foo", "secret"),
        ("--foo=secret",),
        ("--password-file:secret",),
        ("-psecret",),
        ("-p", "secret"),
        ("--no-bus-write", "secret"),
        ("--no-connect=secret",),
        ("--log-frames=secret",),
        ("--web-password-file", "secret"),
        ("--web-pasword-file", "secret"),
        ("--mcp-url", "http://secret"),
    ],
)
def test_the_value_of_an_option_is_not_told_and_not_opened(
    arguments: tuple[str, ...],
) -> None:
    checked = check(*arguments)
    assert checked.messages
    assert "secret" not in " ".join(checked.messages)
    assert startup_file(checked.argv) is None


@pytest.mark.parametrize(
    "name", [name for name, option in cli.options().items() if option.value == "needed"]
)
def test_a_value_after_a_space_is_named_and_not_opened(name: str) -> None:
    checked = check(name, "/x", "Haus.xknx")
    (message,) = checked.messages
    assert cli.options()[name].form in message
    assert checked.left_out == ["/x"]
    opened = startup_file(checked.argv)
    assert opened is not None and Path(opened).name == "Haus.xknx"


def test_the_browser_ui_still_refuses_to_start_without_its_password_file() -> None:
    options = web_options(check("--web", "--web-password-file", "/x").argv)
    assert options is not None
    with pytest.raises(ValueError, match="names no file"):
        options.password()


def test_an_option_after_one_without_its_value_counts() -> None:
    checked = check("--web-password-file", "--no-bus-writes")
    assert no_bus_writes(checked.argv)
    assert host_options(check("--mcp", "--home-assistant").argv).home_assistant


@pytest.mark.parametrize("address", ["8080", "0.0.0.0:8080", "[::1]:8080", ":8080"])
def test_an_address_after_web_and_a_space_is_not_opened(address: str) -> None:
    checked = check("--web", address)
    assert startup_file(checked.argv) is None
    (message,) = checked.messages
    assert "--web[=[host:]port]" in message


@pytest.mark.parametrize(
    "file",
    ["Haus.xknx", "/data/-Haus.xknx", "/data/no-connect.xknx", "Haus.knxproj", "x"],
)
def test_a_project_file_still_opens(file: str) -> None:
    for before in ((), ("--web",), ("--new-instance",)):
        checked = check(*before, file)
        assert checked.argv[1:] == [*before, file]
        assert checked.messages == []


def test_a_file_named_like_an_option_opens(tmp_path: Path) -> None:
    file = tmp_path / "no-connect"
    file.touch()
    argv = ["XKNX-Editor", str(file)]
    assert start_options.check(argv).argv == argv
    assert start_options.check(
        ["XKNX-Editor", "no-connect"], exists=lambda _path: True
    ) == Start(["XKNX-Editor", "no-connect"], [], [])


def test_a_project_after_an_unknown_option_opens() -> None:
    assert check("--foo", "Haus.xknx").argv[1:] == ["Haus.xknx"]
    assert check("--foo", "bar", "Haus.XKNX").argv[1:] == ["Haus.XKNX"]


def test_arguments_of_the_system_cause_no_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    checked = check(
        "-psn_0_12345",
        "-NSDocumentRevisionsDebugMode",
        "YES",
        "-AppleLanguages",
        "(de)",
        "Haus.xknx",
        "--",
        "",
    )
    assert checked.messages == []
    assert startup_file(checked.argv) == startup_file(["XKNX-Editor", "Haus.xknx"])


# --- telling it ----------------------------------------------------------------------------------


def _tell(monkeypatch: pytest.MonkeyPatch, log: io.StringIO) -> tuple[Any, Any]:
    told: list[str] = []
    console: list[str] = []
    monkeypatch.setattr(wiring, "session_log", lambda: log)
    monkeypatch.setattr(
        cli, "write_parent_console", lambda text: bool(console.append(text))
    )
    app: Any = SimpleNamespace(_log=SimpleNamespace(warning=told.append))
    KnxGuiApp.tell_start_options(app, ["one", "two"])
    KnxGuiApp.tell_start_options(app, [])
    return told, console


def test_the_messages_go_through_the_log(monkeypatch: pytest.MonkeyPatch) -> None:
    # It writes to the terminal too.
    assert _tell(monkeypatch, io.StringIO()) == (["one", "two"], [])


def test_the_packaged_windows_app_also_tells_the_console_it_came_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = io.StringIO()
    monkeypatch.setattr(sys, "stdout", log)
    assert _tell(monkeypatch, log) == (["one", "two"], ["one\ntwo"])


def test_a_start_uses_what_was_understood(monkeypatch: pytest.MonkeyPatch) -> None:
    """``main`` itself, up to the point where the window would be made."""

    class Started(Exception):
        pass

    calls: list[Any] = []

    class App:
        def __init__(self, _catalog: Path, *, browser: bool) -> None:
            self.startup_file: str | None = None
            self.no_connect = False
            calls.append(self)

        def tell_start_options(self, messages: list[str]) -> None:
            calls.append(messages)

        def block_bus_writes_this_start(self) -> None:
            calls.append("blocked")

    def others() -> list[Any]:
        raise Started

    monkeypatch.setattr(main, "KnxGuiApp", App)
    monkeypatch.setattr(main, "others", others)
    # The start sets the language of the system for the whole process, also for the tests after.
    monkeypatch.setattr(launcher, "_detect_locale", lambda: "en")
    monkeypatch.setattr(launcher, "set_locale", lambda _language: None)
    monkeypatch.setattr(
        sys, "argv", ["editor", "--no-conect", "--no-bus-write", "--foo", "secret"]
    )
    with pytest.raises(Started):
        launcher._main()  # pyright: ignore[reportPrivateUsage]
    app, messages, blocked = calls
    assert app.no_connect and blocked == "blocked"
    assert app.startup_file is None
    assert len(messages) == 3 and "secret" not in " ".join(messages)
