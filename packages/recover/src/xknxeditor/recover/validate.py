"""Cross-device sanity checks over recovered group communication.

Correlates the decoded links of every recovered device and reports group
addresses whose wiring looks incomplete or contradictory - no sending object, or
more than one - so the user can spot a partial scan or a genuine configuration
problem. No bus access; operates purely on already-recovered data.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .recover import RecoveredDevice


@dataclass(frozen=True, slots=True)
class LinkWarning:
    """One cross-device group-communication anomaly."""

    group_address: int
    kind: str  # "no_sender" | "multiple_senders"
    senders: int
    receivers: int


def validate_group_communication(
    devices: Sequence[RecoveredDevice],
) -> list[LinkWarning]:
    """Return anomalies in the recovered group links across ``devices``.

    Reports a group address with links but no possible source as ``no_sender`` and one
    with more than one sender as ``multiple_senders``. ``sending`` alone does not make
    a sender: it only marks the first group address of a group object. An object that
    answers reads counts as a possible source, as does one with unknown flags, because
    nothing rules it out. Both findings can be legitimate (a status-only address, or a
    scan that did not cover the sending device), so they are warnings, not errors.
    """
    senders: dict[int, int] = defaultdict(int)
    receivers: dict[int, int] = defaultdict(int)
    sources: set[int] = set()
    for device in devices:
        for link in device.links:
            if not link.sending:
                receivers[link.group_address] += 1
                continue
            group_object = device.group_objects.get(link.group_object_number)
            if group_object is None:
                receivers[link.group_address] += 1
                sources.add(link.group_address)
                continue
            if group_object.communication and group_object.transmit:
                senders[link.group_address] += 1
                sources.add(link.group_address)
            else:
                receivers[link.group_address] += 1
                if group_object.communication and group_object.read:
                    sources.add(link.group_address)

    warnings: list[LinkWarning] = []
    for group_address in sorted(set(senders) | set(receivers)):
        sending = senders.get(group_address, 0)
        receiving = receivers.get(group_address, 0)
        if group_address not in sources:
            kind = "no_sender"
        elif sending > 1:
            kind = "multiple_senders"
        else:
            continue
        warnings.append(
            LinkWarning(
                group_address=group_address,
                kind=kind,
                senders=sending,
                receivers=receiving,
            )
        )
    return warnings
