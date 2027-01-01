import functools
from collections.abc import (
    Callable,
    Mapping,
    Sequence,
)
from dataclasses import replace
from typing import TYPE_CHECKING, cast

from xknxeditor.app.concurrency import (
    io_guarded,
    raise_on_refusal,
)
from xknxeditor.app.device import (
    ComObject,
    Device,
    device_label,
)
from xknxeditor.app.plugins.connection.messages import S as CONNECTION_S
from xknxeditor.app.plugins.project.device_names import numbered_names
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.object_linking import sending_first
from xknxeditor.app.plugins.project.paste import (
    device_attributes,
    device_row,
    device_texts,
    object_setting_rows,
)
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.carry_over import (
    CopiedData,
    ObjectSettings,
    matching_object,
)
from xknxeditor.app.plugins.project.service_mixins.com_objects import (
    object_history_target,
)
from xknxeditor.app.plugins.project.service_mixins.device_compute import (
    _parameter_instance_refs,
)
from xknxeditor.app.plugins.project.service_mixins.plugin_copy import (
    CopiedParameters,
    OnLost,
    PluginData,
)
from xknxeditor.app.plugins.project.service_mixins.project_info import (
    _INSTALLATION,
)
from xknxeditor.app.plugins.project.service_mixins.security import (
    SecurityTablesFull,
)
from xknxeditor.app.plugins.project.service_mixins.topology import (
    additional_address_error_text,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    AddedDevices,
    Assignment,
    DeviceConfigClipboard,
    DeviceProduct,
    MissingLinks,
    RemovedLink,
)
from xknxeditor.prod import Application
from xknxeditor.proj import (
    AdditionalAddressError,
    IndividualAddressInUseError,
)
from xknxeditor.proj.core.addressing import (
    parse_ia,
)
from xknxeditor.proj.core.medium import (
    MEDIUM_NAMES,
    MEDIUM_TP,
    MediumError,
    device_fits,
    sub_segment_media,
)

if TYPE_CHECKING:
    from xknxeditor.proj.core.service import (
        AdditionalAddressInfo,
        DeviceInfo,
    )

__all__ = ["DevicesMixin", "_preferred_medium", "_stored_values"]


def _preferred_medium(media: set[str]) -> str:
    """The medium a new line for a device supporting ``media`` gets: TP when the device supports
    it, else the first of them in the order lines offer media."""
    if MEDIUM_TP in media:
        return MEDIUM_TP
    return next((medium for medium in MEDIUM_NAMES if medium in media), min(media))


def _stored_values(device: Device) -> list[tuple[str, str]]:
    """The parameter values ``device`` was built with."""
    return [
        (ref.ref_id, ref.value)
        for ref in device.parameter_instance_refs
        if ref.value is not None
    ]


# How often in a row a paste sets values again although no further one was taken.
_MAX_IDLE_PASSES = 5


def _differing(device: Device, params: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Those of ``params`` (ref_id, value) the device has another value for."""
    return [
        (ref, value) for ref, value in params if device.get_param_value(ref) != value
    ]


class DevicesMixin(Declared):
    def find_or_create_segment_for_address(
        self, individual_address: str, hardware2program_ref_id: str | None = None
    ) -> int | None:
        """Return the segment id for an address' area/line, creating them if absent.

        A fresh project only has area/line ``0.0``; recovering a device at e.g.
        ``1.1.5`` needs that area and line to exist first, otherwise setting the
        address silently fails. Parses ``area.line.device``: the device always goes on
        the line of its address, which is created when missing.

        With ``hardware2program_ref_id``, the segment suits the media the device's
        hardware supports: a new line gets such a medium (TP when the device supports
        it), an empty line of another medium is changed to it, and on a line with
        devices a sub-segment of a suitable medium is used, and added when the line has
        none and allows one. Otherwise it is the line's main segment, and adding a device
        it does not fit is refused as before. Raises ``MediumError`` for a medium the
        rules of the topology refuse."""
        if self._pid is None:
            return None
        try:
            area_num, line_num, _device = (
                int(part) for part in individual_address.split(".")
            )
        except ValueError:
            return None
        media = self._device_media(hardware2program_ref_id)
        preferred = _preferred_medium(media) if media else None
        topo = self._svc.topology(self._pid, _INSTALLATION)
        area = next((a for a in topo.areas if a.address == area_num), None)
        if area is None:
            self._svc.create_area(self._pid, _INSTALLATION, area_num, "")
            topo = self._svc.topology(self._pid, _INSTALLATION)
            area = next((a for a in topo.areas if a.address == area_num), None)
        if area is None:
            return None
        line = next((line for line in area.lines if line.address == line_num), None)
        if line is None:
            self._svc.create_line(
                self._pid, area.id, line_num, "", medium_type=preferred
            )
        elif preferred is not None and line.segments:
            main = min(line.segments, key=lambda s: (s.number, s.id))
            empty = not any(segment.devices for segment in line.segments)
            if empty and not device_fits(main.medium_type, media):
                self.set_line_medium(line.id, preferred)
        topo = self._svc.topology(self._pid, _INSTALLATION)
        area = next((a for a in topo.areas if a.address == area_num), None)
        line = (
            next((line for line in area.lines if line.address == line_num), None)
            if area is not None
            else None
        )
        if line is None or not line.segments:
            return None
        self._bump()
        segments = sorted(line.segments, key=lambda s: (s.number, s.id))
        if media:
            fitting = next(
                (s for s in segments if device_fits(s.medium_type, media)), None
            )
            if fitting is not None:
                return fitting.id
            # A line with devices keeps its medium: a sub-segment of a medium the device
            # supports, where the line allows one (e.g. RF devices behind a media coupler
            # on a TP line).
            allowed = [
                m for m in sub_segment_media(segments[0].medium_type) if m in media
            ]
            if allowed:
                return self.add_segment(
                    line.id, medium_type=_preferred_medium(set(allowed))
                )
        return segments[0].id

    def _device_media(self, hardware2program_ref_id: str | None) -> set[str]:
        """The media a device's hardware supports; empty when the catalog lacks the program,
        lists no media for it, or it is a coupler (whose placement the coupler rules
        decide)."""
        if not hardware2program_ref_id:
            return set()
        profile = self._catalog.program_media(hardware2program_ref_id)
        if profile is None:
            return set()
        media, coupler = profile
        return set() if coupler else set(media)

    def _initial_rows(
        self, name: str, app: Application, parameters: list[tuple[str, str]] | None
    ) -> tuple[list[tuple[str, str]], list[ComObject], list[tuple[str, str]]]:
        """The module instances, active group objects and stored parameter values of a new
        device of ``app`` with ``parameters`` (see :meth:`_initial_device`)."""
        init_device = self._initial_device(name, app, parameters)
        module_instances = init_device.get_module_instances()
        com_objects = list(init_device.com_objects)
        values = _stored_values(init_device)
        init_device.release_dynamic_ui()
        return module_instances, com_objects, values

    def _initial_device(
        self, name: str, app: Application, parameters: list[tuple[str, str]] | None
    ) -> Device:
        """A new device of ``app`` with ``parameters``, its module instances materialized.
        ``None``: one added new, which starts with the initial texts of its product as stored
        values. A list, also an empty one, is what the device has: nothing is added to it."""
        pirs = _parameter_instance_refs(parameters)
        # A module-scoped parameter override (…_M-100_MI-1_P-…) only routes into its module scope
        # once that scope has been materialized — building with parameter_instance_refs alone leaves
        # module channels on their raw application default, so the override is silently ignored and
        # the persisted com-object set is stale (its refs no longer exist once the override applies,
        # so _build_device prunes those channels on reload). Discover the module instances from a
        # first build, then rebuild with them so overrides take effect and the persisted set is
        # symmetric with _build_device. Non-module devices see an empty list and skip the second pass,
        # unless they start with initial texts, which only the first build finds.
        probe = Device(
            node_id=0,
            name=name,
            app=app,
            individual_address="",
            parameter_instance_refs=pirs,
        )
        module_instances = probe.get_module_instances()
        ui = probe.dynamic_ui
        if parameters is None and ui is not None and (texts := ui.initial_texts()):
            pirs = _parameter_instance_refs(texts)
        elif not (module_instances and parameters):
            return probe
        from xknxeditor.namespaces.intermediate.module_instance_t import (
            ModuleInstance as _MI,
        )

        # Drop the probe's heavy DynamicUI before building the second one, so peak memory holds
        # one evaluator, not two.
        del ui
        probe.release_dynamic_ui()
        return Device(
            node_id=0,
            name=name,
            app=app,
            individual_address="",
            parameter_instance_refs=pirs,
            module_instances=[
                _MI(id=instance_id, ref_id=ref_id)
                for instance_id, ref_id in module_instances
            ],
        )

    def add_device(
        self,
        product_ref_id: str,
        hardware2program_ref_id: str | None,
        name: str,
        app: Application | None,
        *,
        segment_id: int | None = None,
        address: int | None = None,
        parameters: list[tuple[str, str]] | None = None,
        addin_data: tuple[tuple[str, str, bytes, str], ...] = (),
        product: DeviceProduct | None = None,
        secure_commissioning: bool | None = None,
        with_additional_addresses: bool = True,
        require_additional_addresses: bool = False,
        space_id: int | None = None,
        no_address: bool = False,
        unassigned: bool = False,
        check_medium: bool = True,
        copied: CopiedData | None = None,
    ) -> int | None:
        """Add a device. A device that supports KNX Data Secure is commissioned securely by
        default when the project has a password (``secure_commissioning`` ``None``); ``True``
        activates it (the project needs a password, ``ProjectPasswordRequired`` otherwise),
        ``False`` adds it commissioned in the clear. The device gets the additional individual
        addresses its application has (its tunnelling addresses), the highest free ones of the
        line, unless ``with_additional_addresses`` is off; when the line has too few free, it is
        added without them, or with ``require_additional_addresses`` not at all
        (``AdditionalAddressError``). A device added to the space ``space_id`` goes on the
        space's Current Line when no ``segment_id`` is given, in the same undo step. Without
        ``address`` it gets the next free one of the line (a coupler x.y.0 when that is free, see
        :meth:`_starts_at_zero`), none with ``no_address``;
        ``unassigned`` adds it on no line, as does a project without lines. Raises
        ``MediumError`` when the device's hardware does not support the medium of the segment
        (not with ``check_medium`` off).
        ``parameters`` are the values the device has; with ``None`` it is a new one, which starts
        with the initial texts of its product.
        ``copied`` is what a copy has from its source. ``app`` is ``None`` for a product without an
        application program (e.g. a power supply): the device has its name and address only.
        Refused (``None``) when the device is a coupler that would make the security tables of
        another one larger than its application allows."""
        if self._pid is None:
            return None
        if app is None or not app.facts.is_secure_enabled:
            secure_commissioning = False
        elif secure_commissioning is None:
            secure_commissioning = self.project_password is not None
        product = product or DeviceProduct()
        copied = copied or CopiedData()
        if unassigned:
            segment_id, address, no_address = None, None, True
        else:
            if segment_id is None and space_id is not None:
                segment_id = self._svc.current_line_segment(self._pid, space_id)
            if segment_id is None:
                segment_id = self._default_device_segment_id()
            if segment_id is None:
                # The project has no line: the device goes on none, as an unassigned one.
                address = None
            elif check_medium:
                self.check_device_medium(
                    hardware2program_ref_id,
                    segment_id,
                    name
                    or product.product_name
                    or (app.name if app is not None else ""),
                )
        if address is None and not no_address and segment_id is not None:
            # Assign the next free individual address on the target line (standard behaviour), instead of
            # leaving the device address-less. Editable afterwards in Configure. If the line is full,
            # fall back to no address rather than failing the add.
            try:
                address = self._svc.next_free_individual_address_for_segment(
                    self._pid,
                    segment_id,
                    coupler=self._starts_at_zero(hardware2program_ref_id, segment_id),
                )
            except ValueError:
                address = None
        module_instances, init_objects = [], []
        if app is not None:
            module_instances, init_objects, values = self._initial_rows(
                name, app, parameters
            )
            if parameters is None:
                parameters = values
        com_objects: list[tuple[str, str | None]] = [
            (co.id, None) for co in init_objects
        ]
        pid = self._pid

        def add(additional: int) -> int:
            return self._svc.add_device(
                pid,
                segment_id,
                product_ref_id,
                name=name,
                address=address,
                hardware2program_ref_id=hardware2program_ref_id,
                application_program_ref_id=app.id if app is not None else None,
                addin_data=addin_data,
                parameters=parameters or None,
                com_objects=com_objects,
                module_instances=module_instances if module_instances else None,
                product_name=product.product_name,
                hardware_name=product.hardware_name,
                order_number=product.order_number,
                manufacturer_name=product.manufacturer_name,
                secure_commissioning=secure_commissioning,
                additional_addresses=additional,
                additional_texts=copied.additional_texts,
                channel_instances=copied.channel_instances,
                space_id=space_id,
            )

        additional = (
            app.facts.additional_addresses_count or 0
            if app is not None and with_additional_addresses
            else 0
        )
        has_texts = any(any(texts.values()) for texts in copied.additional_texts)
        # On no line they have no addresses yet: only the texts of a copy are kept.
        if address is None and not (segment_id is None and has_texts):
            additional = 0

        def add_with_addresses() -> int | None:
            try:
                return add(additional)
            except AdditionalAddressError as exc:
                if require_additional_addresses:
                    raise
                self._log.warning(
                    "device added without its additional addresses",
                    count=additional,
                    error=str(exc),
                )
                return add(0)

        def add_with_room() -> int | None:
            # Its additional addresses are in no table: they have no group address yet.
            if self._can_feed_segment(
                hardware2program_ref_id, address
            ) and self._place_full(functools.partial(add, 0)):
                return None
            return add_with_addresses()

        # A new coupler can be the Security Proxy of the devices already on its line.
        device_id = self._checked_steps(add_with_room, None)
        if device_id is None:
            return None
        if copied.ip_config:
            self._svc.set_fields(
                pid, [["device", device_id, {"ip_config": copied.ip_config}]]
            )
        if secure_commissioning and app is not None:
            self._ensure_ip_secrets(device_id, app, hardware2program_ref_id)
        if hardware2program_ref_id is not None and app is not None:
            self._app_cache[hardware2program_ref_id] = app
        self._bump()
        return device_id

    def add_same_devices(
        self,
        count: int,
        label: Callable[[int], str],
        *,
        product_ref_id: str,
        hardware2program_ref_id: str | None,
        app: Application | None,
        product: DeviceProduct,
        name: str = "",
        secure_commissioning: bool | None = None,
        space_id: int | None = None,
        segment_id: int | None = None,
    ) -> AddedDevices:
        """Add ``count`` devices of one product as :meth:`add_device` adds one, all on the same
        line, in one undo step named ``label(number added)``. The first one that is refused, or
        that would get no individual address as the line is full, ends it; the ones before it
        stay. They get ``name`` with a running number (see :func:`numbered_names`, which refuses
        a name that gets too long before anything is added), or none.
        Raises ``MediumError`` as :meth:`add_device`, nothing is added then."""
        names = numbered_names(name, count)
        added: list[int] = []
        if self._pid is None:
            return AddedDevices(added)
        segment_id = self._segment_for_new_device(segment_id, space_id)
        # The reason of a refusal is returned with the number, not shown on its own.
        token = raise_on_refusal.set(True)
        try:
            with self.one_undo_step(lambda: label(len(added)), atomic=True):
                for device_name in names:
                    if self._line_full(segment_id, hardware2program_ref_id):
                        return AddedDevices(added, line_full=True)
                    try:
                        node_id = self.add_device(
                            product_ref_id,
                            hardware2program_ref_id=hardware2program_ref_id,
                            name=device_name,
                            app=app,
                            product=product,
                            secure_commissioning=secure_commissioning,
                            space_id=space_id,
                            segment_id=segment_id,
                        )
                    except MediumError:
                        # The same for every device: the first one is refused already.
                        raise
                    except ValueError as exc:
                        return AddedDevices(added, refused=str(exc))
                    if node_id is None:
                        break
                    added.append(node_id)
        finally:
            raise_on_refusal.reset(token)
        return AddedDevices(added)

    def _segment_for_new_device(
        self, segment_id: int | None, space_id: int | None
    ) -> int | None:
        """The segment :meth:`add_device` puts a device on: the one given, else the Current Line
        of its space, else the default one."""
        if segment_id is None and space_id is not None and self._pid is not None:
            segment_id = self._svc.current_line_segment(self._pid, space_id)
        return self._default_device_segment_id() if segment_id is None else segment_id

    def _line_full(
        self, segment_id: int | None, hardware2program_ref_id: str | None
    ) -> bool:
        """Whether a new device on ``segment_id`` finds no free individual address."""
        if self._pid is None or segment_id is None:
            return False
        try:
            self._svc.next_free_individual_address_for_segment(
                self._pid,
                segment_id,
                coupler=self._starts_at_zero(hardware2program_ref_id, segment_id),
            )
        except ValueError:
            return True
        return False

    def set_device_name(self, node_id: int, old_name: str, new_name: str) -> None:
        self.set_device_text(node_id, name=new_name, expected_name=old_name)

    def set_device_description(
        self, node_id: int, old_description: str, new_description: str
    ) -> None:
        self.set_device_text(
            node_id, description=new_description, expected_description=old_description
        )

    def set_device_text(
        self,
        node_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        expected_name: str | None = None,
        expected_description: str | None = None,
    ) -> None:
        """Set a device's name, its description or both, as one undo step. Both are checked
        before either is written, so a conflict leaves no partial edit."""
        if self._pid is None:
            return
        current = self._svc.device(self._pid, node_id)
        # Treat an already applied value like an omitted field, even on a stale retry.
        if current.name == name:
            name = None
        if current.description == description:
            description = None
        if name is None and description is None:
            return
        if (
            name is not None
            and expected_name is not None
            and current.name != expected_name
        ):
            raise ValueError(S.DEVICE_NAME_CHANGED)
        if (
            description is not None
            and expected_description is not None
            and current.description != expected_description
        ):
            raise ValueError(S.DEVICE_DESCRIPTION_CHANGED)

        # Both fields are metadata. Update the live device without rebuilding its UI.
        dev = self.find_device_by_node_id(node_id)
        with self.one_undo_step(structural=False):
            if name is not None:
                self._svc.set_device_name(self._pid, node_id, name)
                if dev is not None:
                    dev.name = name
                else:
                    self._note_unloaded_text(node_id, name=name)
                self._bump(structural=False)
            if description is not None:
                self._svc.set_device_description(self._pid, node_id, description)
                if dev is not None:
                    dev.description = description
                else:
                    self._note_unloaded_text(node_id, description=description)
                self._bump(structural=False)

    def _note_unloaded_text(self, node_id: int, **texts: str) -> None:
        """Show the new ``texts`` of a device without product data: the devices are not built again
        for them."""
        self._unloaded_devices = [
            replace(device, **texts) if device.node_id == node_id else device
            for device in self._unloaded_devices
        ]

    def remove_device(self, node_id: int) -> None:
        """Delete a device (and its com-objects/links) from the project."""
        if self._pid is None or self._address_change_blocked(node_id):
            return
        step = functools.partial(self._svc.remove_device, self._pid, node_id)
        if self._step_blocked(step):
            return
        with self.noticing_outgrown():
            step()
        self._bump()

    def clone_device(
        self,
        node_id: int,
        count: int = 1,
        *,
        include_params: bool = True,
        include_links: bool = False,
        include_objects: bool = True,
        segment_id: int | None = None,
        address: int | None = None,
        require_additional_addresses: bool = False,
        unassigned: bool = False,
        on_lost: OnLost | None = None,
        link_plugin_groups: bool = True,
        include_place: bool = True,
    ) -> list[int]:
        """Create ``count`` copies of a device, as one undo step.

        Copies keep the source product/application and the device's texts and status; parameter
        values and the data of configuration plug-ins (see :meth:`copy_plugin_data`, ``on_lost``
        is told what they do not get; without ``link_plugin_groups`` the caller links the copy and
        calls :meth:`copy_plugin_groups` itself) are carried over when ``include_params`` (default), the
        settings of the group
        objects (flags, priority, datapoint type, texts) when ``include_objects`` (default; the
        flags and datapoint types of a Carel gateway come with its parameters), and
        group-address links when ``include_links``. They have its IP settings, channel names and
        texts of the additional addresses (see :meth:`copied_data`, ``on_lost`` is told what is
        missing), except without ``include_place``: a replacement has those of the device it
        replaces. They go to
        the segment ``segment_id`` (see :meth:`_segment_or_main`), else where
        :meth:`_segment_for_copy` says, with the device number ``address``, else the next free
        one; with ``unassigned`` on no line. ``require_additional_addresses``: see :meth:`add_device`. Raises ``MediumError``
        when the device may not go there, ``IndividualAddressInUseError`` for a taken
        ``address``. Refused, with nothing changed, when the security tables of a device have
        no room for the copies or the device's product data is missing (not when its product has
        no application, such as a power supply). Returns the new device node ids."""
        if self._pid is None:
            return []
        row = next((r for r in self._svc.devices(self._pid) if r.id == node_id), None)
        if row is None:
            return []
        app = self._resolve_app(
            row.hardware2program_ref_id, row.application_program_ref_id
        )
        if app is None and not self._without_application(row.hardware2program_ref_id):
            self._log.warning("cannot clone: application not resolved", device=node_id)
            self._refuse_edit(S.DEVICE_PRODUCT_DATA_MISSING)
            return []
        source = self.find_device_by_node_id(node_id)
        parameters = (
            self.parameters_to_copy(node_id) if include_params else CopiedParameters()
        )
        if parameters is None:
            self._log.warning("cannot clone: device not loaded", device=node_id)
            self._refuse_edit(S.DEVICE_PRODUCT_DATA_MISSING)
            return []
        source_links = (
            self._capture_links(source) if include_links and source is not None else []
        )
        # By number: without its parameters a copy can have other objects of the same number.
        settings = self.object_settings(source) if source is not None else []
        early_flags = (
            self._svc.com_object_flags_set(self._pid) if include_objects else {}
        )
        carel_objects = self.carel_object_settings(source) if source is not None else ()
        plugin_data = self.plugin_data(node_id) if include_params else PluginData()
        secure = self._svc.secure_commissioning(self._pid, node_id)
        label = row.name or row.product_name or (app.name if app is not None else "")
        program = row.hardware2program_ref_id
        if unassigned:
            target = None
        elif segment_id is None:
            target = self._segment_for_copy(node_id, program, label)
        else:
            target = self._segment_or_main(segment_id, program, label)

        def copy(suffix: str) -> int | None:
            assert self._pid is not None
            # Read for each copy: the one before has taken an IP address.
            copied = (
                self.copied_data(row, include_active=include_params)
                if include_place
                else CopiedData()
            )
            new_id = self.add_device(
                row.product_ref_id,
                row.hardware2program_ref_id,
                f"{row.name}{suffix}" if row.name else "",
                app,
                segment_id=target,
                address=address,
                unassigned=target is None,
                require_additional_addresses=require_additional_addresses,
                check_medium=segment_id is None,
                parameters=list(parameters.values) if include_params else None,
                addin_data=tuple(
                    (r.app_id, r.suffix, r.data, r.metadata_xml) for r in row.addin_data
                )
                if include_params
                else (),
                product=DeviceProduct(
                    product_name=row.product_name,
                    hardware_name=row.hardware_name,
                    order_number=row.order_number,
                    manufacturer_name=row.manufacturer_name,
                ),
                secure_commissioning=secure,
                copied=copied,
            )
            new_row = self._device_row(new_id) if new_id is not None else None
            if new_id is None or new_row is None:
                return None
            if on_lost is not None:
                self.tell_not_copied(row, new_row, copied, on_lost)
            parameters.tell_lost(on_lost)
            self.copy_plugin_data(new_id, plugin_data, on_lost)
            fields = [device_row(new_row, device_texts(row), device_attributes(row))]
            if include_objects:
                fields += object_setting_rows(row, new_row, early_flags)
            self._svc.set_fields(self._pid, fields)
            self._bump()
            if include_objects and not include_params:
                self.apply_object_settings(new_id, settings, reset=False)
            if include_params and not include_objects:
                self.apply_carel_objects(new_id, carel_objects)
            new_dev = self.find_device_by_node_id(new_id) if source_links else None
            if new_dev is not None:
                self._apply_links(new_dev, source_links, replace_matching=False)
                objects = new_dev.get_visible_com_objects()
                for wanted in settings:
                    copied = matching_object(objects, wanted.number, wanted.size)
                    if wanted.acknowledges and copied is not None and copied.db_id:
                        self.set_acknowledged(copied.db_id, wanted.acknowledges)
            if link_plugin_groups:
                kept = plugin_data.groups if include_links else ()
                self.copy_plugin_groups(
                    new_id, {ga: ga for ga in kept}, plugin_data, on_lost
                )
            return new_id

        def copies() -> list[int]:
            # All or nothing when a device being programmed can end it in the middle.
            atomic = self.programming_conflict(None) is not None
            # Without links too: a coupler can send as Security Proxy.
            with self.whole_copy(), self.one_undo_step(atomic=atomic):
                made = [
                    copy(" (copy)" if count <= 1 else f" (copy {i + 1})")
                    for i in range(max(1, count))
                ]
            return [new_id for new_id in made if new_id is not None]

        try:
            created = self._checked_steps(copies, [])
        except SecurityTablesFull as exc:
            self._refuse_edit(str(exc))
            return []
        self._log.info("device cloned", source=node_id, copies=len(created))
        return created

    def _segment_for_copy(
        self, node_id: int, hardware2program_ref_id: str | None, label: str
    ) -> int | None:
        """Where a copy of a device goes: where any new device does, or when it may not go there
        (an RF device next to a TP line) beside the device itself; None for on no line, also when
        the project has none. Raises ``MediumError`` (naming the device ``label``) when it may not
        go there either."""
        segment_id = self._default_device_segment_id()
        if segment_id is None:
            return None
        try:
            self.check_device_medium(hardware2program_ref_id, segment_id, label)
        except MediumError:
            own = self.device_segments().get(node_id)
            if own is not None:
                self.check_device_medium(hardware2program_ref_id, own, label)
            return own
        return segment_id

    def _segment_or_main(
        self, segment_id: int, hardware2program_ref_id: str | None, label: str
    ) -> int:
        """The segment ``segment_id``, or the main segment of its line when the device
        ``label`` does not suit a sub-segment's medium. As for an edited address, the coupler
        rules do not count. Raises ``MediumError`` when it suits neither."""
        try:
            self.check_device_medium(
                hardware2program_ref_id, segment_id, label, check_couplers=False
            )
        except MediumError:
            segment = self.find_segment(segment_id)
            line = self.find_line(segment.line_id) if segment is not None else None
            if line is None or line.main_segment_id is None:
                raise
            self.check_device_medium(
                hardware2program_ref_id,
                line.main_segment_id,
                label,
                check_couplers=False,
            )
            return line.main_segment_id
        return segment_id

    def copy_device_config(self, node_id: int) -> DeviceConfigClipboard | None:
        """Snapshot a device's parameter values, group object flags and group-address links for
        pasting onto another device of the same application."""
        # Here, as the DALI code is not needed to start the editor.
        from xknxeditor.app.gira_dali import lines_with_device_data

        if self._pid is None:
            return None
        device = self.find_device_by_node_id(node_id)
        if device is None:
            return None
        app_id = getattr(device.app, "id", None)
        if not app_id:
            return None
        copied = self.parameters_to_copy(node_id)
        if copied is None:
            return None
        row = self._svc.device_row(self._pid, node_id)
        params = dict(copied.values)
        if self.is_carel(device):
            params |= self.carel_values(device)
        links = self._capture_links(device)
        return DeviceConfigClipboard(
            app_id=app_id,
            source_label=device.name or getattr(device.app, "name", "") or "",
            params=list(params.items()),
            links=links,
            session=self.download_generation,
            addin_data=tuple(
                (r.app_id, r.suffix, r.data, r.metadata_xml) for r in row.addin_data
            )
            if row
            else (),
            objects=tuple(s.flags_only() for s in self.object_settings(device)),
            plugin_data=self.plugin_data(node_id),
            carel_types=tuple(
                replace(s, flags={}) for s in self.carel_object_settings(device)
            ),
            addresses={
                ga_id: self._group_address_text(ga_id)
                for ga_id in dict.fromkeys(ga_id for _, _, ga_id, _ in links)
            },
            copied=copied,
            dali_lines=lines_with_device_data(device),
        )

    def paste_device_config(
        self,
        node_id: int,
        clip: DeviceConfigClipboard,
        *,
        include_params: bool = True,
        include_links: bool = True,
        include_objects: bool = True,
        refused: list[str] | None = None,
        on_lost: OnLost | None = None,
        removed: list[RemovedLink] | None = None,
        missing: list[MissingLinks] | None = None,
    ) -> tuple[bool, int, int]:
        """Apply a copied configuration onto a device running the same application: its parameter
        values with the data of its configuration plug-ins (see :meth:`copy_plugin_data`,
        ``on_lost`` is told what the device does not get), the flags of its group objects (see
        :meth:`apply_object_settings`) and its links, as one undo step. Returns
        (ok, params_changed, links_mapped); ``ok`` is False when the target's application differs,
        when a device being programmed does not allow it, or when the security tables of a device
        have no room for it; nothing is changed then. ``refused`` gets the names of the
        group objects that do not take all of their flags, ``removed`` the links the device lost
        without getting others in their place (see :meth:`_links_lost`), ``missing`` those left
        out as their group addresses are deleted (see :meth:`paste_com_object_links`).
        A DALI line of a Gira / Insta gateway that has lamps or sensors keeps them all, with their
        names, groups and single devices; another gets the short addresses of all single devices
        from the source, also those at their default there. A DALI channel of a gateway with a gc16
        backup (MDT, Eelectron, …) that has lamps keeps the names, groups and types of its ECGs.
        The links of a configuration copied in another project are left out: their ids are other
        group addresses here. A B.E.G. DALI gateway that has a configuration keeps it, with the
        parameters that follow its device numbers."""
        from xknxeditor.app.gira_dali import (
            lines_with_devices,
            single_device_values,
            without_line_data,
        )
        from xknxeditor.app.plugin_blob_readers.dali_backup import gc16
        from xknxeditor.dali.gira import line_count

        if self._pid is None or self._edit_blocked(node_id):
            return (False, 0, 0)
        device = self.find_device_by_node_id(node_id)
        if device is None or getattr(device.app, "id", None) != clip.app_id:
            return (False, 0, 0)
        clip = replace(clip, params=self.without_beg_binding(device, clip.params))
        include_links = include_links and clip.session == self.download_generation
        pid = self._pid
        kept: list[ObjectSettings] = []
        own = self.own_object_settings(device) if include_params else None
        carel = include_params and self.is_carel(device)
        carel_objects = self.object_settings(device) if carel else []
        linked = self._linked_objects(device) if removed is not None else {}
        gone: list[MissingLinks] = []
        own_lines = lines_with_devices(device) if include_params else frozenset[int]()
        params = without_line_data(device, clip.params, own_lines)
        # Left out before they are stored: the saved data follows the parameters.
        own_channels = (
            gc16.channels_with_lamps(self.plugin_data(node_id).entries)
            if include_params
            else frozenset[int]()
        )
        own_lamps = gc16.lamp_parameters(device, params, own_channels)
        params = [item for item in params if item[0] not in own_lamps]
        lamps_left = (
            bool(own_lines & clip.dali_lines)
            or bool(own_channels & gc16.channels_with_lamps(clip.plugin_data.entries))
            or gc16.names_lamps(device, own_lamps)
        )
        # Only some of them could give one lamp to two single devices.
        singles = single_device_values(
            device, params, set(range(line_count(clip.app_id))) - own_lines
        )
        stored = {ref for ref, _ in params}
        params += [item for item in singles.items() if item[0] not in stored]

        def paste() -> tuple[bool, int, int]:
            # All or nothing when a device being programmed can end it in the middle.
            atomic = self.programming_conflict(None) is not None
            # Its flags can let objects send that are linked already. Not structural: each edit
            # builds the device again, and no other one changes.
            with (
                self.whole_copy(),
                self.one_undo_step(atomic=atomic, structural=False),
            ):
                params_changed = (
                    self._apply_params(node_id, params) if include_params else 0
                )
                if include_params:
                    params_changed += self._apply_hidden_params(node_id, singles)
                if carel:
                    self.keep_resized_objects(node_id, carel_objects)
                    self.apply_carel_objects(node_id, clip.carel_types)
                if include_params:
                    clip.copied.tell_lost(on_lost)
                    if lamps_left and on_lost is not None:
                        on_lost(clip.copied.label, S.COPY_LOST_DALI_DEVICES)
                plugin_copied = include_params and self.copy_plugin_data(
                    node_id, clip.plugin_data, on_lost, links=include_links
                )
                if include_objects:
                    kept.extend(
                        self.apply_object_settings(node_id, clip.objects, reset=True)
                    )
                links_mapped = 0
                if include_links:
                    device = self.find_device_by_node_id(node_id)
                    # The panel has lost its own links already: a refused one ends the paste.
                    ends = plugin_copied and clip.plugin_data.holds_links
                    token = raise_on_refusal.set(ends or raise_on_refusal.get())
                    try:
                        if device is not None:
                            links_mapped = self._apply_links(
                                device,
                                clip.links,
                                replace_matching=True,
                                addresses=clip.addresses,
                                missing=gone,
                            )
                    finally:
                        raise_on_refusal.reset(token)
                if plugin_copied:
                    self.copy_plugin_groups(
                        node_id,
                        {ga: ga for ga in clip.plugin_data.groups}
                        if include_links
                        else {},
                        clip.plugin_data,
                        on_lost,
                    )
                    if own is not None:
                        self.keep_own_object_settings(node_id, own)
                if include_params:
                    row = self._svc.device_row(pid, node_id)
                    assert row is not None
                    apps = {r.app_id for r in row.addin_data} | {
                        a for a, _, _, _ in clip.addin_data
                    }
                    for app_id in apps:
                        entries: dict[str, bytes | None] = {
                            r.suffix: None for r in row.addin_data if r.app_id == app_id
                        }
                        entries.update(
                            {
                                key: data
                                for app, key, data, _ in clip.addin_data
                                if app == app_id
                            }
                        )
                        self._svc.set_device_addin_data(
                            pid,
                            node_id,
                            app_id,
                            entries,
                            metadata={
                                key: xml
                                for app, key, _, xml in clip.addin_data
                                if app == app_id
                            },
                        )
            return (True, params_changed, links_mapped)

        try:
            done, params_changed, links_mapped = self._checked_steps(
                paste, (False, 0, 0)
            )
        except SecurityTablesFull as exc:
            self._refuse_edit(str(exc))
            return (False, 0, 0)
        if not done:
            return (False, 0, 0)
        if refused is not None:
            refused.extend(settings.label for settings in kept)
        if missing is not None:
            missing.extend(gone)
        if removed is not None:
            removed.extend(self._links_lost(node_id, linked, replaced=include_links))
        self._bump(structural=False)
        self._log.info(
            "paste device config",
            target=node_id,
            params=params_changed,
            links=links_mapped,
        )
        return (True, params_changed, links_mapped)

    def _linked_objects(self, device: Device) -> dict[int, tuple[str, list[int]]]:
        """The device's linked group objects by number: each as the history names it, with the
        ids of its group addresses."""
        linked: dict[int, tuple[str, list[int]]] = {}
        for co in device.com_objects:
            if co.db_id is None:
                continue
            groups = [
                link.group_address_id
                for link in self.get_links_for_com_object(co.db_id)
            ]
            if groups:
                name = object_history_target(device, co)
                linked.setdefault(co.number, (name, []))[1].extend(groups)
        return linked

    def _links_lost(
        self,
        node_id: int,
        before: dict[int, tuple[str, list[int]]],
        *,
        replaced: bool,
    ) -> list[RemovedLink]:
        """The links of ``before`` (see :meth:`_linked_objects`) the device no longer has.
        ``replaced``: it got the links of another device, so an object that has links now lost
        its own on purpose."""
        device = self.find_device_by_node_id(node_id)
        now = self._linked_objects(device) if device is not None else {}
        lost: list[RemovedLink] = []
        for number, (name, groups) in before.items():
            kept = now[number][1] if number in now else []
            if replaced and kept:
                continue
            for ga_id in groups:
                if ga_id in kept:
                    continue
                lost.append(RemovedLink(name, self._group_address_text(ga_id)))
        return lost

    def _group_address_text(self, ga_id: int) -> str:
        """The address and name of a group address for a message ("?": there is none)."""
        group = self.get_group_address(ga_id)
        return f"{group.address} {group.name}".strip() if group else "?"

    def _capture_links(self, device: Device) -> list[tuple[int, str, int, bool]]:
        """Snapshot a device's group-address links as
        (com_object_number, com_object_size, group_address_id, is_sending)."""
        out: list[tuple[int, str, int, bool]] = []
        for co in device.get_visible_com_objects():
            if co.db_id is None:
                continue
            for link in self.get_links_for_com_object(co.db_id):
                out.append(
                    (co.number, co.object_size, link.group_address_id, link.is_sending)
                )
        return out

    def _apply_links(
        self,
        device: Device,
        links: list[tuple[int, str, int, bool]],
        *,
        replace_matching: bool,
        addresses: Mapping[int, str] | None = None,
        missing: list[MissingLinks] | None = None,
    ) -> int:
        """Attach captured links to a device's com-objects, matched by number (guarded by object
        size). When ``replace_matching``, a matched com-object's existing links are replaced (see
        :meth:`paste_com_object_links`, also for ``addresses`` and ``missing``). Returns how
        many com-objects were (re)linked."""
        by_number = {
            co.number: co
            for co in device.get_visible_com_objects()
            if co.db_id is not None
        }
        grouped: dict[int, tuple[str, list[tuple[int, bool]]]] = {}
        for number, size, ga_id, is_sending in links:
            grouped.setdefault(number, (size, []))[1].append((ga_id, is_sending))
        mapped = 0
        for number, (size, gas) in grouped.items():
            nco = by_number.get(number)
            if nco is None or nco.db_id is None:
                continue
            if size and nco.object_size and size != nco.object_size:
                continue
            if replace_matching:
                mapped += self.paste_com_object_links(
                    nco.db_id, gas, addresses or {}, missing=missing
                )
                continue
            for ga_id, is_sending in sending_first(gas):
                self.link_com_object_to_ga(nco.db_id, ga_id, is_sending=is_sending)
            mapped += 1
        return mapped

    def paste_com_object_links(
        self,
        com_object_id: int,
        links: list[tuple[int, bool]],
        addresses: Mapping[int, str],
        *,
        replace: bool = True,
        missing: list[MissingLinks] | None = None,
    ) -> bool:
        """Link a group object to the copied ``links`` (each the id of a group address with
        whether it sends on it), in place of those it has or, without ``replace``, beside them:
        it goes on sending on its own then. Those of group addresses deleted since are left out;
        when none is left, the object keeps the links it has. ``missing`` gets what was left
        out, named by ``addresses`` (the texts by their ids when copied). Returns whether the
        object has the links that are left; one that is refused is told as usual. While another
        thread has the project, nothing is linked and nothing counts as deleted."""
        with self.reading() as held:
            return held and self._paste_com_object_links(
                com_object_id, links, addresses, replace=replace, missing=missing
            )

    def _paste_com_object_links(
        self,
        com_object_id: int,
        links: list[tuple[int, bool]],
        addresses: Mapping[int, str],
        *,
        replace: bool,
        missing: list[MissingLinks] | None,
    ) -> bool:
        left = [link for link in links if self.has_group_address(link[0])]
        kept = bool(links) and not left
        before = [] if replace else self.get_links_for_com_object(com_object_id)
        if kept:
            done = False
        elif replace:
            done = self.replace_com_object_links(com_object_id, left)
        else:
            done = self._add_com_object_links(com_object_id, left, before)
        if missing is None or len(left) == len(links):
            return done
        gone = [link for link in links if link not in left]
        sends_on = ""
        if (
            done
            and any(sending for _, sending in gone)
            and not any(link.is_sending for link in before)
        ):
            now = self.get_links_for_com_object(com_object_id)
            sends_on = next(
                (
                    self._group_address_text(a.group_address_id)
                    for a in now
                    if a.is_sending
                ),
                "",
            )
        missing.append(
            MissingLinks(
                self._object_history_target_of(com_object_id),
                tuple(addresses.get(ga_id, "?") for ga_id, _ in gone),
                kept=kept,
                sends_on=sends_on,
            )
        )
        return done

    def _add_com_object_links(
        self,
        com_object_id: int,
        links: list[tuple[int, bool]],
        existing: Sequence[Assignment],
    ) -> bool:
        """Link a group object to those of ``links`` it is not linked to yet, sending only when
        none of the ``existing`` ones does. Returns whether all were made."""
        linked = {link.group_address_id for link in existing}
        has_sender = any(link.is_sending for link in existing)
        done = True
        for ga_id, is_sending in sending_first(links):
            if ga_id in linked:
                continue
            sending = is_sending and not has_sender
            made = self.link_com_object_to_ga(com_object_id, ga_id, is_sending=sending)
            done = done and made is not None
            linked.add(ga_id)
            has_sender = has_sender or sending
        return done

    def replace_com_object_links(
        self, com_object_id: int, links: list[tuple[int, bool]]
    ) -> bool:
        """Link a group object to the group addresses ``links`` (each with whether it sends on
        it) in place of those it has, as one undo step. When one of them is refused, which is
        told as usual, it keeps the links it has. Returns whether it was done."""

        class Refused(Exception):
            pass

        try:
            with (
                self.noticing_unsecured(),
                self.one_undo_step(atomic=True, structural=False),
            ):
                for assignment in self.get_links_for_com_object(com_object_id):
                    self.unlink_com_object_from_ga(assignment.id)
                if self.get_links_for_com_object(com_object_id):
                    raise Refused
                for ga_id, is_sending in sending_first(links):
                    if (
                        self.link_com_object_to_ga(
                            com_object_id, ga_id, is_sending=is_sending
                        )
                        is None
                    ):
                        raise Refused
        except Refused:
            return False
        return True

    def _apply_params(self, node_id: int, params: list[tuple[str, str]]) -> int:
        """Transfer (ref_id, value) overrides to a single device: calculations run, validations do
        not, and values the device rejects are skipped. One value can switch on the parameter of
        another that comes before it, or take back one that was set: the values the device then
        takes are set again, until none is left. Each time is an edit of its own, as the
        parameters of a channel can count as shown only once its group objects are stored; the
        caller makes them one undo step. A Carel gateway, which shows the parameters of at most
        one datapoint, gets them as they are. Returns the number of values changed."""
        from xknxeditor.app.native_pages import NativeConfirmationRequired

        device = self.find_device_by_node_id(node_id)
        if device is None:
            return 0
        if self.is_carel(device):
            edits = _differing(device, params)
            changes = self.edit_params(device, edits, mode="raw", skip_invalid=True)
            return sum(1 for ref, _ in edits if ref in changes)
        # All that was changed, calculated values too: the value before, and the one now.
        changed: dict[str, tuple[str | None, str | None]] = {}
        given: set[str] = set()
        # Values that take each other back come round to those the device had at some time: it
        # ends there, so that the same paste again ends with the same values.
        seen: set[tuple[str | None, ...]] = set()
        taken: set[str] = set()
        idle = 0
        while edits := _differing(device, params):
            values = tuple(device.get_param_value(ref) for ref, _ in params)
            if values in seen:
                break
            left = {ref for ref, _ in edits}
            dyn = device.dynamic_ui
            if seen and (
                dyn is None or left.isdisjoint(dyn.active_parameter_ref_ids())
            ):
                break
            # They need not come round: a calculation can go on counting.
            new = {ref for ref, _ in params if ref not in left} - taken
            idle = 0 if new else idle + 1
            if idle > _MAX_IDLE_PASSES:
                break
            taken |= new
            try:
                changes = self.edit_params(
                    device, edits, mode="transfer", skip_invalid=True
                )
            except NativeConfirmationRequired:
                if not seen:
                    raise
                break  # cannot be asked here: left out like a value that is not taken
            seen.add(values)
            if not changes:
                break
            given |= left
            for ref, (old, now) in changes.items():
                changed[ref] = (changed[ref][0] if ref in changed else old, now)
            device = self.find_device_by_node_id(node_id)
            if device is None:
                break
        return sum(
            1 for ref, (old, now) in changed.items() if ref in given and old != now
        )

    def _apply_hidden_params(self, node_id: int, values: dict[str, str]) -> int:
        """Set those of ``values`` the device did not take as their parameters are not shown now,
        with what is calculated from them. Returns their number."""
        device = self.find_device_by_node_id(node_id)
        if device is None or not (edits := _differing(device, list(values.items()))):
            return 0
        self.edit_params(device, edits, mode="raw")
        self.recalculate_params(node_id, [ref for ref, _ in edits])
        return len(edits)

    def set_device_individual_address(
        self,
        node_id: int,
        old_address: str,
        new_address: str,
    ) -> bool:
        """Persist a new individual address. Returns ``True`` on success, ``False`` when rejected
        (e.g. the address is already used), after the user was told why (an MCP call gets a
        ``ValueError`` with the reason instead), so the caller can avoid mutating its live device
        object with an address the project never accepted. Raises ``MediumError`` when the address
        moves the device to a line whose medium its hardware does not support."""
        if (
            self._pid is None
            or old_address == new_address
            or self._address_change_blocked(node_id)
        ):
            return False
        self._check_line_medium(node_id, new_address)
        step = functools.partial(
            self._svc.set_individual_address,
            self._pid,
            node_id,
            new_address,
            couplers=self._line_couplers(),
        )
        if self._step_blocked(step) or (
            not self._only_renumbers(node_id, new_address) and self._place_full(step)
        ):
            return False
        try:
            step()
        except (KeyError, ValueError) as e:
            # told: the user gets the reason below instead of a toast of this record.
            reason = self._address_refusal(new_address, e)
            self._log.warning(
                "could not set individual address",
                address=new_address,
                error=str(e),
                told=reason,
            )
            self._refuse_edit(reason)
            return False
        self._bump()
        return True

    def _only_renumbers(self, node_id: int, address: str) -> bool:
        """Whether ``address`` gives the device only another device number on its line, which makes
        no security table larger. Not from or to 0, the number of the coupler that feeds a line,
        and not away from an address another device has too (an imported project can have that):
        the tables hold such an address only once."""
        pid = cast(str, self._pid)
        try:
            area, line, number = parse_ia(address)
            old = self._svc.device_placement(pid, node_id).address
        except (KeyError, ValueError):
            return False
        if not (old and number) or self.device_lines().get(node_id) != f"{area}.{line}":
            return False
        return not self._svc.shares_individual_address(pid, node_id)

    def _address_refusal(self, address: str, error: Exception) -> str:
        """The message for an individual address the project did not accept."""
        if isinstance(error, IndividualAddressInUseError):
            devices = (*self.devices, *self.unloaded_devices)
            used = (device_label(d) for d in devices if d.individual_address == address)
            return S.TOPOLOGY_ADDRESS_IN_USE.format(address=next(used, address))
        if isinstance(error, AdditionalAddressError):
            return additional_address_error_text(error)
        if isinstance(error, KeyError):
            return S.ADDRESS_NO_LINE.format(line=address.rpartition(".")[0])
        # In quotes, as the text can be empty.
        return CONNECTION_S.USB_ADDRESS_INVALID.format(address=f"'{address}'")

    def next_free_device_number(self, area_number: int, line_number: int) -> int | None:
        """The lowest device number of the line ``area_number.line_number`` that no device and no
        additional address uses; ``None`` when the line does not exist or is full."""
        if self._pid is None:
            return None
        line = next(
            (
                line
                for area in self._svc.topology(self._pid, _INSTALLATION).areas
                if area.address == area_number
                for line in area.lines
                if line.address == line_number
            ),
            None,
        )
        if line is None:
            return None
        try:
            return self._svc.next_free_individual_address(self._pid, line.id)
        except ValueError:
            return None

    def additional_address_count(self, device: Device) -> int:
        """How many additional individual addresses the device's application has (its tunnelling
        addresses), or 0 for a device without an application."""
        if device.app is None:
            return 0
        return device.app.facts.additional_addresses_count or 0

    @io_guarded(dict)
    def get_device_infos(self) -> "dict[int, DeviceInfo]":
        """What :meth:`get_device_info` tells of every device, by node id, read together. Not
        cached: for a view that shows all devices and keeps what it made of them."""
        if self._pid is None:
            return {}
        return self._svc.device_infos(self._pid)

    @io_guarded(dict)
    def additional_addresses_in_use(self) -> dict[int, dict[int, str]]:
        """The additional individual addresses of every device that are set, by node id and by
        their index, read together. Not cached."""
        if self._pid is None:
            return {}
        return self._svc.additional_addresses_in_use(self._pid)

    def additional_addresses(self, node_id: int) -> "list[AdditionalAddressInfo]":
        """The device's additional individual addresses, every entry in order."""
        info = self.get_device_info(node_id)
        return list(info.additional_addresses) if info is not None else []

    def assign_additional_addresses(
        self, device: Device, count: int | None = None
    ) -> "list[AdditionalAddressInfo]":
        """Give the device's additional addresses without one an address, adding entries up to
        ``count`` (the application's number by default): the highest free device numbers of its
        line. Undoable. Raises ``AdditionalAddressError`` when the line has too few free."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return []
        step = functools.partial(
            self._svc.assign_additional_addresses,
            self._pid,
            device.node_id,
            self.additional_address_count(device) if count is None else count,
            label=S.HISTORY_ASSIGN_ADDITIONAL_ADDRESSES,
        )
        # A tunnel sends on the group addresses assigned to it.
        if self._step_blocked(step):
            return []
        entries = step()
        self._bump(structural=False)
        return entries

    def set_additional_address(
        self, node_id: int, index: int, address: str | None
    ) -> None:
        """Set the address of the device's additional address ``index`` (1-based): a device number
        or a full ``a.l.d`` in its line, empty or ``None`` to clear it. Undoable. Raises
        ``AdditionalAddressError`` when the address is invalid, outside the line or in use."""
        if self._pid is None or self._edit_blocked(node_id):
            return
        new = self._svc.additional_address_text(self._pid, node_id, address) or ""
        old = next(
            (e.address for e in self.additional_addresses(node_id) if e.index == index),
            None,
        )
        if (old or "") == new:
            return
        step = functools.partial(
            self._svc.set_additional_address,
            self._pid,
            node_id,
            index,
            address,
            label=S.HISTORY_ADDITIONAL_ADDRESS_CHANGED.format(
                self._device_history_name(node_id), old or "", new
            ),
        )
        if self._step_blocked(step):
            return
        step()
        self._bump(structural=False)

    def set_additional_address_name(self, node_id: int, index: int, name: str) -> None:
        """Set the name of the device's additional address ``index`` (1-based). Undoable."""
        if self._pid is None:
            return
        self._svc.set_additional_address_name(
            self._pid, node_id, index, name, label=S.HISTORY_ADDITIONAL_ADDRESS_NAMES
        )
        self._bump(structural=False)

    def set_additional_address_description(
        self, node_id: int, index: int, description: str
    ) -> None:
        """Set the description of the device's additional address ``index`` (1-based).
        Undoable."""
        if self._pid is None:
            return
        self._svc.set_additional_address_description(
            self._pid,
            node_id,
            index,
            description,
            label=S.HISTORY_ADDITIONAL_ADDRESS_DESCRIPTIONS,
        )
        self._bump(structural=False)
