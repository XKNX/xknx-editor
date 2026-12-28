"""What the MDT layout window stores, and what its preview shows."""

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.mdt_layout_window_support import (
    add_display,
    expected,
    page,
    previewed,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.mdt_service_support import add_device
from xknxeditor.app.plugins.project.tests.mdt_service_support import project as project

from .mdt_window import Window
from .mdt_window import window as window


@pytest.fixture
def node(project: ProjectService) -> int:
    return add_display(project)


def test_a_layout_is_stored_as_chosen_and_previewed(
    project: ProjectService, node: int, window: Window
) -> None:
    before = page(project, node)
    cursor = project.cursor
    window.frame()
    assert previewed(window) == []
    window.click(S.BTN_ADD)
    window.enter = {
        S.PLUGIN_PARAMS_NAME: "Hall",
        S.PREFLIGHT_COL_SIZE: 1,
        S.MDT_LAYOUT_FIELDS["transparency"]: 2,
        S.MDT_LAYOUT_FIELDS.get("x", "X"): 10,
        S.MDT_LAYOUT_FIELDS.get("y", "Y"): 30,
        S.MDT_LAYOUT_FIELDS["color"]: 2,
        M.PANEL_FUNCTION: 1,
    }
    window.frame()
    assert window.enter == {}
    window.click(S.BTN_ADD)
    window.enter = {S.MDT_LAYOUT_FIELDS.get("y", "Y"): 700}
    window.frame()
    assert project.cursor == cursor
    window.click(S.BTN_SAVE)
    first = dict(x=10, y=30, kind=1, function=1, transparency=29, color=2)
    second = dict(x=19, y=700, kind=2, function=0, transparency=255, color=0)
    assert page(project, node)["name"] == "Hall"
    assert page(project, node)["tiles"] == (first, second)
    assert project.cursor == cursor + 1
    assert previewed(window) == expected([first, second])

    # A click in the preview chooses the tile below it, and Remove removes that one.
    assert window.values[S.MDT_LAYOUT_FIELDS["tile"]] == 2
    window.click("##layout", x=100 / 720, y=100 / 1440)
    assert window.values[S.MDT_LAYOUT_FIELDS["tile"]] == 1
    window.click(S.PLUGIN_PARAMS_REMOVE)
    window.click(S.BTN_SAVE)
    assert page(project, node)["tiles"] == (second,)
    assert previewed(window) == expected([second])

    for _ in range(2):
        assert project.undo()
    window.frame()
    assert page(project, node) == before
    assert previewed(window) == []


def test_a_layout_that_was_refused_stays_to_be_saved_later(
    project: ProjectService, node: int, window: Window
) -> None:
    refused: list[str] = []
    window.click(S.BTN_ADD)
    project.set_programming_guard(lambda _node: "Being programmed", refused.append)
    window.click(S.BTN_SAVE)
    assert refused == ["Being programmed"]
    assert page(project, node)["tiles"] == ()
    assert len(previewed(window)) == 1
    project.set_programming_guard(lambda _node: None, refused.append)
    window.click(S.BTN_SAVE)
    assert len(page(project, node)["tiles"]) == 1


def test_a_tile_outside_the_display_is_not_stored(
    project: ProjectService, node: int, window: Window
) -> None:
    cursor = project.cursor
    window.click(S.BTN_ADD)
    window.enter = {S.MDT_LAYOUT_FIELDS.get("y", "Y"): 1400}
    window.frame()
    assert "Tile coordinates are outside the display" in window.click(S.BTN_SAVE)
    assert project.cursor == cursor
    assert page(project, node)["tiles"] == ()


def test_a_page_takes_twelve_tiles(
    project: ProjectService, node: int, window: Window
) -> None:
    for _ in range(13):
        window.click(S.BTN_ADD)
    assert len(previewed(window)) == 12


def test_a_device_without_pages_says_so(
    project: ProjectService, window: Window
) -> None:
    add_device(project, "M-0083_A-018C-10-0000")
    assert window.frame() == [S.MDT_NO_PAGES]


@pytest.mark.parametrize(
    ("field", "typed", "shown"),
    [("tile", 99, 2), ("tile", -50, 1), ("page", 99, 2), ("page", -50, 1)],
)
def test_a_tile_or_page_that_does_not_exist_can_not_be_typed(
    project: ProjectService, window: Window, field: str, typed: int, shown: int
) -> None:
    add_display(project, pages=2)
    window.frame()
    for _ in range(2):
        window.click(S.BTN_ADD)
        window.frame()
    window.enter = {S.MDT_LAYOUT_FIELDS[field]: typed}
    window.frame()
    assert window.values[S.MDT_LAYOUT_FIELDS[field]] == shown
    window.frame()
    assert window.values[S.MDT_LAYOUT_FIELDS[field]] == shown


def test_out_of_bounds_stored_status_tile_can_be_opened_and_removed(
    project: ProjectService, window: Window
) -> None:
    from xknxeditor.vendor.mdt.layout import parameter_map, status_map

    page_fields = {
        f"P-{param}_R-{max(1, ref)}": "Home" if field == "PageName" else "0"
        for (param, ref), (field, _, _ori) in parameter_map().items()
    }
    top_params = {
        "P-646_R-1": "0",
        "P-28_R-128": "0",
        "P-569_R-352": "1",
        "P-336_R-353": "0",
        "P-570_R-408": "0",
        **{f"P-{param}_R-{ref}": "0" for param, ref in status_map()},
    }
    node = add_device(
        project,
        "M-0083_A-018C-23-81D7",
        {1: {"P-7_R-1": "Status 1"}, 2: {"P-1_R-1": "Light"}, 3: page_fields},
        top_params=top_params,
    )
    project.set_mdt_layout(
        node, 0, "", "V", [{"x": 19, "y": 1200, "kind": 6, "function": 1}]
    )
    device = project.find_device_by_node_id(node)
    assert device is not None and device.dynamic_ui is not None
    ori_ref = next(
        r for r in device.dynamic_ui.parameter_ref_ids() if r.endswith("_P-28_R-128")
    )
    project.edit_params(device, [(ori_ref, "1")])

    # The GUI opens the broken status page, reports the error, and lets the user remove & save.
    texts = window.frame()
    assert "Tile coordinates are outside the display" in texts
    window.click(S.PLUGIN_PARAMS_REMOVE)
    texts = window.click(S.BTN_SAVE)
    assert "Tile coordinates are outside the display" not in texts
    assert project.mdt_layout(node)["pages"][0]["tiles"] == ()


def test_invalid_stored_size_and_transparency_can_be_corrected_to_first_option(
    project: ProjectService, node: int, window: Window
) -> None:
    project.set_mdt_layout(
        node, 1, "Room", "V", [{"x": 19, "y": 29, "kind": 2, "function": 1}]
    )
    device = project.find_device_by_node_id(node)
    assert device is not None and device.dynamic_ui is not None
    refs = device.dynamic_ui.parameter_ref_ids()
    size_ref = next(r for r in refs if r.endswith("_P-25_R-668"))
    opacity_ref = next(r for r in refs if r.endswith("_P-49_R-644"))
    project.edit_params(device, [(size_ref, "99"), (opacity_ref, "77")])

    window.frame()
    assert window.values[S.PREFLIGHT_COL_SIZE] == -1
    assert window.values[S.MDT_LAYOUT_FIELDS["transparency"]] == -1
    window.enter = {
        S.PREFLIGHT_COL_SIZE: 0,
        S.MDT_LAYOUT_FIELDS["transparency"]: 0,
    }
    window.frame()
    window.click(S.BTN_SAVE)
    saved = page(project, node)["tiles"][0]
    assert saved["kind"] == 0 and saved["transparency"] == 255
