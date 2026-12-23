"""The group object trees the exports get for devices whose stored tree is out of date."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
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

if TYPE_CHECKING:
    from xknxeditor.proj.core.export_inputs import CachedDeviceInputs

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


class _Device:
    """A device that notes in ``log`` when its evaluator is built and released."""

    def __init__(self, node_id: int, app: str | None, log: list[str]) -> None:
        self.node_id = node_id
        self.app = app
        self.log = log
        self.module_instances = [object()]
        self.parameter_instance_refs: list[Any] = []
        self.com_object_instance_refs: list[Any] = []
        self.evaluated = False
        self.failing = False

    @property
    def dynamic_ui(self) -> Any:
        if not self.evaluated:
            self.log.append(f"{self.app}{self.node_id}")
            self.evaluated = True
        return SimpleNamespace(group_object_tree=_tree)

    def get_module_instance_arguments(self) -> dict[str, list[tuple[str, str]]]:
        if self.failing:
            raise ValueError("not evaluated")
        return {f"MI-{self.node_id}": []}

    def release_dynamic_ui(self) -> None:
        self.evaluated = False


def _evaluate(
    devices: list[_Device],
    *,
    retained: tuple[int, ...] = (),
    cache: ExportInputCache | None = None,
) -> Any:
    rows = sorted(device.node_id for device in devices)
    return evaluate_export_inputs(
        lambda: [(node_id, "", [_object(f"{APP}_O-1_R-1")]) for node_id in rows],
        lambda: devices,
        lambda device: device,
        lambda node_id: node_id in retained,
        cache=cache,
    )


def test_each_device_is_evaluated_once_next_to_those_of_its_application() -> None:
    log: list[str] = []
    devices = [
        _Device(4, "a", log),
        _Device(3, "b", log),
        _Device(5, None, log),
        _Device(2, "a", log),
        _Device(1, "b", log),
    ]
    devices[1].evaluated = True
    inputs = _evaluate(devices, retained=(1,))
    assert log == ["a4", "a2", "b1"]
    # The results are in the order of the devices and of their rows; one without an
    # application has none.
    assert list(inputs.module_arguments) == [4, 3, 2, 1]
    assert list(inputs.group_object_trees) == [1, 2, 3, 4]
    # An evaluator that was there before or is asked for stays.
    assert [d.node_id for d in devices if d.evaluated] == [3, 1]


def test_an_export_input_missing_in_the_cache_is_evaluated_alone() -> None:
    def entry(data: CachedDeviceInputs) -> tuple[str, str]:
        return "key", json.dumps({**data, "evaluation": "any"})

    log: list[str] = []
    devices = [_Device(node_id, "a", log) for node_id in (1, 2, 3)]
    cache = ExportInputCache(
        {
            1: entry({"arguments": {"MI-9": []}}),
            2: entry({"tree": None}),
            3: entry({"tree": "<GroupObjectTree />", "arguments": None}),
        },
        lambda _: "key",
    )
    inputs = _evaluate(devices, cache=cache)
    assert log == ["a1", "a2"]
    # The cached fields are taken as they are.
    assert inputs.module_arguments == {1: {"MI-9": []}, 2: {"MI-2": []}}
    assert list(inputs.group_object_trees) == [1, 3]
    assert inputs.group_object_trees[3] == "<GroupObjectTree />"
    updates = cache.updates()
    assert list(updates) == [1, 2]
    assert all(
        {"tree", "arguments"} <= json.loads(d).keys() for _, d in updates.values()
    )


def test_a_failed_evaluation_releases_its_evaluator() -> None:
    device = _Device(1, "a", [])
    device.failing = True
    with pytest.raises(ValueError, match="not evaluated"):
        _evaluate([device])
    assert not device.evaluated
