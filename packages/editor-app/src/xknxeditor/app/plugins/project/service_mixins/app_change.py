import datetime
import enum
import functools
from collections.abc import (
    Callable,
    Iterable,
)
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast

from xknxeditor.app.concurrency import (
    io_guarded,
    revision_cached,
)
from xknxeditor.app.device import (
    Device,
    device_label,
)
from xknxeditor.app.error_text import error_text
from xknxeditor.app.plugins.project.application_update import (
    ApplicationChangeLoss,
    ApplicationUpdateLoss,
    LostParameter,
    change_loss,
    channel_names,
    has_carried_settings,
    has_other_value,
)
from xknxeditor.app.plugins.project.dali_data import kept_by_update, plugin_data_name
from xknxeditor.app.plugins.project.kept_data import symbols_kept, tool_data_kept
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.com_objects import (
    object_history_target,
)
from xknxeditor.app.plugins.project.service_mixins.parameters import parameter_place
from xknxeditor.app.plugins.project.service_mixins.views import RemovedLink
from xknxeditor.prod import Application
from xknxeditor.proj import ProjectWriteError
from xknxeditor.proj.core.service import AddinDataEntry, BinaryDataEntry

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence

    from xknxeditor.catalog import ProgramSummary
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
    from xknxeditor.proj.models import ComObject as ComObjectRow
    from xknxeditor.proj.models import Device as DeviceRow


@dataclass(frozen=True)
class UpdateApplicationResult:
    """Outcome of an application update: the version updated to and how many parameter/
    com-object rows carried over vs were dropped as incompatible. ``lost`` names what of the
    user's it did not carry over."""

    new_version: int
    kept: int
    dropped: int
    lost: ApplicationUpdateLoss


class NotUpdated(enum.Enum):
    """Why an application update did not take place."""

    # No version in the catalog replaces the one the device has.
    NO_NEWER_VERSION = enum.auto()
    # The device, or one whose tables the update changes, is being programmed.
    PROGRAMMING = enum.auto()
    # The device's product data or the new version cannot be read.
    NOT_READABLE = enum.auto()
    # An error while it was made.
    FAILED = enum.auto()


class ApplicationNotUpdated(Exception):
    """An application update that did not take place, with the reason for the user."""

    def __init__(self, why: NotUpdated, reason: str) -> None:
        super().__init__(reason)
        self.why = why


@dataclass(frozen=True)
class DeviceUpdate:
    """What an update of several devices did with one of them: ``result``, or ``why`` it was not
    updated and the ``reason`` for the user. ``name`` is its address and name."""

    node_id: int
    name: str
    result: UpdateApplicationResult | None = None
    why: NotUpdated | None = None
    reason: str = ""


@dataclass(frozen=True)
class ApplicationUpdates:
    """Outcome of an update of several devices, in the order they were given. ``canceled``: it
    was canceled and nothing has changed. ``again``: those of the updated ones that a still newer
    version replaces (their node ids)."""

    devices: tuple[DeviceUpdate, ...] = ()
    canceled: bool = False
    again: tuple[int, ...] = ()

    @property
    def updated(self) -> tuple[DeviceUpdate, ...]:
        return tuple(d for d in self.devices if d.result is not None)

    @property
    def without_update(self) -> tuple[DeviceUpdate, ...]:
        return tuple(d for d in self.devices if d.why is NotUpdated.NO_NEWER_VERSION)

    @property
    def failed(self) -> tuple[DeviceUpdate, ...]:
        """Those that have an update, or may have one, but did not get it."""
        return tuple(
            d
            for d in self.devices
            if d.why is not None and d.why is not NotUpdated.NO_NEWER_VERSION
        )


@dataclass(frozen=True)
class ApplicationUpdateResult:
    """What an update made since the project was opened did, and when (UTC). ``undone``: it is not
    in effect, as it was undone."""

    time: datetime.datetime
    made: ApplicationUpdates
    # Its undo step: an id is given again after an undo, but not at that time. None when no
    # device was updated.
    step: tuple[int, datetime.datetime | None] | None = None
    undone: bool = False


class _UpdatesCanceled(Exception):
    """The user canceled an update of several devices: all of it is taken back."""


class AppChangeMixin(Declared):
    # --- application update ("Update Application Program") -------------

    def _device_program(self, node_id: int) -> str | None:
        if self._pid is None:
            return None
        return self._svc.device(self._pid, node_id).hardware2program_ref_id

    @io_guarded(list)
    def application_change_targets(self, device: Device) -> "list[ProgramSummary]":
        """The other application programs of the device's hardware in the local catalog, for
        "Change Application Program": every program that loads an application and is not
        unregistered, older or newer. Cached (see _device_read): the device settings ask every
        frame."""
        return self._device_read(
            "application_change_targets",
            device.node_id,
            lambda: self._application_change_targets(device.node_id),
        )

    def _application_change_targets(self, node_id: int) -> "list[ProgramSummary]":
        current = self._device_program(node_id)
        if current is None or "_HP-" not in current:
            return []
        hardware_id = current.split("_HP-", 1)[0]
        return [
            program
            for program in self._catalog.hardware_programs(hardware_id)
            if program.id != current
            and program.application_id is not None
            and program.application_version is not None
            and program.registration_status != "Unregistered"
        ]

    def application_change_loss(self, device: Device) -> ApplicationChangeLoss:
        """What :meth:`change_application` would remove from ``device``. It is the same for
        every program: the device starts from the defaults of the new one."""
        with self._io_lock:
            rows = self._svc.devices(self._pid) if self._pid is not None else []
            row = next((r for r in rows if r.id == device.node_id), None)
            return change_loss(device, row)

    @io_guarded(lambda: None)
    def local_update_target(self, device: Device) -> "ProgramSummary | None":
        """The local program "Update Application Program Version" switches to: the highest
        version of the same application whose ``ReplacesVersions`` names the current version.
        Cached (see _device_read): the device settings ask every frame."""
        if device.app is None:
            return None
        return self._device_read(
            "local_update_target",
            device.node_id,
            lambda: self._local_update_target(device),
        )

    def _local_update_target(self, device: Device) -> "ProgramSummary | None":
        assert device.app is not None
        # Not from the program: asked for every device of a project, whose programs may not fit in
        # memory together and would then be loaded again for each.
        current = device.app.facts
        candidates = [
            program
            for program in self.application_change_targets(device)
            if program.application_number == current.application_number
            and current.application_version
            in self._catalog.replaces_versions(program.id)
        ]
        return max(
            candidates,
            key=lambda program: program.application_version or 0,
            default=None,
        )

    def _device_read[T](self, name: str, node_id: int, read: Callable[[], T]) -> T:
        """``read()`` for a device, cached until the project or the catalog changes: for reads
        from both that the device settings make every frame. Changing a device's application is
        an edit, importing or removing a product a catalog change."""
        stamp = (self.revision, self._catalog.generation)
        key = (name, node_id)
        hit = self._device_reads.get(key)
        if hit is not None and hit[0] == stamp:
            return cast("T", hit[1])
        value = read()
        self._device_reads[key] = (stamp, value)
        return value

    @io_guarded(lambda: None)
    def newer_application_version(self, device: Device) -> int | None:
        """The application version "Update" switches the device to, or ``None``."""
        target = self.local_update_target(device)
        return target.application_version if target is not None else None

    def update_application(self, device: Device) -> UpdateApplicationResult | None:
        """See :meth:`_update_application`; holds the IO lock so it can run on a worker."""
        with self._io_lock:
            try:
                return self._update_application(device)
            except ApplicationNotUpdated as exc:
                refused = exc
            if refused.why is NotUpdated.PROGRAMMING:
                self._refuse_edit(str(refused))
            return None

    @io_guarded(list)
    def devices_with_update(self, node_ids: Iterable[int]) -> list[int]:
        """Those of the devices ``node_ids`` that :meth:`update_applications` can update. The
        device settings ask every frame, for all selected ones: each program is looked up once."""
        wanted = set(node_ids)
        programs = self._device_read("device_programs", 0, self._device_programs)
        replaced: dict[str | None, bool] = {}
        found: list[int] = []
        for device in self.devices:
            if device.node_id not in wanted or device.app is None:
                continue
            program = programs.get(device.node_id)
            if program not in replaced:
                replaced[program] = self.local_update_target(device) is not None
            if replaced[program]:
                found.append(device.node_id)
        return found

    def _device_programs(self) -> dict[int, str | None]:
        """The hardware program of every device, read in one go."""
        if self._pid is None:
            return {}
        return {
            row.id: row.hardware2program_ref_id for row in self._svc.devices(self._pid)
        }

    def devices_of_same_version(self, device: Device) -> list[int]:
        """The devices of the project with the same application program in the same version as
        ``device``, itself included."""
        if device.app is None:
            return [device.node_id]
        app_id = device.app.id
        return [
            d.node_id for d in self.devices if d.app is not None and d.app.id == app_id
        ]

    def update_applications(
        self,
        node_ids: Iterable[int],
        progress: Callable[[int, int, str], None] | None = None,
        canceled: Callable[[], bool] = lambda: False,
    ) -> ApplicationUpdates:
        """Update several devices as :meth:`update_application` does one, each to the version that
        replaces its own, as one undo step. A device that has no update, or cannot be updated, is
        left as it is and does not keep the others from it. ``progress`` is told how many devices
        are done, of how many, and the next one's name. ``canceled`` is asked between the devices:
        once it is true, the project is as before, its undone steps included. Holds the IO lock so
        it can run on a worker."""
        with self._io_lock:
            wanted = list(dict.fromkeys(node_ids))
            names = {d.node_id: device_label(d) for d in self.devices}
            unloaded = {d.node_id: device_label(d) for d in self.unloaded_devices}
            outcomes: dict[int, DeviceUpdate] = {}
            waiting: list[int] = []
            with_update = set(self.devices_with_update(wanted))
            for node_id in wanted:
                if node_id in with_update:
                    waiting.append(node_id)
                elif node_id in unloaded:
                    outcomes[node_id] = DeviceUpdate(
                        node_id,
                        unloaded[node_id],
                        why=NotUpdated.NOT_READABLE,
                        reason=S.DEVICE_PRODUCT_DATA_MISSING,
                    )
                elif node_id in names:
                    outcomes[node_id] = DeviceUpdate(
                        node_id,
                        names[node_id],
                        why=NotUpdated.NO_NEWER_VERSION,
                        reason=S.UPDATE_APP_NO_NEWER_VERSION,
                    )

            def label() -> str | None:
                count = sum(o.result is not None for o in outcomes.values())
                # A single one is named as an update of one device is.
                return (
                    S.HISTORY_UPDATE_APPS(count).format(count=count)
                    if count > 1
                    else None
                )

            try:
                with self.one_undo_step(label, atomic=True):
                    for done, node_id in enumerate(waiting):
                        if canceled():
                            raise _UpdatesCanceled
                        if progress is not None:
                            progress(done, len(waiting), names[node_id])
                        outcomes[node_id] = self._update_one_of_several(
                            node_id, names[node_id]
                        )
                    # Also while the last one was updated.
                    if canceled():
                        raise _UpdatesCanceled
            except _UpdatesCanceled:
                self._log.info("application updates canceled", devices=len(waiting))
                return ApplicationUpdates(canceled=True)
            ordered = tuple(outcomes[n] for n in wanted if n in outcomes)
            updated = [o.node_id for o in ordered if o.result is not None]
            made = ApplicationUpdates(
                ordered, again=tuple(self.devices_with_update(updated))
            )
            self._keep_update_result(made)
            return made

    def _keep_update_result(self, made: ApplicationUpdates) -> None:
        """Remember what an update did, when it did something or could not (see
        :meth:`application_update_results`)."""
        step = None
        if made.updated:
            # An update drops the undone steps, so the newest one is its own.
            newest = self.history()[0]
            step = (newest.id, newest.timestamp)
        elif not made.failed:
            return
        self._update_results = (
            ApplicationUpdateResult(datetime.datetime.now(datetime.UTC), made, step),
            *self._update_results,
        )

    @property
    def has_application_update_results(self) -> bool:
        """Whether :meth:`application_update_results` has any; the device settings ask every
        frame."""
        return bool(self._update_results)

    def application_update_results(self) -> tuple[ApplicationUpdateResult, ...]:
        """What the updates of application programs did since the project was opened, newest
        first, whoever made them. They are kept only while it is open: nothing of them is in the
        project file. Save As keeps them."""
        in_effect = self._steps_in_effect()
        results = self._update_results
        if in_effect is not None:
            results = tuple(
                replace(r, undone=r.step is not None and r.step not in in_effect)
                for r in results
            )
        return results

    @io_guarded(lambda: None)
    @revision_cached
    def _steps_in_effect(
        self,
    ) -> frozenset[tuple[int, datetime.datetime | None]] | None:
        """The steps of the history that are not undone; None while they cannot be read."""
        return frozenset((e.id, e.timestamp) for e in self.history() if not e.reverted)

    def _update_one_of_several(self, node_id: int, name: str) -> DeviceUpdate:
        """The update of one device within an undo step; what a failed one did is taken back."""
        device = self.find_device_by_node_id(node_id)
        try:
            if device is None:
                raise ApplicationNotUpdated(
                    NotUpdated.NOT_READABLE, S.DEVICE_PRODUCT_DATA_MISSING
                )
            with self.rollback_on_error(group=True):
                result = self._update_application(device)
        except ProjectWriteError:
            # The project file cannot be written: that ends the update of all.
            raise
        except ApplicationNotUpdated as exc:
            return DeviceUpdate(node_id, name, why=exc.why, reason=str(exc))
        except Exception as exc:
            self._log.error(
                "application update failed", device=node_id, error=error_text(exc)
            )
            return DeviceUpdate(
                node_id,
                name,
                why=NotUpdated.FAILED,
                reason=S.UPDATE_APP_ERROR.format(error=error_text(exc)),
            )
        return DeviceUpdate(node_id, name, result)

    def _update_application(self, device: Device) -> UpdateApplicationResult:
        """Update ``device`` to the local application version that replaces its own ("Update
        Application Program Version"). Every parameter of the old device is matched by
        ParameterRef number and set on the new one in the old application's order, its value or,
        without one, its old default, as an edit sets it (see ``carry_values``): a value the new
        version refuses is left out and logged, one whose calculations fail is kept and logged.
        Group objects of the same size carry over by ComObjectRef number with their flags,
        priority, datapoint type, description and links. Returns the outcome; raises
        :class:`ApplicationNotUpdated` when it cannot take place, before anything changed."""
        from xknxeditor.app.plugins.project.application_update import (
            carry_com_objects,
            carry_parameters,
            carry_values,
            chosen_values,
            in_application_order,
            module_instances,
            unstored_defaults,
            with_argument_values,
        )
        from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

        if reason := self.programming_conflict(device.node_id):
            raise ApplicationNotUpdated(NotUpdated.PROGRAMMING, reason)
        target = self.local_update_target(device)
        if (
            self._pid is None
            or device.app is None
            or target is None
            or target.application_id is None
            or target.application_version is None
        ):
            raise ApplicationNotUpdated(
                NotUpdated.NO_NEWER_VERSION, S.UPDATE_APP_NO_NEWER_VERSION
            )
        new_app = self._catalog.get_application(target.application_id)
        if new_app is None:
            raise ApplicationNotUpdated(
                NotUpdated.NOT_READABLE, S.UPDATE_APP_NOT_READABLE
            )
        old_ui = device.dynamic_ui
        # Store what a calculation anew wrote before reading the device's rows and before the
        # step, not into the updated device after it.
        self._store_calculated(edited=device)
        row = next(
            (r for r in self._svc.devices(self._pid) if r.id == device.node_id), None
        )
        if row is None:
            raise ApplicationNotUpdated(
                NotUpdated.NOT_READABLE, S.UPDATE_APP_NOT_READABLE
            )
        indexer = ApplicationIndexer(new_app.program)
        old_indexer = (
            old_ui.indexer
            if old_ui is not None
            else ApplicationIndexer(device.app.program)
        )
        stored_rows = in_application_order(
            [(p.ref_id, p.value) for p in row.parameters], old_indexer
        )
        parameters = carry_parameters(stored_rows, device.app.id, new_app.id, indexer)
        values = parameters.values
        stored = {ref for ref, _ in values}
        # Every parameter of the old device in the old application's order: its values and
        # the defaults of the parameters it holds none for, each as the parameter has it (a
        # module parameter that takes the value of an argument has the argument's).
        old_refs = (
            old_ui.parameter_ref_ids()
            if old_ui is not None
            else [
                ref
                for ref in old_indexer.parameter_refs
                if old_indexer.ref_owner.get(ref) is None
            ]
        )
        defaults = unstored_defaults(
            old_refs, (ref for ref, _ in stored_rows), device.app.id, old_indexer
        )
        old_values = in_application_order([*stored_rows, *defaults], old_indexer)
        if old_ui is not None:
            old_values = with_argument_values(old_values, old_ui)
        everything = carry_parameters(
            old_values, device.app.id, new_app.id, indexer
        ).values
        not_taken = 0
        refused_refs: set[str] = set()
        probe = self._initial_device(device.name, new_app, [])
        ui = probe.dynamic_ui
        if ui is not None:

            def refused(ref: str, value: str, message: str) -> None:
                self._log.warning(
                    "application update: value not taken over",
                    device=device.node_id,
                    parameter=ref,
                    value=value,
                    reason=message,
                )

            def failed(ref: str, value: str, message: str) -> None:
                self._log.warning(
                    "application update: calculation of a value taken over failed",
                    device=device.node_id,
                    parameter=ref,
                    value=value,
                    reason=message,
                )

            carried = carry_values(
                ui,
                everything,
                stored,
                module_instances(old_refs, device.app.id, new_app.id),
                refused,
                failed,
            )
            values = carried.values
            refused_refs = stored & carried.not_taken
            not_taken = len(refused_refs)
        # The change removes the binary data: what the new version has as well is given again.
        # Of the user's values those the new version has as they were.
        new_values = dict(values)
        chosen = chosen_values(row.parameters, old_ui) if old_ui is not None else {}
        binary_data = self._updated_binary_data(
            device,
            probe,
            row,
            {
                new: chosen[old]
                for new, old in parameters.old_refs.items()
                if old in chosen and new_values.get(new) == chosen[old]
            },
            target.id,
        )
        symbols = symbols_kept(device, probe, map(AddinDataEntry.of, row.addin_data))
        probe.release_dynamic_ui()
        instances, new_objects, _ = self._initial_rows(device.name, new_app, values)
        objects = carry_com_objects(
            row.com_objects,
            {co.id: co.object_size for co in device.com_objects},
            device.app.id,
            [(co.id, co.object_size) for co in new_objects],
            new_app.id,
        )
        step = functools.partial(
            self._svc.change_device_application,
            self._pid,
            device.node_id,
            hardware2program_ref_id=target.id,
            new_app_id=new_app.id,
            com_objects=[(co.id, None) for co in new_objects],
            module_instances=instances or None,
            parameters=values,
            com_object_data=objects.data,
            additional_addresses=new_app.facts.additional_addresses_count or 0,
            binary_data=binary_data.values(),
            addin_data=symbols,
            bus_interfaces=self._changed_bus_interfaces(device, new_app),
        )
        if reason := self._step_conflict(step):
            raise ApplicationNotUpdated(NotUpdated.PROGRAMMING, reason)
        # Named while the device still has its old application.
        lost = self._update_loss(
            device,
            row,
            old_indexer,
            {
                old
                for new, old in parameters.old_refs.items()
                if new not in refused_refs
            },
            objects.lost,
            {*binary_data, *(entry.app_id for entry in symbols)},
        )
        step()
        self._complete_ip_secrets(device.node_id, new_app, target.id)
        self._app_cache[target.id] = new_app
        self._bump()
        # Of the new application: calculated anew, as on the project's next open, so the device
        # stays as the update leaves it.
        self._calculate_anew({device.node_id}, now=True)
        # The values the device held that the new one took, and those it did not.
        kept = len(stored) - not_taken + objects.kept
        dropped = parameters.dropped + not_taken + objects.dropped
        self._log.info(
            "application updated",
            device=device.node_id,
            to_version=target.application_version,
            kept=kept,
            dropped=dropped,
        )
        return UpdateApplicationResult(
            new_version=target.application_version,
            kept=kept,
            dropped=dropped,
            lost=lost,
        )

    def _update_loss(
        self,
        device: Device,
        row: "DeviceRow",
        indexer: "ApplicationIndexer",
        taken: "Collection[str]",
        lost_objects: "Sequence[ComObjectRow]",
        kept_data: "Collection[str]",
    ) -> ApplicationUpdateLoss:
        """What an update removes from ``device``, stored as ``row``, of the application
        ``indexer`` indexes: the new one takes the parameters ``taken`` and the plug-in data
        ``kept_data`` (by its name or the id of its app), but not the group objects
        ``lost_objects``."""
        parameters: list[LostParameter] = []
        ui = None
        for stored in row.parameters:
            changed = stored.ref_id not in taken and has_other_value(stored, indexer)
            if not changed and not stored.customized_text:
                continue
            ui = device.get_ui() if ui is None else ui
            place, value = parameter_place(device, stored.ref_id, stored.value, ui)
            if changed:
                parameters.append(LostParameter(place, value))
            if stored.customized_text:
                parameters.append(LostParameter(place, stored.customized_text))
        names = self._object_names(device, lost_objects)
        settings = [
            names[lost.id] for lost in lost_objects if has_carried_settings(lost)
        ]
        # Older versions of B.E.G.'s app left more than one entry.
        data = list(
            dict.fromkeys(
                plugin_data_name(name)
                for name in (
                    *(r.name for r in row.binary_data),
                    *(r.app_id for r in row.addin_data),
                )
                if name not in kept_data
            )
        )
        return ApplicationUpdateLoss(
            parameters=tuple(parameters),
            links=tuple(self._links_of_objects(device, lost_objects)),
            group_objects=tuple(settings),
            channels=tuple(
                channel_names((row.extra_subtrees or {}).get("ChannelInstances"))
            ),
            plugin_data=tuple(data),
        )

    @staticmethod
    def _object_names(
        device: Device, objects: "Iterable[ComObjectRow]"
    ) -> dict[int, str]:
        """The stored group objects ``objects`` of ``device`` as the history names them, by id."""
        shown = {co.db_id: co for co in device.com_objects}
        return {
            row.id: object_history_target(device, co)
            if (co := shown.get(row.id)) is not None
            # In a module not shown now, whose instances share the ref id.
            else row.instance_ref_id or row.ref_id
            for row in objects
        }

    def _links_of_objects(
        self, device: Device, objects: "Sequence[ComObjectRow]"
    ) -> list[RemovedLink]:
        """The group address links of the stored group objects ``objects`` of ``device``."""
        names = self._object_names(device, objects)
        links: list[RemovedLink] = []
        for row in objects:
            for link in row.links:
                group = self.get_group_address(link.group_address_id)
                address = f"{group.address} {group.name}".strip() if group else "?"
                links.append(RemovedLink(names[row.id], address))
        return links

    def _changed_bus_interfaces(
        self, device: Device, new_app: Application
    ) -> dict[str, str]:
        """The ids the device's bus interfaces have in ``new_app``, by the stored ones: its
        tunnels keep their passwords, names and group addresses. A tunnel ``new_app`` does not
        have stays stored as it is, for the change back."""
        assert self._pid is not None and device.app is not None
        refs = self._svc.bus_interface_refs(self._pid, device.node_id)
        return self._bus_interface_names(refs, new_app, device.app)

    def _updated_binary_data(
        self,
        device: Device,
        updated: Device,
        row: "DeviceRow",
        chosen: "Mapping[str, str]",
        program: str,
    ) -> "dict[str, BinaryDataEntry]":
        """The binary data of ``updated``, ``device`` (stored as ``row``) after an application
        update: the saved data of a DALI gateway, with the parameter values ``chosen`` (see
        :func:`.dali_data.kept_by_update`), that of other manufacturers' tools that fits the new
        version (see :func:`.kept_data.tool_data_kept`; ``program`` is its hardware program), and
        a SmartTouch panel's navigation data, with what only the old one holds."""
        from xknxeditor.vendor.smarttouch.blob import BLOB_NAME

        entries = [BinaryDataEntry.of(entry) for entry in row.binary_data]
        kept = {
            **kept_by_update(device, updated, entries, chosen),
            **tool_data_kept(
                device, updated, entries, self.plugin_baggage_source(program)
            ),
        }
        if not self.is_smarttouch(updated):
            return kept
        navigation = self._smarttouch_blob(
            updated, self.device_binary_data(device, BLOB_NAME)
        )
        return (
            kept
            if navigation is None
            else {**kept, BLOB_NAME: BinaryDataEntry(BLOB_NAME, navigation)}
        )

    def change_application(self, device: Device, program: "ProgramSummary") -> bool:
        """See :meth:`_change_application`; holds the IO lock so it can run on a worker."""
        with self._io_lock:
            if self._edit_blocked(device.node_id):
                return False
            return self._change_application(device, program)

    def _change_application(self, device: Device, program: "ProgramSummary") -> bool:
        """Switch ``device`` to another application program of its hardware, starting from that
        application's defaults ("Change Application Program"). Returns whether it changed."""
        if self._pid is None or device.app is None or program.application_id is None:
            return False
        new_app = self._catalog.get_application(program.application_id)
        if new_app is None:
            self._log.warning(
                "change application: application not resolvable",
                device=device.node_id,
                application=program.application_id,
            )
            return False
        # What a calculation anew wrote belongs to the old application: stored before the step,
        # not into the changed device after it.
        self._store_calculated()
        module_instances, com_objects, _ = self._initial_rows(device.name, new_app, [])
        step = functools.partial(
            self._svc.change_device_application,
            self._pid,
            device.node_id,
            hardware2program_ref_id=program.id,
            new_app_id=new_app.id,
            com_objects=[(co.id, None) for co in com_objects],
            module_instances=module_instances or None,
            additional_addresses=new_app.facts.additional_addresses_count or 0,
            bus_interfaces=self._changed_bus_interfaces(device, new_app),
        )
        if self._step_blocked(step):
            return False
        step()
        self._complete_ip_secrets(device.node_id, new_app, program.id)
        self._app_cache[program.id] = new_app
        self._bump()
        # Of the new application: calculated anew, as on the project's next open.
        self._calculate_anew({device.node_id}, now=True)
        self._log.info(
            "application changed",
            device=device.node_id,
            old=device.app.id,
            new=new_app.id,
        )
        return True
