"""Timeline plugin: plot decoded numeric group-value telegrams over time (BottomSpace)."""

from collections.abc import Callable, Mapping
from typing import Any

from editor_gui.plugins.timeline.messages import S
from editor_gui.plugins.timeline.ui import GaInfo, TimelinePanel
from xknxeditor.app.plugins.base import PanelDefinition, PluginAPI
from xknxeditor.app.plugins.monitor.formatting import dpt_code, type_origin_text
from xknxeditor.app.plugins.monitor.records import LogPart, MonitorRecord
from xknxeditor.app.plugins.project.service_mixins.linked_objects import ValueType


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
        self._types: Mapping[int, ValueType] = {}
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
        """Group addresses whose values have a DPT (the plottable ones), as (raw, label, dpt); the
        label tells when it is that of the linked group objects. The same list until an edit
        changes it, or another project."""
        project = self._api.project
        gas: list[Any] = project.group_addresses
        types = project.value_types()
        if gas is not self._gas or types is not self._types:
            self._gas, self._types = gas, types
            info = [
                (ga.raw, self._label(ga, shown), shown.token)
                for ga in gas
                if (shown := types.get(ga.id)) is not None
            ]
            if info != self._info:
                self._info = info
        return self._info

    @staticmethod
    def _label(ga: Any, shown: ValueType) -> str:
        label = f"{ga.address}  {ga.name}"
        if shown.from_objects:
            code = dpt_code(shown.token)
            label += f"  {type_origin_text(code, from_objects=True)}"
        # On one line, as every row of the list is as high as the others.
        return label.replace("\n", " ")

    @property
    def panels(self) -> list[PanelDefinition]:
        return self._panels

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        pass
