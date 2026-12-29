"""File > Export Group Addresses as CSV says how much of the text the format cannot hold."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S, in_locale
from editor_gui.widgets.tests._tree_input import input_context
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.ga_export import read_ga_export


@pytest.fixture
def log() -> LogService:
    return LogService()


@pytest.fixture
def project(tmp_path: Path, log: LogService) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(log, "project"))
    service.new(tmp_path / "p.xknx")
    yield service
    service.close()


def _export(project: ProjectService, dest: Path, file_format: str) -> Any:
    app = SimpleNamespace(
        _project_service=project,
        _log=project._log,  # pyright: ignore[reportPrivateUsage]
        _catalog_service=project._catalog,
        _ga_export_options={
            "format": file_format,
            "csv_layout": "3/1",
            "csv_separator": "tab",
            "csv_header": False,
        },
        _last_export_path=None,
        done=[],
        warned=[],
    )
    app._flash_toast = app.done.append
    app._warn_toast = app.warned.append
    KnxGuiApp._do_export_ga_export(app, str(dest), project.download_generation)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage]
    return app


def test_the_csv_export_warns_about_lost_characters(
    project: ProjectService, log: LogService, tmp_path: Path
) -> None:
    project.create_group_address("1/0/1", "Światło")
    project.create_group_address("1/0/2", "Освещение")
    project.create_group_address("1/0/3", "Küche")
    main_group = project.get_group_range_tree()[0]
    project.rename_group_range(main_group.id, "Φώτα")

    app = _export(project, tmp_path / "ga.csv", "csv")

    assert app.done == [S.GA_EXPORT_OK(3).format(count=3)]
    (warning,) = app.warned
    assert S.GA_EXPORT_LOSSY_ADDRESSES(2).format(count=2) in warning
    assert S.GA_EXPORT_LOSSY_GROUPS(1).format(count=1) in warning
    assert "XML" in warning
    # In the log too, without a second toast of the same.
    (record,) = [r for r in log.get_records() if r.level == "warning"]
    assert record.payload["addresses"] == "2"
    assert log_toast(record.level, record.plugin, record.event, record.payload) is None


@pytest.mark.parametrize("name", ["Φώτα", "Küche"])
def test_the_xml_export_does_not_warn(
    project: ProjectService, tmp_path: Path, name: str
) -> None:
    project.create_group_address("1/0/1", name)
    app = _export(project, tmp_path / "ga.xml", "xml")
    assert app.done == [S.GA_EXPORT_OK(1).format(count=1)]
    assert app.warned == []
    assert name in (tmp_path / "ga.xml").read_text(encoding="utf-8")


def test_a_csv_export_that_holds_all_texts_does_not_warn(
    project: ProjectService, tmp_path: Path
) -> None:
    project.create_group_address("1/0/1", "Küche 5 €")
    app = _export(project, tmp_path / "ga.csv", "csv")
    assert app.done and app.warned == []


def test_only_what_is_affected_is_named(
    project: ProjectService, tmp_path: Path
) -> None:
    project.create_group_address("1/0/1", "Φώτα")
    app = _export(project, tmp_path / "ga.csv", "csv")
    (warning,) = app.warned
    assert S.GA_EXPORT_LOSSY_ADDRESSES(1).format(count=1) in warning
    assert S.GA_EXPORT_LOSSY_GROUPS(0).format(count=0) not in warning


def test_every_csv_format_fits_in_the_dialog() -> None:
    """In French the last one is wider than the dialog."""
    app = SimpleNamespace(
        _project_service=SimpleNamespace(download_generation=1),
        _ga_export_options_session=1,
        _ga_export_options_requested=True,
        _ga_export_options={
            "format": "csv",
            "csv_layout": "3/1",
            "csv_header": False,
            "csv_separator": "tab",
        },
    )
    with input_context(), in_locale("fr"):
        for _ in range(4):
            imgui.new_frame()
            assert imgui.calc_text_size(S.GA_EXPORT_CSV_3_3).x > 520
            KnxGuiApp._render_ga_export_options_modal(cast(Any, app))
            imgui.end_frame()
        (dialog,) = [
            w
            for w in imgui.get_current_context().windows
            if w.name.startswith(S.GA_EXPORT_OPTIONS_TITLE)
        ]
        assert dialog.size.x == 520
        assert dialog.content_size.x + 2 * dialog.window_padding.x <= dialog.size.x


def test_the_xml_export_names_the_texts_with_control_characters(
    project: ProjectService, tmp_path: Path
) -> None:
    project.create_group_address("1/0/1", "Licht\x0bKüche")
    for number in range(2, 8):
        project.create_group_address(f"1/0/{number}", f"\x0b{number}")
    app = _export(project, tmp_path / "ga.xml", "xml")
    assert app.done == [S.GA_EXPORT_OK(7).format(count=7)]
    assert app.warned == [
        f'{S.EXPORT_CLEANED_TEXTS} "Licht Küche", "2", "3", "4", "5", …'
    ]
    names = [a.name for a in read_ga_export(tmp_path / "ga.xml").addresses]
    assert names == ["Licht Küche", *"234567"]
