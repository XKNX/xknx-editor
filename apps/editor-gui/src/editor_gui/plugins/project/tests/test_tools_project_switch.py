"""The Tools panel starts afresh when another project is opened or the project is closed (#443):
node ids are only unique within a project, so a choice, a typed value, a result or a cached
product of the last project would point at another device of the new one. A move also clears its
selection, so a second click does not move the devices again."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.device import Device
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools
from editor_gui.plugins.project.ui.device_compare import DeviceComparePanel
from editor_gui.plugins.project.ui.project_diff import DiffJob
from editor_gui.plugins.project.ui.tools import ToolsPanel
from xknxeditor.proj.core.addressing import GroupAddressStyle


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _Project:
    """The open project as the panel sees it: its generation, devices and their products."""

    def __init__(self) -> None:
        self.generation = 0
        self.open = True
        self.devices = [Device(1, "", None, "1.1.1"), Device(2, "", None, "1.1.2")]
        self.products = {1: "Binary Input", 2: "Glass Push Button"}
        self.shifted: list[tuple[list[int], int]] = []
        self.shift_result: tuple[int, list[str]] = (1, [])
        self.diffs: list[DiffJob] = []

    def switch(self, products: dict[int, str]) -> None:
        """Open another project whose devices have the same node ids."""
        self.generation += 1
        self.products = products

    def info(self, node_id: int) -> Any:
        return SimpleNamespace(
            product_name=self.products[node_id], order_number="", manufacturer_name=""
        )

    def shift(self, node_ids: list[int], offset: int) -> tuple[int, list[str]]:
        self.shifted.append((node_ids, offset))
        return self.shift_result

    def diff(self, _path: str, _password: str | None) -> DiffJob:
        self.diffs.append(DiffJob())
        return self.diffs[-1]


def _panel(project: _Project, compare: DeviceComparePanel | None = None) -> ToolsPanel:
    def unused(*_args: Any) -> Any:
        raise AssertionError("not called")

    return ToolsPanel(
        get_devices=lambda: project.devices,
        get_device_info=project.info,
        is_open=lambda: project.open,
        on_extended_copy=unused,
        on_shift_addresses=project.shift,
        on_navigate=unused,
        on_replace_device=unused,
        get_space_path=lambda _n: "",
        get_device_gas=lambda _d: [],
        get_group_addresses=list,
        get_group_address_style=lambda: GroupAddressStyle.THREE_LEVEL,
        on_shift_group_addresses=project.shift,
        on_diff_projects=project.diff,
        compare=compare,
        get_project_generation=lambda: project.generation,
    )


def _frame(panel: ToolsPanel, draw: Any = None) -> None:
    imgui.new_frame()
    imgui.begin("Tools")
    if draw is None:
        panel.render()
    else:
        draw()
    imgui.end()
    imgui.end_frame()


@pytest.mark.usefixtures("context")
def test_another_project_shows_its_own_products() -> None:
    project = _Project()
    panel = _panel(project)
    _frame(panel)
    assert panel._describe(1) == "Binary Input"  # pyright: ignore[reportPrivateUsage]
    project.switch({1: "Switch Actuator", 2: "Shutter Actuator"})
    _frame(panel)
    assert panel._describe(1) == "Switch Actuator"  # pyright: ignore[reportPrivateUsage]
    assert panel._describe(2) == "Shutter Actuator"  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("close", [False, True])
def test_another_project_or_closing_forgets_the_choices_and_results(
    close: bool,
) -> None:
    project = _Project()
    compare = DeviceComparePanel(
        get_devices=lambda: project.devices,
        get_links=lambda _d: [],  # type: ignore[arg-type]
        get_address=lambda _g: "",  # type: ignore[arg-type]
        get_revision=lambda: 0,
    )
    panel = _panel(project, compare)
    _frame(panel)
    panel._selected_nodes = {1}  # pyright: ignore[reportPrivateUsage]
    panel._selected_gas = {5}  # pyright: ignore[reportPrivateUsage]
    panel._shift_offset = 10  # pyright: ignore[reportPrivateUsage]
    panel._copy_filter = "EG"  # pyright: ignore[reportPrivateUsage]
    panel._copy_tab.selected = {1}  # pyright: ignore[reportPrivateUsage]
    panel._repl_target_node = 2  # pyright: ignore[reportPrivateUsage]
    panel._status = "1 copy created"  # pyright: ignore[reportPrivateUsage]
    panel.open_compare(2)
    job = DiffJob()
    panel._diff_job = job  # pyright: ignore[reportPrivateUsage]

    project.switch({1: "Switch Actuator", 2: "Shutter Actuator"})
    project.open = not close
    _frame(panel)

    assert panel._selected_nodes == set()  # pyright: ignore[reportPrivateUsage]
    assert panel._selected_gas == set()  # pyright: ignore[reportPrivateUsage]
    assert panel._shift_offset == 1  # pyright: ignore[reportPrivateUsage]
    assert panel._copy_filter == ""  # pyright: ignore[reportPrivateUsage]
    assert panel._copy_tab.selected == set()  # pyright: ignore[reportPrivateUsage]
    assert panel._repl_target_node is None  # pyright: ignore[reportPrivateUsage]
    assert panel._status == ""  # pyright: ignore[reportPrivateUsage]
    assert compare._a_id is None  # pyright: ignore[reportPrivateUsage]
    # The comparison ran against the project that was open: it is stopped and dropped.
    assert job.cancel_requested
    assert panel._diff_job is None  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures("context")
def test_the_same_project_keeps_its_choices() -> None:
    project = _Project()
    panel = _panel(project)
    _frame(panel)
    panel._selected_nodes = {1}  # pyright: ignore[reportPrivateUsage]
    panel._shift_offset = 10  # pyright: ignore[reportPrivateUsage]
    _frame(panel)
    assert panel._selected_nodes == {1}  # pyright: ignore[reportPrivateUsage]
    assert panel._shift_offset == 10  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures("context")
def test_a_comparison_asked_for_in_the_new_project_runs() -> None:
    project = _Project()
    panel = _panel(project)
    _frame(panel)
    # A backup of the new project is compared before the Tools panel was drawn again.
    project.switch({1: "Switch Actuator", 2: "Shutter Actuator"})
    panel.open_diff("backup.zip", "Backup")
    _frame(panel)
    assert len(project.diffs) == 1
    assert panel._diff_job is project.diffs[0]  # pyright: ignore[reportPrivateUsage]
    assert not project.diffs[0].cancel_requested


def _press(monkeypatch: pytest.MonkeyPatch, label: str) -> None:
    real = tools.imgui.button
    monkeypatch.setattr(
        tools.imgui,
        "button",
        lambda text, *args: text == label or real(text, *args),
    )


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(("moved", "kept"), [(1, set[int]()), (0, {1})])
def test_a_move_clears_the_devices_it_moved(
    monkeypatch: pytest.MonkeyPatch, moved: int, kept: set[int]
) -> None:
    project = _Project()
    project.shift_result = (moved, [] if moved else ["1.1.11 is in use"])
    panel = _panel(project)
    panel._selected_nodes = {1}  # pyright: ignore[reportPrivateUsage]
    panel._shift_offset = 10  # pyright: ignore[reportPrivateUsage]
    _press(monkeypatch, S.TOOLS_SHIFT_RUN)
    _frame(panel, panel._render_shift_ia_tab)  # pyright: ignore[reportPrivateUsage]
    assert project.shifted == [([1], 10)]
    # Nothing moved (an error): the choice stays, to be corrected.
    assert panel._selected_nodes == kept  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(("moved", "kept"), [(1, set[int]()), (0, {5})])
def test_a_group_address_move_clears_the_addresses_it_moved(
    monkeypatch: pytest.MonkeyPatch, moved: int, kept: set[int]
) -> None:
    project = _Project()
    project.shift_result = (moved, [] if moved else ["0/0/11 is in use"])
    panel = _panel(project)
    panel._get_group_addresses = lambda: [  # pyright: ignore[reportPrivateUsage]
        SimpleNamespace(id=5, raw=1, address="0/0/1", name="Light")
    ]
    panel._get_group_address_style = lambda: GroupAddressStyle.THREE_LEVEL  # pyright: ignore[reportPrivateUsage]
    panel._selected_gas = {5}  # pyright: ignore[reportPrivateUsage]
    panel._shift_offset = 10  # pyright: ignore[reportPrivateUsage]
    _press(monkeypatch, S.TOOLS_SHIFT_GA_RUN)
    _frame(panel, panel._render_shift_ga_tab)  # pyright: ignore[reportPrivateUsage]
    assert project.shifted == [([5], 10)]
    assert panel._selected_gas == kept  # pyright: ignore[reportPrivateUsage]
