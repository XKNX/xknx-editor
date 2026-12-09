"""Evaluated device inputs shared by the KNX project archive and the project model."""

from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, TypedDict, cast

from .knxproj_export import tree_covers
from .object_tree import ObjectTreeNode, group_object_tree_xml

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from xknxeditor.proj.models import ComObject

type InstanceArguments = dict[str, list[tuple[str, str]]]
type ModuleArguments = dict[int, InstanceArguments]
type TreeRow = tuple[int, str, list[ComObject]]
type ExportCacheRows = dict[int, tuple[str, str]]

# Bump when the encoding or export input evaluation changes.
EXPORT_INPUTS_VERSION = 1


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


class CachedDeviceInputs(TypedDict, total=False):
    """A missing field needs evaluation. None records that evaluation gave no input."""

    tree: str | None
    arguments: InstanceArguments | None


def export_input_key(
    device_snapshot_key: str, stored_tree: str, code_page: str | None
) -> str:
    """Key the export inputs by device content, saved tree and evaluator version."""
    data = json.dumps(
        [EXPORT_INPUTS_VERSION, device_snapshot_key, stored_tree, code_page]
    )
    return hashlib.sha256(data.encode()).hexdigest()


def _read_inputs(encoded: str) -> CachedDeviceInputs:
    """Decode stored inputs, treating incomplete or invalid data as a miss."""
    try:
        raw: object = json.loads(encoded)
        if not isinstance(raw, dict):
            return {}
        data = cast(dict[str, object], raw)
        result: CachedDeviceInputs = {}
        if "tree" in data:
            tree = data["tree"]
            if tree is None or (
                isinstance(tree, str) and ET.fromstring(tree).tag == "GroupObjectTree"
            ):
                result["tree"] = tree
            else:
                return {}
        if "arguments" in data:
            arguments = data["arguments"]
            if arguments is None:
                result["arguments"] = None
            elif isinstance(arguments, dict):
                instances: InstanceArguments = {}
                for instance, pairs in cast(dict[str, object], arguments).items():
                    if not isinstance(pairs, list):
                        return {}
                    values: list[tuple[str, str]] = []
                    for item in cast(list[object], pairs):
                        if not isinstance(item, list):
                            return {}
                        pair = cast(list[object], item)
                        if (
                            len(pair) != 2
                            or not isinstance(pair[0], str)
                            or not isinstance(pair[1], str)
                        ):
                            return {}
                        values.append((pair[0], pair[1]))
                    instances[instance] = values
                result["arguments"] = instances
            else:
                return {}
        return result
    except (ValueError, RecursionError, ET.ParseError):
        return {}


class ExportInputCache:
    """Use versioned project cache rows and collect refreshed inputs for one capture."""

    def __init__(
        self,
        rows: Mapping[int, tuple[str, str]],
        key: Callable[[ExportDevice], str | None],
    ) -> None:
        self._rows = rows
        self._key = key
        self._pending: dict[int, tuple[str, CachedDeviceInputs]] = {}

    def read(self, device: ExportDevice) -> tuple[str | None, CachedDeviceInputs]:
        """Return the usable fields for this device and its current cache key."""
        key = self._key(device)
        if key is not None:
            pending = self._pending.get(device.node_id)
            if pending is not None and pending[0] == key:
                return pending[0], pending[1].copy()
            row = self._rows.get(device.node_id)
            if row is not None and row[0] == key:
                return key, _read_inputs(row[1])
        return key, {}

    def put(
        self, device: ExportDevice, key: str | None, inputs: CachedDeviceInputs
    ) -> None:
        """Queue a write only if evaluation left the device's input state current."""
        if key is not None and self._key(device) == key:
            self._pending[device.node_id] = (key, inputs)

    def updates(self) -> ExportCacheRows:
        """The derived rows to replace without a project edit."""
        return {
            device_id: (
                key,
                json.dumps(inputs, separators=(",", ":"), ensure_ascii=False),
            )
            for device_id, (key, inputs) in self._pending.items()
        }


def module_arguments(
    devices: Iterable[ExportDevice], cache: ExportInputCache | None = None
) -> ModuleArguments:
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
        if device.app is None:
            continue
        key, saved = (
            cache.read(device) if cache is not None else (None, CachedDeviceInputs())
        )
        if "arguments" not in saved:
            resident = device.evaluated
            saved["arguments"] = None
            if device.dynamic_ui is not None:
                saved["arguments"] = device.get_module_instance_arguments()
                if not resident:
                    device.release_dynamic_ui()
            if cache is not None:
                cache.put(device, key, saved)
        if (arguments := saved["arguments"]) is not None:
            result[device.node_id] = arguments
    return result


def group_object_trees(
    rows: Iterable[TreeRow],
    lookup: Callable[[int], ExportDevice | None],
    retain_evaluator: Callable[[int], bool],
    cache: ExportInputCache | None = None,
) -> dict[int, str]:
    """Regenerate trees whose stored XML leaves out active objects, retaining stored node text."""
    result: dict[int, str] = {}
    for device_id, stored, com_objects in rows:
        if not com_objects or tree_covers(stored, com_objects):
            continue
        device = lookup(device_id)
        if device is None or device.app is None:
            continue
        key, saved = (
            cache.read(device) if cache is not None else (None, CachedDeviceInputs())
        )
        if "tree" in saved:
            if (tree := saved["tree"]) is not None:
                result[device_id] = tree
            continue
        resident = device.evaluated
        tree = None
        try:
            ui = device.dynamic_ui
            if ui is not None:
                tree = group_object_tree_xml(ui.group_object_tree(), stored)
        finally:
            if not resident and not retain_evaluator(device_id):
                device.release_dynamic_ui()
            # Drop the reference before considering the next device.
            ui = None
        if tree is not None:
            result[device_id] = tree
        if cache is not None:
            saved["tree"] = tree
            cache.put(device, key, saved)
    return result


def evaluate_export_inputs(
    rows: Callable[[], Iterable[TreeRow]],
    devices: Callable[[], Iterable[ExportDevice]],
    lookup: Callable[[int], ExportDevice | None],
    retain_evaluator: Callable[[int], bool],
    *,
    trees_first: bool = False,
    cache: ExportInputCache | None = None,
) -> ExportInputs:
    """Capture each set of evaluated export inputs once in the caller's evaluation order."""
    if trees_first:
        trees = group_object_trees(rows(), lookup, retain_evaluator, cache)
        return ExportInputs(trees, module_arguments(devices(), cache))
    arguments = module_arguments(devices(), cache)
    return ExportInputs(
        group_object_trees(rows(), lookup, retain_evaluator, cache), arguments
    )
