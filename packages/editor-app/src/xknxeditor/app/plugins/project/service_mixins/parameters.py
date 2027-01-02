import contextlib
import functools
from collections.abc import (
    Callable,
    Collection,
    Generator,
)
from typing import TYPE_CHECKING, Any

from xknxeditor.app.concurrency import io_guarded
from xknxeditor.app.controlling_parameters import parameter_label
from xknxeditor.app.device import (
    Device,
    device_label,
)
from xknxeditor.app.device_channels import find_parameter
from xknxeditor.app.parameter_search import value_display
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins import ParamMode
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.com_objects import (
    object_history_target,
)
from xknxeditor.app.plugins.project.service_mixins.device_compute import (
    _module_instance_changes,
    _without_objects_of,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    ChannelEdit,
    ChannelsOfDevicesEdit,
    RemovedLink,
    RemovesLinks,
)
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.prod.parser_v2.calculation import VALIDATION_FAILED
from xknxeditor.prod.parser_v2.ui.channel_parameters import (
    ChannelTargets,
    find_channel_targets,
    find_shown_counterparts,
    flatten_parameters,
)

if TYPE_CHECKING:
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.prod.parser_v2.ui import UiNode

__all__ = ["ParametersMixin", "_parameter_as_shown", "rejection_text"]


def rejection_text(exc: ValueError) -> str:
    message = str(exc)
    return S.VALIDATION_FAILED if message == VALIDATION_FAILED else message


def parameter_place(
    device: Device, ref_id: str, value: str, ui: "list[UiNode]"
) -> tuple[str, str]:
    """A parameter and its value as the parameter view ``ui`` shows them: "Channel 1 > Function"
    and the text of the option. A parameter without a text there has its name in the
    application."""
    param, pages = find_parameter(ui, ref_id) or (None, ())
    name = parameter_label(device, ref_id, param)
    shown = value if param is None else value_display(param, value)
    # On one line: a label can have line breaks.
    return " ".join(" > ".join((*pages, name)).split()), shown


def _parameter_as_shown(
    device: Device, ref_id: str, value: str, ui: "list[UiNode]"
) -> tuple[str, str]:
    """A parameter and its value as the history names them, see :func:`parameter_place`:
    "1.1.5 Dimmer: Channel 1 > Function"."""
    place, shown = parameter_place(device, ref_id, value, ui)
    return " ".join(f"{device_label(device)}: {place}".split()), shown


class ParametersMixin(Declared):
    def set_param(self, device: Device, param_id: str, value: str) -> None:
        """A user edit of one parameter; raises ``ValueError`` when it is rejected."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return
        # One undo takes back the edit together with the inputs accepted because of it.
        with self.one_undo_step(structural=False):
            self._submit_input(device, param_id, value)
            self._retry_rejected_inputs(device.node_id)

    def _submit_input(self, device: Device, param_id: str, value: str) -> None:
        """Make a user edit of one parameter, or keep its input for the red field when it is
        rejected (raises ``ValueError``)."""
        # Two fields can change in one frame (typing in one, then clicking the arrow of another):
        # the first edit has built the device again, with the group objects it now has.
        device = self.find_device_by_node_id(device.node_id) or device
        self._log.debug(
            "param clicked",
            device=device.node_id,
            param=param_id,
            old=device.get_param_value(param_id),
            new=value,
        )
        try:
            self.edit_params(device, [(param_id, value)], mode="edit")
        except ValueError as exc:
            from xknxeditor.app.native_pages import NativeConfirmationRequired

            if isinstance(exc, NativeConfirmationRequired):
                raise
            # One of several devices may not show the parameter: it has no field for the input.
            if self._shows_parameter(device, param_id):
                device.param_errors[param_id] = rejection_text(exc)
                device.param_inputs[param_id] = value
            raise
        device.param_errors.pop(param_id, None)
        device.param_inputs.pop(param_id, None)
        self._log_param_tree(device, param_id)

    def set_param_in_channels(
        self, device: Device, param_id: str, value: str
    ) -> ChannelEdit[None] | None:
        """Set a GUI field across its channels and retain per-field rejection feedback. ``None``
        when the device cannot be edited now."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return None
        with self.one_undo_step(atomic=True, structural=False):
            edit = self.edit_param_in_channels(
                device, param_id, value, self._submit_input, self._submit_input
            )
            self._retry_rejected_inputs(device.node_id)
        for target, _, error in edit.rejected:
            self._log.warning(
                "parameter change in another channel rejected",
                device=device.node_id,
                param=target,
                error=error,
            )
        return edit

    def edit_param_in_channels[PrimaryResult](
        self,
        device: Device,
        param_id: str,
        value: str,
        edit_primary: Callable[[Device, str, str], PrimaryResult],
        edit_peer: Callable[[Device, str, str], None],
    ) -> ChannelEdit[PrimaryResult]:
        """Edit the primary field and its original peers in one undo step.

        The peers are the same parameter in the other channels (see ``find_channel_targets``).
        Two or more are set with one edit when they can be edited and take the value.
        ``edit_peer`` edits them one by one otherwise, so it must check no more than that.
        A primary failure or a native confirmation request aborts the whole operation.
        """
        from xknxeditor.app.native_pages import NativeConfirmationRequired

        dyn = device.dynamic_ui
        found = (
            find_channel_targets(device.get_ui(), param_id, dyn)
            if dyn is not None
            else ChannelTargets({}, [])
        )
        applied: list[str] = []
        rejected: list[tuple[str, str, str]] = []
        lost: list[dict[str, Any]] = []
        # Not structural: each edit builds its device again, and no other one changes.
        with self.one_undo_step(atomic=True, structural=False):
            result = edit_primary(device, param_id, value)
            # An edit notes the links it removed on the device it was made on.
            current = self.find_device_by_node_id(device.node_id) or device
            if self._edit_peers_together(device.node_id, list(found.targets), value):
                lost = current.last_lost_links
                return ChannelEdit(result, list(found.targets), found.skipped, [], lost)
            for target, channel in found.targets.items():
                # A change of the com-object set rebuilds the device.
                current = self.find_device_by_node_id(device.node_id) or device
                try:
                    edit_peer(current, target, value)
                except NativeConfirmationRequired:
                    raise
                except ValueError as exc:
                    rejected.append((target, channel, str(exc)))
                else:
                    applied.append(target)
                    lost += current.last_lost_links
        return ChannelEdit(result, applied, found.skipped, rejected, lost)

    def _edit_peers_together(
        self, node_id: int, targets: list[str], value: str
    ) -> bool:
        """Set ``value`` in all ``targets`` of a device with one edit: each edit evaluates and
        builds the whole device again, which adds up to seconds for the channels of a large one.
        ``False`` when that is not possible and nothing was changed, as when one of them does not
        take the value: they are then edited one by one, which tells which."""
        from xknxeditor.app.native_pages import native_pages

        device = self.find_device_by_node_id(node_id)
        if device is None or device.app is None or len(targets) < 2:
            return False
        if native_pages(device.app.id) is not None:
            return False  # its edits have rules of their own and can ask the user
        if not self._editable_parameters(device).issuperset(targets):
            return False
        edits = [(ref_id, value) for ref_id in targets]
        try:
            self.edit_params(device, edits, mode="edit", together=True)
        except ValueError as exc:
            self._log.debug("channels are edited one by one", reason=str(exc))
            return False
        for ref_id in targets:
            device.param_errors.pop(ref_id, None)
            device.param_inputs.pop(ref_id, None)
        return True

    @staticmethod
    def _editable_parameters(device: Device) -> set[str]:
        """The parameters the device shows for editing now."""
        return {
            p.ref_id
            for p in flatten_parameters(device.get_ui())
            if p.access is Access.READ_WRITE
        }

    @staticmethod
    def _shows_parameter(device: Device, ref_id: str) -> bool:
        dyn = device.dynamic_ui
        return dyn is not None and ref_id in dyn.active_parameter_ref_ids()

    def _retry_rejected_inputs(self, node_id: int) -> None:
        """Submit the inputs still shown in rejected fields again, as after every edit."""
        from xknxeditor.app.native_pages import (
            NativeConfirmationRequired,
            unconfirmed_native_changes,
        )

        device = self.find_device_by_node_id(node_id)
        for ref_id, value in list(device.param_inputs.items()) if device else ():
            # Each accepted edit builds the device again, with the group objects it now has.
            device = self.find_device_by_node_id(node_id)
            if device is None or ref_id not in device.param_inputs:
                continue  # an input accepted before it set this parameter
            try:
                if self._shows_parameter(device, ref_id):
                    # Mostly still rejected: without the evaluations an edit starts with.
                    device.check_param_value(ref_id, value)
                    with unconfirmed_native_changes():
                        self.edit_params(device, [(ref_id, value)], mode="edit")
            except NativeConfirmationRequired:
                pass  # the field cannot ask: its value has to be entered again
            except ValueError as exc:
                device.param_errors[ref_id] = rejection_text(exc)
                continue
            # Accepted, or of a parameter that is no longer shown.
            device.param_errors.pop(ref_id, None)
            device.param_inputs.pop(ref_id, None)

    def _forget_rejected_inputs(self, node_ids: Collection[int]) -> None:
        """Forget the rejected inputs of devices whose parameters an undo, a redo or a jump in
        the history sets: they were entered for other values."""
        for device in self._devices_cache or []:
            if device.node_id in node_ids:
                device.param_errors.clear()
                device.param_inputs.clear()

    @staticmethod
    def _forget_replaced_inputs(device: Device, changes: "ChangeSet") -> None:
        """After stored ``changes``, forget the rejected inputs of the changed parameters, which
        would replace the new values when submitted again, and the messages of buttons."""
        for ref_id in changes:
            device.param_inputs.pop(ref_id, None)
        for ref_id in device.param_errors.keys() - device.param_inputs.keys():
            del device.param_errors[ref_id]

    @io_guarded(list)
    def refused_inputs(self) -> list[str]:
        """The values typed into parameter fields that are not stored, as they were refused: one
        text each, with the reason."""
        texts: list[str] = []
        for device in self._devices_cache or []:
            for ref_id, value in device.param_inputs.items():
                name, _ = _parameter_as_shown(device, ref_id, value, device.get_ui())
                reason = device.param_errors.get(ref_id, S.VALIDATION_FAILED)
                texts.append(S.INPUT_NOT_STORED.format(parameter=name, reason=reason))
        return texts

    def param_error(self, node_id: int, param_id: str) -> str | None:
        """The message of the last rejected edit of a parameter, until it is edited again."""
        device = self.find_device_by_node_id(node_id)
        return None if device is None else device.param_errors.get(param_id)

    def edit_params(
        self,
        device: Device,
        edits: list[tuple[str, str]],
        *,
        mode: ParamMode = "edit",
        label: str | None = None,
        skip_invalid: bool = False,
        together: bool = False,
    ) -> "ChangeSet":
        """Apply parameter edits to a live device and persist them, including calculated values
        and the com-object changes they cause, as one undo step. ``together``: edits that do not
        depend on each other, evaluated once (see ``DynamicUI.edit_parameters``)."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return {}
        old_active = self.parameter_driven_com_objects(device)
        # Read before the edit: a channel that gets another function is not shown until its group
        # objects are stored.
        ui = device.get_ui() if label is None else None
        if mode == "raw":
            changes: ChangeSet = {
                ref_id: (device.get_param_value(ref_id), value)
                for ref_id, value in edits
            }
            device.apply_param_values(dict(edits))
        else:
            changes = device.change_param_values(
                edits,
                validate=mode == "edit",
                skip_invalid=skip_invalid,
                together=together,
            )
        try:
            from xknxeditor.app.native_pages import (
                NativeConfirmationRequired,
                native_changes_confirmed,
                native_pages,
            )

            pages = native_pages(device.app.id if device.app else None)
            if pages is not None and not native_changes_confirmed():
                target = device.active_parameter_driven_com_object_ref_ids()
                assert device.dynamic_ui is not None
                message = pages.change_confirmation(
                    device.dynamic_ui,
                    changes,
                    bool(self._removed_links(device, target)),
                )
                if message:
                    raise NativeConfirmationRequired(message)
            self._persist_param_changes(device, changes, old_active, label=label, ui=ui)
        except Exception:
            device.apply_param_values({ref: old for ref, (old, _) in changes.items()})
            self._refresh_device(device.node_id)
            raise
        return changes

    def recalculate_params(
        self, node_id: int, ref_ids: list[str], *, stored: bool = False
    ) -> "ChangeSet":
        """Run and persist the calculations depending on ``ref_ids`` (``stored``: values read
        from the device, see ``DynamicUI.recalculate``)."""
        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None or self._edit_blocked(node_id):
            return {}
        old_active = self.parameter_driven_com_objects(device)
        changes = device.recalculate_params(ref_ids, stored=stored)
        self.commit_param_changes(device, changes, old_active)
        return changes

    def parameter_driven_com_objects(self, device: Device) -> set[str]:
        """The active com-object set a later :meth:`commit_param_changes` diffs against. Called
        before each edit of the live device: what its calculation anew changed is stored first,
        so that the edit starts from it. Stored after the edit, it would write over a value the
        edit set back to the one before the calculation."""
        device.dynamic_ui  # noqa: B018 - its first evaluation calculates it anew
        if device.node_id in self.calculated_devices():
            self._store_calculated(edited=device)
        if not self._co_reconcile_enabled:
            return set[str]()
        return device.active_parameter_driven_com_object_ref_ids()

    def persist_script_changes(
        self,
        node_id: int,
        changes: "ChangeSet",
        label: str | None,
        *,
        generation: int | None = None,
        app_id: str | None = None,
    ) -> bool:
        """Store values a running parameter script already applied to its locked device, without
        the group objects they start and end (:meth:`finish_script_changes` does both); whether
        they are stored now.

        ``generation`` is the project session (:attr:`download_generation`) captured when the
        operation started; a mismatch means the project was closed or replaced while the operation
        ran, so the write is dropped rather than applied to the wrong project. So it is when the
        device was deleted or no longer has the application ``app_id``."""
        device = self._script_device(node_id, changes, generation, app_id)
        if self._pid is None or device is None:
            return False
        values = [(ref, new) for ref, (_, new) in changes.items() if new is not None]
        if not values:
            return True
        self._svc.set_parameters(
            self._pid,
            node_id,
            values,
            label=label,
            binary_data=self._synced_binary_data(device, dict(values)),
        )
        self._forget_replaced_inputs(device, changes)
        self._bump(structural=False)
        return True

    def finish_script_changes(
        self,
        node_id: int,
        old_active: set[str],
        changes: "ChangeSet | None" = None,
        label: str | None = None,
        *,
        generation: int | None = None,
        app_id: str | None = None,
    ) -> Device | None:
        """After a parameter script: store its ``changes`` with the group objects they start and
        end (``old_active``: those active before it) as one undo step called ``label``, and build
        the device again from the project. The links this removes are reported like those of an
        edit.

        Returns the device they were stored for, with its ``last_lost_links``; None when they were
        dropped (see :meth:`persist_script_changes`)."""
        changes = changes or {}
        device = self._script_device(node_id, changes, generation, app_id)
        if device is None or device.app is None:
            return None
        # Another edit may have built the device again while the script ran: without its values.
        device.apply_param_values(
            {
                ref: new
                for ref, (_, new) in changes.items()
                if new is not None and device.get_param_value(ref) != new
            }
        )
        try:
            self._persist_param_changes(
                device, changes, old_active, label=label, after_script=True
            )
        except Exception:
            self._refresh_device(node_id)
            raise
        return device

    def _script_device(
        self,
        node_id: int,
        changes: "ChangeSet",
        generation: int | None,
        app_id: str | None,
    ) -> Device | None:
        """The device the ``changes`` of a script are for (None: they are dropped, see
        :meth:`persist_script_changes`)."""
        if generation is not None and generation != self._download_generation:
            if changes:
                self._log.warning(
                    "dropping script changes for a project that is no longer open",
                    node_id=node_id,
                )
            return None
        if self._pid is None:
            return None
        device = self.find_device_by_node_id(node_id)
        if app_id is not None and (
            device is None or device.app is None or device.app.id != app_id
        ):
            if changes:
                self._log.warning(
                    "dropping script changes for a device that was changed meanwhile",
                    node_id=node_id,
                )
            return None
        return device

    def commit_param_changes(
        self,
        device: Device,
        changes: "ChangeSet",
        old_active: set[str],
        *,
        label: str | None = None,
    ) -> None:
        """Persist changes already applied to the live device as one undo step. Changes that are
        refused (``ValueError``) are taken back from the device."""
        try:
            self._persist_param_changes(device, changes, old_active, label=label)
        except ValueError:
            device.apply_param_values({ref: old for ref, (old, _) in changes.items()})
            self._refresh_device(device.node_id)
            raise

    def _persist_param_changes(
        self,
        device: Device,
        changes: "ChangeSet",
        old_active: set[str],
        *,
        label: str | None = None,
        binary_data: dict[str, bytes] | None = None,
        sync_navigation: bool = True,
        ui: "list[UiNode] | None" = None,
        after_script: bool = False,
    ) -> None:
        """Store ``changes`` as one undo step. Without a ``label`` the history names the first
        parameter as ``ui`` shows it (the parameter view before the edit, else the one now).

        ``after_script``: of a script that has talked to the device. The group objects are
        brought in line also without a changed value, and the changes are never refused because
        of a download: what was read from the device would be lost."""
        device.last_lost_links = []
        values = [(ref, new) for ref, (_, new) in changes.items() if new is not None]
        if self._pid is None or device.app is None:
            return
        if not changes and not binary_data and not after_script:
            return
        shown_as = None
        if label is None and values:
            shown_as = _parameter_as_shown(
                device, *values[0], device.get_ui() if ui is None else ui
            )
        binary_data = self._synced_binary_data(
            device, dict(values), binary_data, sync_navigation=sync_navigation
        )
        target, new_instances, ended_instances = self._com_object_changes(
            device, old_active
        )
        step = functools.partial(
            self._svc.set_parameters,
            self._pid,
            device.node_id,
            values,
            com_object_target=None
            if target is None
            else [(r, None) for r in sorted(target)],
            app_program_id=device.app.id,
            label=label,
            module_instances=new_instances,
            removed_module_instances=ended_instances,
            binary_data=binary_data,
            shown_as=shown_as,
        )
        # A group object that goes takes its links with it, also from the tables of others.
        if (
            target is not None
            and not after_script
            and (reason := self._step_conflict(step))
        ):
            raise ValueError(reason)
        removed: list[RemovedLink] = []
        if target is not None:
            device.last_lost_links = self._removed_links(device, target)
            # Named while they are there.
            removed = self._links_as_shown(device)
            if self._refuse_removed_links and removed:
                raise RemovesLinks(removed)
        with self.noticing_outgrown():
            step()
        self._report_removed_links(device, removed)
        self._forget_replaced_inputs(device, changes)
        # Rebuild the device so that subsequent reads of ``parameter_instance_refs`` and
        # ``module_instances`` reflect the just-committed state. Without this, panels that
        # drop their caches but re-read the Device's ORM collections (e.g. the Plugin
        # Config view) would see stale values until the next structural change.
        if (
            values
            or after_script
            or target is not None
            or new_instances
            or ended_instances
            or binary_data
        ):
            self._refresh_device(device.node_id)
        self._bump(structural=False)

    def _removed_links(self, device: Device, target: set[str]) -> list[dict[str, Any]]:
        """Links the reconcile is about to drop: group-address links of the com-objects present now
        but not in ``target``. Captured before ``set_parameters`` deletes them, so a caller can report
        what a function/mode change cost. The removed set is small (only the deactivated objects)."""
        removed_ids = {co.id for co in device.com_objects} - target
        lost: list[dict[str, Any]] = []
        for co in device.com_objects:
            if co.id not in removed_ids or co.db_id is None:
                continue
            for a in self.get_links_for_com_object(co.db_id):
                group = self.linked_group_address(co.db_id, a.group_address_id)
                lost.append(
                    {
                        "com_object_ref_id": co.id,
                        "group_address_id": a.group_address_id,
                        "address": group[0] if group else None,
                    }
                )
        return lost

    @contextlib.contextmanager
    def collect_removed_links(self) -> Generator[list[RemovedLink]]:
        """Collect the group address links that the parameter changes made inside remove, of all
        devices together. After an exception the list says nothing about the project: an atomic
        edit has taken its changes back."""
        outer, collected = self._removed_links_seen, list[RemovedLink]()
        self._removed_links_seen = collected
        try:
            yield collected
        finally:
            self._removed_links_seen = outer

    @contextlib.contextmanager
    def refuse_removed_links(self) -> Generator[None]:
        """Refuse a parameter change made inside that would remove group address links: it raises
        :class:`RemovesLinks` and changes nothing, so that the user can be asked first."""
        outer, self._refuse_removed_links = self._refuse_removed_links, True
        try:
            yield
        finally:
            self._refuse_removed_links = outer

    def _links_as_shown(self, device: Device) -> list[RemovedLink]:
        """The device's ``last_lost_links``, which are still there, as the user reads them."""
        objects = {co.id: co for co in device.com_objects}
        links: list[RemovedLink] = []
        for link in device.last_lost_links:
            co = objects[link["com_object_ref_id"]]
            assert co.db_id is not None
            group = self.linked_group_address(co.db_id, link["group_address_id"])
            links.append(
                RemovedLink(
                    object_history_target(device, co),
                    " ".join(group).strip() if group else "?",
                )
            )
        return links

    def _report_removed_links(self, device: Device, removed: list[RemovedLink]) -> None:
        """Log the links the change just stored removed, and add them to those collected."""
        if not removed:
            return
        self._log.info(
            "parameter change removed links",
            device=device.node_id,
            links=[f"{link.group_object}: {link.group_address}" for link in removed],
        )
        if self._removed_links_seen is not None:
            self._removed_links_seen.extend(removed)

    def _log_param_tree(self, device: Device, param_id: str) -> None:
        """Debug: dump the (pruned) parameter tree the device now renders — total parameter count and
        the top-level sections with their parameter counts — so a parameter edit's effect on the tree
        (e.g. a section appearing/disappearing) is visible in the log."""
        from xknxeditor.prod.parser_v2.ui import (
            UiComObject,
            UiParameter,
            UiParameterBlock,
            UiTab,
        )

        def count(nodes: list[Any]) -> tuple[int, int]:
            params = cos = 0
            stack: list[Any] = list(nodes)
            while stack:
                n = stack.pop()
                if isinstance(n, UiParameter):
                    params += 1
                elif isinstance(n, UiComObject):
                    cos += 1
                elif isinstance(n, (UiTab, UiParameterBlock)):
                    stack.extend(n.children)
            return params, cos

        ui = device.get_ui()
        total_params, total_cos = count(list(ui))
        sections: list[str] = []
        for node in ui:
            children: list[Any] = (
                list(node.children) if isinstance(node, UiTab) else [node]
            )
            for child in children:
                if isinstance(child, (UiTab, UiParameterBlock)):
                    # Match the renderer, which shows text first (parameter_widgets.py) — so the log
                    # reflects the actual section header the user sees.
                    name = getattr(child, "text", None) or getattr(child, "name", None)
                    if name:
                        p, _ = count([child])
                        sections.append(f"{name}({p})")
        self._log.debug(
            "param tree",
            device=device.node_id,
            param=param_id,
            params=total_params,
            com_objects=total_cos,
            sections=sections[:40],
        )

    def _com_object_changes(
        self, device: Device, old_active: set[str]
    ) -> tuple[set[str] | None, list[tuple[str, str]], list[str]]:
        """What storing the live device's parameters changes beside them: its com-object set
        (``None``: unchanged; see :meth:`_com_object_target`, without the objects of ended
        module instances) and the module instances it starts and ends."""
        assert device.app is not None
        new_instances, ended_instances = _module_instance_changes(device, device.app.id)
        target = _without_objects_of(
            device,
            self._com_object_target(device, old_active),
            ended_instances,
            device.app.id,
        )
        return target, new_instances, ended_instances

    def _com_object_target(
        self, device: Device, old_active: set[str], current: set[str] | None = None
    ) -> set[str] | None:
        """The com-object set after a parameter change, or ``None`` when it is unchanged.

        Reconcile on the DELTA of the parameter-driven active set (chain-AND) across the change —
        never the absolute set: ADD objects that became active (``(new_active - old_active) -
        current``), REMOVE objects that became inactive (``(old_active - new_active) & current``).
        Using the delta cancels any pre-existing mismatch between the configured set and the parser's
        derivation, so an unrelated edit touches nothing. ``current``: the objects the project has
        now (default: those the device was built with)."""
        if not self._co_reconcile_enabled:
            return None
        new_active = device.active_parameter_driven_com_object_ref_ids()
        if current is None:
            current = {co.id for co in device.com_objects}
        add = (new_active - old_active) - current
        remove = (old_active - new_active) & current
        target = (current - remove) | add
        if target == current:
            return None
        self._log.info(
            "sync com-objects",
            device=device.node_id,
            added=sorted(add),
            removed=sorted(remove),
            target=len(target),
        )
        return target

    def set_param_on_matching(
        self,
        device: Device,
        param_id: str,
        value: str,
        *,
        left_out: list[int] | None = None,
    ) -> int:
        """Set a parameter on every device running the same application (multi-fill).

        Same-application devices share parameter ref-ids (they come from the one application
        program), so the same ``param_id`` applies. ``device`` comes first, because the history
        names the step after the first change. Returns how many devices were changed."""
        if self._pid is None:
            return 0
        return self.set_param_on_selected(
            self._matching_devices(device), param_id, value, left_out=left_out
        )

    def _matching_devices(self, device: Device) -> list[int]:
        """The devices running the same application, ``device`` first."""
        app_id = getattr(device.app, "id", None)
        targets = [
            d.node_id for d in self.devices if getattr(d.app, "id", None) == app_id
        ]
        targets.sort(key=lambda node_id: node_id != device.node_id)
        return targets

    def set_param_in_channels_on_matching(
        self, device: Device, param_id: str, value: str
    ) -> ChannelsOfDevicesEdit | None:
        """Set a parameter in all its channels on every device running the same application, as
        one undo step: :meth:`set_param_in_channels` per device. A device whose channel of
        ``param_id`` does not have the parameter now (it is set to another function) gets the
        value in its channels that have it. ``None`` when a device cannot be edited now."""
        if self._pid is None:
            return None
        node_ids = self._matching_devices(device)
        if any(self._edit_blocked(n) for n in node_ids):
            return None
        from xknxeditor.app.native_pages import NativeConfirmationRequired

        # Read before the first edit, which can change what the device shows.
        dyn = device.dynamic_ui
        others = (
            list(find_channel_targets(device.get_ui(), param_id, dyn).targets)
            if dyn is not None
            else []
        )
        changed: dict[int, ChannelEdit[None]] = {}
        left_out: list[int] = []
        # Not structural: each edit builds its device again, and no other one changes.
        with self.one_undo_step(atomic=True, structural=False):
            for node_id in node_ids:
                current = self.find_device_by_node_id(node_id)
                if current is None:
                    continue
                start = param_id
                if node_id != device.node_id:
                    start = self._start_in_channels(current, param_id, others)
                try:
                    edit = self.set_param_in_channels(current, start, value)
                except (KeyError, ValueError) as exc:
                    if isinstance(exc, NativeConfirmationRequired):
                        raise
                    self._log.warning(
                        "multi-edit parameter rejected",
                        device=node_id,
                        param=start,
                        error=str(exc),
                    )
                    left_out.append(node_id)
                    continue
                if edit is not None:
                    changed[node_id] = edit
        return ChannelsOfDevicesEdit(changed, left_out)

    def _start_in_channels(
        self, device: Device, param_id: str, others: list[str]
    ) -> str:
        """The parameter to start with for an edit of ``param_id`` in all channels of ``device``:
        itself, else the same one in another channel that has it now. ``others`` are those of the
        device edited, which may have it in other channels than this one."""
        editable = self._editable_parameters(device)
        for ref_id in (param_id, *others):
            if ref_id in editable:
                return ref_id
        dyn = device.dynamic_ui
        if dyn is None:
            return param_id
        found = find_shown_counterparts(device.get_ui(), param_id, dyn)
        return found[0] if found else param_id

    def set_param_on_selected(
        self,
        node_ids: list[int],
        param_id: str,
        value: str,
        *,
        left_out: list[int] | None = None,
    ) -> int:
        """Set a parameter on each of the given devices (multi-device edit over a chosen
        subset). Same as :meth:`set_param` per device; returns how many were changed. The
        devices that did not take the value are added to ``left_out``."""
        if self._pid is None or any(self._edit_blocked(n) for n in node_ids):
            return 0
        from xknxeditor.app.native_pages import NativeConfirmationRequired

        count = 0
        # Not structural: each edit builds its device again, and no other one changes.
        with self.one_undo_step(atomic=True, structural=False):
            for nid in node_ids:
                d = self.find_device_by_node_id(nid)
                if d is None:
                    continue
                try:
                    self.set_param(d, param_id, value)
                except (KeyError, ValueError) as exc:
                    if isinstance(exc, NativeConfirmationRequired):
                        raise
                    self._log.warning(
                        "multi-edit parameter rejected",
                        device=nid,
                        param=param_id,
                        error=str(exc),
                    )
                    if left_out is not None:
                        left_out.append(nid)
                    continue
                count += 1
        return count
