"""Match by Name in the Mass Linker."""

from typing import Any
from unittest.mock import patch

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._mass_linker_frame import (
    frame,
    mass_linker_context,
)
from editor_gui.plugins.project.tests._mass_linker_rows import (
    make_object,
    recording_panel,
)
from editor_gui.plugins.project.ui import mass_linker
from editor_gui.theme import status_color

# Seed the rows directly, then drive the panel through its buttons.
# pyright: reportPrivateUsage=false


@mass_linker_context()
def test_match_by_name_distinguishes_zero_subtype_from_unknown() -> None:
    panel, linked = recording_panel(
        ("Display", "DPST-16-1"), ("Display", "DPST-16-0"), ("Light", "DPST-1-1")
    )
    display = make_object("Display", "DPST-16-0")
    light = make_object("Light", "")
    panel._rows1.extend([mass_linker._Row("Device", co) for co in (display, light)])
    frame(panel, S.ML_MATCH_NAME)
    shown = frame(panel, S.ML_LINK_ALL.format(count=2))
    assert linked == [(display, 2), (light, 3)]
    assert S.ML_SUMMARY.format(ready=1, amb=1, bad=0, none=0) in shown


@mass_linker_context()
def test_duplicate_name_stays_ambiguous_until_confirmed() -> None:
    panel, _ = recording_panel(("Light", "DPST-1-1"), ("Light", "DPST-1-1"))
    panel._rows1.append(mass_linker._Row("Device", make_object("Light", "DPST-1-1")))
    frame(panel, S.ML_MATCH_NAME)
    shown = frame(panel, "")
    assert S.ML_SUMMARY.format(ready=0, amb=1, bad=0, none=0) in shown
    panel._seq_start = "0/0/2"
    frame(panel, S.ML_ASSIGN_SEQ)
    shown = frame(panel, "")
    assert S.ML_SUMMARY.format(ready=1, amb=0, bad=0, none=0) in shown


@mass_linker_context()
def test_match_by_name_links_by_function_and_warns_about_other_subtypes() -> None:
    panel, linked = recording_panel(
        ("Hall-Switch", "DPST-1-1"),
        ("Hall Status", "DPST-1-1"),
        ("Hall Level", "DPST-9-1"),
    )
    status = make_object("Hall", "DPST-1-11", "Status")
    switch = make_object("Hall", "DPST-1-1", "Switch")
    level = make_object("Hall", "DPST-5-1", "Level")
    panel._rows1.extend(
        mass_linker._Row("Device", co) for co in (status, switch, level)
    )
    frame(panel, S.ML_MATCH_NAME)
    shown = frame(panel, S.ML_LINK_ALL.format(count=2))
    assert S.ML_SUMMARY.format(ready=1, amb=1, bad=1, none=0) in shown
    assert linked == [(status, 2), (switch, 1)]


@mass_linker_context()
def test_each_row_shows_the_mark_and_the_type_of_its_object() -> None:
    panel, _ = recording_panel(
        ("Light", "DPST-1-1"), ("Hall", "DPST-1-1"), ("Level", "DPST-9-1")
    )
    panel._rows1.extend(
        mass_linker._Row("Device", co)
        for co in (
            make_object("Light", "DPST-1-1"),
            make_object("Hall", "DPT-5"),
            make_object("Level", ""),
            make_object("Blind", "DPST-16-0"),
        )
    )
    frame(panel, S.ML_MATCH_NAME)
    real = imgui.text_colored
    marks: list[tuple[Any, str]] = []

    def text_colored(color: Any, text: str) -> None:
        marks.append((color, text))
        real(color, text)

    with patch.object(imgui, "text_colored", text_colored):
        shown = frame(panel, "")
    assert marks == [
        (status_color("success"), "OK"),
        (status_color("error"), "x"),
        (status_color("warning"), "!"),
    ]
    # The types, one unknown, and the mark of the row without a target before its own.
    cells = ["1.1", "5", "-", "-", "16.0"]
    assert [text for text in shown if text in cells] == cells
