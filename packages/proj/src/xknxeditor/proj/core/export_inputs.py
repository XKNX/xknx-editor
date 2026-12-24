"""Evaluated device inputs shared by the KNX project archive and the project model."""

from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol, TypedDict, cast, get_args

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
EXPORT_INPUTS_VERSION = 2

# Which evaluation of a device a cached entry holds. A device's first evaluation after the
# project opened calculates it anew: every Assign that applies writes its target, also one the
# user set directly. Later evaluations keep the values set directly. "anew" and "kept" are the
# results of each; "any" fits both (calculating the device anew changed nothing).
type Evaluation = Literal["any", "anew", "kept"]


@dataclass(frozen=True, slots=True)
class ExportInputs:
    """Replacements for device rows whose stored trees or module arguments need evaluation, and
    the couplers whose group communication is not up to date although their row has it loaded."""

    group_object_trees: dict[int, str] = field(default_factory=dict[int, str])
    module_arguments: ModuleArguments = field(
        default_factory=dict[int, InstanceArguments]
    )
    # Couplers that hold another filter table than the project has for them now.
    outdated_couplers: frozenset[int] = frozenset()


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
    evaluation: Evaluation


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
        evaluation = data.get("evaluation")
        if evaluation not in get_args(Evaluation.__value__):
            return {}
        result: CachedDeviceInputs = {"evaluation": cast("Evaluation", evaluation)}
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
    """Use versioned project cache rows and collect refreshed inputs for one capture.

    ``anew(device)`` tells whether the device's next evaluation calculates it anew;
    ``settled(device, anew)``, asked while its evaluator is still held, whether that evaluation
    left values a calculation anew would not change (and those that a later one keeps)."""

    def __init__(
        self,
        rows: Mapping[int, tuple[str, str]],
        key: Callable[[ExportDevice], str | None],
        *,
        anew: Callable[[ExportDevice], bool] = lambda _device: False,
        settled: Callable[[ExportDevice, bool], bool] = lambda _device, _anew: True,
    ) -> None:
        self._rows = rows
        self._key = key
        self._anew = anew
        self._settled = settled
        # Whether each device's evaluation in this capture is (or was) a calculation anew.
        self._evaluates_anew: dict[int, bool] = {}
        self._pending: dict[int, tuple[str, CachedDeviceInputs]] = {}

    def read(self, device: ExportDevice) -> tuple[str | None, CachedDeviceInputs]:
        """Return the usable fields for this device and its current cache key."""
        key = self._key(device)
        if key is None:
            return key, {}
        anew = self._evaluates_anew.setdefault(device.node_id, self._anew(device))
        pending = self._pending.get(device.node_id)
        if pending is not None and pending[0] == key:
            return pending[0], pending[1].copy()
        row = self._rows.get(device.node_id)
        if row is None or row[0] != key:
            return key, {}
        inputs = _read_inputs(row[1])
        if inputs.get("evaluation") not in ("any", "anew" if anew else "kept"):
            return key, {}
        return key, inputs

    def put(
        self, device: ExportDevice, key: str | None, inputs: CachedDeviceInputs
    ) -> None:
        """Queue a write only if evaluation left the device's input state current. Called
        after an evaluation, before the device's evaluator is released."""
        if key is None or self._key(device) != key:
            return
        anew = self._evaluates_anew.get(device.node_id, False)
        evaluation: Evaluation = (
            "any" if self._settled(device, anew) else "anew" if anew else "kept"
        )
        # Fields read from the cache fit this evaluation already: the entry keeps the
        # narrower of the two.
        if inputs.get("evaluation", "any") == "any":
            inputs["evaluation"] = evaluation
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


def _device_inputs(
    device: ExportDevice,
    row: TreeRow | None,
    retain_evaluator: Callable[[int], bool],
    cache: ExportInputCache | None = None,
    *,
    with_arguments: bool = True,
) -> CachedDeviceInputs:
    """The inputs the export may need of ``device``, all from one evaluation: the arguments of
    its module instances, and its tree when the stored one of ``row`` leaves out active
    objects."""
    needs_arguments = with_arguments and bool(
        device.module_instances
        or any(
            "_MI-" in (ref.ref_id or "")
            for ref in (
                *device.parameter_instance_refs,
                *device.com_object_instance_refs,
            )
        )
    )
    stored, com_objects = ("", []) if row is None else row[1:]
    needs_tree = bool(com_objects) and not tree_covers(stored, com_objects)
    if device.app is None or not (needs_arguments or needs_tree):
        return {}
    key, saved = (
        cache.read(device) if cache is not None else (None, CachedDeviceInputs())
    )
    needs_arguments = needs_arguments and "arguments" not in saved
    needs_tree = needs_tree and "tree" not in saved
    if not (needs_arguments or needs_tree):
        return saved
    resident = device.evaluated
    try:
        ui = device.dynamic_ui
        if needs_arguments:
            saved["arguments"] = (
                None if ui is None else device.get_module_instance_arguments()
            )
        if needs_tree:
            saved["tree"] = (
                None
                if ui is None
                else group_object_tree_xml(ui.group_object_tree(), stored)
            )
        if cache is not None:
            cache.put(device, key, saved)
    finally:
        if not resident and not retain_evaluator(device.node_id):
            device.release_dynamic_ui()
    return saved


def module_arguments(devices: Iterable[ExportDevice]) -> ModuleArguments:
    """Evaluate the module instances whose arguments or instance rows the export may need."""
    result: ModuleArguments = {}
    for device in devices:
        inputs = _device_inputs(device, None, lambda _: False)
        if (arguments := inputs.get("arguments")) is not None:
            result[device.node_id] = arguments
    return result


def group_object_trees(
    rows: Iterable[TreeRow],
    lookup: Callable[[int], ExportDevice | None],
    retain_evaluator: Callable[[int], bool],
) -> dict[int, str]:
    """Regenerate trees whose stored XML leaves out active objects, retaining stored node text."""
    result: dict[int, str] = {}
    for row in rows:
        if (device := lookup(row[0])) is None:
            continue
        inputs = _device_inputs(device, row, retain_evaluator, with_arguments=False)
        if (tree := inputs.get("tree")) is not None:
            result[row[0]] = tree
    return result


def evaluate_export_inputs[D: ExportDevice](
    rows: Callable[[], Iterable[TreeRow]],
    devices: Callable[[], Iterable[D]],
    readable: Callable[[D], ExportDevice | None],
    retain_evaluator: Callable[[int], bool],
    *,
    cache: ExportInputCache | None = None,
) -> ExportInputs:
    """Capture both export inputs of ``devices``, each evaluated once and next to the others of
    its application: only the applications used last stay in memory, so in project order nearly
    every device would load its application again. The results are in the order of ``devices``
    and ``rows``.

    ``readable`` is asked for each device right before its evaluation, and gives the one to
    evaluate for it (``None``: none)."""
    order: list[int] = []
    by_application: dict[int, list[D]] = {}
    for device in devices():
        order.append(device.node_id)
        by_application.setdefault(id(device.app), []).append(device)
    stored = {row[0]: row for row in rows()}
    inputs: dict[int, CachedDeviceInputs] = {}
    for same_application in by_application.values():
        for device in same_application:
            if (source := readable(device)) is not None:
                inputs[device.node_id] = _device_inputs(
                    source, stored.get(device.node_id), retain_evaluator, cache
                )
    return ExportInputs(
        {
            node_id: tree
            for node_id in stored
            if (tree := inputs.get(node_id, {}).get("tree")) is not None
        },
        {
            node_id: arguments
            for node_id in order
            if (arguments := inputs.get(node_id, {}).get("arguments")) is not None
        },
    )
