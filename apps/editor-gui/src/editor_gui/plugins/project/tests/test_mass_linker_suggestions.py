"""Regression tests for the Mass Linker frame and Link All paths."""

from unittest.mock import ANY, patch

import pytest

from editor_gui.plugins.project.tests.mass_linker_suggestions_support import (
    _object,
    _panel,
)
from editor_gui.plugins.project.ui import mass_linker
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

# Exercise the panel's frame and action paths without starting ImGui.
# pyright: reportPrivateUsage=false


def test_draft_changes_invalidate_suggestions() -> None:
    panel = _panel([])
    row = mass_linker._Row("Device", _object("First"), target_co=_object("Target"))
    other = mass_linker._Row("Device", _object("Other"), target_co=_object("Target"))
    panel._rows2.extend([row, other])
    with patch.object(
        mass_linker, "first_free_values", wraps=mass_linker.first_free_values
    ) as find:
        assert panel._co_suggestions()[0] == ("0/0/1", "First")
        assert panel._co_suggestions()[1] == ("0/0/2", "Other")
        assert find.call_count == 1

    panel._rows2.reverse()
    assert panel._co_suggestions()[0] == ("0/0/1", "Other")
    row.ga_addr = "0/0/3"
    panel._co_start = "0/0/3"
    panel._name_template = "{target} {n}"
    assert panel._co_suggestions() == {0: ("0/0/4", "Target 1"), 1: ("", "Target 2")}
    row.target_co = None
    other.target_co = _object("New")
    assert panel._co_suggestions() == {0: ("0/0/4", "New 1")}
    panel._group_style = lambda: GroupAddressStyle.TWO_LEVEL
    panel._co_start = "0/5"
    assert panel._co_suggestions() == {0: ("0/5", "New 1")}


def test_group_tree_changes_and_recovers_after_unavailable_reads() -> None:
    entries = [GroupAddressInfo(1, 1, "0/0/1", "Light", None, [], "", "", False)]
    child = GroupRangeInfo(2, "Middle Group", 0, 255, [], entries)
    group = GroupRangeInfo(1, "Main Group", 0, 2047, [child], [])
    tree = [group]
    panel = _panel(tree)
    assert [ga.value for ga in panel._flat_gas()[0]] == [1]
    panel._rows2.append(
        mass_linker._Row("Device", _object("Light"), target_co=_object("Target"))
    )
    assert panel._co_suggestions() == {0: ("0/0/2", "Light (2)")}
    tree.clear()
    assert panel._co_suggestions() == {0: ("0/0/1", "Light")}
    tree.append(group)
    assert panel._co_suggestions() == {0: ("0/0/2", "Light (2)")}
    entries[0] = GroupAddressInfo(1, 2, "0/0/2", "Other", None, [], "", "", False)
    assert panel._co_suggestions() == {0: ("0/0/1", "Light")}


def test_link_all_reads_current_rows_and_inputs() -> None:
    panel = _panel([])
    first = mass_linker._Row("Device", _object("First"), target_co=_object("Target"))
    second = mass_linker._Row("Device", _object("Second"), target_co=_object("Target"))
    panel._rows2.extend([first, second])
    assert panel._co_suggestions()[0] == ("0/0/1", "First")

    panel._rows2.remove(first)
    panel._co_start = "0/0/8"
    panel._name_template = "{source} link"
    with patch.object(panel, "_on_link_co_co", return_value=(1, [])) as link:
        panel._do_link_co_co()
    link.assert_called_once_with(
        [(second.co, second.target_co, "0/0/8", "Second link")], ANY
    )


@pytest.mark.parametrize("start", ["1/1/300", "1/9/20", "40/1/7", "0/0/0", "1/", "x"])
def test_a_mistyped_start_address_creates_no_other_address(start: str) -> None:
    panel = _panel([])
    suggested = mass_linker._Row("Device", _object("A"), target_co=_object("Target"))
    typed = mass_linker._Row(
        "Device", _object("B"), target_co=_object("Target"), ga_addr="2/0/1"
    )
    panel._rows2.extend([suggested, typed])
    panel._co_start = start
    assert panel._co_suggestions() == {0: ("", "A"), 1: ("", "B")}
    # An address typed in the row does not depend on the start.
    assert [pair[2] for _row, pair in panel._linkable_rows()] == ["2/0/1"]
    panel._co_start = "1/1/30"
    assert [pair[2] for _row, pair in panel._linkable_rows()] == ["1/1/30", "2/0/1"]


def test_the_group_addresses_are_listed_again_only_for_another_tree() -> None:
    def tree(*names: str) -> list[GroupRangeInfo]:
        # The addresses in descending order, to see them sorted.
        entries = [
            GroupAddressInfo(
                value, value, f"0/0/{value}", name, "DPST-1-1", [], "", "", False
            )
            for value, name in reversed(list(enumerate(names, 1)))
        ]
        return [GroupRangeInfo(1, "Main Group", 0, 2047, [], entries)]

    current = [tree("Light", "Blind")]
    panel = _panel([])
    panel._get_range_tree = lambda: current[0]
    row = mass_linker._Row("Device", _object("Light"), target_ga=2)
    panel._rows1.append(row)

    flat, by_id = panel._flat_gas()
    assert [ga.name for ga in flat] == ["Light", "Blind"]
    assert by_id == {1: flat[0], 2: flat[1]}
    assert panel._flat_gas()[0] is flat
    assert panel._flat_gas()[1] is by_id

    # Busy, the project gives no tree at all: the targets stay, and the addresses come back.
    before, current[0] = current[0], []
    assert panel._flat_gas() == ([], {})
    panel._refresh_statuses(panel._flat_gas()[1])
    assert row.target_ga == 2
    current[0] = before
    assert panel._flat_gas() == (flat, by_id)

    # An edit or another project: another tree, here without the target of the row.
    current[0] = tree("Socket")
    flat, by_id = panel._flat_gas()
    assert [ga.name for ga in flat] == ["Socket"]
    panel._refresh_statuses(by_id)
    assert (row.target_ga, row.status) == (None, "unmatched")

    # Closing the project lets go of its addresses.
    panel._reset()
    assert panel._flat_cache is None


def test_incomplete_template_falls_back_while_typing() -> None:
    panel = _panel([])
    panel._rows2.append(
        mass_linker._Row("Device", _object("Light"), target_co=_object("Target"))
    )
    for template in ("{", "{source.missing}", "{n:invalid}"):
        panel._name_template = template
        assert panel._co_suggestions() == {0: ("0/0/1", "Light")}
    panel._name_template = "{target} {n}"
    assert panel._co_suggestions() == {0: ("0/0/1", "Target 1")}


def test_suggested_names_respect_edits_on_later_pairs() -> None:
    panel = _panel([])
    panel._rows2.extend(
        mass_linker._Row("Device", _object(name), target_co=_object("Target"))
        for name in ("Hall", "Other")
    )
    assert panel._co_suggestions()[0] == ("0/0/1", "Hall")
    panel._rows2[1].ga_name = " hall "
    assert panel._co_suggestions()[0] == ("0/0/1", "Hall (2)")
    panel._rows2[1].ga_name = ""
    assert panel._co_suggestions()[0] == ("0/0/1", "Hall")
