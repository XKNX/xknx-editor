"""The Gira gateway window with scripted input, a real project and a simulated gateway."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import gira_gateway as ui
from editor_gui.tests.slider_input import taken
from xknxeditor.app import gira_gateway as model
from xknxeditor.app.device import Device
from xknxeditor.app.gira_gateway import configuration
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.gira_gateway_support import (
    synthetic_application,
)
from xknxeditor.dali.gira_gateway import GiraGatewayBusState
from xknxeditor.dali.gira_gateway_model import (
    CHANNEL_ENABLED,
    CHANNEL_NAME,
    EFFECT_BRIGHTNESS_BASE,
    EFFECT_COLOUR_VALUES_BASE,
    EFFECT_ENABLED_BASE,
    EFFECT_NAME_BASE,
    SCENE_ENABLED,
    SCENE_NAME,
    GiraGatewayEcg,
    GiraGatewayEffectStep,
    GiraGatewayEffectValue,
    channel_parameter,
    read_ecgs,
    read_effect,
    read_scene,
    set_effects,
    set_scene_member,
)

# Set anew by every change: the project's stamp and the revision of the download.
STAMP = {721, 722, 723, 65015}


def _ecg(number: int, groups: tuple[int, ...], long_address: int) -> GiraGatewayEcg:
    return GiraGatewayEcg(
        number,
        name=f"Lamp {number}",
        groups=groups,
        device_type=6,
        long_address=long_address,
        found_type=6,
        assigned=True,
    )


def empty_application() -> Any:
    """The parameters of :func:`configured_values`, with nothing in use but channel 1."""
    defaults: dict[int, str] = {
        number: "0" for number in (721, 722, 723, 742, 746, 747, 65224)
    }
    for number in (1, 2, 3, 4):
        defaults.update(GiraGatewayEcg(number, name="").parameters())
    for channel in (1, 2, 3, 35, 36):
        defaults[channel_parameter(channel, CHANNEL_ENABLED)] = str(int(channel == 1))
        defaults[channel_parameter(channel, CHANNEL_NAME)] = ""
    for scene in range(1, 17):
        defaults[scene * 1000 + SCENE_ENABLED] = "0"
        defaults[scene * 1000 + SCENE_NAME] = ""
        for channel in (1, 2, 35):
            for included in (True, False):
                defaults.update(
                    set_scene_member(
                        defaults,
                        scene,
                        channel,
                        included=included,
                        brightness=173,
                        kelvin=2700,
                    )
                )
    steps = tuple(GiraGatewayEffectStep() for _ in range(4))
    for effects in ({n: steps for n in (1, 2, 3)}, {n: steps[:1] for n in (1, 2, 3)}):
        defaults.update(set_effects(defaults, effects))
    for effect in (1, 2, 3):
        defaults[EFFECT_ENABLED_BASE + effect] = "0"
        defaults[EFFECT_NAME_BASE + effect] = ""
    # Room for the values of every step's channels.
    for number in range(8):
        defaults.setdefault(EFFECT_BRIGHTNESS_BASE + number, "0")
        defaults.setdefault(EFFECT_COLOUR_VALUES_BASE + number, "0")
    return synthetic_application(defaults, objects=True)


def configured_values(values: dict[int, str]) -> dict[int, str]:
    """Channels 1, 2 and single 3, ECGs 1 to 4, scenes 1 and 2 and effects 1 and 2 in use."""
    result: dict[int, str] = {}
    for ecg in (
        _ecg(1, (1,), 0x111111),
        _ecg(2, (1, 2), 0x222222),
        _ecg(3, (), 0x333333),
        # Found on the bus, but not in use.
        GiraGatewayEcg(
            4, name="Lamp 4", long_address=0x444444, device_type=6, found_type=6
        ),
    ):
        result.update(ecg.parameters())
    for channel in (1, 2, 35):
        result[channel_parameter(channel, CHANNEL_ENABLED)] = "1"
        result[channel_parameter(channel, CHANNEL_NAME)] = f"Channel {channel}"
    for scene in (1, 2):
        result[scene * 1000 + SCENE_ENABLED] = "1"
        result[scene * 1000 + SCENE_NAME] = f"Scene {scene}"
        for channel in (1, 35):
            result.update(
                set_scene_member(
                    values | result,
                    scene,
                    channel,
                    included=True,
                    brightness=100,
                    kelvin=3000,
                )
            )
    stop = GiraGatewayEffectStep((GiraGatewayEffectValue(1, 0, 2700),))
    result.update(
        set_effects(
            values | result,
            {
                1: (
                    GiraGatewayEffectStep((GiraGatewayEffectValue(1, 80, 3000),)),
                    GiraGatewayEffectStep((GiraGatewayEffectValue(2, 90, 4000),)),
                    stop,
                ),
                2: (
                    GiraGatewayEffectStep((GiraGatewayEffectValue(35, 70, 5000),)),
                    stop,
                ),
            },
        )
    )
    for effect in (1, 2):
        result[EFFECT_ENABLED_BASE + effect] = "1"
        result[EFFECT_NAME_BASE + effect] = f"Effect {effect}"
    return result


def entries(values: dict[int, str]) -> dict[tuple[str, int], object]:
    """Everything the window edits, one entry for each thing with a number of its own."""
    result: dict[tuple[str, int], object] = {}
    for ecg in read_ecgs(values):
        result["ecg", ecg.number] = ecg
    for channel in (*range(1, 33), *range(33, 97)):
        result["channel", channel] = (
            values.get(channel_parameter(channel, CHANNEL_ENABLED), "0"),
            values.get(channel_parameter(channel, CHANNEL_NAME), ""),
        )
    for n in range(1, 17):
        result["scene", n] = (
            values.get(n * 1000 + SCENE_ENABLED, "0"),
            values.get(n * 1000 + SCENE_NAME, ""),
            read_scene(values, n),
        )
        result["effect", n] = (
            values.get(EFFECT_ENABLED_BASE + n, "0"),
            values.get(EFFECT_NAME_BASE + n, ""),
            read_effect(values, n),
        )
    return result


class Gateway:
    """Notes every command; ``results`` and ``failures`` are by the command's name."""

    def __init__(self) -> None:
        self.sent: list[tuple[Any, ...]] = []
        self.results: dict[str, Any] = {}
        self.failures: dict[str, BaseException] = {}

    def __call__(self, *_: Any, **__: Any) -> Gateway:
        return self

    def __getattr__(self, name: str) -> Any:
        async def command(*args: Any, **options: Any) -> Any:
            if name not in ("check_project", "validate_connection", "close_test"):
                self.sent.append((name, *args))
            if name in self.failures:
                raise self.failures[name]
            return self.results.get(name)

        return command


def _disabled() -> bool:
    return bool(
        imgui.get_current_context().current_item_flags & imgui.ItemFlags_.disabled
    )


class GatewayWindow:
    """Render the panel; one click a frame, on what is enabled."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
        self.folder = folder
        self.project = ProjectService(CatalogService(folder / "catalog.xknxcatalog"))
        self.project.set_logger(Logger(LogService(), "project"))
        self.project.new(folder / "test.xknx")
        self.node, self.other = self._add_gateway(), self._add_gateway()
        device = self.project.find_device_by_node_id(self.other)
        assert device is not None
        self.other_values = configuration(device)
        self.gateway = Gateway()
        self.queued: list[tuple[Any, Callable[[], None], bool, QueueItem]] = []
        self.panel = ui.GiraGatewayPanel(self.queue, self.project)
        self.section = ""
        self.click = self.clicked = self.menu = self.key = ""
        self.inputs: dict[str, Any] = {}
        self.buttons: list[str] = []
        self.messages: list[str] = []
        self.path: Path | None = None
        self._last = ""
        dialog = SimpleNamespace(ready=lambda: True)
        monkeypatch.setattr(model, "GiraGateway", self.gateway)
        for name, value in {
            "GiraGateway": self.gateway,
            "collapsing_header": lambda label, **_: (
                bool(self.section) and label.endswith("###gira-gateway-" + self.section)
            ),
            "tree_node": self._tree_node,
            "checkbox": self._checkbox,
            "combo": self._input,
        }.items():
            monkeypatch.setattr(ui, name, value)
        for name, value in {
            "button": self._button,
            "slider_int": self._input,
            "input_int": self._input,
            "input_text": self._input,
            "selectable": self._selectable,
            "text_wrapped": self.messages.append,
            "text_unformatted": self.messages.append,
            "is_item_clicked": lambda *_: False,
            "begin_popup_context_item": lambda: (
                bool(self.menu) and self._last == self.menu
            ),
            "end_popup": lambda: None,
            "menu_item": self._menu_item,
            "is_window_focused": lambda: True,
            "is_key_pressed": lambda key: bool(self.key) and key == imgui.Key[self.key],
        }.items():
            monkeypatch.setattr(imgui, name, value)
        monkeypatch.setattr(
            ui.file_dialogs,
            "save_file",
            lambda *_a, **_k: SimpleNamespace(
                ready=dialog.ready, result=lambda: str(self.path or "")
            ),
        )
        monkeypatch.setattr(
            ui.file_dialogs,
            "open_file",
            lambda *_a, **_k: SimpleNamespace(
                ready=dialog.ready,
                result=lambda: [str(self.path)] if self.path else [],
            ),
        )

    def _add_gateway(self) -> int:
        node = self.project.add_device("P-1", "HP-1", "TW", empty_application())
        assert node is not None
        device = self.project.find_device_by_node_id(node)
        assert device is not None
        model.save_configuration(
            self.project, device, configured_values(configuration(device))
        )
        return node

    # --- controls

    def _take(self, label: str) -> bool:
        if label != self.click or _disabled() or self.clicked:
            return False
        self.clicked = label
        return True

    def _button(self, label: str) -> bool:
        if not _disabled():
            self.buttons.append(label)
        return self._take(label)

    def _input(self, label: str, current: Any, *args: Any) -> tuple[bool, Any]:
        new = taken(self.inputs[label], args) if label in self.inputs else current
        # A text field and a slider can have the same label.
        if _disabled() or new == current or type(new) is not type(current):
            return False, current
        return True, new

    def _checkbox(self, label: str, value: bool) -> tuple[bool, bool]:
        if self._take(label):
            return True, not value
        return self._input(label, value)

    def _tree_node(self, label: str) -> bool:
        imgui.tree_push(label)
        self._last = label.rsplit("###", 1)[-1]
        return True

    def _selectable(self, label: str, selected: bool) -> tuple[bool, bool]:
        self._last = label.rsplit("###", 1)[-1]
        return self._take(self._last) or self._last == self.menu, selected

    def _menu_item(
        self, label: str, _shortcut: str, _selected: bool, enabled: bool = True
    ) -> tuple[bool, bool]:
        return enabled and self._take(label), False

    # --- the window

    @property
    def device(self) -> Device:
        device = self.project.find_device_by_node_id(self.node)
        assert device is not None
        return device

    @property
    def values(self) -> dict[int, str]:
        return configuration(self.device)

    @property
    def steps(self) -> int:
        """How many undo steps the project has."""
        return sum(not entry.reverted for entry in self.project.history())

    def queue(
        self,
        device: Device,
        op: Any,
        _text: str,
        ended: Callable[[], None],
        write: bool,
    ) -> QueueItem:
        item = QueueItem(
            node_id=device.node_id,
            address=device.individual_address,
            name=device.name,
            scope=None,
        )
        self.queued.append((op, ended, write, item))
        return item

    async def execute(self) -> bool:
        """Run what is queued; returns whether it was announced as a write."""
        ((op, ended, write, item),) = self.queued
        self.queued.clear()
        try:
            await op(object())
        except Exception as exc:
            item.state, item.message = OperationState.FAILED, str(exc)
        except BaseException:
            item.state = OperationState.CANCELED
        else:
            item.state = OperationState.FINISHED
        ended()
        return write

    def end(self, state: OperationState, message: str | None) -> None:
        """End what is queued without having started it."""
        ((_, ended, _, item),) = self.queued
        self.queued.clear()
        item.state, item.message = state, message
        ended()

    def frame(
        self,
        click: str = "",
        section: str | None = None,
        *,
        menu: str = "",
        key: str = "",
        connected: bool = True,
        **_: Any,
    ) -> None:
        """Draw once and click ``click``: a button, a checkbox, a row or, with ``menu``, an
        entry of that row's context menu."""
        if section is not None:
            self.section = section
        self.click, self.clicked, self.menu, self.key = click, "", menu, key
        self.messages.clear()
        self.buttons.clear()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(1300, 2300))
        imgui.begin("Gateway")
        self.panel.render(self.device, connected=connected)
        imgui.end()
        imgui.end_frame()

    def do(self, *clicks: str, section: str | None = None) -> None:
        """Click one after the other; each has to be there and enabled."""
        if section is not None:
            self.section = section
        for click in clicks:
            self.frame(click)
            assert self.clicked == click, (click, self.buttons)
        self.frame()


@pytest.fixture(name="window")
def gateway_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[GatewayWindow]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename(None)
    io.display_size = imgui.ImVec2(1400, 2400)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        yield GatewayWindow(monkeypatch, tmp_path)
    finally:
        imgui.destroy_context(ctx)


def scanned(*ecgs: GiraGatewayEcg) -> GiraGatewayBusState:
    return GiraGatewayBusState(7, b"123456", ecgs)
