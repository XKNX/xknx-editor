""" "Update" in the Device panel for several devices: what the button updates, what the
window tells afterwards, and that it can be canceled."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.app.background import BackgroundMixin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.application_update_loss_support import (
    CHANGED,
    SAME,
    DialogFrames,
    UpdateSetup,
    made_application,
)
from editor_gui.plugins.project.ui import configure
from editor_gui.plugins.project.ui.configure import ConfigurePanel
from editor_gui.plugins.project.ui.update_loss import UpdateLossDialog
from editor_gui.strings import S as APP_S
from editor_gui.tests.mcp.server_support import _build_project_plugin
from xknxeditor.app.plugins.project.application_update import (
    ApplicationUpdateLoss,
    LostParameter,
)
from xknxeditor.app.plugins.project.service_mixins.app_change import (
    ApplicationUpdates,
    DeviceUpdate,
    NotUpdated,
    UpdateApplicationResult,
)
from xknxeditor.app.plugins.project.tests.application_update_defaults_support import (
    NEW_PROGRAM,
    OLD,
    OLD_PROGRAM,
)
from xknxeditor.proj import ProjectWriteError


class _Panel:
    """The "Update Application Program Version" part of the Device panel. Devices 1 to 3 have
    application A, 4 has B, 5 has none; ``newer`` are those with an update."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, newer: set[int]) -> None:
        apps = {1: "A", 2: "A", 3: "A", 4: "B", 5: None}
        self.devices: dict[int, Any] = {
            n: SimpleNamespace(
                node_id=n, app=None if a is None else SimpleNamespace(id=a, name=a)
            )
            for n, a in apps.items()
        }
        self.updated: list[list[int]] = []
        self.click = False
        self.tick: bool | None = None
        self.disabled = False
        self.button = self.tooltip = ""
        self.boxes: list[str] = []
        panel = self.panel = ConfigurePanel.__new__(ConfigurePanel)
        panel._on_update_applications = self.updated.append
        panel._get_devices_with_update = lambda ids: [n for n in ids if n in newer]
        panel._get_devices_of_same_version = lambda d: [
            n for n, a in apps.items() if d.app is not None and a == d.app.id
        ]
        panel._get_update_version = lambda d: 0x12 if d.node_id in newer else None
        panel._on_show_update_results = None
        panel._get_change_targets = None
        panel._on_change_application = None
        panel._application_ready = None
        panel._holding = False
        panel._update_all_same = None

        def button(label: str) -> bool:
            self.button = label.partition("###")[0]
            return self.click and not self.disabled

        def disabled(value: bool = True) -> None:
            self.disabled = value

        def box(label: str, value: bool) -> tuple[bool, bool]:
            self.boxes.append(label.partition("###")[0])
            return (True, self.tick) if self.tick is not None else (False, value)

        monkeypatch.setattr(configure, "checkbox", box)
        monkeypatch.setattr(
            configure,
            "imgui",
            SimpleNamespace(
                text_disabled=lambda _text: None,
                begin_disabled=disabled,
                end_disabled=lambda: None,
                button=button,
                is_item_hovered=lambda: True,
                set_tooltip=lambda text: setattr(self, "tooltip", text),
            ),
        )

    def show(
        self, shown: int, *selected: int, click: bool = False, tick: bool | None = None
    ) -> str:
        """Draw it for the device ``shown``; the label of the button, "" when it is gray."""
        self.click, self.tick, self.boxes, self.tooltip = click, tick, [], ""
        self.panel._shown_selection = set(selected or (shown,))
        self.panel._render_application_program(self.devices[shown])
        return "" if self.disabled else self.button


def _several(count: int) -> str:
    return S.BTN_UPDATE_DEVICES(count).format(count=count)


def test_the_button_counts_the_selected_devices_with_an_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    panel = _Panel(monkeypatch, newer={1, 2, 4})
    # Whichever is shown: also one without an update or without an application.
    for shown in (1, 3, 5):
        assert panel.show(shown, 1, 2, 3, 4, 5, click=True) == _several(3)
        assert panel.updated.pop() == [1, 2, 3, 4, 5]
        assert panel.boxes == []
    assert panel.show(3, 3, 4) == _several(1)
    assert panel.show(3, 3, 5, click=True) == ""
    assert panel.updated == []


def test_a_single_device_is_updated_alone_unless_all_are_chosen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    panel = _Panel(monkeypatch, newer={1, 2, 3, 4})
    assert panel.show(1, click=True) == S.BTN_UPDATE
    assert panel.updated.pop() == [1]
    assert panel.boxes == [S.UPDATE_APP_ALL_SAME(3).format(count=3)]
    assert "1.2" in panel.tooltip
    panel.show(1, tick=True)
    assert panel.show(1, click=True) == _several(3)
    assert panel.updated.pop() == [1, 2, 3]
    # Not kept for another device, nor for this one shown again.
    assert panel.show(2, click=True) == S.BTN_UPDATE
    assert panel.updated.pop() == [2]
    assert panel.show(1) == S.BTN_UPDATE
    # The only one of its version: nothing to choose.
    assert panel.show(4) == S.BTN_UPDATE
    assert panel.boxes == []


def test_a_single_device_without_an_update_or_an_application(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    panel = _Panel(monkeypatch, newer={2, 3})
    assert panel.show(1, click=True) == ""
    assert panel.boxes == [] and panel.tooltip == ""
    panel.button = ""
    panel.show(5, click=True)
    assert panel.button == ""
    assert panel.updated == []


class _House(UpdateSetup):
    """Three like devices that are linked, described and set differently."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(tmp_path, monkeypatch)
        project = self.project
        old = made_application(OLD, 1, SAME, {1: 3, 2: 3, 3: 3, 4: 3})
        for name in ("B", "C"):
            assert project.add_device("M-00FA_H-1-1_P-1", OLD_PROGRAM, name, old)
        self.ids = sorted(d.node_id for d in project.devices)
        for n, node_id in enumerate(self.ids):
            device = self.device(node_id)
            obj = device.get_visible_com_objects()[n]
            ga = project.create_group_address(f"0/1/{n + 1}", f"Light {n}")
            assert ga is not None and obj.db_id is not None
            assert project.link_com_object_to_ga(obj.db_id, ga)
            project.set_com_object_description(
                self.device(node_id), obj.id, f"Hall {n}"
            )
            project.set_flag(self.device(node_id), obj.id, "read", not obj.flags.read)
            project.edit_params(
                self.device(node_id), [(f"{OLD}_P-{n + 1}_R-{n + 1}", "2")], mode="raw"
            )

    def device(self, node_id: int) -> Any:
        device = self.project.find_device_by_node_id(node_id)
        assert device is not None
        return device

    def state(self) -> list[Any]:
        """All the project stores of the devices, but for the ids of its rows."""
        assert self.project._pid is not None
        columns = (
            "ref_id",
            "instance_ref_id",
            "description_override",
            "priority",
            "datapoint_type_override",
            "read_flag",
            "write_flag",
            "transmit_flag",
            "read_flag_override",
            "write_flag_override",
            "transmit_flag_override",
        )
        return [
            (
                row.id,
                row.name,
                row.hardware2program_ref_id,
                sorted((p.ref_id, p.value) for p in row.parameters),
                sorted(
                    (
                        [str(getattr(o, c)) for c in columns],
                        [link.group_address_id for link in o.links],
                    )
                    for o in row.com_objects
                ),
            )
            for row in self.project._svc.devices(self.project._pid)
        ]


@pytest.fixture
def house(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_House]:
    made = _House(tmp_path, monkeypatch)
    yield made
    made.project.close()


@pytest.mark.parametrize("objects", [SAME, CHANGED])
def test_links_descriptions_and_flags_stay_as_with_an_update_of_each(
    house: _House, objects: dict[int, str]
) -> None:
    house.new_version(objects)
    before = house.state()
    single = [house.project.update_application(house.device(n)) for n in house.ids]
    expected = house.state()
    for _ in house.ids:
        assert house.project.undo()
    assert house.state() == before

    made = house.project.update_applications(house.ids)
    assert house.state() == expected
    assert [d.result for d in made.updated] == single
    lost = [bool(d.result and d.result.lost) for d in made.updated]
    assert lost == ([False] * 3 if objects is SAME else [False, True, True])
    assert house.project.undo()
    assert house.state() == before


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[DialogFrames]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield DialogFrames(monkeypatch)
    imgui.destroy_context(context)


def _count(text: Callable[[int], str], count: int) -> str:
    return text(count).format(count=count)


def test_a_toast_tells_what_was_done_when_nothing_was_lost(
    house: _House, window: DialogFrames
) -> None:
    told: list[str] = []
    house.ctx.api.notify = told.append
    plugin = _build_project_plugin(house.ctx.api)
    house.new_version(SAME)
    assert house.project.update_application(house.device(house.ids[0]))
    plugin._update_applications(house.ids)
    assert told == [
        f"{_count(S.UPDATE_APP_DONE, 2)}\n{_count(S.UPDATE_APP_WITHOUT, 1)}"
    ]
    assert not any(window.frame(plugin._update_loss_dialog) for _ in range(3))


def test_one_window_tells_the_losses_by_device_and_who_was_not_updated(
    house: _House, window: DialogFrames
) -> None:
    told: list[str] = []
    house.ctx.api.notify = house.ctx.api.warn = told.append
    plugin = _build_project_plugin(house.ctx.api)
    house.new_version(CHANGED)
    first, second, third = house.ids
    house.project.set_programming_guard(
        lambda node: "It is being programmed" if node in (None, second) else None
    )
    names = {n: _label(house, n) for n in house.ids}
    plugin._update_applications(house.ids)
    for _ in range(4):
        shown = window.frame(plugin._update_loss_dialog)
    assert shown[:4] == [
        _count(S.UPDATE_APP_DONE, 2),
        _count(S.UPDATE_APP_NOT_UPDATED, 1),
        f"{names[second]}: It is being programmed",
        S.UPDATE_APP_LOST,
    ]
    # Only the third lost something, under its name.
    assert shown[4] == names[third]
    assert any("0/1/3 Light 2" in line for line in shown[5:])
    assert names[first] not in shown
    assert told == []


def _label(house: _House, node_id: int) -> str:
    from xknxeditor.app.device import device_label

    return device_label(house.device(node_id))


def test_a_single_device_that_cannot_be_updated_is_told_with_the_reason(
    house: _House, window: DialogFrames
) -> None:
    told: list[str] = []
    house.ctx.api.warn = told.append
    plugin = _build_project_plugin(house.ctx.api)
    node_id = house.ids[0]
    house.project.set_programming_guard(lambda _node: "It is being programmed")
    plugin._update_applications([node_id])
    assert told == [f"{_label(house, node_id)}: It is being programmed"]
    assert not any(window.frame(plugin._update_loss_dialog) for _ in range(3))


def test_a_project_that_cannot_be_saved_is_told(
    house: _House, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = ProjectWriteError(cast(Any, None), "disk full")
    told: list[ProjectWriteError] = []
    house.ctx.api.not_saved = told.append
    plugin = _build_project_plugin(house.ctx.api)

    def fail(*_args: Any) -> None:
        raise error

    monkeypatch.setattr(house.project, "update_applications", fail)
    plugin._update_applications(house.ids)
    assert told == [error]


class _App(BackgroundMixin):
    """The part of the app that runs work behind the progress dialog."""

    def __init__(self) -> None:
        self._bg_thread = None
        self._import_thread = None
        self._log = cast(
            Any,
            SimpleNamespace(debug=lambda *_a, **_k: None, error=lambda *_a, **_k: None),
        )


def test_cancel_in_the_progress_dialog_takes_all_back(
    house: _House, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []
    app = _App()
    api = house.ctx.api
    api.notify, api.run_counted = told.append, app._run_counted
    plugin = _build_project_plugin(api)
    monkeypatch.setattr(plugin, "_on_main", lambda fn: fn())
    house.new_version(SAME)
    before = house.state()
    started, go_on = threading.Event(), threading.Event()
    update = house.project._update_application

    def slow(device: Any) -> Any:
        result = update(device)
        started.set()
        assert go_on.wait(30)
        return result

    monkeypatch.setattr(house.project, "_update_application", slow)
    plugin._update_applications(house.ids)
    assert started.wait(30)
    # Shows how far it is.
    assert app._progress_fraction == 0.0
    assert APP_S.PROGRESS_DEVICES.format(done=0, total=3) in app._progress_stage
    assert app._progress_cancel is not None
    app._progress_cancel()
    assert app._progress_stage == APP_S.PROGRESS_CANCELLING
    go_on.set()
    thread = app._bg_thread
    assert thread is not None
    thread.join(30)
    assert not thread.is_alive()
    assert told == [S.UPDATE_APP_CANCELED]
    assert house.state() == before
    assert NEW_PROGRAM not in {program for _, _, program, *_ in before}


def test_the_window_stays_usable_with_100_devices(window: DialogFrames) -> None:
    loss = ApplicationUpdateLoss(
        parameters=tuple(LostParameter(f"Page > Setting {n}", "On") for n in range(20))
    )
    result = UpdateApplicationResult(new_version=2, kept=100, dropped=20, lost=loss)
    devices = [DeviceUpdate(n, f"1.1.{n} Button", result) for n in range(1, 101)]
    failed = DeviceUpdate(
        101, "1.1.101 Button", why=NotUpdated.PROGRAMMING, reason="Busy"
    )
    dialog = UpdateLossDialog()
    dialog.open(ApplicationUpdates((*devices, failed)))
    heights: list[float] = []
    scrolled: list[float] = []
    for _ in range(10):
        shown = window.frame(dialog)
        found = imgui.internal.find_window_by_name(
            f"{S.UPDATE_APPLICATION_VERSION}###update_loss"
        )
        heights.append(found.size.y)
        scrolled.append(found.scroll_max.y)
    assert shown.count("1.1.100 Button") == 1
    # The list scrolls in the window; the button below it is always in view.
    assert heights[-1] < 700
    assert scrolled[-1] == 0
