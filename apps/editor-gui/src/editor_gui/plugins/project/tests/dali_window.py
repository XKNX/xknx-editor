"""Drives the DALI commissioning window of a real project with a real mouse and keyboard, in front
of the editor's real operations queue and a simulated gateway."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import Future
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.base import Logger
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.program_queue import ProgramQueue
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import dali_commissioning as ui
from xknxeditor.dali.model import (
    DaliBusState,
    EcgAssignment,
    EcgState,
    Scene,
    SceneValue,
)
from xknxeditor.dali.profiles import profile_for

from .e64pro_window import E64Window

APP_ID = "M-0083_A-0154-40-0F69-O00EF"


def lamp(slot: int, group: int, address: int) -> EcgState:
    return EcgState(
        slot,
        True,
        ecg_type=6,
        group_index=group,
        ets_ecg_index=slot,
        long_address=address,
    )


class Gateway:
    """The gateway's DALI channels: what is written changes them, and every write is recorded."""

    def __init__(self) -> None:
        self.lamps = {
            0: [lamp(0, 1, 0xA0), lamp(1, 2, 0xA1), lamp(2, 16, 0xA2)],
            1: [lamp(0, 3, 0xB0), lamp(1, 4, 0xB1)],
        }
        # The lamps an installation finds, by channel.
        self.found: dict[int, list[EcgState]] = {}
        self.sent: list[tuple[Any, ...]] = []
        # Raised by the next operation once it reached the gateway.
        self.failure: BaseException | None = None

    def on(self, channel: int) -> Any:
        """The commissioner of a channel."""

        async def scan() -> DaliBusState:
            self._reached()
            return self._state(channel)

        async def commission(assignments: list[EcgAssignment]) -> bool:
            groups = {a.slot: (a.ets_index, a.group_index) for a in assignments}
            self.sent.append(("groups", channel, groups))
            self._reached()
            for ecg in self.lamps[channel]:
                if ecg.slot in groups:
                    ecg.group_index = groups[ecg.slot][1]
            return True

        async def write_scenes(scenes: list[Scene], *, levels_only: bool) -> None:
            assert levels_only
            levels = {
                s.index: {v.target_index: v.level for v in s.values} for s in scenes
            }
            self.sent.append(("scenes", channel, levels))
            self._reached()

        async def read_scenes() -> list[Scene]:
            return [Scene(3, values=[SceneValue(3, 1, 200)])]

        def install(kind: str) -> Callable[..., Awaitable[DaliBusState]]:
            async def run(*, on_progress: Any = None) -> DaliBusState:
                self.sent.append((kind, channel))
                self.lamps[channel] = self.found.get(channel, self.lamps[channel])
                self._reached()
                return self._state(channel)

            return run

        async def broadcast(on: bool) -> None:
            self.sent.append(("all", channel, on))
            self._reached()

        async def blink_ecg(slot: int, on: bool) -> None:
            self.sent.append(("blink", channel, slot, on))
            self._reached()

        async def read_templates() -> list[Any]:
            return []

        return SimpleNamespace(
            connection=SimpleNamespace(profile=profile_for(APP_ID), channel=channel),
            read_templates=read_templates,
            scan=scan,
            commission=commission,
            write_scenes=write_scenes,
            read_scenes=read_scenes,
            new_installation=install("new"),
            post_installation=install("post"),
            replace_ecg=install("replace"),
            broadcast=broadcast,
            blink_ecg=blink_ecg,
        )

    def _state(self, channel: int) -> DaliBusState:
        return DaliBusState(channel, (1, 2, 3), deepcopy(self.lamps[channel]))

    def _reached(self) -> None:
        failure, self.failure = self.failure, None
        if failure is not None:
            raise failure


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
            "editor_gui.programming_dali.run_dali_operation", self._operation
        )
        monkeypatch.setattr(self.connection, "run_async", self._run_async)
        self.plugin = self._plugin()
        self.dali = self.plugin._dali_panel
        for name in ("button", "input_int"):
            monkeypatch.setattr(imgui, name, self._recorded(getattr(imgui, name)))
        monkeypatch.setattr(ui, "checkbox", self._recorded(ui.checkbox))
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
