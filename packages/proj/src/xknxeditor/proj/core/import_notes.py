"""Import-loss notes: things ETS/xknxproject data carries that our project store cannot fully
represent, detected at import (while the raw ``0.xml`` is still readable), persisted on the
``Project`` row, and echoed back at export so the user can be reminded.

The note is deliberately machine-readable (a ``code`` + ``count`` + short ``detail``) so the GUI can
render a localized message from the code; the core layer stays i18n-free.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import cast

from xknxeditor.namespaces import SUPPORTED_VERSIONS

# The newest project schema the editor reads.
NEWEST_SCHEMA = max(map(int, SUPPORTED_VERSIONS))

# Loss codes (stable identifiers the GUI maps to localized messages).
MULTIPLE_INSTALLATIONS = "multiple_installations"
UNASSIGNED_DEVICES = "unassigned_devices"
COM_OBJECT_TEXT_OVERRIDES = "com_object_text_overrides"
IP_CONFIG = "ip_config"
# Lines with several segments, in an export to a format without segments. The import keeps them, so
# only the export tells this (see ``knxproj_export``). Older versions stored it on import.
MULTI_SEGMENT = "multi_segment"
DROPPED_DUPLICATE_LINES = "dropped_duplicate_lines"
# The project itself has a newer schema than the editor knows; ``detail`` is that schema ("24").
NEWER_PROJECT_SCHEMA = "newer_project_schema"
# Product data of the archive has a newer schema, so none of it was read; ``count`` is how many
# files have it, ``detail`` the schema.
NEWER_PRODUCT_SCHEMA = "newer_product_schema"
# Further installations in files of their own next to ``0.xml``; ``detail`` lists the files.
SKIPPED_INSTALLATIONS = "skipped_installations"
# Devices that could not be read, or whose line was dropped (see DROPPED_DUPLICATE_LINES);
# ``detail`` lists all of them.
SKIPPED_DEVICES = "skipped_devices"
# Devices imported without some of their data, as it could not be read; ``detail`` lists them.
INCOMPLETE_DEVICES = "incomplete_devices"
# Devices without parameters and group objects, as the product data of the archive for them could not
# be read; ``detail`` lists each product with its devices.
UNREADABLE_PRODUCTS = "unreadable_products"
# Functions without the group addresses the archive does not contain; ``detail`` lists each function
# with its building part and the missing references.
MISSING_FUNCTION_ADDRESSES = "missing_function_addresses"
# Building parts of a type that does not exist, imported as general ones; ``detail`` lists them with
# that type.
UNKNOWN_SPACE_TYPES = "unknown_space_types"
# Group objects without the links to group addresses that are not in the project; ``detail`` names the
# first ones with their device and the missing references, ``more`` is how many follow.
MISSING_LINK_ADDRESSES = "missing_link_addresses"
# Product files that are damaged in the archive. They are kept as they are, and an export fails
# because of them; ``detail`` names the first ones, ``more`` is how many follow.
DAMAGED_PRODUCT_FILES = "damaged_product_files"
# Device certificates (FDSK) that are kept but cannot be used, as their serial number or key is not
# valid; ``detail`` lists the serial numbers, never a key.
UNUSABLE_CERTIFICATES = "unusable_certificates"
# The project has another number of something than the archive, for a reason no other note gives;
# ``count`` is the difference, ``detail`` the kind and both numbers (see
# :class:`~xknxeditor.proj.core.import_counts.CountDifference`).
DIFFERENT_COUNTS = "different_counts"

# The losses that leave out parts of the project a user works with, not only details.
MISSING_DATA = frozenset(
    {
        NEWER_PROJECT_SCHEMA,
        NEWER_PRODUCT_SCHEMA,
        SKIPPED_INSTALLATIONS,
        SKIPPED_DEVICES,
        INCOMPLETE_DEVICES,
        UNREADABLE_PRODUCTS,
        MISSING_FUNCTION_ADDRESSES,
        MISSING_LINK_ADDRESSES,
        DAMAGED_PRODUCT_FILES,
        DIFFERENT_COUNTS,
    }
)


@dataclass(frozen=True, slots=True)
class ImportLoss:
    """One class of data lost or merged on import. ``count`` is how many items were affected;
    ``detail`` is a short specifics string (e.g. a name or address list), possibly empty;
    ``more`` is how many affected items a shortened ``detail`` leaves out."""

    code: str
    count: int
    detail: str = ""
    more: int = 0


def dumps(losses: list[ImportLoss]) -> str:
    """Serialize a note list to the JSON string stored in ``Project.import_notes``."""
    return json.dumps(
        [
            {"code": n.code, "count": n.count, "detail": n.detail}
            | ({"more": n.more} if n.more else {})
            for n in losses
        ]
    )


def loads(raw: str | None) -> list[ImportLoss]:
    """Parse the JSON string from ``Project.import_notes`` back into notes. Empty/invalid -> [].
    Leaves out MULTI_SEGMENT, which older versions stored though nothing was lost."""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    out: list[ImportLoss] = []
    for item in cast(list[object], data):
        if not isinstance(item, dict):
            continue
        entry = cast(dict[str, object], item)
        if "code" not in entry or entry["code"] == MULTI_SEGMENT:
            continue
        count = entry.get("count", 0)
        more = entry.get("more", 0)
        out.append(
            ImportLoss(
                code=str(entry.get("code", "")),
                count=count if isinstance(count, int) else 0,
                detail=str(entry.get("detail", "")),
                more=more if isinstance(more, int) else 0,
            )
        )
    return out
