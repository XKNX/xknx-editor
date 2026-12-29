from typing import TYPE_CHECKING

from xknxeditor.app.device import (
    Device,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared

if TYPE_CHECKING:
    from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import Edit as E64Edit
    from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import Format
    from xknxeditor.app.siemens_dali2_assignments import (
        AssignmentAction,
        SensorKind,
        SiemensDali2LineAssignments,
    )
    from xknxeditor.dali.report import DiagnosticReport


class DaliMixin(Declared):
    def persist_dali_backup(
        self,
        device: Device,
        name: str,
        data: bytes,
        *,
        label: str | None = None,
        strict: bool = False,
    ) -> None:
        """Persist a DALI DCA backup blob into the device's ``BinaryData`` as one undo step.

        ``name`` is the BinaryData entry name (e.g. ``DaliGC16-Backup-Store``); ``data`` the
        raw UTF-16 XML. Refreshes the device so a later read sees the new blob, then bumps the
        revision. Where the application keeps a copy of a changed field in a parameter (the
        Eelectron gateway: descriptions, an ECG's group and type, template modes), the parameter
        is set in the same step. A value the parameter does not take raises ``ValueError`` and
        stores nothing when ``strict`` (an edit by the user); otherwise the blob is stored
        without that parameter and a warning is logged, because the blob then records what a
        run on the bus has already done to the gateway.
        """
        from xknxeditor.app.plugin_blob_readers.dali_backup import gc16
        from xknxeditor.app.plugin_params import is_blob_read_only

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            if strict and is_blob_read_only(current):
                raise ValueError(
                    "saved DALI configuration is read-only for this gateway"
                )
            edits = gc16.parameter_edits(
                current, name, self.device_binary_data(current, name), data
            )
            self._persist_dali_backup(current, name, data, edits, label, strict)

    def edit_dali_backup(
        self, device: Device, name: str, expected: bytes, ref_id: str, value: str
    ) -> None:
        """Edit the current GC16 backup with its parameter mirrors in the same step."""
        from copy import deepcopy

        from xknxeditor.app.plugin_blob_readers.dali_backup import (
            apply_edit,
            gc16,
            parse_device,
        )
        from xknxeditor.app.plugin_params import is_blob_read_only

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if current is None or self.device_binary_data(current, name) != expected:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            if is_blob_read_only(current):
                raise ValueError(
                    "saved DALI configuration is read-only for this gateway"
                )
            before = parse_device(expected)
            if before is None:
                raise ValueError("payload is not a DALI backup blob")
            updated = deepcopy(before)
            channel = gc16.channel_of(name)
            types = (
                self.dali_color_types(current, channel) if channel is not None else None
            )
            data = apply_edit(expected, ref_id, value, root=updated, colour_types=types)
            edits = gc16.parameter_edits(current, name, before, data)
            self._persist_dali_backup(current, name, data, edits, None, strict=True)

    def _persist_dali_backup(
        self,
        current: Device,
        name: str,
        data: bytes,
        edits: list[tuple[str, str]],
        label: str | None,
        strict: bool,
    ) -> None:
        if self._edit_blocked(current.node_id):
            return
        if not edits:
            self.persist_device_blob(current, name, data, label=label)
            return
        old_active = self.parameter_driven_com_objects(current)
        try:
            changes = current.change_param_values(
                edits, validate=True, skip_invalid=not strict
            )
            refused = [ref for ref, _ in edits if ref not in changes]
            if refused:
                self._log.warning(
                    "dali backup stored without parameters that do not take its values",
                    device=current.node_id,
                    blob=name,
                    parameters=refused,
                )
            self._persist_param_changes(
                current, changes, old_active, label=label, binary_data={name: data}
            )
        except Exception:
            self._refresh_device(current.node_id)
            raise

    def dali_color_types(self, device: Device, channel: int = 0) -> dict[int, int]:
        """The colour type the parameters give each group and ECG of a DALI channel (from 0), see
        :func:`xknxeditor.app.plugins.recover.dali.color_types`. Kept until the project changes."""
        from xknxeditor.app.plugins.recover.dali import color_types

        return self._plugin_read(
            f"dali_color_types:{channel}", device, lambda: color_types(device, channel)
        )

    def dali_channels(self, device: Device) -> list[int]:
        """The DALI channels (from 0) that :meth:`dali_channel_data` has data for."""
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
        from xknxeditor.app.programming_dali import dali_channel_count

        def read() -> list[int]:
            saved = e64pro.saved_channels(device)
            if not self._starts_dali_data(device):
                return saved
            info = self.get_device_info(device.node_id)
            count = dali_channel_count(info.order_number if info is not None else "")
            ui = device.dynamic_ui
            ref = (
                ui.find_parameter_ref("name", "DEV-Number_of_DaliChannels")
                if ui is not None
                else None
            )
            if ref is not None and device.get_param_value(ref) == "2":
                count = 2
            return sorted({*saved, *range(count)})

        return self._plugin_read("dali_channels", device, read)

    @staticmethod
    def _starts_dali_data(device: Device) -> bool:
        """Whether a channel of ``device`` can be planned before the project has data of it."""
        from xknxeditor.dali.profiles import is_read_only, profile_for

        app_id = device.app.id if device.app is not None else None
        profile = profile_for(app_id)
        return profile is not None and profile.gc16 and not is_read_only(app_id)

    def dali_channel_data(
        self, device: Device, channel: int = 0
    ) -> "tuple[str, bytes, Format, bool] | None":
        """The data :meth:`edit_e64pro` edits for a DALI channel (from 0): the name of its entry,
        the data, its format, and whether the project has it saved. A gateway with one backup per
        channel has data to start with before that, which the first edit saves."""
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro, gc16
        from xknxeditor.dali.backup_store import backup_store_name
        from xknxeditor.dali.profiles import profile_for

        entry = e64pro.channel_backup(device, channel)
        if entry is not None:
            return (*entry, True)
        name = backup_store_name(channel)
        profile = profile_for(device.app.id if device.app is not None else None)
        if profile is None or channel not in self.dali_channels(device):
            return None

        def new() -> bytes:
            metadata = self.get_project_metadata()
            return gc16.new_backup(
                device,
                channel,
                metadata.name if metadata is not None else "",
                profile.blob_version,
            )

        data = self._plugin_read(f"dali_new_backup:{channel}", device, new)
        return name, data, e64pro.GC16, False

    def edit_e64pro(
        self,
        device: Device,
        expected: bytes,
        edit: "E64Edit | list[E64Edit]",
        channel: int = 0,
    ) -> bytes:
        """Store offline DCA edits of a DALI channel (from 0) as one undo step against the
        expected revision, see :meth:`dali_channel_data`."""
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro, gc16
        from xknxeditor.app.plugin_params import is_blob_read_only

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            entry = (
                self.dali_channel_data(current, channel)
                if current is not None
                else None
            )
            if current is None or entry is None or entry[1] != expected:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            if is_blob_read_only(current):
                raise ValueError(S.E64_UNSUPPORTED_OPERATION)
            name, data, fmt, _ = entry
            operations = edit if isinstance(edit, list) else (edit,)
            if fmt is not e64pro.E64PRO:
                types = self.dali_color_types(current, channel)
                for operation in operations:
                    data = e64pro.apply(data, operation, fmt, types)
                if data == expected:
                    return data  # nothing to save, also where nothing is saved yet
                edits = gc16.parameter_edits(current, name, expected, data)
                self._persist_dali_backup(
                    current, name, data, edits, S.E64_HISTORY_EDIT, strict=True
                )
                return data
            for operation in operations:
                data = e64pro.apply(data, operation)
            self._persist_e64pro(
                current,
                expected,
                data,
                S.E64_HISTORY_EDIT,
                imported_templates=frozenset(
                    op.slot
                    for op in operations
                    if op.action == "import" and op.section == "templates"
                ),
            )
            return data

    def import_e64pro(
        self, device: Device, expected: bytes | None, data: bytes
    ) -> bytes:
        """Replace the offline DCA configuration in one undo step."""
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
        from xknxeditor.app.plugin_params import is_blob_read_only

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if self._pid is None or current is None or not e64pro.supports(current):
                raise ValueError(S.E64_INVALID_SELECTION)
            if is_blob_read_only(current):
                raise ValueError(S.E64_UNSUPPORTED_OPERATION)
            entry = e64pro.backup(current)
            if (entry[1] if entry else None) != expected:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            data = e64pro.import_configuration(
                data, current.individual_address or "", self._project_name_for_keyring()
            )
            self._persist_e64pro(
                current, expected, data, S.E64_HISTORY_IMPORT, imported=True
            )
            return data

    def apply_e64pro_readback(
        self, device: Device, expected: bytes, data: bytes
    ) -> None:
        """Save verified gateway readback with parameter mirrors in one undo step."""
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
        from xknxeditor.app.plugin_params import is_blob_read_only

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            entry = e64pro.backup(current) if current is not None else None
            if current is None or entry is None or entry[1] != expected:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            if is_blob_read_only(current):
                raise ValueError(S.E64_UNSUPPORTED_OPERATION)
            e64pro.document(data)
            self._persist_e64pro(current, expected, data, S.DALI_PERSIST_LABEL)

    def _persist_e64pro(
        self,
        device: Device,
        before: bytes | None,
        data: bytes,
        label: str,
        *,
        imported: bool = False,
        imported_templates: frozenset[str] = frozenset(),
    ) -> None:
        if self._edit_blocked(device.node_id):
            return
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro

        edits = e64pro.description_parameters(
            device, None if imported else before, data
        )
        mode_edits = e64pro.template_mode_parameters(
            device,
            None if imported else before,
            data,
            imported_slots=imported_templates,
        )
        if not edits and not mode_edits:
            self.persist_device_blob(device, e64pro.BACKUP_NAME, data, label=label)
            return
        old_active = self.parameter_driven_com_objects(device)
        try:
            changes = device.change_param_values(edits, validate=True) if edits else {}
            changes.update(
                {ref: (device.get_param_value(ref), value) for ref, value in mode_edits}
            )
            device.apply_param_values(dict(mode_edits))
            for ref, change in device.recalculate_params(
                ref for ref, _ in mode_edits
            ).items():
                changes[ref] = (changes.get(ref, change)[0], change[1])
            self._persist_param_changes(
                device,
                changes,
                old_active,
                label=label,
                binary_data={e64pro.BACKUP_NAME: data},
            )
        except Exception:
            self._refresh_device(device.node_id)
            raise

    def export_e64pro(self, device: Device) -> bytes:
        """Export the current offline DCA configuration as standalone device XML."""
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            entry = e64pro.backup(current) if current is not None else None
            if entry is None:
                raise ValueError(S.E64_INVALID_CONFIGURATION)
            return e64pro.export_configuration(entry[1])

    def store_dali_report(
        self, device: Device, channel: int, generation: int, report: "DiagnosticReport"
    ) -> None:
        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if (
                generation != self.generation
                or current is None
                or current.individual_address != device.individual_address
                or current.app is None
                or device.app is None
                or current.app.id != device.app.id
            ):
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            self._dali_reports[device.node_id, channel] = (
                current.individual_address or "",
                current.app.id,
                report,
            )

    def dali_report(
        self, device: Device, channel: int = 0
    ) -> "DiagnosticReport | None":
        with self._io_lock:
            cached = self._dali_reports.get((device.node_id, channel))
            if (
                cached is None
                or device.app is None
                or cached[:2] != (device.individual_address or "", device.app.id)
            ):
                return None
            return cached[2]

    def persist_device_blob(
        self,
        device: Device,
        name: str,
        data: bytes,
        *,
        label: str | None = None,
    ) -> None:
        """Upsert a device ``BinaryData`` entry (by ``name``) as one undo step, then refresh.

        Generic vendor-blob persistence: a DALI DCA backup, a triton LCD display config, etc. A
        later ``.knxproj`` export carries whatever is stored here.
        """
        if self._edit_blocked(device.node_id):
            return
        if self._pid is None:
            return
        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            if self.device_binary_data(current, name) == data:
                return
            previous = next(
                (entry for entry in current.binary_data if entry.name == name), None
            )
            self._svc.upsert_device_binary_data(
                self._pid,
                device.node_id,
                name,
                data,
                label=label,
                ref_id=previous.ref_id if previous else "",
                do_not_copy=previous.do_not_copy if previous else False,
            )
        self._refresh_device(device.node_id)
        self._bump(structural=False)

    def siemens_dali2_assignments(
        self, device: Device, line: int = 0
    ) -> "SiemensDali2LineAssignments":
        """Read saved Siemens DALI-2 channel assignments and cached discovery data."""
        from xknxeditor.app.siemens_dali2_assignments import (
            BLOB_NAME,
            read_assignments,
        )

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            blob = self.device_binary_data(current, BLOB_NAME)
            return read_assignments(current, line, blob=blob)

    def edit_siemens_dali2_assignment(
        self,
        device: Device,
        action: "AssignmentAction",
        *,
        line: int = 0,
        short_address: int,
        channel: int | None = None,
        random_address: int | None = None,
        kind: "SensorKind | None" = None,
        instance_number: int | None = None,
        resolution: int | None = None,
    ) -> "SiemensDali2LineAssignments":
        """Assign or unassign a Siemens DALI-2 ECG or input instance in one undo step."""
        from xknxeditor.app.siemens_dali2_assignments import (
            BLOB_NAME,
            plan_assign_ecg,
            plan_assign_sensor,
            plan_unassign_ecg,
            plan_unassign_sensor,
            read_assignments,
        )

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if self._pid is None or current is None:
                raise ValueError("Device not found in open project")
            if self._edit_blocked(current.node_id):
                return read_assignments(
                    current, line, blob=self.device_binary_data(current, BLOB_NAME)
                )
            blob = self.device_binary_data(current, BLOB_NAME)
            if action == "assign_ecg":
                if channel is None:
                    raise ValueError("channel is required for assign_ecg")
                if (
                    kind is not None
                    or instance_number is not None
                    or resolution is not None
                ):
                    raise ValueError(
                        "kind, instance_number and resolution only apply to sensors"
                    )
                plan = plan_assign_ecg(
                    current,
                    line=line,
                    short_address=short_address,
                    channel=channel,
                    random_address=random_address,
                    blob=blob,
                )
            elif action == "unassign_ecg":
                if any(
                    v is not None
                    for v in (
                        channel,
                        random_address,
                        kind,
                        instance_number,
                        resolution,
                    )
                ):
                    raise ValueError("unassign_ecg only takes line and short_address")
                plan = plan_unassign_ecg(
                    current, line=line, short_address=short_address, blob=blob
                )
            elif action == "assign_sensor":
                if kind is None:
                    raise ValueError("kind is required for assign_sensor")
                if instance_number is None:
                    raise ValueError("instance_number is required for assign_sensor")
                if channel is None:
                    raise ValueError("channel is required for assign_sensor")
                plan = plan_assign_sensor(
                    current,
                    line=line,
                    kind=kind,
                    short_address=short_address,
                    instance_number=instance_number,
                    channel=channel,
                    random_address=random_address,
                    resolution=resolution,
                    blob=blob,
                )
            elif action == "unassign_sensor":
                if instance_number is None:
                    raise ValueError("instance_number is required for unassign_sensor")
                if any(v is not None for v in (channel, random_address, resolution)):
                    raise ValueError(
                        "unassign_sensor only takes line, short_address, instance_number and optional kind"
                    )
                plan = plan_unassign_sensor(
                    current,
                    line=line,
                    short_address=short_address,
                    instance_number=instance_number,
                    kind=kind,
                    blob=blob,
                )
            else:
                raise ValueError(
                    "action must be 'assign_ecg', 'unassign_ecg', 'assign_sensor' or 'unassign_sensor'"
                )
            if plan.edits or plan.binary_data is not None:
                old_active = self.parameter_driven_com_objects(current)
                changes: dict[str, tuple[str | None, str | None]] = {}
                try:
                    if plan.edits:
                        changes = current.change_param_values(
                            plan.edits, validate=False
                        )
                    self._persist_param_changes(
                        current,
                        changes,
                        old_active,
                        label=S.SIEMENS_DALI2_EDIT_LABEL,
                        binary_data=(
                            {BLOB_NAME: plan.binary_data}
                            if plan.binary_data is not None
                            else None
                        ),
                    )
                except Exception:
                    if changes:
                        current.apply_param_values(
                            {ref: old for ref, (old, _) in changes.items()}
                        )
                    self._refresh_device(current.node_id)
                    raise
            refreshed = self.find_device_by_node_id(current.node_id) or current
            return read_assignments(
                refreshed, line, blob=self.device_binary_data(refreshed, BLOB_NAME)
            )
