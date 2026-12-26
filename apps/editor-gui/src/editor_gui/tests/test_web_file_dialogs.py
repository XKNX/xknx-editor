"""The browser UI's file dialogs open, replace and delete only the file they show, and nothing the
browser sends gets out of the file folder. Used with real mouse, finger and key input."""

from __future__ import annotations

import os
import zipfile
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from imgui_bundle import imgui

from editor_gui import web
from editor_gui.strings import S
from editor_gui.web import dialogs, server
from editor_gui.web.dialogs import (
    WebDialog,
    WebOpenFile,
    WebSaveFile,
    WebSelectFolder,
)
from editor_gui.web.files import FileInUseError, safe_name, zip_folder
from editor_gui.web.server import WebHub
from editor_gui.web.touch import ImGuiTouchUi, TouchGestures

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
        for name in ("button", "selectable", "checkbox", "input_text"):
            monkeypatch.setattr(imgui, name, self._noting(getattr(imgui, name)))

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
    page.click("one##one", double=True)
    assert dialog.result() == str(page.root / "one")
    dialog = page.show(WebSelectFolder(page.hub, "Folder", offer_download=True))
    page.type("two")
    page.click(S.WEB_SELECT)
    assert dialog.result() == str(page.root / "two")
    assert (page.root / "two").is_dir()
    assert page.offered == [page.root / "one", page.root / "two"]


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
    assert Path(saved.result()).parent == page.root
    Path(saved.result()).write_text("saved")  # the file system takes the name
    folder = WebSelectFolder(page.hub, "Folder", name)
    folder.answer({"ok": True, "name": f"{name} folder"})
    assert Path(folder.result()).parent == page.root
    assert await _post(page.hub, opened.id, name, [b"up"]) == 200
    assert await _post(page.hub, opened.id, name, [b"up"]) == 200
    assert sorted(page.contents().values()) == ["saved", "up", "up"]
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
    archive_path = zip_folder(folder)
    with zipfile.ZipFile(archive_path) as archive:
        assert archive.namelist() == ["Store/a.txt"]
    archive_path.unlink()
    archive_path.parent.rmdir()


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
    # The list is wider than the screen: its delete buttons come with a swipe.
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
