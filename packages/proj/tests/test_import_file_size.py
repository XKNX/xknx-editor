"""An import writes the large files of the archive once, so the project file has no empty space."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from packages.proj.tests.project_model_fixture import knxproj_fixture, knxproj_variant
from packages.proj.tests.test_import_left_out import (
    _changed,  # pyright: ignore[reportPrivateUsage]
    _without_address,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.proj import import_knxproj
from xknxeditor.proj.core import import_notes
from xknxeditor.proj.core.import_notes import DIFFERENT_COUNTS, MISSING_LINK_ADDRESSES


def _whole(tmp_path: Path) -> Path:
    return knxproj_fixture()


def _missing_link(tmp_path: Path) -> Path:
    return _changed(
        knxproj_fixture(),
        tmp_path / "links.knxproj",
        lambda text: _without_address(text, 1),
    )


def _different_counts(tmp_path: Path) -> Path:
    return _changed(
        knxproj_fixture(),
        tmp_path / "counts.knxproj",
        lambda text: text.replace(
            "</GroupAddresses>",
            '<GroupAddress Id="P-01D2-0_GA-90" Address="9000" Name="Lost" />'
            "</GroupAddresses>",
        ),
    )


def _protected(tmp_path: Path) -> Path:
    return knxproj_variant(tmp_path / "protected.knxproj", password="test")


@pytest.mark.parametrize(
    ("make", "password", "project_password", "codes"),
    [
        (_whole, None, None, []),
        (_missing_link, None, None, [MISSING_LINK_ADDRESSES]),
        (_different_counts, None, None, [DIFFERENT_COUNTS]),
        (_protected, "test", None, []),
        (_whole, None, "new", []),
    ],
    ids=["whole", "missing-link", "different-counts", "protected", "new-password"],
)
def test_the_imported_file_has_no_large_share_of_free_pages(
    tmp_path: Path,
    make: Callable[[Path], Path],
    password: str | None,
    project_password: str | None,
    codes: list[str],
) -> None:
    dest = tmp_path / "p.xknx"
    import_knxproj(
        make(tmp_path), dest, password=password, project_password=project_password
    )
    with closing(sqlite3.connect(dest)) as connection:
        (free,) = connection.execute("PRAGMA freelist_count").fetchone()
        (pages,) = connection.execute("PRAGMA page_count").fetchone()
        (page_size,) = connection.execute("PRAGMA page_size").fetchone()
        products, master, notes, salt = connection.execute(
            "SELECT length(imported_product_members), length(knx_master_xml), import_notes,"
            " password_salt FROM projects"
        ).fetchone()
    assert [note.code for note in import_notes.loads(notes)] == codes
    assert (salt is not None) == bool(password or project_password)
    # The files are most of the project, so a second copy of them would show.
    assert products + master > pages * page_size / 4
    assert free < pages / 20
