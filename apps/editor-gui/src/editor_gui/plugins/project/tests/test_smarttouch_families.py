"""The touch panel families besides the SmartTouch 7 through the project service and the Plugin
Config tab, with their real applications (optional local files): the mounting position of a
RoomTouch, the functions named only in the navigation data and the grids of their pages."""

from __future__ import annotations

from functools import cache

import pytest

from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.smarttouch import is_smarttouch
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.test_smarttouch import (
    blob,
    current,
    expected_blob,
    latest_label,
    project_with,
    touch,
)
from editor_gui.plugins.project.tests.test_smarttouch_panel import (
    Clicks,
    draw,
    imgui_context,
)
from editor_gui.plugins.project.ui.smarttouch import SmartTouchPanel
from packages.vendor.tests.smarttouch_fixtures import fixture_path
from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.vendor.smarttouch.blob import read_project_data

ROOMTOUCH = "M-0007_A-4110-11-BE56-O0225"
ST10 = "M-0007_A-6136-70-758A"
FTS = "M-0007_A-4352-10-3524"
PEI = "M-0007_A-8236-21-E065-O0225"


@cache
def _application(name: str) -> Application | None:
    path = fixture_path(f"apps/{name}.xml")
    if not path.is_file():
        return None
    return parse_application_xml(path.read_bytes(), name[:6])[0]


@pytest.fixture
def panel(request, tmp_path, monkeypatch):
    application = _application(request.param)
    if application is None:
        pytest.skip(f"Local application unavailable: {request.param}")
    proj, node_id = project_with(tmp_path, monkeypatch, application)
    yield proj, node_id
    proj.close()


@pytest.mark.parametrize("panel", [PEI], indirect=True)
def test_a_program_without_pages_is_no_panel(panel) -> None:
    proj, node_id = panel
    assert not is_smarttouch(current(proj, node_id))


@pytest.mark.parametrize("panel", [ROOMTOUCH], indirect=True)
def test_roomtouch_mounting_position(panel) -> None:
    proj, node_id = panel
    read = proj.smarttouch(node_id)
    assert read["can_rotate"] and not read["has_main_homepage"]
    assert not read["has_rooms"] and read["main_homepage_rule"] == "deletable"
    cursor = proj.cursor
    proj.smarttouch_set_mounting(node_id, True)
    read = proj.smarttouch(node_id)
    assert read["family"] == "roomtouch_vertical" and read["vertical"]
    assert read["has_main_homepage"] and proj.cursor == cursor + 1
    assert latest_label(proj).endswith(M.SMARTTOUCH_CHANGE_MOUNTING)
    proj.smarttouch_add_page(node_id)
    proj.smarttouch_add_control(node_id, 1100, 1, 5)
    (_, page) = proj.smarttouch(node_id)["homepages"]
    assert (page["columns"], page["rows"]) == (1, 10)
    assert blob(proj, node_id) == expected_blob(
        proj, node_id, read_project_data(blob(proj, node_id) or b"")
    )
    ref = touch(proj, node_id).orientation_ref
    assert ref is not None
    with pytest.raises(ValueError, match="kept by the configuration"):
        proj.smarttouch_set_parameter(node_id, ref, "0")
    proj.smarttouch_clear_all(node_id)
    assert proj.smarttouch(node_id)["vertical"]
    proj.smarttouch_add_page(node_id)
    cursor = proj.cursor
    proj.smarttouch_set_mounting(node_id, False)
    read = proj.smarttouch(node_id)
    assert not read["vertical"] and proj.cursor == cursor + 1
    assert [p["id"] for p in read["homepages"]] == [1000]
    assert read["control_count"] == 0
    proj.undo()
    assert [p["id"] for p in proj.smarttouch(node_id)["homepages"]] == [1000, 1100]
    assert proj.smarttouch(node_id)["vertical"]


@pytest.mark.parametrize("panel", [ST10], indirect=True)
def test_smarttouch_10_rtc_is_renamed_in_the_navigation_data(panel) -> None:
    proj, node_id = panel
    proj.smarttouch_add_main_homepage(node_id)
    assert not proj.smarttouch(node_id)["can_rotate"]
    with pytest.raises(ValueError):
        proj.smarttouch_set_mounting(node_id, True)
    rtc = proj.smarttouch_add_function(node_id, "rtc_internals")
    program = proj.smarttouch_add_function(node_id, "time_programs")
    read = proj.smarttouch(node_id)
    assert [(f["id"], f["name"]) for f in read["rtc_internals"]] == [(rtc, "RTC 1")]
    assert [f["name"] for f in read["time_programs"]] == ["Time program 1"]
    assert program == 4300
    cursor = proj.cursor
    proj.smarttouch_rename(node_id, rtc, "Living")
    assert proj.cursor == cursor + 1
    assert [f["name"] for f in proj.smarttouch(node_id)["rtc_internals"]] == ["Living"]
    stored = read_project_data(blob(proj, node_id) or b"")
    assert [(s.id, s.name) for s in stored.rtc_internals or ()] == [(rtc, "Living")]
    # A parameter edit writes the navigation data again: the name stays.
    proj.smarttouch_rename(node_id, program, "Night")
    assert [f["name"] for f in proj.smarttouch(node_id)["rtc_internals"]] == ["Living"]
    proj.undo()
    proj.undo()
    assert [f["name"] for f in proj.smarttouch(node_id)["rtc_internals"]] == ["RTC 1"]
    # The first RTC, which the others need, is not copied.
    with pytest.raises(ValueError, match="cannot be copied"):
        proj.smarttouch_paste(node_id, rtc, 5020)


@pytest.mark.parametrize("panel", [ST10, FTS, ROOMTOUCH], indirect=True)
def test_panel_draws_the_grid_of_its_pages(panel, monkeypatch) -> None:
    proj, node_id = panel
    read = proj.smarttouch(node_id)
    if read["can_rotate"]:
        proj.smarttouch_set_mounting(node_id, False)
    else:
        proj.smarttouch_add_main_homepage(node_id)
    page = proj.smarttouch(node_id)["homepages"][0]
    clicks = Clicks(monkeypatch)
    surface = SmartTouchPanel()
    with imgui_context():
        draw(surface, proj, node_id, frames=2)
    cells = {label for label in clicks.drawn if label.startswith("##cell")}
    assert len(cells) == page["columns"] * page["rows"]
    tree = set(clicks.drawn)
    assert (f"{S.SMARTTOUCH_BTN_ADD_ROOM}##add" in tree) == read["has_rooms"]
    assert (S.SMARTTOUCH_BTN_MOUNTING in tree) == read["can_rotate"]
