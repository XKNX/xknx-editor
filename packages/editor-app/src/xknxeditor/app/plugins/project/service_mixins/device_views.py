import io
import threading
import time
import zipfile
from collections.abc import (
    Callable,
    Collection,
    Iterable,
    Mapping,
)
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any

from xknxeditor.app.concurrency import (
    io_guarded,
    revision_cached,
)
from xknxeditor.app.device import (
    Device,
    UnloadedDevice,
    address_order,
    device_label,
)
from xknxeditor.app.device_info import device_app_version_text
from xknxeditor.app.device_plugins import ConfigurationApp, configuration_apps
from xknxeditor.app.device_snapshot import (
    SnapshotState,
    decode_snapshot,
    encode_snapshot,
    snapshot_key,
    snapshot_state,
)
from xknxeditor.app.plugin_providers import native_blob_names
from xknxeditor.app.plugins.project.applications_ahead import (
    applications_by_use,
)
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.device_compute import (
    _ComObjectOverrides,
    _compute_device,
    _DeviceInputs,
    _instance_refs,
    _module_instance_changes,
    _Recheck,
    _without_objects_of,
)
from xknxeditor.app.plugins.project.service_mixins.plugin_config import (
    _qualified_com_object_ref,
)
from xknxeditor.app.plugins.project.service_mixins.product_data import (
    BuildCancelled,
    _device_source_key,
)
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    _ProductSecurity,
    flags_let_send,
)
from xknxeditor.catalog.core.hardware import FactoryData
from xknxeditor.prod import Application
from xknxeditor.prod.gc_pause import gc_paused
from xknxeditor.proj import (
    ProjectWriteError,
)
from xknxeditor.proj.core.export_inputs import (
    TreeRow,
)
from xknxeditor.proj.core.service import BinaryDataEntry

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.project_diff import (
        DetailRow,
        DeviceSnap,
    )
    from xknxeditor.app.plugins.project.project_snapshot import ProjectRead
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.proj.core.service import (
        GroupAddressInfo as CoreGroupAddressInfo,
    )
    from xknxeditor.proj.core.service import (
        ProductTexts,
    )

__all__ = ["_RECHECK_IDLE_POLL", "_RECHECK_REST", "DeviceViewsMixin"]
# How often the evaluation in the background looks whether the user paused (seconds).
_RECHECK_IDLE_POLL = 0.1
# After each device the evaluation in the background rests this many times as long as the device
# took: it takes at most half of the time, so the editor stays responsive meanwhile.
_RECHECK_REST = 1.0


class DeviceViewsMixin(Declared):
    def calculated_devices(self) -> frozenset[int]:
        """The devices whose calculation anew changed values that are not stored yet."""
        with self._calculated_lock:
            return frozenset(self._calculated_pending)

    @io_guarded(lambda: None)
    def calculate_first(self, node_id: int) -> None:
        """Evaluate a device that was not evaluated since the project opened, whose calculation
        anew changes values: they are then stored (see ``take_calculated_values``)."""
        device = self.find_device_by_node_id(node_id)
        if device is not None and device.calculate_anew:
            _ = device.dynamic_ui

    def _refresh_device(self, node_id: int) -> bool:
        """Rebuild a single device's cached view in place (its com-objects changed), instead of
        discarding the whole device cache. A full structural rebuild re-evaluates every device's
        DynamicUI (``_build_device`` warms it per device), which is very slow on large projects; a
        function/mode change only affects the one edited device, so refresh just that entry. Caller
        bumps the revision. Returns whether the device was rebuilt."""
        if self._pid is None or self._devices_cache is None:
            return False
        # Built from the stored values: those a calculation anew changed are stored first.
        self._store_calculated(rebuilt=node_id)
        row = self._svc.device_row(self._pid, node_id)
        if row is None:
            return False
        rebuilt = self._build_device(row)
        self._store_snapshots()
        if rebuilt is None:
            return False
        for i, d in enumerate(self._devices_cache):
            if d.node_id == node_id:
                self._keep_rejected_inputs(d, rebuilt)
                if d.evaluated and self._shown_in_editor(node_id, rebuilt.app):
                    # Restored from its snapshot, as after a refused edit: its pages stay.
                    rebuilt.dynamic_ui  # noqa: B018 - evaluates it
                self._devices_cache[i] = rebuilt
                self._object_index = None
                self._note_senders(d, rebuilt)
                self._forget_replaced(d)
                return True
        return False

    def _bump_device(self, node_id: int) -> None:
        """:meth:`_bump` after an edit that changed what only this device is built from: the
        others stay as they are. All are read again when they are out of date anyway (as with
        a device just added), or when this one cannot be built."""
        current = (
            self._devices_cache is not None
            and self._devices_cache_version == self._version
        )
        self._bump(structural=not (current and self._refresh_device(node_id)))

    def _shown_in_editor(self, node_id: int, app: Application | None) -> bool:
        """Whether the editor shows the device, or did last: the selected one and those edited
        together with it."""
        if node_id in self._dynui_lru:
            return True
        if app is None or node_id not in self._selected_node_ids:
            return False
        return any(
            d.node_id == self._selected_node_id
            and d.app is not None
            and d.app.id == app.id
            for d in self._devices_cache or ()
        )

    @staticmethod
    def _keep_rejected_inputs(replaced: Device, device: Device) -> None:
        """Keep the rejected inputs, which are not stored, on the ``device`` built again. Both
        share them: the edit that built it adds and removes them on the ``replaced`` one."""
        if (
            replaced.app is not None
            and device.app is not None
            and replaced.app.id == device.app.id
        ):
            device.param_errors = replaced.param_errors
            device.param_inputs = replaced.param_inputs

    def _prepare_calculation(self, device: Device) -> None:
        """Have the device calculated anew by its first evaluation since the project opened (or
        since an undo or redo of its parameters, see _calculate_anew), as each evaluation of
        a device whose calculation is not current is, and the values that changes stored."""
        if device.native_objects is not None:
            return
        generation = self._load_generation

        def calculated(
            device: Device, changes: "ChangeSet", active_before: set[str]
        ) -> None:
            with self._calculated_lock:
                if generation != self._load_generation:
                    return
                self._calculated_anew.add(device.node_id)
                if not changes:
                    return
                if device.node_id in self._calculated_pending:
                    _, pending, active_before = self._calculated_pending[device.node_id]
                    for ref, (old, new) in changes.items():
                        pending[ref] = (pending[ref][0] if ref in pending else old, new)
                else:
                    pending = dict(changes)
                self._calculated_pending[device.node_id] = (
                    device,
                    pending,
                    active_before,
                )

        with self._calculated_lock:
            device.calculate_anew = device.node_id not in self._calculated_anew
        device.calculated_anew = calculated
        device.dynamic_ui_used = self._note_dynamic_ui_use

    def _calculate_anew(self, node_ids: Collection[int], *, now: bool = False) -> None:
        """Calculate the devices ``node_ids`` anew, as after an undo or redo of their
        parameters: those in use (evaluated since the project opened; with ``now`` all) at
        once, their values stored, the others at their first use. Called once the step's
        changes are applied (after a structural one, the devices are built again here)."""
        with self._calculated_lock:
            in_use = {n for n in node_ids if n in self._calculated_anew}
            self._calculated_anew.difference_update(node_ids)
        at_once = set(node_ids) if now else in_use
        for device in self.devices if at_once else self._devices_cache or []:
            if device.node_id in node_ids:
                device.calculate_anew = True
                if device.node_id in at_once:
                    device.dynamic_ui  # noqa: B018 - evaluates it
        if at_once:
            self._store_calculated()

    def _store_calculated(
        self,
        *,
        rebuilt: int | None = None,
        edited: Device | None = None,
        refresh: bool = True,
    ) -> None:
        """Store the values that calculations anew changed (see Device.calculate_anew), as a
        calculation stores what it writes: not as an undo step. With them, as with an edit,
        the module instances they make or end, and the group objects they activate or
        deactivate; such a device is built again (with ``refresh``, except ``rebuilt``, which its
        caller builds again, and ``edited``, which its caller goes on editing: that one takes
        over the new group objects). Compared with what the project has now: edits may have
        come since."""
        if self._pid is None or self._warnings_of_attempt is not None:
            return
        with self._calculated_lock:
            pending, self._calculated_pending = self._calculated_pending, {}
        stored_any = False
        rebuild: list[int] = []
        rows = {r.id: r for r in self._svc.devices(self._pid)} if pending else {}
        for node_id, (device, changes, active_before) in pending.items():
            values = [
                (ref, old, new)
                for ref, (old, new) in changes.items()
                if new is not None and new != old
            ]
            row = rows.get(node_id)
            if not values or device.app is None or row is None:
                continue
            app_id = device.app.id
            current = {_qualified_com_object_ref(co, app_id) for co in row.com_objects}
            new_instances, ended_instances = _module_instance_changes(
                device, app_id, [mi.instance_id for mi in row.module_instances]
            )
            target = _without_objects_of(
                device,
                self._com_object_target(device, active_before, current),
                ended_instances,
                app_id,
                current,
            )
            try:
                stored = self._svc.store_calculated_parameters(
                    self._pid,
                    node_id,
                    values,
                    com_object_target=None
                    if target is None
                    else [(r, None) for r in sorted(target)],
                    app_program_id=app_id,
                    module_instances=new_instances,
                    removed_module_instances=ended_instances,
                    binary_data=self._synced_binary_data(
                        device, {ref: new for ref, _, new in values}, backup=False
                    ),
                )
            except Exception as e:
                # A copy or a rebuild starts from the values before the calculation.
                with self._calculated_lock:
                    self._calculated_anew.discard(node_id)
                self._log.warning(
                    "calculated values not stored",
                    device_id=node_id,
                    error=f"{type(e).__name__}: {e}",
                )
                continue
            if stored:
                self._log.info(
                    "device calculated anew", device_id=node_id, values=stored
                )
                self._calculated_stored += len(stored)
                stored_any = True
                if (
                    refresh
                    and node_id != rebuilt
                    and (target is not None or new_instances or ended_instances)
                ):
                    rebuild.append(node_id)
        for node_id in rebuild:
            if edited is not None and node_id == edited.node_id:
                self._take_stored_objects(edited)
            else:
                self._refresh_device(node_id)
        if stored_any:
            self._bump(structural=False)

    def _take_stored_objects(self, device: Device) -> None:
        """Give the live ``device`` the group objects and module instances the project has for
        it now; its parameters stay as they are evaluated."""
        assert self._pid is not None
        row = self._svc.device_row(self._pid, device.node_id)
        stored = None if row is None else self._build_device(row)
        self._store_snapshots()
        if stored is None:
            return
        self._note_senders(device, stored)
        device.take_objects(stored)
        self._object_index = None

    @io_guarded(lambda: None)
    def take_calculated_values(self) -> None:
        """Store the values that calculations anew changed meanwhile (main thread, every
        frame)."""
        if self._calculated_pending:
            self._store_calculated()

    def _load_ahead_anew(self, dropped: Iterable[Application]) -> None:
        """The devices get other applications (any thread, with the lock held): stop loading the
        ones before ahead, begin again once the devices are built, and no longer keep those in
        ``dropped`` in memory that none uses any more."""
        self._applications_ahead.stop()
        self._ahead_generation = -1
        used = {id(app) for app in self._app_cache.values()}
        for app in dropped:
            if id(app) not in used:
                app.discard()

    @io_guarded(lambda: None)
    def load_applications_ahead(self) -> None:
        """Begin to load the open project's applications ahead, once it is open and the user
        pauses (main thread, every frame; see ApplicationsAhead). Not where so little memory is
        free that only one device stays evaluated (see set_resident_devices)."""
        if (
            self._ahead_generation == self._load_generation
            or not self.is_open
            or self.loading
            or self._devices_cache is None
            or self._devices_cache_version != self._version
            or self._dynui_keep <= 1
            or self.ui_busy()
            # Being evaluated again after an update, which loads them.
            or self._recheck_queue
        ):
            return
        self._ahead_generation = self._load_generation
        self._applications_ahead.start(applications_by_use(self._devices_cache))

    def _resolve_app(
        self, program_ref: str | None, application_ref: str | None = None
    ) -> Application | None:
        if program_ref is not None:
            cached = self._app_cache.get(program_ref)
            if cached is not None:
                return cached
            # Through the hardware program itself: a program loads its application whether or not a
            # catalog item lists it.
            app_id = self._catalog.get_program_application_id(program_ref)
            if app_id is not None:
                app = self._catalog.get_application(app_id)
                if app is not None:
                    self._app_cache[program_ref] = app
                    return app
                # The program is known but its application could not be loaded (app XML missing from
                # the stored archive, or a parser failure) - see the catalog logs for the cause.
                self._log.debug(
                    "resolve app: application not loadable",
                    program=program_ref,
                    app=app_id,
                )
            else:
                self._log.debug(
                    "resolve app: hardware program not in catalog",
                    program=program_ref,
                    hint=self._catalog.program_resolution_hint(program_ref),
                )
        # Fallback: resolve by the device's exact application-program ref. ETS resolves a device via
        # Hardware2ProgramRef -> ApplicationProgramRef; when the hardware program is not in the
        # catalog (old / reissued ids), the application itself may still be present under its own id.
        if application_ref is not None:
            cached = self._app_cache.get(application_ref)
            if cached is not None:
                return cached
            app = self._catalog.get_application(application_ref)
            if app is not None:
                self._app_cache[application_ref] = app
                self._log.debug(
                    "resolve app: resolved via application ref fallback",
                    program=program_ref,
                    application=application_ref,
                )
                return app
        return None

    def configuration_packages(
        self, application_id: str | None = None
    ) -> list[ConfigurationApp]:
        return [
            a
            for a in self._configuration_apps()
            if not application_id or a.applies_to(application_id)
        ]

    def _configuration_apps(self) -> list[ConfigurationApp]:
        """The device configuration apps among the open project's kept files."""
        if self._pid is None:
            return []
        if (
            self._configuration_app_cache is None
            or self._configuration_app_cache[0] != self._pid
        ):
            blob = self._svc.project(self._pid).imported_project_files
            files: dict[str, bytes] = {}
            if blob:
                with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                    files = {
                        name: archive.read(name)
                        for name in archive.namelist()
                        if name.lower().endswith(".etsapp")
                    }
            self._configuration_app_cache = (self._pid, configuration_apps(files))
        return self._configuration_app_cache[1]

    def _requires_download_plugin(self, program_ref: str | None) -> bool:
        if program_ref is None:
            return False
        cached = self._plugin_cache.get(program_ref)
        if cached is None:
            cached = self._catalog.requires_download_plugin(program_ref)
            self._plugin_cache[program_ref] = cached
        return cached

    def _factory_image_source(
        self, program_ref: str | None
    ) -> Callable[[], FactoryData | None] | None:
        """Gives the factory image of the product ``program_ref`` loads, read when needed."""
        if not program_ref:
            return None
        catalog = self._catalog
        return lambda: catalog.factory_image(program_ref)

    def _second_application_source(
        self, program_ref: str | None
    ) -> Callable[[], Application | None] | None:
        """Gives the second application program of the product ``program_ref`` loads, read
        when needed."""
        if not program_ref:
            return None
        catalog = self._catalog
        return lambda: catalog.second_application(program_ref)

    def plugin_baggage_source(
        self, program_ref: str | None
    ) -> Callable[[str], bytes | None] | None:
        """Reads a baggage of the product ``program_ref`` by its id (the archive is opened
        when one is first read); None for a product not in the catalog."""
        from xknxeditor.prod.baggage import Baggages

        source = self._catalog.get_program_source(program_ref) if program_ref else None
        if source is None:
            return None
        baggage: Baggages | None = None

        def read(reference: str) -> bytes | None:
            nonlocal baggage
            if baggage is None:
                baggage = Baggages.from_archive(*source)
            return baggage.file(reference)

        return read

    def _build_device(self, row: Any) -> Device | None:
        """The device of ``row``: from its snapshot when nothing it was derived from changed, else
        evaluated from its application (and a new snapshot made)."""
        content = _device_source_key(row)
        restored = self._restore_device(row, content)
        if restored is not None:
            self._build_keys[row.id] = content
            self._prepare_calculation(restored)
            return restored
        device = self._evaluate_device(row)
        if device is not None:
            self._build_keys[row.id] = content
        if device is not None and device.app is not None:
            source = self._application_source(device.app.id)
            if source is not None:
                self._new_snapshots[row.id] = (
                    snapshot_key(content, source),
                    encode_snapshot(
                        device.app,
                        device.com_objects,
                        device.get_visible_com_objects(),
                        native=device.native_objects is not None,
                        table_limits=device.table_limits,
                    ),
                )
        if device is not None:
            self._prepare_calculation(device)
        return device

    def _application_source(self, application_id: str) -> str | None:
        if application_id not in self._source_cache:
            self._source_cache[application_id] = self._catalog.application_source(
                application_id
            )
        return self._source_cache[application_id]

    def _stored_snapshot(self, device_id: int) -> tuple[str, str] | None:
        if self._pid is None:
            return None
        if self._snapshots is None:
            self._snapshots = self._svc.device_snapshots(self._pid)
        return self._snapshots.get(device_id)

    def _store_snapshots(self) -> None:
        """Store the snapshots made since the last call."""
        if self._pid is None or not self._new_snapshots:
            return
        snapshots, self._new_snapshots = self._new_snapshots, {}
        if self._warnings_of_attempt is not None:
            return
        try:
            self._svc.store_device_snapshots(self._pid, snapshots)
        except ProjectWriteError as e:
            # They only save time at the next opening; an edit tells the user.
            self._log.debug("device snapshots not stored", error=str(e))
            return
        except Exception as e:
            # Only the next open is slower without them.
            self._log.warning(
                "device snapshots not stored", error=f"{type(e).__name__}: {e}"
            )
            return
        if self._snapshots is not None:
            self._snapshots.update(snapshots)

    def _restore_device(self, row: Any, content: tuple[Any, ...]) -> Device | None:
        """The device of ``row`` from its stored snapshot, without loading its application;
        ``None`` when it has none that matches what the device is now built from."""
        if any(
            r.name in native_blob_names() or r.name == "PT2EtsPlugin"
            for r in row.binary_data
        ):
            return None
        stored = self._stored_snapshot(row.id)
        program_ref = row.hardware2program_ref_id
        if stored is None or program_ref is None:
            return None
        cached = self._app_cache.get(program_ref)
        cache_key = program_ref
        app_id = (
            cached.id
            if cached is not None
            else self._catalog.get_program_application_id(program_ref)
        )
        if app_id is None:
            app_id = getattr(row, "application_program_ref_id", None)
            if app_id is None:
                return None
            cache_key = app_id
            cached = self._app_cache.get(app_id)
        with self._loading_lock:
            if app_id in self._failed_loads:
                return None
        source = self._application_source(app_id)
        if source is None:
            return None
        state = snapshot_state(stored[0], content, source)
        if state is SnapshotState.OUTDATED:
            return None
        snapshot = decode_snapshot(stored[1])
        if snapshot is None:
            return None
        if snapshot.native or (
            snapshot.native is None
            and any(r.name == "BLOB_STRING" for r in row.binary_data)
        ):
            return None
        app = cached
        if app is None:
            app = self._catalog.unloaded_application(
                app_id,
                snapshot.application_name,
                snapshot.application_version,
                snapshot.manufacturer_id,
            )
            self._app_cache[cache_key] = app
        assert self._pid is not None
        try:
            pirs, mis, coirs = _instance_refs(row, app.id)
            device = Device(
                node_id=row.id,
                name=row.name,
                product_name=row.product_name or "",
                app=app,
                individual_address=self._svc.individual_address(self._pid, row.id)
                or "",
                description=row.description,
                com_objects=snapshot.com_objects,
                parameter_instance_refs=pirs,
                module_instances=mis,
                com_object_instance_refs=coirs,
                binary_data=list(getattr(row, "binary_data", []) or []),
                visible=snapshot.visible,
                second_application=self._second_application_source(program_ref),
                hardware2program_ref=program_ref,
                plugin_baggage=self.plugin_baggage_source(program_ref),
                order_number=getattr(row, "order_number", "") or "",
            )
        except (IndexError, ValueError) as e:
            self._log.debug("device snapshot unusable", device_id=row.id, error=str(e))
            return None
        device.table_limits = snapshot.table_limits
        device.download_plugin_required = self._requires_download_plugin(program_ref)
        device.factory_image = self._factory_image_source(program_ref)
        device.project_code_page = self.project_code_page
        device.configuration_app = next(
            (a.name for a in self._configuration_apps() if a.applies_to(app.id)),
            None,
        )
        if state is SnapshotState.OTHER_CODE:
            with self._recheck_lock:
                self._recheck_queue[row.id] = _Recheck(
                    device=device,
                    # Copies of the rows, which a commit expires: using them on the other thread
                    # would read them again in the main thread's session.
                    inputs=replace(
                        self._device_inputs(row, app.id),
                        binary_data=tuple(
                            BinaryDataEntry.of(entry) for entry in row.binary_data
                        ),
                    ),
                    content=content,
                    source=source,
                    data=stored[1],
                    generation=self._load_generation,
                )
        return device

    def _recheck(self) -> None:
        """Evaluate the devices opened from a snapshot of other code again, in the background."""
        if self._model_snapshot:
            return
        with self._recheck_lock:
            generation = self._load_generation
            if not self._recheck_queue or self._recheck_generation == generation:
                return
            self._recheck_generation = generation
        threading.Thread(
            target=self._recheck_devices,
            args=(generation,),
            name="snapshot-recheck",
            daemon=True,
        ).start()

    def _recheck_devices(self, generation: int) -> None:
        """Evaluate the queued devices of project ``generation`` one after the other, the selected
        device first; the main thread takes the results over (see take_rechecked_devices). Each
        device waits until the user pauses: the devices are shown from their snapshots meanwhile.
        After each device it rests as long as the device took (see _RECHECK_REST)."""
        rest_until = 0.0
        while True:
            while generation == self._load_generation:
                wait = (
                    _RECHECK_IDLE_POLL
                    if self.ui_busy()
                    else min(_RECHECK_IDLE_POLL, rest_until - time.monotonic())
                )
                if wait <= 0:
                    break
                time.sleep(wait)
            with self._recheck_lock:
                if generation != self._load_generation or not self._recheck_queue:
                    if self._recheck_generation == generation:
                        self._recheck_generation = -1
                    return
                selected = self._selected_node_id
                if selected is not None and selected in self._recheck_queue:
                    job = self._recheck_queue.pop(selected)
                else:
                    job = self._recheck_queue.pop(next(iter(self._recheck_queue)))
            app = job.device.app
            assert app is not None
            device: Device | None
            started = time.monotonic()
            try:
                # As the device build: the collector would rescan the many new objects over and over.
                with gc_paused(long_lived=True):
                    device = _compute_device(job.inputs, app)
            except Exception as e:
                # Kept as opened from its snapshot; the next open tries again.
                self._log.warning(
                    "device not evaluated again",
                    device_id=job.inputs.node_id,
                    app=app.id,
                    error=f"{type(e).__name__}: {e}",
                )
                device = None
            finished = time.monotonic()
            rest_until = finished + (finished - started) * _RECHECK_REST
            with self._recheck_lock:
                if generation == self._load_generation and device is not None:
                    self._rechecked.append((job, device))

    def _note_senders(self, before: Device, after: Device) -> None:
        """``after`` takes the place of ``before``: other group objects of it may be able to send
        (see ``data_secure_stamp``) without a write to the project's group objects."""
        silent = [
            {
                co.db_id
                for co in device.com_objects
                if co.db_id is not None and not flags_let_send(co.flags)
            }
            for device in (before, after)
        ]
        if silent[0] != silent[1]:
            self._sender_changes += 1

    @io_guarded(lambda: None)
    def take_rechecked_devices(self) -> None:
        """Take over the devices evaluated again in the background (main thread, every frame): a
        device whose group objects came out different replaces the one opened from its snapshot,
        and every one gets a snapshot of this code."""
        if not self._rechecked:
            return
        with self._recheck_lock:
            results, self._rechecked = self._rechecked, []
        changed = False
        learned: list[Device] = []
        for job, device in results:
            node_id = job.inputs.node_id
            cache = self._devices_cache
            if (
                job.generation != self._load_generation
                or cache is None
                or job.device.edited_in_place
                or self._build_keys.get(node_id) != job.content
            ):
                # Changed meanwhile, and evaluated again by that change.
                continue
            index = next((i for i, d in enumerate(cache) if d is job.device), None)
            if index is None:
                continue
            assert device.app is not None
            encode = partial(
                encode_snapshot,
                device.app,
                device.com_objects,
                device.get_visible_com_objects(),
                native=device.native_objects is not None,
            )
            self._new_snapshots[node_id] = (
                snapshot_key(job.content, job.source),
                encode(table_limits=device.table_limits),
            )
            if encode(table_limits=job.device.table_limits) == job.data:
                # Mostly only the limits are new, which an older editor did not store.
                if job.device.table_limits is None:
                    learned.append(job.device)
                elif job.device.table_limits != device.table_limits:
                    changed = True
                job.device.table_limits = device.table_limits
            else:
                # Evaluated from what was read at open: these may have been edited since, which
                # needs no new evaluation (see _reuse_device).
                device.name = job.device.name
                device.product_name = job.device.product_name
                device.description = job.device.description
                device.individual_address = job.device.individual_address
                # The project's rows in place of their copies.
                device.binary_data = job.device.binary_data
                self._log.info(
                    "device group objects changed by the new version",
                    device_id=node_id,
                    address=device.individual_address,
                )
                self._prepare_calculation(device)
                cache[index] = device
                self._object_index = None
                self._note_senders(job.device, device)
                changed = True
        self._store_snapshots()
        # Nothing shown changes for the devices that have room.
        if changed or (learned and self._outgrown_group_tables(learned)):
            self._bump(structural=False)

    def _evaluate_device(self, row: Any) -> Device | None:
        try:
            app = self._resolve_app(
                row.hardware2program_ref_id,
                getattr(row, "application_program_ref_id", None),
            )
        except Exception as e:
            # A broken/unsupported .knxprod (bad application XML) must not abort loading the whole
            # project — report it in the log and skip just this device.
            self._log.error(
                "failed to load device application (broken product data?)",
                device_id=row.id,
                name=row.name,
                program=row.hardware2program_ref_id,
                error=f"{type(e).__name__}: {e}",
            )
            return None
        if app is None:
            if self._without_application(row.hardware2program_ref_id):
                return self._build_device_without_application(row)
            self._log.warning(
                "skipping device: application not found",
                device_id=row.id,
                program=row.hardware2program_ref_id,
            )
            return None
        assert self._pid is not None
        try:
            # A legacy/static application (no <Dynamic> section) resolves fine but has no editable
            # parameter UI - the device shows up, just with an empty parameter tree (issue #51).
            # Accessing app.program here also forces the lazy parse; a failure (e.g. a shared
            # application whose archive is missing) is caught below and reported as this one device
            # being unloadable, not propagated so it aborts the whole project build.
            if getattr(app.program, "dynamic", None) is None:
                self._log.debug(
                    "device application has no dynamic parameter UI (legacy/static application)",
                    device_id=row.id,
                    app=app.id,
                )
            # A device that is shown would be evaluated again at once.
            shown = self._shown_in_editor(row.id, app)
            device = _compute_device(
                self._device_inputs(row, app.id), app, release=not shown
            )
            if shown and device.evaluated:
                self._note_dynamic_ui_use(device)
            self._build_keys[row.id] = _device_source_key(row)
            return device
        except Exception as e:
            # Building the device (evaluating its dynamic UI from the .knxprod) failed — log the
            # product/device and skip it rather than crashing the editor.
            self._log.error(
                "failed to build device from product data",
                device_id=row.id,
                name=row.name,
                program=row.hardware2program_ref_id,
                error=f"{type(e).__name__}: {e}",
            )
            return None

    def _device_inputs(
        self, row: Any, app_program_id: str, individual_address: str | None = None
    ) -> _DeviceInputs:
        """What the device of ``row`` is evaluated from besides its application. With
        ``individual_address`` it is a row read elsewhere (a project compared on another thread):
        nothing is read from the open project or the catalog then, and the product's download
        plugin, factory image and configuration app are left out."""
        pirs, mis, coirs = _instance_refs(row, app_program_id)
        compared = individual_address is not None
        if individual_address is None:
            assert self._pid is not None
            individual_address = self._svc.individual_address(self._pid, row.id) or ""
        program_ref = row.hardware2program_ref_id
        return _DeviceInputs(
            node_id=row.id,
            name=row.name,
            product_name=row.product_name or "",
            description=row.description,
            individual_address=individual_address,
            parameter_instance_refs=pirs,
            module_instances=mis,
            com_object_instance_refs=coirs,
            download_plugin_required=not compared
            and self._requires_download_plugin(program_ref),
            binary_data=tuple(getattr(row, "binary_data", []) or []),
            factory_image=None if compared else self._factory_image_source(program_ref),
            second_application=None
            if compared
            else self._second_application_source(program_ref),
            hardware2program_ref=program_ref,
            plugin_baggage=None
            if compared
            else self.plugin_baggage_source(program_ref),
            order_number=getattr(row, "order_number", "") or "",
            project_code_page=None if compared else self.project_code_page,
            configuration_app=None
            if compared
            else next(
                (
                    a.name
                    for a in self._configuration_apps()
                    if a.applies_to(app_program_id)
                ),
                None,
            ),
            com_objects=tuple(
                _ComObjectOverrides(
                    ref=_qualified_com_object_ref(co_row, app_program_id),
                    db_id=co_row.id,
                    text=co_row.text_override,
                    function_text=co_row.function_text_override,
                    description=co_row.description_override,
                    datapoint_type=co_row.datapoint_type_override,
                    priority=co_row.priority,
                )
                for co_row in row.com_objects
            ),
        )

    def _without_application(self, program_ref: str | None) -> bool:
        """Whether the product of ``program_ref`` has no application program at all."""
        return program_ref is not None and self._catalog.is_program_without_application(
            program_ref
        )

    def _build_device_without_application(self, row: Any) -> Device:
        """A device of a product without an application program (e.g. a power supply): no
        parameters and no group objects, only its name, address and description."""
        assert self._pid is not None
        device = Device(
            node_id=row.id,
            name=row.name,
            product_name=row.product_name or "",
            app=None,
            individual_address=self._svc.individual_address(self._pid, row.id) or "",
            description=row.description,
        )
        self._build_keys[row.id] = _device_source_key(row)
        return device

    def _reuse_device(self, row: Any, previous: dict[int, Device]) -> Device | None:
        """The already built device for ``row`` if it was not changed in place and nothing it was
        built from has changed since.

        Only its name, description and individual address are refreshed then. Rebuilding every
        device after e.g. an address change would load every application again."""
        old = previous.get(row.id)
        # Where _resolve_app keeps it.
        app = self._app_cache.get(
            row.hardware2program_ref_id or ""
        ) or self._app_cache.get(row.application_program_ref_id or "")
        if (
            old is None
            or old.edited_in_place
            or old.app is not app
            or self._build_keys.get(row.id) != _device_source_key(row)
            # Rows stored anew by an undo and a redo: the device holds the ones before.
            or list(old.binary_data) != list(row.binary_data)
        ):
            return None
        assert self._pid is not None
        old.name = row.name
        old.product_name = row.product_name or ""
        old.description = row.description
        old.individual_address = self._svc.individual_address(self._pid, row.id) or ""
        return old

    @property
    @io_guarded(list)
    def devices(self) -> list[Device]:
        if self._devices_cache is None or self._devices_cache_version != self._version:
            # Built from the stored values: those a calculation anew changed are stored first.
            self._store_calculated(refresh=False)
            previous = {d.node_id: d for d in self._devices_cache or []}
            devices: list[Device] = []
            unloaded: list[UnloadedDevice] = []
            if self._pid is not None:
                # Grouped by program, so the devices to evaluate need each application loaded once
                # (only the most recently used ones stay in memory).
                rows = sorted(
                    self._svc.devices(self._pid, with_contents=True),
                    key=lambda r: (r.hardware2program_ref_id or "", r.id),
                )
                total = len(rows)
                report = self.build_progress
                cancelled = self.build_cancelled
                started = time.monotonic()
                self._log.debug("building devices", total=total)
                # Building creates millions of long-lived objects; the cyclic garbage collector would
                # rescan all of them over and over, which dominates the load time.
                # Only the first build leaves them out of the later collections: a rebuild after
                # an edit would leave out what it replaces too, whose cycles then stay.
                first_build = self._devices_cache is None
                with gc_paused(long_lived=first_build and not self._model_snapshot):
                    for i, row in enumerate(rows, start=1):
                        if cancelled is not None and cancelled():
                            self._log.info("device build cancelled", built=i - 1)
                            raise BuildCancelled
                        device = self._reuse_device(
                            row, previous
                        ) or self._build_device(row)
                        if device is None:
                            unloaded.append(
                                UnloadedDevice(
                                    node_id=row.id,
                                    name=row.name or "",
                                    product_name=row.product_name or "",
                                    individual_address=self._svc.individual_address(
                                        self._pid, row.id
                                    )
                                    or "",
                                    program_ref=row.hardware2program_ref_id,
                                    description=row.description or "",
                                    application_ref=row.application_program_ref_id,
                                )
                            )
                        else:
                            if row.id in previous:
                                self._keep_rejected_inputs(previous[row.id], device)
                            devices.append(device)
                            # Verbose per-device trace: the build is otherwise a silent gap
                            # between "opening project" and "project opened".
                            self._log.debug(
                                "built device",
                                index=i,
                                total=total,
                                device_id=row.id,
                                address=device.individual_address,
                                name=device.name,
                            )
                        if report is not None:
                            label = (
                                device_label(device)
                                if device is not None
                                else (row.name or "")
                            )
                            report(i, total, label)
                self._store_snapshots()
                self._recheck()
                self._log.info(
                    "devices built",
                    built=len(devices),
                    skipped=total - len(devices),
                    seconds=round(time.monotonic() - started, 2),
                )
            devices.sort(key=lambda d: (address_order(d.individual_address), d.node_id))
            unloaded.sort(
                key=lambda d: (address_order(d.individual_address), d.node_id)
            )
            self._devices_cache = devices
            self._object_index = None
            reused = {id(d) for d in devices}
            for old in previous.values():
                if id(old) not in reused:
                    self._forget_replaced(old)
            self._unloaded_devices = unloaded
            self._devices_cache_version = self._version
            if self._pid is not None:
                self._deselect_deleted({d.node_id for d in (*devices, *unloaded)})
        return self._devices_cache

    @property
    def unloaded_devices(self) -> list[UnloadedDevice]:
        """Project devices whose application could not be loaded, shown without parameters."""
        _ = self.devices
        return self._unloaded_devices

    def application_ready(self, device: Device) -> bool:
        """Whether the parameters of ``device`` can be shown. If not, its application is loaded
        and its parameters are evaluated in the background and this answers ``False`` until they
        are (see DeviceLoader); a device restored from its snapshot loads its application only
        when it is used."""
        app = device.app
        if app is None or device.parameters_ready:
            return True
        with self._loading_lock:
            # Not once another load of it worked: its devices are then shown as any other.
            failed = app.id in self._failed_loads and not app.loaded
            generation = self._load_generation
        if not failed:
            return self._device_loader.ready(
                device, lambda: self._load_application(app, generation)
            )
        if app.id not in self._handled_failures:
            # Build its devices again from their application, which reports them as not
            # loadable, as a project open without snapshots does. Drop every cached wrapper for
            # this application id, not just this instance: two hardware programs can resolve to the
            # same application through separate wrappers, and the sibling would otherwise stay
            # cached and never rebuild (stuck on "Loading application program…").
            self._handled_failures.add(app.id)
            for key, cached in list(self._app_cache.items()):
                if cached.id == app.id:
                    del self._app_cache[key]
            self._bump()
        return False

    def _load_application(self, app: Application, generation: int) -> bool:
        """Load ``app`` (any thread); whether it could be loaded."""
        try:
            app.resolved()
        except Exception as e:
            self._log.error(
                "failed to load device application (broken product data?)",
                app=app.id,
                error=f"{type(e).__name__}: {e}",
            )
            with self._loading_lock:
                # A load started for an earlier project must not write into the current one.
                if generation == self._load_generation:
                    self._failed_loads.add(app.id)
            return False
        return True

    def find_device_by_node_id(self, node_id: int) -> Device | None:
        return next((d for d in self.devices if d.node_id == node_id), None)

    def device_app_version(self, node_id: int) -> str:
        """The device's application program version as ``major.minor``, empty when unknown."""
        device = self.find_device_by_node_id(node_id)
        return device_app_version_text(device) if device is not None else ""

    def device_product(self, node_id: int) -> tuple[str, str, str]:
        """``(manufacturer, product, hardware)`` of a device, empty strings when unknown."""
        device = self.get_device_info(node_id)
        if device is None:
            return ("", "", "")
        return (device.manufacturer_name, device.product_name, device.hardware_name)

    @io_guarded(dict)
    @revision_cached
    def product_texts(self) -> "dict[int, ProductTexts]":
        """Product name, order number and manufacturer of every device by its ``node_id``, also of
        those without product data: read once per state of the project."""
        return self._svc.product_texts(self._pid) if self._pid is not None else {}

    def find_device_by_address(self, address: str) -> Device | None:
        return next((d for d in self.devices if d.individual_address == address), None)

    def _products_for_security(self, pid: str) -> tuple[int, int]:
        """What stands for the products that count for what is secured. Once they are others than
        at the last call, it is decided anew: the core does so only after a write."""
        products = (self._structure, self._catalog.generation)
        if self._security_products != products:
            if self._security_products is not None:
                self._svc.set_security_context(pid, _ProductSecurity(self))
            self._security_products = products
        return products

    @io_guarded(list)
    def _grouped_addresses(self) -> list[tuple[int, "CoreGroupAddressInfo"]]:
        """The one read of all group addresses for their list and their tree: the same list until
        a write to the project that can change them (see ``address_writes``), a structural change
        or a change of the catalog, whose products count for what is secured."""
        if self._pid is None:
            return []
        stamp = (
            *self._products_for_security(self._pid),
            self._svc.address_writes(self._pid),
        )
        if self._grouped is None or self._grouped[0] != stamp:
            self._grouped = (stamp, self._svc.grouped_addresses(self._pid))
        return self._grouped[1]

    def _device_differences(
        self,
        mine: "tuple[ProjectRead, DeviceSnap]",
        theirs: "tuple[ProjectRead, DeviceSnap]",
        resolve_app: "Callable[[str | None, str | None], Application | None]",
        names: Mapping[str, str],
    ) -> "list[DetailRow] | None":
        """The parameters and group objects in which a device differs between two projects,
        each given as (project, device), as Compare Devices shows them; none when either device
        cannot be built from its application, and None when what is stored for them differs only
        in how a decimal number is written, or in a value one device has stored that the other
        has without storing it. ``names`` is what a group address of the other
        project is called in the open one where that differs: a link with it is the same."""
        from xknxeditor.app.float_format import same_number
        from xknxeditor.app.plugins.project.application_update import (
            is_decimal_ref,
            value_when_not_stored,
        )
        from xknxeditor.app.plugins.project.device_diff import (
            DeviceSnapshot,
            diff_devices,
            snapshot_device,
        )
        from xknxeditor.app.plugins.project.project_diff import DetailRow

        settings, other_settings = mine[1].settings, theirs[1].settings
        # The parameters stored with another value, then those of them that are decimal numbers
        # in both applications.
        decimals = settings.differing_parameters(other_settings)
        # The parameters stored on one side only that have the same value on the other.
        same_unstored: set[str] = set()

        def snapshot(
            read: "ProjectRead",
            snap: "DeviceSnap",
            names: Mapping[str, str],
            not_stored: Mapping[str, str],
        ) -> tuple[DeviceSnapshot, DeviceSnapshot] | None:
            """The device as it is shown, and with its group addresses called by ``names``.
            ``not_stored``: the parameters only the other device has stored, with their values."""

            def address(group_address_id: int) -> str:
                text = read.address(group_address_id)
                return names.get(text, text)

            row = read.rows[snap.id]
            app = resolve_app(
                row.hardware2program_ref_id,
                getattr(row, "application_program_ref_id", None),
            )
            if app is None:
                return None
            # Its evaluator is kept for reading the parameters: released, it would be built and
            # evaluated a second time.
            device = _compute_device(
                self._device_inputs(row, app.id, individual_address=snap.ia),
                app,
                release=False,
            )
            try:
                shown = snapshot_device(device, read.links_of, read.address)
                if (ui := device.dynamic_ui) is not None:
                    decimals[:] = [
                        ref for ref in decimals if is_decimal_ref(ref, ui.indexer)
                    ]
                    for ref, value in not_stored.items():
                        own = value_when_not_stored(ref, ui)
                        if own == value or (
                            own is not None
                            and is_decimal_ref(ref, ui.indexer)
                            and same_number(own, value)
                        ):
                            same_unstored.add(ref)
                if not names:
                    return shown, shown
                return shown, snapshot_device(device, read.links_of, address)
            finally:
                device.release_dynamic_ui()

        a = snapshot(*mine, {}, other_settings.parameters_only_here(settings))
        b = snapshot(*theirs, names, settings.parameters_only_here(other_settings))
        if a is None or b is None:
            return []
        shown, compared = diff_devices(a[0], b[0]), diff_devices(a[0], b[1])
        rows = [
            DetailRow(section, r.label, same.kind, r.a, r.b, r.stored)
            for section, shown_rows, compared_rows in (
                ("parameter", shown.parameters, compared.parameters),
                ("group_object", shown.com_objects, compared.com_objects),
            )
            for r, same in zip(shown_rows, compared_rows, strict=True)
            if same.kind != "same"
        ]
        if not rows and not settings.without_parameters(
            same_unstored
        ).differs_as_numbers(
            other_settings.without_parameters(same_unstored), decimals
        ):
            return None
        return rows

    def _committed_device(self, row: Any) -> Device | None:
        """A private device evaluated from ``row``'s stored values, for a reader that must not
        use the live one (its evaluator belongs to a running button script)."""
        try:
            app = self._resolve_app(
                row.hardware2program_ref_id,
                getattr(row, "application_program_ref_id", None),
            )
            if app is None:
                return None
            return _compute_device(self._device_inputs(row, app.id), app)
        except Exception as e:
            self._log.warning(
                "device not evaluated for the export",
                device_id=row.id,
                error=f"{type(e).__name__}: {e}",
            )
            return None

    def _export_tree_rows(self) -> list[TreeRow]:
        with self._io_lock:
            if self._pid is None:
                return []
            return [
                (row.id, row.group_object_tree, list(row.com_objects))
                for row in self._svc.devices(self._pid)
            ]

    def _retain_tree_evaluator(self, device_id: int) -> bool:
        return device_id in self._selected_node_ids or device_id in self._dynui_lru
