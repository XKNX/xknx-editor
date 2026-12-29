"""What the MDT symbol window stores in the project and sends to the device."""

from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import mdt_dca
from packages.vendor.tests.mdt_symbol_resources_support import symbol_archive
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.base.api import PluginAPI
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.vendor.mdt.symbols import (
    encode_symbol,
    export_symbol_image,
    import_symbol_image,
)

from .mdt_panel import project as project
from .mdt_window import Window
from .mdt_window import window as window

WHITE = b"\xff" * 4096
BLACK = bytes(4096)
CENTRAL_SMART = b"M-0083_A-008A-11"


def image(*black: tuple[int, int]) -> bytes:
    pixels = bytearray(WHITE)
    for x, y in black:
        pixels[y * 64 + x] = 0
    return bytes(pixels)


def stored(project: ProjectService, index: int = 0) -> dict[int, bytes]:
    symbols = project.mdt_symbols(project.devices[index].node_id)["symbols"]
    return {s["slot"]: bytes.fromhex(s["data_hex"]) for s in symbols}


def add_second_device(project: ProjectService) -> None:
    app = project.devices[0].app
    assert app is not None
    assert project.add_device("P-1", "HP-1", "Second", app) is not None


def attach_defaults(project: ProjectService) -> None:
    device = project.devices[0]
    assert device.app is not None
    project.import_mdt_default_library(
        device.node_id, symbol_archive(application=device.app.id)
    )


def exported(window: Window, path: Path) -> bytes:
    """The symbol the window shows, through its Export button."""
    window.click(S.MDT_EXPORT_SYMBOL)
    window.dialogs.answer(str(path))
    window.frame()
    return import_symbol_image(path.read_bytes()).grayscale


def queue_with_result() -> tuple[Mock, Future[Any]]:
    ended: Future[Any] = Future()
    return Mock(return_value=SimpleNamespace(ended=ended)), ended


# Drawing


def test_a_stroke_is_one_step_in_the_slot_shown(
    project: ProjectService, window: Window
) -> None:
    node = project.devices[0].node_id
    project.set_mdt_symbol(node, 3, image((0, 0)).hex())
    before = stored(project)
    cursor = project.cursor
    window.click("##symbol_3")
    window.draw((10, 20), (11, 20), (12, 21))
    assert stored(project) == before
    window.release()
    drawn = {3: encode_symbol(image((0, 0), (10, 20), (11, 20), (12, 21)))}
    assert stored(project) == drawn
    window.frame()
    assert project.cursor == cursor + 1
    # Without the pen, a stroke erases.
    window.click(S.MDT_DRAW_SYMBOL, x=0.02)
    window.draw((11, 20))
    window.release()
    assert stored(project) == {3: encode_symbol(image((0, 0), (10, 20), (12, 21)))}
    assert project.undo()
    assert stored(project) == drawn
    assert project.undo()
    assert stored(project) == before


def test_no_other_slot_is_chosen_during_a_stroke(
    project: ProjectService, window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.draw((1, 1))
    with monkeypatch.context() as patch:
        # As by a second browser or the keyboard.
        patch.setattr(
            mdt_dca.imgui,
            "selectable",
            lambda label, *_args, **_kw: (label == "##symbol_5", False),
        )
        window.frame()
    window.release()
    assert stored(project) == {0: encode_symbol(image((1, 1)))}


def test_a_stroke_stays_with_its_device(
    project: ProjectService, window: Window
) -> None:
    add_second_device(project)
    window.draw((1, 1))
    window.shown = 1
    window.move("##symbol", 0.5, 0.5)
    window.frame()
    window.release()
    assert stored(project, 1) == {}
    # The stroke is stored once its device shows again.
    window.shown = 0
    window.frame()
    assert stored(project, 0) == {0: encode_symbol(image((1, 1)))}
    assert stored(project, 1) == {}


def test_a_stroke_does_not_reach_the_next_project(
    project: ProjectService, window: Window, tmp_path: Path
) -> None:
    app = project.devices[0].app
    assert app is not None
    window.draw((1, 1))
    # Not stored before the button is released: the stroke is lost with its project.
    project.new(tmp_path / "next.xknx")
    assert project.add_device("P-1", "HP-1", "Next", app) is not None
    window.move("##symbol", 0.5, 0.5)
    window.frame()
    window.release()
    assert stored(project) == {}


def test_a_refused_stroke_leaves_the_stored_symbol_on_screen(
    project: ProjectService, window: Window, tmp_path: Path
) -> None:
    project.set_mdt_symbol(project.devices[0].node_id, 0, image((0, 0)).hex())
    before = stored(project)
    refused: list[str] = []
    project.set_programming_guard(lambda _node: "Being programmed", refused.append)
    window.draw((9, 9))
    window.release()
    assert refused == ["Being programmed"]
    assert stored(project) == before
    assert exported(window, tmp_path / "shown.png") == image((0, 0))


@pytest.mark.parametrize("project", [CENTRAL_SMART], indirect=True)
def test_a_reserved_symbol_cannot_be_changed(
    project: ProjectService, window: Window
) -> None:
    node = project.devices[0].node_id
    project.apply_mdt_symbol_read(
        project.prepare_mdt_symbol_read(node),
        dict.fromkeys(range(36), encode_symbol(BLACK)),
    )
    before = stored(project)
    shown = window.frame()
    window.click(S.MDT_DRAW_SYMBOL, x=0.02)
    window.draw((1, 1))
    # The stroke is not even tried, so nothing is refused.
    assert window.release() == shown
    window.click(S.PLUGIN_PARAMS_REMOVE)
    window.click(S.MDT_IMPORT_SYMBOL)
    assert window.dialogs.opened == []
    assert stored(project) == before


# Default libraries


@pytest.mark.parametrize("project", [CENTRAL_SMART], indirect=True)
def test_the_library_chosen_is_the_one_used(
    project: ProjectService, window: Window
) -> None:
    device = project.devices[0]
    assert device.app is not None
    node = device.node_id
    window.frame()
    # Nothing to load yet.
    window.click(S.MDT_LOAD_SECOND_LIBRARY)
    assert project.mdt_symbols(node)["new_library"] is False
    project.import_mdt_default_library(
        node, symbol_archive(app_id="M0083-A0041", application=device.app.id)
    )
    project.set_mdt_symbol(node, 2, image((1, 1)).hex())

    def used() -> set[bytes]:
        return set(project.mdt_symbol_payload(node, include_defaults=True).values())

    window.click(S.MDT_LOAD_SECOND_LIBRARY)
    assert used() == {encode_symbol(WHITE)}
    window.click(S.MDT_LOAD_FIRST_LIBRARY)
    assert used() == {encode_symbol(BLACK)}
    window.click(S.MDT_NEW_LIBRARY, x=0.02)
    assert used() == {encode_symbol(WHITE)}
    for _ in range(2):
        assert project.undo()
    assert used() == {encode_symbol(WHITE)}
    assert project.undo()
    assert stored(project) == {2: encode_symbol(image((1, 1)))}


# Files


def test_an_import_goes_to_the_slot_and_device_it_was_started_for(
    project: ProjectService, window: Window, tmp_path: Path
) -> None:
    add_second_device(project)
    path = tmp_path / "symbol.png"
    path.write_bytes(export_symbol_image(image((4, 5))))
    project.set_mdt_symbol(project.devices[0].node_id, 3, WHITE.hex())
    cursor = project.cursor
    window.click("##symbol_3")
    window.click(S.MDT_IMPORT_SYMBOL)
    assert window.dialogs.opened == [S.MDT_IMPORT_SYMBOL]
    # Nothing else can be chosen until the file is.
    slots = project.mdt_symbols(window.device.node_id)["slot_info"]
    assert slots[3]["name"] in window.click("##symbol_1")
    window.shown = 1
    window.frame()
    window.dialogs.answer([str(path)])
    window.frame()
    window.frame()
    assert stored(project, 0) == {3: encode_symbol(image((4, 5)))}
    assert stored(project, 1) == {}
    assert project.cursor == cursor + 1
    assert project.undo()
    assert stored(project, 0) == {3: encode_symbol(WHITE)}


def import_picture(window: Window, path: Path, picture: Image.Image) -> list[str]:
    picture.save(path)
    window.click(S.MDT_IMPORT_SYMBOL)
    window.dialogs.answer([str(path)])
    window.frame()
    return list(window.frame())


def test_a_large_picture_with_a_transparent_background_can_be_corrected(
    project: ProjectService, window: Window, tmp_path: Path
) -> None:
    picture = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    picture.paste((0, 0, 0, 255), (20, 20, 22, 22))
    texts = import_picture(window, tmp_path / "large.png", picture)
    assert S.MDT_SYMBOL_ALL_WHITE not in texts
    assert stored(project) == {0: encode_symbol(image((10, 10)))}
    window.draw((30, 30))
    window.release()
    assert stored(project) == {0: encode_symbol(image((10, 10), (30, 30)))}


def test_a_white_symbol_is_imported_and_told(
    project: ProjectService, window: Window, tmp_path: Path
) -> None:
    picture = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    picture.paste((255, 255, 255, 255), (20, 20, 80, 80))
    path = tmp_path / "white.png"
    assert S.MDT_SYMBOL_ALL_WHITE in import_picture(window, path, picture)
    assert stored(project) == {0: encode_symbol(WHITE)}
    # Only at its own slot.
    window.click("##symbol_1")
    assert S.MDT_SYMBOL_ALL_WHITE not in window.frame()
    window.click("##symbol_0")
    assert S.MDT_SYMBOL_ALL_WHITE in window.frame()
    # Something black is drawn now.
    window.draw((3, 3))
    window.release()
    assert S.MDT_SYMBOL_ALL_WHITE not in window.frame()


def test_a_picture_with_too_many_pixels_is_refused(
    project: ProjectService, window: Window, tmp_path: Path
) -> None:
    picture = Image.new("1", (4097, 4096), 1)
    texts = import_picture(window, tmp_path / "huge.png", picture)
    assert S.MDT_SYMBOL_IMAGE_TOO_LARGE in texts
    assert stored(project) == {}


@pytest.mark.parametrize("change", ["project", "device"])
def test_an_import_is_dropped_when_its_device_is_gone(
    project: ProjectService, window: Window, tmp_path: Path, change: str
) -> None:
    app = project.devices[0].app
    assert app is not None
    path = tmp_path / "symbol.png"
    path.write_bytes(export_symbol_image(BLACK))
    add_second_device(project)
    window.click(S.MDT_IMPORT_SYMBOL)
    if change == "project":
        project.new(tmp_path / "next.xknx")
        assert project.add_device("P-1", "HP-1", "Next", app) is not None
    else:
        project.remove_device(project.devices[0].node_id)
    window.dialogs.answer([str(path)])
    window.frame()
    window.frame()
    assert [stored(project, i) for i in range(len(project.devices))] == [{}]


BUTTONS = {
    "symbol": lambda: S.MDT_IMPORT_SYMBOL,
    "library": lambda: M.MDT_IMPORT_LIBRARY,
    "defaults": lambda: M.MDT_ADD_DEFAULT_LIBRARY,
}


@pytest.mark.parametrize("button", BUTTONS)
def test_a_canceled_wrong_or_missing_file_changes_nothing(
    project: ProjectService, window: Window, tmp_path: Path, button: str
) -> None:
    label = BUTTONS[button]()
    project.set_mdt_symbol(project.devices[0].node_id, 0, image((1, 1)).hex())
    before = project.mdt_symbols(project.devices[0].node_id)
    cursor = project.cursor
    shown = window.frame()
    window.click(label)
    window.dialogs.answer(None)
    assert window.frame() == shown

    wrong = tmp_path / "wrong.zip"
    wrong.write_bytes(b"neither an image nor an archive")
    for path in (wrong, tmp_path / "missing.zip"):
        window.click(label)
        window.dialogs.answer([str(path)])
        # The reason is one more text, at the end of the window.
        assert window.frame()[: len(shown)] == shown
        assert len(window.texts) == len(shown) + 1
    assert project.mdt_symbols(project.devices[0].node_id) == before
    assert project.cursor == cursor


@pytest.mark.parametrize("library", [False, True])
def test_a_failed_export_is_told_until_one_succeeds(
    project: ProjectService, window: Window, tmp_path: Path, library: bool
) -> None:
    add_second_device(project)
    attach_defaults(project)
    label = S.MDT_EXPORT_LIBRARY if library else S.MDT_EXPORT_SYMBOL
    good = tmp_path / "export"
    window.click(label)
    window.dialogs.answer(None)
    shown = list(window.frame())
    assert list(tmp_path.glob("export*")) == []

    window.click(label)
    # Another device shows when the export fails: it is not the one to blame.
    window.shown = 1
    other = list(window.frame())
    window.dialogs.answer(str(tmp_path / "no folder" / "export"))
    assert window.frame() == other
    window.shown = 0
    assert window.frame()[:-1] == shown
    assert window.dialogs.written == []

    window.click(label)
    window.dialogs.answer(str(good))
    window.frame()
    assert window.frame() == shown
    assert window.dialogs.written == [str(good)]
    assert good.stat().st_size > 0


def test_an_incomplete_library_is_not_exported(
    project: ProjectService, window: Window
) -> None:
    project.set_mdt_symbol(project.devices[0].node_id, 0, BLACK.hex())
    shown = window.frame()
    assert len(window.click(S.MDT_EXPORT_LIBRARY)) == len(shown) + 1
    assert window.dialogs.opened == []


# VisuControl files


def test_visucontrol_file_canceled_wrong_and_not_writable(
    project: ProjectService,
    window: Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        project, "mdt_dca_profile", lambda _: SimpleNamespace(kind="visucontrol")
    )
    monkeypatch.setattr(project, "export_mdt_visucontrol", lambda _node: b"config")
    load = Mock(side_effect=ValueError("Not a configuration"))
    monkeypatch.setattr(project, "import_mdt_visucontrol", load)
    path = tmp_path / "panel.etsvcp"
    window.click(S.PLUGIN_NATIVE_IMPORT)
    window.dialogs.answer(None)
    assert window.frame() == []
    window.click(S.PLUGIN_NATIVE_IMPORT)
    window.dialogs.answer([str(path)])  # it does not exist
    assert len(window.frame()) == 1
    load.assert_not_called()
    path.write_bytes(b"wrong")
    window.click(S.PLUGIN_NATIVE_IMPORT)
    window.dialogs.answer([str(path)])
    assert window.frame() == ["Not a configuration"]
    load.assert_called_once_with(window.device.node_id, b"wrong")

    window.click(S.PLUGIN_NATIVE_EXPORT)
    window.dialogs.answer(None)
    assert window.frame() == []
    window.click(S.PLUGIN_NATIVE_EXPORT)
    window.dialogs.answer(str(tmp_path / "no folder" / "panel.etsvcp"))
    window.frame()
    assert len(window.frame()) == 1
    assert path.read_bytes() == b"wrong"


# Bus operations


def test_reading_starts_only_after_the_question(
    project: ProjectService, window: Window
) -> None:
    queue, ended = queue_with_result()
    window.panel = mdt_dca.MdtDcaPanel(queue, connected=lambda: True)
    question = S.MDT_READ_SYMBOLS_CONFIRM.format(
        address=window.device.individual_address
    )
    # A device without symbols is asked about once by itself.
    assert question in window.frame()
    assert question not in window.click(S.BTN_CANCEL)
    assert question in window.click(S.MDT_READ_SYMBOLS_BUTTON)
    window.click(S.BTN_CANCEL)
    queue.assert_not_called()
    window.click(S.MDT_READ_SYMBOLS_BUTTON)
    window.click(M.MDT_READ_SYMBOLS)
    queue.assert_called_once_with(window.device.node_id, "read_mdt_symbols")
    # One at a time.
    assert question not in window.click(S.MDT_READ_SYMBOLS_BUTTON)
    ended.set_result(SimpleNamespace(message="", result=20))
    window.frame()
    assert question in window.click(S.MDT_READ_SYMBOLS_BUTTON)


@pytest.mark.parametrize("defaults", [False, True])
def test_programming_sends_the_symbols_shown_after_the_question(
    project: ProjectService, window: Window, defaults: bool
) -> None:
    attach_defaults(project)
    node = window.device.node_id
    project.set_mdt_symbol(node, 1, image((1, 1)).hex())
    queue, _ended = queue_with_result()
    window.panel = mdt_dca.MdtDcaPanel(queue)
    if not defaults:
        window.click(S.MDT_INCLUDE_DEFAULTS, x=0.02)
    question = S.MDT_PROGRAM_ALL_CONFIRM if defaults else S.MDT_PROGRAM_CONFIRM
    assert question in window.click(M.MDT_PROGRAM_SYMBOLS)
    assert question not in window.click(S.BTN_CANCEL)
    queue.assert_not_called()
    window.click(M.MDT_PROGRAM_SYMBOLS)
    window.click(S.DALI_CONTINUE)
    symbols = {
        slot: encode_symbol(WHITE if slot % 2 else BLACK)
        for slot in range(20 if defaults else 0)
    } | {1: encode_symbol(image((1, 1)))}
    queue.assert_called_once_with(
        node,
        "mdt_symbols",
        writes=True,
        symbols=symbols,
        include_defaults=defaults,
        synchronize=False,
    )
    # One at a time.
    window.click(M.MDT_COMPARE_SYMBOLS)
    window.click(M.MDT_SYNCHRONIZE_SYMBOLS)
    assert question not in window.click(M.MDT_PROGRAM_SYMBOLS)
    queue.assert_called_once()


def test_incomplete_symbols_are_neither_compared_nor_sent(
    project: ProjectService, window: Window
) -> None:
    project.set_mdt_symbol(window.device.node_id, 0, BLACK.hex())
    queue, _ended = queue_with_result()
    window.panel = mdt_dca.MdtDcaPanel(queue)
    window.click(M.MDT_COMPARE_SYMBOLS)
    window.click(M.MDT_SYNCHRONIZE_SYMBOLS)
    assert S.MDT_PROGRAM_ALL_CONFIRM not in window.click(M.MDT_PROGRAM_SYMBOLS)
    queue.assert_not_called()


def test_the_question_for_one_device_does_not_program_another(
    project: ProjectService, window: Window
) -> None:
    add_second_device(project)
    attach_defaults(project)
    queue, _ended = queue_with_result()
    window.panel = mdt_dca.MdtDcaPanel(queue)
    window.click(M.MDT_PROGRAM_SYMBOLS)
    window.shown = 1
    for _ in range(12):
        window.frame()
    if S.MDT_PROGRAM_ALL_CONFIRM in window.texts:
        window.click(S.DALI_CONTINUE)
    queue.assert_not_called()


def test_a_result_shows_for_the_device_it_came_from(
    project: ProjectService, window: Window
) -> None:
    add_second_device(project)
    attach_defaults(project)
    queue, ended = queue_with_result()
    window.panel = mdt_dca.MdtDcaPanel(queue)
    before = window.frame()
    window.click(M.MDT_COMPARE_SYMBOLS)
    queue.assert_called_once()
    window.shown = 1
    other = window.frame()
    ended.set_result(SimpleNamespace(message="Two differ", result={0: True, 1: False}))
    assert window.frame() == other
    window.shown = 0
    names = [s["name"] for s in project.mdt_symbols(window.device.node_id)["slot_info"]]
    window.frame()
    assert sorted(window.frame()) == sorted(
        [
            *before,
            f"{names[0]}: {S.GENERIC_PLUGIN_MATCH}",
            f"{names[1]}: {S.MDT_SYMBOL_DIFFERS}",
            "Two differ",
        ]
    )


def test_a_refused_start_is_told(project: ProjectService, window: Window) -> None:
    attach_defaults(project)
    queue = Mock(side_effect=ValueError("Device has gone"))
    window.panel = mdt_dca.MdtDcaPanel(queue)
    assert "Device has gone" in window.click(M.MDT_COMPARE_SYMBOLS)
    window.click(S.MDT_READ_SYMBOLS_BUTTON)
    assert "Device has gone" in window.click(M.MDT_READ_SYMBOLS)
    assert [call.args[1] for call in queue.call_args_list] == [
        "mdt_symbols",
        "read_mdt_symbols",
    ]


@pytest.mark.parametrize("blocked", [False, True])
def test_nothing_is_sent_without_a_connection_or_while_writes_are_blocked(
    project: ProjectService,
    window: Window,
    monkeypatch: pytest.MonkeyPatch,
    blocked: bool,
) -> None:
    attach_defaults(project)
    connection = ConnectionService()
    log = LogService()
    connection.set_logger(Logger(log, "connection"))
    sent = Mock(side_effect=AssertionError("reached the bus"))
    monkeypatch.setattr(connection, "run_async", sent)
    if blocked:
        connection.set_connection(Mock(), None)
        connection.block_bus_writes = True
    api = PluginAPI(1, project, Mock(), connection, log)
    window.panel = mdt_dca.MdtDcaPanel(
        OperationsService(api).enqueue_action,
        connected=lambda: connection.xknx is not None,
    )
    reason = "Block Bus Writes" if blocked else M.SCRIPT_NOT_CONNECTED

    def told() -> bool:
        window.frame()
        return any(reason in text for text in window.frame())

    assert not told()
    window.click(M.MDT_SYNCHRONIZE_SYMBOLS)
    assert told()
    window.panel._states.clear()
    window.click(M.MDT_PROGRAM_SYMBOLS)
    window.click(S.DALI_CONTINUE)
    assert told()
    if not blocked:  # these two only read
        window.panel._states.clear()
        window.click(M.MDT_COMPARE_SYMBOLS)
        assert told()
        window.panel._states.clear()
        window.click(S.MDT_READ_SYMBOLS_BUTTON)
        window.click(M.MDT_READ_SYMBOLS)
        assert told()
    sent.assert_not_called()
