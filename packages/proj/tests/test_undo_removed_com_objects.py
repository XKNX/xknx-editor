"""Undo and redo of a step that removes group objects bring them back with everything set on them."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Boolean, select

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core import events as ev
from xknxeditor.proj.core.event_store import EventModel
from xknxeditor.proj.models import ComObject

_OLD = "M-0001_A-0010-01-AAAA"
_NEW = "M-0001_A-0010-02-BBBB"
_KEYS = {"id", "device_id", "ref_id"}
# What a step stored by an older version of the editor does not hold.
_LATER = {
    "priority",
    "datapoint_type_override",
    "acknowledges",
    *(f"{flag}_override" for flag in ev.COM_OBJECT_FLAGS),
}


def _update(svc: ProjectService, pid: str, device: int) -> None:
    kept_and_dropped = svc.update_device_application(
        pid,
        device,
        product_ref_id="M-0001_H-y-2_P-2",
        hardware2program_ref_id="M-0001_H-y-2_HP-2",
        old_app_id=_OLD,
        new_app_id=_NEW,
        valid_ref_ids=[f"{_NEW}_O-1_R-1"],
    )
    assert kept_and_dropped == (1, 1)


def _sync(svc: ProjectService, pid: str, device: int) -> None:
    svc._state(pid).store.append(
        ev.SyncDeviceComObjects(device, [[f"{_OLD}_O-1_R-1", None]], _OLD)
    )


def _change(svc: ProjectService, pid: str, device: int) -> None:
    """The step "Update Application Program Version" of the GUI makes."""
    svc.change_device_application(
        pid,
        device,
        hardware2program_ref_id="M-0001_H-x-1_HP-2",
        new_app_id=_NEW,
        com_objects=[(f"{_NEW}_O-1_R-1", None)],
    )


_STEPS = pytest.mark.parametrize(
    ("step", "stored"),
    [(_update, "deleted_com_objects"), (_sync, "removed")],
    ids=["update_application", "sync_com_objects"],
)


def _project(tmp_path: Path) -> tuple[ProjectService, str, int]:
    """A device with two group objects, the second linked and with every column set."""
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0001")
    device = svc.add_device(
        pid,
        svc.topology(pid, 0).areas[0].lines[0].segments[0].id,
        "M-0001_H-x-1_P-1",
        address=1,
        hardware2program_ref_id="M-0001_H-x-1_HP-1",
        application_program_ref_id=_OLD,
        com_objects=[(f"{_OLD}_O-1_R-1", None), (f"{_OLD}_O-5_R-5", "CH-1")],
    )
    assert device is not None
    session = svc._state(pid).session
    com_object = session.scalars(
        select(ComObject).where(ComObject.ref_id == f"{_OLD}_O-5_R-5")
    ).one()
    # Every column, also one added later, so that none is forgotten in a snapshot.
    for column in ComObject.__table__.columns:
        if column.name not in _KEYS:
            # An effective flag and its override differ, so that one cannot stand in for the other.
            value = (
                not column.name.endswith("_override")
                if isinstance(column.type, Boolean)
                else f"value of {column.name}"
            )
            setattr(com_object, column.name, value)
    session.commit()
    for raw, sending in ((1, False), (2, True)):
        address = svc.create_group_address(pid, 0, raw, f"GA {raw}")
        svc.link_com_object(pid, com_object.id, address, sending=sending)
    return svc, pid, device


def _objects(svc: ProjectService, pid: str) -> dict[str, dict[str, Any]]:
    session = svc._state(pid).session
    session.expire_all()
    return {
        co.ref_id: {
            **{c.name: getattr(co, c.name) for c in ComObject.__table__.columns},
            "links": sorted(
                (link.id, link.group_address_id, link.is_sending) for link in co.links
            ),
        }
        for co in session.scalars(select(ComObject))
    }


@pytest.mark.parametrize("step", [_update, _change, _sync])
def test_undo_and_redo_keep_everything_of_a_removed_object(
    tmp_path: Path, step: Callable[[ProjectService, str, int], None]
) -> None:
    svc, pid, device = _project(tmp_path)
    before = _objects(svc, pid)
    step(svc, pid, device)
    after = _objects(svc, pid)
    assert (len(before), len(after)) == (2, 1)
    for _ in range(2):
        assert svc.undo(pid)
        assert _objects(svc, pid) == before
        assert svc.redo(pid)
        assert _objects(svc, pid) == after
    svc.close(pid)


@_STEPS
def test_undo_of_a_step_stored_without_the_later_fields(
    tmp_path: Path, step: Callable[[ProjectService, str, int], None], stored: str
) -> None:
    svc, pid, device = _project(tmp_path)
    before = _objects(svc, pid)
    step(svc, pid, device)
    session = svc._state(pid).session
    model = session.scalars(select(EventModel).order_by(EventModel.id.desc())).first()
    assert model is not None
    model.data = {
        **model.data,
        stored: [
            {key: value for key, value in row.items() if key not in _LATER}
            for row in model.data[stored]
        ],
    }
    session.commit()
    assert svc.undo(pid)
    # What the step does not hold is lost, everything else is back.
    removed = f"{_OLD}_O-5_R-5"
    assert _objects(svc, pid) == {
        **before,
        removed: {**before[removed], **dict.fromkeys(_LATER)},
    }
    svc.close(pid)
