"""Project Diff in the window: the filter above the result, and a click on an entry that shows its
element where the editor shows it otherwise, with real clicks on the panels of a real project."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools
from xknxeditor.app.plugins.project.project_diff import DiffResult
from xknxeditor.app.plugins.project.project_file_diff import compare_project_file

from ._tree_user import TreeUser, build_project, tree_user


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


class _User:
    """A user who compares the project with its state before some edits."""

    def __init__(self, trees: TreeUser, backup: Path) -> None:
        self.trees = trees
        self.project = trees.project
        self.backup = backup
        self.tools = trees.panel("tools")
        self.tools.open_tab("diff")
        self.save()

    def save(self) -> None:
        pid = self.project._pid
        assert pid is not None
        self.project._svc.copy_to(pid, self.backup)

    def compare(self) -> DiffResult:
        outcome = compare_project_file(self.trees.plugin._api, str(self.backup))
        assert outcome.result is not None, outcome.error
        self.tools._diff_other_name = "backup"
        self.tools._show_diff_outcome("file", outcome)
        self.trees.frames(3)
        return outcome.result

    def ids(self) -> dict[str, tuple[str, int]]:
        """The kind and id of the elements of the project, by their name."""
        project = self.project
        found: dict[str, tuple[str, int]] = {
            d.name: ("device", d.node_id) for d in project.devices
        }
        for area in project.get_areas():
            found[f"area {area.area_number}"] = ("area", area.id)
            for line in project.get_lines(area.id):
                found[f"line {area.area_number}.{line.line_number}"] = ("line", line.id)
                for segment in line.segments:
                    found[segment.name] = ("segment", segment.id)

        def spaces(tree: list[Any]) -> None:
            for space in tree:
                found[space.name] = ("space", space.id)
                for function in space.functions:
                    found[function.name] = ("function", function.id)
                spaces(space.children)

        spaces(project.get_space_tree())
        for trade in project.get_trade_tree():
            found[trade.name] = ("trade", trade.id)

        def ranges(tree: list[Any]) -> None:
            for node in tree:
                found[node.address] = ("group_range", node.id)
                for ga in node.group_addresses:
                    found[ga.name] = ("group_address", ga.id)
                ranges(node.children)

        ranges(project.get_group_range_tree())
        return found

    def describe(self, name: str) -> None:
        kind, ident = self.ids()[name]
        if kind == "space":
            self.project.set_space_description(ident, "changed")
        elif kind == "device":
            self.project.set_device_description(ident, "", "changed")
        else:
            self.project.set_element_description(kind, ident, "changed")

    def click(self, key: str) -> None:
        self.trees.press(f"##show {key}")

    def selected(self) -> object:
        project = self.project
        if project.selected_space_id is not None:
            return "space", project.selected_space_id
        if project.selected_element is not None:
            return project.selected_element
        device = project.selected_device
        return None if device is None else ("device", device.node_id)


@pytest.fixture
def start(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., _User]]:
    opened: list[Any] = []

    def make(*trees: str) -> _User:
        made = tree_user(monkeypatch, files, tmp_path, *trees)
        user = made.__enter__()
        opened.append(made)
        return _User(user, tmp_path / "backup.xknx")

    yield make
    for made in opened:
        made.__exit__(None, None, None)


def _in_view(user: TreeUser, area: str, row: str) -> bool:
    (label,) = [
        drawn
        for drawn in user.drawn
        if not drawn.startswith("##show")
        and (drawn.endswith(row) or row in drawn.split("##")[0].split())
    ]
    low, high = user.drawn[label]
    window = next(w for w in imgui.get_current_context().windows if area in w.name)
    clip = window.inner_clip_rect
    return label in user.selected and clip.min.y <= low.y and high.y <= clip.max.y


_BUILDINGS = ("buildings", "take_focus_buildings", "spaces_tree")
_GROUPS = ("group addresses", "take_focus_group_addresses", "ga_tree")
_TOPOLOGY = ("topology", "take_focus_topology", "topology_tree")


@pytest.mark.parametrize(
    ("name", "key", "row", "tree", "hiding"),
    [
        ("Four", "2/1/1", "Four", _GROUPS, "One"),
        ("1/2", "1/2", "##gr3", _GROUPS, "One"),
        ("Hall", "Building > Ground > Hall", "Hall", _BUILDINGS, "Upper"),
        ("Light", "Building > Ground > Kitchen > Light", "Light", _BUILDINGS, "Upper"),
        ("Heating", "Heating", "Heating", _BUILDINGS, "Upper"),
        ("area 2", "2", "Second", _TOPOLOGY, "Garage"),
        ("line 1.2", "1.2", "Garage", _TOPOLOGY, "Second"),
        ("Annex", "1.2 (Annex)", "Annex", _TOPOLOGY, "Second"),
    ],
)
def test_a_click_shows_the_element_in_its_tree(
    start: Callable[..., _User],
    name: str,
    key: str,
    row: str,
    tree: tuple[str, str, str],
    hiding: str,
) -> None:
    panel, focus, area = tree
    user = start("tools", panel)
    if panel == "buildings":
        root = user.project.get_space_tree()[0]
        user.project.rename_space(root.id, "Building")
        user.save()
    user.describe(name)
    element = user.ids()[name]
    user.compare()
    # A filter of the tree that hides it is taken off.
    user.trees.filter(panel, hiding)
    getattr(user.project, focus)()
    user.click(key)
    assert user.selected() == element
    assert getattr(user.project, focus)()
    assert user.trees.panel(panel)._filter_text == ""
    assert _in_view(user.trees, area, row)
    assert user.trees.told == []

    # A filter that leaves it stays.
    user.trees.filter(panel, "")
    word = {"1/2": "Three", "area 2": "Second", "line 1.2": "Garage"}.get(name, name)
    user.trees.filter(panel, word)
    user.click(key)
    assert user.trees.panel(panel)._filter_text == word


def test_closed_branches_open_to_show_it(start: Callable[..., _User]) -> None:
    user = start("tools", "topology")
    user.describe("Annex")
    user.compare()
    garage, area = user.ids()["line 1.2"][1], user.ids()["area 1"][1]
    user.trees.arrow(f"##line_{garage}")
    user.trees.arrow(f"##area_{area}")
    assert not user.trees.shows("Annex")
    user.click("1.2 (Annex)")
    assert user.trees.shows("Annex")
    # From then on they can be closed.
    user.trees.arrow(f"##area_{area}")
    assert not user.trees.shows("Annex")


def test_a_main_line_shows_as_its_area(start: Callable[..., _User]) -> None:
    """The tree has no node for it, nor for the main segment of a line."""
    user = start("tools", "topology")
    ids = user.ids()
    user.project.show_in_tree("line", ids["line 2.0"][1])
    user.trees.frames(3)
    assert user.selected() == ids["area 2"]
    garage = user.project.find_line(ids["line 1.2"][1])
    assert garage is not None and garage.main_segment_id is not None
    user.project.show_in_tree("segment", garage.main_segment_id)
    user.trees.frames(3)
    assert user.selected() == ids["line 1.2"]


def test_the_ip_routing_shows_the_backbone(start: Callable[..., _User]) -> None:
    user = start("tools", "topology")
    user.project.set_ip_routing(multicast_address="239.0.0.9")
    user.compare()
    user.click("0")
    assert user.selected() == ("backbone", user.ids()["area 0"][1])


def test_a_device_opens_in_the_editor(start: Callable[..., _User]) -> None:
    user = start("tools")
    user.describe("Beta")
    user.compare()
    user.project.take_focus_editor()
    device = user.project.find_device_by_node_id(user.trees.id("Beta"))
    assert device is not None and device.individual_address is not None
    user.click(device.individual_address)
    assert user.selected() == ("device", device.node_id)
    assert user.project.take_focus_editor()


def test_one_only_in_the_other_project_cannot_be_opened(
    start: Callable[..., _User],
) -> None:
    user = start("tools")
    project = user.project
    project.remove_group_address(user.ids()["Four"][1])
    project.create_group_address("2/1/5", "Five")
    result = user.compare()
    assert {(e.key, e.element is None) for e in result.group_addresses} == {
        ("2/1/1", True),
        ("2/1/5", False),
    }
    # Its text is there, but nothing to click.
    assert any("Four" in text for text in user.trees.texts)
    shown = [label for label in user.trees.drawn if label.startswith("##show")]
    assert shown == ["##show 2/1/5"]


def test_a_deleted_element_opens_nothing_in_its_place(
    start: Callable[..., _User],
) -> None:
    user = start("tools", "buildings")
    project = user.project
    user.describe("Heating")
    _kind, heating = user.ids()["Heating"]
    user.compare()
    project.remove_trade(heating)
    user.click("Heating")
    assert user.trees.told == [S.TOOLS_DIFF_GONE]
    # A new trade gets its number.
    assert project.create_trade(None, "Water") == heating
    user.click("Heating")
    assert user.trees.told == [S.TOOLS_DIFF_GONE] * 2
    assert user.selected() is None
    # Once both steps are undone it is there again.
    project.undo()
    project.undo()
    user.click("Heating")
    assert user.selected() == ("trade", heating)
    assert len(user.trees.told) == 2


def test_the_result_is_filtered(
    start: Callable[..., _User], monkeypatch: pytest.MonkeyPatch
) -> None:
    user = start("tools")
    project = user.project
    for name in ("Alpha", "One", "Two"):
        user.describe(name)
    project.remove_group_address(user.ids()["Four"][1])
    project.create_group_address("2/1/5", "Five")
    user.compare()
    texts: list[str] = []
    for module, name in (
        (imgui, "separator_text"),
        (imgui, "text_disabled"),
        (tools, "dimmed_text"),
    ):
        real = getattr(module, name)
        monkeypatch.setattr(
            module, name, lambda text, real=real: (texts.append(text), real(text))
        )

    def shown() -> list[str]:
        """The headings of the sections, or what is said without one."""
        user.trees.frames(2)
        texts.clear()
        user.trees.frames()
        return texts[texts.index("5 differences") + 1 :]

    everything = ["Devices (1)", "Group Addresses (4)"]
    assert shown() == everything
    user.tools._diff_filter.text = "one"
    assert shown() == ["Group Addresses (1)"]
    user.tools._diff_filter.text = ""

    # Chosen in the drop-down.
    with monkeypatch.context() as chosen:
        chosen.setattr(tools, "begin_combo", lambda *_a: True)
        chosen.setattr(tools, "end_combo", lambda: None)
        chosen.setattr(
            tools, "combo_entry", lambda label, _s: label.startswith("Only in backup")
        )
        user.trees.frames()
    assert shown() == ["Group Addresses (1)"]
    assert any("Four" in text for text in user.trees.texts)
    user.tools._diff_filter.text = "alpha"
    assert shown() == [S.TOOLS_DIFF_NOTHING_FITS]
    # A new comparison starts with an empty filter.
    user.compare()
    assert shown() == everything
