"""A table of group addresses with columns of its own, imported into a project: its headings in any
language of the editor, and the messages in the language of the window."""

from collections.abc import Iterator
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.tests.group_address_import_support import _import
from editor_gui.strings import in_locale
from xknxeditor.app.languages import LANGUAGES
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.group_address_files import (
    _texts,  # pyright: ignore[reportPrivateUsage]
    csv_headings,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.ga_export import fold_heading

# pyright: reportPrivateUsage=false

_ROOMS = (
    "No.;Name;Room;Address;Data type\n"
    "1;Ceiling;Kitchen;1/0/1;1.001\n"
    "2;Socket;Kitchen;1/0/2;Plug\n"
)
_EXPECTED = "Name, Address, Central, Unfiltered, Description, Data Type, Security"


@pytest.fixture(name="log")
def fixture_log() -> LogService:
    return LogService()


@pytest.fixture(name="project")
def fixture_project(tmp_path: Path, log: LogService) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(log, "project"))
    proj.new(tmp_path / "p.xknx")
    log.clear()
    yield proj
    proj.close()


def _table(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "table.csv"
    path.write_text(text, encoding="utf-8")
    return path


def _addresses(project: ProjectService) -> list[tuple[str, str, str | None]]:
    return sorted(
        (ga.address, ga.name, ga.datapoint_type) for ga in project.group_addresses
    )


def test_no_word_means_another_column_in_another_language() -> None:
    words = {
        column: {fold_heading(text) for text in texts}
        for column, texts in csv_headings().items()
    }
    assert set(words) == {"name", "address", "description", "datapoint_type"}
    for one, other in combinations(words, 2):
        assert not words[one] & words[other], (one, other)


@pytest.mark.parametrize("language", [language.code for language in LANGUAGES])
def test_a_table_with_the_headings_of_a_language(
    project: ProjectService, tmp_path: Path, language: str
) -> None:
    """Whatever language the editor is set to: here it is English."""
    with in_locale(language):
        texts = _texts()
    for address in texts["address"]:
        for data_type in texts["datapoint_type"]:
            header = [address, texts["description"][0], data_type, texts["name"][0]]
            source = _table(tmp_path, ";".join(header) + "\n1/0/1;Text;5.001;A\n")
            assert project.import_group_addresses(source).left_out_columns == []
            assert _addresses(project) == [("1/0/1", "A", "DPST-5-1")]
            assert project.group_addresses[0].description == "Text"
            project.undo()
            assert project.group_addresses == []


def test_the_result_names_what_was_not_taken_over(
    project: ProjectService, log: LogService, tmp_path: Path
) -> None:
    assert _import(project, _table(tmp_path, _ROOMS)) == (
        "2 group addresses added, 0 updated.\n"
        "Columns of the file that were not taken over: No., Room\n"
        "Not taken over, as they are no data types: Plug"
    )
    assert _addresses(project) == [
        ("1/0/1", "Ceiling", "DPST-1-1"),
        ("1/0/2", "Socket", None),
    ]
    warnings = [r.payload for r in log.get_records() if r.level == "warning"]
    assert [(p.get("columns"), p.get("data_types")) for p in warnings] == [
        ("No., Room", None),
        (None, "Plug"),
    ]
    # The dialog says it, so there is no toast beside it.
    assert all(p.get("shown") for p in warnings)


def test_an_import_is_one_undo_step(project: ProjectService, tmp_path: Path) -> None:
    project.create_group_address("1/0/1", "Old")
    before = _addresses(project)
    result = project.import_group_addresses(_table(tmp_path, _ROOMS))
    assert (result.added, result.updated) == (1, 1)
    project.undo()
    assert _addresses(project) == before


@pytest.mark.parametrize("heading", ["Data type", "Description"])
def test_a_refused_table_changes_nothing_and_names_the_columns(
    project: ProjectService, tmp_path: Path, heading: str
) -> None:
    project.create_group_address("1/0/1", "Old")
    source = _table(tmp_path, f"Name;Address;{heading}\nA;1/0/1;1.001\nB;1/0/2;\n")
    assert _import(project, source) == (
        'The file could not be imported: "1.001" is in the place of the column "Central". '
        f"The file needs these columns in this order: {_EXPECTED}."
    )
    assert _addresses(project) == [("1/0/1", "Old", None)]


def test_the_message_is_in_the_language_of_the_window(
    project: ProjectService, tmp_path: Path
) -> None:
    source = _table(tmp_path, "Name;Address;Data type\nA;1/0/1;1.001\n")
    with in_locale("de"):
        message = _import(project, source)
    assert "Name, Adresse, Zentral, Ungefiltert, Beschreibung, Datentyp" in message
    assert "„Zentral“" in message


def test_a_long_text_is_cut_in_the_message(
    project: ProjectService, tmp_path: Path
) -> None:
    source = _table(tmp_path, f"A;1/0/1;{'x' * 200}\n")
    with pytest.raises(ValueError, match="^" + '"' + "x" * 59 + '…" is in'):
        project.import_group_addresses(source)


def test_a_table_without_addresses_names_the_headings(
    project: ProjectService, tmp_path: Path
) -> None:
    message = _import(project, _table(tmp_path, "Foo;Bar\n1/0/1;A\n"))
    assert message.startswith("The file could not be imported: No group addresses")
    for heading in ("Name", "Address", "Description", "Data Type"):
        assert f'"{heading}"' in message


def test_a_new_project_reads_a_table_the_same_way(
    project: ProjectService, tmp_path: Path
) -> None:
    made = project.import_ga_export(_table(tmp_path, _ROOMS), tmp_path / "new.xknx")
    assert (made.added, made.left_out, made.unknown_types) == (
        2,
        ("No.", "Room"),
        ("Plug",),
    )
    assert _addresses(project) == [
        ("1/0/1", "Ceiling", "DPST-1-1"),
        ("1/0/2", "Socket", None),
    ]


def test_a_refused_new_project_keeps_the_open_one(
    project: ProjectService, tmp_path: Path
) -> None:
    dest: Any = tmp_path / "new.xknx"
    source = _table(tmp_path, "Name;Address;Data type\nA;1/0/1;1.001\n")
    with pytest.raises(ValueError, match=_EXPECTED):
        project.import_ga_export(source, dest)
    assert not dest.exists()
    assert project.path == tmp_path / "p.xknx"
