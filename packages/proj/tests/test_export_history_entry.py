"""The export of an imported project that was edited says so in its project history, and only the
exported file does."""

from __future__ import annotations

import hashlib
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from sqlalchemy.orm import Session

from xknxeditor.namespaces import detect_version, load_xml
from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Project, ProjectTrace

_ENTRIES = [
    {
        "Date": "2024-01-01T00:00:00",
        "User": "alice",
        "Text": "created",
        "Detail": "as planned",
    },
    {"Date": "2024-02-01T00:00:00Z", "Text": "Edited with XKNX Editor 0.1.0"},
]
_TEXT = "Edited with XKNX Editor 1.2.3"


def _created(path: Path, *, history: bool = True) -> Path:
    """A project created here, with the collections around the history entries."""
    service = ProjectService()
    service.close(service.create(path, "P-HIST"))
    subtrees = {
        "Tags": '<Tags><Tag Text="T1" Color="#FF0000" /></Tags>',
        "ToDoItems": '<ToDoItems><ToDoItem Description="wire" Status="Open" /></ToDoItems>',
    }
    if history:
        entries = ET.Element("HistoryEntries")
        for entry in _ENTRIES:
            ET.SubElement(entries, "HistoryEntry", entry)
        subtrees["HistoryEntries"] = ET.tostring(entries, encoding="unicode")
    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session:
            project = session.query(Project).one()
            project.info_subtrees = subtrees
            project.traces.append(
                ProjectTrace(date="2024-03-01T00:00:00Z", user_name="bob", comment="x")
            )
            session.commit()
    finally:
        engine.dispose()
    return path


def _imported(tmp_path: Path, *, history: bool = True, schema: str = "23") -> Path:
    archive = tmp_path / "original.knxproj"
    export_knxproj(
        _created(tmp_path / "original.xknx", history=history), archive, schema=schema
    )
    path = tmp_path / "project.xknx"
    import_knxproj(archive, path)
    return path


def _edit(path: Path, *addresses: int, undo: int = 0) -> str:
    """Add ``addresses``, then undo ``undo`` steps; gives the project's last change."""
    service = ProjectService()
    project_id = service.open(path)
    try:
        for address in addresses:
            service.create_group_address(project_id, 0, address, f"Address {address}")
        for _ in range(undo):
            assert service.undo(project_id)
    finally:
        service.close(project_id)
    return _last_modified(path)


def _last_modified(path: Path) -> str:
    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session:
            return session.query(Project).one().last_modified
    finally:
        engine.dispose()


def _export(
    path: Path, version: str | None = "1.2.3", *, schema: str = "23"
) -> tuple[Path, bytes]:
    """The exported file and its project.xml."""
    out = path.with_name(f"{path.stem}_{schema}.knxproj")
    export_knxproj(path, out, schema=schema, editor_version=version)
    with zipfile.ZipFile(out) as archive:
        name = next(n for n in archive.namelist() if n.endswith("/project.xml"))
        return out, archive.read(name)


def _information(project_xml: bytes) -> ET.Element:
    root = ET.fromstring(project_xml)
    return next(e for e in root.iter() if _local(e) == "ProjectInformation")


def _local(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _history(project_xml: bytes) -> list[dict[str, str]]:
    entries = _information(project_xml).iter()
    return [dict(e.attrib) for e in entries if _local(e) == "HistoryEntry"]


def test_an_edited_project_gets_one_entry_after_its_own(tmp_path: Path) -> None:
    path = _imported(tmp_path)
    changed = _edit(path, 1, 2, 3)

    _out, project_xml = _export(path)

    # Neither a user nor a detail, however many steps there are.
    assert _history(project_xml) == [*_ENTRIES, {"Date": changed, "Text": _TEXT}]
    assert _information(project_xml).get("LastModified") == changed


@pytest.mark.parametrize("history", [True, False])
@pytest.mark.parametrize("schema", ["14", "20", "22", "23"])
def test_the_entry_fits_every_schema(
    tmp_path: Path, schema: str, history: bool
) -> None:
    # A project of a newer schema is not written in an older one.
    path = _imported(tmp_path, history=history, schema=schema)
    changed = _edit(path, 1)

    _out, project_xml = _export(path, schema=schema)

    assert detect_version(project_xml) == schema
    order = [_local(child) for child in _information(project_xml)]
    collections = ["HistoryEntries", "ToDoItems", "ProjectTraces"]
    # Tags only exist from project/21 on.
    assert order == (["Tags"] if int(schema) > 20 else []) + collections
    # The binding of the schema knows every element and attribute of the entry.
    document: Any = load_xml(project_xml, schema)
    entries = document.project[0].project_information.history_entries.history_entry
    assert len(entries) == (3 if history else 1)
    assert (entries[-1].text, entries[-1].user, entries[-1].detail) == (
        _TEXT,
        None,
        None,
    )
    assert entries[-1].date.to_datetime() == datetime.fromisoformat(changed)


@pytest.mark.parametrize("history", [True, False])
@pytest.mark.parametrize("steps", [0, 2])
def test_no_entry_without_an_applied_step(
    tmp_path: Path, history: bool, steps: int
) -> None:
    path = _imported(tmp_path, history=history)
    _edit(path, *range(1, steps + 1), undo=steps)

    _out, project_xml = _export(path)

    assert _history(project_xml) == (_ENTRIES if history else [])
    order = [_local(child) for child in _information(project_xml)]
    assert ("HistoryEntries" in order) is history


def test_an_undone_step_beside_an_applied_one_leaves_the_entry(tmp_path: Path) -> None:
    path = _imported(tmp_path)
    _edit(path, 1, 2, undo=1)
    assert len(_history(_export(path)[1])) == 3


def test_no_entry_for_a_project_created_in_the_editor(tmp_path: Path) -> None:
    path = _created(tmp_path / "created.xknx")
    _edit(path, 1)
    assert _history(_export(path)[1]) == _ENTRIES


def test_no_entry_without_the_version_of_the_editor(tmp_path: Path) -> None:
    path = _imported(tmp_path)
    _edit(path, 1)
    assert _history(_export(path, None)[1]) == _ENTRIES


def test_repeated_exports_have_the_same_entry_and_leave_the_project(
    tmp_path: Path,
) -> None:
    path = _imported(tmp_path)
    _edit(path, 1)
    before = hashlib.sha256(path.read_bytes()).digest()

    first = _history(_export(path)[1])
    second = _history(_export(path)[1])

    assert first == second
    assert len(first) == 3
    assert hashlib.sha256(path.read_bytes()).digest() == before


def test_a_project_exported_and_edited_again_gets_a_second_entry(
    tmp_path: Path,
) -> None:
    path = _imported(tmp_path, history=False)
    first = _edit(path, 1)
    archive, _project_xml = _export(path)
    again = tmp_path / "again.xknx"
    import_knxproj(archive, again)
    # Only opened, it keeps the one entry.
    assert _history(_export(again, "1.3.0")[1]) == [{"Date": first, "Text": _TEXT}]

    second = _edit(again, 2)

    assert _history(_export(again, "1.3.0")[1]) == [
        {"Date": first, "Text": _TEXT},
        {"Date": second, "Text": "Edited with XKNX Editor 1.3.0"},
    ]
