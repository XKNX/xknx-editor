"""The browser UI's file dialogs open, replace and delete only the file they show, and nothing the
browser sends gets out of the file folder. Used with real mouse, finger and key input."""

from __future__ import annotations

import json
import os
import zipfile
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest
from imgui_bundle import imgui
from starlette.testclient import TestClient

from editor_gui import web
from editor_gui.strings import S
from editor_gui.web import dialogs, server
from editor_gui.web.dialogs import (
    WebDialog,
    WebOpenFile,
    WebSaveFile,
    WebSelectFolder,
)
from editor_gui.web.files import FileInUseError, held_open, safe_name, zip_folder
from editor_gui.web.server import WebHub
from editor_gui.web.touch import ImGuiTouchUi, TouchGestures
from xknxeditor.app.settings import save_settings

_KEY = imgui.Key
_CTRL = imgui.Key.reserved_for_mod_ctrl
_TYPES = ["Keyring", "*.knxkeys", "All files", "*"]


class _Page:
    """The file dialogs on a screen, with what is drawn found by its label."""

    def __init__(self, hub: WebHub, monkeypatch: pytest.MonkeyPatch) -> None:
        self.hub = hub
        self.root = hub.files.root
        self.rects: dict[str, tuple[float, float, float, float]] = {}
        self.offered: list[Path] = []
        self.remembered: list[bool] = []
        monkeypatch.setattr(hub, "chosen", self._chosen)
        monkeypatch.setattr(
            dialogs,
            "_remember_download",
            lambda _title, value, _default: self.remembered.append(value),
        )
        self.gestures = TouchGestures(ImGuiTouchUi(imgui.get_io()))
        self.time = 0.0
        # How long reading a folder takes. Measured, a slow machine would read it less often.
        self.read_seconds = 0.0
        self._clock = 0.0
        monkeypatch.setattr(dialogs, "time", SimpleNamespace(perf_counter=self._tick))
        for name in ("button", "selectable", "checkbox", "input_text"):
            monkeypatch.setattr(imgui, name, self._noting(getattr(imgui, name)))

    def _tick(self) -> float:
        self._clock += self.read_seconds
        return self._clock

    def _chosen(self, path: Path, *, download: bool) -> None:
        if download:
            self.offered.append(path)

    def _noting(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def draw(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.rects[label] = (low.x, low.y, high.x, high.y)
            return result

        return draw

    def write(self, *names: str) -> None:
        """Files of these names, the first the newest, each with its name as its content."""
        for age, name in enumerate(names):
            path = self.root / name
            path.write_text(name, encoding="utf-8")
            os.utime(path, (10_000 - age, 10_000 - age))

    def contents(self) -> dict[str, str]:
        """Everything in the file folder, hidden files too."""
        return {
            p.name: p.read_text(encoding="utf-8")
            for p in self.root.iterdir()
            if p.is_file()
        }

    def frames(self, count: int = 4) -> None:
        for _ in range(count):
            self.rects.clear()
            self.time += 1 / 60
            imgui.get_io().delta_time = 1 / 60
            self.gestures.step(self.time)
            imgui.new_frame()
            self.hub.host.draw()
            imgui.render()
            for texture in imgui.get_platform_io().textures:
                if texture.status != imgui.ImTextureStatus.ok:
                    texture.set_tex_id(1)
                    texture.set_status(imgui.ImTextureStatus.ok)

    def show[D: WebDialog](self, dialog: D) -> D:
        self.frames(15)
        return dialog

    def _spot(self, label: str) -> tuple[float, float]:
        x0, y0, x1, y1 = self.rects[label]
        size = imgui.get_io().display_size
        assert x0 >= 0 and x1 <= size.x and y0 >= 0 and y1 <= size.y, label
        return (x0 + x1) / 2, (y0 + y1) / 2

    def click(self, label: str, *, double: bool = False) -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(*self._spot(label))
        self.frames(30)  # not a double click with the one before
        for _ in range(2 if double else 1):
            io.add_mouse_button_event(0, True)
            self.frames(1)
            io.add_mouse_button_event(0, False)
            self.frames(1)
        self.frames()

    def tap(self, label: str) -> None:
        x, y = self._spot(label)
        self.frames(30)
        self._finger("down", x, y)
        self._finger("up", x, y)
        self.frames(8)

    def swipe_left(self, label: str, distance: float) -> None:
        """Move what is at ``label`` to the left by a finger."""
        x, y = self._spot(label)
        self._finger("down", x, y)
        for step in range(1, 11):
            self._finger("move", x - distance * step / 10, y)
        self.frames(20)
        self._finger("up", x - distance, y)
        self.frames(8)

    def _finger(self, phase: str, x: float, y: float) -> None:
        self.gestures.handle({"t": "touch", "p": phase, "x": x, "y": y}, self.time)
        self.frames(2)

    def key(self, *keys: imgui.Key) -> None:
        """Press the last of ``keys`` with the others held."""
        io = imgui.get_io()
        for held in keys[:-1]:
            io.add_key_event(held, True)
        io.add_key_event(keys[-1], True)
        self.frames(2)
        io.add_key_event(keys[-1], False)
        for held in keys[:-1]:
            io.add_key_event(held, False)
        self.frames(6)

    def type(self, text: str) -> None:
        """Type ``text`` in place of what the focused field has."""
        self.key(_CTRL, _KEY.a)
        imgui.get_io().add_input_characters_utf8(text)
        self.frames()


@pytest.fixture
def page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Page]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    save_settings("web", {})  # not the folder another test used last
    yield _Page(WebHub(tmp_path / "files"), monkeypatch)
    imgui.destroy_context(context)


def _link(link: Path, target: Path, *, folder: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=folder)
    except OSError:
        pytest.skip("no links on this system")


def _post(
    hub: WebHub,
    dialog_id: object,
    name: str,
    chunks: list[bytes],
    *,
    between: Callable[[], Awaitable[None]] | None = None,
    breaks_off: bool = False,
) -> Awaitable[int]:
    """Upload ``chunks`` as ``name``; ``between`` runs before the last one. The status."""
    messages: list[dict[str, Any]] = [
        {"type": "http.request", "body": chunk, "more_body": True} for chunk in chunks
    ]
    messages.append(
        {"type": "http.disconnect"}
        if breaks_off
        else {"type": "http.request", "body": b"", "more_body": False}
    )
    status: list[int] = []

    async def receive() -> dict[str, Any]:
        if len(messages) == 1 and between is not None:
            await between()
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message: Any) -> None:
        if message["type"] == "http.response.start":
            status.append(message["status"])

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/upload",
        "query_string": f"dialog={dialog_id}&name={quote(name)}".encode(),
        "headers": [(b"host", b"localhost")],
        "client": ("127.0.0.1", 1),
        "scheme": "http",
        "server": ("localhost", 80),
    }

    async def run() -> int:
        await hub.app()(scope, receive, send)  # type: ignore[arg-type]
        return status[0]

    return run()


# --- open -------------------------------------------------------------------------------------


@pytest.mark.parametrize("double", [False, True])
def test_open_takes_the_file_clicked(page: _Page, double: bool) -> None:
    page.write("a.txt", "b.txt", "c.txt")
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.click("a.txt##a.txt")
    page.click("b.txt##b.txt", double=double)
    if not double:
        assert not dialog.ready()
        page.click(S.WEB_OPEN)
    assert dialog.result() == [str(page.root / "b.txt")]
    assert page.hub.host.items == []


def test_open_takes_several_files_with_ctrl(page: _Page) -> None:
    page.write("a.txt", "b.txt", "c.txt")
    dialog = page.show(WebOpenFile(page.hub, "Open", multiselect=True))
    page.click("c.txt##c.txt")
    page.click("b.txt##b.txt")  # without Ctrl: instead of the one before
    imgui.get_io().add_key_event(_CTRL, True)
    page.click("a.txt##a.txt")
    page.click("c.txt##c.txt")
    page.click("b.txt##b.txt")  # taken away again
    imgui.get_io().add_key_event(_CTRL, False)
    page.click(S.WEB_OPEN)
    assert dialog.result() == [str(page.root / n) for n in ("a.txt", "c.txt")]


def test_canceling_open_takes_nothing(page: _Page) -> None:
    page.write("a.txt")
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.click("a.txt##a.txt")
    page.click(S.BTN_CANCEL)
    assert dialog.ready() and dialog.result() == []


def test_open_does_not_take_a_file_the_list_no_longer_shows(page: _Page) -> None:
    page.write("a.txt", "k.knxkeys")
    dialog = page.show(
        WebOpenFile(page.hub, "Open", filters=["All files", "*", *_TYPES[:2]])
    )
    page.click("a.txt##a.txt")
    dialog._filter = 1  # pyright: ignore[reportPrivateUsage]
    page.frames()
    assert "a.txt##a.txt" not in page.rects
    page.click(S.WEB_OPEN)  # nothing is chosen now
    assert not dialog.ready()


def test_a_file_that_is_gone_keeps_the_dialog_open(page: _Page) -> None:
    page.write("a.txt")
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    (page.root / "a.txt").unlink()
    dialog.answer({"ok": True, "names": ["a.txt"]})
    assert not dialog.ready() and dialog.result() == []


def test_open_takes_the_file_shown_not_one_of_a_similar_name(page: _Page) -> None:
    """A name put there by another program, which the editor itself would write differently."""
    if os.name == "nt":
        pytest.skip("Windows does not allow the name")
    page.write("a:b.txt", "a_b.txt")
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.click("a:b.txt##a:b.txt", double=True)
    assert dialog.result() == [str(page.root / "a:b.txt")]
    page.hub.delete_file("a:b.txt")
    assert page.contents() == {"a_b.txt": "a_b.txt"}


# --- uploads ----------------------------------------------------------------------------------


async def test_an_uploaded_file_is_opened(page: _Page) -> None:
    page.write("a.txt")
    dialog = WebOpenFile(page.hub, "Open")
    assert await _post(page.hub, dialog.id, "new.txt", [b"n", b"ew"]) == 200
    page.hub.upload_event({"id": dialog.id, "state": "done", "names": ["new.txt"]})
    assert dialog.result() == [str(page.root / "new.txt")]
    assert page.contents() == {"a.txt": "a.txt", "new.txt": "new"}


async def test_an_upload_does_not_replace_a_file(page: _Page) -> None:
    page.write("a.txt")
    dialog = WebOpenFile(page.hub, "Open")
    assert await _post(page.hub, dialog.id, "a.txt", [b"new"]) == 200
    assert page.contents() == {"a.txt": "a.txt", "a (2).txt": "new"}


async def test_an_upload_does_not_replace_a_file_that_came_meanwhile(
    page: _Page,
) -> None:
    dialog = WebOpenFile(page.hub, "Open")

    async def another() -> None:
        assert await _post(page.hub, dialog.id, "a.txt", [b"second"]) == 200

    assert (
        await _post(page.hub, dialog.id, "a.txt", [b"fir", b"st"], between=another)
        == 200
    )
    assert page.contents() == {"a.txt": "second", "a (2).txt": "first"}


async def test_an_upload_that_breaks_off_leaves_nothing(page: _Page) -> None:
    page.write("a.txt")
    dialog = WebOpenFile(page.hub, "Open")
    status = await _post(page.hub, dialog.id, "a.txt", [b"half"], breaks_off=True)
    assert status == 400
    assert page.contents() == {"a.txt": "a.txt"}


async def test_an_upload_whose_dialog_is_canceled_leaves_nothing(page: _Page) -> None:
    page.write("a.txt")
    dialog = WebOpenFile(page.hub, "Open")

    async def cancel() -> None:
        dialog.answer({"ok": False})

    status = await _post(page.hub, dialog.id, "new.txt", [b"x"], between=cancel)
    assert status == 409
    assert page.contents() == {"a.txt": "a.txt"}


async def test_an_upload_that_is_too_large_leaves_nothing(
    page: _Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_MAX_UPLOAD", 4)
    page.write("a.txt")
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    assert await _post(page.hub, dialog.id, "a.txt", [b"123", b"45"]) == 413
    assert page.contents() == {"a.txt": "a.txt"}
    assert await _post(page.hub, dialog.id, "b.txt", [b"123", b"4"]) == 200
    # The page reports it: the dialog says so and stays open.
    page.hub.upload_event({"id": dialog.id, "state": "error", "error": "too large"})
    page.frames()
    assert not dialog.ready()
    assert "too large" in dialog._status  # pyright: ignore[reportPrivateUsage]


async def test_only_an_open_dialog_for_opening_takes_uploads(page: _Page) -> None:
    save = WebSaveFile(page.hub, "Save")
    folder = WebSelectFolder(page.hub, "Folder")
    closed = WebOpenFile(page.hub, "Open")
    closed.answer({"ok": False})
    for given in (save.id, folder.id, closed.id, "", "x", "-1", "²", "9" * 5000):
        assert await _post(page.hub, given, "a.txt", [b"x"]) == 409
    assert page.contents() == {}


# --- save -------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["export", "export.knxkeys", "export.KNXKEYS"])
def test_save_with_and_without_the_ending(page: _Page, name: str) -> None:
    dialog = page.show(WebSaveFile(page.hub, "Save", "default", _TYPES))
    page.type(name)
    page.click(S.WEB_SAVE)
    ending = "" if "." in name else ".knxkeys"
    assert dialog.result() == str(page.root / f"{name}{ending}")
    assert page.contents() == {}  # writing is up to the caller


@pytest.mark.parametrize("download", [True, False])
def test_the_download_is_offered_when_wanted(page: _Page, download: bool) -> None:
    dialog = page.show(WebSaveFile(page.hub, "Save", "a", _TYPES))
    if not download:
        page.click(S.WEB_DOWNLOAD_AFTER)
    page.click(S.WEB_SAVE)
    assert page.offered == ([Path(dialog.result())] if download else [])
    assert page.remembered == [download]


def test_save_over_the_file_clicked_asks_first(page: _Page) -> None:
    page.write("a.knxkeys", "b.knxkeys")
    dialog = page.show(WebSaveFile(page.hub, "Save", "new", _TYPES))
    page.click("b.knxkeys##b.knxkeys")
    page.click(S.WEB_SAVE)
    assert not dialog.ready()
    page.click(S.BTN_OVERWRITE)
    assert dialog.result() == str(page.root / "b.knxkeys")


@pytest.mark.parametrize("kind", [WebSaveFile, WebSelectFolder])
def test_cancel_writes_nothing(
    page: _Page, kind: type[WebSaveFile | WebSelectFolder]
) -> None:
    page.write("a.txt")
    dialog = page.show(kind(page.hub, "Save", "new"))
    page.click(S.BTN_CANCEL)
    assert dialog.ready() and dialog.result() == ""
    assert [p.name for p in page.root.iterdir()] == ["a.txt"]
    assert page.offered == [] and page.remembered == []


def test_save_does_not_take_the_name_of_a_folder(page: _Page) -> None:
    (page.root / "sub").mkdir()
    dialog = page.show(WebSaveFile(page.hub, "Save", "sub"))
    page.click(S.WEB_SAVE)
    assert not dialog.ready() and page.remembered == []
    assert dialog._status == S.WEB_NAME_REFUSED.format(name="sub")  # pyright: ignore[reportPrivateUsage]


# --- select a folder --------------------------------------------------------------------------


def test_the_folder_clicked_or_named_is_selected(page: _Page) -> None:
    (page.root / "one").mkdir()
    dialog = page.show(WebSelectFolder(page.hub, "Folder", offer_download=True))
    page.click("one/##one")
    assert not dialog.ready()
    page.click(S.WEB_SELECT)
    assert dialog.result() == str(page.root / "one")
    dialog = page.show(WebSelectFolder(page.hub, "Folder", offer_download=True))
    page.type("two")  # in the folder used last
    page.click(S.WEB_SELECT)
    assert dialog.result() == str(page.root / "one" / "two")
    assert (page.root / "one" / "two").is_dir()
    assert page.offered == [page.root / "one", page.root / "one" / "two"]


def test_a_folder_the_app_does_not_write_is_not_offered_for_download(
    page: _Page,
) -> None:
    dialog = page.show(WebSelectFolder(page.hub, "Folder"))
    assert S.WEB_SELECT in page.rects
    assert S.WEB_DOWNLOAD_AFTER not in page.rects
    page.type("new")
    page.click(S.WEB_SELECT)
    assert dialog.result() == str(page.root / "new")
    assert page.offered == [] and page.remembered == []


def test_a_folder_does_not_take_the_name_of_a_file(page: _Page) -> None:
    page.write("a.txt")
    dialog = page.show(WebSelectFolder(page.hub, "Folder", "a.txt"))
    page.click(S.WEB_SELECT)
    page.frames()
    assert not dialog.ready() and page.contents() == {"a.txt": "a.txt"}
    assert dialog._status == S.WEB_NAME_REFUSED.format(name="a.txt")  # pyright: ignore[reportPrivateUsage]


# --- delete -----------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [WebOpenFile, WebSaveFile])
def test_only_the_file_shown_is_deleted_and_only_after_yes(
    page: _Page, kind: type[WebOpenFile | WebSaveFile]
) -> None:
    page.write("a.txt", "b.txt", "c.txt")
    dialog = page.show(kind(page.hub, "Files"))
    page.click("##delete_b.txt")
    assert len(page.contents()) == 3
    page.click(S.BTN_CANCEL)  # of the question
    assert len(page.contents()) == 3 and not dialog.ready()
    page.click("##delete_b.txt")
    page.click(S.WEB_DELETE)
    assert set(page.contents()) == {"a.txt", "c.txt"}
    assert not dialog.ready()
    assert "b.txt##b.txt" not in page.rects


def test_the_open_project_is_not_deleted(page: _Page) -> None:
    page.write("Haus.xknx", "a.txt")
    page.hub.file_in_use = lambda path: path.name == "Haus.xknx"
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.click("##delete_Haus.xknx")
    page.click(S.WEB_DELETE)
    assert set(page.contents()) == {"Haus.xknx", "a.txt"}
    assert dialog._status == S.WEB_FILE_IN_USE.format(name="Haus.xknx")  # pyright: ignore[reportPrivateUsage]
    # Nor under a spelling that macOS and Windows take for the same file.
    with pytest.raises(FileNotFoundError):
        page.hub.delete_file("haus.xknx")
    with pytest.raises(FileInUseError):
        page.hub.delete_file("Haus.xknx")


# --- names that try to leave the file folder --------------------------------------------------

_OUTSIDE = [
    "../outside.txt",
    "..\\outside.txt",
    "../files/../outside.txt",
    "/{outside}",
    "{outside}",
    "sub/../../outside.txt",
]
_ODD = ["", " ", ".", "..", "...", "/", "\\", "\0", "a\0b", "x" * 5000, "ü" * 300]


@pytest.mark.parametrize("name", [*_OUTSIDE, *_ODD])
async def test_no_name_leaves_the_file_folder(
    page: _Page, tmp_path: Path, name: str
) -> None:
    if os.name == "nt" and len(name) > 1000:
        pytest.skip("Windows limits the length of the whole path")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside")
    (page.root / "sub").mkdir()
    name = name.format(outside=outside)
    opened = WebOpenFile(page.hub, "Open")
    page.hub.upload_event({"id": opened.id, "state": "done", "names": [name]})
    assert not opened.ready() and opened.result() == []
    with pytest.raises(FileNotFoundError):
        page.hub.delete_file(name)
    saved = WebSaveFile(page.hub, "Save", name, ["Text", "*.txt"])
    saved.answer({"ok": True, "name": name})
    folder = WebSelectFolder(page.hub, "Folder", name)
    folder.answer({"ok": True, "name": f"{name} folder"})
    if "/" in name or "\\" in name:
        # Names with folders that are not there, or outside: refused with a message.
        assert not saved.ready() and saved.result() == ""
        assert saved._status  # pyright: ignore[reportPrivateUsage]
        if len(name) > 1:
            assert not folder.ready() and folder.result() == ""
            assert folder._status  # pyright: ignore[reportPrivateUsage]
        written = list[str]()
    else:
        assert Path(saved.result()).parent == page.root
        Path(saved.result()).write_text("saved")  # the file system takes the name
        assert Path(folder.result()).parent == page.root
        written = ["saved"]
    assert await _post(page.hub, opened.id, name, [b"up"]) == 200
    assert await _post(page.hub, opened.id, name, [b"up"]) == 200
    assert sorted(page.contents().values()) == [*written, "up", "up"]
    assert outside.read_text() == "outside"
    assert {p.name for p in tmp_path.iterdir()} == {"files", "outside.txt"}


def test_long_names_are_cut_before_their_ending() -> None:
    assert safe_name("x" * 251 + ".txt") == "x" * 251 + ".txt"
    assert safe_name("x" * 252 + ".txt") == "x" * 251 + ".txt"
    cut = safe_name("ü" * 300 + ".knxproj")
    assert cut.endswith("ü.knxproj") and len(cut.encode()) <= 255
    assert safe_name("a." + "x" * 300) == "a." + "x" * 253
    assert safe_name("a.\ud800") == "a.\ud800"  # half a character is no error here


@pytest.mark.parametrize("name", ["NUL", "con.txt", "Com1.tar.gz", "LPT¹", "aux .txt"])
def test_device_names_of_windows_are_changed(name: str) -> None:
    assert safe_name(name) == f"_{name}"


@pytest.mark.parametrize("name", ["COM.txt", "COM10", "console.txt", "null", "a.con"])
def test_names_like_devices_stay(name: str) -> None:
    assert safe_name(name) == name


def test_files_behind_links_that_point_outside_are_refused(
    page: _Page, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("outside")
    (tmp_path / "elsewhere").mkdir()
    page.write("a.txt")
    _link(page.root / "link.txt", outside)
    _link(page.root / "nowhere.txt", tmp_path / "new.txt")
    _link(page.root / "circle.txt", page.root / "circle.txt")
    _link(page.root / "folder", tmp_path / "elsewhere", folder=True)
    _link(page.root / "inside.txt", page.root / "a.txt")
    assert {e.name for e in page.hub.files.files()} == {"a.txt", "inside.txt"}
    assert page.hub.files.folders() == []
    opened = WebOpenFile(page.hub, "Open")
    opened.answer({"ok": True, "names": ["link.txt"]})
    assert not opened.ready() and opened.result() == []
    opened.kill()
    for name in ("link.txt", "nowhere.txt", "circle.txt"):
        saved = page.show(WebSaveFile(page.hub, "Save", name))
        page.click(S.WEB_SAVE)
        assert not saved.ready() and saved.result() == ""
        saved.kill()
        page.frames()
    selected = WebSelectFolder(page.hub, "Folder")
    selected.answer({"ok": True, "name": "folder"})
    assert not selected.ready() and selected.result() == ""
    with pytest.raises(FileNotFoundError):
        page.hub.delete_file("link.txt")
    assert page.offered == []
    # An upload of the name gets another one.
    assert page.hub.files.unique_name("nowhere.txt") == "nowhere (2).txt"


def test_the_file_folder_itself_may_be_a_link(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "a.txt").write_text("a")
    _link(tmp_path / "files", tmp_path / "real", folder=True)
    hub = WebHub(tmp_path / "files")
    assert [e.name for e in hub.files.files()] == ["a.txt"]


def test_a_folder_downloads_without_what_links_take_from_elsewhere(
    tmp_path: Path,
) -> None:
    (tmp_path / "outside.txt").write_text("outside")
    folder = tmp_path / "Store"
    folder.mkdir()
    (folder / "a.txt").write_text("a")
    _link(folder / "link.txt", tmp_path / "outside.txt")
    archive_path = zip_folder(folder, tmp_path)
    with zipfile.ZipFile(archive_path) as archive:
        assert archive.namelist() == ["Store/a.txt"]


# --- messages from the browser ----------------------------------------------------------------


def test_a_message_for_a_closed_dialog_changes_nothing(page: _Page) -> None:
    page.write("a.txt", "b.txt")
    closed = WebOpenFile(page.hub, "Open", multiselect=True)
    closed.answer({"ok": True, "names": ["a.txt"]})
    other = WebOpenFile(page.hub, "Open")
    done = {"state": "done", "names": ["b.txt"]}
    page.hub.upload_event({"id": closed.id, **done})
    closed.upload_event(done)
    assert closed.result() == [str(page.root / "a.txt")]
    assert not other.ready()


@pytest.mark.parametrize("kind", [WebSaveFile, WebSelectFolder])
def test_an_upload_message_does_not_answer_another_kind_of_dialog(
    page: _Page, kind: type[WebSaveFile | WebSelectFolder]
) -> None:
    page.write("a.txt")
    dialog = kind(page.hub, "Save", "a.txt")
    for message in ({"state": "done", "names": ["a.txt"]}, {"state": "error"}):
        page.hub.upload_event({"id": dialog.id, **message})
        dialog.upload_event(message)
    assert not dialog.ready() and dialog.result() == ""
    assert dialog._status == ""  # pyright: ignore[reportPrivateUsage]
    assert [p.name for p in page.root.iterdir()] == ["a.txt"]


def test_made_up_messages_change_nothing(page: _Page) -> None:
    page.write("a.txt", ".hidden.txt")
    (page.root / "sub").mkdir()
    dialog = WebOpenFile(page.hub, "Open")
    done = {"state": "done", "names": ["a.txt"]}
    for given in (None, "", "x", "1", -1, 10**30, float("inf"), 0.5, [1], {"a": 1}):
        page.hub.upload_event({"id": given, **done})
    for names in (None, [], "a.txt", {"a.txt": 1}, [None, 1, ["a.txt"]], ["sub"]):
        page.hub.upload_event({"id": dialog.id, "state": "done", "names": names})
    page.hub.upload_event({"id": dialog.id, "state": "done", "names": [".hidden.txt"]})
    page.hub.upload_event({"id": dialog.id, "state": "other", "names": ["a.txt"]})
    page.hub.upload_event({"id": dialog.id})
    assert not dialog.ready() and dialog.result() == []


def test_one_file_is_taken_where_one_is_asked_for(page: _Page) -> None:
    page.write("a.txt", "b.txt")
    dialog = WebOpenFile(page.hub, "Open")
    page.hub.upload_event(
        {"id": dialog.id, "state": "done", "names": ["a.txt", "b.txt"]}
    )
    assert dialog.result() == [str(page.root / "a.txt")]


# --- a phone, and the keyboard alone ----------------------------------------------------------


@pytest.fixture
def phone(page: _Page, monkeypatch: pytest.MonkeyPatch) -> _Page:
    imgui.get_io().display_size = imgui.ImVec2(375, 667)
    monkeypatch.setattr(web, "_touch", [True])
    return page


def test_open_on_a_phone(phone: _Page) -> None:
    long = "a" * 80 + ".txt"
    phone.write(long, "b.txt", "c.txt")
    dialog = phone.show(WebOpenFile(phone.hub, "Open", multiselect=True))
    # Several files need no Ctrl key.
    phone.tap("b.txt##b.txt")
    phone.tap("c.txt##c.txt")
    phone.tap("b.txt##b.txt")
    phone.tap(next(label for label in phone.rects if label.endswith(f"##{long}")))
    # The list is wider than the screen: its buttons come with a swipe.
    phone.swipe_left("c.txt##c.txt", 300)
    phone.tap("##delete_b.txt")
    phone.tap(S.WEB_DELETE)
    assert set(phone.contents()) == {long, "c.txt"}
    phone.tap(S.WEB_OPEN)
    assert dialog.result() == [str(phone.root / n) for n in (long, "c.txt")]


def test_open_takes_one_file_on_a_phone(phone: _Page) -> None:
    phone.write("a.txt", "b.txt")
    dialog = phone.show(WebOpenFile(phone.hub, "Open"))
    phone.tap("a.txt##a.txt")
    phone.tap("b.txt##b.txt")
    phone.tap(S.WEB_OPEN)
    assert dialog.result() == [str(phone.root / "b.txt")]


def test_save_and_select_on_a_phone(phone: _Page) -> None:
    phone.write("a.knxkeys")
    saved = phone.show(WebSaveFile(phone.hub, "Save", "new", _TYPES))
    phone.tap("a.knxkeys##a.knxkeys")
    phone.tap(S.WEB_DOWNLOAD_AFTER)
    phone.tap(S.WEB_SAVE)
    phone.tap(S.BTN_OVERWRITE)
    assert saved.result() == str(phone.root / "a.knxkeys") and phone.offered == []
    selected = phone.show(WebSelectFolder(phone.hub, "Folder", "new"))
    phone.tap(S.WEB_SELECT)
    assert selected.result() == str(phone.root / "new")


def _into_the_list(page: _Page) -> None:
    """From the control above the list to its first row."""
    page.key(_KEY.down_arrow)
    page.key(_KEY.space)
    page.key(_KEY.down_arrow)


def test_open_with_the_keyboard(page: _Page) -> None:
    page.write("a.txt", "b.txt", "c.txt")
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.key(_KEY.tab)
    _into_the_list(page)
    page.key(_KEY.down_arrow)
    page.key(_KEY.enter)
    assert dialog.result() == [str(page.root / "b.txt")]


def test_open_several_files_with_the_keyboard(page: _Page) -> None:
    page.write("a.txt", "b.txt", "c.txt")
    dialog = page.show(WebOpenFile(page.hub, "Open", multiselect=True))
    page.key(_KEY.tab)
    _into_the_list(page)
    page.key(_KEY.space)
    page.key(_KEY.down_arrow)
    page.key(_KEY.down_arrow)
    page.key(_KEY.enter)
    assert dialog.result() == [str(page.root / n) for n in ("a.txt", "c.txt")]


def test_delete_with_the_keyboard(page: _Page) -> None:
    page.write("a.txt", "b.txt")
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.key(_KEY.tab)
    _into_the_list(page)
    page.key(_KEY.right_arrow)  # Download
    page.key(_KEY.right_arrow)
    page.key(_KEY.enter)
    page.key(_KEY.escape)  # closes only the question
    assert len(page.contents()) == 2 and not dialog.ready()
    page.key(_KEY.enter)
    assert len(page.contents()) == 2
    page.key(_KEY.enter)
    assert page.contents() == {"b.txt": "b.txt"} and not dialog.ready()
    page.key(_KEY.escape)
    assert dialog.ready() and dialog.result() == []


def test_save_with_the_keyboard(page: _Page) -> None:
    page.write("a.txt")
    dialog = page.show(WebSaveFile(page.hub, "Save"))
    page.type("new.txt")
    page.key(_KEY.enter)
    assert dialog.result() == str(page.root / "new.txt")
    dialog = page.show(WebSaveFile(page.hub, "Save", "a.txt"))
    page.key(_KEY.enter)
    assert not dialog.ready()  # one press does not answer the question too
    page.key(_KEY.escape)
    assert not dialog.ready()
    page.key(_KEY.escape)
    assert dialog.ready() and dialog.result() == ""


def test_enter_on_a_row_saves_over_that_file_after_the_question(page: _Page) -> None:
    page.write("a.txt", "b.txt")
    dialog = page.show(WebSaveFile(page.hub, "Save", "new.txt"))
    page.key(_KEY.tab)
    page.key(_KEY.space)
    page.key(_KEY.down_arrow)
    page.key(_KEY.down_arrow)
    page.key(_KEY.enter)
    assert not dialog.ready()
    page.key(_KEY.enter)
    assert dialog.result() == str(page.root / "b.txt")


def test_select_a_folder_with_the_keyboard(page: _Page) -> None:
    dialog = page.show(WebSelectFolder(page.hub, "Folder"))
    page.type("new")
    page.key(_KEY.enter)
    assert dialog.result() == str(page.root / "new")


# --- subfolders -------------------------------------------------------------------------------


def _house(page: _Page) -> Path:
    """The folder Customers/House with a project and another file, and a file at the top."""
    house = page.root / "Customers" / "House"
    house.mkdir(parents=True)
    (house / "House.xknx").write_text("house")
    (house / "notes.txt").write_text("notes")
    page.write("top.txt")
    return house


def _status(dialog: WebDialog) -> str:
    return dialog._status  # pyright: ignore[reportPrivateUsage]


def _texts(page: _Page, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The texts of the next frames."""
    shown: list[str] = []
    real = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        shown.append(text)
        real(text)

    with monkeypatch.context() as patch:
        patch.setattr(imgui, "text_wrapped", text_wrapped)
        page.frames()
    return shown


def test_a_folder_that_takes_long_to_read_is_read_less_often(page: _Page) -> None:
    page.read_seconds = 0.5
    page.show(WebOpenFile(page.hub, "Open"))
    page.write("late.txt")
    page.frames(9 * 60)
    assert "late.txt##late.txt" not in page.rects
    page.frames(60)
    assert "late.txt##late.txt" in page.rects


def test_open_goes_into_folders_and_up_again(
    page: _Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    house = _house(page)
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    assert "..##.." not in page.rects  # nothing above the file folder
    # Folders stand above the files.
    assert page.rects["Customers/##Customers"][1] < page.rects["top.txt##top.txt"][1]
    page.click("Customers/##Customers")
    page.click("House/##House")
    assert "files/Customers/House" in _texts(page, monkeypatch)
    page.click("..##..")
    assert dialog.folder == house.parent and "House/##House" in page.rects
    page.click("House/##House")
    page.click("House.xknx##House.xknx")
    page.click(S.WEB_OPEN)
    assert dialog.result() == [str(house / "House.xknx")]


def test_a_file_chosen_does_not_stay_chosen_in_another_folder(page: _Page) -> None:
    house = _house(page)
    (house.parent / "top.txt").write_text("another")
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.click("top.txt##top.txt")
    page.click("Customers/##Customers")
    page.click(S.WEB_OPEN)
    assert not dialog.ready()


def test_a_double_click_on_a_folder_opens_nothing_in_it(page: _Page) -> None:
    (page.root / "a").mkdir()
    for name in ("..", "1.txt", "2.txt"):
        if name != "..":
            (page.root / "a" / name).write_text(name)
    (page.root / "b").mkdir()  # its row is the one of a file in "a"
    (page.root / "b" / "c").mkdir()
    (page.root / "b" / "c" / "d").mkdir()
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.click("b/##b", double=True)
    assert dialog.folder == page.root / "b" and not dialog.ready()
    page.click("..##..", double=True)
    assert dialog.folder == page.root
    page.click("a/##a", double=True)
    assert dialog.folder == page.root / "a" and not dialog.ready()
    page.click("1.txt##1.txt", double=True)  # but on a file it does
    assert dialog.result() == [str(page.root / "a" / "1.txt")]


def test_the_note_tells_why_a_list_is_empty(
    page: _Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = page.show(WebOpenFile(page.hub, "Open", filters=_TYPES))
    assert S.WEB_NO_FILES in _texts(page, monkeypatch)
    page.write("a.txt")
    page.frames(150)
    texts = _texts(page, monkeypatch)
    assert S.WEB_FILES_HIDDEN(1).format(count=1) in texts
    assert S.WEB_NO_FILES not in texts
    (page.root / "sub").mkdir()
    page.write("b.txt")
    page.frames(150)
    assert S.WEB_FILES_HIDDEN(2).format(count=2) in _texts(page, monkeypatch)
    page.click("sub/##sub")
    assert S.WEB_NO_FILES in _texts(page, monkeypatch)
    (page.root / "sub" / "deeper").mkdir()
    page.frames(150)
    assert S.WEB_NO_FILES not in _texts(page, monkeypatch)
    dialog.kill()
    page.frames()
    folder = page.show(WebSelectFolder(page.hub, "Folder"))
    assert S.WEB_NO_FOLDERS not in _texts(page, monkeypatch)
    page.click("sub/##sub")
    page.click("deeper/##deeper")
    assert S.WEB_NO_FOLDERS in _texts(page, monkeypatch)
    assert folder.folder == page.root / "sub" / "deeper"


def test_a_folder_that_cannot_be_read_is_not_called_empty(
    page: _Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_folder: Path) -> Any:
        raise PermissionError

    monkeypatch.setattr(page.hub.files, "read", refuse)
    page.show(WebOpenFile(page.hub, "Open"))
    texts = _texts(page, monkeypatch)
    assert S.WEB_FOLDER_UNREADABLE in texts and S.WEB_NO_FILES not in texts


def test_a_folder_gone_ends_the_question_about_a_file_in_it(page: _Page) -> None:
    page.write("a.txt")
    house = page.root / "House"
    house.mkdir()
    (house / "a.txt").write_text("in the house", encoding="utf-8")
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.click("House/##House")
    page.click("##delete_a.txt")
    assert S.WEB_DELETE in page.rects
    (house / "a.txt").unlink()
    house.rmdir()
    page.frames(200)
    assert dialog.folder == page.root
    assert S.WEB_DELETE not in page.rects
    assert page.contents() == {"a.txt": "a.txt"}
    # The next question works as before.
    page.click("##delete_a.txt")
    page.click(S.WEB_DELETE)
    assert page.contents() == {}


def test_a_folder_deleted_meanwhile_leads_to_the_one_above(page: _Page) -> None:
    house = _house(page)
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.click("Customers/##Customers")
    page.click("House/##House")
    for path in house.iterdir():
        path.unlink()
    house.rmdir()
    page.frames(150)
    assert dialog.folder == house.parent and "..##.." in page.rects


def test_save_writes_into_the_folder_shown(page: _Page) -> None:
    house = _house(page)
    dialog = page.show(WebSaveFile(page.hub, "Save", "new.txt"))
    page.click("Customers/##Customers")
    page.click("House/##House")
    page.click(S.WEB_SAVE)
    assert dialog.result() == str(house / "new.txt")


@pytest.mark.parametrize(
    "name",
    [
        "House/new.txt",
        "House\\new.txt",
        "/Customers/House/new.txt",
        "../Customers/House/new.txt",
    ],
)
def test_a_name_typed_with_folders_is_saved_there(page: _Page, name: str) -> None:
    house = _house(page)
    dialog = page.show(WebSaveFile(page.hub, "Save"))
    page.click("Customers/##Customers")
    dialog.answer({"ok": True, "name": name})
    assert dialog.result() == str(house / "new.txt")


def test_a_folder_typed_that_is_not_there_is_refused(page: _Page) -> None:
    _house(page)
    dialog = page.show(WebSaveFile(page.hub, "Save"))
    page.type("Customers/Garage/new.txt")
    page.click(S.WEB_SAVE)
    assert not dialog.ready()
    assert _status(dialog) == S.WEB_NO_SUCH_FOLDER.format(name="Customers/Garage")
    dialog.answer({"ok": True, "name": "Customers/"})  # no file named
    assert not dialog.ready()
    dialog.kill()
    page.frames()
    folder = page.show(WebSelectFolder(page.hub, "Folder"))
    page.type("Customers/Garage/new")
    page.click(S.WEB_SELECT)
    assert not folder.ready()
    assert not (page.root / "new").exists()
    page.click("##name")
    page.type("Customers/Garage")  # only the last one may be new
    page.click(S.WEB_SELECT)
    assert folder.result() == str(page.root / "Customers" / "Garage")
    assert (page.root / "Customers" / "Garage").is_dir()


def test_saving_over_a_file_in_a_folder_asks_first(page: _Page) -> None:
    house = _house(page)
    dialog = page.show(WebSaveFile(page.hub, "Save"))
    page.type("Customers/House/notes.txt")
    page.click(S.WEB_SAVE)
    assert not dialog.ready()
    page.click(S.BTN_OVERWRITE)
    assert dialog.result() == str(house / "notes.txt")


def test_delete_in_a_folder_deletes_the_file_shown(page: _Page) -> None:
    house = _house(page)
    (house / "top.txt").write_text("another")
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.click("Customers/##Customers")
    page.click("House/##House")
    page.click("##delete_top.txt")
    page.click(S.WEB_DELETE)
    assert not (house / "top.txt").exists() and (page.root / "top.txt").exists()
    page.hub.file_in_use = lambda path: path == house / "House.xknx"
    page.click("##delete_House.xknx")
    page.click(S.WEB_DELETE)
    assert (house / "House.xknx").exists()
    assert _status(dialog) == S.WEB_FILE_IN_USE.format(name="House.xknx")


async def test_an_upload_lands_in_the_folder_shown_when_it_began(page: _Page) -> None:
    house = _house(page)
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.click("Customers/##Customers")
    page.click("House/##House")
    partial: list[Path] = []

    async def go_up() -> None:
        # Beside its later place, which can be a drive of its own.
        partial.extend(house.glob(".*.part"))
        page.click("..##..")

    assert await _post(page.hub, dialog.id, "notes.txt", [b"new"], between=go_up) == 200
    assert len(partial) == 1 and dialog.folder == house.parent
    assert (house / "notes (2).txt").read_text() == "new"
    assert not list(page.root.rglob("*.part"))
    page.hub.upload_event(
        {
            "id": dialog.id,
            "state": "done",
            "names": ["Customers/House/notes (2).txt"],
        }
    )
    assert dialog.result() == [str(house / "notes (2).txt")]


def test_dialogs_start_in_the_folder_used_last(page: _Page) -> None:
    house = _house(page)
    WebOpenFile(page.hub, "Open").answer(
        {"ok": True, "names": ["Customers/House/notes.txt"]}
    )
    for kind in (WebOpenFile, WebSaveFile, WebSelectFolder):
        dialog = kind(page.hub, "Files")
        assert dialog.folder == house
        dialog.kill()
    # Also after a start of the editor, and at the top when it is gone.
    assert WebOpenFile(WebHub(page.root), "Open").folder == house
    for path in house.iterdir():
        path.unlink()
    house.rmdir()
    assert WebOpenFile(page.hub, "Open").folder == page.root


def test_save_starts_beside_the_open_project(page: _Page, tmp_path: Path) -> None:
    house = _house(page)
    page.hub.project_file = lambda: house / "House.xknx"
    assert WebSaveFile(page.hub, "Save").folder == house
    # Not a new project, which does not belong to the open one.
    assert WebSaveFile(page.hub, "New", beside_project=False).folder == page.root
    assert WebOpenFile(page.hub, "Open").folder == page.root
    page.hub.project_file = lambda: tmp_path / "Untitled.xknx"  # not in the file folder
    assert WebSaveFile(page.hub, "Save").folder == page.root


def test_select_folder_starts_in_the_folder_given(page: _Page, tmp_path: Path) -> None:
    """As the backups do, with the folder they are kept in now."""
    house = _house(page)
    dialog = page.show(WebSelectFolder(page.hub, "Folder", str(house)))
    assert dialog.folder == house
    page.click(S.WEB_SELECT)
    assert dialog.result() == str(house)
    missing = page.show(WebSelectFolder(page.hub, "Folder", str(house / "Backups")))
    page.click(S.WEB_SELECT)
    assert missing.result() == str(house / "Backups")
    # One outside is only offered by its name, and not in a folder gone into.
    outside = page.show(WebSelectFolder(page.hub, "Folder", str(tmp_path / "Safe")))
    page.click("Backups/##Backups")
    page.click(S.WEB_SELECT)
    assert outside.result() == str(house / "Backups")


def test_the_whole_file_folder_is_not_taken_for_a_folder_to_write(page: _Page) -> None:
    written = page.show(WebSelectFolder(page.hub, "Store", offer_download=True))
    page.click(S.WEB_SELECT)
    assert not written.ready()
    written.kill()
    page.frames()
    read = page.show(WebSelectFolder(page.hub, "Folder"))
    page.click(S.WEB_SELECT)
    assert read.result() == str(page.root)


def test_links_and_hidden_folders_stay_closed_in_every_folder(
    page: _Page, tmp_path: Path
) -> None:
    house = _house(page)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    (house / ".hidden").mkdir()
    (house / ".hidden" / "a.txt").write_text("a")
    (house / ".hidden.txt").write_text("a")
    _link(house / "link", outside, folder=True)
    _link(house / "link.txt", outside / "secret.txt")
    files = page.hub.files
    assert files.folders(house) == []
    assert {e.name for e in files.files(house)} == {"House.xknx", "notes.txt"}
    for name in ("link/secret.txt", "link.txt", ".hidden/a.txt", ".hidden.txt"):
        relative = f"Customers/House/{name}"
        assert files.file(relative) is None
        with pytest.raises(FileNotFoundError):
            page.hub.delete_file(relative)
    for name in ("link", ".hidden"):
        assert files.folder(f"Customers/House/{name}") is None
        for kind in (WebSaveFile, WebSelectFolder):
            dialog = kind(page.hub, "Save")
            dialog.answer({"ok": True, "name": f"Customers/House/{name}/new.txt"})
            assert not dialog.ready()
            dialog.kill()
    assert [p.name for p in outside.iterdir()] == ["secret.txt"]


def test_a_folder_typed_in_another_spelling_is_the_one_listed(page: _Page) -> None:
    """macOS and Windows take both for the same folder, Linux does not."""
    house = _house(page)
    found = page.hub.files.folder("customers/HOUSE")
    same = (page.root / "customers").exists()
    assert found == (house if same else None)
    if same:
        # So the open project is known as such whatever the spelling.
        page.hub.file_in_use = lambda path: path == house / "House.xknx"
        with pytest.raises(FileInUseError):
            page.hub.delete_file("customers/HOUSE/House.xknx")


# --- downloads from the list ------------------------------------------------------------------


def _areas(page: _Page) -> dict[str, dict[str, Any]]:
    """The Download buttons the page knows, by the name of their file."""
    actions = page.hub._actions.values()  # pyright: ignore[reportPrivateUsage]
    areas = [json.loads(action) for action in actions]
    return {
        area["action"]["name"]: area
        for area in areas
        if area["action"]["kind"] == "download"
    }


@pytest.mark.parametrize("kind", [WebOpenFile, WebSaveFile])
def test_each_file_shown_can_be_downloaded(
    page: _Page, kind: type[WebOpenFile | WebSaveFile]
) -> None:
    house = _house(page)
    page.show(kind(page.hub, "Files"))
    assert set(_areas(page)) == {"top.txt"}
    page.click("Customers/##Customers")
    assert _areas(page) == {}  # those of the folder left are gone
    page.click("House/##House")
    areas = _areas(page)
    assert set(areas) == {"House.xknx", "notes.txt"}
    # The page downloads from the click itself, which Safari asks for: the button is there.
    x0, y0, x1, y1 = page.rects["##download_notes.txt"]
    area = areas["notes.txt"]
    assert (area["x"], area["y"]) == (x0, y0)
    assert (area["w"], area["h"]) == pytest.approx((x1 - x0, y1 - y0))
    with TestClient(page.hub.app(), base_url="http://localhost") as client:
        answer = client.get(f"/{area['action']['url']}")
    assert answer.content == (house / "notes.txt").read_bytes()
    assert "attachment" in answer.headers["content-disposition"]


def test_a_question_over_the_list_covers_its_download_buttons(page: _Page) -> None:
    page.write("a.txt")
    page.show(WebOpenFile(page.hub, "Open"))
    page.click("##delete_a.txt")
    assert _areas(page) == {}
    page.key(_KEY.escape)
    assert set(_areas(page)) == {"a.txt"}


def test_download_with_the_keyboard(
    page: _Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    page.write("a.txt")
    started: list[str] = []
    monkeypatch.setattr(page.hub, "download", lambda _url, name: started.append(name))
    page.show(WebOpenFile(page.hub, "Open"))
    page.key(_KEY.tab)
    _into_the_list(page)
    page.key(_KEY.right_arrow)
    page.key(_KEY.enter)
    assert started == ["a.txt"]


def test_the_open_project_is_downloaded_as_a_complete_copy(
    page: _Page, tmp_path: Path
) -> None:
    house = _house(page)
    project = house / "House.xknx"
    for ending in ("-wal", "-shm", "-journal"):
        (house / f"House.xknx{ending}").write_text("part")
    (house / "Other.xknx-wal").write_text("not of the open project")
    copies: list[Path] = []

    def copy_to(dest: Path) -> None:
        copies.append(dest)
        dest.write_text("complete")

    page.hub.file_in_use = lambda path: held_open(path, [project])
    page.hub.copy_project = copy_to
    page.show(WebOpenFile(page.hub, "Open"))
    page.click("Customers/##Customers")
    page.click("House/##House")
    areas = _areas(page)
    assert set(areas) == {"House.xknx", "notes.txt", "Other.xknx-wal"}
    assert "House.xknx-wal##House.xknx-wal" not in page.rects
    assert copies == []  # only made when it is downloaded
    with TestClient(page.hub.app(), base_url="http://localhost") as client:
        answer = client.get(f"/{areas['House.xknx']['action']['url']}")
        assert answer.text == "complete"
        assert 'filename="House.xknx"' in answer.headers["content-disposition"]
        assert client.get(f"/{areas['notes.txt']['action']['url']}").text == "notes"
    assert len(copies) == 1 and not copies[0].parent.exists()
    assert project.read_text() == "house"


def test_a_name_that_is_no_valid_unicode_has_an_address(page: _Page) -> None:
    """As Linux allows it: the list with such a file still shows."""
    assert page.hub.file_url(page.root / "a\udcff.txt").endswith("/a%3F.txt")


def test_a_folder_gone_during_the_question_is_told(page: _Page) -> None:
    house = _house(page)
    dialog = page.show(WebSaveFile(page.hub, "Save"))
    page.type("Customers/House/notes.txt")
    page.click(S.WEB_SAVE)
    for path in house.iterdir():
        path.unlink()
    house.rmdir()
    page.frames()
    page.click(S.BTN_OVERWRITE)
    assert not dialog.ready()
    assert _status(dialog) == S.WEB_NO_SUCH_FOLDER.format(name="Customers/House")


def test_a_copy_that_fails_is_told(page: _Page) -> None:
    page.write("House.xknx")
    told: list[str] = []

    def copy_to(_dest: Path) -> None:
        raise OSError("disk full")

    page.hub.file_in_use = lambda path: path.name == "House.xknx"
    page.hub.copy_project = copy_to
    page.hub.warn = told.append
    url = page.hub.file_url(page.root / "House.xknx")
    with TestClient(page.hub.app(), base_url="http://localhost") as client:
        answer = client.get(f"/{url}")
    assert answer.status_code == 500 and "content-disposition" not in answer.headers
    assert told == [S.WEB_NOT_DOWNLOADED.format(name="House.xknx", error="disk full")]


# --- folders on a phone, with the keyboard, and many files ------------------------------------


def test_folders_on_a_phone(phone: _Page) -> None:
    house = _house(phone)
    opened = phone.show(WebOpenFile(phone.hub, "Open"))
    phone.tap("Customers/##Customers")
    phone.tap("House/##House")
    phone.tap("..##..")
    phone.tap("House/##House")
    phone.swipe_left("notes.txt##notes.txt", 300)
    # The Download button is on the screen, where the page expects the tap.
    phone._spot("##download_notes.txt")  # pyright: ignore[reportPrivateUsage]
    assert set(_areas(phone)) == {"House.xknx", "notes.txt"}
    phone.swipe_left("##download_notes.txt", -300)
    phone.tap("notes.txt##notes.txt")
    phone.tap(S.WEB_OPEN)
    assert opened.result() == [str(house / "notes.txt")]
    saved = phone.show(WebSaveFile(phone.hub, "Save", "new", _TYPES))
    phone.tap("..##..")
    phone.tap(S.WEB_SAVE)
    assert saved.result() == str(house.parent / "new.knxkeys")
    selected = phone.show(WebSelectFolder(phone.hub, "Folder", offer_download=True))
    phone.tap("House/##House")
    phone.tap(S.WEB_SELECT)
    assert selected.result() == str(house)


def test_folders_with_the_keyboard(page: _Page) -> None:
    house = _house(page)
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    page.key(_KEY.tab)
    _into_the_list(page)
    page.key(_KEY.enter)
    assert dialog.folder == house.parent
    page.key(_KEY.down_arrow)  # from ".." on
    page.key(_KEY.enter)
    assert dialog.folder == house
    page.key(_KEY.enter)  # "..": back, on the folder it came from
    assert dialog.folder == house.parent
    page.key(_KEY.enter)
    assert dialog.folder == house and not dialog.ready()
    page.key(_KEY.down_arrow)
    page.key(_KEY.enter)
    assert Path(dialog.result()[0]).parent == house


def test_thousands_of_files_are_all_reached(
    page: _Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [f"{n:04}.txt" for n in range(3000)]
    page.write(*names)
    read = page.hub.files.read
    readings: list[Path] = []

    def counted(folder: Path) -> Any:
        readings.append(folder)
        return read(folder)

    monkeypatch.setattr(page.hub.files, "read", counted)
    dialog = page.show(WebOpenFile(page.hub, "Open"))
    rows = [label for label in page.rects if label.endswith(".txt")]
    # Only the rows in view are drawn (each with its two buttons), and not read in every frame.
    assert 5 < len(rows) < 150 and len(readings) == 1
    assert len(_areas(page)) < 50
    page.key(_KEY.tab)
    _into_the_list(page)
    page.key(_KEY.end)
    page.frames(10)
    assert "2999.txt##2999.txt" in page.rects
    # The page forgets the buttons scrolled away.
    assert "0000.txt" not in _areas(page) and "2999.txt" in _areas(page)
    page.click("2999.txt##2999.txt", double=True)
    assert dialog.result() == [str(page.root / "2999.txt")]
