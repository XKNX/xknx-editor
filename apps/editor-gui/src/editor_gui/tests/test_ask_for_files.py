"""The app goes on with the answer of a file dialog, some frames after it was asked for."""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui import classic, file_dialogs, web
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S as PROJECT_S
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.project.ui import filter_table
from editor_gui.plugins.project.ui.filter_table import FilterTableDialog
from editor_gui.plugins.project.ui.group_address_import import GroupAddressImportDialog
from editor_gui.plugins.signing.ui import SigningPanel
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.project_file_names_support import _App, app, folder
from xknxeditor.app.plugins.project.service import CouplerFilterTable

# pyright: reportPrivateUsage=false, reportUnusedImport=false

__all__ = ["app", "folder"]


class _Dialogs:
    """The file dialogs asked for. They stay open until they are answered."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.asked: list[str] = []
        self._answer: Any = None
        for name in ("open_file", "save_file", "select_folder"):
            monkeypatch.setattr(file_dialogs, name, self._ask)

    def _ask(self, title: str, *_args: Any, **_options: Any) -> Any:
        self.asked.append(title)
        self._answer = None
        return SimpleNamespace(
            ready=lambda *_: self._answer is not None, result=lambda: self._answer
        )

    def answer(self, answer: list[str] | str) -> None:
        self._answer = answer


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> _Dialogs:
    return _Dialogs(monkeypatch)


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _frames(render: Callable[[], object], count: int = 3) -> None:
    for _ in range(count):
        imgui.new_frame()
        imgui.begin("Window")
        render()
        imgui.end()
        imgui.end_frame()


def _logged(app: _App) -> list[str]:
    log: Any = app._log
    return [record.event for record in log._service.get_records()]


def test_the_project_chosen_is_opened(app: _App, dialogs: _Dialogs) -> None:
    opened: list[str] = []
    app._do_open_project = opened.append  # type: ignore[method-assign]
    app._open_project()
    app._poll_dialogs()
    assert dialogs.asked == [S.FILE_DIALOG_PROJECT_TITLE] and opened == []
    dialogs.answer(["/house.xknx"])
    for _ in range(2):
        app._poll_dialogs()
    assert opened == ["/house.xknx"]
    assert _logged(app)[-2:] == [
        "project file dialog ready",
        "project file dialog result",
    ]


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_choosing_no_project_opens_none(
    app: _App, dialogs: _Dialogs, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    """On Linux the log tells what the dialog needs: it may not have been shown at all."""
    opened: list[str] = []
    app._do_open_project = opened.append  # type: ignore[method-assign]
    app._open_project()
    dialogs.answer([])
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", platform)
        app._poll_dialogs()
    assert opened == []
    told = "file dialog returned no selection" in _logged(app)
    assert told is (platform == "linux")


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("in_browser", [False, True])
def test_products_are_imported_from_what_the_url_window_chose(
    app: _App, dialogs: _Dialogs, monkeypatch: pytest.MonkeyPatch, in_browser: bool
) -> None:
    clicks = Clicks(monkeypatch, classic)
    patch_app_global(monkeypatch, "dialog_buttons", classic.dialog_buttons)
    if in_browser:
        monkeypatch.setattr(web, "active_hub", SimpleNamespace())
    started: list[object] = []
    app._start_files_import = started.append  # type: ignore[method-assign]
    app._start_folder_import = started.append  # type: ignore[method-assign]
    app._url_prompt_requested = True
    app._url_input = ""
    clicks.items.add(
        S.URL_PROMPT_CHOOSE_FILES if in_browser else S.URL_PROMPT_BROWSE_FOLDER
    )
    _frames(app._render_url_prompt_modal)
    title = S.FILES_IMPORT_TITLE if in_browser else S.FOLDER_IMPORT_TITLE
    assert dialogs.asked == [title]
    chosen = ["/a.knxprod", "/b.knxprod"] if in_browser else "/products"
    dialogs.answer(chosen)
    for _ in range(2):
        app._poll_dialogs()
    assert started == [chosen]


@pytest.mark.usefixtures("context")
def test_the_signing_key_is_read_from_the_file_chosen(
    dialogs: _Dialogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[str] = []
    monkeypatch.setattr(
        SigningPanel, "_start_extraction", lambda _self, path: started.append(path)
    )
    panel = SigningPanel()
    for answer in ([], ["/Knx.Ets.dll"]):
        panel.begin_extract()
        _frames(panel.render_contents)
        assert started == []
        dialogs.answer(answer)
        _frames(panel.render_contents)
    assert started == ["/Knx.Ets.dll"]


@pytest.mark.usefixtures("context")
def test_the_filter_table_is_written_to_the_file_chosen(
    dialogs: _Dialogs, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clicks = Clicks(monkeypatch, filter_table)
    dialog = FilterTableDialog(lambda _node: CouplerFilterTable("1.1.0", "Line", []))
    dialog.open(1)
    clicks.button = PROJECT_S.FILTER_TABLE_EXPORT
    _frames(dialog.render)
    assert dialogs.asked == [PROJECT_S.FILTER_TABLE_EXPORT]
    dialogs.answer(str(tmp_path / "table"))
    _frames(dialog.render)
    written = (tmp_path / "table.csv").read_text("utf-8-sig")
    assert written.startswith(PROJECT_S.GA_WRITE_ADDRESS)


@pytest.mark.usefixtures("context")
def test_one_file_of_group_addresses_is_asked_for_at_a_time(
    dialogs: _Dialogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    imported: list[Path] = []
    dialog = GroupAddressImportDialog()
    monkeypatch.setattr(dialog, "import_file", imported.append)
    dialog.start()
    dialog.start()
    assert dialogs.asked == [PROJECT_S.GA_IMPORT_TITLE]
    dialogs.answer([])
    _frames(dialog.render)
    dialog.start()
    assert len(dialogs.asked) == 2
    dialogs.answer(["/addresses.csv"])
    _frames(dialog.render)
    assert imported == [Path("/addresses.csv")]


def test_one_triton_file_is_asked_for_at_a_time(dialogs: _Dialogs) -> None:
    plugin = object.__new__(ProjectPlugin)
    plugin._triton_files = file_dialogs.Asked()
    project = MagicMock(generation=1)
    project.export_triton_prj.return_value = b"prj"
    plugin._api = MagicMock(project=project)
    device = MagicMock(individual_address="1.1.1")
    for _ in range(2):
        plugin._handle_import_prj(device)
        plugin._handle_export_prj(device)
    assert dialogs.asked == [
        PROJECT_S.PLUGIN_PARAMS_LOAD_PRJ,
        PROJECT_S.PLUGIN_PARAMS_EXPORT_PRJ,
    ]


def test_each_open_dialog_is_answered_for_itself() -> None:
    """Two dialogs may be open at once. Asked again about the same, the first is forgotten."""
    answers: dict[str, Any] = {}
    done: list[str] = []
    files = file_dialogs.Asked()

    def ask(name: str, about: str) -> None:
        files.ask(
            SimpleNamespace(
                ready=lambda: name in answers, result=lambda: answers[name]
            ),
            lambda answer: done.append(f"{name}: {answer}"),
            cancelled=lambda: done.append(f"{name}: cancelled"),
            about=about,
        )

    assert not files.waiting()
    ask("first", "open")
    ask("second", "save")
    ask("third", "open")
    files.poll()
    assert done == [] and files.waiting("open") and files.waiting("save")
    answers.update(first="a", second="")
    files.poll()
    assert done == ["second: cancelled"]
    assert files.waiting() and files.waiting("open") and not files.waiting("save")
    answers["third"] = "b"
    for _ in range(2):
        files.poll()
    assert done == ["second: cancelled", "third: b"] and not files.waiting()


def test_an_answer_may_ask_again_or_fail() -> None:
    files = file_dialogs.Asked()
    answered: Any = SimpleNamespace(ready=lambda: True, result=lambda: "a")
    open_: Any = SimpleNamespace(ready=lambda: False, result=str)
    files.ask(answered, lambda _answer: files.ask(open_, print))
    files.poll()
    assert files.waiting()

    def fail(_answer: str) -> None:
        raise OSError("disk full")

    files.ask(answered, fail)
    with pytest.raises(OSError, match="disk full"):
        files.poll()
    # Not run again in every frame.
    assert not files.waiting()
