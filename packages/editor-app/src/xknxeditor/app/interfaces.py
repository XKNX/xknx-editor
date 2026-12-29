"""User interfaces offered by installed packages."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from importlib.metadata import entry_points

from xknxeditor.app.messages import S
from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.app.settings_model import Setting

ENTRY_POINT_GROUP = "xknx_editor.interfaces"
CLASSIC = "classic"
_running = CLASSIC
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Start:
    """The command line as the editor takes it."""

    argv: list[str]  # The program and the arguments understood, as in sys.argv.
    messages: list[str]  # What was not understood, to be told to the user.
    left_out: list[str]  # Arguments after options that are no project to open.


@dataclass(frozen=True)
class Interface:
    name: str
    label: Callable[[], str]
    start: Callable[[Start], None]

    def run(self, arguments: Start) -> None:
        """Keep the running interface distinct from the preference for the next start."""
        global _running
        _running = self.name
        try:
            self.start(arguments)
        finally:
            _running = CLASSIC


@cache
def installed() -> dict[str, Interface]:
    """Additional interfaces. The editor supplies classic."""
    found: dict[str, Interface] = {}
    try:
        entries = entry_points(group=ENTRY_POINT_GROUP)
    except Exception:
        _LOG.warning("Cannot read user interface entry points", exc_info=True)
        return found
    for entry in entries:
        try:
            if entry.name == CLASSIC or entry.name in found:
                raise ValueError("duplicate interface name")
            interface = entry.load()
            if not isinstance(interface, Interface) or interface.name != entry.name:
                raise ValueError("expected an Interface with the entry point's name")
            if not callable(interface.start) or not callable(interface.label):
                raise ValueError("expected callable start and label")
            found[entry.name] = interface
        except (Exception, SystemExit):
            _LOG.warning("Ignoring interface %s", entry.name, exc_info=True)
    return found


def choices() -> list[tuple[str, str]]:
    """Choices for Settings and View, translated in the current language."""
    if not installed():
        return []
    return [(CLASSIC, S.INTERFACE_CLASSIC)] + [
        (item.name, item.label()) for item in installed().values()
    ]


def preference() -> str:
    name = load_settings("app").get("interface")
    return name if isinstance(name, str) and name in installed() else CLASSIC


def choose(name: str, notify: Callable[[str], None]) -> None:
    data = load_settings("app")
    if data.get("interface", CLASSIC) != name:
        data["interface"] = name
        if save_settings("app", data) and name != _running:
            notify(S.INTERFACE_NEXT_START)


def setting(notify: Callable[[str], None]) -> Setting:
    return Setting(
        "interface",
        lambda: S.USER_INTERFACE,
        "choice",
        get=preference,
        set=lambda name: choose(name, notify),
        choices=choices,
    )
