"""The window after an import or export names what the editor could not take over from the original
file, and does not say all is well when whole parts are missing."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from xknxeditor.app.import_note_texts import (
    note_text,
    notes_data,
    notes_intro,
    notes_title,
)
from xknxeditor.proj.core.import_notes import (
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
    ImportLoss,
)

_DETAIL = ImportLoss(MULTI_SEGMENT, 2)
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
