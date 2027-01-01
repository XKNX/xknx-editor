"""Parameter changes and plug-in collection edits shared by the project window and MCP."""

from collections.abc import Iterable
from typing import TYPE_CHECKING

from xknxeditor.app.device import device_label
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import (
    RemovedLink,
    rejection_text,
)
from xknxeditor.prod.baggage import Baggages

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugin_params import CollectionBinding


# How many removed links the notice after a parameter edit lists.
_REMOVED_LINKS_SHOWN = 5


def removed_links_text(removed: list[RemovedLink]) -> str:
    """The notice with the links a parameter change removed."""
    count = len(removed)
    lines = [S.PARAMETER_REMOVED_LINKS(count).format(count=count)]
    lines += [
        f"{link.group_object}: {link.group_address}"
        for link in removed[:_REMOVED_LINKS_SHOWN]
    ]
    if (more := count - _REMOVED_LINKS_SHOWN) > 0:
        lines.append(S.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
    return "\n".join(lines)


class ParamEdits(BulkEdits):
    def _device_baggages(self, device: "Device") -> Baggages | None:
        return self._api.generic_views.device_baggages(device)

    def add_plugin_collection_item(
        self,
        device: "Device",
        binding: "CollectionBinding",
        type_id: str,
        name: str,
        *,
        raise_on_error: bool = False,
    ) -> None:
        """Generic Add dispatcher. Picks the vendor-specific writer based on the active
        row's ref_id prefix (``siemens_blob:`` for N141/03 today). ``raise_on_error``: raise
        ``ValueError`` with the reason when it is refused."""
        from xknxeditor.app.plugin_blob_readers.siemens_dali.writer import (
            EditError,
            add_item,
        )

        entry = next(
            (
                e
                for e in getattr(device, "binary_data", []) or []
                if e.data and e.name == "BLOB_PARA"
            ),
            None,
        )
        if entry is None:
            reason = S.PLUGIN_CONFIG_MISSING.format(device=device_label(device))
            if raise_on_error:
                raise ValueError(reason)
            self._tell(
                "add collection item: device has no BLOB_PARA",
                reason,
                device=device.individual_address,
            )
            return
        try:
            data = add_item(entry.data, binding, type_id, name)
        except EditError as exc:
            if raise_on_error:
                raise ValueError(exc.reason or str(exc)) from exc
            self._tell(
                "add collection item rejected",
                self._change_refused_text(device, exc),
                device=device.individual_address,
                container=binding.container_tag,
                error=str(exc),
            )
            return
        self._api.project.persist_device_blob(device, entry.name, data)
        self._api.log.info(
            "collection item added",
            plugin="project",
            device=device.individual_address,
            container=binding.container_tag,
            name=name,
            type=type_id,
        )

    def remove_plugin_collection_item(
        self,
        device: "Device",
        binding: "CollectionBinding",
        item_id: str,
        *,
        raise_on_error: bool = False,
    ) -> None:
        from xknxeditor.app.plugin_blob_readers.siemens_dali.writer import (
            EditError,
            remove_item,
        )

        entry = next(
            (
                e
                for e in getattr(device, "binary_data", []) or []
                if e.data and e.name == "BLOB_PARA"
            ),
            None,
        )
        if entry is None:
            reason = S.PLUGIN_CONFIG_MISSING.format(device=device_label(device))
            if raise_on_error:
                raise ValueError(reason)
            self._tell(
                "remove collection item: device has no BLOB_PARA",
                reason,
                device=device.individual_address,
            )
            return
        try:
            data = remove_item(entry.data, binding, item_id)
        except EditError as exc:
            if raise_on_error:
                raise ValueError(exc.reason or str(exc)) from exc
            self._tell(
                "remove collection item rejected",
                self._change_refused_text(device, exc),
                device=device.individual_address,
                container=binding.container_tag,
                item=item_id,
                error=str(exc),
            )
            return
        self._api.project.persist_device_blob(device, entry.name, data)
        self._api.log.info(
            "collection item removed",
            plugin="project",
            device=device.individual_address,
            container=binding.container_tag,
            item=item_id,
        )

    def handle_param_change(
        self,
        device: "Device",
        param_id: str,
        new_value: str,
        *,
        raise_on_error: bool = False,
        tell_removed_links: bool = False,
    ) -> None:
        """Make a parameter edit. ``tell_removed_links``: show a notice with the group address
        links it removed, for an edit in the editor (an MCP client gets them in its result)."""
        # BLOB-backed rows (Siemens N141 DCA plug-in state) take a dedicated write path:
        # locate the DeviceBinaryData entry, call the vendor writer, replace the compressed
        # payload. The standard set_param only knows ParameterRef ids.
        from xknxeditor.app.plugin_providers import handles_parameter

        if handles_parameter(device, param_id):
            try:
                self._api.project.edit_plugin_parameter(device, param_id, new_value)
            except ValueError as exc:
                if raise_on_error:
                    raise
                self._tell(
                    "native edit rejected",
                    self._change_refused_text(device, exc, param_id),
                    error=str(exc),
                )
            return
        if param_id.startswith("siemens_blob:"):
            self._apply_siemens_blob_edit(
                device, param_id, new_value, raise_on_error=raise_on_error
            )
            return
        if param_id.startswith("dali_backup:"):
            try:
                self._apply_dali_backup_edit(
                    device, param_id, new_value, raise_on_error=raise_on_error
                )
            except ValueError as exc:
                if raise_on_error:
                    raise
                self._tell(
                    "dali backup edit rejected",
                    self._change_refused_text(device, exc, param_id),
                    device=device.individual_address,
                    ref=param_id,
                    error=str(exc),
                )
            return
        if param_id.startswith("triton_lcd:"):
            try:
                self._apply_triton_lcd_edit(device, param_id, new_value)
            except ValueError as exc:
                if raise_on_error:
                    raise
                self._tell(
                    "triton lcd edit rejected",
                    self._change_refused_text(device, exc, param_id),
                    device=device.individual_address,
                    ref=param_id,
                    error=str(exc),
                )
            return
        try:
            with self._api.project.collect_removed_links() as removed:
                self._api.project.set_param(device, param_id, new_value)
        except ValueError as exc:
            from xknxeditor.app.native_pages import NativeConfirmationRequired

            if isinstance(exc, NativeConfirmationRequired) or raise_on_error:
                raise
            self._parameter_rejected(device, param_id, exc)
            return
        if tell_removed_links:
            self._tell_removed_links(removed)

    def _tell_removed_links(self, removed: list[RemovedLink]) -> None:
        """Show one notice with the links a parameter edit removed (none: no notice)."""
        if not removed:
            return
        # The notice of a warning stays long enough to read a list; the other one is gone after
        # two seconds.
        show = self._api.warn or self._api.notify
        if show is not None:
            show(removed_links_text(removed))

    def _apply_siemens_blob_edit(
        self,
        device: "Device",
        ref_id: str,
        new_value: str,
        *,
        raise_on_error: bool = False,
    ) -> None:
        from xknxeditor.app.plugin_blob_readers.siemens_dali.writer import (
            EditError,
            apply_edit,
        )

        entries = [
            e for e in getattr(device, "binary_data", []) or [] if e.data is not None
        ]
        if not entries:
            reason = S.PLUGIN_CONFIG_MISSING.format(device=device_label(device))
            if raise_on_error:
                raise ValueError(reason)
            self._tell(
                "siemens blob edit: device has no binary_data entry",
                reason,
                device=device.individual_address,
                ref=ref_id,
            )
            return
        # The Siemens plug-in writes a single BLOB_PARA per device; pick it up by name.
        entry = next((e for e in entries if "BLOB_PARA" in (e.name or "")), entries[0])
        try:
            new_blob = apply_edit(entry.data, ref_id, new_value)
        except EditError as exc:
            if raise_on_error:
                raise ValueError(exc.reason or str(exc)) from exc
            self._tell(
                "siemens blob edit rejected",
                self._change_refused_text(device, exc, ref_id),
                device=device.individual_address,
                ref=ref_id,
                error=str(exc),
            )
            return
        self._api.project.persist_device_blob(device, entry.name, new_blob)
        self._api.log.info(
            "siemens blob edit applied",
            plugin="project",
            device=device.individual_address,
            ref=ref_id,
        )

    def _apply_dali_backup_edit(
        self,
        device: "Device",
        ref_id: str,
        new_value: str,
        *,
        raise_on_error: bool = False,
    ) -> None:
        """Write an edited DALI backup-blob field (e.g. an ECG type select box) back into the
        device's BinaryData. The blob name is encoded in ``ref_id``
        (``dali_backup:<name>:<container>:<index>:<attr>``) so a two-channel gateway routes to
        the right blob."""
        from xknxeditor.app.plugin_blob_readers.dali_backup import apply_edit
        from xknxeditor.app.plugin_params import is_blob_read_only

        parts = ref_id.split(":")
        # Top-level refs have 5 parts, nested-leaf refs (scene item / effect step / template
        # command) have 7; both carry the blob name in parts[1]. apply_edit validates the rest.
        if len(parts) not in (5, 7):
            return
        if is_blob_read_only(device):
            raise ValueError("saved DALI configuration is read-only for this gateway")
        blob_name = parts[1]
        entry = next(
            (
                e
                for e in getattr(device, "binary_data", []) or []
                if e.data is not None and (e.name or "") == blob_name
            ),
            None,
        )
        if entry is None:
            reason = S.PLUGIN_CONFIG_MISSING.format(device=device_label(device))
            if raise_on_error:
                raise ValueError(reason)
            self._tell(
                "dali backup edit: blob not found",
                reason,
                device=device.individual_address,
                blob=blob_name,
            )
            return
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro, gc16

        if blob_name == e64pro.BACKUP_NAME and e64pro.supports(device):
            edit = e64pro.edit_from_ref(bytes(entry.data), ref_id, new_value)
            if edit is not None:
                self._api.project.edit_e64pro(device, bytes(entry.data), edit)
                return
        if gc16.channel_of(blob_name) is not None:
            self._api.project.edit_dali_backup(
                device, blob_name, bytes(entry.data), ref_id, new_value
            )
        else:
            new_blob = apply_edit(entry.data, ref_id, new_value)
            self._api.project.persist_dali_backup(
                device, entry.name, new_blob, strict=True
            )
        self._api.log.info(
            "dali backup edit applied",
            plugin="project",
            device=device.individual_address,
            ref=ref_id,
        )

    def _apply_triton_lcd_edit(
        self, device: "Device", ref_id: str, new_value: str
    ) -> None:
        """Write an edited triton LCD display field back into the device's config blob.

        The config is a JSON ``BinaryData`` entry (``TritonLcd-Config``); an edit decodes it,
        changes the one field addressed by ``ref_id`` and stores it as one undo step. When the
        device has no config yet (e.g. an MCP edit before any GUI setup), a default is seeded
        in memory so only a successful change is persisted.
        """
        from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME, apply_edit

        device = self._api.project.find_device_by_node_id(device.node_id) or device
        current = self._api.project.device_binary_data(device, BLOB_NAME)
        if current is None:
            current = self._api.project.triton_default_blob(device)
            if current is None:
                raise ValueError(
                    "device is not a recognised triton LCD display; pass device_type to force"
                )
        new_blob = apply_edit(current, ref_id, new_value)
        if new_blob == current:
            return
        self._api.project.persist_device_blob(
            device, BLOB_NAME, new_blob, label="Edit LCD display"
        )

    def _handle_param_change_all(
        self, device: "Device", param_id: str, new_value: str
    ) -> None:
        left_out: list[int] = []
        with self._api.project.collect_removed_links() as removed:
            n = self._api.project.set_param_on_matching(
                device, param_id, new_value, left_out=left_out
            )
        self._tell_removed_links(removed)
        self._tell_left_out(left_out)
        self._api.log.info(
            "multi-fill parameter", plugin="project", param=param_id, devices=n
        )

    def _tell_left_out(self, node_ids: list[int]) -> None:
        """Tell which of several devices did not take the value of a parameter edit."""
        devices = [self._api.project.find_device_by_node_id(n) for n in node_ids]
        names = [device_label(d) for d in devices if d is not None]
        if names:
            self._api.tell_refused(S.DEVICES_LEFT_OUT(names))

    def _handle_param_change_channels(
        self, device: "Device", param_id: str, new_value: str
    ) -> None:
        """A parameter edit with "Apply changes to all channels" on (one undo step)."""
        try:
            with self._api.project.collect_removed_links() as removed:
                edit = self._api.project.set_param_in_channels(
                    device, param_id, new_value
                )
        except ValueError as exc:
            from xknxeditor.app.native_pages import NativeConfirmationRequired

            if isinstance(exc, NativeConfirmationRequired):
                raise
            self._parameter_rejected(device, param_id, exc)
            return
        if edit is None:
            return
        self._tell_removed_links(removed)
        self._api.log.info(
            "parameter changed in all channels",
            plugin="project",
            param=param_id,
            channels=len(edit.applied),
            left_out=", ".join(edit.left_out),
        )
        text = S.CHANNEL_EDIT_RESULT(len(edit.applied), edit.left_out)
        if edit.left_out:
            self._api.tell_refused(text)
        elif self._api.notify is not None:
            self._api.notify(text)

    def _handle_param_change_everywhere(
        self, device: "Device", param_id: str, new_value: str
    ) -> None:
        """A parameter edit with both "Apply changes to all identical devices" and "Apply changes
        to all channels" on (one undo step)."""
        project = self._api.project
        with project.collect_removed_links() as removed:
            edit = project.set_param_in_channels_on_matching(
                device, param_id, new_value
            )
        if edit is None:
            return
        self._tell_removed_links(removed)

        def labels(node_ids: Iterable[int]) -> dict[int, str]:
            found = {n: project.find_device_by_node_id(n) for n in node_ids}
            return {n: device_label(d) for n, d in found.items() if d is not None}

        names = labels(edit.changed)
        channels = [
            f"{names.get(node_id, '')}: {channel}"
            for node_id, changed in edit.changed.items()
            for channel in changed.left_out
        ]
        devices = list(labels(edit.left_out).values())
        self._api.log.info(
            "parameter changed in all channels of identical devices",
            plugin="project",
            param=param_id,
            devices=len(edit.changed),
            channels=edit.channels,
            left_out=", ".join([*devices, *channels]),
        )
        text = S.CHANNELS_OF_DEVICES_EDIT_RESULT(
            len(edit.changed), edit.channels, devices, channels
        )
        if devices or channels:
            self._api.tell_refused(text)
        elif self._api.notify is not None:
            self._api.notify(text)

    def _handle_param_change_selected(
        self, node_ids: list[int], param_id: str, new_value: str
    ) -> None:
        left_out: list[int] = []
        with self._api.project.collect_removed_links() as removed:
            n = self._api.project.set_param_on_selected(
                node_ids, param_id, new_value, left_out=left_out
            )
        self._tell_removed_links(removed)
        self._tell_left_out(left_out)
        self._api.log.info(
            "multi-edit parameter", plugin="project", param=param_id, devices=n
        )

    def _change_refused_text(
        self, device: "Device", error: Exception, ref_id: str | None = None
    ) -> str:
        """Why a change of plug-in settings was refused, for the user. An error that names a part
        of the stored data (``ref_id``) means that this does not fit the change."""
        from xknxeditor.app.plugin_blob_readers.siemens_dali.writer import EditError

        if isinstance(error, EditError) and error.reason is not None:
            return error.reason
        text = str(error)
        if isinstance(error, EditError) or (ref_id is not None and ref_id in text):
            return S.PLUGIN_CONFIG_NOT_CHANGED.format(device=device_label(device))
        return S.PLUGIN_CHANGE_REFUSED.format(error=text)

    def _parameter_rejected(
        self, device: "Device", param_id: str, error: ValueError
    ) -> None:
        """Log a refused parameter edit; tell it unless the field shows it in red already."""
        now = self._api.project.find_device_by_node_id(device.node_id) or device
        at_field = param_id in now.param_errors
        self._api.log.warning(
            "parameter change rejected",
            plugin="project",
            param=param_id,
            error=str(error),
            **({"shown": True} if at_field else {"told": rejection_text(error)}),
        )
        if not at_field:
            self._api.tell_refused(rejection_text(error))
