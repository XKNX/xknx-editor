from __future__ import annotations

import math
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest

from editor_gui.plugins.monitor.plugin import MonitorPlugin
from editor_gui.plugins.monitor.tests.screen import Screen
from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.monitor import persistence
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.runtime.wiring import build_monitor

_RAW = bytes.fromhex("2900BCE0102F1820010081")


def _telegram(ticks: int = 0) -> MonitorRecord:
    return MonitorRecord(kind=RecordKind.TELEGRAM, ticks=ticks, raw=_RAW)


class Editor:
    """The monitor plugin with a project open."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, persist: bool) -> None:
        connection = ConnectionService()
        connection.set_logger(MagicMock())
        self.told: list[str] = []
        project = SimpleNamespace(
            is_open=True,
            loading=False,
            revision=1,
            download_generation=1,
            path=None,
            devices=[],
            unloaded_devices=[],
            group_addresses=[],
            value_types=dict,
            addresses_with_differing_objects=frozenset,
            group_address_style=None,
            get_space_tree=list,
            get_project_metadata=lambda: SimpleNamespace(name="House"),
            ensure_guid=lambda: "guid-a",
            subscribe=lambda _event, _callback: lambda: None,
        )
        api = SimpleNamespace(
            connection=connection,
            project=project,
            log=MagicMock(),
            tell_refused=self.told.append,
        )
        plugin_api = cast(PluginAPI, api)
        service, self.recording = build_monitor(plugin_api)
        self.plugin = MonitorPlugin(plugin_api, service, self.recording)
        self.recording.set_persist(persist)
        self.log = self.plugin.service.channel(MonitorKind.GROUP).log
        self.file = persistence.group_file("guid-a", "House")
        self.screen = Screen(monkeypatch, self.plugin.panels[0].render)

    def autosave(self) -> None:
        """A frame in which a save is due, and its end."""
        self.recording._last_autosave = -math.inf  # pyright: ignore[reportPrivateUsage]
        self.recording.autosave_tick()
        thread = self.recording._saver._thread  # pyright: ignore[reportPrivateUsage]
        if thread is not None:
            thread.join(60)

    @property
    def saved(self) -> int:
        return len(persistence.load(self.file))

    def press(self, icon: str, name: str) -> None:
        self.screen.click(f"{icon}##{name}_{MonitorKind.GROUP.value}")
