"""Bulk project edits shared by the project window and MCP."""

import functools
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Concatenate, cast

from xknxeditor.app.concurrency import raise_on_refusal
from xknxeditor.app.device import (
    ComObject,
    com_object_display_name,
    device_label,
)
from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.project.extended_copy import (
    CopyOptionsError,
    ExtendedCopyOptions,
    SourceKind,
    copy_options_error_text,
)
from xknxeditor.app.plugins.project.ga_name_template import (
    DEFAULT_GA_NAME_TEMPLATE,
    render_name_template,
)
from xknxeditor.app.plugins.project.medium_text import medium_error_text
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.object_linking import (
    link_object_pairs,
    not_as_one,
    sending_first,
)
from xknxeditor.app.plugins.project.object_meaning import MovedLinks, differences
from xknxeditor.app.plugins.project.paste import (
    PasteError,
    paste_error_text,
)
from xknxeditor.app.plugins.project.service import (
    SecurityTablesFull,
    additional_address_error_text,
)
from xknxeditor.app.plugins.project.service_mixins.carry_over import matching_object
from xknxeditor.app.plugins.project.service_mixins.plugin_copy import not_copied_text
from xknxeditor.app.widgets.messages import S as WIDGET_S
from xknxeditor.proj import (
    AdditionalAddressError,
    GroupAddressInUseError,
    IndividualAddressInUseError,
)
from xknxeditor.proj.core.addressing import parse_ia
from xknxeditor.proj.core.event_store import NotAsOneEvent
from xknxeditor.proj.core.medium import MediumError
from xknxeditor.proj.core.text_limits import MAX_NAME

if TYPE_CHECKING:
    from xknxeditor.app.device import Device, UnloadedDevice

LinkResult = tuple[int, list[str]]  # (changed count, error messages)


def shifted_ia(ia: str, offset: int) -> str | None:
    """Shift the device octet of an ``"area.line.device"`` address by ``offset``.

    Returns the new address, or ``None`` if ``ia`` is malformed or the result leaves the valid
    device-octet range (1-255; 0 is reserved for the line coupler)."""
    parts = ia.split(".")
    if len(parts) != 3:
        return None
    try:
        area, line, device = (int(p) for p in parts)
    except ValueError:
        return None
    if not (0 <= area <= 15 and 0 <= line <= 15 and 0 <= device <= 255):
        return None  # malformed source address
    new_device = device + offset
    if not 1 <= new_device <= 255:
        return None
    return f"{area}.{line}.{new_device}"


def address_used_twice[T](addresses: Iterable[T], among: set[T]) -> T | None:
    """The first address in ``addresses`` that occurs more than once and is in ``among``.
    None when there is none."""
    seen: set[T] = set()
    for address in addresses:
        if address in seen and address in among:
            return address
        seen.add(address)
    return None


# The key in ``app.json`` of the Extended Copy options used last.
_EXTENDED_COPY_SETTING = "extended_copy"


class NotLinked(Exception):
    """Abort creating and linking a group address, with the reason to tell the user."""


@dataclass
class CreatedGroupAddresses:
    """What became of the group objects group addresses were to be created for."""

    linked: int = 0
    # Those that got no group address, with the reason.
    refused: list[tuple[ComObject, str]] = field(
        default_factory=list[tuple[ComObject, str]]
    )


class _BulkEditFailed(Exception):
    """Abort the whole action before reporting its error to the Tools window or MCP."""


def _one_undo_step[**P](
    label: Callable[[int], str],
    *,
    structural: bool = True,
    atomic: bool = False,
) -> Callable[
    [Callable[Concatenate["BulkEdits", P], LinkResult]],
    Callable[Concatenate["BulkEdits", P], LinkResult],
]:
    """Make a bulk action one undo step, named ``label(count)`` after what it did, so one Undo
    takes back all of it."""

    def wrap(
        action: Callable[Concatenate["BulkEdits", P], LinkResult],
    ) -> Callable[Concatenate["BulkEdits", P], LinkResult]:
        @functools.wraps(action)
        def run(self: "BulkEdits", *args: P.args, **kwargs: P.kwargs) -> LinkResult:
            result: LinkResult = (0, [])
            try:
                with self._api.project.one_undo_step(  # pyright: ignore[reportPrivateUsage]
                    lambda: label(result[0]), structural=structural, atomic=atomic
                ):
                    result = action(self, *args, **kwargs)
            except (_BulkEditFailed, SecurityTablesFull) as exc:
                return 0, [str(exc)]
            except MediumError as exc:
                return 0, [medium_error_text(exc)]
            return result

        return run

    return wrap


class BulkEdits:
    """Apply edits through the active project, grouping each action into one undo step."""

    # The ids of the copies of the sources the last Extended Copy made.
    extended_copy_ids: tuple[int, ...] = ()
    # The links the last Replace Device moved to a group object that differs from the old one.
    # That one is not listed does not say that it means the same.
    replaced_differing: tuple[MovedLinks, ...] = ()
    # The group addresses (as printed) those copies share with their sources.
    extended_copy_shared: tuple[str, ...] = ()

    def __init__(self, api: PluginAPI) -> None:
        self._api = api

    def _ga_name_values(self, device: "Device", com_object: Any) -> dict[str, object]:
        """Placeholder values for the group-address name template (see :mod:`ga_name_template`),
        shared by the single-link suggestion and the bulk create flow."""
        return {**self._ga_device_values(device), **self._ga_object_values(com_object)}

    def _ga_device_values(self, device: "Device") -> dict[str, object]:
        """Those of :meth:`_ga_name_values` that are the same for all objects of the device."""
        building, floor, room = self._device_space_fields(device.node_id)
        info = self._api.project.get_device_info(device.node_id)
        return {
            "building": building,
            "floor": floor,
            "room": room,
            "device": self._device_ga_token(device),
            "devicename": (getattr(info, "name", "") or device.name or "").strip(),
            "devicedescription": (getattr(info, "description", "") or "").strip(),
            "product": getattr(info, "product_name", "") or "",
            "manufacturer": getattr(info, "manufacturer_name", "") or "",
            "order": getattr(info, "order_number", "") or "",
            "address": getattr(info, "individual_address", "") or "",
        }

    @staticmethod
    def _ga_object_values(com_object: Any) -> dict[str, object]:
        """Those of :meth:`_ga_name_values` that the group object gives."""
        number = getattr(com_object, "number", None)
        return {
            "object": com_object.name or "",
            "ganame": com_object.name or "",
            "function": getattr(com_object, "function_text", "") or "",
            "number": "" if number is None else number,
            "dpt": getattr(getattr(com_object, "dpt", None), "name", "") or "",
        }

    def ga_name_template(self) -> str:
        """The program-wide group-address name template (``app.json``), or the default."""
        from xknxeditor.app.settings import load_settings

        return str(
            load_settings("app").get("ga_name_template") or DEFAULT_GA_NAME_TEMPLATE
        )

    def _device_space_fields(self, node_id: int) -> tuple[str, str, str]:
        """(building, floor, room) names of the space holding ``node_id``: building and floor by
        their space type, room the direct container. Each "" when absent."""
        building_types = {"Building", "BuildingPart"}

        def walk(
            spaces: list[Any], building: str, floor: str
        ) -> tuple[str, str, str] | None:
            for space in spaces:
                here_building = (
                    space.name if space.space_type in building_types else building
                )
                here_floor = space.name if space.space_type == "Floor" else floor
                if any(d.id == node_id for d in space.devices):
                    return here_building, here_floor, space.name
                hit = walk(space.children, here_building, here_floor)
                if hit is not None:
                    return hit
            return None

        return walk(self._api.project.get_space_tree(), "", "") or ("", "", "")

    def _device_ga_token(self, device: "Device") -> str:
        """Identifier of ``device`` for a group-address name: its description if set, otherwise the
        short name (custom/app name, falling back to product or hardware name)."""
        info = self._api.project.get_device_info(device.node_id)
        candidates = (
            (info.description, info.name, info.product_name, info.hardware_name)
            if info is not None
            else (device.name,)
        )
        for candidate in candidates:
            if candidate and candidate.strip():
                return candidate.strip()
        return ""

    def auto_create_gas(
        self,
        device: "Device",
        com_objects: list[Any],
        start_address: str = "",
        name_template: str = "{object}",
    ) -> CreatedGroupAddresses:
        """Create a group address for each selected com-object and link it as the sending address —
        the bulk 'create group addresses' flow. ``name_template`` supports every placeholder of the
        single-link name template (see :mod:`ga_name_template`) plus ``{n}`` (batch index, 1-based;
        ``{n:02}`` zero-pads); ``start_address`` (optional) seeds sequential addressing, else each
        gets the next free address. An object that cannot be linked gets no group address and takes
        no number; the result names it with the reason. One undo step, none when all are refused;
        an address in use raises ``GroupAddressInUseError``, a start address that is no group address
        ``ValueError``, and none is created."""
        result = CreatedGroupAddresses()

        def label() -> str:
            return S.ML_LINK_GA_CO_DONE(result.linked).format(count=result.linked)

        project = self._api.project
        with (
            project.one_undo_step(label, atomic=True, structural=False),
            project.noticing_unsecured(),
        ):
            result = self._create_gas(device, com_objects, start_address, name_template)
        return result

    def _create_gas(
        self,
        device: "Device",
        com_objects: list[Any],
        start_address: str,
        name_template: str,
    ) -> CreatedGroupAddresses:
        """:meth:`auto_create_gas` within the caller's undo step."""
        from xknxeditor.proj.core.addressing import parse_ga

        style = self._api.project.group_address_style
        base = parse_ga(start_address, style) if start_address else None
        # Once for all objects: a new group address changes nothing in them.
        of_device = self._ga_device_values(device)

        def create(*, as_one: bool) -> tuple[CreatedGroupAddresses, bool]:
            """What became of the objects, and whether a name was cut."""
            result, cut = CreatedGroupAddresses(), False
            for co in com_objects:
                values = {
                    **of_device,
                    **self._ga_object_values(co),
                    "n": result.linked + 1,
                }
                name = render_name_template(name_template or "{object}", values) or (
                    co.name or f"{device.name} {co.number}"
                )
                address = base + result.linked if base is not None else None
                try:
                    self._create_linked_ga(co, address, name[:MAX_NAME], as_one)
                except NotLinked as error:
                    if as_one:
                        raise NotAsOneEvent from error
                    result.refused.append((co, str(error)))
                    continue
                result.linked += 1
                cut = cut or len(name) > MAX_NAME
            return result, cut

        result, cut = (
            len(com_objects) > 1
            and self._api.project.as_one_event(lambda: create(as_one=True))
        ) or create(as_one=False)
        if cut:
            self._api.tell_refused(WIDGET_S.TEXT_CUT.format(limit=MAX_NAME))
        self._api.log.info(
            "auto-created group addresses",
            plugin="project",
            device=device.name,
            count=result.linked,
            refused=[f"#{co.number}: {reason}" for co, reason in result.refused],
        )
        return result

    def _create_linked_ga(
        self, co: Any, address: int | None, name: str, as_one: bool
    ) -> None:
        """Create the group address ``address`` (None: the next free one) with the object's data
        point type and link the object to it. When that is refused, nothing is created and
        ``NotLinked`` has the reason (``as_one``: ``NotAsOneEvent`` is raised, before anything
        tells it); an address in use raises ``GroupAddressInUseError``."""
        from xknxeditor.proj.core.addressing import format_ga, is_group_address

        if co.db_id is None:
            raise NotLinked(S.GA_CREATE_NOT_IN_PROJECT)
        if address is not None and not is_group_address(address):
            raise NotLinked(S.GA_CREATE_NONE_FREE)
        project = self._api.project
        text = (
            format_ga(address, project.group_address_style)
            if address is not None
            else None
        )
        # A device being programmed refuses the link with an exception, so that its reason is
        # told with the others.
        token = raise_on_refusal.set(True)
        try:
            with project.rollback_on_error(group=True):
                try:
                    ga_id = project.create_group_address(text, name)
                except GroupAddressInUseError:
                    raise
                except ValueError as error:
                    raise NotLinked(S.GA_CREATE_NONE_FREE) from error
                if ga_id is None:
                    raise NotLinked(S.GA_RENUMBER_FAILED)
                dpt = self._dpt_token(co.dpt)
                if dpt is not None:
                    project.set_group_address_dpt(ga_id, dpt)
                reasons: list[str] = []
                link_id = project.link_com_object_to_ga(
                    co.db_id,
                    ga_id,
                    is_sending=not project.get_links_for_com_object(co.db_id),
                    on_refused=not_as_one if as_one else reasons.append,
                )
                if link_id is None:
                    raise NotLinked(*reasons)
        except GroupAddressInUseError:
            raise
        except ValueError as error:
            raise NotLinked(str(error)) from error
        finally:
            raise_on_refusal.reset(token)

    @staticmethod
    def _dpt_token(dpt: Any) -> str | None:
        """The GA datapoint-type token for a com-object's DPT (``DPST-x-y`` / ``DPT-x``)."""
        if dpt is None or not dpt.major:
            return None
        # Honor an explicit sub-type (so 16.000 stays DPST-16-0); fall back to the
        # sub-number for fakes that predate the has_subtype flag.
        has_subtype = getattr(dpt, "has_subtype", bool(dpt.minor))
        return f"DPST-{dpt.major}-{dpt.minor}" if has_subtype else f"DPT-{dpt.major}"

    @_one_undo_step(
        lambda n: S.ML_LINK_GA_CO_DONE(n).format(count=n), structural=False, atomic=True
    )
    def mass_link_group_addresses(
        self,
        pairs: list[tuple[Any, int]],
        on_refused: Callable[[int, str], None] | None = None,
    ) -> tuple[int, list[str]]:
        """Mass Linker: :meth:`_link_pairs` as one undo step named after the objects."""
        return self._link_pairs(pairs, on_refused)

    @_one_undo_step(lambda _n: S.HISTORY_EV_LINK, structural=False, atomic=True)
    def _link_addresses(
        self,
        pairs: list[tuple[Any, int]],
        on_refused: Callable[[int, str], None] | None = None,
    ) -> tuple[int, list[str]]:
        """:meth:`_link_pairs` for several group addresses of one object, as one undo step."""
        return self._link_pairs(pairs, on_refused)

    def _link_pairs(
        self,
        pairs: list[tuple[Any, int]],
        on_refused: Callable[[int, str], None] | None,
    ) -> tuple[int, list[str]]:
        """Link each (com-object, existing group-address id) pair. The first group address a
        com-object links to becomes its sending address. ``on_refused`` gets the index of each
        pair the project refused and the reason, also one it raises."""
        project = self._api.project
        # Asked once for all links, as it evaluates the whole project.
        with project.noticing_unsecured(), project.asking_security_once():
            count, errors = (
                len(pairs) > 1
                and project.as_one_event(lambda: self._link_each(pairs, as_one=True))
            ) or self._link_each(pairs, on_refused)
        self._api.log.info(
            "mass link object->GA", plugin="project", linked=count, errors=len(errors)
        )
        return count, errors

    def _link_each(
        self,
        pairs: list[tuple[Any, int]],
        on_refused: Callable[[int, str], None] | None = None,
        *,
        as_one: bool = False,
    ) -> tuple[int, list[str]]:
        """:meth:`_link_pairs` one after the other. ``as_one``: raise ``NotAsOneEvent`` for the
        first one that is refused, before anything tells it."""
        count = 0
        errors: list[str] = []
        link_state: dict[int, tuple[set[int], bool]] = {}
        for index, (co, ga_id) in enumerate(pairs):
            if co.db_id is None:
                errors.append(f"{co.name}: no persistent id")
                continue
            if co.db_id not in link_state:
                existing = self._api.project.get_links_for_com_object(co.db_id)
                link_state[co.db_id] = (
                    {link.group_address_id for link in existing},
                    any(link.is_sending for link in existing),
                )
            linked_addresses, has_sender = link_state[co.db_id]
            if ga_id in linked_addresses:
                errors.append(f"{co.name}: already linked")
                continue
            # First *sending* link only: keep an existing sender rather than adding a second.
            reasons: list[str] = []
            try:
                link_id = self._api.project.link_com_object_to_ga(
                    co.db_id,
                    ga_id,
                    is_sending=not has_sender,
                    on_refused=not_as_one if as_one else reasons.append,
                )
            except ValueError as error:
                if on_refused is None:
                    raise
                link_id = None
                reasons.append(str(error))
            if link_id is None:
                if as_one:
                    raise NotAsOneEvent
                reason = " ".join(reasons) or "link failed"
                errors.append(f"{co.name}: {reason}")
                if on_refused is not None:
                    on_refused(index, reason)
                continue
            linked_addresses.add(ga_id)
            if not has_sender:
                link_state[co.db_id] = (linked_addresses, True)
            count += 1
        return count, errors

    @_one_undo_step(
        lambda n: S.ML_LINK_CO_CO_DONE(n).format(count=n), structural=False, atomic=True
    )
    def mass_link_objects(
        self,
        specs: list[tuple[ComObject, ComObject, str, str]],
        on_refused: Callable[[int, str], None] | None = None,
    ) -> tuple[int, list[str]]:
        """Mass Linker: for each (source, target, address, name) spec, create the group address and
        link both objects to it (source sending, target receiving). ``address`` (a group-address
        string, or empty for auto) and ``name`` are resolved per pair by the panel (first-free
        suggestion + editable override), matching the bulk linker's object<->object tab.
        ``on_refused`` gets the index of each pair that was left out and the reason."""
        project = self._api.project
        with project.noticing_unsecured():
            count, errors = (
                len(specs) > 1
                and project.as_one_event(
                    lambda: link_object_pairs(project, specs, as_one=True)
                )
            ) or link_object_pairs(project, specs, on_refused)
        self._api.log.info(
            "mass link object<->object",
            plugin="project",
            linked=count,
            errors=len(errors),
        )
        return count, errors

    @_one_undo_step(lambda n: S.TOOLS_COPY_DONE(n).format(count=n))
    def tools_extended_copy(
        self,
        ids: list[int],
        options: ExtendedCopyOptions,
        accept_losses: bool = False,
    ) -> tuple[int, list[str]]:
        """Copy the elements ``ids`` of ``options.source`` (devices by node id) with what is
        in them and their group addresses as ``options`` say (see :mod:`.extended_copy`), as
        the preview shows it. Without ``accept_losses`` nothing is made when some element
        cannot get an address (the error says so)."""
        self.extended_copy_ids = ()
        self.extended_copy_shared = ()
        lost: list[tuple[str, str]] = []
        shared: list[str] = []
        try:
            new_ids = self._api.project.extended_copy(
                ids,
                options,
                accept_losses=accept_losses,
                on_lost=lambda device, what: lost.append((device, what)),
                on_shared=shared.extend,
            )
        except PasteError as exc:
            return 0, [paste_error_text(exc)]
        except SecurityTablesFull as exc:
            return 0, [str(exc)]
        except MediumError as exc:
            return 0, [medium_error_text(exc)]
        except (CopyOptionsError, KeyError) as exc:
            return 0, [copy_options_error_text(exc)]
        self.extended_copy_ids = tuple(new_ids)
        self.extended_copy_shared = tuple(shared)
        return len(new_ids), [not_copied_text(lost)] if new_ids and lost else []

    def tools_extended_copy_preview(
        self, ids: list[int], options: ExtendedCopyOptions
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """What :meth:`tools_extended_copy` would create (see
        :func:`.extended_copy.plan_summary`), or None and why it cannot be made."""
        try:
            return self._api.project.extended_copy_preview(ids, options), []
        except MediumError as exc:
            return None, [medium_error_text(exc)]
        except (CopyOptionsError, KeyError) as exc:
            return None, [copy_options_error_text(exc)]

    def extended_copy_options(
        self, source: SourceKind = SourceKind.DEVICES
    ) -> ExtendedCopyOptions:
        """The Extended Copy options used last for copying ``source`` in the open project's
        group address style (``app.json``), else the defaults."""
        from xknxeditor.app.settings import load_settings

        stored: Any = load_settings("app").get(_EXTENDED_COPY_SETTING)
        kept = cast(dict[str, Any], stored) if isinstance(stored, dict) else {}
        data: Any = kept.get(self._extended_copy_key(source))
        if not isinstance(data, dict):
            return ExtendedCopyOptions(source=source)
        try:
            options = ExtendedCopyOptions.from_dict(cast(dict[str, Any], data))
        except CopyOptionsError:
            return ExtendedCopyOptions(source=source)
        return replace(options, source=source)

    def remember_extended_copy_options(self, options: ExtendedCopyOptions) -> None:
        """Keep ``options`` (their pages) for the next Extended Copy of their source kind in
        this group address style."""
        from xknxeditor.app.settings import load_settings, save_settings

        data = load_settings("app")
        stored: Any = data.get(_EXTENDED_COPY_SETTING)
        kept = cast(dict[str, Any], stored) if isinstance(stored, dict) else {}
        kept[self._extended_copy_key(options.source)] = options.remembered()
        data[_EXTENDED_COPY_SETTING] = kept
        save_settings("app", data)

    def _extended_copy_key(self, source: SourceKind) -> str:
        """Options are kept per source kind and group address style."""
        return f"{source.value}.{self._api.project.group_address_style.value}"

    @_one_undo_step(lambda n: S.TOOLS_REPLACE_DONE(n).format(count=n), atomic=True)
    def tools_replace_device(
        self, target_node_id: int, template_node_id: int
    ) -> tuple[int, list[str]]:
        """Replace a device by a template (another project device), keeping what belongs to its
        place: its room and trade, texts, status, additional addresses and IP settings, and the
        links and settings of its group objects. Composition: capture these, take the target off
        its line, clone the template (with its parameters, without the settings of its group
        objects) to the target's segment and individual address, remove the target, then give
        them to the clone, its com-objects matched by number + object size. The serial number and
        the loaded state are the old device's own and go with it. The errors name what the clone
        does not take. Roll back if a matched link cannot be restored: the target is then still in
        the project, and the error says why. So it is when the replacement as a whole makes the
        security tables of a device larger than its application allows. A device cannot replace
        itself, that would only lose its serial number and loaded state. ``replaced_differing``
        then tells which links went to an object that differs (see :mod:`.object_meaning`).
        """
        self.replaced_differing = ()
        if target_node_id == template_node_id:
            return 0, [S.TOOLS_REPLACE_ITSELF]
        project = self._api.project
        target = project.find_device_by_node_id(target_node_id)
        template = project.find_device_by_node_id(template_node_id)
        if target is None or template is None:
            return 0, ["device not found"]
        if reason := project.commissioning_conflict(
            target_node_id, activating=project.secure_commissioning_of(template_node_id)
        ):
            return 0, [reason]
        differing: list[MovedLinks] = []
        with project.whole_copy(replaced=target):
            result = self._replace_device(target, template, differing)
        self.replaced_differing = tuple(differing)
        return result

    def _replace_device(
        self, target: "Device", template: "Device", differing: list[MovedLinks]
    ) -> tuple[int, list[str]]:
        """:meth:`tools_replace_device` within the caller's undo step. ``differing`` gets the
        links moved to a group object that differs."""
        project = self._api.project
        target_node_id, template_node_id = target.node_id, template.node_id
        errors: list[str] = []
        # Of the plug-in data of the template.
        not_copied: list[str] = []
        plugin_data = project.plugin_data(template_node_id)
        # Why the project refused the link that ends the replacement.
        reasons: list[str] = []
        target_ia = target.individual_address
        segment = project.device_segments().get(target_node_id)
        target_name, target_label = target.name, device_label(target)
        place = project.device_place(target_node_id)
        # A plug-in stores flags, priorities, data types and texts for its configuration too: only
        # what was changed besides belongs to the device.
        own = project.own_object_settings(target)
        settings = (
            project.object_settings(target) if own is None else list(own.settings)
        )
        # number -> {ga_id: is_sending} for the target's linked objects.
        old_links: dict[int, dict[int, bool]] = {}
        for co in target.get_visible_com_objects():
            if co.db_id is None:
                continue
            for link in project.get_links_for_com_object(co.db_id):
                links = old_links.setdefault(co.number, {})
                sends = links.get(link.group_address_id, False) or link.is_sending
                links[link.group_address_id] = sends
        # Read while the device is still there.
        old_meanings = project.object_meanings(target) if old_links else {}
        # The replacement has to get all its additional addresses, unless the target lacks some
        # itself or has no address.
        has_all_addresses = project.additional_address_count(target) <= sum(
            1 for entry in project.additional_addresses(target_node_id) if entry.address
        )
        # Its addresses are free then. It is removed only once the copy is there, which would
        # get its id otherwise.
        project.unlink_device(target_node_id)
        if project.device_segments().get(target_node_id) is not None:
            raise _BulkEditFailed(f"{target_label}: {S.OPERATION_FAILED}")
        try:
            new_ids = project.clone_device(
                template_node_id,
                1,
                include_objects=False,
                segment_id=segment,
                address=parse_ia(target_ia)[2] if target_ia else None,
                require_additional_addresses=bool(target_ia) and has_all_addresses,
                unassigned=segment is None,
                on_lost=lambda _template, what: not_copied.append(what),
                link_plugin_groups=False,
                include_place=False,
            )
        except IndividualAddressInUseError as exc:
            raise _BulkEditFailed(
                S.TOPOLOGY_ADDRESS_IN_USE.format(address=target_ia)
            ) from exc
        except AdditionalAddressError as exc:
            raise _BulkEditFailed(
                f"{target_label}: {additional_address_error_text(exc)}"
            ) from exc
        if not new_ids:
            raise _BulkEditFailed(
                f"{device_label(template)}: {S.DEVICE_PRODUCT_DATA_MISSING}"
            )
        new_id = new_ids[0]
        new_dev = project.find_device_by_node_id(new_id)
        if new_dev is None:
            raise _BulkEditFailed(f"{device_label(template)}: {S.OPERATION_FAILED}")
        # Named before they take over the texts of the old ones.
        new_labels = {
            co.id: f"#{co.number} {com_object_display_name(co)}"
            for co in new_dev.get_visible_com_objects()
        }
        project.remove_device(target_node_id)
        if project.find_device_by_node_id(target_node_id) is not None:
            raise _BulkEditFailed(f"{target_label}: {S.OPERATION_FAILED}")
        project.set_device_name(new_id, new_dev.name, target_name)
        if segment is not None and not target_ia:
            project.park_device(new_id)
        lost = project.take_over_place(new_id, place) if place is not None else []
        taken, left = (
            (settings, []) if own is None else project.own_settings_for(new_id, own)
        )
        refused = project.apply_object_settings(new_id, taken, reset=False) + left
        new_dev = project.find_device_by_node_id(new_id) or new_dev
        new_objects = new_dev.get_visible_com_objects()
        new_meanings = project.object_meanings(new_dev) if old_links else {}
        mapped = 0
        for old in settings:
            # Popped: another object of the same number does not get them again.
            gas = sending_first(old_links.pop(old.number, {}).items())
            nco = matching_object(new_objects, old.number, old.size)
            if nco is None or nco.db_id is None:
                if gas or old.any_set:
                    addresses = [project.get_group_address(ga_id) for ga_id, _ in gas]
                    label = ", ".join(
                        [old.label, *(ga.address for ga in addresses if ga is not None)]
                    )
                    errors.append(S.TOOLS_REPLACE_NO_OBJECT.format(object=label))
                continue
            for ga_id, is_sending in gas:
                if (
                    project.link_com_object_to_ga(
                        nco.db_id,
                        ga_id,
                        is_sending=is_sending,
                        on_refused=reasons.append,
                    )
                    is None
                ):
                    ga = project.get_group_address(ga_id)
                    link = f"{old.label}, {ga.address}" if ga is not None else old.label
                    reason = " ".join(reasons) or S.OPERATION_FAILED
                    raise _BulkEditFailed(f"{link}: {reason}")
            if gas and old.acknowledges:
                project.set_acknowledged(nco.db_id, old.acknowledges)
            mapped += bool(gas)
            before = old_meanings.get(old.reference)
            after = new_meanings.get(nco.id)
            if gas and before and after and (found := differences(before, after)):
                addresses = [project.get_group_address(ga_id) for ga_id, _ in gas]
                differing.append(
                    MovedLinks(
                        old.label,
                        new_labels.get(nco.id, old.label),
                        tuple(ga.address for ga in addresses if ga is not None),
                        found,
                    )
                )
        # The controls of the template keep the group addresses the new device links.
        project.copy_plugin_groups(
            new_id,
            {ga: ga for ga in plugin_data.groups},
            plugin_data,
            lambda _template, what: not_copied.append(what),
        )
        errors += [
            S.TOOLS_REPLACE_SETTINGS_REFUSED.format(object=old.label) for old in refused
        ]
        errors += lost
        errors += dict.fromkeys(not_copied)
        self._api.log.info(
            "replace device",
            plugin="project",
            target=target_node_id,
            template=template_node_id,
            mapped=mapped,
            errors=len(errors),
        )
        return mapped, errors

    @_one_undo_step(lambda n: S.TOOLS_SHIFT_DONE(n).format(count=n), atomic=True)
    def tools_shift_addresses(
        self, node_ids: list[int], offset: int
    ) -> tuple[int, list[str]]:
        """Shift the device octet of each selected individual address by ``offset``.

        All-or-nothing: the whole destination state is preflighted for out-of-range values and
        collisions of devices. If any conflict is found, nothing is written. If the project
        refuses an address later (e.g. an additional address of another device), the addresses
        written before it are taken back."""
        devices = self._api.project.devices
        by_id = {d.node_id: d for d in devices}
        selected_ids = [n for n in node_ids if n in by_id]
        errors: list[str] = []

        targets: dict[int, str] = {}
        for nid in selected_ids:
            dev = by_id[nid]
            new = shifted_ia(dev.individual_address, offset)
            if new is None:
                errors.append(f"{device_label(dev)} {S.TOOLS_SHIFT_INVALID}")
            elif new != dev.individual_address:
                if reason := self._api.project.commissioning_conflict(
                    nid, activating=False
                ):
                    return 0, [reason]
                targets[nid] = new

        # Full final state: movers take their target, everyone else keeps their address. A shared
        # address string means a real clash (the string includes area.line, so lines never mix).
        final: dict[str, list[Device | UnloadedDevice]] = {}
        for d in devices:
            ia = targets.get(d.node_id, d.individual_address)
            if ia:
                final.setdefault(ia, []).append(d)
        # Devices without product data stay where they are: only a new address can meet theirs.
        wanted = set(targets.values())
        for unloaded in self._api.project.unloaded_devices:
            if unloaded.individual_address in wanted:
                final[unloaded.individual_address].append(unloaded)
        # Only an address a mover gets counts: an existing duplicate elsewhere stays as it is.
        for ia, group in final.items():
            if ia in wanted and len(group) > 1:
                who = ", ".join(device_label(d) for d in group)
                errors.append(f"{who}: {S.TOPOLOGY_ADDRESS_IN_USE.format(address=ia)}")

        if errors:
            return 0, errors  # abort; write nothing

        def _octet(device: "Device") -> int:
            parts = device.individual_address.split(".")
            return int(parts[2]) if len(parts) == 3 and parts[2].isdigit() else 0

        # Apply movers in the direction that frees each address before it is targeted.
        movers = sorted((by_id[n] for n in targets), key=_octet, reverse=offset > 0)
        changed = 0
        for dev in movers:
            old = dev.individual_address
            try:
                accepted = self._api.project.set_device_individual_address(
                    dev.node_id, old, targets[dev.node_id]
                )
            except ValueError as exc:
                # An MCP call gets the reason as an error.
                raise _BulkEditFailed(str(exc)) from exc
            if not accepted:
                # The user was told the reason.
                raise _BulkEditFailed(f"{targets[dev.node_id]}: {S.OPERATION_FAILED}")
            changed += 1
        self._api.log.info(
            "shift addresses", plugin="project", offset=offset, changed=changed
        )
        return changed, errors

    @_one_undo_step(lambda n: S.TOOLS_SHIFT_GA_DONE(n).format(count=n), atomic=True)
    def tools_shift_group_addresses(
        self, ga_ids: list[int], offset: int
    ) -> tuple[int, list[str]]:
        """Shift the raw value of each selected group address by ``offset``.

        Mirrors the individual-address shift: the full destination state is preflighted for
        out-of-range values and collisions (against moving and stationary addresses alike), and
        nothing is written if any conflict is found. Com-object links are preserved because the
        project renumbers via its change-address command. Moves are applied in the order that
        frees each target before it is used, so no intermediate write clashes. When a linked
        device cannot take the Security of the group an address would be in, none is moved."""
        from xknxeditor.proj import GroupAddressSecurityError
        from xknxeditor.proj.core.addressing import format_ga

        gas = self._api.project.group_addresses
        by_id = {g.id: g for g in gas}
        selected_ids = [g for g in ga_ids if g in by_id]
        if reason := self._api.project.group_address_conflict(set(selected_ids)):
            return 0, [reason]
        style = self._api.project.group_address_style
        errors: list[str] = []

        targets: dict[int, int] = {}
        for gid in selected_ids:
            ga = by_id[gid]
            new = ga.raw + offset
            if not 1 <= new <= 0xFFFF:
                errors.append(
                    f"{ga.address} {ga.name}".strip() + f" {S.TOOLS_SHIFT_INVALID}"
                )
            else:
                targets[gid] = new

        # Full final state: movers take their target raw value, everyone else keeps theirs.
        final: dict[int, list[str]] = {}
        for g in gas:
            raw = targets.get(g.id, g.raw)
            final.setdefault(raw, []).append(g.name or g.address)
        wanted = set(targets.values())
        # Only an address a mover gets counts: an existing duplicate elsewhere stays as it is.
        for raw, who in final.items():
            if raw in wanted and len(who) > 1:
                taken = S.TOPOLOGY_ADDRESS_IN_USE.format(address=format_ga(raw, style))
                errors.append(f"{', '.join(who)}: {taken}")

        if errors:
            return 0, errors  # abort; write nothing

        # Apply in the direction that frees each target before it is written to.
        movers = sorted(
            (by_id[g] for g in targets), key=lambda g: g.raw, reverse=offset > 0
        )
        try:
            refused = self._api.project.renumber_group_addresses(
                [(ga.id, format_ga(targets[ga.id], style)) for ga in movers]
            )
        except GroupAddressSecurityError as exc:
            raise _BulkEditFailed(str(exc)) from exc
        if refused is not None:
            raise _BulkEditFailed(f"{refused}: {S.OPERATION_FAILED}")
        changed = len(movers)
        self._api.log.info(
            "shift group addresses", plugin="project", offset=offset, changed=changed
        )
        return changed, errors

    def _tell(self, event: str, reason: str, **fields: Any) -> None:
        """Log ``event`` and tell the user ``reason`` instead of the technical entry."""
        self._api.log.warning(event, plugin="project", **fields, told=reason)
        self._api.tell_refused(reason)
