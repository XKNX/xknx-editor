"""A project with one of every element that has a name, and the texts of them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session

from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.proj import import_knxproj
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import (
    Area,
    ComObject,
    Device,
    DeviceAdditionalAddress,
    Function,
    FunctionGroupAddress,
    GroupAddress,
    GroupRange,
    Installation,
    Line,
    Segment,
    Space,
    Trade,
)

# (kind, class, column): each text long_texts checks besides the project's own.
_TEXTS: list[tuple[str, Any, str]] = [
    ("area name", Area, "name"),
    ("line name", Line, "name"),
    ("segment name", Segment, "name"),
    ("device name", Device, "name"),
    ("name of an additional address", DeviceAdditionalAddress, "name"),
    ("group name", GroupRange, "name"),
    ("group address name", GroupAddress, "name"),
    ("space name", Space, "name"),
    ("space number", Space, "number"),
    ("trade name", Trade, "name"),
    ("trade number", Trade, "number"),
    ("function name", Function, "name"),
    ("function number", Function, "number"),
    ("name of a function's group address", FunctionGroupAddress, "name"),
    ("role of a function's group address", FunctionGroupAddress, "role"),
    ("group object text", ComObject, "text_override"),
    ("group object function", ComObject, "function_text_override"),
]


def _imported(tmp_path: Path) -> Path:
    """The fixture project with one of every element that has a name."""
    path = tmp_path / "p.xknx"
    import_knxproj(knxproj_fixture(), path)
    with Session(make_engine(url_for(path))) as session:
        installation = session.query(Installation).first()
        device = session.query(Device).first()
        address = session.query(GroupAddress).first()
        space = session.query(Space).first()
        assert installation and device and address and space
        if session.query(Trade).first() is None:
            session.add(Trade(installation_id=installation.id, name="T"))
        function = Function(space_id=space.id, name="F", function_type="FT-0")
        session.add(function)
        session.flush()
        session.add(
            FunctionGroupAddress(function_id=function.id, group_address_id=address.id)
        )
        session.add(DeviceAdditionalAddress(device_id=device.id, address=77, name="A"))
        session.commit()
    return path


def _set(path: Path, model: Any, column: str, text: str) -> int:
    """Give the first row of ``model`` the text; its row id."""
    with Session(make_engine(url_for(path))) as session:
        row = session.query(model).order_by(model.id).first()
        assert row is not None, model
        session.execute(update(model).where(model.id == row.id).values({column: text}))
        session.commit()
        return row.id
