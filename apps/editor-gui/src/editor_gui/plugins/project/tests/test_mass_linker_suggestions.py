"""Regression tests for the Mass Linker frame and Link All paths."""

from unittest.mock import patch

from editor_gui.device import ComObject, ComObjectFlags
from editor_gui.dpt import DPT_UNKNOWN
from editor_gui.plugins.project.ui import mass_linker
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

# Exercise the panel's frame and action paths without starting ImGui.
# pyright: reportPrivateUsage=false


def _object(name: str) -> ComObject:
    return ComObject(name, name, DPT_UNKNOWN, ComObjectFlags())


def _panel(tree: list[GroupRangeInfo]) -> mass_linker.MassLinkerPanel:
    return mass_linker.MassLinkerPanel(
        list,
        lambda: tree,
        lambda: True,
        lambda _: (0, []),
        lambda _: (0, []),
        lambda: None,
        lambda: GroupAddressStyle.THREE_LEVEL,
    )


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
    assert [ga.value for ga in panel._flat_gas()] == [1]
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
        [(second.co, second.target_co, "0/0/8", "Second link")]
    )
