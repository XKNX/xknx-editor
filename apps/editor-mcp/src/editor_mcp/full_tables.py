"""Which devices have too little room in their KNX Secure tables after an edit."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service_mixins.security import OutgrownTables


def outgrown_tables(outgrown: Iterable[OutgrownTables]) -> dict[str, list[Any]]:
    """The part of a result naming the devices whose security tables an edit made too small (see
    ``ProjectService.noticing_outgrown``); empty without one."""
    devices = [
        {
            "node_id": tables.device.node_id,
            "name": tables.device.name or "",
            "individual_address": tables.device.individual_address or "",
            "group_keys_needed": tables.group_keys,
            "group_key_places": tables.group_key_places or None,
            "senders_needed": tables.senders,
            "sender_places": tables.sender_places or None,
        }
        for tables in outgrown
    ]
    return {"security_tables_too_small": devices} if devices else {}
