"""An error while something is drawn does not end the app, on the desktop and in the browser UI:
the rest is drawn on, and the error is in the log, with its traceback, and shown as a toast."""

from __future__ import annotations

import multiprocessing
import os
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui import draw_guard, main, web
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app.log_file import set_session_log
from xknxeditor.app.plugins.logger.service import LogRecord, LogService
from xknxeditor.proj import ProjectWriteError, WriteProblem

_FRAMES = 8
# Hello_imgui lays the panels out in the first frame and draws them from the second one on.
_PANEL_FRAMES = _FRAMES - 1


def _left_half_drawn() -> None:
    """Fail with a window, an ID and a style open."""
    imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(1, 0, 0, 1))
    imgui.push_id("open")
    imgui.begin_child("##inner", imgui.ImVec2(50, 50))
    raise KeyError("boom")


def _fails_in_enabled_controls() -> None:
    imgui.begin_disabled(False)
    raise KeyError("boom")


def _fails_in_disabled_controls() -> None:
    imgui.begin_disabled(True)
    raise KeyError("boom")


def _fails_in_a_dialog() -> None:
    """Fail in the enabled controls of a dialog, scrolled content included."""
    if not imgui.is_popup_open("dialog"):
        imgui.open_popup("dialog")
    if imgui.begin_popup_modal("dialog")[0]:
        imgui.begin_child("##inner", imgui.ImVec2(50, 50))
        _fails_in_enabled_controls()


def _child_left_open() -> None:
    imgui.begin_child("##inner", imgui.ImVec2(50, 50))


def _one_pop_too_many() -> None:
    imgui.pop_id()


class _App:
    """An app with two panels, menus and overlays on hello_imgui's own frames, in one of which
    (``where``) ``fail`` is called in every frame. ``drawn`` counts what was drawn to its end."""

    def __init__(self, where: str, fail: Callable[[], None], *, browser: bool) -> None:
        self.drawn: Counter[str] = Counter()
        self.style_colors: set[int] = set()
        self.opacities: set[float] = set()
        self._where = where
        self._fail = fail
        self._browser = browser

    def run(self) -> None:
        params = hello_imgui.RunnerParams()
        web.windowless(params)
        params.fps_idling.enable_idling = False
        params.ini_disable = True
        window_params = params.imgui_window_params
        window_params.default_imgui_window_type = (
            hello_imgui.DefaultImGuiWindowType.provide_full_screen_dock_space
        )
        window_params.show_menu_bar = True
        split = hello_imgui.DockingSplit()
        split.initial_dock = "MainDockSpace"
        split.new_dock = "LeftSpace"
        split.direction = imgui.Dir.left
        params.docking_params.docking_splits = [split]
        windows: list[hello_imgui.DockableWindow] = []
        for name, dock in (("broken", "LeftSpace"), ("other", "MainDockSpace")):
            window = hello_imgui.DockableWindow()
            window.label = f"{name}###{name}"
            window.dock_space_name = dock
            window.gui_function = self._draws(name)
            windows.append(window)
        params.docking_params.dockable_windows = windows
        callbacks = params.callbacks
        callbacks.load_additional_fonts = lambda: None
        callbacks.post_init = self._post_init
        callbacks.show_menus = self._draws("menus")
        callbacks.post_render_dockable_windows = self._draws("overlays")
        callbacks.after_swap = self._after_frame
        callbacks.before_exit = lambda: self.drawn.update(["exit"])
        draw_guard.protect_drawing(
            params, self._draws("toasts"), lambda _error: self.drawn.update(["told"])
        )
        hello_imgui.run(params)

    def _post_init(self) -> None:
        io = imgui.get_io()
        # Without a renderer nobody takes the font's texture.
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.config_error_recovery_enable_assert = not self._browser

    def _after_frame(self) -> None:
        self.drawn["frames"] += 1
        self.style_colors.add(len(imgui.get_current_context().color_stack))
        self.opacities.add(imgui.get_style().alpha)
        if self.drawn["frames"] == _FRAMES:
            hello_imgui.get_runner_params().app_shall_exit = True

    def _draws(self, name: str) -> Callable[[], None]:
        def draw() -> None:
            imgui.text(name)
            if name == self._where:
                self._fail()
            self.drawn[name] += 1

        return draw


def _run_app(
    where: str, fail: Callable[[], None], browser: bool
) -> tuple[Counter[str], set[int], list[LogRecord]]:
    """What an :class:`_App` drew, the style colors left after its frames, its logged errors."""
    set_session_log(open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115 - kept for the run
    log = LogService()
    app = _App(where, fail, browser=browser)
    app.run()
    return app.drawn, app.style_colors, _errors(log)


def _opacities(
    where: str, fail: Callable[[], None], browser: bool
) -> tuple[Counter[str], set[float]]:
    """What an :class:`_App` drew, and the opacities of the whole app after its frames."""
    set_session_log(open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115 - kept for the run
    app = _App(where, fail, browser=browser)
    app.run()
    return app.drawn, app.opacities


@pytest.fixture(scope="module")
def process() -> Iterator[ProcessPoolExecutor]:
    """Hello_imgui runs in a process of its own: what it leaves behind would change the results
    of other tests (e.g. of the textures)."""
    with ProcessPoolExecutor(1, multiprocessing.get_context("spawn")) as executor:
        yield executor


def _not_saved() -> None:
    raise ProjectWriteError(WriteProblem.FULL, "the disk is full")


def _errors(log: LogService) -> list[LogRecord]:
    return [r for r in log.get_records() if r.level == "error"]


@pytest.mark.parametrize("browser", [False, True], ids=["desktop", "browser"])
@pytest.mark.parametrize("where", ["broken", "menus", "overlays"])
def test_the_app_goes_on_after_an_error(
    process: ProcessPoolExecutor, where: str, browser: bool
) -> None:
    drawn, style_colors, errors = process.submit(
        _run_app, where, _left_half_drawn, browser
    ).result()

    # Every other part is drawn in every frame, with no style left over, and the app exits as usual.
    expected = {
        "broken": _PANEL_FRAMES,
        "other": _PANEL_FRAMES,
        "menus": _FRAMES,
        "overlays": _FRAMES,
        # Part of the overlays: drawn on their own only when those fail.
        "toasts": _FRAMES if where == "overlays" else 0,
        "exit": 1,
    } | {where: 0}
    assert {name: drawn[name] for name in expected} == expected
    assert style_colors == {0}
    # In every frame the same error: logged once, with the traceback, and shown as a toast.
    (record,) = errors
    assert record.payload["where"] == where
    assert "_left_half_drawn" in record.traceback
    assert (
        log_toast(record.level, record.plugin, record.event, record.payload)
        == "[app] internal error: KeyError: 'boom'"
    )


@pytest.mark.parametrize("browser", [False, True], ids=["desktop", "browser"])
@pytest.mark.parametrize("where", ["broken", "menus", "overlays"])
def test_something_left_open_is_an_error_too(
    process: ProcessPoolExecutor, where: str, browser: bool
) -> None:
    drawn, _, errors = process.submit(
        _run_app, where, _child_left_open, browser
    ).result()

    assert drawn["other"] == _PANEL_FRAMES
    assert drawn["exit"] == 1
    (record,) = errors
    assert record.payload["where"] == where
    assert "Missing EndChild" in record.payload["error"]


@pytest.mark.parametrize("browser", [False, True], ids=["desktop", "browser"])
@pytest.mark.parametrize(
    ("where", "fail"),
    [
        ("broken", _fails_in_enabled_controls),
        ("menus", _fails_in_enabled_controls),
        ("overlays", _fails_in_enabled_controls),
        ("overlays", _fails_in_a_dialog),
        ("broken", _fails_in_disabled_controls),
    ],
)
def test_the_app_stays_visible_after_an_error_in_controls_that_can_be_disabled(
    process: ProcessPoolExecutor, where: str, fail: Callable[[], None], browser: bool
) -> None:
    drawn, opacities = process.submit(_opacities, where, fail, browser).result()

    assert opacities == {1.0}
    assert drawn["frames"] == _FRAMES
    assert drawn["other"] == _PANEL_FRAMES
    assert drawn["exit"] == 1


@pytest.mark.parametrize("where", ["broken", "menus", "overlays"])
def test_a_change_that_is_not_saved_is_no_internal_error(
    process: ProcessPoolExecutor, where: str
) -> None:
    drawn, _, errors = process.submit(_run_app, where, _not_saved, False).result()

    assert drawn["other"] == _PANEL_FRAMES
    assert drawn["told"] == (_PANEL_FRAMES if where == "broken" else _FRAMES)
    assert errors == []


def test_a_misuse_imgui_raises_does_not_end_the_desktop_app(
    process: ProcessPoolExecutor,
) -> None:
    drawn, _, errors = process.submit(
        _run_app, "overlays", _one_pop_too_many, False
    ).result()

    assert drawn["other"] == _PANEL_FRAMES
    (record,) = errors
    assert "PopID" in record.payload["error"]


def test_an_error_that_stays_is_reported_again_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [100.0]
    monkeypatch.setattr(draw_guard.time, "monotonic", lambda: now[0])
    log = LogService()
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(800, 600)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        panel = draw_guard.guarded("panel", _left_half_drawn)
        reports: list[int] = []
        for now[0] in (100.0, 109.0, 111.0):
            imgui.new_frame()
            panel()
            imgui.render()
            reports.append(len(_errors(log)))
        # Imgui's own checks are as they were.
        assert io.config_error_recovery_enable_assert
    finally:
        imgui.destroy_context(context)
    assert reports == [1, 1, 2]


def test_the_log_has_no_local_variables(capsys: pytest.CaptureFixture[str]) -> None:
    """A dialog that fails may hold a password: only the code is in the log."""
    log = LogService()

    def dialog() -> None:
        password = "".join(["sec", "ret"])
        raise KeyError(len(password))

    try:
        dialog()
    except KeyError:
        draw_guard.logger.exception("internal error")
    (record,) = _errors(log)
    out = capsys.readouterr().out
    assert "in dialog" in out and "in dialog" in record.traceback
    assert "secret" not in out + record.traceback


_Run = Callable[[hello_imgui.RunnerParams], None]


@pytest.fixture
def start_desktop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Callable[[_Run], None]:
    """Starts the desktop app up to hello_imgui, whose ``run`` is the function given, with one
    panel, the menus and the overlays all failing."""
    protect_drawing = main.KnxGuiApp.protect_drawing
    panel = MagicMock(label="Buildings", dock="LeftSpace", render=_left_half_drawn)
    panel.name = "buildings"
    app = MagicMock(
        gui_menu=_left_half_drawn,
        render_overlays=_left_half_drawn,
        bottom_expanded=False,
    )
    app.get_all_panels.return_value = [panel]
    app.protect_drawing = lambda params: protect_drawing(app, params)
    monkeypatch.setattr(sys, "argv", ["editor"])
    monkeypatch.setattr(main, "KnxGuiApp", lambda _catalog: app)
    patch_app_global(monkeypatch, "config_dir", lambda: tmp_path)
    patch_app_global(monkeypatch, "load_settings", lambda _name: {})
    patch_app_global(monkeypatch, "save_settings", lambda *_: None)
    for name in ("set_locale", "set_product_language", "remove_old_product_cache"):
        patch_app_global(monkeypatch, name, lambda _value: None)
    monkeypatch.setattr(main, "_detect_locale", lambda: "en")
    monkeypatch.setattr(main, "install_bidi", lambda: None)
    monkeypatch.setattr(main.mac_open, "supported", lambda **_: False)

    def start(run: _Run) -> None:
        monkeypatch.setattr(main.hello_imgui, "run", run)
        main._main()

    return start


def test_the_desktop_app_guards_its_panels_menus_and_overlays(
    start_desktop: Callable[[_Run], None],
) -> None:
    log = LogService()

    def one_frame(params: hello_imgui.RunnerParams) -> None:
        context = imgui.create_context()
        try:
            io = imgui.get_io()
            io.display_size = imgui.ImVec2(800, 600)
            io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
            imgui.new_frame()
            for window in params.docking_params.dockable_windows:
                window.gui_function()
            params.callbacks.show_menus()
            params.callbacks.post_render_dockable_windows()
            imgui.render()
        finally:
            imgui.destroy_context(context)

    start_desktop(one_frame)
    assert [r.payload["where"] for r in _errors(log)] == [
        "buildings",
        "menus",
        "overlays",
    ]


def test_a_start_without_graphics_is_still_explained(
    start_desktop: Callable[[_Run], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    monkeypatch.setattr(main, "_show_graphics_error", shown.append)

    def fails(message: str) -> _Run:
        def run(_params: hello_imgui.RunnerParams) -> None:
            raise RuntimeError(message)

        return run

    with pytest.raises(SystemExit) as exit_:
        start_desktop(fails("Failed to create temporary window"))
    assert exit_.value.code == 1
    assert shown == ["Failed to create temporary window"]
    # Anything else hello_imgui raises is not taken for that.
    with pytest.raises(RuntimeError, match="something else"):
        start_desktop(fails("something else"))
    assert len(shown) == 1
