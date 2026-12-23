"""An import that has to leave out whole parts of an archive says so: a schema newer than the editor
knows, and installations in files of their own next to ``0.xml``."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy.orm import Session
from xknxproject.zip.extractor import extract

from packages.proj.tests.project_model_fixture import knxproj_variant
from xknxeditor.namespaces import SUPPORTED_VERSIONS
from xknxeditor.proj import export_knxproj, import_knxproj
from xknxeditor.proj.core import import_notes
from xknxeditor.proj.core.import_notes import (
    MISSING_DATA,
    MULTIPLE_INSTALLATIONS,
    NEWER_PRODUCT_SCHEMA,
    NEWER_PROJECT_SCHEMA,
    NEWEST_SCHEMA,
    SKIPPED_INSTALLATIONS,
    ImportLoss,
)
from xknxeditor.proj.core.knxproj_import import (
    _detect_missing_data,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Device, GroupAddress, Project

_NEWER = NEWEST_SCHEMA + 1


def _imported(source: Path, password: str | None = None) -> list[ImportLoss]:
    """The notes stored in the project ``source`` is imported into; its devices and group
    addresses are there all the same."""
    dest = source.with_suffix(".xknx")
    import_knxproj(source, dest, password=password)
    engine = make_engine(url_for(dest))
    try:
        with Session(engine) as session:
            assert session.query(Device).count() == 1
            assert session.query(GroupAddress).count() == 7
            return import_notes.loads(session.query(Project).one().import_notes)
    finally:
        engine.dispose()


@pytest.mark.parametrize("password", [None, "secret"])
def test_a_project_in_a_newer_schema(tmp_path: Path, password: str | None) -> None:
    source = knxproj_variant(tmp_path / "p.knxproj", schema=_NEWER, password=password)
    # The master data, the hardware and the application program.
    assert _imported(source, password) == [
        ImportLoss(NEWER_PROJECT_SCHEMA, 1, str(_NEWER)),
        ImportLoss(NEWER_PRODUCT_SCHEMA, 3, str(_NEWER)),
    ]


@pytest.mark.parametrize(
    ("changed", "codes"),
    [
        (lambda name: name.startswith("P-"), [NEWER_PROJECT_SCHEMA]),
        # The catalog needs the master data for the products.
        (
            lambda name: name == "knx_master.xml",
            [NEWER_PROJECT_SCHEMA, NEWER_PRODUCT_SCHEMA],
        ),
        (lambda name: name.endswith("/Hardware.xml"), [NEWER_PRODUCT_SCHEMA]),
        (lambda name: "_A-" in name, [NEWER_PRODUCT_SCHEMA]),
    ],
    ids=["project", "master data", "hardware", "application"],
)
def test_only_some_files_in_a_newer_schema(
    tmp_path: Path, changed: Callable[[str], bool], codes: list[str]
) -> None:
    source = knxproj_variant(tmp_path / "p.knxproj", schema=_NEWER, changed=changed)
    assert _imported(source) == [ImportLoss(code, 1, str(_NEWER)) for code in codes]


@pytest.mark.parametrize("schema", sorted(map(int, SUPPORTED_VERSIONS)))
@pytest.mark.parametrize("password", [None, "secret"])
def test_nothing_is_missing_in_a_known_schema(
    tmp_path: Path, schema: int, password: str | None
) -> None:
    source = knxproj_variant(tmp_path / "p.knxproj", schema=schema, password=password)
    with extract(source, password) as contents:
        assert _detect_missing_data(contents) == []


@pytest.mark.parametrize("password", [None, "secret"])
def test_installations_in_files_of_their_own(
    tmp_path: Path, password: str | None
) -> None:
    source = knxproj_variant(
        tmp_path / "p.knxproj",
        installations=["10.xml", "2.xml", "notes.xml"],
        password=password,
    )
    notes = _imported(source, password)
    assert notes == [ImportLoss(SKIPPED_INSTALLATIONS, 2, "2.xml, 10.xml")]
    # They are not combined with the first one.
    assert MULTIPLE_INSTALLATIONS not in {note.code for note in notes}


def test_the_export_repeats_what_was_missing(tmp_path: Path) -> None:
    source = knxproj_variant(
        tmp_path / "p.knxproj", schema=_NEWER, installations=["1.xml"]
    )
    notes = _imported(source)
    assert {note.code for note in notes} == MISSING_DATA
    result = export_knxproj(
        source.with_suffix(".xknx"), tmp_path / "out.knxproj", schema="23"
    )
    assert result.import_notes == notes
