"""Apply the live bus settings before saving the connection."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.connection import settings_store
from xknxeditor.app.plugins.connection.write_guard import (
    parse_protected,
    protected_patterns,
    set_protected,
)
from xknxeditor.app.settings_model import Setting
from xknxeditor.download.timeouts import bus_timeouts, set_bus_timeouts

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base import Logger


def timeout_setting(
    save: Callable[[], None],
    name: str,
    label: Callable[[], str],
    hint: Callable[[], str],
) -> Setting:
    """A wait of the bus exchanges (``BusTimeouts`` fields) in whole seconds."""

    def change(value: object) -> None:
        current = bus_timeouts()
        seconds = settings_store.timeout_seconds(value, getattr(current, name))
        set_bus_timeouts(replace(current, **{name: seconds}))
        save()

    return Setting(
        f"{name}_timeout",
        label,
        "int",
        get=lambda: round(getattr(bus_timeouts(), name)),
        set=change,
        bounds=settings_store.TIMEOUT_BOUNDS,
        hint=hint,
    )


def apply_protected(value: object, log: Logger, save: Callable[[], None]) -> None:
    """Raises :class:`ValueError` naming the entries that are no group address or group."""
    patterns = parse_protected(str(value))
    if patterns != protected_patterns():
        log.info("protected group addresses", patterns=" ".join(patterns))
    set_protected(patterns)
    save()


def only_adds_protected(value: object) -> bool:
    """Whether an MCP client may set Protected Group Addresses to ``value``: only when it keeps
    every entry (it may add, never take out). A list with an entry that is no group address
    passes here, so the setting refuses it with the entries named."""
    try:
        new = set(parse_protected(str(value)))
    except ValueError:
        return True
    return new >= set(protected_patterns())
