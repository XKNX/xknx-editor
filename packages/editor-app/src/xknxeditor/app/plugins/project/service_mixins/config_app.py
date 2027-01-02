"""A manufacturer app edits one device. Try the same transaction on a private copy first."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.concurrency import raise_on_refusal
from xknxeditor.app.plugin_providers import (
    NativeObjectEditValidator,
    fixed_priority,
    provider_for,
)
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.events import COM_OBJECT_PRIORITIES
from xknxeditor.proj.core.identity import qualified_com_object_ref
from xknxeditor.proj.core.knxproj_export import relidref
from xknxeditor.proj.core.service import BinaryDataEntry

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.project_model import ProjectModelSnapshot
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj.core.knxproj_import import ObjectOverrides


type Stamp = tuple[str, int, int, tuple[int, str]]
type ObjectKey = tuple[str, str | None]


def object_dpts(value: str | None) -> str | None:
    return (
        " ".join(
            normalize_datapoint_type(token) or "" for token in (value or "").split()
        )
        or None
    )


class ConfigRefusal(RuntimeError):
    """A safe reason code for the preview report."""


@dataclass(frozen=True)
class Module:
    ref: str
    repeat: str
    arguments: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ObjectEdit:
    overrides: ObjectOverrides
    links: tuple[int, ...]


@dataclass(frozen=True)
class ConfigEdit:
    node: int
    application: str
    parameters: dict[str, str | None] = field(
        default_factory=dict[str, str | None], repr=False
    )
    modules: dict[str, Module | None] = field(
        default_factory=dict[str, Module | None], repr=False
    )
    binary: dict[str, BinaryDataEntry | None] = field(
        default_factory=dict[str, BinaryDataEntry | None], repr=False
    )
    objects: dict[ObjectKey, ObjectEdit] = field(
        default_factory=dict[ObjectKey, ObjectEdit], repr=False
    )
    name: str | None = None
    description: str | None = None
    comment: str | None = None


@dataclass(frozen=True)
class VerifiedEdit:
    edit: ConfigEdit
    stamp: Stamp


def preview_config_app_result(
    snapshot: ProjectModelSnapshot,
    busy: dict[int | None, str],
    cancel: Event,
    edit: ConfigEdit,
    stamp: Stamp,
    verify: Callable[[ProjectService], None],
) -> VerifiedEdit:
    def attempt(project: ProjectService) -> None:
        project.apply_config_app_result(VerifiedEdit(edit, project.config_app_stamp()))
        verify(project)

    _, diff = snapshot.settled(cancel).preview_edits(cancel, attempt, busy)
    # The project diff already excludes derived download flags and timestamps.
    for section in diff.sections:
        if any(
            entry.element != ("device", edit.node) or entry.kind != "changed"
            for entry in section
        ):
            raise ValueError("Preview changed another project element")
    return VerifiedEdit(edit, stamp)


class ConfigAppMixin(Declared):
    def config_app_stamp(self) -> Stamp:
        return (
            self.project_revision,
            self.generation,
            self.revision,
            self.model_catalog_stamp,
        )

    def apply_config_app_result(self, result: VerifiedEdit) -> None:
        edit = result.edit

        def apply() -> bool:
            self.require_unchanged()
            if self._pid is None or result.stamp != self.config_app_stamp():
                raise ValueError("Project changed")
            device = self.find_device_by_node_id(edit.node)
            if (
                device is None
                or device.app is None
                or device.app.id != edit.application
                or self._edit_blocked(edit.node)
            ):
                raise ValueError("Device unavailable")
            with self.whole_copy():
                self._write_configuration(self._pid, device, edit)
            return True

        with self._io_lock:
            if self._pid is None or result.stamp != self.config_app_stamp():
                raise ValueError("Project changed")
            token = raise_on_refusal.set(True)
            try:
                if self.as_one_event(apply, label_as="EditDeviceInstances") is not True:
                    raise ValueError("Device edit refused")
            finally:
                raise_on_refusal.reset(token)
                self._bump()

    def _write_configuration(self, pid: str, device: Device, edit: ConfigEdit) -> None:
        node = edit.node
        if edit.name is not None:
            self._svc.set_device_name(pid, node, edit.name)
        if edit.description is not None:
            self._svc.set_device_description(pid, node, edit.description)
        if edit.comment is not None:
            self._svc.set_comment(pid, "device", node, edit.comment)
        reset = [ref for ref, value in edit.parameters.items() if value is None]
        removed: set[ObjectKey] = set()
        expected = None
        if edit.parameters:
            old_active = self.parameter_driven_com_objects(device)
            dyn = device.dynamic_ui
            if dyn is None:
                raise ConfigRefusal("ParameterInstanceRef")
            changes = {
                ref: (device.get_param_value(ref), value)
                for ref, value in edit.parameters.items()
            }
            pending = dict(edit.parameters)
            while pending:
                ready = {
                    ref: value
                    for ref, value in pending.items()
                    if value is None or dyn.has_parameter(ref)
                }
                if not ready:
                    raise ConfigRefusal("ParameterInstanceRef")
                device.apply_param_values(ready)
                for ref in ready:
                    del pending[ref]
            if any(
                value is not None and not dyn.has_parameter(ref)
                for ref, value in edit.parameters.items()
            ):
                raise ConfigRefusal("ParameterInstanceRef")
            expected = self._com_object_target(device, old_active)
            if expected is not None and edit.objects:
                original = self._device_row(node)
                if original is None:
                    raise ValueError("Missing device")
                removed = {
                    (relidref(co.instance_ref_id or co.ref_id), co.channel_id)
                    for co in original.com_objects
                    if qualified_com_object_ref(
                        co.ref_id, co.instance_ref_id or "", edit.application
                    )
                    not in expected
                }
            self._persist_param_changes(device, changes, old_active, label="")
        row = self._device_row(node)
        if row is None:
            raise ValueError("Missing device")
        if edit.modules or reset:
            existing = {relidref(m.instance_id): m for m in row.module_instances}
            if len(existing) != len(row.module_instances):
                raise ValueError("Ambiguous modules")
            remove = [
                existing[key].instance_id for key in edit.modules if key in existing
            ]
            modules: list[dict[str, Any]] = []
            for key, module in edit.modules.items():
                if module is None:
                    continue
                old = existing.get(key)
                modules.append(
                    dict(
                        instance_id=old.instance_id if old else key,
                        ref_id=old.ref_id if old else module.ref.split("_")[0],
                        repeat_index=module.repeat,
                        arguments=[
                            dict(ref_id=r, value=v) for r, v in module.arguments
                        ],
                    )
                )
            self._svc.edit_device_instances(pid, node, reset, remove, modules)
        if edit.binary:
            self._svc.copy_device_binary_data(
                pid,
                node,
                [entry for entry in edit.binary.values() if entry is not None],
                remove=[name for name, entry in edit.binary.items() if entry is None],
            )
        if edit.modules or reset or edit.binary:
            self._bump_device(node)
        if expected is not None:
            final = self._device_row(node)
            if (
                final is None
                or {
                    qualified_com_object_ref(
                        co.ref_id, co.instance_ref_id or "", edit.application
                    )
                    for co in final.com_objects
                }
                != expected
            ):
                raise ConfigRefusal("ComObjectInstanceRef")
        if edit.objects:
            self._write_objects(pid, edit, removed)

    def _write_objects(
        self, pid: str, edit: ConfigEdit, removed: set[ObjectKey]
    ) -> None:
        from xknxeditor.proj.core.knxproj_import import ObjectOverrides

        device = self.find_device_by_node_id(edit.node)
        row = self._device_row(edit.node)
        if device is None or row is None:
            raise ValueError("Missing device")
        objects = {
            (relidref(co.instance_ref_id or co.ref_id), co.channel_id): co
            for co in row.com_objects
        }
        if len(objects) != len(row.com_objects):
            raise ValueError("Ambiguous group objects")
        provider = provider_for(device)
        fields: dict[int, dict[str, Any]] = {}
        links: dict[int, tuple[int, ...]] = {}
        for key, change in edit.objects.items():
            co = objects.get(key)
            if co is None:
                if key in removed and change == ObjectEdit(ObjectOverrides(), ()):
                    continue
                raise ConfigRefusal("ComObjectInstanceRef")
            obj = change.overrides
            if obj.priority is not None and (
                obj.priority not in COM_OBJECT_PRIORITIES
                or fixed_priority(device) not in (None, obj.priority)
            ):
                raise ValueError("Invalid priority")
            wanted: dict[str, Any] = dict(
                text_override=obj.text,
                function_text_override=obj.function_text,
                description_override=obj.description,
                priority=obj.priority,
                datapoint_type_override=object_dpts(obj.datapoint_type),
            )
            for flag in (
                "communication",
                "read",
                "write",
                "transmit",
                "update",
                "read_on_init",
            ):
                column = flag + "_flag"
                value = getattr(obj, column)
                if value != getattr(co, column + "_override"):
                    wanted[column] = wanted[column + "_override"] = value
            changed = {k: v for k, v in wanted.items() if getattr(co, k) != v}
            if changed:
                if provider is not None and hasattr(provider, "validate_object_edit"):
                    cast(NativeObjectEditValidator, provider).validate_object_edit(
                        device, changed
                    )
                fields[co.id] = changed
            links[co.id] = change.links
        if fields:
            self._svc.rebind_object_fields(pid, edit.node, fields)
            self._bump_device(edit.node)
        for co_id, addresses in links.items():
            old = {
                link.group_address_id: link
                for link in self._svc.com_object_links(pid, co_id)
            }
            for ga, link in old.items():
                if ga not in addresses:
                    self.unlink_com_object_from_ga(link.id, co_id)
            for i, ga in enumerate(addresses):
                if ga not in old:
                    with self._svc.address_for_link(pid, ga, co_id) as address:
                        if address is None or self._dpt_to_derive_on_link(
                            co_id, address
                        ):
                            raise ValueError("Link would change a group address")
                    if self.link_com_object_to_ga(co_id, ga, is_sending=i == 0) is None:
                        raise ValueError("Link refused")
            if addresses and not self.set_com_object_sending(co_id, addresses[0]):
                raise ValueError("Sending link refused")
            actual = self._svc.com_object_links(pid, co_id)
            if {a.group_address_id for a in actual} != set(addresses) or [
                a.group_address_id for a in actual if a.is_sending
            ] != list(addresses[:1]):
                raise ValueError("Links not reproduced")
