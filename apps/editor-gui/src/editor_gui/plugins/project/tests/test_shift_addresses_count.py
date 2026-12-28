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
from xknxeditor.app.device import UnloadedDevice, device_label
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.tests.duplicate_group_addresses_support import (
    make_duplicate,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga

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

    def status(self) -> str:
        """What the panel says about the last click."""
        return self._panel._status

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
    assert M.TOOLS_SHIFT_INVALID in tab.notes
    # The click tells which one it is.
    assert tab.enabled
    assert tab.click() == 0


@pytest.mark.parametrize("filtered", [False, True])
def test_none_changes_when_an_address_is_in_use(tab: _Tab, filtered: bool) -> None:
    first, second, third = _names(tab)
    # The first one would get the address of the second, which stays.
    tab.choose(first, offset=1, filtered=second if filtered else "")
    taken = "1.1.2" if tab._mode == "ia" else "1/1/2"
    reason = M.TOPOLOGY_ADDRESS_IN_USE.format(address=taken)
    assert tab.tells(0) and tab.hides() == []
    assert reason in tab.notes
    assert tab.enabled
    assert tab.click() == 0
    # The click tells which ones they are.
    who = (
        f"1.1.1  {first}, 1.1.2  {second}"
        if tab._mode == "ia"
        else f"{first}, {second}"
    )
    assert tab.status().splitlines()[1:] == [f"{who}: {reason}"]
    # Together they can move.
    tab.choose(first, second, third, offset=1)
    assert tab.tells(3) and reason not in tab.notes
    assert tab.click() == 3


def test_the_reasons_name_what_has_no_name(tab: _Tab) -> None:
    """A device by its product or application, a group address by its address, none by its internal number."""
    project = tab._user.project
    first, second, _third = _names(tab)
    if tab._mode == "ia":
        node = tab._user.id(second)
        project.set_device_name(node, second, "")
        device = project.find_device_by_node_id(node)
        assert device is not None and device.display_name
        who, taken = f"1.1.1  {first}, 1.1.2  {device.display_name}", "1.1.2"
    else:
        (ident,) = (ga.id for ga in project.group_addresses if ga.name == second)
        project.rename_group_address(ident, "")
        who, taken = f"{first}, 1/1/2", "1/1/2"
    tab.choose(first, offset=1)
    assert tab.click() == 0
    reason = M.TOPOLOGY_ADDRESS_IN_USE.format(address=taken)
    assert tab.status().splitlines()[1:] == [f"{who}: {reason}"]


def _without_product_data(tab: _Tab, *names: str, address: str = "") -> None:
    """Make the devices ones whose product data is missing, all on ``address`` if given."""
    project: Any = tab._user.project
    for name in names:
        device = project.find_device_by_node_id(tab._user.id(name))
        project.devices.remove(device)
        project.unloaded_devices.append(
            UnloadedDevice(
                device.node_id,
                device.name,
                device.product_name,
                address or device.individual_address,
                None,
            )
        )


@pytest.mark.parametrize("tab", ["ia"], indirect=True)
def test_the_address_of_a_device_without_product_data_is_in_use(tab: _Tab) -> None:
    _without_product_data(tab, "Beta")
    tab.choose("Alpha", offset=1)
    reason = M.TOPOLOGY_ADDRESS_IN_USE.format(address="1.1.2")
    assert tab.tells(0) and reason in tab.notes
    assert tab.click() == 0
    assert tab.status().splitlines()[1:] == [f"1.1.1  Alpha, 1.1.2  Beta: {reason}"]
    # A free one can be taken.
    tab.choose("Alpha", offset=10)
    assert tab.tells(1) and tab.click() == 1


@pytest.mark.parametrize("tab", ["ia"], indirect=True)
def test_devices_without_product_data_on_one_address_hold_up_no_other(
    tab: _Tab,
) -> None:
    _without_product_data(tab, "Beta", "Gamma", address="1.1.2")
    tab.choose("Alpha", offset=10)
    assert tab.tells(1) and tab.click() == 1


@pytest.mark.parametrize("tab", ["ia"], indirect=True)
def test_a_device_out_of_range_is_named_as_in_the_list(tab: _Tab) -> None:
    device = tab._user.project.find_device_by_node_id(tab._user.id("Alpha"))
    assert device is not None
    tab._user.project.set_device_name(device.node_id, "Alpha", "")
    tab._panel._selected_nodes = {device.node_id}
    tab._panel._shift_offset = -1
    assert tab.click() == 0
    device = tab._user.project.find_device_by_node_id(device.node_id)
    assert device is not None
    assert tab.status().splitlines()[1:] == [
        f"{device_label(device)} {M.TOOLS_SHIFT_INVALID}"
    ]


def test_the_reasons_are_listed_up_to_a_number() -> None:
    summary = tools.ToolsPanel._summary
    assert summary("Done", []) == "Done"
    assert summary("Done", ["a", "b"]) == "Done  2 errors\na\nb"
    reasons = [str(number) for number in range(7)]
    assert summary("Done", reasons).splitlines() == [
        "Done  7 errors",
        *reasons[:5],
        "+ 2 more",
    ]


def test_nothing_changes_without_a_choice_or_an_offset(tab: _Tab) -> None:
    tab.choose()
    assert tab.tells(0) and not tab.enabled
    tab.choose(*_names(tab), offset=0)
    assert tab.tells(0) and tab.hides() == [] and not tab.enabled


def _ident(tab: _Tab, name: str) -> int:
    if tab._mode == "ia":
        return tab._user.id(name)
    return next(ga.id for ga in tab._user.project.group_addresses if ga.name == name)


def _address(tab: _Tab, name: str) -> str:
    return tab.addresses()[_ident(tab, name)]


def _make_duplicate(tab: _Tab, name: str, of: str) -> None:
    """Give ``name`` the address of ``of``, as an imported project may have it."""
    project: Any = tab._user.project
    if tab._mode == "ga":
        make_duplicate(project, _ident(tab, name), _ident(tab, of))
        return
    target = project.find_device_by_node_id(_ident(tab, of))
    assert target is not None
    octet = int(target.individual_address.rsplit(".", 1)[1])
    project._svc.set_fields(
        project._pid, [["device", _ident(tab, name), {"address": octet}]]
    )
    project._bump()


def _target_address(tab: _Tab, first: str, offset: int) -> str:
    address = _address(tab, first)
    if tab._mode == "ia":
        area, line, device = address.split(".")
        return f"{area}.{line}.{int(device) + offset}"
    raw = next(g.raw for g in tab._user.project.group_addresses if g.name == first)
    return format_ga(raw + offset, GroupAddressStyle.THREE_LEVEL)


def test_a_shift_beside_an_unrelated_duplicate_works_and_is_counted(
    tab: _Tab,
) -> None:
    first, second, third = _names(tab)
    _make_duplicate(tab, second, first)
    duplicate = _address(tab, first)
    assert _address(tab, second) == duplicate
    tab.choose(third, offset=10)
    assert tab.tells(1)
    assert M.TOPOLOGY_ADDRESS_IN_USE.format(address=duplicate) not in tab.notes
    assert tab.enabled
    assert tab.click() == 1
    assert _address(tab, first) == _address(tab, second) == duplicate
    assert _address(tab, third) != duplicate


def test_one_of_two_duplicates_can_be_shifted_away(tab: _Tab) -> None:
    first, second, _third = _names(tab)
    _make_duplicate(tab, second, first)
    duplicate = _address(tab, first)
    tab.choose(second, offset=10)
    assert tab.tells(1)
    assert tab.enabled
    assert tab.click() == 1
    assert _address(tab, first) == duplicate
    assert _address(tab, second) != duplicate


def test_a_shift_onto_a_duplicated_address_is_refused(tab: _Tab) -> None:
    first, second, third = _names(tab)
    _make_duplicate(tab, second, first)
    duplicate = _address(tab, first)
    if tab._mode == "ia":
        offset = int(duplicate.rsplit(".", 1)[1]) - int(
            _address(tab, third).rsplit(".", 1)[1]
        )
    else:
        project = tab._user.project
        raw = next(g.raw for g in project.group_addresses if g.name == third)
        duplicate_raw = next(g.raw for g in project.group_addresses if g.name == first)
        offset = duplicate_raw - raw
    before = tab.addresses()
    tab.choose(third, offset=offset)
    reason = M.TOPOLOGY_ADDRESS_IN_USE.format(address=duplicate)
    assert tab.tells(0)
    assert reason in tab.notes
    assert tab.enabled
    assert tab.click() == 0
    assert tab.addresses() == before


def test_two_duplicates_shifted_together_are_refused(tab: _Tab) -> None:
    first, second, _third = _names(tab)
    _make_duplicate(tab, second, first)
    offset = 10
    taken = _target_address(tab, first, offset)
    before = tab.addresses()
    tab.choose(first, second, offset=offset)
    reason = M.TOPOLOGY_ADDRESS_IN_USE.format(address=taken)
    assert tab.tells(0)
    assert reason in tab.notes
    assert tab.enabled
    assert tab.click() == 0
    assert tab.addresses() == before
