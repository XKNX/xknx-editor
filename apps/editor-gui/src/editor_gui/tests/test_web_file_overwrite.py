"""The browser UI's save dialog asks before it replaces a file of the file folder, as the system's
own dialogs do."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import file_dialogs, web
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S
from editor_gui.web import dialogs
from editor_gui.web.dialogs import WebSaveFile
from editor_gui.web.server import WebHub
from editor_gui.widgets import replace_file

_KEYRING = ["Keyring", "*.knxkeys", "All files", "*"]


class _Page:
    """The browser UI with one save dialog, with ``old.knxkeys`` in its file folder."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        self.hub = WebHub(folder)
        self.clicks = clicks
        self.old = self.hub.files.root / "old.knxkeys"
        self.old.write_bytes(b"old")
        self.offered: list[Path] = []
        self.hub.chosen = self._chosen  # type: ignore[method-assign]

    def _chosen(self, path: Path, *, download: bool) -> None:
        if download:
            self.offered.append(path)

    def ask(
        self,
        name: str,
        filters: list[str] | None = None,
        options: pfd.opt = pfd.opt.none,
    ) -> WebSaveFile:
        dialog = file_dialogs.save_file("Export", name, filters, options)
        assert isinstance(dialog, WebSaveFile)
        self.frames()
        return dialog

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            self.hub.host.draw()
            imgui.render()
            for texture in imgui.get_platform_io().textures:
                if texture.status != imgui.ImTextureStatus.ok:
                    texture.set_tex_id(1)
                    texture.set_status(imgui.ImTextureStatus.ok)

    def press(self, button: str) -> None:
        self.clicks.button = button
        self.frames()
        assert self.clicks.button is None, f"no button {button}"


@pytest.fixture
def page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Page]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = _Page(tmp_path / "files", Clicks(monkeypatch, dialogs, replace_file))
    monkeypatch.setattr(web, "active_hub", made.hub)
    monkeypatch.setattr(dialogs, "_remember_download", lambda *_args: None)
    yield made
    imgui.destroy_context(context)


@pytest.mark.parametrize(
    ("name", "filters"),
    [
        ("old.knxkeys", _KEYRING),
        ("old", _KEYRING),  # the extension is added
        ("old.knxkeys", None),
    ],
)
def test_an_existing_file_is_replaced_only_after_the_question(
    page: _Page, name: str, filters: list[str] | None
) -> None:
    dialog = page.ask(name, filters)
    page.press(S.WEB_SAVE)
    assert not dialog.ready() and page.offered == []
    page.press(S.BTN_OVERWRITE)
    assert dialog.ready() and dialog.result() == str(page.old)
    assert page.hub.host.items == []


def test_the_dialog_stays_open_when_the_file_is_not_to_be_replaced(
    page: _Page,
) -> None:
    dialog = page.ask("old.knxkeys", _KEYRING)
    page.press(S.WEB_SAVE)
    page.press(S.BTN_CANCEL)  # of the question
    assert not dialog.ready()
    dialog._name = "new"  # pyright: ignore[reportPrivateUsage]
    page.press(S.WEB_SAVE)
    assert dialog.result() == str(page.old.with_name("new.knxkeys"))
    assert page.old.read_bytes() == b"old"


def test_a_double_click_on_a_file_asks_too(
    page: _Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = page.ask("new.knxkeys", _KEYRING)
    real = dialogs._entries_table  # pyright: ignore[reportPrivateUsage]
    entry = page.hub.files.files()[0]

    def clicked(*args: object, **kwargs: object) -> object:
        real(*args, **kwargs)  # type: ignore[arg-type]
        return entry, True, None

    with monkeypatch.context() as patch:
        patch.setattr(dialogs, "_entries_table", clicked)
        page.frames(1)
    page.frames()
    assert not dialog.ready()
    page.press(S.BTN_OVERWRITE)
    assert dialog.result() == str(page.old)


def test_a_new_file_needs_no_question(page: _Page) -> None:
    dialog = page.ask("new", _KEYRING)
    page.press(S.WEB_SAVE)
    assert dialog.result() == str(page.old.with_name("new.knxkeys"))


def test_a_caller_that_asks_itself_gets_the_path_at_once(page: _Page) -> None:
    """New Project, Save As, imports and exports ask with a dialog of the app."""
    dialog = page.ask("old.knxkeys", _KEYRING, pfd.opt.force_overwrite)
    page.press(S.WEB_SAVE)
    assert dialog.result() == str(page.old)
