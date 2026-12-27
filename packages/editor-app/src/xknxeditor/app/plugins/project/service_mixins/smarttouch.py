from collections.abc import (
    Callable,
    Collection,
    Mapping,
    Sequence,
)
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from xknxeditor.app.concurrency import (
    revision_cached,
    revision_cached_by_args,
)
from xknxeditor.app.device import (
    Device,
    device_label,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins import ParamMode
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.vendor.smarttouch import ROOT as SMARTTOUCH_ROOT

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.smarttouch import Live
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.prod.parser_v2.ui import UiNode
    from xknxeditor.vendor.smarttouch import Edits, SmartTouch
    from xknxeditor.vendor.smarttouch.blob import (
        Favourite,
        GroupObjectRefValue,
        ProjectData,
    )


# The communication flags of a group object, by its field, as a SmartTouch project file holds
# them.
_STPL_FLAGS = {
    "communication": 0x04,
    "read": 0x08,
    "write": 0x10,
    "read_on_init": 0x20,
    "transmit": 0x40,
    "update": 0x80,
}


def _check_smarttouch_name(name: str) -> None:
    from xknxeditor.vendor.smarttouch import SmartTouchError
    from xknxeditor.vendor.smarttouch.model import NAME_BYTES

    if len(name.encode()) > NAME_BYTES:
        raise SmartTouchError("name_too_long", name=name, limit=NAME_BYTES)


def _navigation_with(
    stored: "ProjectData | None", favourites: "Sequence[Favourite]"
) -> "ProjectData":
    """``stored`` with ``favourites``; without stored data, a fresh one (all expanded)."""
    from xknxeditor.vendor.smarttouch.blob import NavigationItem, ProjectData

    if stored is not None:
        return replace(stored, favourites=tuple(favourites))
    return ProjectData(
        None, home_room=NavigationItem(is_expanded=True), favourites=tuple(favourites)
    )


class SmartTouchMixin(Declared):
    @staticmethod
    def is_smarttouch(device: Device | None) -> bool:
        """Whether the device is a Busch-Jaeger SmartTouch panel."""
        from xknxeditor.app.plugins.project.smarttouch import is_smarttouch

        return is_smarttouch(device)

    def _smarttouch(self, node_id: int) -> "tuple[Device, DynamicUI, SmartTouch]":
        from xknxeditor.app.plugins.project.smarttouch import touch_of

        device = self.find_device_by_node_id(node_id)
        found = touch_of(device)
        if device is None or found is None:
            raise ValueError(S.SMARTTOUCH_NOT_A_PANEL)
        return device, *found

    @revision_cached_by_args
    def smarttouch(self, node_id: int) -> dict[str, Any]:
        """The SmartTouch panel of a device, read from its parameters (see
        ``smarttouch.panel_dict``), with the favourite controls of its navigation data. Shared
        by every caller: do not change it."""
        from xknxeditor.app.plugins.project.smarttouch import (
            favourites_list,
            panel_dict,
        )

        device, _dyn, touch = self._smarttouch(node_id)
        return {
            **panel_dict(touch),
            "favourites": favourites_list(touch, self._smarttouch_favourites(device)),
        }

    def _apply_smarttouch(
        self,
        node_id: int,
        plan: "Callable[[SmartTouch], tuple[Edits, str]]",
        mode: ParamMode = "transfer",
    ) -> int | None:
        """Apply the edits ``plan`` gives for the panel as one undo step labelled with the text
        it gives; the id of the first item the edits added, if any."""
        from xknxeditor.app.plugins.project.smarttouch import item_ids

        if self._edit_blocked(node_id):
            return None
        _device, _dyn, touch = self._smarttouch(node_id)
        edits, label = plan(touch)
        if not edits:
            return None
        before = set(item_ids(touch.panel))

        def run(live: "Live") -> None:
            if mode == "raw":
                live.set(edits, calculate=False)
            else:
                live.edit(edits)

        self._smarttouch_live(node_id, label, run)
        after = item_ids(self._smarttouch(node_id)[2].panel)
        return next((i for i in after if i not in before), None)

    def _add_smarttouch(
        self, node_id: int, plan: "Callable[[SmartTouch], Edits]", label: str
    ) -> int:
        if reason := self.programming_conflict(node_id):
            raise ValueError(reason)
        added = self._apply_smarttouch(node_id, lambda t: (plan(t), label))
        if added is None:
            raise RuntimeError("The SmartTouch operation added no item")
        return added

    def smarttouch_add_main_homepage(self, node_id: int) -> int:
        """Set the panel up with its main homepage; returns its id."""
        return self._add_smarttouch(
            node_id, lambda t: t.add_main_homepage(), S.SMARTTOUCH_ADD_MAIN_HOMEPAGE
        )

    def smarttouch_add_page(
        self, node_id: int, parent_id: int = SMARTTOUCH_ROOT, name: str | None = None
    ) -> int:
        """Add a homepage (``parent_id`` 1000) or a page of the room ``parent_id``."""
        return self._add_smarttouch(
            node_id,
            lambda t: t.add_page(parent_id, name),
            S.SMARTTOUCH_ADD_HOMEPAGE
            if parent_id == SMARTTOUCH_ROOT
            else S.SMARTTOUCH_ADD_ROOM_PAGE,
        )

    def smarttouch_add_floor(self, node_id: int, name: str | None = None) -> int:
        return self._add_smarttouch(
            node_id, lambda t: t.add_floor(name), S.SMARTTOUCH_ADD_FLOOR
        )

    def smarttouch_add_room(
        self, node_id: int, parent_id: int = SMARTTOUCH_ROOT, name: str | None = None
    ) -> int:
        """Add a room on the top level (``parent_id`` 1000) or to the floor ``parent_id``."""
        return self._add_smarttouch(
            node_id, lambda t: t.add_room(parent_id, name), S.SMARTTOUCH_ADD_ROOM
        )

    def smarttouch_add_control(
        self,
        node_id: int,
        page_id: int,
        function_code: int,
        position: int,
        name: str | None = None,
    ) -> int:
        """Add a control of the type ``function_code`` at ``position`` (row * 4 + column)."""
        return self._add_smarttouch(
            node_id,
            lambda t: t.add_control(page_id, function_code, position, name),
            S.SMARTTOUCH_ADD_CONTROL,
        )

    def smarttouch_add_function(
        self, node_id: int, key: str, name: str | None = None
    ) -> int:
        """Add a function to the list ``key`` of the panel (``alarms``, ``logic_functions``,
        ``scene_actuators``, ``time_programs`` or ``rtc_internals``); returns its id."""
        labels = {
            "alarms": S.SMARTTOUCH_ADD_ALARM,
            "logic_functions": S.SMARTTOUCH_ADD_LOGIC_FUNCTION,
            "scene_actuators": S.SMARTTOUCH_ADD_SCENE_ACTUATOR,
            "time_programs": S.SMARTTOUCH_ADD_TIME_PROGRAM,
            "rtc_internals": S.SMARTTOUCH_ADD_RTC,
        }
        if key not in labels:
            raise ValueError(f"Unknown list of functions {key!r}")
        return self._add_smarttouch(
            node_id, lambda t: t.add_function(key, name), labels[key]
        )

    def smarttouch_add_alarm(self, node_id: int, name: str | None = None) -> int:
        return self.smarttouch_add_function(node_id, "alarms", name)

    def smarttouch_add_logic_function(
        self, node_id: int, name: str | None = None
    ) -> int:
        return self.smarttouch_add_function(node_id, "logic_functions", name)

    def smarttouch_add_scene_actuator(
        self, node_id: int, name: str | None = None
    ) -> int:
        return self.smarttouch_add_function(node_id, "scene_actuators", name)

    def smarttouch_rename(self, node_id: int, item_id: int, name: str) -> None:
        """Rename an item of the panel; a function whose name the navigation data keeps (an
        RTC) is renamed there."""
        from xknxeditor.vendor.smarttouch import SmartTouchError
        from xknxeditor.vendor.smarttouch.model import NAME_BYTES

        _device, _dyn, touch = self._smarttouch(node_id)
        if not touch.names_kept(item_id):
            self._apply_smarttouch(
                node_id,
                lambda t: (
                    t.rename(item_id, name),
                    S.SMARTTOUCH_RENAME.format(old=t.item(item_id).name, new=name),
                ),
            )
            return
        old = touch.item(item_id).name
        if len(name.encode()) > NAME_BYTES:
            raise SmartTouchError("name_too_long", name=name, limit=NAME_BYTES)
        if not name or name == old:
            return

        def renamed(stored: "ProjectData | None") -> "ProjectData | None":
            if stored is None:
                return None
            return replace(
                stored,
                rtc_internals=tuple(
                    replace(entry, name=name) if entry.id == item_id else entry
                    for entry in stored.rtc_internals or ()
                ),
            )

        self._store_smarttouch_navigation(
            node_id, renamed, S.SMARTTOUCH_RENAME.format(old=old, new=name)
        )

    def smarttouch_move(
        self, node_id: int, item_id: int, index: int, parent_id: int | None = None
    ) -> None:
        """Move a page, room or floor to ``index`` among its siblings of ``parent_id`` (default:
        its own parent)."""
        self._apply_smarttouch(
            node_id,
            lambda t: (
                t.move(item_id, index, parent_id),
                S.SMARTTOUCH_MOVE.format(name=t.item(item_id).name),
            ),
        )

    def smarttouch_move_control(
        self, node_id: int, control_id: int, position: int
    ) -> None:
        self._apply_smarttouch(
            node_id,
            lambda t: (
                t.move_control(control_id, position),
                S.SMARTTOUCH_MOVE_CONTROL.format(name=t.item(control_id).name),
            ),
        )

    def smarttouch_resize_control(
        self, node_id: int, control_id: int, columns: int, rows: int | None = None
    ) -> None:
        """Make a control ``columns`` cells wide (and ``rows`` high, where its type offers
        sizes of other heights)."""
        self._apply_smarttouch(
            node_id,
            lambda t: (
                t.resize_control(control_id, columns, rows),
                S.SMARTTOUCH_RESIZE_CONTROL.format(name=t.item(control_id).name),
            ),
        )

    def smarttouch_delete(self, node_id: int, item_id: int) -> None:
        """Delete a page, room, floor, control or function with everything in it; its
        parameters go back to their defaults, also those not active now (``SmartTouch.delete``,
        set as they are)."""
        self._apply_smarttouch(
            node_id,
            lambda t: (
                t.delete(item_id),
                S.SMARTTOUCH_DELETE.format(name=t.item(item_id).name),
            ),
            mode="raw",
        )

    def smarttouch_set_mounting(self, node_id: int, vertical: bool) -> None:
        """Mount a RoomTouch upright (``vertical``) or on its side, as one undo step: every
        page is deleted with its controls, the mounting set and the main homepage made
        again. A panel not set up yet is set up so."""
        _device, _dyn, touch = self._smarttouch(node_id)
        if touch.family.vertical is None or touch.orientation_ref is None:
            raise ValueError(S.SMARTTOUCH_NO_MOUNTING)
        if touch.vertical == vertical and touch.is_set_up():
            return

        def run(live: "Live") -> None:
            if live.touch().vertical != vertical:
                while pages := (now := live.touch()).panel.homepages:
                    live.set(now.delete(pages[-1].id), calculate=False)
                ref = live.touch().orientation_ref
                if ref is None:
                    raise ValueError(S.SMARTTOUCH_NO_MOUNTING)
                live.set([(ref, "1" if vertical else "0")])
            if live.touch().main_homepage() is None:
                live.edit(live.touch().add_main_homepage())

        self._smarttouch_live(node_id, S.SMARTTOUCH_CHANGE_MOUNTING, run)

    def smarttouch_set_alarms_enabled(self, node_id: int, enabled: bool) -> None:
        """Switch the fault and alarm messages on or off; the messages stay in the parameters."""
        from xknxeditor.vendor.smarttouch import ALARMS

        device, dyn, touch = self._smarttouch(node_id)
        if touch.panel.alarms_enabled == enabled:
            return
        active = dyn.active_parameter_ref_ids()
        ref = next(
            (r for r in touch.layout.named(ALARMS, "UseAlarmmessages") if r in active),
            None,
        )
        if ref is None:
            raise ValueError(S.SMARTTOUCH_NO_ALARM_SETTING)
        label = S.SMARTTOUCH_ENABLE_ALARMS if enabled else S.SMARTTOUCH_DISABLE_ALARMS
        self.edit_params(
            device,
            [(ref, "1" if enabled else "0")],
            mode="transfer",
            label=f"{device_label(device)}: {label}",
        )

    def smarttouch_set_parameter(
        self, node_id: int, ref_id: str, value: str
    ) -> "ChangeSet":
        """Set one parameter of the panel as the user edits it, as one undo step: refused when
        the configuration keeps it itself or the value breaks a rule of the panel (a name too
        long, a page link to no page, a minimum above its maximum, a control that no longer
        fits its page)."""
        if self._edit_blocked(node_id):
            return {}
        from xknxeditor.app.plugins.project.smarttouch import item_ids, touch_of

        device, _dyn, touch = self._smarttouch(node_id)
        touch.check_edit(ref_id, value)
        found = touch.layout.slot_of(ref_id)
        profile = touch.profile
        page = (
            profile.page_id(found[0].number)
            if found is not None and profile.is_page(found[0].number)
            else None
        )
        old_active = self.parameter_driven_com_objects(device)
        changes = device.change_param_values([(ref_id, value)], validate=True)
        try:
            after = touch_of(device)
            if (
                page is not None
                and after is not None
                and page in item_ids(after[1].panel)
            ):
                after[1].check_grid(page)
            self.commit_param_changes(device, changes, old_active)
        except Exception:
            # Refused or not stored: the device is built again from the project.
            self._refresh_device(device.node_id)
            raise
        return changes

    @revision_cached_by_args
    def smarttouch_item_parameters(self, node_id: int, item_id: int) -> "list[UiNode]":
        """The parameters of a page, room, floor, control or function of the panel as the
        parameter view shows them (see ``smarttouch.item_parameters``). Shared by every caller
        until the next change: do not change it."""
        from xknxeditor.app.plugins.project.smarttouch import item_parameters

        device, _dyn, touch = self._smarttouch(node_id)
        return item_parameters(device.get_ui(), touch, item_id)

    @revision_cached_by_args
    def smarttouch_channel_parameters(
        self, node_id: int, channel: int
    ) -> "list[UiNode]":
        """The parameters of a settings channel of the panel, or the shared ones of its fault
        and alarm messages, logic functions or scene actuators (see
        ``smarttouch.channel_parameters``). Shared by every caller: do not change it."""
        from xknxeditor.app.plugins.project.smarttouch import channel_parameters

        device, _dyn, touch = self._smarttouch(node_id)
        return channel_parameters(device.get_ui(), touch, channel)

    # -- SmartTouch: project files, image file, clear all, repair ---------------------------

    def _smarttouch_live[T](
        self,
        node_id: int,
        label: str,
        run: "Callable[[Live], T]",
        *,
        sync_navigation: bool = True,
    ) -> T:
        """Run ``run``'s steps on the live device and store them as one undo step labelled
        ``label``; refused or failed, the device is built again from the project.
        A caller that stores the final navigation in the same step can skip navigation sync.
        """
        if reason := self.programming_conflict(node_id):
            raise ValueError(reason)
        from xknxeditor.app.plugins.project.smarttouch import Live

        device, _dyn, _touch = self._smarttouch(node_id)
        old_active = self.parameter_driven_com_objects(device)
        live = Live(device, lambda: self._com_object_changes(device, old_active)[0])
        try:
            result = run(live)
            self._persist_param_changes(
                device,
                live.changes,
                old_active,
                label=f"{device_label(device)}: {label}",
                sync_navigation=sync_navigation,
            )
        except Exception:
            self._refresh_device(device.node_id)
            raise
        return result

    def _smarttouch_navigation(self, device: Device) -> "ProjectData | None":
        """The navigation data stored for a panel, None without (or unreadable)."""
        from xknxeditor.vendor.smarttouch.blob import BLOB_NAME

        return self._read_smarttouch_navigation(
            device, self.device_binary_data(device, BLOB_NAME)
        )

    def _read_smarttouch_navigation(
        self, device: Device, data: bytes | None
    ) -> "ProjectData | None":
        from xknxeditor.app.plugins.project.smarttouch import stored_navigation

        return stored_navigation(
            data,
            lambda message, error: self._log.warning(
                message, device=device.node_id, error=error
            ),
        )

    def _smarttouch_favourites(self, device: Device) -> "tuple[Favourite, ...]":
        stored = self._smarttouch_navigation(device)
        return stored.favourites if stored is not None else ()

    def _store_smarttouch_navigation(
        self,
        node_id: int,
        previous: "ProjectData | Callable[[ProjectData | None], ProjectData | None] | None",
        label: str | None = None,
    ) -> bool:
        """Store navigation from the panel's parameters and supplied or transformed navigation data."""
        if self._edit_blocked(node_id):
            return False
        from xknxeditor.app.plugins.project.smarttouch import has_main_homepage
        from xknxeditor.vendor.smarttouch.blob import BLOB_NAME, write_project_data
        from xknxeditor.vendor.smarttouch.project_data import project_data

        device, dyn, touch = self._smarttouch(node_id)
        if self._pid is None or device.app is None:
            return False
        if not has_main_homepage(touch):
            raise ValueError(S.SMARTTOUCH_NOT_SET_UP)
        existing = self.device_binary_data(device, BLOB_NAME)
        if callable(previous):
            previous = previous(self._read_smarttouch_navigation(device, existing))
        data = write_project_data(
            project_data(
                touch,
                dyn.get_parameter_ref,
                device.app.id,
                previous,
            )
        )
        if data == existing:
            return False
        self._svc.set_parameters(
            self._pid,
            node_id,
            [],
            label=None if label is None else f"{device_label(device)}: {label}",
            binary_data={BLOB_NAME: data},
        )
        self._refresh_device(node_id)
        self._bump(structural=False)
        return True

    def _smarttouch_unlink(self, device: Device) -> None:
        """Remove every group address link of the device's group objects."""
        for co in device.com_objects:
            if co.db_id is None:
                continue
            for link in self.get_links_for_com_object(co.db_id):
                self.unlink_com_object_from_ga(link.id, co.db_id)

    def _smarttouch_group_objects(self, device: Device) -> "list[GroupObjectRefValue]":
        """The device's group objects as a project file lists them: their links, their flags
        where the project sets them and the datapoint subtype where it pins one."""
        from xknxeditor.vendor.smarttouch.blob import Connector, GroupObjectRefValue

        coirs = {r.ref_id: r for r in device.com_object_instance_refs}
        found: list[GroupObjectRefValue] = []
        for co in device.com_objects:
            if co.db_id is None:
                continue
            connectors: list[Connector] = []
            for link in self.get_links_for_com_object(co.db_id):
                ga = self.get_group_address(link.group_address_id)
                if ga is not None:
                    connectors.append(Connector(ga.raw, link.is_sending, ga.name))
            coir = coirs.get(co.id)
            flags: int | None = None
            if coir is not None and any(
                getattr(coir, f"{name}_flag") is not None for name in _STPL_FLAGS
            ):
                flags = sum(
                    bit for name, bit in _STPL_FLAGS.items() if getattr(co.flags, name)
                )
            token = co.datapoint_type_override or ""
            parts = token.split("-")
            subtype = int(parts[2]) if parts[0] == "DPST" and len(parts) == 3 else None
            found.append(
                GroupObjectRefValue(co.id, tuple(connectors), None, flags, subtype)
            )
        return found

    def smarttouch_export_project(self, node_id: int) -> bytes:
        """The panel as a project file of the Busch-Jaeger configuration tool (``.stpl``):
        its navigation data, its parameters, module instances and group objects with their
        links. No change."""
        from xknxeditor.vendor.smarttouch import build_export, write_stpl

        device, dyn, _touch = self._smarttouch(node_id)
        assert device.app is not None
        active = dyn.active_parameter_ref_ids()
        return write_stpl(
            build_export(
                device.app.program,
                dyn.get_parameter_ref,
                active.__contains__,
                self._smarttouch_group_objects(device),
                self._smarttouch_navigation(device),
            )
        )

    def smarttouch_import_project(
        self, node_id: int, data: bytes, assignments: bool = False
    ) -> dict[str, int]:
        """Replace the panel's configuration with a project file (``.stpl``) of the same
        application, not of a newer version of it, as one undo step: every group address link
        of the device is removed and every parameter set back to its default first, then the
        file's parameters, module parameters and navigation data (favourites included) are
        taken. With ``assignments`` its group objects take the file's flags, datapoint
        subtypes and links (missing group addresses are created; a link to a group address
        whose type has another size is left out). Refused before anything changes when the
        file's panel is not set up; a failure on the way stores nothing of it. Returns how
        many links were made, group addresses created and links left out."""
        from xknxeditor.vendor.smarttouch import plan_import, read_stpl

        device, _dyn, _touch = self._smarttouch(node_id)
        assert device.app is not None
        try:
            imported = read_stpl(data)
        except ValueError as exc:
            raise ValueError(S.SMARTTOUCH_INVALID_PROJECT_FILE) from exc
        try:
            plan = plan_import(imported, device.app.program)
        except ValueError as exc:
            raise ValueError(S.SMARTTOUCH_INCOMPATIBLE_PROJECT) from exc
        if not plan.set_up:
            raise ValueError(S.SMARTTOUCH_PROJECT_NOT_SET_UP)
        label = S.SMARTTOUCH_IMPORT_PROJECT_STEP
        result = {"linked": 0, "created_group_addresses": 0, "not_linked": 0}

        def run(live: "Live") -> None:
            live.set(live.touch().clear_all(keep_mounting=False), calculate=False)
            live.set(list(plan.parameters.items()))
            # Module values only take in the instances the application values switched on.
            instances = {i for i, _ in live.device.get_module_instances()}
            live.set(
                [
                    (ref_id, value)
                    for instance, values in plan.modules.items()
                    if instance in instances
                    for ref_id, value in values.items()
                ]
            )

        with self.one_undo_step(f"{device_label(device)}: {label}", atomic=True):
            self._smarttouch_unlink(device)
            self._smarttouch_live(node_id, label, run, sync_navigation=False)
            if assignments:
                result = self._smarttouch_assign(node_id, plan.group_objects)
            navigation = replace(imported, favourites=plan.favourites)
            self._store_smarttouch_navigation(node_id, navigation)
        return result

    def _smarttouch_assign(
        self, node_id: int, group_objects: "Sequence[GroupObjectRefValue]"
    ) -> dict[str, int]:
        from xknxeditor.app.plugins.project.smarttouch import link_fits

        counts = {"linked": 0, "created_group_addresses": 0, "not_linked": 0}
        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None:
            return counts
        for entry in group_objects:
            co = device.find_com_object(entry.ref_id or "")
            if co is None or co.db_id is None:
                continue
            if entry.flags is not None:
                for name, bit in _STPL_FLAGS.items():
                    self.set_flag(device, co.id, name, bool(entry.flags & bit))
            if entry.sub_type_number is not None and co.dpt.major:
                self.set_com_object_datapoint_type(
                    device, co.id, f"DPST-{co.dpt.major}-{entry.sub_type_number}"
                )
            # The sending one first (see object_linking.sending_first).
            for connector in sorted(entry.connectors, key=lambda c: not c.send):
                ga_id = self._svc.find_group_address(self._pid, connector.address)
                if ga_id is None:
                    ga_id = self.create_group_address_value(
                        connector.address, connector.name or ""
                    )
                    counts["created_group_addresses"] += 1
                ga = self.get_group_address(ga_id) if ga_id is not None else None
                if (
                    ga_id is None
                    or ga is None
                    or not link_fits(co.object_size, ga.datapoint_type)
                    or self.link_com_object_to_ga(co.db_id, ga_id, connector.send)
                    is None
                ):
                    counts["not_linked"] += 1
                else:
                    counts["linked"] += 1
        return counts

    def smarttouch_pid(self, node_id: int) -> tuple[str, bytes]:
        """The image file (``.pid``) of the panel for its SD card, with the name the
        configuration tool proposes for it (e.g. ``010110.pid`` for 1.1.10): the memory a
        download writes and the properties its load procedure sets. No change."""
        from xknx.exceptions import CouldNotParseAddress
        from xknx.telegram import IndividualAddress

        from xknxeditor.app.programming import download_image
        from xknxeditor.vendor.smarttouch import (
            image_resources,
            load_properties,
            pid_file,
            pid_file_name,
        )

        device, _dyn, _touch = self._smarttouch(node_id)
        assert device.app is not None
        try:
            address = IndividualAddress(device.individual_address).raw
        except CouldNotParseAddress as exc:
            raise ValueError(S.SMARTTOUCH_NO_ADDRESS) from exc
        image = download_image(device, self.group_communication_for(device))
        data = pid_file(
            image_resources(image), load_properties(device.app.program), address
        )
        return pid_file_name(address), data

    def smarttouch_clear_all(self, node_id: int) -> None:
        """Set the panel back to its start, as one undo step: every group address link of the
        device is removed, every parameter set back to its default, the main homepage made
        again and the navigation data made anew; the favourite controls are kept."""
        from xknxeditor.app.plugins.project.smarttouch import has_main_homepage

        device, _dyn, _touch = self._smarttouch(node_id)
        favourites = self._smarttouch_favourites(device)
        label = S.SMARTTOUCH_CLEAR_ALL_STEP

        def run(live: "Live") -> None:
            live.set(live.touch().clear_all(), calculate=False)
            touch = live.touch()
            if not has_main_homepage(touch):
                live.edit(touch.add_main_homepage())

        with self.one_undo_step(f"{device_label(device)}: {label}", atomic=True):
            self._smarttouch_unlink(device)
            self._smarttouch_live(node_id, label, run, sync_navigation=False)
            self._store_smarttouch_navigation(
                node_id, _navigation_with(None, favourites)
            )

    def smarttouch_repair(self, node_id: int) -> bool:
        """Repair the panel as one undo step: the parameters the configuration keeps itself
        get the values the panel reads (``SmartTouch.repair``) and the navigation data is made
        anew from the parameters, keeping its favourite controls and what is expanded;
        whether anything changed."""
        from xknxeditor.app.plugins.project.smarttouch import has_main_homepage

        device, _dyn, touch = self._smarttouch(node_id)
        if not has_main_homepage(touch):
            raise ValueError(S.SMARTTOUCH_NOT_SET_UP)
        label = S.SMARTTOUCH_REPAIR_STEP

        def run(live: "Live") -> int:
            count = 0
            # Rooms and floors switched on first, then their ids.
            for _ in range(2):
                edits = live.touch().repair()
                live.edit(edits)
                count += len(edits)
            return count

        with self.one_undo_step(f"{device_label(device)}: {label}", atomic=True):
            edited = self._smarttouch_live(node_id, label, run)
            stored = self._store_smarttouch_navigation(node_id, lambda data: data)
        return bool(edited) or stored

    # -- SmartTouch: copy, cut and paste, favourite controls, building structure ------------

    def smarttouch_paste(
        self,
        node_id: int,
        item_id: int,
        target_id: int,
        position: int | None = None,
        *,
        cut: bool = False,
    ) -> int:
        """Paste the item ``item_id`` into ``target_id`` as one undo step (see
        ``smarttouch.paste`` and ``smarttouch.cut``): a copy with its parameters, or (``cut``)
        the item itself moved there. The main homepage is neither copied nor cut. Returns the
        id of the pasted item."""
        from xknxeditor.app.plugins.project import smarttouch

        _device, _dyn, touch = self._smarttouch(node_id)
        main = touch.main_homepage()
        if main is not None and item_id == main.id:
            raise ValueError("The main homepage cannot be copied or cut")
        name = touch.item(item_id).name
        if cut:
            return self._smarttouch_live(
                node_id,
                S.SMARTTOUCH_MOVE.format(name=name),
                lambda live: smarttouch.cut(live, item_id, target_id, position),
            )
        return self._smarttouch_live(
            node_id,
            S.SMARTTOUCH_PASTE_STEP.format(name=name),
            lambda live: smarttouch.paste(live, item_id, target_id, position),
        )

    def _smarttouch_favourite(self, device: Device, index: int) -> "Favourite":
        found = next(
            (f for f in self._smarttouch_favourites(device) if f.index == index), None
        )
        if found is None:
            raise ValueError(f"There is no favourite control {index}")
        return found

    def _set_smarttouch_favourites(
        self, node_id: int, favourites: "Sequence[Favourite]", label: str
    ) -> None:
        self._store_smarttouch_navigation(
            node_id, lambda stored: _navigation_with(stored, favourites), label
        )

    def smarttouch_favourite_name(self, node_id: int, control_id: int) -> str:
        """The name a favourite control kept of the control ``control_id`` gets by default:
        "<control> Template <n>", n the index it gets. No change."""
        from xknxeditor.app.plugins.project.smarttouch import fitted
        from xknxeditor.vendor.smarttouch.favourites import free_index

        device, _dyn, touch = self._smarttouch(node_id)
        return fitted(
            S.SMARTTOUCH_FAVOURITE_NAME.format(
                name=touch.item(control_id).name,
                number=free_index(self._smarttouch_favourites(device)),
            )
        )

    def smarttouch_add_favourite(
        self, node_id: int, control_id: int, name: str | None = None
    ) -> int:
        """Keep the control ``control_id`` as a favourite control, its type, size and
        parameters, as one undo step; ``name`` defaults to "<control> Template <n>" (see
        :meth:`smarttouch_favourite_name`). Returns its index."""
        from xknxeditor.vendor.smarttouch.favourites import favourite, free_index

        device, dyn, touch = self._smarttouch(node_id)
        items = list(self._smarttouch_favourites(device))
        index = free_index(items)
        if name is None:
            name = self.smarttouch_favourite_name(node_id, control_id)
        _check_smarttouch_name(name)
        items.insert(
            index - 1, favourite(touch, dyn.get_parameter_ref, control_id, name, index)
        )
        self._set_smarttouch_favourites(
            node_id, items, S.SMARTTOUCH_ADD_FAVOURITE_STEP.format(name=name)
        )
        return index

    def smarttouch_rename_favourite(self, node_id: int, index: int, name: str) -> None:
        device, _dyn, _touch = self._smarttouch(node_id)
        old = self._smarttouch_favourite(device, index)
        _check_smarttouch_name(name)
        self._set_smarttouch_favourites(
            node_id,
            [
                replace(f, name=name) if f.index == index else f
                for f in self._smarttouch_favourites(device)
            ],
            S.SMARTTOUCH_RENAME.format(old=old.name, new=name),
        )

    def smarttouch_delete_favourite(self, node_id: int, index: int) -> None:
        device, _dyn, _touch = self._smarttouch(node_id)
        old = self._smarttouch_favourite(device, index)
        self._set_smarttouch_favourites(
            node_id,
            [f for f in self._smarttouch_favourites(device) if f.index != index],
            S.SMARTTOUCH_DELETE.format(name=old.name),
        )

    def smarttouch_place_favourite(
        self, node_id: int, index: int, page_id: int, position: int
    ) -> int:
        """Add a control from the favourite control ``index`` at ``position`` of the page
        ``page_id``, with the favourite's parameters and name, as one undo step; its id."""
        from xknxeditor.vendor.smarttouch import favourites

        device, _dyn, _touch = self._smarttouch(node_id)
        item = self._smarttouch_favourite(device, index)

        def run(live: "Live") -> int:
            touch = live.touch()
            new = live.add(
                touch.add_control(
                    page_id,
                    item.function_code,
                    position,
                    size=favourites.size(touch, item),
                )
            )
            live.set(favourites.values(live.touch(), live.value, item, new))
            return new

        return self._smarttouch_live(
            node_id, S.SMARTTOUCH_PLACE_FAVOURITE_STEP.format(name=item.name), run
        )

    @revision_cached
    def smarttouch_building_structure(self) -> list[dict[str, Any]]:
        """The floors and rooms of the project's buildings a SmartTouch panel takes (see
        ``smarttouch.building_structure``): ``[{floor: {id, name} | None, rooms: [{id,
        name}]}]``, ``floor`` None for the rooms right in a building."""
        from xknxeditor.app.plugins.project.smarttouch import building_structure

        return [
            {
                "floor": None
                if floor is None
                else {"id": floor.id, "name": floor.name},
                "rooms": [{"id": r.id, "name": r.name} for r in rooms],
            }
            for floor, rooms in building_structure(self.get_space_tree())
        ]

    def smarttouch_import_building(
        self, node_id: int, space_ids: Collection[int] | None = None
    ) -> dict[str, list[Any]]:
        """Add the floors and rooms of the project's buildings to the panel as one undo step
        (see ``smarttouch.import_building``; ``space_ids`` the chosen ones, default all):
        ``{floors, rooms}`` the ids added, ``skipped`` the names a limit left out."""
        from xknxeditor.app.plugins.project.smarttouch import (
            building_structure,
            import_building,
        )

        structure = building_structure(self.get_space_tree())
        return self._smarttouch_live(
            node_id,
            S.SMARTTOUCH_IMPORT_BUILDING_STEP,
            lambda live: import_building(live, structure, space_ids),
        )

    def _smarttouch_blob(self, device: Device, existing: bytes | None) -> bytes | None:
        """The SmartTouch navigation data for the device's parameters as they are now (None:
        it needs none), with what only the ``existing`` data holds."""
        from xknxeditor.app.plugins.project.smarttouch import navigation_blob, touch_of

        found = touch_of(device)
        if found is None or device.app is None:
            return None
        dyn, touch = found
        return navigation_blob(
            touch,
            dyn.get_parameter_ref,
            device.app.id,
            existing,
            lambda message, error: self._log.warning(
                message, device=device.node_id, error=error
            ),
        )

    def _synced_binary_data(
        self,
        device: Device,
        values: Mapping[str, str],
        binary_data: dict[str, bytes] | None = None,
        *,
        backup: bool = True,
        sync_navigation: bool = True,
    ) -> dict[str, bytes] | None:
        """``binary_data`` with the entries that follow the parameters of ``device`` after a
        change of ``values``, where they differ from the stored ones: the backup of an IPAS e64
        Pro gateway and the backups of an Eelectron DALI gateway (unless ``backup`` is false)
        and the navigation data of a SmartTouch panel (unless ``sync_navigation`` is false)."""
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro, gc16
        from xknxeditor.vendor.smarttouch.blob import BLOB_NAME

        if backup and (not binary_data or e64pro.BACKUP_NAME not in binary_data):
            synced = e64pro.sync_parameters(device, dict(values))
            if synced is not None:
                binary_data = {**(binary_data or {}), e64pro.BACKUP_NAME: synced}
        if backup and any(
            gc16.channel_of(entry.name or "") is not None
            for entry in device.binary_data
        ):
            synced_channels = gc16.sync_parameters(
                device, values, supplied=binary_data or ()
            )
            if synced_channels:
                # A backup stored in this step already holds what its parameters were set from.
                binary_data = {**synced_channels, **(binary_data or {})}
        if sync_navigation and values and self.is_smarttouch(device):
            existing = self.device_binary_data(device, BLOB_NAME)
            navigation = self._smarttouch_blob(device, existing)
            if navigation is not None and navigation != existing:
                binary_data = {**(binary_data or {}), BLOB_NAME: navigation}
        return binary_data

    def sync_binary_data(self, node_id: int, values: Mapping[str, str]) -> None:
        """Store the binary data that follows a device's parameters after ``values`` were
        stored without it (a device added with its parameters, such as one read back from the
        bus), as a parameter change does (see ``_synced_binary_data``, the backup of an IPAS
        e64 Pro left out): a SmartTouch panel gets its navigation data."""
        if self._edit_blocked(node_id):
            return
        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None:
            return
        binary_data = self._synced_binary_data(device, values, backup=False)
        if binary_data:
            self._svc.set_parameters(self._pid, node_id, [], binary_data=binary_data)
            self._refresh_device(node_id)
            self._bump(structural=False)
