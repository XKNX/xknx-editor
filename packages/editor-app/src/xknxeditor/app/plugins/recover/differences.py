"""The places where a device differs from the values recovered for it
(``RecoveredParameters.differences``), in words of the window."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.recover import DifferingByte, RecoveredParameters

# The places named in the details, and the parameters named at each; the others are counted.
_SHOWN = 3
_NAMED = 2


def _place_text(found: DifferingByte) -> str:
    from xknxeditor.app.plugins.recover.messages import S

    if found.segment_id is not None:
        name = found.segment_id.rpartition("_")[2]
        if found.address is None:
            return S.PLACE_MEMORY % {"offset": found.offset, "name": name}
        return S.PLACE_MEMORY_ADDRESS % {
            "offset": found.offset,
            "name": name,
            "address": f"0x{found.address:04X}",
        }
    if found.object_index is not None:
        return S.PLACE_PROPERTY % {
            "offset": found.offset,
            "property": found.property_id,
            "object": found.object_index,
        }
    return S.PLACE_PROPERTY_OF_TYPE % {
        "offset": found.offset,
        "property": found.property_id,
        "type": found.object_type,
        "number": found.occurrence + 1,
    }


def _difference_text(found: DifferingByte) -> str:
    from xknxeditor.app.plugins.recover.messages import S

    # Only a byte that counts because the values were compared is said to differ.
    if found.beyond is not None:
        text = S.PLACE_BEYOND
    else:
        text = S.PLACE_NO_SETTINGS if found.implausible else S.PLACE_VALUES
    parts = [
        text
        % {
            "place": _place_text(found),
            "device": f"0x{found.device:02X}",
            "planned": f"0x{found.planned:02X}",
            "setting": " ".join((found.beyond or "").split()),
        }
    ]
    if found.parameters:
        # A name in the product data can have line breaks in it.
        names = [f'"{" ".join(name.split())}"' for name in found.parameters[:_NAMED]]
        if len(found.parameters) > _NAMED or found.more_parameters:
            names.append("…")
        stored = S.PLACE_SETTING if found.setting else S.PLACE_FIXED
        parts.append(stored % {"names": ", ".join(names)})
    return ", ".join(parts)


def differences_text(parameters: RecoveredParameters) -> str:
    """The first places the device differs at, with the number of the others and of those whose
    place is not known; empty when no byte differs."""
    from xknxeditor.app.plugins.recover.messages import S

    differences = parameters.differences
    # One place more takes no more room than its number.
    shown = len(differences) if len(differences) <= _SHOWN + 1 else _SHOWN
    parts = [_difference_text(found) for found in differences[:shown]]
    if more := len(differences) - shown:
        parts.append(S.PLACES_MORE(more) % {"count": more})
    if unknown := parameters.unlocated_bytes:
        parts.append(S.PLACES_UNKNOWN(unknown) % {"count": unknown})
    return "; ".join(parts)
