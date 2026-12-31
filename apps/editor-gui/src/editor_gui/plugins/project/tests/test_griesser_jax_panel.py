"""The Griesser JAX tab drawn headless: the status with the in-sync check, each channel's
stack with its settings, inputs and outputs, and the jump to a group object."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests.smarttouch_panel_support import imgui_context
from editor_gui.plugins.project.ui import griesser_jax as ui
from editor_gui.plugins.project.ui.griesser_jax import GriesserJaxPanel
from xknxeditor.app.plugins.project.griesser_jax.strings import S
from xknxeditor.app.plugins.project.service_mixins.griesser_jax import JaxSetting
from xknxeditor.app.plugins.project.tests.griesser_jax_support import (
    BLOB,
    app_values,
    config_data,
    jax_project,
    set_values,
    store_config,
)
from xknxeditor.app.plugins.project.tests.smarttouch_support import current

# pyright: reportPrivateUsage=false


@pytest.fixture
def jax_device(tmp_path, monkeypatch):
    proj, node_id = jax_project(tmp_path, monkeypatch)
    store_config(proj, node_id, config_data())
    yield proj, node_id
    proj.close()


class Drawn:
    """Opens every header and tree node, records the texts and selectables drawn and makes
    the selectables of ``click`` report a click."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.texts: list[str] = []
        self.headers: list[str] = []
        self.selectables: list[str] = []
        self.click: set[str] = set()

        def header(label: str, _flags: int = 0) -> bool:
            self.headers.append(label.split("###", 1)[0])
            return True

        def node(label: str, _flags: int = 0) -> bool:
            self.texts.append(label.split("###", 1)[0])
            return imgui.tree_node_ex(label, imgui.TreeNodeFlags_.default_open)

        def recording(real: Any) -> Any:
            def draw(text: str, *args: Any) -> None:
                self.texts.append(text)
                real(text, *args)

            return draw

        real_selectable = imgui.selectable

        def selectable(label: str, selected: bool, *args: Any) -> tuple[bool, bool]:
            self.selectables.append(label)
            real_selectable(label, selected, *args)
            return label in self.click, selected

        monkeypatch.setattr(ui, "collapsing_header", header)
        monkeypatch.setattr(ui, "tree_node", node)
        for name in ("text", "text_wrapped", "text_disabled"):
            monkeypatch.setattr(imgui, name, recording(getattr(imgui, name)))
        monkeypatch.setattr(imgui, "selectable", selectable)


def draw(panel: GriesserJaxPanel, proj, node_id, width: float = 1100) -> None:
    with imgui_context(width=width):
        imgui.new_frame()
        imgui.set_next_window_size(imgui.get_io().display_size)
        imgui.begin("Configuration")
        panel.render(current(proj, node_id), proj)
        imgui.end()
        imgui.end_frame()


def test_a_configuration_in_sync(jax_device, monkeypatch):
    proj, node_id = jax_device
    set_values(proj, node_id, app_values())
    drawn = Drawn(monkeypatch)

    draw(GriesserJaxPanel(), proj, node_id)

    assert S.MODE_APP in drawn.texts
    assert S.IN_SYNC in drawn.texts
    assert S.NOT_IN_SYNC_WARNING not in drawn.texts
    assert drawn.headers == [
        S.DEVICE,
        f"{S.CHANNEL.format(number=1)}: Kitchen 1",
        f"{S.CHANNEL.format(number=2)}: Kitchen 2",
        S.FIRMWARE_MODULES,
    ]
    operation = f"{S.function_kind('OperationFunction')}: F2"
    # Highest priority first, in both channels.
    assert drawn.texts.count(operation) == 2
    assert drawn.texts.index(S.HIGH_PRIORITY) < drawn.texts.index(operation)
    assert drawn.texts.index(operation) < drawn.texts.index(
        f"{S.function_kind('ChannelSettingsFunction')}: F3"
    )
    assert S.shared("1-2", 2) in drawn.texts
    assert S.value("operation.input", "Wire") in drawn.texts
    assert "3 min" in drawn.texts
    assert S.io_kind("KnxSensor") in drawn.texts


def test_parameters_that_no_longer_hold_it_are_warned_about(jax_device, monkeypatch):
    proj, node_id = jax_device
    set_values(proj, node_id, app_values(blob=BLOB[:-1] + b"\xff"))
    drawn = Drawn(monkeypatch)

    draw(GriesserJaxPanel(), proj, node_id, width=360)

    assert S.NOT_IN_SYNC in drawn.texts
    assert S.NOT_IN_SYNC_WARNING in drawn.texts


def test_a_click_on_a_group_object_shows_it(jax_device, monkeypatch):
    proj, node_id = jax_device
    shown: list[int] = []
    monkeypatch.setattr(proj, "request_group_object", shown.append)
    drawn = Drawn(monkeypatch)
    panel = GriesserJaxPanel()
    draw(panel, proj, node_id)
    assert "12##object_12" in drawn.selectables
    # The synthetic device has no group objects; one with the number is shown.
    assert panel._view is not None
    panel._view = dataclasses.replace(panel._view, objects={12: 99})
    drawn.click = {"12##object_12"}
    draw(panel, proj, node_id)
    # Only channel 1's operation has the group object.
    assert shown == [99]


@pytest.mark.parametrize(
    ("setting", "text"),
    [
        (JaxSetting("motor.up", 180000, unit="ms"), "3 min"),
        (JaxSetting("product.step", 400, unit="ms"), "400 ms"),
        (JaxSetting("motor.relay", 1500, unit="ms"), "1.5 s"),
        (JaxSetting("positions.correction", 100, unit="%"), "100 %"),
        (JaxSetting("device.debug_logging", False), S.NO),
        (
            JaxSetting("command.usage", "Safety Automatic"),
            f"{S.USAGES['Safety']}, {S.USAGES['Automatic']}",
        ),
        (
            JaxSetting("initial.bus_return", "Height", detail="40 %"),
            f"{S.REACTIONS['Height']} (40 %)",
        ),
        (JaxSetting("Times.Day", "Monday", known=False), "Monday"),
    ],
)
def test_values_are_shown_with_their_labels_and_units(setting, text):
    assert ui.value_text(setting) == text


def test_numbers_in_a_row_are_shown_as_ranges():
    assert ui.ranges_text([5, 1, 2, 3, 9, 10]) == "1-3, 5, 9-10"
    assert ui.ranges_text([]) == ""


def test_settings_are_grouped_under_their_headings():
    rows = ui.setting_rows(
        [
            JaxSetting("motor.model", "LimitSwitch2"),
            JaxSetting("motor.up", 1000, unit="ms"),
            JaxSetting("lock.reset", 60000, unit="ms"),
            JaxSetting("Speed", "Fast", known=False),
        ]
    )
    assert rows == (
        (S.GROUPS["motor"], "", True),
        (S.setting("motor.model"), S.MODELS["LimitSwitch2"], False),
        (S.setting("motor.up"), "1 s", False),
        (S.GROUPS["lock"], "", True),
        (S.setting("lock.reset"), "1 min", False),
        ("Speed", "Fast", False),
    )
