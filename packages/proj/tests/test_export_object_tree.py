"""The group object trees the exports get for devices whose stored tree is out of date."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from xknxeditor.prod.parser_v2.context import ObjectTreeNode
from xknxeditor.proj.core.export_inputs import (
    ExportInputCache,
    ModuleArguments,
    evaluate_export_inputs,
    group_object_trees,
)
from xknxeditor.proj.core.object_tree import group_object_tree_xml

APP = "M-00FA_A-0005-01-0000"


def _tree() -> ObjectTreeNode:
    return ObjectTreeNode(
        "",
        "",
        [f"{APP}_O-1_R-1"],
        [
            ObjectTreeNode(
                "Channel",
                f"{APP}_CH-1",
                [f"{APP}_O-2_R-2"],
                [ObjectTreeNode("Folder", f"{APP}_PB-3", [f"{APP}_O-3_R-3"], [])],
            ),
            ObjectTreeNode("Channel", f"{APP}_MD-1_M-1_MI-1_CH-2", [], []),
        ],
    )


def test_the_tree_as_stored_trees_are_kept() -> None:
    stored = (
        '<GroupObjectTree><Nodes><Node Type="Channel" RefId="CH-1" Text="Kitchen" />'
        "</Nodes></GroupObjectTree>"
    )
    assert group_object_tree_xml(_tree(), stored) == (
        '<GroupObjectTree GroupObjectInstances="O-1_R-1"><Nodes>'
        # A renamed channel keeps its name.
        '<Node Type="Channel" RefId="CH-1" Text="Kitchen" GroupObjectInstances="O-2_R-2">'
        '<Nodes><Node Type="Folder" RefId="PB-3" GroupObjectInstances="O-3_R-3" /></Nodes>'
        "</Node>"
        '<Node Type="Channel" RefId="MD-1_M-1_MI-1_CH-2" />'
        "</Nodes></GroupObjectTree>"
    )
    assert (
        group_object_tree_xml(ObjectTreeNode("", "", [], [])) == "<GroupObjectTree />"
    )
    # A stored tree that cannot be read has no names to keep.
    assert "Text" not in group_object_tree_xml(_tree(), "<GroupObjectTree")


def _object(ref: str) -> Any:
    return SimpleNamespace(ref_id=ref, instance_ref_id=ref)


def test_only_devices_with_an_out_of_date_tree_get_one() -> None:
    covered = '<GroupObjectTree GroupObjectInstances="O-1_R-1" />'
    rows = [
        # Its tree lists its only object.
        SimpleNamespace(
            id=1, group_object_tree=covered, com_objects=[_object(f"{APP}_O-1_R-1")]
        ),
        # The editor activated O-2.
        SimpleNamespace(
            id=2,
            group_object_tree=covered,
            com_objects=[_object(f"{APP}_O-1_R-1"), _object(f"{APP}_O-2_R-2")],
        ),
        # No objects, nothing to list.
        SimpleNamespace(id=3, group_object_tree="", com_objects=[]),
    ]
    ui = SimpleNamespace(group_object_tree=_tree)
    device = SimpleNamespace(app=object(), dynamic_ui=ui, evaluated=True)
    trees = group_object_trees(
        [(row.id, row.group_object_tree, row.com_objects) for row in rows],
        lambda _: device,
        lambda _: False,
    )
    assert list(trees) == [2]
    assert trees[2].startswith('<GroupObjectTree GroupObjectInstances="O-1_R-1">')
    assert group_object_trees([], lambda _: device, lambda _: False) == {}


@pytest.mark.parametrize("old_data", ['{"tree":null}', '{"arguments":[[]]}', "{"])
def test_export_input_cache_refreshes_missing_or_unreadable_arguments(
    old_data: str,
) -> None:
    arguments = {"MD-1_M-1_MI-1": [("MD-1_A-1", "12")]}
    get_arguments = Mock(return_value=arguments)
    device = SimpleNamespace(
        node_id=2,
        app=object(),
        module_instances=[object()],
        dynamic_ui=SimpleNamespace(),
        evaluated=True,
        get_module_instance_arguments=get_arguments,
    )
    loaded = ExportInputCache({2: ("key", old_data)}, lambda _: "key")

    def evaluate(cache: ExportInputCache) -> ModuleArguments:
        return evaluate_export_inputs(
            tuple, lambda: [device], lambda _: device, lambda _: False, cache=cache
        ).module_arguments

    assert evaluate(loaded) == {2: arguments}
    get_arguments.assert_called_once()
    reopened = ExportInputCache(loaded.updates(), lambda _: "key")
    assert evaluate(reopened) == {2: arguments}
    get_arguments.assert_called_once()
    assert reopened.updates() == {}


@pytest.mark.parametrize(
    ("cached", "anew", "hit"),
    [
        # Calculating the device anew changes nothing: fits every evaluation.
        ("any", True, True),
        ("any", False, True),
        # The result of a calculation anew fits only the first evaluation after opening.
        ("anew", True, True),
        ("anew", False, False),
        # One that kept the values set directly fits only the later ones.
        ("kept", True, False),
        ("kept", False, True),
        # An entry of the first version (no evaluation recorded) is evaluated again.
        (None, False, False),
    ],
)
def test_a_cached_entry_fits_the_evaluation_it_came_from(
    cached: str | None, anew: bool, hit: bool
) -> None:
    arguments = {"MD-1_M-1_MI-1": [["MD-1_A-1", "12"]]}
    data = {"arguments": arguments} | ({} if cached is None else {"evaluation": cached})
    device = SimpleNamespace(node_id=2)
    cache = ExportInputCache(
        {2: ("key", json.dumps(data))}, lambda _: "key", anew=lambda _: anew
    )
    _, inputs = cache.read(device)  # pyright: ignore[reportArgumentType]
    assert ("arguments" in inputs) == hit


@pytest.mark.parametrize(
    ("anew", "settled", "expected"),
    [(True, True, "any"), (True, False, "anew"), (False, False, "kept")],
)
def test_an_evaluation_is_cached_with_its_kind(
    anew: bool, settled: bool, expected: str
) -> None:
    device = SimpleNamespace(node_id=2)
    cache = ExportInputCache(
        {}, lambda _: "key", anew=lambda _: anew, settled=lambda _d, _a: settled
    )
    key, inputs = cache.read(device)  # pyright: ignore[reportArgumentType]
    inputs["arguments"] = None
    cache.put(device, key, inputs)  # pyright: ignore[reportArgumentType]
    assert json.loads(cache.updates()[2][1])["evaluation"] == expected
