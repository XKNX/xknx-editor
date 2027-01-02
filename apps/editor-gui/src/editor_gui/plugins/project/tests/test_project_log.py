"""The Project Log filters and sorts its (possibly thousands of) rows only when the log, the filter or
the sorting changes, not every frame."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.application_change_support import _setup
from editor_gui.plugins.project.ui import project_log
from editor_gui.plugins.project.ui.project_log import ProjectLogPanel, _trace_assembly
from xknxeditor.app.plugins.project.service import ProjectTrace
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.proj import KeyExtractionError, reset_trace_key, set_trace_key
from xknxeditor.proj.models import ProjectTrace as StoredTrace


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


def test_the_log_is_read_once_while_a_project_is_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Edits do not touch the log, which can have many thousands of entries."""
    _cat, proj, _db = _setup(tmp_path)
    assert proj._pid is not None
    session = proj._svc._state(proj._pid).session
    session.add(
        StoredTrace(project_id=proj._pid, date="2026-01-01", user_name="u", comment="c")
    )
    session.commit()
    reads: list[str] = []
    read = proj._svc.project_traces

    def counted(project_id: str) -> Any:
        reads.append(project_id)
        return read(project_id)

    monkeypatch.setattr(proj._svc, "project_traces", counted)
    traces = proj.get_project_traces()
    assert [t.comment for t in traces] == ["c"]
    revision = proj.revision
    proj.set_project_name("Renamed")
    proj.undo()
    assert proj.revision != revision
    assert proj.get_project_traces() is traces
    assert proj.has_project_log() is True
    assert len(reads) == 1
    # A key installed meanwhile decrypts the comments: they are read again.
    set_trace_key(bytes(32), bytes(16), "marker")
    try:
        assert proj.get_project_traces() is not traces
    finally:
        reset_trace_key()
    assert len(reads) == 2
    # A project opened later shows its own log.
    proj.close()
    assert proj.get_project_traces() == []
    proj.new(tmp_path / "other.xknx")
    assert proj.has_project_log() is False
    proj.close()


def test_the_assembly_among_the_files_chosen() -> None:
    # In the browser, the assembly comes with log4net.dll, in either order.
    assert (
        _trace_assembly(["/files/log4net.dll", "/files/Knx.Ets.Common.dll"])
        == "/files/Knx.Ets.Common.dll"
    )
    assert _trace_assembly(["/files/knx.ets.common.dll"]) == "/files/knx.ets.common.dll"
    assert _trace_assembly(["/files/other.dll"]) == "/files/other.dll"


def test_the_date_is_shown_in_local_time_in_the_regional_formats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import datetime

    from xknxeditor.app import local_time
    from xknxeditor.app.regional import RegionalFormat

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


def test_entries_of_one_second_are_in_their_order() -> None:
    """The fraction of a second is written without trailing zeros."""
    dates = [f"2026-01-01T10:00:0{end}" for end in ("0Z", "0.25Z", "0.5Z", "1Z")]
    traces = [_trace(date, "anna", "") for date in (dates[i] for i in (2, 0, 3, 1))]
    panel = ProjectLogPanel(lambda: traces)
    panel._sort_desc = False
    assert [t.date for t in panel._rows(traces, "")] == dates


def test_encrypted_comments_are_named_sorted_and_filtered_as_shown(
    log_text: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    traces = [
        ProjectTrace("2026-01-01", "anna", "c2VjcmV0", encrypted=True),
        ProjectTrace("2026-01-02", "ben", "zzz", comment_plain="Zone added"),
        ProjectTrace("2026-01-03", "carl", "Added by hand"),
    ]
    disabled: list[str] = []
    draw = imgui.text_disabled

    def record(text: str) -> None:
        disabled.append(text)
        draw(text)

    monkeypatch.setattr(imgui, "text_disabled", record)
    panel = ProjectLogPanel(lambda: traces)
    _draw_log(panel)
    assert disabled == [S.PROJECT_LOG_ENCRYPTED_COMMENT]
    assert "c2VjcmV0" not in log_text
    panel._sort_key, panel._sort_desc = 2, False
    shown = [panel._display(t) for t in panel._rows(traces, "")]
    assert shown == sorted(shown, key=str.lower)
    needle = S.PROJECT_LOG_ENCRYPTED_COMMENT.lower()
    assert panel._rows(traces, needle) == traces[:1]
    # Not what is stored: nobody sees that.
    assert panel._rows(traces, "c2vj") == []
    assert panel._rows(traces, "zzz") == []


def test_a_comment_with_line_breaks_is_one_line_and_whole_in_the_tooltip(
    log_text: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """All rows have the same height: the table works out from one row where the others are."""
    comment = "Kitchen:\r\n  new sensor\nHall: " + "x" * 5000
    traces = [_trace(f"2026-01-0{day}", "anna", comment) for day in (1, 2, 3)]
    tops: list[float] = []
    draw = imgui.text_unformatted

    def record(text: str) -> None:
        draw(text)
        if imgui.table_get_column_index() == 2:
            tops.append(imgui.get_item_rect_min().y)

    monkeypatch.setattr(imgui, "text_unformatted", record)
    tooltips: list[str] = []
    monkeypatch.setattr(project_log, "wrapped_tooltip", tooltips.append)
    monkeypatch.setattr(imgui, "is_item_hovered", lambda *_: True)
    _draw_log(ProjectLogPanel(lambda: traces))
    row = log_text[2]
    assert row.startswith("Kitchen: new sensor Hall: xxx") and row.endswith("…")
    assert len(row) < 1100
    assert tops[2] - tops[1] == tops[1] - tops[0]
    assert tooltips == [comment] * 3


def test_only_the_entries_in_view_are_drawn(log_text: list[str]) -> None:
    traces = [_trace(f"2026-01-01T{i:06}", "anna", f"c{i}") for i in range(100_000)]
    panel = ProjectLogPanel(lambda: traces)
    for _ in range(2):
        log_text.clear()
        _draw_log(panel)
    assert 5 < len(log_text) // 3 < 60
    assert log_text[2] == "c99999"


@pytest.fixture
def extraction(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The key extraction without the tools and the files it needs; ``answer`` is what comes out,
    ``saved`` the keys stored, ``asked`` the assemblies read. It waits for ``go``, and ``busy``
    tells whether the last frame showed it running."""
    state = SimpleNamespace(
        answer=None,
        saved=[],
        asked=[],
        chosen=["/x/common.dll"],
        go=threading.Event(),
        busy=False,
    )
    state.go.set()

    def extract(path: str, *, build_dir: Path) -> tuple[bytes, bytes, str]:
        state.asked.append(path)
        assert state.go.wait(60)
        if isinstance(state.answer, Exception):
            raise state.answer
        return state.answer

    def dialog(*_args: object) -> SimpleNamespace:
        return SimpleNamespace(ready=lambda: True, result=lambda: state.chosen)

    monkeypatch.setattr(project_log, "trace_key_available", lambda: bool(state.saved))
    monkeypatch.setattr(project_log, "extraction_backend", lambda: "tool")
    monkeypatch.setattr(project_log, "default_trace_dll_path", lambda: "")
    monkeypatch.setattr(project_log.file_dialogs, "open_file", dialog)
    monkeypatch.setattr(project_log, "extract_trace_key", extract)
    draw_disabled = imgui.text_disabled

    def text_disabled(text: str) -> None:
        state.busy = state.busy or text == S.PROJECT_LOG_EXTRACTING
        draw_disabled(text)

    monkeypatch.setattr(imgui, "text_disabled", text_disabled)
    monkeypatch.setattr(
        project_log.trace_key, "save_key", lambda *key: state.saved.append(key)
    )
    return state


def _extracted(panel: ProjectLogPanel, extraction: SimpleNamespace) -> None:
    """Draw until the chosen assembly is read and what came out is shown."""

    def frame() -> None:
        extraction.busy = False
        _draw_log(panel)

    frame()
    wait_until(lambda: not extraction.busy, "the end of the extraction", step=frame)


def test_an_extracted_key_is_stored_and_its_button_goes(
    log_text: list[str], extraction: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(project_log, "trace_key_available", lambda: False)
    extraction.answer = (b"key", b"iv", "marker")
    pressed = [True]
    buttons: list[str] = []

    def button(label: str, *_size: object) -> bool:
        if label.startswith("#"):
            return False  # the "x" of the filter
        buttons.append(label)
        return bool(pressed) and pressed.pop()

    monkeypatch.setattr(imgui, "button", button)
    panel = ProjectLogPanel(_traces)
    _draw_log(panel)
    assert buttons == [S.PROJECT_LOG_EXTRACT]
    buttons.clear()
    extraction.go.clear()
    _draw_log(panel)
    assert extraction.busy and buttons == []  # no second one meanwhile
    assert extraction.saved == []
    extraction.go.set()
    _extracted(panel, extraction)
    assert extraction.asked == ["/x/common.dll"]
    assert extraction.saved == [(b"key", b"iv", "marker")]
    assert buttons[-1] == S.PROJECT_LOG_EXTRACT
    monkeypatch.setattr(project_log, "trace_key_available", lambda: True)
    buttons.clear()
    _draw_log(panel)
    assert buttons == []


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (KeyExtractionError("no key inside"), "KeyExtractionError: no key inside"),
        (TimeoutError(), "TimeoutError"),
        (
            KeyExtractionError(
                "extractor failed: System.IO.FileNotFoundException: Could not load file or "
                "assembly 'log4net, Version=3.0.3.0'"
            ),
            S.PROJECT_LOG_NEEDS_LOG4NET,
        ),
    ],
    ids=["text", "no text", "without log4net"],
)
def test_a_failed_extraction_is_told_and_can_be_repeated(
    log_text: list[str],
    extraction: SimpleNamespace,
    error: Exception,
    text: str,
) -> None:
    extraction.answer = error
    panel = ProjectLogPanel(_traces)
    panel._begin_extract()
    _extracted(panel, extraction)
    assert panel._error == text
    extraction.answer = (b"key", b"iv", "marker")
    panel._begin_extract()
    _extracted(panel, extraction)
    assert panel._error is None
    assert len(extraction.saved) == 1


def test_a_canceled_file_dialog_starts_nothing(
    log_text: list[str], extraction: SimpleNamespace
) -> None:
    extraction.chosen = []
    panel = ProjectLogPanel(_traces)
    panel._begin_extract()
    _extracted(panel, extraction)
    assert extraction.asked == []
    assert not panel._files.waiting()
