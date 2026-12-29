"""Whether the devices found are in the project open now, and run the application it has for them."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from xknxeditor.recover import AppId

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.plugins.recover.service import RecoverEntry


class Comparison(StrEnum):
    """What a device found tells of a device the project has at its address."""

    SAME = "same"
    OTHER_VERSION = "other_version"
    OTHER_APPLICATION = "other_application"
    # The device tells none: it has none, or keeps it to itself (KNX Data Secure).
    NOT_REPORTED = "no_application_reported"
    # The project's device has no application, or the project does not say which.
    NOTHING_TO_COMPARE = "nothing_to_compare"


@dataclass(frozen=True, slots=True)
class ProjectDevice:
    """A device of the project and the application the project has for it (None: it has none, or
    the project does not say which)."""

    node_id: int
    name: str
    app_id: AppId | None


@dataclass(frozen=True, slots=True)
class ProjectMatch:
    """A device of the project at the address of a device found."""

    device: ProjectDevice
    comparison: Comparison


# The devices of the project by their address.
ProjectDevices = dict[str, tuple[ProjectDevice, ...]]
# The matches of the devices found by their address: empty where the project has no device. An
# address missing here: a background task holds the project, so nothing is known about it yet.
ProjectMatches = dict[str, tuple[ProjectMatch, ...]]


def app_id_of(application_id: str) -> AppId | None:
    """The manufacturer, application number and version of an application id, as a device
    tells them (the rest of the id, a hash or the suffix of a converted product, is the
    catalog's)."""
    match = re.match(r"(M-[0-9A-F]{4})_A-([0-9A-F]+)-([0-9A-F]+)", application_id, re.I)
    if match is None:
        return None
    return AppId(
        match.group(1).upper(), int(match.group(2), 16), int(match.group(3), 16)
    )


def devices_by_address(project: ProjectService) -> ProjectDevices:
    """The devices of ``project`` that have an address, also those whose product is not loaded."""
    at: dict[str, list[ProjectDevice]] = {}
    applications = [
        *(
            (device, device.app.id if device.app else None)
            for device in project.devices
        ),
        *((device, device.application_ref) for device in project.unloaded_devices),
    ]
    for device, application in applications:
        if device.individual_address:
            at.setdefault(device.individual_address, []).append(
                ProjectDevice(
                    device.node_id,
                    device.display_name,
                    app_id_of(application) if application else None,
                )
            )
    return {address: tuple(devices) for address, devices in at.items()}


# What a device without an application can answer instead of nothing: only 00h or FFh octets.
_NO_APPLICATION = (AppId("M-0000", 0, 0), AppId("M-FFFF", 0xFFFF, 0xFF))


def compare(reported: AppId | None, expected: AppId | None) -> Comparison:
    """The application a device ``reported`` beside the one the project has for it."""
    if expected is None:
        return Comparison.NOTHING_TO_COMPARE
    if reported is None or reported in _NO_APPLICATION:
        return Comparison.NOT_REPORTED
    if reported == expected:
        return Comparison.SAME
    if (reported.manufacturer_id, reported.application_number) == (
        expected.manufacturer_id,
        expected.application_number,
    ):
        return Comparison.OTHER_VERSION
    return Comparison.OTHER_APPLICATION


def project_matches(
    entries: Iterable[RecoverEntry], devices: ProjectDevices
) -> ProjectMatches:
    """The devices of the project at the address of each device found."""
    return {
        entry.address: tuple(
            ProjectMatch(device, compare(entry.app_id, device.app_id))
            for device in devices.get(entry.address, ())
        )
        for entry in entries
    }
