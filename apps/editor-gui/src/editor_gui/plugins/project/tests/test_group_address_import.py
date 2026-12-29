"""The result of a group address import names the entries it left out and the addresses that are
in the file more than once."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests.group_address_import_support import _import
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogRecord, LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle

_INVALID = ["32/0/1", "0/0/0"]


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


def _file(tmp_path: Path, kind: str, addresses: list[str]) -> Path:
    path = tmp_path / f"in.{kind}"
    if kind == "csv":
        path.write_text("".join(f'"";"";"n";"{a}"\n' for a in addresses))
    else:
        rows = "".join(f'<GroupAddress Name="n" Address="{a}" />' for a in addresses)
        path.write_text(
            '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
            f"{rows}</GroupAddress-Export>"
        )
    return path


def _warnings(log: LogService) -> list[LogRecord]:
    return [r for r in log.get_records() if r.level == "warning"]


@pytest.mark.parametrize("kind", ["csv", "xml"])
def test_the_result_names_what_was_left_out_and_what_is_there_twice(
    project: ProjectService, log: LogService, tmp_path: Path, kind: str
) -> None:
    path = _file(tmp_path, kind, ["1/0/1", "1/0/1", *_INVALID])
    assert _import(project, path) == (
        "1 group address added, 0 updated.\n"
        "2 entries left out, as their addresses are not valid: 32/0/1, 0/0/0\n"
        "More than once in the file (later entries overwrite earlier ones): 1/0/1"
    )
    # The dialog says it, so there is no toast beside it.
    records = log.get_records()
    assert records
    assert [log_toast(r.level, r.plugin, r.event, r.payload) for r in records] == (
        [None] * len(records)
    )
    log.clear()
    valid = _file(tmp_path, kind, ["1/0/1", "1/0/2"])
    assert _import(project, valid) == "1 group address added, 0 updated."
    assert _warnings(log) == []


@pytest.mark.parametrize("kind", ["csv", "xml"])
def test_the_result_of_a_file_with_only_invalid_addresses(
    project: ProjectService, tmp_path: Path, kind: str
) -> None:
    assert _import(project, _file(tmp_path, kind, _INVALID)) == (
        "0 group addresses added, 0 updated.\n"
        "2 entries left out, as their addresses are not valid: 32/0/1, 0/0/0"
    )
    assert project.group_addresses == []


def test_the_result_lists_the_first_addresses_and_the_log_all(
    project: ProjectService, log: LogService, tmp_path: Path
) -> None:
    invalid = [f"32/0/{sub}" for sub in range(1, 14)]
    message = _import(project, _file(tmp_path, "csv", ["1/0/1", *invalid]))
    assert message.splitlines()[1:] == [
        "13 entries left out, as their addresses are not valid: "
        + ", ".join(invalid[:10])
        + " + 3 more"
    ]
    (warning,) = _warnings(log)
    assert warning.payload["addresses"] == ", ".join(invalid)
    assert warning.payload["file"] == "in.csv"


def test_the_result_names_the_groups_that_cannot_exist(
    project: ProjectService, tmp_path: Path
) -> None:
    path = _file(tmp_path, "csv", ["1/7/-", "1/7/1", "1/8/-", "40/-/-"])
    assert _import(project, path) == (
        "1 group address added, 0 updated.\n"
        "2 entries left out, as their addresses are not valid: 1/8/-, 40/-/-"
    )


def test_the_result_names_the_addresses_a_stray_quotation_mark_has_swallowed(
    project: ProjectService, log: LogService, tmp_path: Path
) -> None:
    path = tmp_path / "in.csv"
    path.write_text('A;1/0/1;;;\n"B;1/0/2;;;Foto"\nC;1/0/3;;;\nX;32/0/1;;;\n')
    assert _import(project, path) == (
        "2 group addresses added, 0 updated.\n"
        "1 entry left out, as its address is not valid: 32/0/1\n"
        "1 entry left out, as a quotation mark in the file is missing or in the wrong place: "
        "1/0/2"
    )
    assert [ga.name for ga in project.group_addresses] == ["A", "C"]
    assert [w.payload["addresses"] for w in _warnings(log)] == ["32/0/1", "1/0/2"]
    log.clear()
    made = project.import_ga_export(path, tmp_path / "new.xknx")
    assert (made.added, made.invalid, made.swallowed) == (2, ("32/0/1",), ("1/0/2",))
    assert [w.payload["addresses"] for w in _warnings(log)] == ["32/0/1", "1/0/2"]


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("in.xlsx", b"PK\x03\x04\x14\0\r\n\r;,", "No group addresses were found in it"),
        ("in.xml", b'<?xml version="1.0" encoding="nope"?><a/>', "No group addresses"),
        (
            "in.xml",
            b'<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">',
            "no element found",
        ),
    ],
    ids=["workbook", "unknown encoding", "cut off"],
)
def test_a_wrong_file_is_refused_with_a_message(
    project: ProjectService, tmp_path: Path, name: str, data: bytes, message: str
) -> None:
    """Into the open project and as a new one, of which nothing is left."""
    path = tmp_path / name
    path.write_bytes(data)
    assert _import(project, path).startswith(
        f"The file could not be imported: {message}"
    )
    with pytest.raises(ValueError, match=message):
        project.import_ga_export(path, tmp_path / "new.xknx")
    assert project.path == tmp_path / "p.xknx"
    assert project.group_addresses == []
    assert not list(tmp_path.glob("new.xknx*"))


@pytest.mark.parametrize("kind", ["csv", "xml"])
def test_free_addresses_make_no_groups_that_overlap(
    project: ProjectService, tmp_path: Path, kind: str
) -> None:
    project.new(tmp_path / "free.xknx", group_address_style=GroupAddressStyle.FREE)
    project.create_free_group_range(None, "Light", 1, 100)
    project.create_free_group_range(None, "Heating", 101, 200)

    message = _import(project, _file(tmp_path, kind, ["50", "150", "300"]))

    assert message == "3 group addresses added, 0 updated."
    assert [
        (g.range_start, g.range_end, [ga.address for ga in g.group_addresses])
        for g in project.get_group_range_tree()
    ] == [(1, 100, [50]), (101, 200, [150]), (201, 65535, [300])]
