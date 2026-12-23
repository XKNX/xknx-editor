"""The undo of a step that removes group objects and parameters brings them back with everything set
on them, also after a redo."""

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
from xknxeditor.proj.models import ComObject, Parameter

_OLD = "M-0001_A-0010-01-AAAA"
_NEW = "M-0001_A-0010-02-BBBB"
_KEYS = {"id", "device_id", "ref_id"}
_REMOVED_OBJECT = f"{_OLD}_O-5_R-5"
_REMOVED_PARAMETER = f"{_OLD}_P-9_R-9"
# What a step stored by the first version of the editor does not hold, with what undo sets.
_LATER_PARAMETER = dict.fromkeys(("customized_text", "grant_use_by_customer"))
_LATER_OBJECT = {
    "instance_ref_id": "",
    **dict.fromkeys(
        (
            "text_override",
            "function_text_override",
            "description_override",
            "priority",
            "datapoint_type_override",
            "acknowledges",
            *(f"{flag}_override" for flag in ev.COM_OBJECT_FLAGS),
        )
    ),
}


def _update(svc: ProjectService, pid: str, device: int) -> None:
    kept_and_dropped = svc.update_device_application(
        pid,
        device,
        product_ref_id="M-0001_H-y-2_P-2",
        hardware2program_ref_id="M-0001_H-y-2_HP-2",
        old_app_id=_OLD,
        new_app_id=_NEW,
        valid_ref_ids=[f"{_NEW}_O-1_R-1", f"{_NEW}_P-1_R-1"],
    )
    assert kept_and_dropped == (2, 2)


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
        parameters=[(f"{_NEW}_P-1_R-1", "1")],
    )


def _set_every_column(row: ComObject | Parameter) -> None:
    """Every column, also one added later, so that none is forgotten in a snapshot."""
    for column in row.__table__.columns:
        if column.name not in _KEYS:
            # An effective flag and its override differ, so that one cannot stand in for the other.
            value = (
                not column.name.endswith("_override")
                if isinstance(column.type, Boolean)
                else f"value of {column.name}"
            )
            setattr(row, column.name, value)


def _project(tmp_path: Path) -> tuple[ProjectService, str, int]:
    """A device with two parameters and two linked group objects. Every column of the first ones is
    set, which the step removes. The kept ones have the higher ids, so that a removed row does not
    get its own id again by chance."""
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0001")
    device = svc.add_device(
        pid,
        svc.topology(pid, 0).areas[0].lines[0].segments[0].id,
        "M-0001_H-x-1_P-1",
        address=1,
        hardware2program_ref_id="M-0001_H-x-1_HP-1",
        application_program_ref_id=_OLD,
        parameters=[(_REMOVED_PARAMETER, "9"), (f"{_OLD}_P-1_R-1", "1")],
        com_objects=[(_REMOVED_OBJECT, "CH-1"), (f"{_OLD}_O-1_R-1", None)],
    )
    assert device is not None
    session = svc._state(pid).session
    com_object = session.scalars(
        select(ComObject).where(ComObject.ref_id == _REMOVED_OBJECT)
    ).one()
    _set_every_column(com_object)
    _set_every_column(
        session.scalars(
            select(Parameter).where(Parameter.ref_id == _REMOVED_PARAMETER)
        ).one()
    )
    session.commit()
    kept = session.scalars(
        select(ComObject).where(ComObject.ref_id == f"{_OLD}_O-1_R-1")
    ).one()
    for raw, linked, sending in (
        (1, com_object.id, False),
        (2, com_object.id, True),
        (3, kept.id, True),
    ):
        address = svc.create_group_address(pid, 0, raw, f"GA {raw}")
        svc.link_com_object(pid, linked, address, sending=sending)
    return svc, pid, device


def _rows(svc: ProjectService, pid: str) -> dict[str, dict[str, Any]]:
    """The stored parameters and group objects by their ref."""
    session = svc._state(pid).session
    session.expire_all()
    rows = {
        row.ref_id: {c.name: getattr(row, c.name) for c in row.__table__.columns}
        for model in (Parameter, ComObject)
        for row in session.scalars(select(model))
    }
    for co in session.scalars(select(ComObject)):
        rows[co.ref_id]["links"] = sorted(
            (link.id, link.group_address_id, link.is_sending) for link in co.links
        )
    return rows


def _undo_and_redo(
    svc: ProjectService,
    pid: str,
    undone: dict[str, dict[str, Any]],
    redone: dict[str, dict[str, Any]],
) -> None:
    for _ in range(3):
        assert svc.undo(pid)
        assert _rows(svc, pid) == undone
        assert svc.redo(pid)
        assert _rows(svc, pid) == redone


@pytest.mark.parametrize(("step", "left"), [(_update, 2), (_change, 2), (_sync, 3)])
def test_undo_and_redo_keep_everything_of_a_removed_row(
    tmp_path: Path, step: Callable[[ProjectService, str, int], None], left: int
) -> None:
    svc, pid, device = _project(tmp_path)
    before = _rows(svc, pid)
    step(svc, pid, device)
    after = _rows(svc, pid)
    assert (len(before), len(after)) == (4, left)
    _undo_and_redo(svc, pid, before, after)
    svc.close(pid)


@pytest.mark.parametrize("step", [_update, _sync])
def test_undo_and_redo_of_a_step_stored_without_the_later_fields(
    tmp_path: Path, step: Callable[[ProjectService, str, int], None]
) -> None:
    svc, pid, device = _project(tmp_path)
    before = _rows(svc, pid)
    step(svc, pid, device)
    after = _rows(svc, pid)
    session = svc._state(pid).session
    model = session.scalars(select(EventModel).order_by(EventModel.id.desc())).first()
    assert model is not None
    data = dict(model.data)
    for name in {"deleted_com_objects", "removed"} & data.keys():
        data[name] = [
            {key: value for key, value in row.items() if key not in _LATER_OBJECT}
            for row in data[name]
        ]
    lost: dict[str, dict[str, Any]] = {_REMOVED_OBJECT: _LATER_OBJECT}
    if "deleted_params" in data:
        data["deleted_params"] = [row[:3] for row in data["deleted_params"]]
        lost[_REMOVED_PARAMETER] = _LATER_PARAMETER
    model.data = data
    session.commit()
    # What the step does not hold is lost, everything else is back.
    undone = {ref: {**row, **lost.get(ref, {})} for ref, row in before.items()}
    _undo_and_redo(svc, pid, undone, after)
    svc.close(pid)
