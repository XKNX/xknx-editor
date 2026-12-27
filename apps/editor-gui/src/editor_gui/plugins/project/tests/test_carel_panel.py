"""The Carel tab drawn headless: every tab and every kind of datapoint, the import through the
file dialog with its crosstable choice, and a question answered by the user."""

from __future__ import annotations

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests.smarttouch_panel_support import imgui_context
from editor_gui.plugins.project.ui import carel as ui
from editor_gui.plugins.project.ui.carel import (
    CarelPanel,
    clamped,
)
from packages.vendor.tests.carel_fixtures import synthetic
from packages.vendor.tests.carel_support import PLANT_2CF, PLANT_2CT
from xknxeditor.app.plugins.project.service_mixins.carel import knx_type_token
from xknxeditor.app.plugins.project.tests.carel_support import (
    com_object,
    device,
    imported,
)
from xknxeditor.app.plugins.project.tests.smarttouch_support import project_with
from xknxeditor.vendor.carel import gateway, rules

# pyright: reportPrivateUsage=false


@pytest.fixture
def carel(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic())
    yield proj, node_id
    proj.close()


def draw(body, frames: int = 2) -> None:
    size = imgui.get_io().display_size
    for _ in range(frames):
        imgui.new_frame()
        imgui.set_next_window_size(size)
        imgui.begin("Configuration")
        body()
        imgui.end()
        imgui.end_frame()


def test_typed_numbers_are_kept_within_their_limits():
    assert [clamped(t, 1, 247) for t in ("12", " 300 ", "-4", "x", "")] == [
        12,
        247,
        1,
        None,
        None,
    ]


def test_the_type_list_shows_the_group_objects_type():
    assert knx_type_token(9, "DPST-9-1") == "DPST-9-1"
    assert knx_type_token(9, "DPST-7-1") == "DPT-9"
    assert knx_type_token(9, None) == "DPT-9"
    assert knx_type_token(rules.PERCENT, None) == "DPST-5-1"
    assert knx_type_token(rules.ANGLE, "DPT-5") == "DPST-5-3"
    assert knx_type_token(rules.PERCENT, "DPT-201") == "DPST-5-1"
    assert knx_type_token(5, "DPT-5") == "DPT-5"


def test_a_string_table_is_shown_by_its_name():
    def table(name: str) -> gateway.StringTable:
        return gateway.StringTable(2, name, (), ())

    assert ui._table_name(table("Modes")) == "Modes"
    assert ui._table_name(table("  ")) == "Table 3"


def test_every_tab_and_kind_of_datapoint_draws(carel):
    proj, node_id = carel
    imported(proj, node_id)
    proj.carel_add(node_id, 0)  # holding register
    proj.carel_add(node_id, 1)  # discrete input, DPT 1
    proj.carel_add(node_id, 2)  # input register
    proj.carel_set_knx_type(node_id, 1, "DPT-9")
    proj.carel_set(node_id, 1, "send_condition", "2")
    proj.carel_set(node_id, 1, "cyclic", "1")
    proj.carel_set_knx_type(node_id, 3, "DPT-16")
    proj.carel_set_table(node_id, 0, name="Modes", count=2)
    panel = CarelPanel()
    names = {"DPT-9": "2-byte float value", "DPST-9-1": "temperature (°C)"}
    with imgui_context():
        draw(lambda: panel.render(device(proj, node_id), proj, names))
        state = panel._states[node_id]
        current = proj.carel(node_id)
        for number in (1, 2, 3):
            state.selected = number
            draw(
                lambda: panel._datapoints(
                    state, device(proj, node_id), proj, current, names
                )
            )
        draw(lambda: panel._datapoints(state, device(proj, node_id), proj, current, {}))
        draw(lambda: panel._tables(state, device(proj, node_id), proj, current))
        state.open_add = True
        draw(lambda: panel.render(device(proj, node_id), proj, names))
    assert state.error == ""


def test_import_through_the_file_dialog_with_a_crosstable(carel, tmp_path, monkeypatch):
    proj, node_id = carel
    (tmp_path / "plant.2cf").write_bytes(PLANT_2CF)
    (tmp_path / "plant.2ct").write_bytes(PLANT_2CT)

    class Chosen:
        def ready(self) -> bool:
            return True

        def result(self) -> list[str]:
            return [str(tmp_path / "plant.2cf")]

    panel = CarelPanel()
    panel._open = Chosen()  # pyright: ignore[reportAttributeAccessIssue]
    panel._file_target = (proj.generation, node_id)
    answer: list[int | None] = [None]
    monkeypatch.setattr(ui, "dialog_buttons", lambda *_a, **_k: answer[0])
    with imgui_context():
        draw(lambda: panel.render(device(proj, node_id), proj, {}))
        state = panel._states[node_id]
        assert state.files is not None
        assert proj.carel(node_id).catalogue.variables is None
        state.crosstable = 2
        answer[0] = 0
        draw(lambda: panel.render(device(proj, node_id), proj, {}))
    current = proj.carel(node_id)
    assert current.general.crosstable == 2
    assert [v.index for v in current.catalogue.variables or ()] == [1, 5, 218]
    assert state.notice == "3 variables imported"


def test_a_question_runs_the_change_when_the_user_agrees(carel, monkeypatch):
    proj, node_id = carel
    imported(proj, node_id)
    proj.carel_add(node_id, 0)
    ga = proj.create_group_address_value(2051)
    proj.link_com_object_to_ga(com_object(proj, node_id, 1).db_id, ga)
    panel = CarelPanel()
    with imgui_context():
        draw(lambda: panel.render(device(proj, node_id), proj, {}), frames=1)
        state = panel._states[node_id]
        panel._run(
            state, lambda confirmed: proj.carel_delete(node_id, 1, confirmed=confirmed)
        )
        assert state.question is not None and state.open_question
        assert proj.carel(node_id).datapoints
        monkeypatch.setattr(ui, "dialog_buttons", lambda *_a, **_k: 0)
        draw(lambda: panel.render(device(proj, node_id), proj, {}), frames=2)
    assert state.question is None
    assert proj.carel(node_id).datapoints == []


def test_a_question_is_dropped_when_the_project_changes_meanwhile(carel, monkeypatch):
    proj, node_id = carel
    imported(proj, node_id)
    for variable in (0, 2):
        proj.carel_add(node_id, variable)
    ga = proj.create_group_address_value(2051)
    proj.link_com_object_to_ga(com_object(proj, node_id, 1).db_id, ga)
    panel = CarelPanel()
    with imgui_context():
        draw(lambda: panel.render(device(proj, node_id), proj, {}), frames=1)
        state = panel._states[node_id]
        panel._run(
            state, lambda confirmed: proj.carel_delete(node_id, 1, confirmed=confirmed)
        )
        draw(lambda: panel.render(device(proj, node_id), proj, {}), frames=1)
        assert state.question is not None
        # Another client changes the gateway while the question is open.
        proj.carel_set(node_id, 2, "name", "Runtime")
        monkeypatch.setattr(ui, "dialog_buttons", lambda *_a, **_k: 0)
        draw(lambda: panel.render(device(proj, node_id), proj, {}), frames=2)
    assert state.question is None
    assert [p.name for p in proj.carel(node_id).datapoints] == ["Temp", "Runtime"]


def test_a_refusal_is_shown(carel):
    proj, node_id = carel
    panel = CarelPanel()
    with imgui_context():
        draw(lambda: panel.render(device(proj, node_id), proj, {}), frames=1)
        state = panel._states[node_id]
        panel._run(state, lambda _c: proj.carel_set_general(node_id, "GEN_uartBaud", 5))
        draw(lambda: panel.render(device(proj, node_id), proj, {}), frames=1)
    assert "baud rate" in state.error


def test_unreadable_file(carel, tmp_path):
    proj, node_id = carel
    path = tmp_path / "broken.2cf"
    path.write_bytes(b"<nope/>")

    class Chosen:
        def ready(self) -> bool:
            return True

        def result(self) -> list[str]:
            return [str(path)]

    panel = CarelPanel()
    panel._open = Chosen()  # pyright: ignore[reportAttributeAccessIssue]
    panel._file_target = (proj.generation, node_id)
    with imgui_context():
        draw(lambda: panel.render(device(proj, node_id), proj, {}), frames=1)
    assert panel._states[node_id].error.startswith("The variable file cannot be read")
