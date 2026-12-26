"""The number in Shift Addresses is the number of addresses the click changes, whatever the filter
shows, in a real project."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools

from ._tree_user import TreeUser, build_project, tree_user

_RUN = {"ia": S.TOOLS_SHIFT_RUN, "ga": S.TOOLS_SHIFT_GA_RUN}


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


class _Tab:
    """The tab for the individual addresses ("ia") or the group addresses ("ga"), one frame at a
    time: ``notes`` is what it tells, ``enabled`` whether its button can be clicked."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, user: TreeUser, mode: str
    ) -> None:
        self._user, self._mode = user, mode
        self._panel: Any = user.plugin._tools_panel
        self.notes: list[str] = []
        self.enabled = False
        self._pressed = False
        button = imgui.button

        def record_button(label: str, *args: Any) -> bool:
            if label != _RUN[mode]:
                return button(label, *args)
            self.enabled = imgui.get_style().alpha == 1.0
            return button(label, *args) or self._pressed

        monkeypatch.setattr(imgui, "button", record_button)
        for name in ("text_disabled", "text_colored"):
            self._record(monkeypatch, name)
        self.show()

    def _record(self, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        real: Any = getattr(tools.imgui, name)

        def item(*args: Any) -> None:
            self.notes.append(args[-1])
            real(*args)

        monkeypatch.setattr(tools.imgui, name, item)

    def show(self) -> None:
        self.notes.clear()
        imgui.new_frame()
        imgui.begin("Tools")
        getattr(self._panel, f"_render_shift_{self._mode}_tab")()
        imgui.end()
        imgui.end_frame()

    def choose(self, *names: str, offset: int = 10, filtered: str = "") -> None:
        if self._mode == "ia":
            self._panel._selected_nodes = {self._user.id(name) for name in names}
            self._panel._device_filter = filtered
        else:
            self._panel._selected_gas = {
                ga.id for ga in self._user.project.group_addresses if ga.name in names
            }
            self._panel._ga_filter = filtered
        self._panel._ga_counts = None
        self._panel._shift_offset = offset
        self.show()

    def tells(self, count: int) -> bool:
        return S.TOOLS_SHIFT_COUNT(count).format(count=count) in self.notes

    def hides(self) -> list[int]:
        """The number of hidden ones told, if any."""
        return [
            count
            for count in range(8)
            if S.TOOLS_SHIFT_HIDDEN(count).format(count=count) in self.notes
        ]

    def addresses(self) -> dict[int, str]:
        project = self._user.project
        if self._mode == "ia":
            return {d.node_id: d.individual_address for d in project.devices}
        return {ga.id: ga.address for ga in project.group_addresses}

    def click(self) -> int:
        """How many addresses the click changed."""
        before = self.addresses()
        self._pressed = True
        self.show()
        self._pressed = False
        after = self.addresses()
        return sum(before[ident] != after[ident] for ident in before)


@pytest.fixture(params=["ia", "ga"])
def tab(
    request: pytest.FixtureRequest,
    files: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[_Tab]:
    with tree_user(monkeypatch, files, tmp_path, "topology") as user:
        yield _Tab(monkeypatch, user, request.param)


def _names(tab: _Tab) -> tuple[str, str, str]:
    return ("Alpha", "Beta", "Gamma") if tab._mode == "ia" else ("One", "Two", "Three")


@pytest.mark.parametrize(("shown", "hidden"), [("", 0), ("first", 2), ("nothing", 3)])
def test_the_number_is_what_the_click_changes(
    tab: _Tab, shown: str, hidden: int
) -> None:
    names = _names(tab)
    # The filter shows all of them, one, or none.
    tab.choose(*names, filtered=names[0] if shown == "first" else shown)
    assert tab.tells(3)
    assert tab.hides() == ([hidden] if hidden else [])
    assert tab.enabled
    assert tab.click() == 3


def test_the_filter_hides_none_that_is_not_checked(tab: _Tab) -> None:
    first = _names(tab)[0]
    tab.choose(first, filtered=first)
    assert tab.tells(1) and tab.hides() == []
    assert tab.click() == 1


@pytest.mark.parametrize("filtered", [False, True])
def test_none_changes_when_one_would_leave_the_range(tab: _Tab, filtered: bool) -> None:
    first, second, _third = _names(tab)
    # The first address of each kind can only go up: 1.1.1 and 1/1/1.
    offset = -1 if tab._mode == "ia" else -(1 << 11) - (1 << 8) - 1
    tab.choose(first, second, offset=offset, filtered=second if filtered else "")
    assert tab.tells(0) and tab.hides() == []
    assert S.TOOLS_SHIFT_INVALID in tab.notes
    # The click tells which one it is.
    assert tab.enabled
    assert tab.click() == 0


def test_nothing_changes_without_a_choice_or_an_offset(tab: _Tab) -> None:
    tab.choose()
    assert tab.tells(0) and not tab.enabled
    tab.choose(*_names(tab), offset=0)
    assert tab.tells(0) and tab.hides() == [] and not tab.enabled
