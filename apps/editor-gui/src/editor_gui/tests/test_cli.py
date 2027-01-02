"""``--help`` lists every argument of the editor and ends without starting anything."""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from editor_gui import classic, cli, main
from editor_gui.web import web_options

_SOURCE = Path(main.__file__).parent


def _options_read() -> set[str]:
    """The options named in the code that reads the command line."""
    found: set[str] = set()
    for module in (
        "main.py",
        "classic.py",
        "start_options.py",
        "host.py",
        "web/__init__.py",
    ):
        tree = ast.parse((_SOURCE / module).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                match = re.fullmatch(r"(--[a-z][a-z-]*)=?", node.value)
                if match:
                    found.add(match.group(1))
    return found


def test_the_help_and_the_code_know_the_same_options() -> None:
    # The options of the help are those the editor takes as known (start_options.py).
    assert _options_read() | {"-h", "--help"} == set(cli.options())


def test_the_help_fits_a_terminal() -> None:
    assert all(len(line) <= 80 for line in cli.help_text().splitlines())


def test_the_help_tells_which_options_take_a_value() -> None:
    options = cli.options()
    assert options["--web"].value == "optional"
    assert options["--web-key"] == cli.Option("--web-key=FILE", "needed")
    assert options["--no-connect"] == cli.Option("--no-connect", "none")


def test_help_says_what_logged_frames_show() -> None:
    text = " ".join(cli.help_text().split())
    assert (
        "authentication codes are shown as zeros; the rest stays readable, such as "
        "group values, addresses and device settings." in text
    )


def test_the_web_arguments_in_the_help_are_understood() -> None:
    options = web_options(
        [
            "editor",
            "--web=0.0.0.0:9000",
            "--web-password-file=pw.txt",
            "--web-trust-proxy",
            "--web-proxy-ip=172.30.32.2",
            "--web-files=files",
            "--web-idle=5",
            "--web-cert=c.pem",
            "--web-key=k.pem",
            "--web-no-browser",
            "--web-no-tray",
        ]
    )
    assert options is not None
    assert (options.host, options.port, options.idle_minutes) == ("0.0.0.0", 9000, 5.0)
    assert options.proxy_ips == ("172.30.32.2",)
    assert not options.open_browser and not options.tray


@pytest.mark.parametrize("argument", ["-h", "--help"])
def test_help_ends_without_starting(
    argument: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["XKNX-Editor", "--web", argument])

    def start() -> None:
        raise AssertionError("the editor started")

    monkeypatch.setattr(main, "_main", start)
    main.main()
    assert capsys.readouterr().out.startswith("Usage: XKNX-Editor")


def test_without_a_terminal_the_help_shows_in_a_message_box(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown: list[str] = []
    monkeypatch.setattr(cli, "_write_terminal", lambda text: False)
    monkeypatch.setattr(
        "imgui_bundle.portable_file_dialogs.message",
        lambda title, text, *_: (
            shown.append(text) or SimpleNamespace(result=lambda: None)
        ),
    )
    cli.show_help()
    assert shown == [cli.help_text()]


def test_no_terminal_elsewhere_than_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "platform", "linux")
    assert not cli._write_terminal("text")


def test_log_frames_is_only_set_by_its_option() -> None:
    assert classic.log_frames(["editor", "--log-frames"])
    assert not classic.log_frames(["editor"])
    # the program name is no option
    assert not classic.log_frames(["--log-frames"])
