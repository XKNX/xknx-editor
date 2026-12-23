"""The Project Log filters and sorts its (possibly thousands of) rows only when the log, the filter or
the sorting changes, not every frame."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.service import ProjectTrace
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import project_log
from editor_gui.plugins.project.ui.project_log import ProjectLogPanel, _trace_assembly
from xknxeditor.proj import KeyExtractionError


def _trace(date: str, user: str, comment: str) -> ProjectTrace:
    return ProjectTrace(date=date, user_name=user, comment=comment, comment_plain=None)


def _traces() -> list[ProjectTrace]:
    return [
        _trace("2026-01-02", "anna", "Programmed"),
        _trace("2026-01-03", "ben", "Exported"),
        _trace("2026-01-01", "anna", "Created"),
    ]


def test_rows_newest_first_and_filtered() -> None:
    panel = ProjectLogPanel(_traces)
    traces = _traces()
    assert [t.date for t in panel._rows(traces, "")] == [
        "2026-01-03",
        "2026-01-02",
        "2026-01-01",
    ]
    assert [t.comment for t in panel._rows(traces, "anna")] == ["Programmed", "Created"]


def test_rows_worked_out_again_only_on_a_change() -> None:
    panel = ProjectLogPanel(_traces)
    traces = _traces()
    rows = panel._rows(traces, "")
    assert panel._rows(traces, "") is rows
    panel._sort_desc = False
    assert [t.date for t in panel._rows(traces, "")] == [
        "2026-01-01",
        "2026-01-02",
        "2026-01-03",
    ]
    # Another log (read again after a change in the project) is shown.
    again = [*traces, _trace("2026-01-04", "carl", "Renamed")]
    assert len(panel._rows(again, "")) == 4


def test_the_assembly_among_the_files_chosen() -> None:
    # In the browser, the assembly comes with log4net.dll, in either order.
    assert (
        _trace_assembly(["/files/log4net.dll", "/files/Knx.Ets.Common.dll"])
        == "/files/Knx.Ets.Common.dll"
    )
    assert _trace_assembly(["/files/knx.ets.common.dll"]) == "/files/knx.ets.common.dll"
    assert _trace_assembly(["/files/other.dll"]) == "/files/other.dll"


def test_a_missing_log4net_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    def extract(path: str) -> tuple[bytes, bytes, str]:
        raise KeyExtractionError(
            "extractor failed: System.IO.FileNotFoundException: Could not load file or "
            "assembly 'log4net, Version=3.0.3.0'"
        )

    monkeypatch.setattr(project_log, "extract_trace_key", extract)
    monkeypatch.setattr(project_log.threading, "Thread", _Inline)
    panel = ProjectLogPanel(_traces)
    panel._start_extraction("/files/Knx.Ets.Common.dll")
    assert panel._result_error == S.PROJECT_LOG_NEEDS_LOG4NET


class _Inline:
    """A thread that runs its work at once."""

    def __init__(self, target, daemon: bool) -> None:
        self._target = target

    def start(self) -> None:
        self._target()


def test_the_date_is_shown_in_local_time_in_the_regional_formats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import datetime

    from editor_gui import local_time
    from editor_gui.regional import RegionalFormat

    regional = RegionalFormat(short_date="dd.MM.yyyy", long_time="HH:mm:ss")
    monkeypatch.setattr(local_time, "regional_format", lambda: regional)
    stored = "2026-01-24T11:38:26.8111136Z"
    trace = _trace(stored, "anna", "Programmed")
    panel = ProjectLogPanel(lambda: [trace])
    moment = datetime.datetime(
        2026, 1, 24, 11, 38, 26, tzinfo=datetime.UTC
    ).astimezone()
    shown = panel._date(trace)
    assert shown == f"{moment:%d.%m.%Y %H:%M:%S}"
    assert "T" not in shown and "Z" not in shown
    # The filter finds what the column shows.
    assert panel._rows([trace], f"{moment:%d.%m.%Y}") == [trace]


@pytest.fixture
def log_text(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(900, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    monkeypatch.setattr(project_log, "trace_key_available", lambda: True)
    shown: list[str] = []
    draw = imgui.text_unformatted

    def record(text: str) -> None:
        shown.append(text)
        draw(text)

    monkeypatch.setattr(imgui, "text_unformatted", record)
    try:
        yield shown
    finally:
        imgui.destroy_context(ctx)


def _draw_log(panel: ProjectLogPanel) -> None:
    imgui.new_frame()
    imgui.set_next_window_size(imgui.ImVec2(850, 550))
    imgui.begin("Log")
    panel.render()
    imgui.end()
    imgui.end_frame()


def test_blank_readable_comment_shows_placeholder(log_text: list[str]) -> None:
    trace = ProjectTrace("2026-01-02", "anna", "stored", comment_plain="")
    _draw_log(ProjectLogPanel(lambda: [trace]))
    assert log_text[-2:] == ["anna", "-"]


def test_log_header_sort_and_filter_use_visible_comments(
    log_text: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    traces = [
        ProjectTrace("2026-01-01", "Ben", "zz", comment_plain="Added"),
        ProjectTrace("2026-01-02", "anna", "aa", comment_plain="saved"),
    ]
    panel = ProjectLogPanel(lambda: traces)
    _draw_log(panel)
    assert log_text[1::3] == ["anna", "Ben"]

    column = SimpleNamespace(
        column_index=1, get_sort_direction=lambda: imgui.SortDirection.descending
    )
    specs = SimpleNamespace(specs_count=1, get_specs=lambda i: column)
    monkeypatch.setattr(imgui, "table_get_sort_specs", lambda: specs)
    log_text.clear()
    _draw_log(panel)
    assert log_text[1::3] == ["Ben", "anna"]

    column.column_index = 2
    log_text.clear()
    _draw_log(panel)
    assert log_text[2::3] == ["saved", "Added"]

    monkeypatch.setattr(project_log, "filter_box", lambda *args: "  ADD  ")
    log_text.clear()
    _draw_log(panel)
    assert log_text[1:] == ["Ben", "Added"]


def test_empty_log_and_unavailable_backend(
    log_text: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(project_log, "trace_key_available", lambda: False)
    monkeypatch.setattr(project_log, "extraction_backend", lambda: None)
    monkeypatch.setattr(imgui, "text_disabled", log_text.append)
    monkeypatch.setattr(
        imgui, "text_colored", lambda color, text: log_text.append(text)
    )
    _draw_log(ProjectLogPanel(list))
    assert S.PROJECT_LOG_EMPTY in log_text
    assert S.PROJECT_LOG_NO_BACKEND in log_text
