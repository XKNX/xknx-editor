"""Timeline plugin: plot decoded numeric group-value telegrams over time (BottomSpace)."""

from collections.abc import Callable
from typing import Any

from editor_gui.plugins.timeline.messages import S
from editor_gui.plugins.timeline.ui import GaInfo, TimelinePanel
from xknxeditor.app.plugins.base import PanelDefinition, PluginAPI
from xknxeditor.app.plugins.monitor.records import LogPart, MonitorRecord


class TimelinePlugin:
    name = "timeline"

    def __init__(
        self,
        api: PluginAPI,
        read_log: Callable[[MonitorRecord | None], LogPart],
        is_recording: Callable[[], bool],
    ) -> None:
        self._api = api
        # The project's group addresses last read, and what _ga_info made of them.
        self._gas: list[Any] = []
        self._info: list[GaInfo] = []
        self._panel = TimelinePanel(
            read_log=read_log,
            is_recording=is_recording,
            get_ga_info=self._ga_info,
            is_open=lambda: api.project.is_open,
        )
        self._panels = [
            PanelDefinition(
                name="timeline",
                label=S.PANEL_TIMELINE,
                dock="BottomSpace",
                render=self._panel.render,
            ),
        ]

    def _ga_info(self) -> list[GaInfo]:
        """Group addresses that carry a DPT (the plottable ones), as (raw, label, dpt). The same
        list until the project reads its group addresses again (an edit, another project)."""
        gas: list[Any] = self._api.project.group_addresses
        if gas is not self._gas:
            self._gas = gas
            self._info = [
                # On one line, as every row of the list is as high as the others.
                (
                    ga.raw,
                    f"{ga.address}  {ga.name}".replace("\n", " "),
                    ga.datapoint_type,
                )
                for ga in gas
                if ga.datapoint_type
            ]
        return self._info

    @property
    def panels(self) -> list[PanelDefinition]:
        return self._panels

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        pass
