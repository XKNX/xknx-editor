"""Integration packages supply their services and lazy MCP registrations together."""

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from typing import Any

from xknxeditor.app.integrations import BuildIntegration

_GROUP = "xknx_editor.integrations"
_LOG = logging.getLogger(__name__)


class InsideHomeAssistant:
    """Host marker shared by integrations running inside Home Assistant."""


@dataclass(frozen=True)
class Registration:
    name: str
    build: BuildIntegration
    # The concrete server and context types belong to editor-mcp.
    register_tools: Callable[[Any, Any], None]
    order: int = 0


def installed(
    host: object | None = None, *, bundled: Iterable[str] = ()
) -> tuple[Registration, ...]:
    """Call each factory with the interface's host. None means unavailable.

    Lower order first, then by name. The first valid entry for each name wins.
    Bundled packages follow the wiring convention even if an old installation
    or a frozen executable lacks their entry point metadata.
    """
    found: dict[str, Registration | None] = {}

    def load(entry: EntryPoint) -> None:
        try:
            if entry.name in found:
                raise ValueError("duplicate integration name")
            item = entry.load()(host)
            if item is not None and (
                not isinstance(item, Registration)
                or item.name != entry.name
                or not callable(item.build)
                or not callable(item.register_tools)
                or type(item.order) is not int
            ):
                raise ValueError("expected a Registration with the entry point's name")
            found[entry.name] = item
        except (Exception, SystemExit):
            _LOG.warning("Ignoring integration %s", entry.name, exc_info=True)

    try:
        for entry in entry_points(group=_GROUP):
            load(entry)
    except (Exception, SystemExit):
        _LOG.warning("Cannot read integration entry points", exc_info=True)
    for name in bundled:
        if name not in found:
            _LOG.warning("Missing integration metadata for %s, loading directly", name)
            load(EntryPoint(name, f"xknxeditor.{name}.wiring:integration", _GROUP))
    return tuple(
        sorted((i for i in found.values() if i), key=lambda i: (i.order, i.name))
    )
