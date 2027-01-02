"""The "Last Modified" times of the project and of its devices.

The project's is stamped (UTC, as the project stores it) by every change of the project: every
edit, undo and redo, a download, and a change of the project password or of the KNX IP Secure
routing setting. An imported project keeps the time it was imported with until it is changed.

A device's is stamped when its configuration changes: by a change of a parameter value, of a group
object's flags (also when undone or redone), by adding the device, and by a change of what was
downloaded to it (its "loaded" ticks: linking a group address or changing a group object's
priority marks its group communication not loaded), of its serial number or MAC address, of its IP settings (also when undone or redone),
or of its application. Undoing a parameter
change leaves it, and so does a download.

Neither is part of the undo history: undo never sets them back.
"""

from __future__ import annotations

import datetime
from typing import Any, cast

from sqlalchemy import literal_column, select, update
from sqlalchemy.orm import Session

from xknxeditor.proj.core.events import (
    AddDevice,
    ChangeDeviceApplication,
    CompositeEvent,
    EditDeviceInstances,
    Event,
    ResetDeviceParameters,
    SetComObjectFlag,
    SetDeviceAddinData,
    SetDeviceCommissioning,
    SetDeviceIpConfig,
    SetParameter,
    UpdateDeviceApplication,
)
from xknxeditor.proj.models import ComObject, Device, Project, ProjectTimes


def project_timestamp(moment: datetime.datetime | None = None) -> str:
    """``moment`` (now by default) as the project stores times: UTC, up to seven fractional
    digits without trailing zeros, "Z" ("2026-01-24T11:38:26.8111136Z")."""
    moment = (moment or datetime.datetime.now(datetime.UTC)).astimezone(datetime.UTC)
    fraction = f"{moment.microsecond:06d}0".rstrip("0")
    whole = moment.strftime("%Y-%m-%dT%H:%M:%S")
    return f"{whole}.{fraction}Z" if fraction else f"{whole}Z"


def modified_devices(event: Event, session: Session, *, reverting: bool) -> set[int]:
    """The devices whose configuration ``event`` changed when applied (or, with ``reverting``,
    when undone)."""
    # Its group communication was marked not loaded (and loaded again on undo).
    devices = {
        int(device)
        for device, saved in cast(
            "dict[str, Any]", getattr(event, "cleared", None) or {}
        ).items()
        if (saved[0] if isinstance(saved, list | tuple) else saved)
    }
    if isinstance(event, CompositeEvent):
        for inner in event.events:
            devices |= modified_devices(inner, session, reverting=reverting)
        return devices
    if isinstance(event, SetComObjectFlag):
        com_object = session.get(ComObject, event.com_object_id)
        if com_object is not None:
            devices.add(com_object.device_id)
    device = _own_device(event, reverting=reverting)
    if device is not None:
        devices.add(device)
    return devices


def _own_device(event: Event, *, reverting: bool) -> int | None:
    """The device a parameter change, the adding of a device, a change of its application, of
    its IP settings or of its commissioning state modified; None for other events."""
    if isinstance(
        event,
        EditDeviceInstances
        | SetParameter
        | ResetDeviceParameters
        | AddDevice
        | SetDeviceAddinData,
    ):
        return None if reverting else event.device_id
    if isinstance(
        event, ChangeDeviceApplication | UpdateDeviceApplication | SetDeviceIpConfig
    ):
        return event.device_id
    if isinstance(event, SetDeviceCommissioning) and not event.download:
        return event.device_id if event.changed() else None
    return None


def stamp_project(session: Session, now: str | None = None) -> None:
    """Set the project's "Last Modified" to ``now`` (a :func:`project_timestamp`, the current
    time by default)."""
    now = now or project_timestamp()
    # The previous table scan's first row is the lowest SQLite rowid. Keep that
    # choice even if a database contains more than its usual single project row.
    first_project_id = (
        select(Project.id).order_by(literal_column("projects.rowid")).limit(1)
    )
    stamped = session.scalar(
        update(ProjectTimes)
        .where(ProjectTimes.project_id == first_project_id.scalar_subquery())
        .values(last_modified=now)
        .returning(ProjectTimes.project_id)
        .execution_options(synchronize_session="fetch")
    )
    if stamped is not None:
        return
    # The first change of a project created here: it has no time yet.
    project_id = session.scalar(first_project_id)
    if project_id is not None:
        session.get_one(Project, project_id).last_modified = now
        session.flush()


def stamp_modified(session: Session, event: Event, *, reverting: bool = False) -> None:
    """Set "Last Modified" of the project and of the devices ``event`` changed to now."""
    now = project_timestamp()
    stamp_project(session, now)
    devices = modified_devices(event, session, reverting=reverting)
    for device_id in devices:
        device = session.get(Device, device_id)
        if device is not None:
            device.last_modified = now
