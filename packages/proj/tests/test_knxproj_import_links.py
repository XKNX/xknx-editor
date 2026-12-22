"""Group address links written by a real ``.knxproj`` import."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from xknxeditor.proj.core import knxproj_import as importer

SOURCE = Path(__file__).parent / "fixtures" / "xknx_test_project_no_password.knxproj"
MEMBER = "P-01D2/0.xml"
TABLES = ("projects", "devices", "com_objects", "group_addresses", "com_object_links")


@pytest.fixture
def link_archive(tmp_path: Path) -> Path:
    """The bundled fixture with repeated, unknown and reordered link targets."""
    path = tmp_path / "link-edges.knxproj"
    with ZipFile(SOURCE) as source, ZipFile(path, "w") as archive:
        for member in source.infolist():
            body = source.read(member)
            if member.filename == MEMBER:
                root = ET.fromstring(body)
                refs = {
                    ref.attrib["RefId"]: ref
                    for ref in root.iterfind(".//{*}ComObjectInstanceRef")
                }
                assert refs["O-40_R-1433"].get("Links") == "GA-2"
                assert refs["O-41_R-1434"].get("Links") == "GA-3"
                refs["O-40_R-1433"].set("Links", "GA-999 GA-3 GA-2 GA-3")
                refs["O-41_R-1434"].set("Links", "GA-2 GA-3 GA-999")
                refs["O-70_R-1505"].set("Links", "GA-999")
                body = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            archive.writestr(member, body)
    return path


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def test_links_keep_their_order_and_the_first_slot_sends(
    link_archive: Path, tmp_path: Path
) -> None:
    dest = tmp_path / "links.xknx"
    importer.import_knxproj(link_archive, dest, project_id="P-1001")
    with closing(_read_only(dest)) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT count(*) FROM com_objects").fetchone() == (9,)
        rows = db.execute("""
            SELECT o.instance_ref_id, g.address, l.is_sending
            FROM com_object_links l
            JOIN com_objects o ON o.id = l.com_object_id
            JOIN group_addresses g ON g.id = l.group_address_id
            ORDER BY l.id
        """).fetchall()
    # Repeated receivers stay; an unknown target in slot zero is dropped without making the
    # next one the sender; an object linked only to unknown targets stays without links.
    assert rows == [
        ("O-40_R-1433", 2052, 0),
        ("O-40_R-1433", 2053, 0),
        ("O-40_R-1433", 2052, 0),
        ("O-41_R-1434", 2053, 1),
        ("O-41_R-1434", 2052, 0),
        ("O-71_R-1506", 2050, 1),
        ("O-100_R-1577", 2049, 1),
        ("O-101_R-1578", 2048, 1),
        ("O-4_R-1417", 4102, 1),
    ]


def test_a_failure_after_the_links_commits_nothing(
    link_archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "failed.xknx"

    def fail(_session: Any) -> bool:
        raise RuntimeError("after the links")

    # Runs after the build, in the same transaction, before the commit.
    monkeypatch.setattr(importer, "has_secure_data", fail)
    with pytest.raises(RuntimeError, match="after the links"):
        importer.import_knxproj(link_archive, dest, project_id="P-1001")
    if dest.exists():
        with closing(_read_only(dest)) as db:
            for table in TABLES:
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


@pytest.mark.filterwarnings("error::sqlalchemy.exc.SAWarning")
def test_a_skipped_device_leaves_no_links(
    link_archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The device fails after its com objects were built and registered for linking.
    def malformed(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("malformed device")

    monkeypatch.setattr(importer, "_unlinked_com_objects_from_tree", malformed)
    dest = tmp_path / "skipped.xknx"
    importer.import_knxproj(link_archive, dest, project_id="P-1001")
    with closing(_read_only(dest)) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT count(*) FROM devices").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM com_objects").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM com_object_links").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM group_addresses").fetchone() != (0,)
