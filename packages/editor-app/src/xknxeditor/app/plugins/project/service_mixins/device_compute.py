from collections.abc import (
    Callable,
    Collection,
    Iterable,
)
from dataclasses import dataclass
from typing import Any

from xknxeditor.app.device import (
    Device,
)
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.plugin_providers import fixed_priority
from xknxeditor.app.plugins.project.service_mixins.com_objects import (
    _co_instance_ref_from_row,
)
from xknxeditor.app.plugins.project.service_mixins.plugin_config import (
    _qualified_com_object_ref,
)
from xknxeditor.catalog.core.hardware import FactoryData
from xknxeditor.download.tables import GroupTableLimits
from xknxeditor.namespaces.intermediate import (
    ComObjectInstanceRef,
    ParameterInstanceRef,
)
from xknxeditor.prod import Application

__all__ = [
    "_ComObjectOverrides",
    "_DeviceInputs",
    "_Recheck",
    "_compute_device",
    "_instance_refs",
    "_module_instance_changes",
    "_parameter_instance_refs",
    "_without_objects_of",
]


def _parameter_instance_refs(
    parameters: list[tuple[str, str]] | None,
) -> list[ParameterInstanceRef]:
    """Wrap ``(ref_id, value)`` overrides as parameter instance refs for a fresh ``Device``.

    A device built with these resolves its dynamic UI against the given values, so the
    activated (param-driven) com-object set matches the configuration rather than the raw
    application defaults. Empty when there are no overrides (the default set is kept)."""
    if not parameters:
        return []
    return [
        ParameterInstanceRef(ref_id=ref_id, value=value) for ref_id, value in parameters
    ]


def _instance_refs(
    row: Any, app_program_id: str
) -> tuple[list[ParameterInstanceRef], list[Any], list[ComObjectInstanceRef]]:
    """The parameter, module and com-object instance refs a device of ``row`` is built with."""
    from xknxeditor.namespaces.intermediate import ParameterInstanceRef as _PIR
    from xknxeditor.namespaces.intermediate.module_instance_t import (
        ModuleInstance as _MI,
    )

    pirs = [_PIR(ref_id=p.ref_id, value=p.value) for p in row.parameters]
    mis = [_MI(id=mi.instance_id, ref_id=mi.ref_id) for mi in row.module_instances]
    # Every persisted ComObject row is an instantiated object (that is what pins the device's
    # object set against the parser's channel over-activation). Seed one instance ref per row
    # — with its flag overrides where present, else a bare ref — so objects added by a
    # function/mode re-instantiation (default, i.e. all-None, flags) are also counted as
    # instantiated and thus shown/encoded rather than pruned away.
    coirs = [
        _co_instance_ref_from_row(
            co_row, ref_id=_qualified_com_object_ref(co_row, app_program_id)
        )
        or ComObjectInstanceRef(
            ref_id=_qualified_com_object_ref(co_row, app_program_id)
        )
        for co_row in row.com_objects
    ]
    return pirs, mis, coirs


def _module_instance_changes(
    device: Device, app_program_id: str, saved_ids: Iterable[str] | None = None
) -> tuple[list[tuple[str, str]], list[str]]:
    """The device's module instances its saved list lacks (created by a parameter change), and the
    saved ones it no longer has (ended by one), as saved. Saved ids may be relative to the
    application (as an import keeps them), so both are compared qualified. ``saved_ids``: the
    ids the project has saved now (default: those the device was built with)."""

    def qualified(element_id: str) -> str:
        if element_id.startswith(f"{app_program_id}_"):
            return element_id
        return f"{app_program_id}_{element_id}"

    current = device.get_module_instances()
    if saved_ids is None:
        saved_ids = [mi.id for mi in device.module_instances if mi.id]
    saved = {qualified(saved_id): saved_id for saved_id in saved_ids}
    active = {qualified(instance_id) for instance_id, _ in current}
    new = [(i, r) for i, r in current if qualified(i) not in saved]
    ended = [saved_id for key, saved_id in saved.items() if key not in active]
    return new, ended


def _without_objects_of(
    device: Device,
    target: set[str] | None,
    ended_instances: Collection[str],
    app_program_id: str,
    current: set[str] | None = None,
) -> set[str] | None:
    """The com-object set ``target`` (``None``: the device's objects stay as they are) without
    the objects of the module instances a change ended, and of their submodule instances: no
    object of an instance the device no longer has may stay. ``None`` when that leaves the
    device's objects as they are. ``current``: the objects the project has now (default: those
    the device was built with)."""
    if not ended_instances:
        return target
    if current is None:
        current = {co.id for co in device.com_objects}
    prefixes = tuple(
        f"{i if i.startswith(f'{app_program_id}_') else f'{app_program_id}_{i}'}_"
        for i in ended_instances
    )
    kept = {
        ref
        for ref in (current if target is None else target)
        if not ref.startswith(prefixes)
    }
    return None if kept == current else kept


@dataclass(frozen=True)
class _ComObjectOverrides:
    """A device's stored com-object row: its id and per-instance overrides."""

    ref: str
    db_id: int
    text: str | None
    function_text: str | None
    description: str | None
    datapoint_type: str | None
    priority: str | None


@dataclass(frozen=True)
class _DeviceInputs:
    """What a device is evaluated from besides its application, read from the project."""

    node_id: int
    name: str
    product_name: str
    description: str
    individual_address: str
    parameter_instance_refs: list[ParameterInstanceRef]
    module_instances: list[Any]
    com_object_instance_refs: list[ComObjectInstanceRef]
    download_plugin_required: bool
    configuration_app: str | None
    com_objects: tuple[_ComObjectOverrides, ...]
    # Raw plug-in blobs attached to the device row (e.g. the Siemens N141/03 DCA
    # ``BLOB_PARA``). Carried through so :func:`_compute_device` can hand the live
    # SQLAlchemy-mapped rows to the ``Device`` without re-querying; copies of them
    # (``BinaryDataEntry``) for an evaluation on another thread.
    binary_data: tuple[Any, ...] = ()
    # Gives the product's factory image (see Device.factory_image).
    factory_image: Callable[[], FactoryData | None] | None = None
    # Gives the product's second application program (see Device.second_application).
    second_application: Callable[[], Application | None] | None = None
    hardware2program_ref: str | None = None
    plugin_baggage: Callable[[str], bytes | None] | None = None
    order_number: str = ""
    # Gives the project's codepage (see Device.project_code_page).
    project_code_page: Callable[[], str | None] | None = None


def _table_limits(app: Application) -> GroupTableLimits | None:
    from xknxeditor.download.image import group_table_limits

    try:
        return group_table_limits(app)
    except Exception:
        # Product data a download could not use either: the device is shown all the same.
        return None


def _compute_device(
    inputs: _DeviceInputs, app: Application, *, release: bool = True
) -> Device:
    """The device evaluated from ``app``; reads nothing from the project, so it runs on any
    thread. ``release``: drop its evaluator, else the caller does that once it has read what it
    needs."""
    device = Device(
        node_id=inputs.node_id,
        name=inputs.name,
        product_name=inputs.product_name,
        app=app,
        individual_address=inputs.individual_address,
        description=inputs.description,
        parameter_instance_refs=inputs.parameter_instance_refs,
        module_instances=inputs.module_instances,
        com_object_instance_refs=inputs.com_object_instance_refs,
        binary_data=list(inputs.binary_data),
        second_application=inputs.second_application,
        hardware2program_ref=inputs.hardware2program_ref,
        plugin_baggage=inputs.plugin_baggage,
        order_number=inputs.order_number,
    )
    device.download_plugin_required = inputs.download_plugin_required
    device.factory_image = inputs.factory_image
    device.project_code_page = inputs.project_code_page
    device.configuration_app = inputs.configuration_app
    fixed = fixed_priority(device)
    for row in inputs.com_objects:
        co = device.find_com_object(row.ref)
        if co is not None:
            co.db_id = row.db_id
            # Carry the stored per-instance overrides so get_visible_com_objects prefers them
            # over the app default, and reflect them on the display object right away for the
            # panels that read device.com_objects directly.
            co.text_override = row.text
            co.function_text_override = row.function_text
            co.description = row.description or ""
            co.datapoint_type_override = row.datapoint_type
            if row.text:
                co.name = row.text
            if row.function_text:
                co.function_text = row.function_text
            if row.datapoint_type:
                co.dpt = dpt_from_token(row.datapoint_type)
            if priority := fixed or row.priority:
                co.priority = priority
    # Warm the lightweight views the panels read for every device, then drop the heavy
    # per-device DynamicUI evaluator (~15 MB each) — it is rebuilt lazily only when a device
    # is inspected or edited. This keeps memory bounded to the active device.
    device.get_visible_com_objects()
    # While the application is loaded: a device opened from its snapshot does not load it.
    device.table_limits = _table_limits(app)
    if release:
        device.release_dynamic_ui()
    return device


@dataclass
class _Recheck:
    """A device opened from a snapshot that other code made, to be evaluated again."""

    device: Device
    inputs: _DeviceInputs
    # What the device was built from, its application source and the snapshot's data.
    content: tuple[Any, ...]
    source: str
    data: str
    generation: int
