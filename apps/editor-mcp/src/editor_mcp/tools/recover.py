# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Recover tools (BUS): rebuild a project from the devices on the bus, as the Recover window does.

Scan an address range (each device is identified against the catalog; devices whose product is
missing are fetched from the online catalog), read the selected devices back (parameters, group
addresses, links, flags), verify them, search the parameters of incomplete ones again with more
effort, and add them to the open project or to a new one. Reading from the bus changes nothing on
the devices.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from editor_mcp.context import (
    HostPath,
    McpContext,
    make_tool,
    replace_project,
    require_project,
)
from editor_mcp.tools.connection import (
    not_started,
    preflight_not_compared,
)
from xknxeditor.app.kept_products import kept_and_shared
from xknxeditor.proj.core.event_store import history_from

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
    from xknxeditor.recover import DifferingByte

# How often a waiting tool looks whether the bus operation has ended.
_POLL_SECONDS = 0.25
# The differing bytes listed per device at most; the others are counted.
_DIFFERENCES = 20
# Adding to a new project creates and fills it, which takes a while for many devices.
_SLOW = 600.0


def _status_code(state: str) -> str:
    """A stable code for an entry's state (the window shows it translated)."""
    from xknxeditor.app.plugins.recover.messages import S

    return {
        S.STATE_FOUND: "found",
        S.STATE_AMBIGUOUS: "ambiguous",
        S.STATE_NO_APP: "no_application",
        S.STATE_UNPROGRAMMED: "unprogrammed",
        S.STATE_RECOVERED: "recovered",
        S.STATE_INCOMPLETE: "incomplete",
        S.STATE_UNREAD: "partly_read",
        S.STATE_EXISTS: "exists",
        S.STATE_ERROR: "error",
    }.get(state, "")


def _in_project(
    service: RecoverService, entry: RecoverEntry
) -> list[dict[str, Any]] | None:
    """The devices the open project has at the address of ``entry``."""
    matches = service.project_matches()
    found = matches.get(entry.address) if matches is not None else None
    if found is None:
        return None
    return [
        {
            "node_id": match.device.node_id,
            "name": match.device.name,
            "comparison": match.comparison.value,
            "manufacturer_id": app_id.manufacturer_id if app_id else None,
            "application_number": app_id.application_number if app_id else None,
            "application_version": app_id.application_version if app_id else None,
            "application_version_text": app_id.version_text if app_id else None,
        }
        for match in found
        for app_id in (match.device.app_id,)
    ]


def _difference(found: DifferingByte) -> dict[str, Any]:
    """One byte the device differs in, as ``recover_status`` describes it."""
    place: dict[str, Any] = (
        {
            "segment": found.segment_id,
            "address": None if found.address is None else f"{found.address:#06x}",
        }
        if found.segment_id is not None
        else {
            "object_index": found.object_index,
            "object_type": found.object_type,
            "occurrence": found.occurrence,
            "property_id": found.property_id,
        }
    )
    return {
        **place,
        "offset": found.offset,
        "device": f"{found.device:#04x}",
        "planned": f"{found.planned:#04x}",
        "reason": "no_settings_give_it" if found.implausible else "differs",
        "stored": None
        if found.setting is None
        else "setting"
        if found.setting
        else "fixed",
        "parameters": list(found.parameters),
        "more_parameters": found.more_parameters,
    }


def _entry(service: RecoverService, entry: RecoverEntry) -> dict[str, Any]:
    from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga

    app_id = entry.app_id
    recovered = entry.recovered
    verification = entry.verification
    classes = verification.classes if verification is not None else None
    return {
        "address": entry.address,
        "mask_version": f"{entry.mask_version:#06x}",
        "manufacturer_id": app_id.manufacturer_id if app_id is not None else None,
        "application_number": app_id.application_number if app_id else None,
        "application_version": app_id.application_version if app_id else None,
        "application_version_text": app_id.version_text if app_id else None,
        "in_project": _in_project(service, entry),
        "product_ref_id": entry.product_ref_id,
        "product_name": entry.product_name,
        "status": _status_code(service.entry_state(entry)),
        "state": service.entry_state(entry),
        "selected": entry.selected,
        "recoverable": entry.recoverable,
        "ambiguous": entry.ambiguous,
        "candidates": entry.candidates,
        "catalog_candidates": [
            {"index": index, **asdict(candidate)}
            for index, candidate in enumerate(entry.catalog_candidates)
        ],
        "hardware2program_ref_id": entry.hardware2program_ref_id,
        "product_mask_version": entry.product_mask_version,
        "match_reason": entry.match_reason or None,
        "compatibility_checked": entry.compatibility_checked,
        "version_mismatch": entry.version_mismatch,
        "version_warning": service.version_warning(entry) or None,
        "online_versions": [asdict(option) for option in entry.online_versions]
        if entry.other_versions_available
        else [],
        "recovered": (
            {
                "group_addresses": [
                    format_ga(ga, GroupAddressStyle.THREE_LEVEL)
                    for ga in recovered.group_addresses
                ],
                "links": len(recovered.links),
                "parameters": len(recovered.parameters.values),
                "unknown_parameters": len(recovered.parameters.unknown),
                "unrecoverable_parameters": len(recovered.parameters.unrecoverable),
                "parameters_not_found": len(recovered.parameters.not_found),
                "complete": recovered.parameters.complete,
                "not_read": list(recovered.unread),
                "differing_bytes": recovered.parameters.differing_bytes,
                "differing_objects": recovered.parameters.differing_objects,
                "differences": [
                    _difference(found)
                    for found in recovered.parameters.differences[:_DIFFERENCES]
                ],
                "more_differences": max(
                    0, len(recovered.parameters.differences) - _DIFFERENCES
                ),
                "differing_bytes_without_place": recovered.parameters.unlocated_bytes,
                "more_effort_may_help": recovered.parameters.limited,
                "search_effort": recovered.effort.value,
                "order_info": recovered.dossier.order_info,
                "friendly_name": recovered.dossier.friendly_name,
                "addin_data": {
                    app_id: len(entries)
                    for app_id, entries in recovered.addin_data.items()
                },
            }
            if recovered is not None
            else None
        ),
        "verify_result": verification.result if verification is not None else None,
        "verify_changed_bytes": classes.config_bytes if classes is not None else None,
        "verify_default_bytes": classes.default_bytes if classes is not None else None,
        "verify_runtime_bytes": classes.runtime_bytes if classes is not None else None,
        "verify_not_loaded": [p.part.value for p in verification.report.not_loaded]
        if verification is not None
        else [],
        "verify_not_compared": preflight_not_compared(verification.report)
        if verification is not None
        else [],
        "verify_error": entry.verify_error,
        "applied": service.is_applied(entry),
        "error": entry.error,
        "kept_reason": entry.kept_reason,
        "details": service.entry_detail(entry),
    }


def _scan_result(service: RecoverService) -> dict[str, Any]:
    """What the last scan tells besides the devices it could read."""
    report = service.scan_report()
    lists = service.scan_lists()
    return {
        "scan_complete": report.complete if report is not None else None,
        "scan_interrupted": report.interrupted if report is not None else None,
        "not_answering": [
            {
                "address": device.address,
                "node_id": device.node_id,
                "name": device.name,
                "programmed": device.programmed,
            }
            for device in lists.silent
        ],
        "not_readable": [
            {
                "address": device.address,
                "node_id": device.node_id,
                "name": device.name or None,
            }
            for device in lists.unreadable
        ],
    }


def _state(
    service: RecoverService, connected: bool, interrupted: bool
) -> dict[str, Any]:
    from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga

    progress: dict[str, Any] | None = None
    if service.phase == "scanning":
        progress = {
            "done": service.scan_done,
            "total": service.scan_total,
            "address": service.scan_current,
        }
    elif service.phase == "recovering":
        progress = {
            "done": service.recover_done,
            "total": service.recover_total,
            "address": service.recover_current,
            "stage": service.recover_stage,
        }
    elif service.phase == "searching":
        progress = {
            "done": service.recover_done,
            "total": service.recover_total,
            "address": service.recover_current,
        }
    kept, shared = kept_and_shared(service.kept_programs)
    return {
        "connected": connected,
        "interrupted": interrupted,
        "phase": service.phase,
        "busy": service.busy,
        "progress": progress,
        "error": service.error,
        "auto_apply": service.auto_apply,
        "search_effort": service.effort.value,
        "catalog_fetch": service.fetch_status or None,
        "catalog_fetch_error": service.fetch_error or None,
        "differs_from_project": kept,
        "application_differs_from_project": shared,
        "apply_status": service.apply_status or None,
        "apply_error": service.apply_error or None,
        "apply_warning": service.apply_warning() or None,
        "added_partly_read": [entry.address for entry in service.added_unread()],
        "totals": service.recovery_totals(),
        "link_warnings": [
            {
                "group_address": format_ga(
                    w.group_address, GroupAddressStyle.THREE_LEVEL
                ),
                "kind": w.kind,
                "senders": w.senders,
                "receivers": w.receivers,
            }
            for w in service.link_warnings()
        ],
        **_scan_result(service),
        "entries": [_entry(service, entry) for entry in service.entries],
    }


def _not_read(state: dict[str, Any]) -> list[str]:
    """The addresses of the devices whose read-back failed."""
    return [
        entry["address"]
        for entry in state["entries"]
        if entry["recovered"] is None and entry["error"]
    ]


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)

    def service() -> RecoverService:
        if ctx.recover is None:
            raise ToolError("recovering from the bus is not available here")
        return ctx.recover

    def state() -> dict[str, Any]:
        recover = service()

        def _read() -> dict[str, Any]:
            recover.advance()
            recover.match_changed_catalog()
            return _state(recover, recover.connected(), ctx.api.connection.interrupted)

        return ctx.run_on_ui(_read)

    def wait(timeout: float) -> dict[str, Any]:
        """The state once the running bus operation (and the catalog fetch after a scan) has
        ended, or after ``timeout`` s with it still running."""
        end = time.monotonic() + max(timeout, 0.0)
        current = state()
        while current["busy"] and time.monotonic() < end:
            time.sleep(_POLL_SECONDS)
            current = state()
        return current

    def run_operation(what: str, begin: Any, timeout: float) -> dict[str, Any]:
        recover = service()

        @history_from("mcp")
        def _start() -> str | None:
            if not recover.connected():
                return "no"
            if recover.busy:
                return "busy"
            recover.error = None
            begin()
            if recover.error:
                return recover.error
            return None if recover.busy else "not started"

        problem = ctx.run_on_ui(_start)
        if problem == "busy":
            raise ToolError(
                f"{what} could not start: the recovery is still running; recover_stop ends it"
            )
        if problem is not None:
            raise not_started(ctx.api.connection, what)
        return wait(timeout)

    def entries_at(addresses: list[str]) -> list[RecoverEntry]:
        by_address = {entry.address: entry for entry in service().entries}
        unknown = [address for address in addresses if address not in by_address]
        if unknown:
            raise ToolError(f"not found by the scan: {', '.join(unknown)}")
        return [by_address[address] for address in addresses]

    @tool("read")
    def recover_status() -> dict[str, Any]:
        """The state of the recovery from the bus, as the Recover window shows it. Returns
        {connected, interrupted (the open connection is lost at the moment, see
        connection_status), phase (idle | scanning | scanned | recovering | verifying | recovered),
        busy, progress ({done, total, address, stage?} while scanning or reading back, else
        null), error, auto_apply, catalog_fetch (the online-catalog fetch after a scan, or
        null), apply_status, apply_error (the outcome of the last add to a project),
        apply_warning (devices added, by auto_apply too, lack parts that could not be read; else
        null), added_partly_read (the addresses of these devices), totals
        {devices, group_addresses, links, unknown}, link_warnings [{group_address, kind
        (no_sender | multiple_senders), senders, receivers}], scan_complete (whether the last scan
        tells something about every address of its range; false after a stop or while the
        connection to the interface was lost: nothing is known about the other addresses; null
        before a scan has ended), scan_interrupted (the connection to the interface was lost
        during it: addresses that did not answer from then on are not listed), not_answering
        [{address, node_id, name, programmed}] (the devices of the open project that did not
        answer the last scan, as the project has them now; possible reasons: no power, not
        connected to the bus, another address than in the project, or a coupler in between that
        does not pass the telegrams on. programmed false: according to the project never
        programmed with this address, so it cannot answer there yet. The address the editor
        itself sends from, as that of a USB interface, is not listed. Empty when no project, or
        another one, was open during the scan), not_readable [{address, node_id, name}] (a device
        responded, but its data could not be read; node_id and name null when the project has no
        device there), entries}. After a change of the catalog (an import, another project) the
        devices are matched with its products again, without the bus: busy is true meanwhile.
        Each entry has
        {address, mask_version, manufacturer_id, application_number, application_version,
        application_version_text (major.minor, 0x2A is 2.10), in_project [{node_id, name,
        comparison, manufacturer_id, application_number, application_version,
        application_version_text}] (the devices the project open now has at this address, with
        the application the project has for them, null when it has none or does not say which;
        comparison with the application the device reported: same | other_version (no fault) |
        other_application | no_application_reported (it has none, or does not tell it, e.g.
        after a secure commissioning) | nothing_to_compare (no application known in the
        project). Empty: not in the project; null: no project is open, or a background task
        holds it and nothing is known yet), product_ref_id, product_name (in
        the product language), status (found | ambiguous | no_application | unprogrammed
        | recovered | incomplete (the values found do not fit what was read,
        recover_search_again may help) | partly_read (see not_read; tell the user before adding
        it) | exists | error), state (the window's text), selected, recoverable,
        ambiguous (multiple variants or another version: check before selecting),
        candidates (count), catalog_candidates [{index, product_ref_id, hardware2program_ref_id,
        application_id, product_name, hardware_name, order_number, manufacturer_name,
        mask_version, application_version, mediums, match_reason}],
        hardware2program_ref_id, product_mask_version, compatibility_checked (master declaration
        available), match_reason (exact | compatible_mask | different_version |
        different_version_compatible_mask). catalog_fetch_error retains download/import errors.
        differs_from_project and application_differs_from_project list the hardware programs the
        catalog has from a project with other product data than a download (as in
        catalog_import_product).
        version_mismatch and version_warning identify a different decoding version even after
        verification. online_versions [{catalog_item_id, product_name, order_number,
        application_version (raw byte)}] lists other versions offered for manual product loading.
        recovered ({group_addresses, links, parameters, unknown_parameters,
        complete (the values found fit what was read), not_read [the parts the device gave
        nothing of, e.g. "group object table" or "memory segment ...": what they hold is
        missing, also when complete is true; a property the device says it does not have is not
        listed], differing_bytes and differing_objects (how many bytes and group objects do not
        fit; both 0 when complete), differences (the first 20 of these bytes: [{segment (id of
        the memory segment) and address (hex, null where the product gives none), or for a
        property object_index or object_type with occurrence, and property_id; offset (in the
        segment or property, from 0), device (the byte read) and planned (the byte a download of
        the values found leaves there), both hex, reason (differs | no_settings_give_it: the byte
        belongs to a stored value that no settings give; device and planned can be equal, so do
        not call it a difference), stored (setting: what is there depends on the user's settings
        | fixed: only hidden values the product fixes are stored there | null: not known), parameters [the texts or names of the parameters stored there, those
        in use first], more_parameters (how many are not named)}]), more_differences (how many
        more bytes there are; the snapshot has them all), differing_bytes_without_place (how many
        of differing_bytes have no known place, e.g. in an older snapshot),
        order_info, friendly_name (the name an IP device holds, which becomes the device's name
        when it is not just its product's text; null for other devices and when it was not read
        in full)} once read back, else null), verify_result (what Verify found of the group
        communication, as result of connection_evaluate_device: "match", "only_benign",
        "different", "not_loaded", "incomplete" or "nothing_compared"; only the first two say that
        it matches; null before Verify), verify_not_compared (what could not be compared, as
        not_compared there), verify_error (why Verify failed, else null), verify_changed_bytes
        (configured bytes that differ; 0 alone does not say that the device matches),
        verify_default_bytes and verify_runtime_bytes
        (bytes only reset to a default, and bytes the device manages itself, as
        connection_evaluate_device classifies them), verify_not_loaded (parts the device tells
        are not loaded, as not_loaded of connection_evaluate_device), applied (in the open project;
        false again once the device was deleted there or its add undone: recover_add_to_project
        adds it again, auto_apply does not), error (why reading or adding it failed, or why a new
        result of recover_read_back or recover_search_again did not replace it there),
        kept_reason (after another read-back that failed, or was incomplete where the earlier one was complete: why
        recovered is still the earlier result; else null), details}."""
        return state()

    @tool("destructive", open_world=True)
    def recover_scan(start: str, end: str, timeout: float = 600.0) -> dict[str, Any]:
        """Scan the individual addresses ``start`` to ``end`` (e.g. "1.1.1" and "1.1.255") on
        the bus for devices and identify each against the catalog, replacing the last scan; the
        missing exact applications are fetched using the alternative catalog's structured index
        and saved login, then the online manufacturer catalog for unresolved devices. Download
        failures are reported in catalog_fetch_error, also the request for an account for the
        alternative catalog, with the devices still without their application that it has. No
        account is created automatically.
        Only reads from the devices. Waits up to ``timeout`` s for the scan (and the fetch) to
        end; returns the state as recover_status does (``busy`` true when it still runs).
        Unambiguous recoverable devices come selected for the read-back."""
        try:
            from xknxeditor.recover import iter_addresses

            count = sum(1 for _ in iter_addresses(start, end))
        except Exception as exc:
            raise ToolError(f"invalid range {start}..{end}: {exc}") from exc
        if count == 0:
            raise ToolError(f"empty range {start}..{end}")
        recover = service()
        return run_operation(
            "the scan", lambda: recover.start_scan(start, end), timeout
        )

    @tool("write")
    def recover_choose_candidate(
        device_address: str, candidate_index: int, timeout: float = 3600.0
    ) -> dict[str, Any]:
        """Choose the product of a device, as in the product dropdown. candidate_index is the
        zero-based index in recover_status.catalog_candidates. Before read-back, different
        versions and ambiguous matches remain deselected; recover_select confirms the choice.
        A device already read (from the bus or a snapshot) can get another product with the
        application_id it was read with, and stays selected or not. Where its parameters depend
        on the product, they are searched again in what was read, with the search effort of the
        earlier result: waits up to ``timeout`` s for it; the product changes when that ends
        (busy true: still running), and stays as it was when it fails (the entry's error says
        why). Refused while busy, for a device in the open project, and after read-back for
        a product of another application_id (scan again). Returns recover_status; no bus or
        project edit."""
        recover = service()

        @history_from("mcp")
        def _choose() -> None:
            recover.choose_candidate(device_address, candidate_index)

        ctx.run_on_ui(_choose)
        # A search that has ended already still has its result to be taken.
        if recover.phase == "searching":
            wait(timeout)
            ctx.run_locked(recover.poll, timeout=_SLOW)
        return state()

    @tool("write", open_world=True)
    def recover_load_other_version(
        device_address: str, catalog_item_id: str, timeout: float = 300.0
    ) -> dict[str, Any]:
        """Load one other-version article from recover_status.entries[].online_versions into
        the local catalog, as the Other Versions dialog. Does not change or read the device.
        Recovery compatibility is unconfirmed: parameters and group objects may differ.
        Leaves the device deselected; recover_select explicitly chooses it for read-back.
        A result using another version is marked and never added to the project automatically.
        Refused while busy or after read-back. Returns recover_status after completion or timeout
        (busy true). Download/import errors remain in catalog_fetch_error. Outside project undo."""
        ctx.run_on_ui(
            lambda: service().start_load_other_version(device_address, catalog_item_id)
        )
        return wait(timeout)

    @tool("write")
    def recover_select(addresses: list[str], selected: bool = True) -> dict[str, Any]:
        """Select (``selected`` true) or deselect the scanned devices at ``addresses`` (their
        individual addresses, e.g. ["1.1.3"]) for the read-back, as the window's checkboxes
        do; only recoverable devices (a product in the catalog) can be selected. Returns the
        state as recover_status does."""
        recover = service()

        def _select() -> None:
            if recover.busy:
                raise ToolError("the recovery is running; wait or recover_stop first")
            targets = entries_at(addresses)
            refused = [e.address for e in targets if selected and not e.recoverable]
            if refused:
                raise ToolError(f"no product in the catalog for: {', '.join(refused)}")
            for entry in targets:
                entry.selected = selected

        ctx.run_on_ui(_select)
        return state()

    @tool("write", open_world=True)
    def recover_read_back(timeout: float = 1800.0) -> dict[str, Any]:
        """Read the selected devices back from the bus: their parameters, group addresses,
        links, flags, priorities and supported DCA data (Recover Selected). MDT symbol recovery reads
        all pixels and validates their checksums; unreadable pixels fail that device.
        Siemens classic gateways include their stored DCA property images; supported
        DALI-2 gateways include cached discovery data alongside KNX parameters. No fresh
        DALI discovery is started. GTS layouts and VisuControl data come from parameter memory. Only reads from the devices.
        A device read before keeps its earlier result when reading it again fails, or gives an
        incomplete result where the earlier one is complete (kept_reason says so). A device this
        recovery already added to the open project is replaced there by its new result, with or
        without auto_apply, or left as it is with the reason in the entry's error: one undoable
        step each and the same rules as for recover_search_again. One that was in the project
        before stays as it is (status exists). With auto_apply on and
        a project open, each device read with the same application version is added to it when
        recover_status or this tool sees it. Waits up to ``timeout`` s; returns the state as
        recover_status does."""
        recover = service()
        if not any(e.selected and e.recoverable for e in recover.entries):
            raise ToolError(
                "no recoverable device selected; recover_scan, recover_select"
            )
        result = run_operation("the read-back", recover.start_recover, timeout)
        if recover.auto_apply or recover.has_new_results:
            ctx.run_locked(recover.poll, timeout=_SLOW)
            result = state()
        return result

    @tool("read", open_world=True)
    def recover_verify(timeout: float = 1800.0) -> dict[str, Any]:
        """Check each selected read-back device against the bus: encode its group communication
        as read and compare with the device's memory (Verify); only reads. Sets each entry's
        verify_result, verify_not_compared, verify_error,
        verify_changed_bytes (configured bytes that differ), verify_default_bytes and
        verify_runtime_bytes, classified as connection_evaluate_device classifies a preview, and
        verify_not_loaded (parts not loaded in the device, which need a full download). A device
        is verified with verify_result "match" or "only_benign" (see recover_status).
        Waits up to ``timeout`` s; returns the state as recover_status does."""
        recover = service()
        if not recover.chosen():
            raise ToolError(
                "no selected device read back yet; recover_read_back, recover_select"
            )
        return run_operation("the verification", recover.start_verify, timeout)

    @tool("write")
    def recover_stop() -> dict[str, Any]:
        """Stop the running scan, read-back, verification or search again after the current
        device (Stop).
        Returns the state as recover_status does."""
        recover = service()
        ctx.run_on_ui(recover.stop)
        return state()

    @tool("write")
    def recover_set_auto_apply(enabled: bool) -> dict[str, Any]:
        """Whether devices read back are added to the open project right away (the window's
        checkbox, off by default). Returns the state as recover_status does."""
        recover = service()

        def _set() -> None:
            recover.auto_apply = enabled

        ctx.run_on_ui(_set)
        return state()

    @tool("write")
    def recover_set_search_effort(effort: str) -> dict[str, Any]:
        """How many values the search for the settings a device keeps no copy of tries, for the
        next read-back and search again (the window's Search Effort): "fast",
        "medium" (the default), "maximum" or "unlimited" (until no value fits better; recover_stop ends it
        with the result so far). More finds settings in devices with many channels, but takes
        longer. Returns the state as recover_status does."""
        from xknxeditor.recover import RecoveryEffort

        recover = service()
        try:
            chosen = RecoveryEffort(effort)
        except ValueError:
            raise ToolError(
                f"unknown effort {effort!r}; one of fast, medium, maximum, unlimited"
            ) from None

        def _set() -> None:
            recover.effort = chosen

        ctx.run_on_ui(_set)
        return state()

    @tool("write")
    def recover_search_again(timeout: float = 3600.0) -> dict[str, Any]:
        """Search the parameters of the selected devices whose result does not fit what was read
        off them (an entry's recovered.complete is false) again, in what was read, with the
        search effort set (Search Again); needs no bus. A device this recovery already added to
        the open project gets the parameters, flags and links of the new result, one undoable
        step (it has another node_id then); its name, description, comment, installation hints,
        status, room, trades, serial number, additional addresses and IP settings stay. The
        device is left as it is, with the reason in the entry's error, applied false and the new
        result kept in the entry, when
        - it was removed or its address or product was changed: recover_add_to_project adds the
          result as a new device,
        - its parameters, flags, links or other settings were changed since it was added: to use
          the result all the same, remove the device and call recover_add_to_project,
        - it was downloaded securely and holds a KNX Secure key, which would be deleted with it.
        Nothing is replaced either when the project was closed or opened again since, or another
        one opened. Waits up to ``timeout`` s;
        returns the state as recover_status does."""
        recover = service()

        @history_from("mcp")
        def _start() -> str | None:
            if recover.busy:
                return "busy"
            if not recover.can_search_again():
                return "none"
            recover.start_search_again()
            return None

        problem = ctx.run_on_ui(_start)
        if problem == "busy":
            raise ToolError(
                "the search could not start: the recovery is still running; recover_stop "
                "ends it"
            )
        if problem == "none":
            raise ToolError(
                "no selected device read back is incomplete; recover_read_back, "
                "recover_select"
            )
        wait(timeout)
        ctx.run_locked(recover.poll, timeout=_SLOW)
        return state()

    @tool("write", edits_project=True)
    def recover_add_to_project() -> dict[str, Any]:
        """Add every selected device read back and not yet added to the open project (Add to
        Open Project), trying again the ones an earlier add could not add, and adding again the
        ones deleted there or whose add was undone; each device is one
        undoable step, on the line of its address (a line or segment it needs is created). A
        result recover_read_back or recover_search_again did not use because the device in the
        project holds a KNX Secure key or was changed is refused as long as that is so and the device is there. A
        device whose add fails changes nothing; its entry's error says why. One read only in
        part (status partly_read) is added without the rest: apply_warning and
        added_partly_read say so. Returns {added,
        failed (how many devices this call tried and could not add; one whose address the
        project already has is left out, its status is exists), not_read (the addresses of the
        devices that could not be read, so there was nothing to add), ...the state as
        recover_status does}."""
        recover = service()
        require_project(ctx)

        def _apply() -> tuple[int, int]:
            return recover.apply_to_open_project(), recover.apply_failed

        added, failed = ctx.run_locked(_apply, timeout=_SLOW)
        current = state()
        return {
            "added": added,
            "failed": failed,
            "not_read": _not_read(current),
            **current,
        }

    @tool("destructive")
    def recover_add_to_new_project(
        path: HostPath, overwrite: bool = False
    ) -> dict[str, Any]:
        """Create a new project at ``path`` (a ".xknx" file; the extension is added when
        missing), close the open one and add every selected device read back to the new one
        (Create New Project…). When the file already exists, the call fails and changes nothing.
        With ``overwrite`` true it is replaced (project_undo does not bring it back), so ask the
        user first. The file of the open project is never replaced.
        The project in the file replaced is saved as a backup before (kind "import", see
        backup_list), also when automatic backups are off; backup_restore brings it back. When the
        backup cannot be written, the call fails and nothing is replaced. A file without an intact
        project gets no backup and is kept beside it under another name, which ``notices`` tells.
        Devices read only in part are added as recover_add_to_project does.
        Returns {added, failed (how many devices this call tried and could not add), not_read
        (the addresses of the devices that could not be read, so there was nothing to add), path,
        replaced_backups (the paths of the backups made, [] when nothing was replaced: tell the
        user), notices (messages about the switch and the file replaced), ...the state as
        recover_status does}."""
        recover = service()
        if not recover.chosen():
            raise ToolError(
                "no selected device read back yet; recover_read_back, recover_select"
            )
        from xknxeditor.app.plugins.recover.service import project_file

        target = project_file(path)
        project = ctx.api.project

        def _apply() -> tuple[int, int, list[str], list[str]]:
            if recover.is_open_project(target):
                raise ToolError(
                    f"{target} is the open project and is never replaced, choose another path"
                )
            if target.exists() and not overwrite:
                raise ToolError(
                    f"{target} already exists, choose another path or pass overwrite=true "
                    "to replace it"
                )
            before = len(project.notices)
            added = recover.create_project_and_apply(target, replace=overwrite)
            backups = [str(path) for path in project.replaced_backups]
            notices = [text for _level, text in project.notices[before:]]
            return added, recover.apply_failed, backups, notices

        added, failed, backups, notices = replace_project(ctx, _apply, timeout=_SLOW)
        current = state()
        return {
            "added": added,
            "failed": failed,
            "not_read": _not_read(current),
            "path": str(target),
            "replaced_backups": backups,
            "notices": notices,
            **current,
        }

    @tool("read")
    def recover_snapshot() -> dict[str, Any]:
        """Everything read back from each selected device, as the window's Export Snapshot…
        writes it: {devices: [...]} with the raw tables, memory and property bytes, parameters
        and identification per device. recover_import_snapshot reads such a file back."""
        recover = service()
        snapshot: dict[str, Any] = json.loads(ctx.run_on_ui(recover.snapshot_text))
        return snapshot

    @tool("write", edits_project=True)
    def recover_import_snapshot(path: HostPath) -> dict[str, Any]:
        """Take the devices of a snapshot file (as recover_snapshot returns it, or the window's
        Export Snapshot… writes it) as read back (Import Snapshot…): each is matched against the
        catalog like a scanned device and replaces an entry of the same address; needs no bus.
        Then recover_search_again and the adds work on them as on devices read from the bus;
        with auto_apply on and a project open the selected ones are added to it (one with several
        matching products is not selected). Returns {imported, ...the
        state as recover_status does}."""
        recover = service()
        source = Path(path)
        try:
            text = source.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise ToolError(f"cannot read {path}: {exc}") from exc

        def _import() -> int:
            return recover.import_snapshot(text, source.name)

        imported = ctx.run_locked(_import, timeout=_SLOW)
        if not imported and recover.apply_error:
            raise ToolError(recover.apply_error)
        if recover.auto_apply:
            ctx.run_locked(recover.poll, timeout=_SLOW)
        return {"imported": imported, **state()}
