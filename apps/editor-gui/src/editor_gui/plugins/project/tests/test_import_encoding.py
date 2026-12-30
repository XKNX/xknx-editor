"""A group address table that is not Unicode: the encoding assumed, and choosing another one in the
result, which replaces the import."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.group_address_import_support import import_dialog
from xknxeditor.app.i18n import in_locale
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project import code_page
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService

_RUSSIAN = "Свет кухня"
_AS_1252 = "Ñâåò êóõíÿ"


@pytest.fixture(name="project")
def fixture_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ProjectService]:
    monkeypatch.setattr(code_page, "system_code_page", lambda: "cp1252")
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx")
    yield project
    project.close()


def _table(tmp_path: Path, text: str, encoding: str = "cp1251") -> Path:
    path = tmp_path / "in.csv"
    path.write_bytes(text.encode(encoding))
    return path


def _names(project: ProjectService) -> list[str]:
    return [ga.name for ga in project.group_addresses]


def _steps(project: ProjectService) -> int:
    return len(project.history())


@pytest.mark.parametrize(
    ("system", "language", "assumed"),
    [
        ("cp1250", "ru", "cp1250"),
        ("cp1251", "de", "cp1251"),
        ("cp1252", "de", "cp1252"),
        ("cp1252", "en", "cp1252"),
        ("cp1252", "pl", "cp1250"),
        ("cp1252", "ru", "cp1251"),
        ("cp1252", "el", "cp1253"),
        ("cp1252", "tr", "cp1254"),
    ],
)
def test_the_encoding_assumed(
    monkeypatch: pytest.MonkeyPatch, system: str, language: str, assumed: str
) -> None:
    monkeypatch.setattr(code_page, "system_code_page", lambda: system)
    monkeypatch.setattr(code_page, "get_locale", lambda: language)
    assert code_page.assumed_code_page() == assumed


def test_the_language_of_the_editor_counts_for_the_import(
    project: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _table(tmp_path, f"{_RUSSIAN};1/0/1\n")
    monkeypatch.setattr(code_page, "get_locale", lambda: "ru")
    assert project.import_group_addresses(path).encoding == "cp1251"
    assert _names(project) == [_RUSSIAN]


@pytest.mark.parametrize(
    ("name", "encoding", "offered"),
    [
        ("Licht", "ascii", None),
        (_RUSSIAN, "utf-8", None),
        (_RUSSIAN, "utf-16", None),
        ("Küche", "cp1252", "cp1252"),
    ],
)
def test_the_result_names_the_encoding_only_when_it_was_assumed(
    project: ProjectService,
    tmp_path: Path,
    name: str,
    encoding: str,
    offered: str | None,
) -> None:
    dialog = import_dialog(project)
    dialog.import_file(_table(tmp_path, f"{name};1/0/1\n", encoding))
    assert _names(project) == [name]
    assert dialog.code_page == offered
    assert dialog.sample == (name if offered else None)


def test_another_encoding_replaces_the_import(
    project: ProjectService, tmp_path: Path
) -> None:
    project.create_group_address("1/0/1", "Old")
    steps = _steps(project)
    dialog = import_dialog(project)
    dialog.import_file(_table(tmp_path, f"{_RUSSIAN};1/0/1\nX;1/0/2\n"))
    assert _names(project) == [_AS_1252, "X"]
    assert dialog.sample == _AS_1252
    for chosen in ("cp1250", "cp1251"):
        dialog.choose_code_page(chosen)
        assert dialog.code_page == chosen
        # The name before is the project's, not the one read with the encoding before.
        assert dialog.message == (
            "1 group address added, 1 updated.\n"
            "1 group address got another name:\n"
            f'1/0/1: "Old" -> "{_names(project)[0]}"'
        )
        assert _steps(project) == steps + 1
    assert _names(project) == [_RUSSIAN, "X"]
    project.undo()
    assert _names(project) == ["Old"]
    assert project.redo()
    assert _names(project) == [_RUSSIAN, "X"]


@pytest.mark.parametrize("change", ["edit", "undo", "undo and edit", "switch"])
def test_a_project_changed_since_stays_as_it_is(
    project: ProjectService, tmp_path: Path, change: str
) -> None:
    dialog = import_dialog(project)
    dialog.import_file(_table(tmp_path, f"{_RUSSIAN};1/0/1\n"))
    if change.startswith("undo"):
        project.undo()
    if change.endswith("edit"):
        project.create_group_address("1/0/9", "Mine")
    if change == "switch":
        project.new(tmp_path / "other.xknx")
    names, steps = _names(project), _steps(project)
    for _ in range(2):
        dialog.choose_code_page("cp1251")
        assert dialog.message == (
            "1 group address added, 0 updated.\n\n"
            + S.GA_IMPORT_FAILED.format(error=M.GA_IMPORT_CHANGED_SINCE)
        )
        assert (_names(project), _steps(project)) == (names, steps)
        assert (dialog.code_page, dialog.sample) == ("cp1252", _AS_1252)


def test_an_import_that_fails_the_second_time_leaves_the_first(
    project: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = import_dialog(project)
    path = _table(tmp_path, f"{_RUSSIAN};1/0/1\n")
    dialog.import_file(path)
    with monkeypatch.context() as patched:

        def refuse(*_args: object, **_kwargs: object) -> None:
            raise ValueError("refused")

        patched.setattr(project._svc, "import_group_addresses", refuse)  # pyright: ignore[reportPrivateUsage]
        dialog.choose_code_page("cp1251")
    assert dialog.message.endswith("refused")
    assert _names(project) == [_AS_1252]
    dialog.choose_code_page("cp1251")
    assert _names(project) == [_RUSSIAN]
    path.unlink()
    dialog.choose_code_page("cp1250")
    assert _names(project) == [_RUSSIAN]
    assert dialog.code_page == "cp1251"


def test_a_table_whose_headings_need_another_encoding(
    project: ProjectService, tmp_path: Path
) -> None:
    """Nothing is imported at first: the headings are known only in the right encoding."""
    with in_locale("ru"):
        heading = f"N;{M.GA_ADDRESS};{M.GA_CSV_NAME}\n"
    dialog = import_dialog(project)
    dialog.import_file(_table(tmp_path, f"{heading}1;1/0/1;{_RUSSIAN}\n"))
    assert _names(project) == []
    assert dialog.code_page == "cp1252"
    dialog.choose_code_page("cp1251")
    assert _names(project) == [_RUSSIAN]
    assert dialog.message.startswith("1 group address added, 0 updated.")
    dialog.choose_code_page("cp1251")
    assert _steps(project) == 1


def test_every_code_page_has_a_name_of_its_own() -> None:
    names = [code_page.ansi_code_page_text(page) for page in code_page.ANSI_CODE_PAGES]
    assert len(set(names)) == len(names) == 14
    assert names[0] == "Central European (Windows-1250)"


@pytest.mark.parametrize("name", ["cp1250", "1250", "Windows-1250", " CP1250 "])
def test_the_names_of_a_code_page(name: str) -> None:
    assert code_page.checked_code_page(name) == "cp1250"


@pytest.mark.parametrize("name", ["utf-8", "klingon", "cp0", "iso-8859-2"])
def test_an_unknown_encoding_is_refused(
    project: ProjectService, tmp_path: Path, name: str
) -> None:
    path = _table(tmp_path, f"{_RUSSIAN};1/0/1\n")
    with pytest.raises(ValueError, match="unknown encoding"):
        project.import_group_addresses(path, name)
    dest = tmp_path / "new.xknx"
    with pytest.raises(ValueError, match="unknown encoding"):
        project.import_ga_export(path, dest, encoding=name)
    assert _names(project) == [] and not dest.exists()
