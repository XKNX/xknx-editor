"""The result of a group address import names the entries it left out and the addresses that are
in the file more than once."""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogRecord, LogService
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.ui.group_addresses import GroupAddressesPanel
from editor_gui.widgets.toasts import log_toast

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


def _import(project: ProjectService, path: Path) -> str:
    """The text of the result dialog after ``path`` was chosen."""
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: [str(path)])
    panel: Any = SimpleNamespace(
        _import_dialog=dialog,
        _on_import=project.import_group_addresses,
        _import_message="",
        _open_import_result=False,
    )
    GroupAddressesPanel._poll_import(panel)  # pyright: ignore[reportPrivateUsage]
    assert panel._open_import_result
    return panel._import_message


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
