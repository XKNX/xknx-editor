"""The use of a room ("Use", ``Space/@Usage``): ETS up to 6.3 writes an id of the master data
(``SU-1``), ETS 6.4 a tag of the KNX ontology (``tag:kitchen``)."""

import re
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pytest
from project_model_fixture import fixture_model
from sqlalchemy.orm import Session

from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.core.knxproj_export import (
    _SCHEMA_TOOLS,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.proj.core.project_store import StoreFormat
from xknxeditor.proj.core.project_store_serialize import build_store_streams
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Installation, Project, Space
from xknxeditor.proj.space_usage import LOCATION_USAGES

_FIXTURE = Path(__file__).parent / "fixtures" / "xknx_test_project_no_password.knxproj"
_BUILDING = (
    '<Space Type="Building" Id="P-01D2-0_BP-1" Name="House" '
    'Usage="tag:familyHouse" Puid="6">'
    '<Space Type="Room" Id="P-01D2-0_BP-2" Name="Cooking" Usage="tag:kitchen" Puid="7" />'
    '<Space Type="Room" Id="P-01D2-0_BP-3" Name="Lobby" Usage="tag:hall" Puid="8" />'
    '<Space Type="Room" Id="P-01D2-0_BP-4" Name="Passage" Usage="tag:hallway" Puid="9" />'
    '<Space Type="Room" Id="P-01D2-0_BP-5" Name="Empty" Puid="10" />'
    "</Space>"
)
_TAGS = {
    "House": "tag:familyHouse",
    "Cooking": "tag:kitchen",
    "Lobby": "tag:hall",
    "Passage": "tag:hallway",
    "Empty": "",
}
# A building's use is not in the master data, which only knows those of rooms.
_IDS = _TAGS | {"Cooking": "SU-1", "Lobby": "SU-8", "Passage": "SU-9"}


@pytest.fixture
def ets_6_4(tmp_path: Path) -> Path:
    """A project as ETS 6.4.1 writes it."""
    path = tmp_path / "ets-6.4.knxproj"
    with zipfile.ZipFile(_FIXTURE) as source, zipfile.ZipFile(path, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name.endswith(".xml"):
                text = data.decode("utf-8-sig").replace("project/20", "project/23")
                if name.startswith("P-"):
                    text = text.replace('"ETS5"', '"ETS6"')
                    text = text.replace("5.7.1428.39779", "6.4.8718.0")
                    text = re.sub(r'<Space Type="Building"[^>]*/>', _BUILDING, text)
                data = text.encode()
            target.writestr(name, data)
    return path


def _usages(path: Path) -> dict[str, str]:
    with Session(make_engine(url_for(path))) as session:
        return {space.name: space.usage for space in session.query(Space)}


def _exported(path: Path) -> dict[str, str | None]:
    with zipfile.ZipFile(path) as archive:
        name = next(n for n in archive.namelist() if n.endswith("/0.xml"))
        return _written(archive.read(name).decode("utf-8-sig"), "Space")


def _written(xml: str, element: str) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for attributes in re.findall(rf"<{element} ([^>]*)>", xml):
        values = dict(re.findall(r'(\w+)="([^"]*)"', attributes))
        result[values["Name"]] = values.get("Usage")
    return result


def _store(path: Path) -> None:
    """Give the spaces the tags, as an editor that did not know them stored them."""
    with closing(sqlite3.connect(path)) as db, db:
        for name, tag in _TAGS.items():
            db.execute("UPDATE spaces SET usage = ? WHERE name = ?", (tag, name))


def test_every_use_of_the_master_data_has_its_tag() -> None:
    assert sorted(LOCATION_USAGES.values(), key=lambda usage: int(usage[3:])) == [
        f"SU-{number}" for number in range(1, 28)
    ]


def test_import_reads_the_uses_of_ets_6_4(ets_6_4: Path, tmp_path: Path) -> None:
    project = tmp_path / "p.xknx"
    import_knxproj(ets_6_4, project)
    assert _usages(project) == _IDS
    with Session(make_engine(url_for(project))) as session:
        texts = {space.name: space.usage_text for space in session.query(Space)}
    assert texts == {
        "House": "",
        "Cooking": "Kitchen",
        "Lobby": "Hallway",
        "Passage": "Corridor",
        "Empty": "",
    }


def test_import_gives_the_uses_in_the_project_s_language(
    ets_6_4: Path, tmp_path: Path
) -> None:
    project = tmp_path / "p.xknx"
    import_knxproj(ets_6_4, project, language="de-DE")
    with Session(make_engine(url_for(project))) as session:
        texts = {space.name: space.usage_text for space in session.query(Space)}
    assert (texts["Cooking"], texts["Lobby"], texts["Passage"]) == (
        "Küche",
        "Diele",
        "Flur",
    )


def test_a_project_imported_by_an_older_editor_has_its_uses(
    ets_6_4: Path, tmp_path: Path
) -> None:
    project = tmp_path / "p.xknx"
    import_knxproj(ets_6_4, project)
    _store(project)
    assert _usages(project) == _IDS
    service = ProjectService()
    pid = service.open(project)
    (building,) = service.space_tree(pid, 0)
    assert {room.name: room.usage for room in building.children} == {
        "Cooking": "SU-1",
        "Lobby": "SU-8",
        "Passage": "SU-9",
        "Empty": "",
    }
    service.close(pid)


@pytest.mark.parametrize("schema", sorted(_SCHEMA_TOOLS, key=int))
def test_export_writes_ids_of_the_master_data(
    ets_6_4: Path, tmp_path: Path, schema: str
) -> None:
    """Each tool version the export states resolves the use in the master data."""
    project = tmp_path / "p.xknx"
    import_knxproj(ets_6_4, project)
    _store(project)
    exported = tmp_path / "out.knxproj"
    export_knxproj(project, exported, schema=schema)
    assert _exported(exported) == {
        "House": None,
        "Cooking": "SU-1",
        "Lobby": "SU-8",
        "Passage": "SU-9",
        "Empty": None,
    }


def test_project_data_has_the_uses(ets_6_4: Path, tmp_path: Path) -> None:
    model = fixture_model(ets_6_4, tmp_path / "p.xknx", tool_version="test")
    room = model["locations"]["House"]["spaces"]["Cooking"]
    assert (room["usage_id"], room["usage_text"]) == ("SU-1", "Kitchen")


@pytest.mark.parametrize(
    ("store_format", "expected"),
    [
        (StoreFormat.ETS6, _TAGS | {"Empty": None}),
        (
            StoreFormat.ETS5,
            {
                "House": None,
                "Cooking": "SU-1",
                "Lobby": "SU-8",
                "Passage": "SU-9",
                "Empty": None,
            },
        ),
    ],
)
def test_the_project_store_gets_the_uses_of_its_ets(
    ets_6_4: Path,
    tmp_path: Path,
    store_format: StoreFormat,
    expected: dict[str, str | None],
) -> None:
    path = tmp_path / "p.xknx"
    import_knxproj(ets_6_4, path)
    with Session(make_engine(url_for(path))) as session:
        project = session.query(Project).one()
        installation = session.query(Installation).one()
        streams = build_store_streams(project, installation, store_format=store_format)
    xml = streams.streams["B"].decode("utf-8-sig")
    assert _written(xml, "Sp") == expected
