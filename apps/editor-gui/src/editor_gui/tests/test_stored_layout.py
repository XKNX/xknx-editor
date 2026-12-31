"""The layout the user made (tabs moved to other sections, section sizes) is there again after a
restart; the default layout comes at the first start, with a new panel or a new default layout."""

from __future__ import annotations

import multiprocessing
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui import classic as main
from editor_gui import web
from editor_gui.classic import KnxGuiApp, create_docking_splits
from editor_gui.stored_layout import drop_damaged_layout
from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.app.tests.full_disk_support import fill_disk

_PANELS = {
    "buildings": "LeftSpace",
    "editor": "MainDockSpace",
    "device": "DeviceSpace",
    "comment": "DeviceSpace",
    "operations": "RightSpace",
    "monitor": "BottomSpace",
}
_FRAMES = 12
_VERSION = main._LAYOUT_VERSION  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The app's settings in a folder of the test."""
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    return tmp_path


def _node(name: str) -> imgui.internal.DockNode:
    return imgui.internal.find_window_by_name(f"{name.title()}###{name}").dock_node


def _move_tab_and_sizes() -> None:
    """As the user does: Comment into the main section, the upper left section made smaller."""
    internal = imgui.internal
    internal.dock_builder_dock_window("Comment###comment", _node("editor").id_)
    for name, height in (("buildings", 200.0), ("monitor", 500.0)):
        node = _node(name)
        internal.dock_builder_set_node_size(node.id_, imgui.ImVec2(node.size.x, height))


def _keep_sections() -> None:
    main._keep_window_sections(  # pyright: ignore[reportPrivateUsage]
        hello_imgui.get_runner_params().docking_params
    )


def _start(
    ini: Path, panels: dict[str, str], change: Callable[[], None] | None = None
) -> tuple[dict[str, str], float, dict[str, str]]:
    """Start and end an app with ``panels`` and its layout in ``ini``, ``change`` made on the way.
    Returns the panel each one shares its section with (the first in it), the upper left
    section's share of its column, and the section names the panels have at the end."""
    params = hello_imgui.RunnerParams()
    web.windowless(params)
    params.fps_idling.enable_idling = False
    params.ini_folder_type = hello_imgui.IniFolderType.absolute_path
    params.ini_filename = str(ini)
    params.imgui_window_params.default_imgui_window_type = (
        hello_imgui.DefaultImGuiWindowType.provide_full_screen_dock_space
    )
    docking = params.docking_params
    docking.docking_splits = create_docking_splits()
    windows: list[hello_imgui.DockableWindow] = []
    for name, dock in panels.items():
        window = hello_imgui.DockableWindow()
        window.label = f"{name.title()}###{name}"
        window.dock_space_name = dock
        window.gui_function = lambda: None
        windows.append(window)
    docking.dockable_windows = windows
    main._use_stored_layout(docking, ini)  # pyright: ignore[reportPrivateUsage]
    frames = 0
    beside: dict[str, str] = {}
    share = 0.0

    def post_init() -> None:
        # Without a renderer nobody takes the font's texture.
        imgui.get_io().backend_flags |= imgui.BackendFlags_.renderer_has_textures

    def after_frame() -> None:
        nonlocal frames, share
        frames += 1
        if frames == _FRAMES // 2 and change is not None:
            change()
        if frames < _FRAMES:
            return
        first: dict[int, str] = {}
        for name in panels:
            beside[name] = first.setdefault(_node(name).id_, name)
        upper, lower = _node("buildings").size.y, _node("monitor").size.y
        share = upper / (upper + lower)
        hello_imgui.get_runner_params().app_shall_exit = True

    params.callbacks.load_additional_fonts = lambda: None
    params.callbacks.post_init = post_init
    params.callbacks.after_swap = after_frame
    hello_imgui.run(params)
    names = {
        w.label.split("###")[-1]: w.dock_space_name for w in docking.dockable_windows
    }
    return beside, share, names


@pytest.fixture(scope="module")
def process() -> Iterator[ProcessPoolExecutor]:
    """Hello_imgui runs in a process of its own: what it leaves behind would change the results
    of other tests."""
    with ProcessPoolExecutor(1, multiprocessing.get_context("spawn")) as executor:
        yield executor


def test_restarts_keep_moved_tabs_and_section_heights(
    process: ProcessPoolExecutor, tmp_path: Path
) -> None:
    ini = tmp_path / "layout.ini"
    beside, default_share, _ = process.submit(_start, ini, _PANELS).result()
    assert beside["comment"] == "device"
    assert default_share == pytest.approx(0.655, abs=0.01)

    process.submit(_start, ini, _PANELS, _move_tab_and_sizes).result()
    for _ in range(3):
        beside, share, _ = process.submit(_start, ini, _PANELS).result()
        assert beside["comment"] == "editor"
        assert beside["device"] == "device"
        assert share == pytest.approx(200 / 700, abs=0.01)


def _tabs_in_windows_of_their_own() -> None:
    """As the user does: Device and Comment dragged out into one window, and three more tabs
    into another, which is split."""
    internal = imgui.internal
    for names, split in (
        (("device", "comment"), False),
        (("editor", "operations"), True),
    ):
        window = internal.dock_builder_add_node(0)
        internal.dock_builder_set_node_pos(window, imgui.ImVec2(200, 150))
        internal.dock_builder_set_node_size(window, imgui.ImVec2(400, 300))
        sections = [window, window]
        if split:
            halves = internal.dock_builder_split_node(window, imgui.Dir.left, 0.5)
            sections = [halves.id_at_dir, halves.id_at_opposite_dir]
        for name, section in zip(names, sections, strict=True):
            internal.dock_builder_dock_window(f"{name.title()}###{name}", section)
        internal.dock_builder_finish(window)


def test_tabs_dragged_out_into_windows_of_their_own_stay_there(
    process: ProcessPoolExecutor, tmp_path: Path
) -> None:
    ini = tmp_path / "layout.ini"
    process.submit(_start, ini, _PANELS, _tabs_in_windows_of_their_own).result()
    for _ in range(2):
        stored = ini.read_text(encoding="utf-8")
        nodes = [
            line for line in stored.splitlines() if line.lstrip().startswith("Dock")
        ]
        nodes = [line for line in nodes if " ID=" in line]
        without_parent = [line for line in nodes if " Parent=" not in line]
        # The dock space and the two windows, one of them before it.
        assert len(without_parent) == 3
        assert without_parent[0].lstrip().startswith("DockNode")
        assert not drop_damaged_layout(ini)
        assert ini.read_text(encoding="utf-8") == stored
        beside, _, _ = process.submit(_start, ini, _PANELS).result()
        assert beside["comment"] == "device"
        assert beside["editor"] == "editor"
        assert beside["operations"] == "operations"


def test_a_new_panel_gets_its_section(
    process: ProcessPoolExecutor, tmp_path: Path
) -> None:
    """A panel the stored layout does not know would be a window of its own, over the others."""
    ini = tmp_path / "layout.ini"
    process.submit(_start, ini, _PANELS).result()
    panels = {**_PANELS, "history": "RightSpace"}
    beside, _, _ = process.submit(_start, ini, panels).result()
    assert beside["history"] == "operations"


def test_a_tab_moved_to_the_main_section_belongs_to_it(
    process: ProcessPoolExecutor, tmp_path: Path
) -> None:
    """For a rebuild of the layout: the browser UI's smaller layouts, the wide bottom section."""
    ini = tmp_path / "layout.ini"
    process.submit(_start, ini, _PANELS, _move_tab_and_sizes).result()
    _, _, names = process.submit(_start, ini, _PANELS, _keep_sections).result()
    assert names == {**_PANELS, "comment": "MainDockSpace"}


def _use_stored(ini: Path, *names: str) -> hello_imgui.DockingLayoutCondition:
    params = hello_imgui.DockingParams()
    windows: list[hello_imgui.DockableWindow] = []
    for name in names:
        window = hello_imgui.DockableWindow()
        window.label = f"Title###{name}"
        windows.append(window)
    params.dockable_windows = windows
    main._use_stored_layout(params, ini)  # pyright: ignore[reportPrivateUsage]
    return params.layout_condition


def test_the_stored_layout_is_used_only_with_every_panel_in_it(tmp_path: Path) -> None:
    condition = hello_imgui.DockingLayoutCondition
    ini = tmp_path / "layout.ini"
    assert _use_stored(ini, "editor") == condition.application_start
    ini.write_text("[Window][editor]\nDockId=0x1\n\n[Window][device]\nDockId=0x2\n")
    assert _use_stored(ini, "editor", "device") == condition.never
    assert _use_stored(ini, "editor", "devi") == condition.application_start


def test_a_layout_to_be_built_anew_is_not_taken_from_the_file(tmp_path: Path) -> None:
    """After a change of the default layout, or when a smaller one of the browser UI is stored."""
    ini = tmp_path / "layout.ini"
    ini.write_text("[Window][editor]\nDockId=0x1\n")
    window = hello_imgui.DockableWindow()
    window.label = "Editor###editor"
    params = hello_imgui.DockingParams()
    params.dockable_windows = [window]
    params.layout_condition = hello_imgui.DockingLayoutCondition.application_start
    main._use_stored_layout(params, ini)  # pyright: ignore[reportPrivateUsage]
    assert (
        params.layout_condition == hello_imgui.DockingLayoutCondition.application_start
    )


def _app(form: str, wide_layout: dict[str, Any]) -> KnxGuiApp:
    return cast(
        KnxGuiApp,
        SimpleNamespace(
            _form=form,
            _wide_layout=wide_layout,
            bottom_expanded=True,
            _manufacturer_hidden=False,
            _hidden_tabs_restored=False,
        ),
    )


def _save_layout_state(app: KnxGuiApp) -> dict[str, Any]:
    KnxGuiApp._save_layout_state(app)  # pyright: ignore[reportPrivateUsage]
    return load_settings("app")


def test_the_end_saves_what_the_stored_layout_is(settings: Path) -> None:
    """Hello_imgui stores the layout only at the end of the app, so the settings that say which
    one it is are saved then too: after a crash they still fit the layout stored before."""
    wide = {"docks": {"comment": "MainDockSpace"}}
    save_settings("app", {"locale": "de", "wide_layout": {"docks": {}}})
    assert _save_layout_state(_app("rows", wide)) == {
        "locale": "de",
        "layout_version": _VERSION,
        "bottom_expanded": True,
        "wide_layout": wide,
    }
    assert "wide_layout" not in _save_layout_state(_app("wide", wide))


def test_the_end_saves_the_tabs_the_user_hid(
    settings: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """By their stable names; the ones the app hides itself come back by themselves."""
    windows = [
        SimpleNamespace(label=label, is_visible=visible)
        for label, visible in (
            ("Building###device", False),
            ("Manufacturer###manufacturer", False),
            ("Project Log###project_log", False),
            ("Editor###editor", True),
        )
    ]
    params = SimpleNamespace(docking_params=SimpleNamespace(dockable_windows=windows))
    monkeypatch.setattr(hello_imgui, "get_runner_params", lambda: params)
    app: Any = _app("wide", {})
    app._hidden_tabs_restored = True
    app._manufacturer_hidden = True
    assert _save_layout_state(app)["hidden_tabs"] == ["device"]
    app._manufacturer_hidden = False
    assert _save_layout_state(app)["hidden_tabs"] == ["device", "manufacturer"]


def test_the_app_saves_it_at_its_end() -> None:
    app = MagicMock()
    KnxGuiApp.shutdown(app)
    app._save_layout_state.assert_called_once_with()


def test_a_start_after_a_crash_builds_the_new_default_layout_again(
    settings: Path,
) -> None:
    save_settings("app", {"layout_version": _VERSION - 1})
    for _ in range(2):
        params = hello_imgui.DockingParams()
        main._apply_new_layout_once(params)  # pyright: ignore[reportPrivateUsage]
        assert (
            params.layout_condition
            == hello_imgui.DockingLayoutCondition.application_start
        )


_LAYOUT = """\
[Window][buildings]
Pos=0,23
Size=447,554
DockId=0x00000003,1

[Window][editor]
Pos=449,23
DockId=0x00000002,1

[Window][Debug##Default]
Pos=60,60

[Docking][Data]
DockSpace     ID=0xAFC85805 Window=0x079D3A04 Pos=0,23 Size=1440,848 Split=X
  DockNode    ID=0x00000001 Parent=0xAFC85805 SizeRef=447,848 Split=Y
    DockNode  ID=0x00000003 Parent=0x00000001 SizeRef=447,554 NoCloseButton=1 Selected=0x6A992A20
    DockNode  ID=0x00000004 Parent=0x00000001 SizeRef=447,1 Selected=0xAD22432D
  DockNode    ID=0x00000002 Parent=0xAFC85805 SizeRef=701,848 CentralNode=1

;;;<<<HelloImGui_Misc>>>;;;
[Theme]
Name=MicrosoftStyle
"""


@pytest.mark.parametrize(
    "old_and_new",
    [
        ("", ""),
        ("[Docking][Data]", "[Dockin"),  # nothing in it to stumble over
        (_LAYOUT, ""),
        ("DockId=0x00000003,1\n", ""),  # a panel in a window of its own
        ("Size=1440,848", "Size=32767,32767"),
        ("Pos=0,23 Size=1440", "Pos=-5,23 Size=1440"),
    ],
)
def test_a_usable_layout_file_is_left_as_it_is(
    tmp_path: Path, old_and_new: tuple[str, str]
) -> None:
    ini = tmp_path / "layout.ini"
    text = _LAYOUT.replace(*old_and_new) if old_and_new[0] else _LAYOUT
    ini.write_text(text, encoding="utf-8")
    assert not drop_damaged_layout(ini)
    assert ini.read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("DockSpace ", "DockNode  "),  # no dock space
        ("  DockNode    ID=0x00000002 Parent=0xAFC85805", "DockSpace ID=0x00000002"),
        ("Parent=0x00000001 SizeRef=447,554", "Parent=0x00000009 SizeRef=447,554"),
        ("ID=0x00000001 Parent=0xAFC85805", "ID=0x00000001 Parent=0x00000003"),
        ("ID=0x00000004", "ID=0x00000003"),  # two with one id
        ("Parent=0x00000001 SizeRef=447,1 ", "Parent=0x00000002 SizeRef=447,1 "),
        ("SizeRef=447,1 ", "SizeRef=447,0 "),
        ("SizeRef=447,1 ", "SizeRef=99999,1 "),
        ("SizeRef=701,848", "SizeRef=701,"),
        ("SizeRef=701,848", "\ufffd\ufffd"),
        ("DockId=", "DockIt="),  # no window in any section
        ("DockId=0x0000000", "DockId=0x0000007"),
    ],
)
def test_sections_that_do_not_fit_together_are_dropped(
    tmp_path: Path, old: str, new: str
) -> None:
    ini = tmp_path / "layout.ini"
    assert old in _LAYOUT
    ini.write_text(_LAYOUT.replace(old, new), encoding="utf-8")
    assert drop_damaged_layout(ini)
    text = ini.read_text(encoding="utf-8")
    assert "DockNode" not in text and "DockSpace" not in text
    # The windows and the theme stay.
    assert text.startswith("[Window][buildings]") and "Name=MicrosoftStyle" in text
    assert not drop_damaged_layout(ini)


def test_a_layout_file_cut_off_anywhere_has_no_broken_sections(tmp_path: Path) -> None:
    ini = tmp_path / "layout.ini"
    end = _LAYOUT.index(";;;<<<")
    for length in range(_LAYOUT.index("[Docking]"), end):
        ini.write_text(_LAYOUT[:length], encoding="utf-8")
        drop_damaged_layout(ini)
        left = ini.read_text(encoding="utf-8")
        # All of the sections or none.
        assert left.count("DockNode") in (0, 4), length


def test_the_rest_of_a_damaged_layout_file_survives_a_full_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ini = tmp_path / "layout.ini"
    ini.write_text("[Table]\nwidths\n\n[Docking][Data]\nbroken\n", encoding="utf-8")
    before = ini.read_bytes()
    with monkeypatch.context() as patch:
        fill_disk(patch)
        assert not drop_damaged_layout(ini)
    assert ini.read_bytes() == before
    assert drop_damaged_layout(ini)
    assert ini.read_text(encoding="utf-8") == "[Table]\nwidths\n\n"


def test_a_missing_layout_file_is_no_damaged_one(tmp_path: Path) -> None:
    assert not drop_damaged_layout(tmp_path / "layout.ini")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "layout",
    [
        {},
        {"docks": [1], "ratios": [1], "selected": 5},
        {"docks": {"editor": 5}, "ratios": {"left": "x"}, "selected": [["editor"]]},
        {"docks": {"editor": "Nowhere"}, "ratios": {"left": 9, "other": 0.5}},
    ],
)
def test_an_unusable_remembered_layout_is_the_default_one(
    layout: dict[str, Any],
) -> None:
    params = hello_imgui.DockingParams()
    window = hello_imgui.DockableWindow()
    window.label, window.dock_space_name = "Editor###editor", "MainDockSpace"
    params.dockable_windows = [window]
    main._restore_wide_layout(params, layout)  # pyright: ignore[reportPrivateUsage]

    def splits(params: hello_imgui.DockingParams) -> list[tuple[str, str, float]]:
        return [(s.initial_dock, s.new_dock, s.ratio) for s in params.docking_splits]

    default = hello_imgui.DockingParams()
    default.docking_splits = create_docking_splits()
    assert splits(params) == splits(default)
    (window,) = params.dockable_windows
    assert window.dock_space_name == "MainDockSpace"
    assert not window.focus_window_at_next_frame
