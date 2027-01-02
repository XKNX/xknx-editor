"""Drives the DALI commissioning window of a real project with a real mouse and keyboard, in front
of the editor's real operations queue and a simulated gateway."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import dali_commissioning as ui
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ProgramQueue
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.dali_window import Gateway

from .e64pro_window import E64Window


class DaliWindow(E64Window):
    """The DALI tab for one gateway at a time, as the device editor shows it."""

    def __init__(
        self, project: ProjectService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.project = project
        self.gateway = Gateway()
        self.shown = 0
        # Hold an operation back after it was started, to change something meanwhile.
        self.hold = False
        self.held: list[tuple[Any, int, Future[Any]]] = []
        self.started = 0
        self.values = {}
        self.texts = []
        self._rects = {}
        self._choose = None
        self.connection: Any = ConnectionService()
        self.connection.set_logger(Logger(LogService(), "connection"))
        self.connection._xknx = object()
        monkeypatch.setattr(
            "xknxeditor.app.programming_dali.run_dali_operation", self._operation
        )
        # No coupler on the way.
        monkeypatch.setattr(
            self.connection, "_over_route", lambda _device, operation: operation(None)
        )
        monkeypatch.setattr(self.connection, "run_async", self._run_async)
        self.plugin = self._plugin()
        self.dali = self.plugin._dali_panel
        for name in ("button", "input_int"):
            monkeypatch.setattr(imgui, name, self._recorded(getattr(imgui, name)))
        for name in ("checkbox", "wrapped_checkbox"):
            monkeypatch.setattr(ui, name, self._recorded(getattr(ui, name)))
        for name in ("text", "text_wrapped", "text_disabled"):
            monkeypatch.setattr(imgui, name, self._text(getattr(imgui, name)))
        monkeypatch.setattr(ui, "combo", self._combo)
        table = ui.begin_data_table

        def begin_data_table(name: str, columns: int, flags: int, size: Any) -> bool:
            # The table fills the window; here the buttons below it have to be in reach.
            return table(name, columns, flags, imgui.ImVec2(size.x, 300))

        monkeypatch.setattr(ui, "begin_data_table", begin_data_table)

    def _plugin(self) -> Any:
        """The project plugin with its real queue in front of the connection."""
        project = self.project
        plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
        plugin._api = SimpleNamespace(
            connection=self.connection, main_thread=None, project=project
        )
        plugin.operations = operations = OperationsService.__new__(OperationsService)
        operations._api = plugin._api
        operations.program_queue = ProgramQueue(
            is_busy=lambda: False,
            start=operations._start_program,
            on_finished=operations._on_operation_finished,
            error_text=operations.program_error_text,
            generation=lambda: project.generation,
        )
        return plugin

    # --- the bus ---

    def _operation(
        self, _xknx: Any, _address: str, _security: Any, channel: int, op: Any, **_: Any
    ) -> Any:
        return op, channel

    def _run_async(self, operation: tuple[Any, int]) -> Future[Any]:
        self.started += 1
        future: Future[Any] = Future()
        if self.hold:
            self.held.append((*operation, future))
        else:
            self._execute(*operation, future)
        return future

    def _execute(self, op: Any, channel: int, future: Future[Any]) -> None:
        try:
            result = asyncio.run(op(self.gateway.on(channel)))
        except asyncio.CancelledError:
            future.cancel()
        except Exception as exc:
            future.set_exception(exc)
        else:
            future.set_result(result)

    def release(self) -> None:
        """Let the operation that was held back run."""
        ((op, channel, future),) = self.held
        self.held.clear()
        self.hold = False
        self._execute(op, channel, future)

    # --- what the user does ---

    def frame(self) -> list[str]:
        self.texts = []
        self.values = {}
        self._rects = {}
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.get_io().display_size)
        imgui.begin("DALI")
        self.dali.render(self.device, self.connection.can_reach_bus())
        imgui.end()
        imgui.end_frame()
        return self.texts

    def confirm(self, button: str) -> list[str]:
        """Click a button that asks, and say Continue."""
        self.click(button)
        self.click(S.DALI_CONTINUE)
        return self.settle()

    def channel(self, number: int) -> None:
        assert self.choose(M.DALI_CHANNEL, M.DALI_CHANNEL_N.format(n=number + 1))
        self.settle()

    def group(self, slot: int, group: str) -> None:
        assert self.choose(f"##grp{slot}", group)

    def groups(self) -> dict[int, str]:
        """The table of the lamps: the group shown per slot."""
        self.settle()
        return {
            int(label.removeprefix("##grp")): shown[0]
            for label, shown in self.values.items()
            if label.startswith("##grp")
        }

    def scene(self, number: int) -> None:
        label = f"{S.DALI_SCENE}##dali_scene_sel"
        assert self.choose(label, S.DALI_SCENE_NUMBER.format(number=number + 1))

    def level(self, group: int, value: int) -> None:
        """Type the level of a group in the scene shown."""
        self.enter(self.level_field(group), str(value))
        self.settle()

    def level_field(self, group: int) -> str:
        return f"{S.DALI_GROUP_NUMBER.format(number=group)}##scn{group}"

    def number(self, slot: int, item: str) -> None:
        """Choose the ECG of the project for a lamp."""
        assert self.choose(f"##ecg{slot}", item)

    def numbers(self) -> dict[int, str]:
        """The table of the lamps: the ECG number shown per slot."""
        self.settle()
        return {
            int(label.removeprefix("##ecg")): shown[0]
            for label, shown in self.values.items()
            if label.startswith("##ecg")
        }
