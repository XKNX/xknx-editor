"""The names an export finds longer than the KNX project schema allows, and the limits themselves
compared with the bindings of every schema version."""

from __future__ import annotations

import logging
import zipfile
from dataclasses import fields
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from packages.proj.tests.named_elements_support import _TEXTS, _imported, _set
from xknxeditor.namespaces import SUPPORTED_VERSIONS
from xknxeditor.proj import ProjectService, export_knxproj
from xknxeditor.proj.core.text_limits import MAX_NAME, MAX_PROJECT_NAME, long_texts
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import (
    Device,
    Installation,
    Project,
    Segment,
)

_LONGEST = "ü" * (MAX_NAME - 1) + "😀"
_TOO_LONG = _LONGEST + "x"


def _found(path: Path, **options: Any) -> list[tuple[str, int | None, str, int]]:
    with Session(make_engine(url_for(path))) as session:
        project = session.query(Project).one()
        return [
            (text.kind, text.element_id, text.text, text.limit)
            for text in long_texts(session, project, **options)
        ]


def test_each_text_is_checked_in_characters(tmp_path: Path) -> None:
    path = _imported(tmp_path)
    assert _found(path) == []
    for kind, model, column in _TEXTS:
        _set(path, model, column, _LONGEST)
        assert _found(path) == [], kind
        row = _set(path, model, column, _TOO_LONG)
        assert _found(path) == [(kind, row, _TOO_LONG, MAX_NAME)]
        _set(path, model, column, "short")


def test_the_project_and_its_numbers_have_50_characters(tmp_path: Path) -> None:
    path = _imported(tmp_path)
    longest, too_long = "ü" * MAX_PROJECT_NAME, "ü" * (MAX_PROJECT_NAME + 1)
    for text, found in ((longest, False), (too_long, True)):
        with Session(make_engine(url_for(path))) as session:
            project = session.query(Project).one()
            project.name = text
            project.extra_attributes = {"ProjectNumber": text, "ContractNumber": text}
            session.query(Installation).one().name = text
            session.commit()
        kinds = [kind for kind, _id, _text, limit in _found(path) if limit == 50]
        assert kinds == (
            ["project name", "project number", "contract number", "installation name"]
            if found
            else []
        )


@pytest.mark.parametrize("schema", ["20", "23"])
def test_an_export_names_them_and_writes_them_unchanged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, schema: str
) -> None:
    path = _imported(tmp_path)
    device = _set(path, Device, "name", _TOO_LONG)
    segment = _set(path, Segment, "name", _TOO_LONG)
    dest = tmp_path / "out.knxproj"
    with caplog.at_level(logging.WARNING):
        result = export_knxproj(path, dest, schema=schema, project_name="n" * 51)
    found = [(text.kind, text.element_id) for text in result.long_texts]
    expected = [("project name", None), ("device name", device)]
    if result.schema == "23":
        # Older schemas have no segments: the export leaves the name out.
        expected.insert(1, ("segment name", segment))
    assert found == expected
    message = next(m for m in caplog.messages if "longer than a KNX project" in m)
    assert f'project name "{"n" * 40}…" (51/50)' in message
    assert f'device name "{"ü" * 40}…" (256/255)' in message
    with zipfile.ZipFile(dest) as archive:
        name = next(n for n in archive.namelist() if n.endswith("/0.xml"))
        assert _TOO_LONG in archive.read(name).decode()


def test_the_message_of_many_names_stays_short(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-0C01")
    names = [f"{n} " + "x" * MAX_NAME for n in range(1, 8)]
    for number, name in enumerate(names, 1):
        svc.create_group_address(pid, 0, number, name)
    svc.close(pid)
    with caplog.at_level(logging.WARNING):
        result = export_knxproj(path, tmp_path / "out.knxproj")
    assert [text.text for text in result.long_texts] == names
    record = next(r for r in caplog.records if "longer than" in r.getMessage())
    assert '"5 x' in record.getMessage()
    assert '"6 x' not in record.getMessage()
    assert "and 2 more" in record.getMessage()
    # The log has all of them.
    assert '"7 x' in str(record.__dict__["names"])


def test_an_export_without_such_names_says_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        result = export_knxproj(_imported(tmp_path), tmp_path / "out.knxproj")
    assert result.long_texts == []
    assert not [m for m in caplog.messages if "longer than" in m]


# The element of the bindings and its attribute for each text, with its limit.
_SCHEMA_TEXTS = [
    ("ProjectProjectInformation", "name", MAX_PROJECT_NAME),
    ("ProjectProjectInformation", "project_number", MAX_PROJECT_NAME),
    ("ProjectProjectInformation", "contract_number", MAX_PROJECT_NAME),
    ("ProjectInstallationsInstallation", "name", MAX_PROJECT_NAME),
    ("TopologyArea", "name", MAX_NAME),
    ("TopologyAreaLine", "name", MAX_NAME),
    ("TopologyAreaLineSegment", "name", MAX_NAME),
    ("DeviceInstance", "name", MAX_NAME),
    ("DeviceInstanceAdditionalAddressesAddress", "name", MAX_NAME),
    ("GroupRange", "name", MAX_NAME),
    ("GroupAddress", "name", MAX_NAME),
    ("Space", "name", MAX_NAME),
    ("Space", "number", MAX_NAME),
    ("BuildingPart", "name", MAX_NAME),
    ("BuildingPart", "number", MAX_NAME),
    ("Trade", "name", MAX_NAME),
    ("Trade", "number", MAX_NAME),
    ("Function", "name", MAX_NAME),
    ("Function", "number", MAX_NAME),
    ("GroupAddressRef", "name", MAX_NAME),
    ("GroupAddressRef", "role", MAX_NAME),
    ("ComObjectInstanceRef", "text", MAX_NAME),
    ("ComObjectInstanceRef", "function_text", MAX_NAME),
]


def test_the_limits_are_those_of_every_schema() -> None:
    checked: set[tuple[str, str]] = set()
    for version in SUPPORTED_VERSIONS:
        package = import_module(f"xknxeditor.namespaces.files.v{version}")
        for name, attribute, limit in _SCHEMA_TEXTS:
            cls = getattr(package, name, None)
            if cls is None:
                continue
            field = next((f for f in fields(cls) if f.name == attribute), None)
            if field is None:
                continue
            assert field.metadata["max_length"] == limit, (version, name, attribute)
            checked.add((name, attribute))
    assert checked == {(name, attribute) for name, attribute, _limit in _SCHEMA_TEXTS}
