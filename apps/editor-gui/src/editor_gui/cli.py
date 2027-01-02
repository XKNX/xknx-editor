"""The command line: ``--help`` lists every argument the editor takes, and ends."""

from __future__ import annotations

import re
import sys
import textwrap
from dataclasses import dataclass
from typing import Literal

from editor_gui.web import DEFAULT_HOST, DEFAULT_PORT

# Where the descriptions start and how wide the text may be (a terminal of 80 columns).
_COLUMN = 30
_WIDTH = 80

_GENERAL = (
    ("-h, --help", "Show this help and end."),
    (
        "--new-instance",
        "Start another editor without offering to switch to one that runs already.",
    ),
    (
        "--password-file=FILE",
        "Password of the project file given from the first line of FILE (or "
        "XKNX_PROJECT_PASSWORD) instead of asking for it.",
    ),
    (
        "--no-bus-writes",
        "Read from the bus only: Block Bus Writes stays on until the editor ends, whatever "
        "the setting says.",
    ),
    (
        "--no-connect",
        "Connect to no KNX interface at start, whatever the setting Connect at Startup says.",
    ),
    (
        "--log-frames",
        "Log every frame sent to and received from the KNX interface, raw (for error "
        "reports). KNX Secure keys, access keys and authentication codes are shown as "
        "zeros; the rest stays readable, such as group values, addresses and device "
        "settings.",
    ),
    (
        "--interface=NAME",
        "Use this user interface for this start only (default: classic).",
    ),
    ("--profile", "Print where the time went when the editor ends (for developers)."),
)
_WEB = (
    (
        "--web[=[host:]port]",
        "Serve the editor to a browser instead of showing a window (default "
        f"{DEFAULT_HOST}:{DEFAULT_PORT}; a port given must be free).",
    ),
    (
        "--web-password-file=FILE",
        "Sign-in password from the first line of FILE (or XKNX_WEB_PASSWORD).",
    ),
    ("--web-trust-proxy", "A proxy in front signs users in; no password."),
    (
        "--web-proxy-ip=IP[,IP...]",
        "Answer only connections from these addresses (the proxy in front).",
    ),
    (
        "--web-files=DIR",
        "Folder for uploaded, saved and exported files (default: files in the app's data "
        "folder).",
    ),
    (
        "--web-idle=MINUTES",
        "Control passes to another browser after this much inactivity (default 10).",
    ),
    ("--web-cert=FILE --web-key=FILE", "Serve HTTPS with this certificate and key."),
    ("--web-no-browser", "Do not open the browser at start (an autostart, a service)."),
    ("--web-no-tray", "No tray icon."),
)
_HOST = (
    (
        "--home-assistant",
        "Runs inside Home Assistant, started by its integration: Home Assistant updates the "
        "editor, so a new version is only announced.",
    ),
    (
        "--mcp=[host:]port",
        "Run the MCP server on this address from the start, with the token in "
        "XKNX_MCP_AUTH_TOKEN; its settings are not shown.",
    ),
    ("--mcp-url=URL", "The address MCP clients use (a proxy in front)."),
    (
        "--language=CODE",
        "The language of the program that starts the editor (e.g. de, pt-BR): the editor's "
        "language until one is chosen in its settings, in place of the system's.",
    ),
)


@dataclass(frozen=True)
class Option:
    # As the help writes it, e.g. "--password-file=FILE".
    form: str
    # Whether a value follows the name after a "=".
    value: Literal["none", "optional", "needed"]


def options() -> dict[str, Option]:
    """Every option the editor knows, by its name: those of the help."""
    found: dict[str, Option] = {}
    for entry, _ in (*_GENERAL, *_WEB, *_HOST):
        for match in re.finditer(r"(--?[a-z][a-z-]*)(\[?=\S+)?", entry):
            name, value = match.groups()
            found[name] = Option(
                match.group(),
                "none"
                if value is None
                else "optional"
                if value.startswith("[")
                else "needed",
            )
    return found


def wants_help(argv: list[str]) -> bool:
    return any(arg in ("-h", "--help") for arg in argv[1:])


def _options(entries: tuple[tuple[str, str], ...]) -> list[str]:
    lines: list[str] = []
    for option, meaning in entries:
        wrapped = textwrap.wrap(meaning, _WIDTH - _COLUMN)
        first = f"  {option}"
        if len(first) < _COLUMN:
            lines.append(first.ljust(_COLUMN) + wrapped[0])
            wrapped = wrapped[1:]
        else:
            lines.append(first)
        lines.extend(" " * _COLUMN + line for line in wrapped)
    return lines


def help_text() -> str:
    intro = textwrap.wrap(
        "Edits KNX projects. Opens the project file given (.xknx, or a .knxproj to import), "
        "otherwise starts on the Welcome screen.",
        _WIDTH,
    )
    return "\n".join(
        [
            "Usage: XKNX-Editor [options] [project file]",
            "",
            *intro,
            "",
            "Options:",
            *_options(_GENERAL),
            "",
            "Browser UI:",
            *_options(_WEB),
            "",
            "Started by another program:",
            *_options(_HOST),
        ]
    )


def show_help() -> None:
    """Write the help to the terminal the editor was started from; without one (the Windows app
    has no console of its own when started from the desktop) in a message box."""
    text = help_text()
    if _write_terminal(text):
        return
    from imgui_bundle import portable_file_dialogs as pfd

    pfd.message("XKNX Editor", text, pfd.choice.ok, pfd.icon.info).result()


def _write_terminal(text: str) -> bool:
    if sys.stdout is not None:
        print(text, flush=True)
        return True
    return write_parent_console(text)


def write_parent_console(text: str) -> bool:
    """Write into the console the packaged Windows app was started from, if there is one."""
    if sys.platform != "win32":
        return False
    # The packaged Windows app is a window program: it writes into the console it was started
    # from once it is attached to it.
    import ctypes

    attach_parent_process = -1
    if not ctypes.windll.kernel32.AttachConsole(attach_parent_process):
        return False
    try:
        with open("CONOUT$", "w", encoding="utf-8") as console:
            console.write("\n" + text + "\n")
    except OSError:
        return False
    return True
