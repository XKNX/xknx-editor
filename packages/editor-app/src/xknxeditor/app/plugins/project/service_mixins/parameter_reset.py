"""Setting all parameters of a device back to those of a device added new from its product."""

from __future__ import annotations

import functools
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xknxeditor.app.concurrency import io_guarded
from xknxeditor.app.device import Device, device_label
from xknxeditor.app.plugins.project.application_update import application_ref
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.device_compute import (
    _module_instance_changes,
    _without_objects_of,
)
from xknxeditor.app.plugins.project.service_mixins.devices import _stored_values
from xknxeditor.app.plugins.project.service_mixins.plugin_config import (
    _qualified_com_object_ref,
)
from xknxeditor.app.plugins.project.service_mixins.views import RemovedLink
from xknxeditor.namespaces.ids import unpadded_id
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
    ParameterTypeTypeText,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.proj.models import Device as DeviceRow
    from xknxeditor.proj.models import Parameter as ParameterRow

__all__ = ["ParameterReset", "ParameterResetMixin", "ResetRefusal"]


class ResetRefusal(Enum):
    """Why the parameters of a device cannot be reset."""

    NO_PRODUCT_DATA = "no_product_data"
    NO_PARAMETERS = "no_parameters"
    # Set up in pages of its own, or through a manufacturer's tool.
    OWN_PAGES = "own_pages"
    # Holds data of a configuration plug-in, which a reset would leave as it is.
    PLUGIN_DATA = "plugin_data"
    UNCHANGED = "unchanged"

    @property
    def text(self) -> str:
        """The reason in the current language."""
        match self:
            case ResetRefusal.NO_PRODUCT_DATA:
                return S.DEVICE_PRODUCT_DATA_MISSING
            case ResetRefusal.NO_PARAMETERS:
                return S.RESET_PARAMETERS_NONE
            case ResetRefusal.OWN_PAGES:
                return S.RESET_PARAMETERS_OWN_PAGES
            case ResetRefusal.PLUGIN_DATA:
                return S.RESET_PARAMETERS_PLUGIN_DATA
            case ResetRefusal.UNCHANGED:
                return S.RESET_PARAMETERS_UNCHANGED


@dataclass(frozen=True)
class ParameterReset:
    """What resetting all parameters of a device changes: how many parameters get another value,
    how many of these are texts the user can enter, and the group address links that go with
    their group objects. ``refusal``: why it cannot be done (nothing else is set then). Without
    a refusal and without parameters it is not known now: another thread holds the project."""

    parameters: int = 0
    texts: int = 0
    links: tuple[RemovedLink, ...] = ()
    refusal: ResetRefusal | None = None


@dataclass(frozen=True)
class _NewDevice:
    """A device added new from the application: its evaluated parameters, the values it stores
    (its initial texts and what its calculations write), its module instances and its group
    objects."""

    device: Device
    ui: DynamicUI
    values: list[tuple[str, str]]
    com_objects: set[str]


@dataclass(frozen=True)
class _Plan:
    """What a reset stores (see ``reset_device_parameters`` of the core service)."""

    values: list[tuple[str, str]]
    com_objects: set[str] | None
    module_instances: list[tuple[str, str]]
    ended_instances: list[str]


def _is_text_field(ref_id: str, indexer: ApplicationIndexer) -> bool:
    """Whether the parameter is a text the user can edit, not one only the application sets."""
    ref = indexer.parameter_refs.get(ref_id)
    if ref is None or not isinstance(indexer.type_of(ref_id), ParameterTypeTypeText):
        return False
    access = ref.access or indexer.parameters[ref.ref_id].access
    return access is Access.READ_WRITE


def _changed_parameters(
    current: DynamicUI, new: DynamicUI, rows: Iterable[ParameterRow]
) -> tuple[int, int]:
    """How many parameters of a device have another value than in the ``new`` device, hidden ones
    too, and how many of them are texts the user can enter. Those stored (``rows``) of a module
    instance the device does not have now count as well: they would come back with it."""
    now = {unpadded_id(ref): ref for ref in current.parameter_ref_ids()}
    then = {unpadded_id(ref): ref for ref in new.parameter_ref_ids()}
    stored = {unpadded_id(row.ref_id): row for row in rows}
    changed = texts = 0
    for key in {**now, **stored}:
        if (ref := now.get(key)) is not None:
            value = current.get_value(ref)
        else:
            value = stored[key].value
        if (new_ref := then.get(key)) is not None:
            local = new.local_ref_id(new_ref)
            default = new.get_value(new_ref)
        elif ref is not None:
            # Of a module instance the new device does not have.
            local = current.local_ref_id(ref)
            default = current.argument_value(ref)
            if default is None:
                default = current.indexer.default_value(local)
        else:
            local = application_ref(stored[key].ref_id, new.indexer)
            default = new.indexer.default_value(local)
        if new.same_value(local, value, default):
            continue
        changed += 1
        if value and _is_text_field(local, new.indexer):
            texts += 1
    return changed, texts


class ParameterResetMixin(Declared):
    @io_guarded(lambda: ParameterReset())
    def parameter_reset(self, node_id: int) -> ParameterReset:
        """What :meth:`reset_parameters` would change on a device, changing nothing. Cached (see
        _device_read): the menu and the question ask every frame."""
        return self._device_read(
            "parameter_reset", node_id, lambda: self._plan_reset(node_id)[0]
        )

    def reset_parameters(self, node_id: int) -> ParameterReset | None:
        """Give every parameter of a device the value it has in a device added new from the same
        product, also the hidden and calculated ones and those of modules, as one undo step. The
        group objects that are still there keep their links and settings. Returns what changed,
        ``None`` when the device cannot be edited now (the user is told why). Raises
        ``ValueError`` with the reason when its parameters cannot be reset."""
        with self._io_lock:
            if self._pid is None or self._edit_blocked(node_id):
                return None
            reset, plan = self._plan_reset(node_id)
            if node_id in self.calculated_devices():
                # What evaluating the device changed is stored before the step, not after it.
                self._store_calculated()
                reset, plan = self._plan_reset(node_id)
            if reset.refusal is not None:
                raise ValueError(reset.refusal.text)
            device = self.find_device_by_node_id(node_id)
            assert plan is not None and device is not None and device.app is not None
            step = functools.partial(
                self._svc.reset_device_parameters,
                self._pid,
                node_id,
                plan.values,
                com_object_target=None
                if plan.com_objects is None
                else sorted(plan.com_objects),
                app_program_id=device.app.id,
                module_instances=plan.module_instances,
                removed_module_instances=plan.ended_instances,
                target=" ".join(device_label(device).split()),
            )
            # A group object that goes takes its links with it, also from the tables of others.
            if self._step_blocked(step):
                return None
            with self.noticing_outgrown():
                step()
            self._report_removed_links(device, list(reset.links))
            # Entered for the values before: not submitted again.
            self._forget_rejected_inputs({node_id})
            self._refresh_device(node_id)
            self._bump(structural=False)
            self._log.info(
                "device parameters reset",
                device=node_id,
                parameters=reset.parameters,
                links=len(reset.links),
            )
            return reset

    def _plan_reset(self, node_id: int) -> tuple[ParameterReset, _Plan | None]:
        device = self.find_device_by_node_id(node_id)
        row = self._device_row(node_id)
        if (refusal := self._reset_refusal(device, row)) is not None:
            return ParameterReset(refusal=refusal), None
        assert device is not None and device.app is not None and row is not None
        try:
            current = device.dynamic_ui
            new = self._new_device(device)
        except Exception as exc:
            # The catalog lists the application, but its file is missing or damaged.
            self._log.warning(
                "parameters cannot be reset",
                device=node_id,
                error=f"{type(exc).__name__}: {exc}",
            )
            return ParameterReset(refusal=ResetRefusal.NO_PRODUCT_DATA), None
        if current is None or new is None:
            return ParameterReset(refusal=ResetRefusal.NO_PARAMETERS), None
        parameters, texts = _changed_parameters(current, new.ui, row.parameters)
        if not parameters:
            return ParameterReset(refusal=ResetRefusal.UNCHANGED), None
        app_id = device.app.id
        now = {_qualified_com_object_ref(co, app_id): co for co in row.com_objects}
        lost = [
            co for ref, co in now.items() if ref not in new.com_objects and co.links
        ]
        instances, ended = _module_instance_changes(
            new.device, app_id, [mi.instance_id for mi in row.module_instances]
        )
        plan = _Plan(
            [*new.values, *self._labelled_values(row, new)],
            None if new.com_objects == now.keys() else new.com_objects,
            instances,
            ended,
        )
        links = tuple(self._links_of_objects(device, lost))
        return ParameterReset(parameters, texts, links), plan

    def _reset_refusal(
        self, device: Device | None, row: DeviceRow | None
    ) -> ResetRefusal | None:
        if device is None or row is None:
            return ResetRefusal.NO_PRODUCT_DATA
        if device.app is None:
            return ResetRefusal.NO_PARAMETERS
        if self.manufacturer_tool(device).tab is not None:
            return ResetRefusal.OWN_PAGES
        if row.binary_data or row.addin_data:
            return ResetRefusal.PLUGIN_DATA
        return None

    def _new_device(self, device: Device) -> _NewDevice | None:
        """A device added new from the application of ``device``, with what its first calculation
        makes of it (see Device.calculate_anew)."""
        assert device.app is not None
        new = self._initial_device(device.name, device.app, None)
        new.project_code_page = device.project_code_page
        ui = new.dynamic_ui
        if ui is None:
            return None
        com_objects = {co.id for co in new.com_objects}
        instances = [instance_id for instance_id, _ in new.get_module_instances()]
        before = new.active_parameter_driven_com_object_ref_ids()
        changes = ui.calculate_anew()
        values = [
            (ref, value)
            for ref, (old, value) in changes.items()
            if value is not None and value != old
        ]
        if values:
            _, ended = _module_instance_changes(new, device.app.id, instances)
            target = _without_objects_of(
                new,
                self._com_object_target(new, before, com_objects),
                ended,
                device.app.id,
                com_objects,
            )
            com_objects = com_objects if target is None else target
        # What a calculation writes into a text counts, not the text it started with.
        stored = {**dict(_stored_values(new)), **dict(values)}
        return _NewDevice(new, ui, list(stored.items()), com_objects)

    @staticmethod
    def _labelled_values(row: DeviceRow, new: _NewDevice) -> list[tuple[str, str]]:
        """The parameters with a label of their own or released for the customer, with their new
        values: only a stored value can keep these."""
        refs = {unpadded_id(ref): ref for ref in new.ui.parameter_ref_ids()}
        stored = {unpadded_id(ref) for ref, _ in new.values}
        labelled: list[tuple[str, str]] = []
        for parameter in row.parameters:
            key = unpadded_id(parameter.ref_id)
            if key in stored or key not in refs:
                continue
            if parameter.customized_text or parameter.grant_use_by_customer:
                value = new.ui.get_value(refs[key])
                if value is not None:
                    labelled.append((parameter.ref_id, value))
        return labelled
