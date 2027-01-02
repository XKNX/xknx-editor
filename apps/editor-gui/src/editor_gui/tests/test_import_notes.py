"""The window after an import or export names what the editor could not take over from the original
file, and does not say all is well when whole parts are missing."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.app import project_import
from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.project.ui import project_info
from editor_gui.plugins.project.ui.project_info import ProjectInfoPanel
from editor_gui.strings import S
from editor_gui.widgets.strings import S as WIDGET_S
from xknxeditor.app.import_note_texts import (
    note_text,
    notes_as_text,
    notes_data,
    notes_intro,
    notes_title,
)
from xknxeditor.proj.core.import_notes import (
    DAMAGED_PRODUCT_FILES,
    DIFFERENT_COUNTS,
    IP_CONFIG,
    MISSING_FUNCTION_ADDRESSES,
    MISSING_LINK_ADDRESSES,
    MULTI_SEGMENT,
    MULTIPLE_INSTALLATIONS,
    NEWER_PRODUCT_SCHEMA,
    NEWER_PROJECT_SCHEMA,
    NEWEST_SCHEMA,
    SKIPPED_INSTALLATIONS,
    UNKNOWN_SPACE_TYPES,
    UNUSABLE_CERTIFICATES,
    ImportLoss,
)

_DETAIL = ImportLoss(IP_CONFIG, 2)
_MISSING = [
    ImportLoss(NEWER_PROJECT_SCHEMA, 1, "99"),
    ImportLoss(NEWER_PRODUCT_SCHEMA, 3, "99"),
    ImportLoss(SKIPPED_INSTALLATIONS, 1, "1.xml"),
]


def test_a_newer_project_names_both_formats() -> None:
    text = note_text(_MISSING[0])
    assert "project format 99" in text
    assert f"in format {NEWEST_SCHEMA}" in text


def test_newer_product_data_names_what_to_do() -> None:
    text = note_text(_MISSING[1])
    assert "format 99" in text
    assert ".knxprod" in text


def test_skipped_installations_are_counted_and_named() -> None:
    one = note_text(_MISSING[2])
    assert one.startswith("1 more installation of")
    assert "(1.xml)" in one
    two = note_text(ImportLoss(SKIPPED_INSTALLATIONS, 2, "1.xml, 2.xml"))
    assert two.startswith("2 more installations of")
    assert "(1.xml, 2.xml)" in two
    assert "combined" not in one + two


def test_the_other_notes() -> None:
    assert note_text(ImportLoss(MULTIPLE_INSTALLATIONS, 2)).startswith(
        "The original file had 2 installations."
    )
    assert note_text(ImportLoss(IP_CONFIG, 1, "1.1.1")).endswith("For example: 1.1.1")
    # One a later version of the editor stored.
    assert note_text(ImportLoss("from_the_future", 4)) == "from_the_future (4)"


@pytest.mark.parametrize("missing", _MISSING, ids=lambda note: note.code)
def test_the_title_and_intro_say_when_parts_are_missing(missing: ImportLoss) -> None:
    notes = [_DETAIL, missing]
    assert notes_title(notes) == S.IMPORT_NOTES_TITLE_MISSING
    assert notes_intro(notes, exported=False) == S.IMPORT_NOTES_INTRO_IMPORT_MISSING
    assert notes_intro(notes, exported=True) == S.IMPORT_NOTES_INTRO_EXPORT_MISSING


def test_the_title_and_intro_with_details_only() -> None:
    assert notes_title([_DETAIL]) == S.IMPORT_NOTES_TITLE
    assert notes_intro([_DETAIL], exported=False) == S.IMPORT_NOTES_INTRO_IMPORT
    assert notes_intro([_DETAIL], exported=True) == S.IMPORT_NOTES_INTRO_EXPORT


def test_segments_missing_in_an_export_are_told_without_an_intro() -> None:
    """They are no details of an imported file the editor does not use."""
    segments = ImportLoss(MULTI_SEGMENT, 2)
    assert notes_title([segments]) == S.IMPORT_NOTES_TITLE
    assert notes_intro([segments], exported=True) == ""
    assert notes_intro([_DETAIL, segments], exported=True) == (
        S.IMPORT_NOTES_INTRO_EXPORT
    )
    assert note_text(segments).startswith("2 lines have several segments. ETS 5 ")
    assert note_text(ImportLoss(MULTI_SEGMENT, 1)).startswith("1 line has several ")


def test_the_data_for_mcp_has_the_text() -> None:
    assert notes_data([_MISSING[2]]) == [
        {
            "code": "skipped_installations",
            "count": 1,
            "detail": "1.xml",
            "message": note_text(_MISSING[2]),
        }
    ]


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("notes", [_MISSING, [_DETAIL]], ids=["missing", "details"])
def test_the_window_after_an_import(
    monkeypatch: pytest.MonkeyPatch, notes: list[ImportLoss]
) -> None:
    app: Any = SimpleNamespace(
        _import_thread=SimpleNamespace(is_alive=lambda: False, name="import"),
        _log=SimpleNamespace(debug=lambda *_args, **_kwargs: None),
        _import_needs_project_password=False,
        _import_needs_password=False,
        _clear_import_prompt=lambda: None,
        _end_import_at_exit=lambda: None,
        _import_notes=notes,
        _import_notes_requested=False,
    )
    KnxGuiApp._poll_import(app)
    texts: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", texts.append)
    for _ in range(3):
        texts.clear()
        imgui.new_frame()
        KnxGuiApp._render_import_notes_modal(app)
        is_open = imgui.is_popup_open(notes_title(notes))
        imgui.end_frame()
        assert is_open
    assert texts == [notes_intro(notes, exported=False), *map(note_text, notes)]


def _all_as_text(notes: list[ImportLoss]) -> str:
    lines = [f"- {note_text(note)}" for note in notes]
    return "\n".join([notes_intro(notes, exported=False), "", *lines])


def test_the_notes_as_plain_text() -> None:
    notes = [_DETAIL, *_MISSING]
    intro = notes_intro(notes, exported=False)
    assert notes_as_text(notes, intro) == _all_as_text(notes)
    assert notes_as_text([_DETAIL], "") == f"- {note_text(_DETAIL)}"


def _frame(draw: Callable[[], None]) -> None:
    imgui.new_frame()
    draw()
    imgui.end_frame()


@pytest.mark.usefixtures("context")
def test_copy_all_in_the_window_after_an_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app: Any = SimpleNamespace(
        _import_notes=_MISSING,
        _import_notes_intro=notes_intro(_MISSING, exported=False),
        _import_notes_requested=True,
    )
    copied: list[str] = []
    clicked: list[int | None] = [None]
    shown: list[tuple[str, ...]] = []

    def buttons(*labels: str) -> int | None:
        shown.append(labels)
        return clicked[0]

    monkeypatch.setattr(imgui, "set_clipboard_text", copied.append)
    monkeypatch.setattr(project_import, "dialog_buttons", buttons)
    is_open: list[bool] = []

    def draw() -> None:
        KnxGuiApp._render_import_notes_modal(app)
        is_open.append(imgui.is_popup_open(notes_title(_MISSING)))

    for answer in (None, 0, None, 1, None):
        clicked[0] = answer
        _frame(draw)
    assert shown[0] == (WIDGET_S.COPY_ALL, S.IMPORT_NOTES_CLOSE)
    assert copied == [_all_as_text(_MISSING)]
    # Copying leaves it open.
    assert is_open[2] and not is_open[-1]


@pytest.mark.usefixtures("context")
def test_copy_all_in_project_info(monkeypatch: pytest.MonkeyPatch) -> None:
    copied: list[str] = []
    monkeypatch.setattr(imgui, "set_clipboard_text", copied.append)
    monkeypatch.setattr(
        project_info.imgui, "button", lambda label: label.startswith(WIDGET_S.COPY_ALL)
    )
    info: Any = SimpleNamespace(import_notes=_MISSING)
    _frame(lambda: ProjectInfoPanel._render_import_notes(info))
    assert copied == [_all_as_text(_MISSING)]
    info.import_notes = []
    _frame(lambda: ProjectInfoPanel._render_import_notes(info))
    assert len(copied) == 1


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("width", [320, 1000])
def test_long_notes_wrap(monkeypatch: pytest.MonkeyPatch, width: int) -> None:
    imgui.get_io().display_size = imgui.ImVec2(width, 800)
    long = "1.1.1 A long name of a device, " * 12 + "W" * 200
    notes = [ImportLoss(IP_CONFIG, 1, long)]
    beyond: list[str] = []
    heights: list[float] = []
    draw = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        draw(text)
        found = imgui.internal.get_current_window()
        if imgui.get_item_rect_max().x > found.work_rect.max.x + 1:
            beyond.append(text)
        heights.append(imgui.get_item_rect_size().y)

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    app: Any = SimpleNamespace(
        _import_notes=notes, _import_notes_intro="", _import_notes_requested=True
    )
    info: Any = SimpleNamespace(import_notes=notes)

    def panel() -> None:
        imgui.set_next_window_size(imgui.ImVec2(width - 20, 400))
        imgui.begin("Project Info")
        ProjectInfoPanel._render_import_notes(info)
        imgui.end()

    for render in (lambda: KnxGuiApp._render_import_notes_modal(app), panel):
        for _ in range(5):
            beyond.clear()
            heights.clear()
            _frame(render)
        assert beyond == []
        assert max(heights) > 2 * imgui.get_font_size()


def test_functions_without_an_address_are_counted_and_named() -> None:
    one = ImportLoss(MISSING_FUNCTION_ADDRESSES, 1, "Hall / Light (GA-99)")
    assert note_text(one).startswith("1 function refers to")
    assert note_text(one).endswith("without them: Hall / Light (GA-99)")
    two = ImportLoss(MISSING_FUNCTION_ADDRESSES, 2, "Light (GA-98), Fan (GA-99)")
    assert note_text(two).startswith("2 functions refer to")
    assert note_text(two).endswith(": Light (GA-98), Fan (GA-99)")
    assert notes_title([one]) == S.IMPORT_NOTES_TITLE_MISSING


def test_building_parts_of_an_unknown_type_are_counted_and_named() -> None:
    one = ImportLoss(UNKNOWN_SPACE_TYPES, 1, "Garden (Pool)")
    assert note_text(one).startswith("1 building part has")
    assert note_text(one).endswith("a general building part: Garden (Pool)")
    two = ImportLoss(UNKNOWN_SPACE_TYPES, 2, "Garden (Pool), Shed")
    assert note_text(two).startswith("2 building parts have")
    assert note_text(two).endswith(": Garden (Pool), Shed")
    # Nothing of the building part is missing.
    assert notes_title([one]) == S.IMPORT_NOTES_TITLE


def test_device_certificates_that_cannot_be_used_are_counted_and_named() -> None:
    one = ImportLoss(UNUSABLE_CERTIFICATES, 1, "00FA:12345678")
    assert note_text(one).startswith("1 device certificate of")
    assert "its serial number or key is not valid: 00FA:12345678." in note_text(one)
    two = ImportLoss(UNUSABLE_CERTIFICATES, 2, "00FA:12345678, ?")
    assert note_text(two).startswith("2 device certificates of")
    assert "are not valid: 00FA:12345678, ?." in note_text(two)
    # The project keeps them as they are.
    assert notes_title([one]) == S.IMPORT_NOTES_TITLE


def test_group_objects_without_some_links_are_counted_and_named() -> None:
    one = ImportLoss(MISSING_LINK_ADDRESSES, 1, "1.1.1 / 4 Wind (GA-9)")
    assert note_text(one) == (
        "1 group object is linked to group addresses that are not in the project. "
        "These links were left out: 1.1.1 / 4 Wind (GA-9)"
    )
    many = ImportLoss(MISSING_LINK_ADDRESSES, 12, "A (GA-8), B (GA-9)", more=10)
    assert note_text(many).startswith("12 group objects are linked to")
    assert note_text(many).endswith(": A (GA-8), B (GA-9) and 10 more")
    assert notes_title([one]) == S.IMPORT_NOTES_TITLE_MISSING


def test_damaged_product_files_are_counted_and_named() -> None:
    one = ImportLoss(DAMAGED_PRODUCT_FILES, 1, "M-0002/Baggages/a.bin")
    assert note_text(one).startswith(
        "1 product file is damaged in the original file: M-0002/Baggages/a.bin. The project"
    )
    many = ImportLoss(DAMAGED_PRODUCT_FILES, 12, "a.bin, b.bin", more=10)
    assert note_text(many).startswith(
        "12 product files are damaged in the original file: a.bin, b.bin and 10 more. The"
    )
    assert notes_title([one]) == S.IMPORT_NOTES_TITLE_MISSING


@pytest.mark.parametrize(
    ("kind", "label"),
    [
        ("devices", "Devices"),
        ("group_addresses", "Group Addresses"),
        ("links", "Links"),
        ("building_parts", "Building Parts"),
        ("functions", "Functions"),
        # One a later version of the editor counts.
        ("trades", "trades"),
    ],
)
def test_a_difference_has_its_kind_and_both_numbers(kind: str, label: str) -> None:
    note = ImportLoss(DIFFERENT_COUNTS, 2, f"{kind} 9 7")
    assert f"{label}: 9 in the file, 7 in the project." in note_text(note)
    assert notes_title([note]) == S.IMPORT_NOTES_TITLE_MISSING


def test_a_difference_that_cannot_be_read_is_not_hidden() -> None:
    assert note_text(ImportLoss(DIFFERENT_COUNTS, 2, "odd")) == "different_counts (2)"
