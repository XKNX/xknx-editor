"""Evaluated device inputs shared by the KNX project archive and the project model."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from .knxproj_export import tree_covers
from .object_tree import ObjectTreeNode, group_object_tree_xml

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from xknxeditor.proj.models import ComObject

type InstanceArguments = dict[str, list[tuple[str, str]]]
type ModuleArguments = dict[int, InstanceArguments]
type TreeRow = tuple[int, str, list[ComObject]]


@dataclass(frozen=True, slots=True)
class ExportInputs:
    """Replacements for device rows whose stored trees or module arguments need evaluation."""

    group_object_trees: dict[int, str] = field(default_factory=dict[int, str])
    module_arguments: ModuleArguments = field(
        default_factory=dict[int, InstanceArguments]
    )


class InstanceRef(Protocol):
    @property
    def ref_id(self) -> str | None: ...


class DeviceEvaluation(Protocol):
    def group_object_tree(self) -> ObjectTreeNode: ...


class ExportDevice(Protocol):
    """The device state and lazy evaluator needed to describe its export."""

    @property
    def node_id(self) -> int: ...
    @property
    def app(self) -> object | None: ...
    @property
    def evaluated(self) -> bool: ...
    @property
    def dynamic_ui(self) -> DeviceEvaluation | None: ...
    @property
    def module_instances(self) -> Sequence[object]: ...
    @property
    def parameter_instance_refs(self) -> Sequence[InstanceRef]: ...
    @property
    def com_object_instance_refs(self) -> Sequence[InstanceRef]: ...

    def get_module_instance_arguments(self) -> InstanceArguments: ...
    def release_dynamic_ui(self) -> None: ...


def module_arguments(devices: Iterable[ExportDevice]) -> ModuleArguments:
    """Evaluate the module instances whose arguments or instance rows the export may need."""
    result: ModuleArguments = {}
    for device in devices:
        if not (
            device.module_instances
            or any(
                "_MI-" in (ref.ref_id or "")
                for ref in (
                    *device.parameter_instance_refs,
                    *device.com_object_instance_refs,
                )
            )
        ):
            continue
        resident = device.evaluated
        if device.app is None or device.dynamic_ui is None:
            continue
        result[device.node_id] = device.get_module_instance_arguments()
        if not resident:
            device.release_dynamic_ui()
    return result


def group_object_trees(
    rows: Iterable[TreeRow],
    lookup: Callable[[int], ExportDevice | None],
    retain_evaluator: Callable[[int], bool],
) -> dict[int, str]:
    """Regenerate trees whose stored XML leaves out active objects, retaining stored node text."""
    result: dict[int, str] = {}
    for device_id, stored, com_objects in rows:
        if not com_objects or tree_covers(stored, com_objects):
            continue
        device = lookup(device_id)
        if device is None or device.app is None:
            continue
        resident = device.evaluated
        try:
            ui = device.dynamic_ui
            if ui is not None:
                result[device_id] = group_object_tree_xml(
                    ui.group_object_tree(), stored
                )
        finally:
            if not resident and not retain_evaluator(device_id):
                device.release_dynamic_ui()
            # Drop the reference before considering the next device.
            ui = None
    return result


def evaluate_export_inputs(
    rows: Callable[[], Iterable[TreeRow]],
    devices: Callable[[], Iterable[ExportDevice]],
    lookup: Callable[[int], ExportDevice | None],
    retain_evaluator: Callable[[int], bool],
    *,
    trees_first: bool = False,
) -> ExportInputs:
    """Capture each set of evaluated export inputs once in the caller's evaluation order."""
    if trees_first:
        trees = group_object_trees(rows(), lookup, retain_evaluator)
        return ExportInputs(trees, module_arguments(devices()))
    arguments = module_arguments(devices())
    return ExportInputs(group_object_trees(rows(), lookup, retain_evaluator), arguments)
