"""The window with a pre-flight's result works out what it shows once per result: comparing the
segments byte for byte in every frame took 30 ms and more with 64 KB of memory."""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.preflight_result import PreflightResultWindow
from editor_gui.strings import get_locale, set_locale
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.preflight_names import project_under_test
from xknxeditor.app.plugins.project.tests import _tested_device as tested
from xknxeditor.app.programming import parameter_driven_bits, runtime_managed_addresses
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.preflight import (
    ExceededCapacity,
    FunctionCall,
    LoadablePart,
    PartLoadState,
    PreflightReport,
    PropertyDiff,
    SegmentDiff,
)

_REPORT = PreflightReport(
    segments=(
        SegmentDiff(address=0x100, current=b"\x00\x00", planned=b"\x40\x40"),
        SegmentDiff(address=0x200, current=b"\x11", planned=b"\x11"),
        SegmentDiff(address=0x300, current=b"\x00", planned=b"\x01"),
    ),
    properties=(
        PropertyDiff(object_index=4, property_id=7, current=b"\x00", planned=b"\x01"),
        PropertyDiff(object_index=4, property_id=8, current=b"\x05", planned=b"\x05"),
    ),
)
_DRIVEN = {0x100: 0xFF, 0x101: 0xFF}


@pytest.fixture
def draw(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Callable[[PreflightResultWindow], list[str]]]:
    """Draw one frame of a window with its Memory tab open; returns the texts in it."""
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1300, 900)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    texts: list[str] = []

    def noted(real: Callable[[str], None]) -> Callable[[str], None]:
        def show(text: str) -> None:
            texts.append(text)
            real(text)

        return show

    for name in ("text", "text_disabled", "text_wrapped"):
        monkeypatch.setattr(imgui, name, noted(getattr(imgui, name)))
    # A tab bar opens its first tab, and another one only a frame after it was chosen.
    monkeypatch.setattr(
        imgui, "begin_tab_item", lambda label: (label.endswith("memory"), None)
    )
    monkeypatch.setattr(imgui, "end_tab_item", lambda: None)

    def frame(window: PreflightResultWindow) -> list[str]:
        texts.clear()
        imgui.new_frame()
        window.render()
        imgui.end_frame()
        imgui.render()
        return list(texts)

    yield frame
    imgui.destroy_context(ctx)


@pytest.fixture
def compared(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """The planned bytes of every comparison made."""
    # Not by its dotted name: the package has a function ``preflight`` as well.
    module = sys.modules[SegmentDiff.__module__]
    real = module._changed_ranges
    calls: list[bytes] = []

    def changed_ranges(current: bytes, planned: bytes) -> object:
        calls.append(planned)
        return real(current, planned)

    monkeypatch.setattr(module, "_changed_ranges", changed_ranges)
    return calls


def _rows(texts: list[str]) -> list[list[str]]:
    """The table's rows: location, size, status and changed bytes, at the end of the texts."""
    first = next(
        (i for i, t in enumerate(texts) if t.startswith(("Memory 0x", "Object "))),
        len(texts),
    )
    return [texts[i : i + 4] for i in range(first, len(texts), 4)]


def _counts(matched: int, changed: int) -> str:
    return S.PREFLIGHT_SUMMARY_COUNTS.format(matched=matched, changed=changed)


def test_a_result_is_compared_once_for_all_frames(
    draw: Callable[[PreflightResultWindow], list[str]], compared: list[bytes]
) -> None:
    window = PreflightResultWindow()
    window.submit_result("1.1.1", "all", _REPORT, driven_bits=_DRIVEN)
    first = draw(window)
    assert _rows(first) == [
        ["Memory 0x0100", "2 B", S.PREFLIGHT_STATUS_CHANGE, "2"],
        ["Memory 0x0200", "1 B", S.PREFLIGHT_STATUS_MATCH, "-"],
        ["Memory 0x0300", "1 B", S.PREFLIGHT_STATUS_DEFAULT, "1"],
        ["Object 4 property 7", "1 B", S.PREFLIGHT_STATUS_CHANGE, "1"],
        ["Object 4 property 8", "1 B", S.PREFLIGHT_STATUS_MATCH, "-"],
    ]
    assert _counts(matched=2, changed=2) in first
    assert compared
    compared.clear()
    for _ in range(3):
        assert draw(window) == first
    assert compared == []


def test_a_second_result_replaces_everything(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    window = PreflightResultWindow()
    window.submit_result("1.1.1", "all", _REPORT, driven_bits=_DRIVEN, powertool=True)
    assert S.PREFLIGHT_POWERTOOL_NOTE in draw(window)
    # The same report, but its bytes are the device's own now, and no parameter drives one.
    window.submit_result("1.1.2", "all", _REPORT, runtime_addresses={0x100, 0x101})
    texts = draw(window)
    assert texts[0] == "1.1.2"
    assert S.PREFLIGHT_POWERTOOL_NOTE not in texts
    assert [row[2] for row in _rows(texts)] == [
        S.PREFLIGHT_STATUS_RUNTIME,
        S.PREFLIGHT_STATUS_MATCH,
        S.PREFLIGHT_STATUS_DEFAULT,
        S.PREFLIGHT_STATUS_CHANGE,
        S.PREFLIGHT_STATUS_MATCH,
    ]
    assert _counts(matched=2, changed=1) in texts
    assert S.PREFLIGHT_RUNTIME_NOTE(2).format(bytes=2) in texts
    # Another report: none of the rows before.
    same = SegmentDiff(address=0x400, current=b"\x01", planned=b"\x01")
    window.submit_result("1.1.3", "all", PreflightReport((same,), ()))
    texts = draw(window)
    assert _rows(texts) == [["Memory 0x0400", "1 B", S.PREFLIGHT_STATUS_MATCH, "-"]]
    assert S.PREFLIGHT_MATCH in texts
    assert _counts(matched=1, changed=0) in texts


def test_an_error_after_a_result_shows_no_old_rows(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    window = PreflightResultWindow()
    window.submit_result("1.1.1", "all", _REPORT, driven_bits=_DRIVEN)
    assert _rows(draw(window))
    window.submit_error("1.1.2", "all", "no answer")
    for _ in range(2):
        texts = draw(window)
        assert texts[-1] == f"{S.PREFLIGHT_FAILED}: no answer"
        assert _rows(texts) == []
    # And the next result is shown again.
    window.submit_result("1.1.2", "all", _REPORT, driven_bits=_DRIVEN)
    assert len(_rows(draw(window))) == 5


def test_a_result_that_cannot_be_worked_out_shows_no_old_rows(
    draw: Callable[[PreflightResultWindow], list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = PreflightResultWindow()
    window.submit_result("1.1.1", "all", _REPORT, driven_bits=_DRIVEN)
    assert _rows(draw(window))

    def fails(*_: object) -> object:
        raise ValueError("broken report")

    window.submit_result("1.1.2", "all", _REPORT)
    with monkeypatch.context() as patch:
        patch.setattr(sys.modules[SegmentDiff.__module__], "_changed_ranges", fails)
        # Reaches the guard around the drawing, which reports it.
        with pytest.raises(ValueError, match="broken report"):
            window.render()
    texts = draw(window)
    assert texts[0] == "1.1.2"
    assert _rows(texts) == []


def test_the_rows_follow_the_language_while_the_window_is_open(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    window = PreflightResultWindow()
    window.submit_result("1.1.1", "all", _REPORT, driven_bits=_DRIVEN)
    before = get_locale()
    assert "Memory 0x0100" in draw(window)
    set_locale("de")
    try:
        texts = draw(window)
    finally:
        set_locale(before)
    assert "Speicher 0x0100" in texts
    assert "Memory 0x0100" not in texts


_SAME = SegmentDiff(address=0x400, current=b"\x01", planned=b"\x01")


def _loaded(**states: LoadState | None) -> tuple[PartLoadState, ...]:
    return tuple(PartLoadState(LoadablePart[k], v) for k, v in states.items())


def test_a_part_not_loaded_is_no_match(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    states = _loaded(
        APPLICATION_PROGRAM=LoadState.LOADING,
        ADDRESS_TABLE=LoadState.UNLOADED,
        ASSOCIATION_TABLE=LoadState.LOADED,
    )
    window = PreflightResultWindow()
    window.submit_result(
        "1.1.1", "all", PreflightReport((_SAME,), (), load_states=states)
    )
    texts = draw(window)
    assert S.PREFLIGHT_MATCH not in texts
    assert S.PREFLIGHT_NOT_LOADED in texts
    assert f"{M.DEVICE_INFO_APPLICATION}: {M.LOAD_STATE_LOADING}" in texts
    assert f"{M.DEVICE_INFO_ADDRESS_TABLE}: {M.LOAD_STATE_UNLOADED}" in texts
    assert not any(t.startswith(M.DEVICE_INFO_ASSOCIATION_TABLE) for t in texts)

    # Only benign differences are no "already carries this configuration" either.
    benign = SegmentDiff(address=0x300, current=b"\x00", planned=b"\x01")
    window.submit_result(
        "1.1.1", "all", PreflightReport((benign,), (), load_states=states)
    )
    texts = draw(window)
    assert S.PREFLIGHT_ONLY_BENIGN not in texts
    assert S.PREFLIGHT_NOT_LOADED in texts


def test_a_coupler_whose_filter_table_is_not_loaded_is_no_match(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    window = PreflightResultWindow()

    def shown(state: LoadState | None) -> list[str]:
        report = PreflightReport((_SAME,), (), load_states=_loaded(FILTER_TABLE=state))
        window.submit_result("1.1.0", "all", report)
        return draw(window)

    texts = shown(LoadState.LOADING)
    assert S.PREFLIGHT_MATCH not in texts
    assert S.PREFLIGHT_NOT_LOADED in texts
    assert "Filter Table Load State: Loading" in texts
    texts = shown(None)
    assert S.PREFLIGHT_MATCH in texts
    assert S.PREFLIGHT_NOT_LOADED not in texts


def test_a_configured_difference_is_shown_next_to_a_part_not_loaded(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    report = PreflightReport(
        _REPORT.segments,
        _REPORT.properties,
        load_states=_loaded(GROUP_OBJECT_TABLE=LoadState.ERROR),
    )
    window = PreflightResultWindow()
    window.submit_result("1.1.1", "all", report, driven_bits=_DRIVEN)
    texts = draw(window)
    assert S.PREFLIGHT_NOT_LOADED in texts
    assert f"{M.DEVICE_INFO_GROUP_OBJECT_TABLE}: {M.LOAD_STATE_ERROR}" in texts
    assert any(t.startswith("Mismatch: ") for t in texts)


def test_an_unknown_load_state_is_told_and_no_warning(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    states = _loaded(APPLICATION_PROGRAM=None, ADDRESS_TABLE=LoadState.LOADED)
    window = PreflightResultWindow()
    window.submit_result(
        "1.1.1", "all", PreflightReport((_SAME,), (), load_states=states)
    )
    texts = draw(window)
    assert S.PREFLIGHT_MATCH in texts
    assert S.PREFLIGHT_NOT_LOADED not in texts
    assert f"{M.DEVICE_INFO_APPLICATION}: {M.STATUS_UNDEFINED}" in texts
    assert not any(t.startswith(M.DEVICE_INFO_ADDRESS_TABLE) for t in texts)


def test_a_loaded_device_shows_only_the_match(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    states = _loaded(
        **dict.fromkeys((part.name for part in LoadablePart), LoadState.LOADED)
    )
    window = PreflightResultWindow()
    window.submit_result(
        "1.1.1", "all", PreflightReport((_SAME,), (), load_states=states)
    )
    with_states = draw(window)
    assert S.PREFLIGHT_MATCH in with_states
    window.submit_result("1.1.1", "all", PreflightReport((_SAME,), ()))
    assert draw(window) == with_states


_UNREAD = SegmentDiff(address=0x500, current=b"\x01", planned=b"\x01\x00\x00")
_REFUSED = PropertyDiff(object_index=4, property_id=9, current=b"", planned=b"\x00")
_CALL = FunctionCall(70, object_type=11, occurrence=1)
_MESSAGES = (
    "PREFLIGHT_MATCH",
    "PREFLIGHT_ONLY_BENIGN",
    "PREFLIGHT_NOT_LOADED",
    "PREFLIGHT_NOTHING_COMPARED",
    "PREFLIGHT_INCOMPLETE",
)


@pytest.mark.parametrize(
    ("report", "message", "result"),
    [
        (PreflightReport((_SAME,), ()), "PREFLIGHT_MATCH", "match"),
        (
            PreflightReport((SegmentDiff(0x300, b"\x00", b"\x01"),), ()),
            "PREFLIGHT_ONLY_BENIGN",
            "only benign",
        ),
        (
            PreflightReport(
                (_SAME,),
                (),
                load_states=(
                    PartLoadState(LoadablePart.ADDRESS_TABLE, LoadState.UNLOADED),
                ),
            ),
            "PREFLIGHT_NOT_LOADED",
            "not loaded",
        ),
        (PreflightReport((), ()), "PREFLIGHT_NOTHING_COMPARED", "nothing compared"),
        (
            PreflightReport((SegmentDiff(0x500, b"", b"\x00\x00"),), ()),
            "PREFLIGHT_NOTHING_COMPARED",
            "nothing compared",
        ),
        (PreflightReport((_SAME, _UNREAD), ()), "PREFLIGHT_INCOMPLETE", "incomplete"),
        (
            PreflightReport((_SAME,), (_REFUSED,)),
            "PREFLIGHT_INCOMPLETE",
            "incomplete",
        ),
        (
            PreflightReport((_SAME,), (), function_calls=(_CALL,)),
            "PREFLIGHT_INCOMPLETE",
            "incomplete",
        ),
        (
            PreflightReport(_REPORT.segments, (_REFUSED,)),
            None,
            "different",
        ),
    ],
)
def test_each_outcome_has_a_result_of_its_own(
    draw: Callable[[PreflightResultWindow], list[str]],
    report: PreflightReport,
    message: str | None,
    result: str,
) -> None:
    window = PreflightResultWindow()
    window.submit_result("1.1.1", "all", report, driven_bits=_DRIVEN)
    texts = draw(window)
    assert [name for name in _MESSAGES if getattr(S, name) in texts] == (
        [message] if message is not None else []
    )
    assert any(t.startswith("Mismatch: ") for t in texts) == (result == "different")
    copied = window._clipboard_text()  # pyright: ignore[reportPrivateUsage]
    assert f"\nresult: {result} (" in copied


def test_what_was_not_compared_is_named_and_no_match(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    window = PreflightResultWindow()
    report = PreflightReport((_SAME, _UNREAD), (_REFUSED,))
    window.submit_result("1.1.1", "all", report)
    texts = draw(window)
    assert _rows(texts) == [
        ["Memory 0x0400", "1 B", S.PREFLIGHT_STATUS_MATCH, "-"],
        ["Memory 0x0500", "3 B", S.PREFLIGHT_STATUS_NOT_READ, "-"],
        ["Object 4 property 9", "1 B", S.PREFLIGHT_STATUS_NOT_READ, "-"],
    ]
    assert _counts(matched=1, changed=0) in texts
    copied = window._clipboard_text()  # pyright: ignore[reportPrivateUsage]
    assert "## memory 0x0500 (3B) changed=0 unread=2" in copied
    assert "## object 4 property 9 changed=0 unread=1" in copied


def test_a_configuration_without_room_in_the_device_is_told_first(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    window = PreflightResultWindow()
    exceeded = (ExceededCapacity(1, 53, planned=3, capacity=2),)
    place = "Object 1 property 53: entries 3, maximum 2"
    for segments in ((_SAME,), ()):
        report = PreflightReport(segments, (), exceeded_capacities=exceeded)
        window.submit_result("1.1.1", "all", report)
        texts = draw(window)
        assert texts.index(place) == texts.index(S.PREFLIGHT_TOO_LARGE) + 1
        assert not any(getattr(S, name) in texts for name in _MESSAGES)
        copied = window._clipboard_text()  # pyright: ignore[reportPrivateUsage]
        assert "\nresult: too large (" in copied
        assert "download refused: the device holds at most 2 elements" in copied
    # What else differs is still shown.
    report = PreflightReport(
        _REPORT.segments, _REPORT.properties, exceeded_capacities=exceeded
    )
    window.submit_result("1.1.1", "all", report, driven_bits=_DRIVEN)
    texts = draw(window)
    assert S.PREFLIGHT_TOO_LARGE in texts
    assert any(t.startswith("Mismatch: ") for t in texts)
    assert "Memory 0x0100" in texts and "Object 4 property 7" in texts
    window.submit_result("1.1.1", "all", PreflightReport((_SAME,), ()))
    assert S.PREFLIGHT_TOO_LARGE not in draw(window)


def test_a_function_property_is_named_and_not_compared(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    window = PreflightResultWindow()
    window.submit_result(
        "1.1.1", "all", PreflightReport((_SAME,), (), function_calls=(_CALL,))
    )
    texts = draw(window)
    assert _rows(texts) == [
        ["Memory 0x0400", "1 B", S.PREFLIGHT_STATUS_MATCH, "-"],
        [
            "Object type 11 #2 function property 70",
            "-",
            S.PREFLIGHT_STATUS_NOT_COMPARED,
            "-",
        ],
    ]
    # Neither a match nor a difference.
    assert _counts(matched=1, changed=0) in texts
    copied = window._clipboard_text()  # pyright: ignore[reportPrivateUsage]
    assert "  not compared: object type 11 #2 function property 70" in copied


@pytest.mark.parametrize("error", ["no answer from 1.1.2", "another application"])
def test_an_error_is_copied_and_no_result(
    draw: Callable[[PreflightResultWindow], list[str]], error: str
) -> None:
    window = PreflightResultWindow()
    window.submit_result("1.1.2", "all", PreflightReport((_SAME,), ()))
    assert S.PREFLIGHT_MATCH in draw(window)
    window.submit_error("1.1.2", "all", error)
    texts = draw(window)
    assert S.PREFLIGHT_MATCH not in texts
    copied = window._clipboard_text()  # pyright: ignore[reportPrivateUsage]
    assert copied == f"1.1.2  Scope: all\n{S.PREFLIGHT_FAILED}: {error}"


def test_a_canceled_test_replaces_an_earlier_result_but_opens_no_window(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    window = PreflightResultWindow()
    window.submit_canceled("1.1.1", "all")
    assert draw(window) == []
    window.submit_result("1.1.1", "all", PreflightReport((_SAME,), ()))
    assert S.PREFLIGHT_MATCH in draw(window)
    window.submit_canceled("1.1.1", "all")
    texts = draw(window)
    assert texts[-1] == M.OPERATION_CANCELED_BY_USER
    assert S.PREFLIGHT_MATCH not in texts and _rows(texts) == []
    copied = window._clipboard_text()  # pyright: ignore[reportPrivateUsage]
    assert copied.endswith(M.OPERATION_CANCELED_BY_USER)


@pytest.mark.parametrize("benign", [False, True])
def test_a_change_after_the_test_takes_the_match_back(
    draw: Callable[[PreflightResultWindow], list[str]], benign: bool
) -> None:
    changed = [False]
    segment = SegmentDiff(0x300, b"\x00", b"\x01") if benign else _SAME
    message = S.PREFLIGHT_ONLY_BENIGN if benign else S.PREFLIGHT_MATCH
    window = PreflightResultWindow()
    window.submit_result(
        "1.1.1", "all", PreflightReport((segment,), ()), changed=lambda: changed[0]
    )
    texts = draw(window)
    assert message in texts and S.PREFLIGHT_OUTDATED not in texts
    assert "outdated" not in window._clipboard_text()  # pyright: ignore[reportPrivateUsage]
    changed[0] = True
    texts = draw(window)
    assert S.PREFLIGHT_OUTDATED in texts and message not in texts
    assert "\noutdated: " in window._clipboard_text()  # pyright: ignore[reportPrivateUsage]
    # An undo makes it current again, and another result starts without the note.
    changed[0] = False
    assert message in draw(window)


def test_an_export_saves_the_result_it_was_asked_for(
    draw: Callable[[PreflightResultWindow], list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from editor_gui import file_dialogs

    ready = [False]
    dialog = SimpleNamespace(
        ready=lambda: ready[0], result=lambda: str(tmp_path / "result.txt")
    )
    monkeypatch.setattr(file_dialogs, "save_file", lambda *_: dialog)
    window = PreflightResultWindow()
    window.submit_result("1.1.1  Dimmer", "all", PreflightReport((_SAME,), ()))
    with monkeypatch.context() as patch:
        patch.setattr(imgui, "button", lambda label: label == S.PREFLIGHT_EXPORT)
        draw(window)
    # The result of another device comes in while the dialog is open.
    window.submit_result("1.1.2  Switch", "all", _REPORT, driven_bits=_DRIVEN)
    draw(window)
    ready[0] = True
    draw(window)
    saved = (tmp_path / "result.txt").read_text(encoding="utf-8")
    assert "Pre-flight 1.1.1  Dimmer scope=all" in saved
    assert "result: match" in saved and "0x0400" in saved
    assert "1.1.2" not in saved and "0x0100" not in saved


def test_an_export_that_fails_is_told(
    draw: Callable[[PreflightResultWindow], list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from editor_gui import file_dialogs

    missing = tmp_path / "missing" / "result.txt"
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: str(missing))
    monkeypatch.setattr(file_dialogs, "save_file", lambda *_: dialog)
    window = PreflightResultWindow()
    report = PreflightReport((_SAME,), ())
    window.submit_result("1.1.1", "all", report)
    draw(window)
    window._start_export(report)  # pyright: ignore[reportPrivateUsage]
    start = S.MEMORY_FILE_FAILED.partition("{error}")[0]
    assert any(t.startswith(start) for t in draw(window))


def test_without_the_parameters_bits_every_difference_counts(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    from xknxeditor.app.programming import EveryBit

    report = PreflightReport((SegmentDiff(0x300, b"\x00", b"\x01"),), ())
    window = PreflightResultWindow()
    window.submit_result("1.1.1", "all", report, driven_bits=EveryBit())
    texts = draw(window)
    assert S.PREFLIGHT_ONLY_BENIGN not in texts
    assert any(t.startswith("Mismatch: ") for t in texts)


async def _submit_a_changed_device(window: PreflightResultWindow) -> None:
    """Hand in the test of a device whose lamp, second channel and links are other ones."""
    mask = "MV-0705"
    app = tested.application(mask)
    values = {tested.LAMP: "1", tested.channel_parameter(2): "33", tested.TIME: "60"}
    links = [(1, 0x801, True), (2, 0x802, True)]
    bus = tested.loaded(
        mask, tested.image_of(tested.device_with(mask, values, app), links)
    )
    device = tested.device_with(mask, app=app)
    window.submit_result(
        "1.1.5  Actuator",
        "all",
        await tested.tested(device, bus, mask, links[:1]),
        runtime_managed_addresses(device),
        parameter_driven_bits(device),
        project=project_under_test(device),
    )


_NAMED = [
    ["General > Lamp", "Bright", "Dark"],
    ["General > Run Time", "60 Seconds (?)", "5 Seconds"],
    ["Channel B > Switching > Delay", "33 ms", "10 ms"],
    ["Group object 2: Output · Switch · 1/0/2", "Only in the device", "-"],
]


def _open_differences(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        imgui, "begin_tab_item", lambda label: (label.endswith("differences"), None)
    )


async def test_the_differences_are_shown_by_name(
    draw: Callable[[PreflightResultWindow], list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_differences(monkeypatch)
    window = PreflightResultWindow()
    await _submit_a_changed_device(window)
    texts = draw(window)
    assert [texts[i : i + 3] for i in range(len(texts) - 12, len(texts), 3)] == _NAMED
    # The window keeps the names of its rows, not the application they come from.
    assert window._project.fields is None and not window._project.view
    window.submit_result("1.1.1", "all", PreflightReport((_SAME,), ()))
    assert _rows(draw(window)) == [
        ["Memory 0x0400", "1 B", S.PREFLIGHT_STATUS_MATCH, "-"]
    ]


async def test_only_the_rows_in_view_are_drawn(
    draw: Callable[[PreflightResultWindow], list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_differences(monkeypatch)
    window = PreflightResultWindow()
    segments = tuple(
        SegmentDiff(0x1000 + 2 * i, b"\x00", b"\x01", configuration=True)
        for i in range(5000)
    )
    window.submit_result("1.1.1", "all", PreflightReport(segments, ()))
    draw(window)
    assert len(draw(window)) < 400


async def test_the_exported_text_names_the_differences(
    draw: Callable[[PreflightResultWindow], list[str]],
) -> None:
    window = PreflightResultWindow()
    await _submit_a_changed_device(window)
    draw(window)
    text = window._clipboard_text()
    assert "## differences (4)\n" in text
    assert (
        "Channel B > Switching > Delay\n  device   : 33 ms\n  generated: 10 ms\n"
    ) in text
    assert f"  note     : {M.PREFLIGHT_SHARED_TOOLTIP}\n" in text
    # The octets stay as they were.
    assert "## memory 0x4400 (24B)" in text


async def test_the_names_follow_the_language(
    draw: Callable[[PreflightResultWindow], list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_differences(monkeypatch)
    window = PreflightResultWindow()
    await _submit_a_changed_device(window)
    before = get_locale()
    assert "Only in the device" in draw(window)
    set_locale("de")
    try:
        assert "Nur im Gerät" in draw(window)
    finally:
        set_locale(before)


def test_what_was_not_compared_stays_beside_the_differences(
    draw: Callable[[PreflightResultWindow], list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_differences(monkeypatch)
    monkeypatch.setattr(imgui, "text_colored", lambda _color, text: imgui.text(text))
    changed = SegmentDiff(0x600, b"\x01", b"\x02", configuration=True)
    report = PreflightReport((changed, _UNREAD), (_REFUSED,), function_calls=(_CALL,))
    window = PreflightResultWindow()
    window.submit_result("1.1.1", "all", report)
    texts = draw(window)
    assert [texts[i : i + 3] for i in range(len(texts) - 12, len(texts), 3)] == [
        ["Not assigned to a setting: Memory 0x0600", "01", "02"],
        ["Memory 0x0500", S.PREFLIGHT_STATUS_NOT_READ, "-"],
        ["Object 4 property 9", S.PREFLIGHT_STATUS_NOT_READ, "-"],
        [
            S.PREFLIGHT_FUNCTION_LABEL.format(
                object=_CALL.object_label, property=_CALL.property_id
            ),
            f"{S.PREFLIGHT_STATUS_NOT_COMPARED} (?)",
            "-",
        ],
    ]
