# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Group/bus monitor tools: read latest values and the telegram log, send GroupValue read/write."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError
from xknx.exceptions import CouldNotParseAddress
from xknx.telegram import GroupAddress, IndividualAddress

from editor_mcp.compound_values import decode_value, encode_value
from editor_mcp.context import (
    McpContext,
    ProjectBusyError,
    make_tool,
    no_connection,
)
from editor_mcp.simple_values import encode_simple_value
from xknxeditor.app.dpt_fields import compound_type
from xknxeditor.app.dpt_formats import DptFormat, cached_master_formats
from xknxeditor.app.i18n import in_english
from xknxeditor.app.plugins.connection.write_guard import protected_reason
from xknxeditor.app.plugins.monitor.address_filter import (
    AddressFilter,
    AddressFilters,
    AddressKind,
)
from xknxeditor.app.plugins.monitor.formatting import (
    explained_value,
    raw_value_text,
    with_unit,
)
from xknxeditor.app.plugins.monitor.raw_reason import RawReason, no_type_reason
from xknxeditor.app.plugins.monitor.records import ticks_to_datetime
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.regional import regional_format
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.monitor.service import LiveValue
    from xknxeditor.app.plugins.project.service_mixins.linked_objects import ValueType


@dataclass(frozen=True, slots=True)
class _ProjectTypes:
    """What the project says about the types of its group addresses, by their 16 bits."""

    # The type the values are shown in, of those that have one.
    shown: dict[int, ValueType] = field(default_factory=dict[int, "ValueType"])
    addresses: frozenset[int] = frozenset()
    # Those whose linked group objects have different types.
    differing: frozenset[int] = frozenset()
    is_open: bool = False
    # How the project writes its group addresses.
    style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL

    def no_type_reason(self, raw: int | None) -> RawReason | None:
        return no_type_reason(
            project_open=self.is_open,
            in_project=raw in self.addresses,
            objects_differ=raw in self.differing,
        )


_NOT_SENT = "not sent: the connection refused it, see the log"


def _raw(address: str) -> int | None:
    """The 16 bits of a group address in any spelling, None for anything else."""
    try:
        return GroupAddress(address).raw
    except CouldNotParseAddress:
        return None


def _address(text: str, kind: AddressKind) -> int:
    """The 16 bits of a group address (in any spelling) or of an individual address."""
    if kind is AddressKind.GROUP_ADDRESS:
        raw = _raw(text)
        if raw is None:
            raise ToolError(f"{text!r} is not a group address, e.g. 1/2/3")
        return raw
    try:
        return IndividualAddress(text).raw
    except CouldNotParseAddress:
        raise ToolError(f"{text!r} is not an individual address, e.g. 1.1.5") from None


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    monitor = ctx.monitor

    def _refuse_broadcast(address: str) -> None:
        """Refuse 0/0/0 in any spelling; what is no address at all is left to the sending."""
        if _raw(address) == 0:
            raise ToolError(
                "not sent: 0/0/0 is the broadcast address, not a group address"
            )

    def _refuse_protected(address: str) -> None:
        if reason := protected_reason(address):
            raise ToolError(f"not sent: {reason} (Settings > Connection)")
        # the connection reaches only a USB interface's own device (local device access)
        if reason := ctx.api.connection.local_device_refusal(reaches="group"):
            raise ToolError(f"not sent: {reason}")

    def _require_connection() -> None:
        # Also through Home Assistant's connection while the editor has none.
        if not monitor.can_send():
            raise no_connection(ctx.api.connection, "no KNX connection")

    def _project_types() -> _ProjectTypes:
        """The datapoint types the values are shown in and the style of the group addresses;
        those of no project while an import or open is running, as the monitor can be read then too."""

        def read() -> _ProjectTypes:
            project = ctx.api.project
            types = project.value_types()
            differing = project.addresses_with_differing_objects()
            addresses = project.group_addresses
            return _ProjectTypes(
                shown={g.raw: types[g.id] for g in addresses if g.id in types},
                addresses=frozenset(g.raw for g in addresses),
                differing=frozenset(g.raw for g in addresses if g.id in differing),
                is_open=project.is_open,
                style=project.group_address_style,
            )

        try:
            return ctx.run_locked(read)
        except ProjectBusyError:
            return _ProjectTypes()

    def _origin(shown: ValueType | None) -> dict[str, str | None]:
        """The type a value is decoded with, and where it comes from."""
        if shown is None:
            return {"dpt": None, "dpt_source": None}
        source = "group_objects" if shown.from_objects else "group_address"
        return {"dpt": shown.token, "dpt_source": source}

    def _formats() -> dict[str, DptFormat]:
        return ctx.run_on_ui(lambda: cached_master_formats(ctx.api.connection.master))

    def _shown(
        payload: Any,
        dpt: str | None,
        formats: dict[str, DptFormat],
    ) -> tuple[dict[str, str | None], RawReason | None]:
        """The value as the Group Monitor shows it in English, and why it is only its octets."""
        if payload is None:
            return {"text": None, "unit": None}, None
        decimal = regional_format().decimal
        with in_english():
            value = explained_value(payload, dpt, formats, decimal)
        return {
            "text": with_unit(value.text, value.unit) or raw_value_text(payload),
            "unit": value.unit or None,
        }, value.reason

    def _reasoned(
        payload: Any,
        dpt: str | None,
        formats: dict[str, DptFormat],
        raw: int | None,
        types: _ProjectTypes,
    ) -> dict[str, str | None]:
        """The value seen on the address ``raw``, with the reason in the word it is given by."""
        shown, reason = _shown(payload, dpt, formats)
        if reason is RawReason.NO_TYPE:
            reason = (
                types.no_type_reason(raw) if dpt is None else RawReason.NOT_SUPPORTED
            )
        return {**shown, "raw_reason": reason.value if reason else None}

    def _seen(address: str, value: LiveValue, dpt: str | None) -> dict[str, Any]:
        origin = {"dpt": dpt, "dpt_source": "argument"}
        raw, types = _raw(address), _ProjectTypes()
        if dpt is None:
            types = _project_types()
            origin = _origin(types.shown.get(raw) if raw is not None else None)
            dpt = origin["dpt"]
        formats = _formats()
        return {
            "address": address,
            "service": value.service,
            "timestamp": value.timestamp.isoformat(),
            "payload": str(value.payload),
            "fields": decode_value(compound_type(dpt, formats), value.payload),
            **_reasoned(value.payload, dpt, formats, raw, types),
            **origin,
        }

    @tool("read")
    def monitor_latest(address: str, dpt: str | None = None) -> dict[str, Any]:
        """Read the cached value last seen on a group-address string such as "1/2/3"; no bus request
        is sent. Returns {address, service, timestamp, payload, fields, text, unit, raw_reason, dpt,
        dpt_source}; service is "Write" or
        "Response", timestamp is ISO-formatted, and payload is a raw payload string. fields is the
        value of a compound type (a time, a colour, ...) as an object of its fields, which
        monitor_send_write takes as its value; a field that is not valid is null. It is decoded
        with dpt, or when omitted with the address's project DPT, else with the one type all
        linked group objects have, and null for other types.
        text is the value as the Group Monitor shows it, e.g. "21.00 °C", "Increase 25%" or
        "Monday, 13:30:05", with its unit: in the regional formats of the editor, but always in
        English, whatever the language of the window. It is the raw octets in hex when it cannot
        be decoded; raw_reason tells why then, and is null for a decoded value and when nothing is
        known because no project is open: "address_not_in_project", "no_data_type" (neither the
        address nor all its linked group objects have one), "group_objects_differ" (the address
        has none, and its linked group objects have different ones), "wrong_length" (for the type;
        often a real fault), "invalid_value" (the right length, but no value of the type) or
        "data_type_not_supported". unit is that unit alone, null for none and for a type of several fields.
        dpt is the type it was decoded with and dpt_source where that comes from: "argument",
        "group_address", "group_objects" (the address has none in the project; monitor_send_write
        does not take this one) or null, with dpt null, when there is none. Raises if
        no value was seen; a cached value may be stale."""
        value = monitor.latest(address)
        if value is None:
            raise ToolError(f"no value seen for {address!r}")
        return _seen(address, value, dpt)

    @tool("read")
    def monitor_telegrams(
        limit: int = 100,
        group_addresses: list[str] | None = None,
        senders: list[str] | None = None,
        exclude_group_addresses: list[str] | None = None,
        exclude_senders: list[str] | None = None,
    ) -> dict[str, Any]:
        """Read the Group Monitor's recorded group telegrams, oldest first. group_addresses (e.g.
        ["1/2/3"]) and senders (individual addresses of the sending devices, e.g. ["1.1.5"]) select
        the telegrams of these addresses only; with both, a telegram has to match one of each.
        exclude_group_addresses and exclude_senders leave telegrams out in any case. Addresses are
        compared exactly, in any of the three styles, and need not be in the project; one that
        cannot be read raises an error, and an empty list is no filter. The filters set in the monitor's window do not count here.
        limit selects the most recent entries of what is left (<=0 means all). Returns {items, count, missing}; each item has {timestamp, source,
        destination, service, payload, fields, text, unit, raw_reason, dpt, dpt_source}. destination
        is the group address as the project writes it (project_info's group_address_style: "2/3/7",
        "2/775" or "4871"), which the project tools take; it has three levels when no project is
        open or one is just being opened or imported. timestamp is ISO-formatted; service is "Read",
        "Write" or "Response"; payload is a raw payload string or null for reads. fields is the
        value as an object when the destination has a compound DPT in the project (see
        monitor_latest), else null. text and unit are the value in English (see
        monitor_latest), null for reads. raw_reason tells why text is only the raw octets (see
        monitor_latest), null for reads too. dpt and dpt_source are the type of the destination in
        the project and where it comes from (see monitor_latest). count is the returned count. missing tells how many of its oldest
        entries the monitor no longer has because of its limit, whatever was asked for: {count,
        complete_from} (see monitor_missing_entries). With a count above 0, a telegram that is not
        among the items can still have been on the bus before complete_from. Telegrams secured with
        KNX Data Secure are decrypted with the open project's keys, else the loaded keyring's, also
        without a connection; one whose key is missing or wrong is not among the items."""
        filters = AddressFilters(
            tuple(
                AddressFilter(kind, _address(text, kind), hide)
                for texts, kind, hide in (
                    (group_addresses, AddressKind.GROUP_ADDRESS, False),
                    (senders, AddressKind.DEVICE, False),
                    (exclude_group_addresses, AddressKind.GROUP_ADDRESS, True),
                    (exclude_senders, AddressKind.DEVICE, True),
                )
                for text in texts or ()
            )
        )
        # A project or a keyring may have been opened just now.
        ctx.run_on_ui(monitor.refresh_group_keys)
        records = monitor.telegrams(limit=limit, addresses=filters)
        types = _project_types() if records else _ProjectTypes()
        dpts = {raw: shown.token for raw, shown in types.shown.items()}
        formats = _formats() if records else {}
        compounds = {
            dpt: compound_type(dpt, formats)
            for dpt in {dpts.get(r.destination_raw) for r in records}
        }
        items = [
            {
                "timestamp": r.timestamp.isoformat(),
                "source": r.source,
                "destination": format_ga(r.destination_raw, types.style),
                "service": r.service,
                "payload": None if r.payload is None else str(r.payload),
                "fields": decode_value(
                    compounds[dpts.get(r.destination_raw)], r.payload
                ),
                **_reasoned(
                    r.payload,
                    dpts.get(r.destination_raw),
                    formats,
                    r.destination_raw,
                    types,
                ),
                **_origin(types.shown.get(r.destination_raw)),
            }
            for r in records
        ]
        return {
            "items": items,
            "count": len(items),
            "missing": _missing(MonitorKind.GROUP),
        }

    def _missing(kind: MonitorKind) -> dict[str, Any]:
        count, start = monitor.missing(kind)
        return {
            "count": count,
            "complete_from": None
            if start is None
            else ticks_to_datetime(start).astimezone().replace(tzinfo=None).isoformat(),
        }

    @tool("read")
    def monitor_missing_entries() -> dict[str, dict[str, Any]]:
        """How many of its oldest entries each monitor no longer has because of its limit (see
        monitor_max_records), dropped while recording or left out of a loaded recording, as the
        window tells it: {group, bus, activity}, each {count, complete_from}. complete_from is the
        ISO-formatted local time from which on no entry is missing, null while count is 0. A higher
        limit brings nothing back; the count starts again at 0 when the monitor is cleared or a
        recording that fits is loaded."""
        return {kind.value: _missing(kind) for kind in MonitorKind}

    @tool("read", open_world=True)
    def monitor_read_value(
        address: str, timeout: float = 3.0, dpt: str | None = None
    ) -> dict[str, Any]:
        """Send a GroupValueRead to a group-address string (e.g. "1/2/3") and wait up to timeout
        seconds for a fresh value. Requires an open connection; raises on timeout. Any Write or
        Response seen on that address since the request can satisfy the wait, including unrelated
        traffic. Returns {address, service, timestamp, payload, fields, text, unit, raw_reason, dpt,
        dpt_source}; timestamp is
        ISO-formatted, payload is a raw payload string, fields is the value of a compound type
        as an object, and text and unit are the value as the Group Monitor shows it in English,
        decoded with dpt, the address's project DPT or that of its group objects, as dpt and
        dpt_source tell; raw_reason tells why text is only the raw octets (see monitor_latest). This
        sends a bus read without editing the project. A protected group address (Settings > Connection) and the
        broadcast address 0/0/0 are refused at once, in any spelling. On a group
        address secured where the connection is, a device commissioned securely that sends on it
        sends the read; refused when none can."""
        _require_connection()
        _refuse_broadcast(address)
        _refuse_protected(address)
        _refuse_without_secure_sender(address, write=False)
        sent_at = datetime.now()
        if not monitor.send_read(address):
            raise ToolError(_NOT_SENT)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = monitor.latest(address)
            if value is not None and value.timestamp >= sent_at:
                return _seen(address, value, dpt)
            time.sleep(0.1)
        raise ToolError(
            f"no response on {address!r} within {timeout}s (device may not answer reads)"
        )

    def _refuse_without_secure_sender(address: str, *, write: bool) -> None:
        if reason := ctx.run_locked(
            lambda: monitor.secure_sender_refusal(address, write=write)
        ):
            raise ToolError(reason)

    def _kind(name: str) -> Any:
        try:
            return MonitorKind(name)
        except ValueError:
            raise ToolError(
                f"unknown monitor {name!r}; one of group, bus, activity"
            ) from None

    @tool("read")
    def monitor_max_records() -> dict[str, int]:
        """The most telegrams each monitor keeps (the Max field in its toolbar): {group, bus,
        activity}; the oldest tenth is dropped when one is exceeded. 0 means unlimited."""
        return {kind.value: monitor.max_records(kind) for kind in MonitorKind}

    @tool("write")
    def monitor_set_max_records(name: str, value: int) -> dict[str, int]:
        """Set the most telegrams the monitor ``name`` (group, bus or activity) keeps;
        0 means unlimited, otherwise at least 10. It is trimmed down to it at once. Not
        part of the project's undo history. Returns the caps of all monitors (see
        monitor_max_records)."""
        monitor.set_max_records(_kind(name), value)
        return {kind.value: monitor.max_records(kind) for kind in MonitorKind}

    @tool("destructive")
    def monitor_clear() -> dict[str, str]:
        """Clear cached latest values and the Group Monitor log; active recording continues.
        Returns {status: "cleared"}. Cleared data cannot be restored with project_undo."""
        monitor.clear()
        return {"status": "cleared"}

    @tool("destructive", open_world=True)
    def monitor_send_write(
        address: str, value: str | dict[str, Any], dpt: str | None = None
    ) -> dict[str, Any]:
        """Queue a GroupValueWrite to a group-address string such as "1/2/3". Requires an open
        connection. value is encoded using dpt, or the address's project DPT when omitted. Exactly
        this value is sent or none: missing or unsupported DPTs and values the type cannot send
        raise an error that says why and what the type takes.
        value is a text for a simple type:
        - 1.x: "on"/"off", "true"/"false", "yes"/"no", "1"/"0", or the name of the state in English
          ("up", "down", "open", ...).
        - 20.x: the number or the English name of the value, e.g. "1" or "comfort" for 20.102.
          "on" and "off" are for 1.x only.
        - Numbers: digits with a point or a comma as the decimal separator, whatever the language
          of the editor is, also with an exponent ("1e3"). Refused are a separator between the
          thousands, a fraction for a type of whole numbers, a value between two steps (7.003 has
          steps of 10 ms) or out of range, infinite and nan.
        - Texts (4.x, 16.x, 234.x): sent as they are, with spaces at the ends. One that is too long
          or has characters the type does not have is refused.
        A compound type (3.007, 10.001, 11.001, 19.001, 232.600, ...) takes an object of its fields
        by name, e.g. {"red": 255, "green": 0, "blue": 0}. A field that is left out or null is sent
        as not valid; it is refused where the type has no such state. The error of a refused value
        lists all fields of the type with their ranges and texts, and monitor_latest and
        monitor_read_value return a value as such an object (fields).
        Returns {status: "queued", address, payload, fields, text, unit}; payload, fields, text and
        unit are the value that is sent, as monitor_latest returns it. A type with coarse steps
        sends the nearest one it has (5.001 has 255 steps for 100 %, 9.x about three digits), which
        text then shows. This does not confirm delivery or device action.
        This can actuate hardware and is not reversible with project_undo; it does not edit the
        project. Inspect fresh bus feedback to verify the effect. A protected group address
        (Settings > Connection) and the broadcast address 0/0/0 are refused, in any spelling. On
        a group address secured where the connection is,
        a device commissioned securely that sends on it sends the write; refused when none
        can."""
        _require_connection()
        _refuse_broadcast(address)
        resolved = dpt
        if resolved is None:
            raw = _raw(address)
            resolved = ctx.run_locked(
                lambda: next(
                    (
                        g.datapoint_type
                        for g in ctx.api.project.group_addresses
                        if raw is not None and g.raw == raw
                    ),
                    None,
                )
            )
        _refuse_protected(address)
        _refuse_without_secure_sender(address, write=True)
        blocked = "not sent: Block Bus Writes is on (Settings > Connection)"
        if ctx.api.connection.writes_refused("group write"):
            raise ToolError(blocked)
        formats = _formats()
        compound = compound_type(resolved, formats)
        payload = (
            encode_simple_value(resolved, value)
            if compound is None
            else encode_value(compound, resolved, value)
        )
        if not monitor.send_payload(address, payload):
            # What refuses it was checked above, and has changed since.
            if ctx.api.connection.block_bus_writes:
                raise ToolError(blocked)
            raise ToolError(_NOT_SENT)
        # Fire-and-forget: the value was encoded and queued onto the bus loop; actual delivery is not
        # awaited here. Read it back with monitor_latest to confirm the effect.
        return {
            "status": "queued",
            "address": address,
            "payload": str(payload),
            "fields": decode_value(compound, payload),
            **_shown(payload, resolved, formats)[0],
        }

    @tool("read", open_world=True)
    def monitor_send_read(address: str) -> dict[str, str]:
        """Queue a GroupValueRead to a group-address string such as "1/2/3". Requires an open
        connection. Returns {status: "queued", address} without waiting for a reply; monitor_read_value
        waits for a fresh value. When polling monitor_latest, check timestamp to avoid stale data.
        This sends a bus read without editing the project. A protected group address (Settings >
        Connection) and the broadcast address 0/0/0 are refused, in any spelling. On a group
        address secured where the connection is, a device
        commissioned securely that sends on it sends the read; refused when none can."""
        _require_connection()
        _refuse_broadcast(address)
        _refuse_protected(address)
        _refuse_without_secure_sender(address, write=False)
        if not monitor.send_read(address):
            raise ToolError(_NOT_SENT)
        return {"status": "queued", "address": address}
