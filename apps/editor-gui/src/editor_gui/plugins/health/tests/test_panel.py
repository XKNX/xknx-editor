"""The Health panel: a checkbox per kind of findings (errors, warnings, hints) counts them and
shows or hides them; the findings are grouped by their check, a large group starts closed; a
check can be hidden and shown again; "Export…" writes what the list shows."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.health import ui as health_ui
from editor_gui.plugins.health.strings import S
from editor_gui.plugins.health.ui import COLLAPSE_ABOVE, SEVERITY_ICON, HealthPanel
from editor_gui.strings import get_locale, set_locale
from xknxeditor.app.plugins.health.messages import S as M
from xknxeditor.app.plugins.health.service import (
    CHECK_DOWNLOAD_PENDING,
    CHECK_DUPLICATE_ADDRESS,
    CHECK_NO_ADDRESS,
    CHECK_NO_VALUE_SOURCE,
    CHECK_UNLINKED_OBJECTS,
    CHECKS,
    Finding,
    Severity,
    check_name,
)


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _Service:
    def __init__(self, findings: list[Finding]) -> None:
        self._findings = findings
        self.hidden: set[str] = set()
        self.exported: list[Finding] | None = None

    def findings(self, *, late: bool = False) -> list[Finding]:
        return self._findings

    def hidden_checks(self) -> frozenset[str]:
        return frozenset(self.hidden)

    def set_checks_hidden(self, checks: Iterable[str], hidden: bool) -> None:
        if hidden:
            self.hidden |= set(checks)
        else:
            self.hidden -= set(checks)

    def show_all_checks(self) -> None:
        self.hidden.clear()

    def export_csv(self, findings: Iterable[Finding]) -> str:
        self.exported = list(findings)
        return "".join(f"{f.message}\n" for f in self.exported)


_FINDINGS = [
    Finding(Severity.INFO, "com-object", "Hint A", 1, check=CHECK_UNLINKED_OBJECTS),
    Finding(Severity.WARNING, "address", "Warning A", 2, check=CHECK_NO_ADDRESS),
    Finding(Severity.WARNING, "address", "Warning B", 3, check=CHECK_NO_ADDRESS),
    Finding(Severity.ERROR, "address", "Error A", 4, check=CHECK_DUPLICATE_ADDRESS),
]


class _Drawn:
    """The texts, icons, group headers and rows the last frame drew, and where."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.texts: dict[str, imgui.ImVec2] = {}
        self.icons: list[str] = []
        self.rows: list[str] = []
        self.headers: dict[str, imgui.ImVec2] = {}
        self.disabled: list[str] = []
        text, colored, selectable = imgui.text, imgui.text_colored, imgui.selectable
        header, text_disabled = health_ui.collapsing_header, imgui.text_disabled

        def record_text(value: str) -> None:
            text(value)
            self.texts[value] = imgui.get_item_rect_min()

        def record_colored(color: imgui.ImVec4, value: str) -> None:
            colored(color, value)
            self.icons.append(value)

        def record_selectable(label: str, *args: Any) -> Any:
            self.rows.append(label.split("##")[0])
            return selectable(label, *args)

        def record_header(label: str, *args: Any) -> Any:
            opened = header(label, *args)
            self.headers[label.split("###")[0]] = imgui.get_item_rect_min()
            return opened

        def record_disabled(value: str) -> None:
            text_disabled(value)
            self.disabled.append(value)
            self.texts[value] = imgui.get_item_rect_min()

        monkeypatch.setattr(imgui, "text", record_text)
        monkeypatch.setattr(imgui, "text_colored", record_colored)
        monkeypatch.setattr(imgui, "selectable", record_selectable)
        monkeypatch.setattr(health_ui, "collapsing_header", record_header)
        monkeypatch.setattr(imgui, "text_disabled", record_disabled)

    def clear(self) -> None:
        self.texts.clear()
        self.icons.clear()
        self.rows.clear()
        self.headers.clear()
        self.disabled.clear()


def _frame(panel: HealthPanel, drawn: _Drawn) -> None:
    drawn.clear()
    imgui.new_frame()
    imgui.set_next_window_pos(imgui.ImVec2(0, 0))
    imgui.set_next_window_size(imgui.ImVec2(600, 400))
    imgui.begin("Health")
    panel.render()
    imgui.end()
    imgui.end_frame()


def _panel(
    findings: list[Finding],
    navigated: list[int] | None = None,
    marked: list[list[int]] | None = None,
) -> HealthPanel:
    log = navigated if navigated is not None else []
    marks = marked if marked is not None else []
    return HealthPanel(
        cast("Any", _Service(findings)),
        on_navigate=log.append,
        on_navigate_ga=log.append,
        is_open=lambda: True,
        on_mark_written=marks.append,
    )


def _service(panel: HealthPanel) -> _Service:
    return cast("_Service", panel._service)  # pyright: ignore[reportPrivateUsage]


def _click(
    panel: HealthPanel, drawn: _Drawn, at: imgui.ImVec2, button: int = 0
) -> None:
    io = imgui.get_io()
    io.add_mouse_pos_event(at.x + 4, at.y + 4)
    _frame(panel, drawn)
    io.add_mouse_button_event(button, True)
    _frame(panel, drawn)
    io.add_mouse_button_event(button, False)
    _frame(panel, drawn)


def test_every_kind_is_counted_and_the_groups_shown_errors_first(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    panel = _panel(_FINDINGS)
    _frame(panel, drawn)
    for label, count in (
        (S.HEALTH_KIND_ERRORS, 1),
        (S.HEALTH_KIND_WARNINGS, 2),
        (S.HEALTH_KIND_HINTS, 1),
    ):
        assert f"{label} ({count})" in drawn.texts
    assert list(drawn.headers) == [
        f"{M.CHECK_DUPLICATE_ADDRESS} (1)",
        f"{M.CHECK_NO_ADDRESS} (2)",
        f"{M.CHECK_UNLINKED_OBJECTS} (1)",
    ]
    assert drawn.rows == ["Error A", "Warning A", "Warning B", "Hint A"]
    # The filters' three icons, then each finding's.
    assert drawn.icons[3:] == [
        SEVERITY_ICON[Severity.ERROR],
        SEVERITY_ICON[Severity.WARNING],
        SEVERITY_ICON[Severity.WARNING],
        SEVERITY_ICON[Severity.INFO],
    ]


def test_a_click_on_a_kinds_text_hides_and_shows_it(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    panel = _panel(_FINDINGS)
    _frame(panel, drawn)
    _click(panel, drawn, drawn.texts[f"{S.HEALTH_KIND_WARNINGS} (2)"])
    assert Severity.WARNING not in panel.shown
    _frame(panel, drawn)
    assert drawn.rows == ["Error A", "Hint A"]
    # The count stays: it tells what is hidden.
    assert f"{S.HEALTH_KIND_WARNINGS} (2)" in drawn.texts


def test_with_every_kind_hidden_the_panel_says_so(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    panel = _panel(_FINDINGS)
    panel.shown.clear()
    _frame(panel, drawn)
    assert drawn.rows == []
    assert S.HEALTH_NONE_SHOWN in drawn.disabled


def test_without_findings_all_is_good(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    _frame(_panel([]), drawn)
    assert S.HEALTH_ALL_GOOD in drawn.disabled
    assert f"{S.HEALTH_KIND_ERRORS} (0)" in drawn.texts


def _pending(count: int) -> list[Finding]:
    return [
        Finding(
            Severity.WARNING,
            "download-pending",
            f"Device {i}",
            i,
            check=CHECK_DOWNLOAD_PENDING,
        )
        for i in range(count)
    ]


def test_a_large_group_starts_closed_and_opens_with_a_click(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    small = _FINDINGS[:1]
    panel = _panel([*small, *_pending(COLLAPSE_ABOVE + 1)])
    _frame(panel, drawn)
    header = f"{M.CHECK_DOWNLOAD_PENDING} ({COLLAPSE_ABOVE + 1})"
    assert header in drawn.headers
    # The small group is open, the large one closed.
    assert drawn.rows == ["Hint A"]
    _click(panel, drawn, drawn.headers[header])
    assert panel.open_groups == {CHECK_DOWNLOAD_PENDING: True}
    _frame(panel, drawn)
    # The warnings' group first.
    assert drawn.rows == [f"Device {i}" for i in range(COLLAPSE_ABOVE + 1)] + ["Hint A"]
    # A group of exactly the threshold starts open.
    panel = _panel(_pending(COLLAPSE_ABOVE))
    _frame(panel, drawn)
    assert len(drawn.rows) == COLLAPSE_ABOVE


def test_a_hidden_check_is_counted_and_shown_again_with_show_all(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    panel = _panel(_FINDINGS)
    _service(panel).hidden = {CHECK_NO_ADDRESS}
    _frame(panel, drawn)
    assert drawn.rows == ["Error A", "Hint A"]
    # The kinds count what the list can show.
    assert f"{S.HEALTH_KIND_WARNINGS} (0)" in drawn.texts
    assert S.HEALTH_CHECKS_HIDDEN(1).format(count=1) in drawn.disabled
    buttons: dict[str, imgui.ImVec2] = {}
    button = imgui.button

    def record_button(label: str, *args: Any) -> bool:
        pressed = button(label, *args)
        buttons[label.split("##")[0]] = imgui.get_item_rect_min()
        return pressed

    monkeypatch.setattr(imgui, "button", record_button)
    _frame(panel, drawn)
    _click(panel, drawn, buttons[S.HEALTH_SHOW_ALL])
    assert _service(panel).hidden == set()
    _frame(panel, drawn)
    assert drawn.rows == ["Error A", "Warning A", "Warning B", "Hint A"]


def test_shown_checks_has_a_checkbox_per_check(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    panel = _panel(_FINDINGS)
    labels: dict[str, imgui.ImVec2] = {}
    checkbox = imgui.checkbox

    def record_checkbox(label: str, value: bool) -> Any:
        result = checkbox(label, value)
        labels[label.split("##")[0]] = imgui.get_item_rect_min()
        return result

    monkeypatch.setattr(imgui, "checkbox", record_checkbox)
    _frame(panel, drawn)
    imgui.new_frame()
    imgui.begin("Health")
    imgui.open_popup("##health_checks_menu")
    imgui.end()
    imgui.end_frame()
    _frame(panel, drawn)
    for check in CHECKS:
        assert any(label.startswith(check_name(check)) for label in labels)
    entry = f"{M.CHECK_NO_ADDRESS} (2)"
    assert entry in labels
    _click(panel, drawn, labels[entry])
    assert _service(panel).hidden == {CHECK_NO_ADDRESS}


def test_a_no_value_source_row_marks_its_group_address(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    marked: list[list[int]] = []
    finding = Finding(
        Severity.WARNING,
        "group-address",
        "1/1/1 Light",
        ga_id=7,
        check=CHECK_NO_VALUE_SOURCE,
    )
    panel = _panel([finding], marked=marked)
    items: list[str] = []
    menu_item = imgui.menu_item_simple

    def record_item(label: str, *args: Any, **kwargs: Any) -> bool:
        # The first time the menu shows, "Mark as Written by Another Program" is chosen.
        chosen = label == S.HEALTH_MARK_WRITTEN and label not in items
        items.append(label)
        return menu_item(label, *args, **kwargs) or chosen

    monkeypatch.setattr(imgui, "menu_item_simple", record_item)
    _frame(panel, drawn)
    assert drawn.rows == ["1/1/1 Light"]
    # A right click (a long press on a touch screen) opens the row's menu.
    io = imgui.get_io()
    header = drawn.headers[f"{M.CHECK_NO_VALUE_SOURCE} (1)"]
    row = imgui.ImVec2(header.x + 40, header.y + imgui.get_frame_height() + 6)
    io.add_mouse_pos_event(row.x, row.y)
    _frame(panel, drawn)
    io.add_mouse_button_event(1, True)
    _frame(panel, drawn)
    io.add_mouse_button_event(1, False)
    _frame(panel, drawn)
    _frame(panel, drawn)
    assert S.HEALTH_GO_TO_GROUP_ADDRESS in items
    assert S.HEALTH_HIDE_CHECK in items
    assert marked == [[7]]


def test_export_writes_what_the_list_shows(
    context: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    drawn = _Drawn(monkeypatch)
    target = tmp_path / "health"

    class _Dialog:
        def ready(self, timeout: int = 0) -> bool:
            return True

        def kill(self) -> bool:
            return True

        def result(self) -> str:
            return str(target)

    monkeypatch.setattr(file_dialogs, "save_file", lambda *a, **k: _Dialog())
    panel = _panel(_FINDINGS)
    panel.shown.discard(Severity.INFO)
    _service(panel).hidden = {CHECK_DUPLICATE_ADDRESS}
    _frame(panel, drawn)
    panel.export(panel.visible(_FINDINGS))
    _frame(panel, drawn)
    written = tmp_path / "health.csv"
    # A byte order mark first, for spreadsheets.
    assert written.read_bytes().startswith(b"\xef\xbb\xbf")
    assert written.read_text(encoding="utf-8-sig") == "Warning A\nWarning B\n"
    assert panel.status == S.HEALTH_EXPORTED(2).format(count=2, path=str(written))
    assert not panel.status_error


def test_only_the_list_scrolls_the_checkboxes_stay_on_top(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    many = [
        Finding(Severity.WARNING, "address", f"Warning {i}", i, check=CHECK_NO_ADDRESS)
        for i in range(200)
    ]
    panel = _panel(many)
    panel.open_groups[CHECK_NO_ADDRESS] = True
    # How far the panel and its list scroll.
    scroll: dict[str, float] = {}
    end_child = imgui.end_child

    def record_end_child() -> None:
        scroll["list"] = imgui.get_scroll_max_y()
        end_child()

    monkeypatch.setattr(imgui, "end_child", record_end_child)

    def frame() -> None:
        drawn.clear()
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(600, 400))
        imgui.begin("Health")
        panel.render()
        scroll["panel"] = imgui.get_scroll_max_y()
        imgui.end()
        imgui.end_frame()

    # Two frames: a window knows how far it scrolls from the frame before.
    frame()
    frame()
    # The 200 rows run past the panel, yet the panel itself does not scroll: its list does.
    assert scroll["list"] > 0.0
    assert scroll["panel"] == 0.0
    # Only the rows in view are drawn.
    assert 0 < len(drawn.rows) < 200


def test_the_findings_are_grouped_again_only_when_something_changed(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    grouped: list[int] = []
    group_findings = health_ui.group_findings

    def counted(findings: Iterable[Finding]) -> list[Any]:
        found = list(findings)
        grouped.append(len(found))
        return group_findings(found)

    monkeypatch.setattr(health_ui, "group_findings", counted)
    panel = _panel(_FINDINGS)
    for _ in range(3):
        _frame(panel, drawn)
        assert drawn.rows == ["Error A", "Warning A", "Warning B", "Hint A"]
    assert grouped == [4]

    panel.shown.discard(Severity.INFO)
    _frame(panel, drawn)
    assert drawn.rows == ["Error A", "Warning A", "Warning B"]
    _service(panel).set_checks_hidden([CHECK_NO_ADDRESS], True)
    _frame(panel, drawn)
    assert drawn.rows == ["Error A"]
    # A hidden check does not count either.
    assert f"{S.HEALTH_KIND_WARNINGS} (0)" in drawn.texts
    panel.shown.add(Severity.INFO)
    _service(panel).show_all_checks()
    _frame(panel, drawn)
    assert drawn.rows == ["Error A", "Warning A", "Warning B", "Hint A"]
    assert f"{S.HEALTH_KIND_WARNINGS} (2)" in drawn.texts
    assert grouped == [4, 3, 1, 4]

    # An edit, or another project: as many findings, but others.
    _service(panel)._findings = [  # pyright: ignore[reportPrivateUsage]
        Finding(Severity.ERROR, "address", f"New {i}", i, check=CHECK_NO_ADDRESS)
        for i in range(4)
    ]
    _frame(panel, drawn)
    assert drawn.rows == [f"New {i}" for i in range(4)]
    assert f"{S.HEALTH_KIND_ERRORS} (4)" in drawn.texts
    assert f"{S.HEALTH_KIND_WARNINGS} (0)" in drawn.texts


def test_the_group_names_follow_the_language(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = _Drawn(monkeypatch)
    panel = _panel(_FINDINGS)
    before = get_locale()
    try:
        set_locale("en")
        _frame(panel, drawn)
        english = list(drawn.headers)
        assert f"{check_name(CHECK_NO_ADDRESS)} (2)" in english
        # The findings stay the same while the project rebuilds its devices in the background.
        set_locale("de")
        _frame(panel, drawn)
        assert f"{check_name(CHECK_NO_ADDRESS)} (2)" in drawn.headers
        assert list(drawn.headers) != english
    finally:
        set_locale(before)
