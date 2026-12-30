"""Importing products from an address, a folder and files: the catalog holds what the result window
says, whatever goes wrong on the way. With the app's own workers and dialogs, a real catalog in a
temporary folder and a server on this computer."""

from __future__ import annotations

import json
import multiprocessing
import sqlite3
import threading
import time
import zipfile
from collections.abc import Callable
from functools import partial
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.product_import_support import (
    _Answer,
    _App,
    _send,
    _Server,
    _write,
)
from editor_gui.tests.product_import_support import app as app
from editor_gui.tests.product_import_support import server as server
from editor_gui.tests.product_import_support import surroundings as surroundings
from xknxeditor.app import settings
from xknxeditor.app.plugins.catalog import service as catalog_service
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.tests._product_files import (
    MASTER,
    import_and_die,
    knxprod,
    product_xml,
    release_zip,
    vd_file,
)
from xknxeditor.prod import vd
from xknxeditor.prod.openknx import monolithic_to_knxprod
from xknxeditor.prod.vd import archive

# pyright: reportPrivateUsage=false

_PASSWORD = "right-secret"
_WRONG = "wrong-secret"


def _send_broken_chunk(request: BaseHTTPRequestHandler) -> None:
    request.send_response(200)
    request.send_header("Transfer-Encoding", "chunked")
    request.end_headers()
    request.wfile.write(b"40\r\nPK")


def _import_url(app: _App, url: str) -> None:
    app._start_url_import(url)
    app.finish()


# --- from an address --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "content",
    [knxprod(1), release_zip(1), product_xml(1)],
    ids=["knxprod", "release", "xml"],
)
def test_address_of_a_file(app: _App, server: _Server, content: bytes) -> None:
    server.answers["/file"] = _send(content)
    _import_url(app, f"{server.url}/file")
    assert app.listed == [("demo1", True)]
    assert app.summary == S.KNXPROD_IMPORT_ALL_NEW(1).format(
        count=1, name=f"{server.url}/file"
    )
    assert app.in_catalog == ["demo1"]
    assert app.refreshed == 1


def _from_project() -> bytes:
    """The product 1 as a project brings it, with an application program that differs."""
    xml = product_xml(1).replace(b'PeiType="0"', b'PeiType="1"')
    return monolithic_to_knxprod(xml, MASTER)


def test_a_product_of_other_hardware_kept_from_a_project_is_named(
    app: _App, tmp_path: Path
) -> None:
    # It has the application program of the file's product, with another content.
    xml = product_xml(1).replace(b"demo1", b"other1")
    xml = xml.replace(b'PeiType="0"', b'PeiType="1"')
    app._catalog_service.import_project_archive(monolithic_to_knxprod(xml, MASTER))
    file = tmp_path / "Demo.knxprod"
    file.write_bytes(knxprod(1))
    app._load_product(str(file))
    app.finish()
    assert app.listed == [("demo1", True)]
    # Only what is true for it: the application program is the file's now, and the file cannot
    # bring the product back once it is deleted.
    assert (
        app._knxprod_msg
        == f"{S.KNXPROD_IMPORT_APPLICATION_DIFFERS}\nother1 Demo 1, text 0"
    )
    application = app._catalog_service.get_application("M-00FA_A-A001-01-0000")
    assert application is not None and application.program.pei_type == 0


@pytest.mark.parametrize("way", ["file", "files", "address"])
def test_a_product_kept_from_a_project_is_told(
    app: _App, server: _Server, tmp_path: Path, way: str
) -> None:
    catalog = app._catalog_service
    catalog.import_project_archive(_from_project())
    file = tmp_path / "Demo.knxprod"
    file.write_bytes(knxprod(1))
    server.answers["/file"] = _send(knxprod(1))

    def load() -> None:
        if way == "file":
            app._load_product(str(file))
        elif way == "files":
            app._start_files_import([str(file)])
        else:
            app._start_url_import(f"{server.url}/file")
        app.finish()

    load()
    assert app.listed == [("demo1", False)]
    assert app._knxprod_msg == f"{S.KNXPROD_IMPORT_DIFFERS}\ndemo1 Demo 1, text 0"
    # Deleted and loaded again, as the message says, the file's product is in the catalog.
    for product in catalog.get_products():
        catalog.delete_product(product.product_ref_id)
    app._knxprod_msg = None
    load()
    assert app.listed == [("demo1", True)] and app._knxprod_msg is None


def test_address_that_redirects(app: _App, server: _Server) -> None:
    server.answers["/old"] = _send(b"", 302, Location="/new")
    server.answers["/new"] = _send(knxprod(1))
    _import_url(app, f"{server.url}/old")
    assert app.listed == [("demo1", True)]
    assert server.asked == ["/old", "/new"]


def _release(server: _Server, *names: str) -> None:
    server.answers["/repos/o/r/releases/latest"] = _send(
        json.dumps(
            {
                "assets": [
                    {"name": n, "browser_download_url": f"{server.url}/{n}"}
                    for n in names
                ]
            }
        ).encode()
    )


def test_github_release_with_several_files(app: _App, server: _Server) -> None:
    # The one .knxprod is taken, whatever else the release has.
    _release(server, "firmware.uf2", "sources.zip", "Demo.knxprod")
    server.answers["/Demo.knxprod"] = _send(knxprod(1))
    _import_url(app, "https://github.com/o/r/releases/latest")
    assert app.listed == [("demo1", True)]


@pytest.mark.parametrize(
    ("names", "reason"),
    [
        (("a.zip", "b.zip"), "release has several assets (a.zip, b.zip)"),
        (("firmware.uf2",), "release has no .knxprod or .zip asset"),
    ],
)
def test_github_release_without_one_product_file(
    app: _App, server: _Server, names: tuple[str, ...], reason: str
) -> None:
    _release(server, *names)
    _import_url(app, "https://github.com/o/r")
    assert reason in (app._knxprod_msg or "")
    assert server.asked == ["/repos/o/r/releases/latest"]


def _hang_up(request: BaseHTTPRequestHandler) -> None:
    """End the connection without an answer."""


_CUT = knxprod(2)[:-200]
_OTHER_ZIP = release_zip(2).replace(b"content.xml", b"other00.xml")
_FAILURES: dict[str, tuple[_Answer, str]] = {
    "not found": (_send(b"", 404), "404"),
    "no answer": (_hang_up, ""),
    "cut short": (_send(_CUT, length=len(_CUT) + 200), "before the whole file"),
    "cut in a chunk": (_send_broken_chunk, "before the whole file"),
    "too large": (_send(b"PK" + bytes(20_000)), "size limit"),
    "a web page": (_send(b"<html>Sign in</html>"), "not a .knxprod"),
    "another zip": (_send(_OTHER_ZIP), "neither a .knxprod"),
}


@pytest.mark.parametrize("failure", _FAILURES)
def test_failed_download_is_told_and_changes_nothing(
    app: _App, server: _Server, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    app._catalog_service.import_knxprod_data(knxprod(1))
    before = app.stored()
    patch_app_global(
        monkeypatch,
        "_download_bytes",
        partial(main._download_bytes, max_bytes=20_000),
    )
    server.answers["/file"], reason = _FAILURES[failure]
    _import_url(app, f"{server.url}/file")
    start = S.URL_IMPORT_FAILED.format(error="")
    message = app._knxprod_msg or ""
    assert message.startswith(start) and len(message) > len(start)
    assert reason in message
    assert app.listed == []
    assert app.stored() == before


def test_file_without_products(app: _App, server: _Server) -> None:
    # Not "already in the catalog": the catalog has nothing of it.
    server.answers["/file"] = _send(knxprod(1, items=0))
    _import_url(app, f"{server.url}/file")
    message = S.KNXPROD_IMPORT_NO_PRODUCTS.format(name=f"{server.url}/file")
    assert app._knxprod_msg == message
    assert app.in_catalog == []


# --- from a folder and from several files -------------------------------------------------------


def test_folder_with_good_and_damaged_files(app: _App, tmp_path: Path) -> None:
    folder = tmp_path / "products"
    _write(folder, good__knxprod=knxprod(1), page__xml=b"<html/>", notes__txt=b"x")
    _write(folder, other__zip=_OTHER_ZIP, cut__xml=b"<html>", page__knxprod=b"<html/>")
    _write(folder, text__zip=b"no archive", other__knxprod=_OTHER_ZIP)
    _write(folder / "sub", also__xml=product_xml(2), cut__zip=release_zip(3)[:-90])
    _write(folder / "sub", old__vd5=vd_file(b"dump", _PASSWORD))
    app._start_folder_import(str(folder))
    app.finish()
    assert app.listed == [("demo1", True), ("demo2", True)]
    assert app.in_catalog == ["demo1", "demo2"]
    heading, *skipped = (app._knxprod_msg or "").splitlines()
    assert heading == S.KNXPROD_IMPORT_SKIPPED.format(count=6)
    # Every one by its place in the folder, with a reason. Not mentioned: other files, and an
    # intact .xml and .zip that are no product file.
    reasons = dict(line.split(": ", 1) for line in skipped)
    assert {Path(name).as_posix() for name in reasons} == {
        "cut.xml",
        "text.zip",
        "page.knxprod",
        "other.knxprod",
        "sub/cut.zip",
        "sub/old.vd5",
    }
    assert "not a .knxprod" in reasons["page.knxprod"]
    assert "password" in reasons[str(Path("sub/old.vd5"))]
    assert all(reasons.values())


def test_folder_with_unrelated_files_only(app: _App, tmp_path: Path) -> None:
    _write(tmp_path / "p", page__xml=b"<html/>", other__zip=_OTHER_ZIP)
    app._start_folder_import(str(tmp_path / "p"))
    app.finish()
    assert app._knxprod_msg == S.FOLDER_IMPORT_EMPTY
    # A file somebody chose is named, whatever it is.
    app._start_files_import([str(tmp_path / "p" / "page.xml")])
    app.finish()
    assert "page.xml: " in (app._knxprod_msg or "")


def test_result_window_shows_products_and_skipped_files(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _write(tmp_path / "p", a__knxprod=knxprod(1), b__knxprod=b"broken")
    app._start_files_import(paths)
    drawn: set[str] = set()
    for name in ("text_wrapped", "text_unformatted", "text_colored"):
        draw = getattr(imgui, name)

        def spy(*args: Any, draw: Callable[..., None] = draw) -> None:
            drawn.add(args[-1])
            draw(*args)

        monkeypatch.setattr(imgui, name, spy)
    app.finish()
    assert app.summary in drawn
    assert S.KNXPROD_STATUS_NEW in drawn
    assert any("b.knxprod: " in text for text in drawn)
    app.key(imgui.Key.escape)
    assert (app._import_rows, app._knxprod_msg) == (None, None)


def test_the_next_result_replaces_the_one_before(app: _App, tmp_path: Path) -> None:
    good, broken = _write(tmp_path / "p", a__knxprod=knxprod(1), b__knxprod=b"broken")
    app._start_files_import([good, broken])
    app.finish()
    assert app.listed and app._knxprod_msg
    app._load_product(good)
    app.finish()
    assert app.listed == [("demo1", False)]
    assert app._knxprod_msg is None


def test_only_damaged_files(app: _App, tmp_path: Path) -> None:
    before = app.stored()
    app._start_files_import(_write(tmp_path / "p", a__knxprod=b"broken"))
    app.finish()
    assert app.listed == []
    assert (app._knxprod_msg or "").startswith(
        S.KNXPROD_IMPORT_SKIPPED.format(count=1) + "\na.knxprod: "
    )
    assert app.stored() == before


@pytest.mark.parametrize("content", [b"broken", knxprod(1)[:-90], b""])
def test_damaged_product_file_is_told(
    app: _App, tmp_path: Path, content: bytes
) -> None:
    before = app.stored()
    (path,) = _write(tmp_path / "p", a__knxprod=content)
    app._load_product(path)
    app.finish()
    start = S.KNXPROD_IMPORT_FAILED.format(name="a.knxprod", error="")
    message = app._knxprod_msg or ""
    assert message.startswith(start) and len(message) > len(start)
    assert app.stored() == before


# --- older files with a password ----------------------------------------------------------------


@pytest.fixture
def old_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A product database with a password. It is decrypted for real; its table dump is the product
    XML itself, so there is nothing to convert."""

    def convert(source: bytes, master_xml: bytes, **options: Any) -> bytes:
        monkeypatch.setattr(archive, "Dump", bytes)
        dump = archive.read_dump(
            source, passwords=options["passwords"], opened=options["opened"]
        )
        return monolithic_to_knxprod(cast(bytes, dump), master_xml)

    monkeypatch.setattr(vd, "vd_to_knxprod", convert)
    (path,) = _write(tmp_path / "old", a__vd5=vd_file(product_xml(1), _PASSWORD))
    return path


def _assert_kept_secret(app: _App, config: Path, *, stored: bool) -> None:
    """No password is in the log or a file, only the right one in the settings when ``stored``."""
    assert app.log.lines
    for password in (_PASSWORD, _WRONG):
        assert not any(password in line for line in app.log.lines)
        holding = [
            path
            for path in (*config.rglob("*"), *app.folder.rglob("*"))
            if path.is_file() and password.encode() in path.read_bytes()
        ]
        expected = stored and password == _PASSWORD
        assert holding == ([config / "catalog.json"] if expected else [])


def test_right_password(app: _App, old_file: str, surroundings: Path) -> None:
    app._load_product(old_file)
    app.finish()
    assert app.asks_password
    assert app.in_catalog == []
    app.enter_password(_PASSWORD)
    app.finish()
    assert not app.asks_password
    assert app.listed == [("demo1", True)]
    assert app._vd_password == ""
    _assert_kept_secret(app, surroundings, stored=True)


def test_wrong_password_is_told_and_asked_again(
    app: _App, old_file: str, surroundings: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []
    text_colored = imgui.text_colored
    monkeypatch.setattr(
        imgui,
        "text_colored",
        lambda color, text: (told.append(text), text_colored(color, text)),
    )
    app._load_product(old_file)
    app.finish()
    assert S.IMPORT_PASSWORD_WRONG not in told
    app.enter_password(_WRONG)
    app.finish()
    assert app.asks_password
    assert S.IMPORT_PASSWORD_WRONG in told
    assert app.in_catalog == []
    _assert_kept_secret(app, surroundings, stored=False)
    app.enter_password(_PASSWORD)
    app.finish()
    assert app.listed == [("demo1", True)]
    _assert_kept_secret(app, surroundings, stored=True)


def _seems_to_fit(path: str) -> str:
    """A wrong password the check byte of the product database at ``path`` does not notice, as
    one in 256."""
    with zipfile.ZipFile(path) as zf:
        (entry,) = zf.infolist()
    data = Path(path).read_bytes()
    start = data.index(entry.filename.encode()) + len(entry.filename)
    for number in range(100_000):
        password = f"seems-to-fit-{number}"
        keys = archive._keys(password.encode())  # pyright: ignore[reportPrivateUsage]
        header = archive._decrypt(data[start : start + 12], keys)  # pyright: ignore[reportPrivateUsage]
        if header[11] == entry.CRC >> 24:
            return password
    raise AssertionError("no such password")


def test_wrong_password_that_seems_to_fit_is_asked_for_again(
    app: _App, old_file: str, surroundings: Path
) -> None:
    app._load_product(old_file)
    app.finish()
    app.enter_password(_seems_to_fit(old_file))
    app.finish()
    # The file may be damaged as well.
    assert not app.asks_password
    assert "or the password is wrong" in (app._knxprod_msg or "")
    assert settings.load_settings("catalog") == {}
    app._load_product(old_file)
    app.finish()
    assert app.asks_password
    app.enter_password(_PASSWORD)
    app.finish()
    assert app.listed == [("demo1", True)]
    _assert_kept_secret(app, surroundings, stored=True)


@pytest.mark.parametrize("known", ["stored", "built in"])
def test_known_password_that_only_seems_to_fit_does_not_keep_from_asking(
    app: _App, old_file: str, monkeypatch: pytest.MonkeyPatch, known: str
) -> None:
    other = _seems_to_fit(old_file)
    if known == "stored":
        settings.save_settings("catalog", {"vd_passwords": [other]})
    else:
        monkeypatch.setattr(archive, "configured_passwords", lambda: (other.encode(),))
    app._load_product(old_file)
    app.finish()
    assert app.asks_password
    app.enter_password(_PASSWORD)
    app.finish()
    assert app.listed == [("demo1", True)]


def test_built_in_password_that_is_no_text(
    app: _App, tmp_path: Path, old_file: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    password = b"\xff\xfe"
    monkeypatch.setattr(archive, "configured_passwords", lambda: (password,))
    Path(old_file).write_bytes(vd_file(product_xml(1), password))
    app._load_product(old_file)
    app.finish()
    assert app.listed == [("demo1", True)]
    assert settings.load_settings("catalog") == {}


def test_empty_password_is_not_tried(app: _App, old_file: str) -> None:
    app._load_product(old_file)
    app.finish()
    tries = len(app.log.lines)
    app.key(imgui.Key.enter)
    assert app.asks_password
    assert app._bg_thread is None
    assert len(app.log.lines) == tries


def test_canceled_password(
    app: _App, old_file: str, surroundings: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = app.stored()
    app._load_product(old_file)
    app.finish()
    imgui.get_io().add_input_characters_utf8(_PASSWORD)
    app.frames(2)
    assert app._vd_password == _PASSWORD
    with monkeypatch.context() as patch:
        patch_app_global(
            patch, "dialog_buttons", lambda *labels: labels.index(S.BTN_CANCEL)
        )
        app.frames(1)
    assert not app.asks_password
    assert app._vd_password == ""
    assert app._vd_password_retry is None
    assert app._bg_thread is None
    assert app.stored() == before
    _assert_kept_secret(app, surroundings, stored=False)


def test_password_entered_before_opens_the_files_of_a_folder(
    app: _App, old_file: str
) -> None:
    catalog_service.use_vd_password(_WRONG)
    catalog_service.use_vd_password(_PASSWORD)
    app._start_folder_import(str(Path(old_file).parent))
    app.finish()
    assert app.listed == [("demo1", True)]


def test_stored_password_opens_files_after_a_restart(
    app: _App, old_file: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.save_settings("catalog", {"vd_passwords": ["other"], "more": 1})
    app._load_product(old_file)
    app.finish()
    app.enter_password(_PASSWORD)
    app.finish()
    stored = {"vd_passwords": ["other", _PASSWORD], "more": 1}
    assert settings.load_settings("catalog") == stored
    monkeypatch.setattr(catalog_service, "_entered_vd_passwords", [])
    app._load_product(old_file)
    app.finish()
    assert not app.asks_password
    assert app.listed == [("demo1", False)]
    assert settings.load_settings("catalog") == stored


def test_password_that_cannot_be_stored_is_kept_until_the_end(
    app: _App, old_file: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "save_settings", lambda name, data: None)
    catalog_service.use_vd_password(_PASSWORD)
    for new in (True, False):
        app._load_product(old_file)
        app.finish()
        assert not app.asks_password
        assert app.listed == [("demo1", new)]


def test_built_in_password_is_not_stored(
    app: _App, old_file: str, surroundings: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(archive, "configured_passwords", lambda: (_PASSWORD.encode(),))
    catalog_service.use_vd_password(_WRONG)
    app._load_product(old_file)
    app.finish()
    assert app.listed == [("demo1", True)]
    _assert_kept_secret(app, surroundings, stored=False)


# --- counting -----------------------------------------------------------------------------------


@pytest.mark.parametrize("way", ["file", "files", "address"])
def test_new_and_known_products_are_counted(
    app: _App, tmp_path: Path, server: _Server, way: str
) -> None:
    app._catalog_service.import_knxprod_data(knxprod(1))
    # Two catalog items with texts of their own name each product: it is one version.
    content = monolithic_to_knxprod(product_xml(1, 2, 3, items=2), MASTER)
    (path,) = _write(tmp_path / "p", a__knxprod=content)
    server.answers["/file"] = _send(content)
    if way == "file":
        app._load_product(path)
        name = "a.knxprod"
    elif way == "files":
        app._start_files_import([path])
        name = "a.knxprod"
    else:
        name = f"{server.url}/file"
        app._start_url_import(name)
    app.finish()
    assert app.listed == [("demo1", False), ("demo2", True), ("demo3", True)]
    assert app.summary == main._import_summary(3, 2, name)
    assert app.in_catalog == ["demo1", "demo2", "demo3"]


def test_the_same_product_in_two_files(app: _App, tmp_path: Path) -> None:
    paths = _write(
        tmp_path / "p",
        a__knxprod=knxprod(1),
        b__knxprod=knxprod(1),
        c__xml=product_xml(1, 2),
    )
    app._start_files_import(paths)
    app.finish()
    assert app.listed == [("demo1", True), ("demo2", True)]
    app._start_files_import(paths)
    app.finish()
    assert app.listed == [("demo1", False), ("demo2", False)]


# --- several imports, closing and failures while storing -----------------------------------------


def test_a_second_import_does_not_start_during_the_first(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _write(tmp_path / "p", a__knxprod=knxprod(1), b__knxprod=knxprod(2))
    go_on = threading.Event()
    import_contents = app._catalog_service.import_knxprod_contents

    def slow(*args: Any, **options: Any) -> Any:
        assert go_on.wait(30)
        return import_contents(*args, **options)

    monkeypatch.setattr(app._catalog_service, "import_knxprod_contents", slow)
    app._load_product(first)
    app._load_product(second)
    go_on.set()
    app.finish()
    assert app.listed == [("demo1", True)]
    assert app.in_catalog == ["demo1"]


@pytest.mark.parametrize("numbers", [(1, 2), (1, 1)], ids=["different", "same"])
def test_imports_on_two_threads(app: _App, numbers: tuple[int, int]) -> None:
    # An import of the window and a download of the online catalog, which takes no lock.
    service = app._catalog_service
    start = threading.Barrier(2)
    errors: list[Exception] = []

    def run(work: Callable[[bytes], object], content: bytes) -> None:
        start.wait(30)
        try:
            work(content)
        except Exception as e:
            errors.append(e)

    first, second = numbers
    threads = [
        threading.Thread(
            target=run,
            args=(
                lambda data: service.import_product_source_contents(data, MASTER),
                knxprod(first),
            ),
        ),
        threading.Thread(
            target=run, args=(service.import_knxprod_data, knxprod(second))
        ),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert errors == []
    assert app.in_catalog == sorted({f"demo{n}" for n in numbers})
    for product in service.get_products():
        assert service.get_application(product.application_id or "") is not None


@pytest.mark.parametrize("at", ["written", "stored", "committed"])
def test_closing_the_editor_during_an_import(tmp_path: Path, at: str) -> None:
    folder = tmp_path / "data"
    folder.mkdir()
    service = CatalogService(folder / "catalog.db")
    service.import_knxprod_data(knxprod(1))
    service._service.close()
    process = multiprocessing.get_context("spawn").Process(
        target=import_and_die, args=(folder / "catalog.db", 2, at)
    )
    process.start()
    process.join(60)
    assert process.exitcode == 7
    service = CatalogService(folder / "catalog.db")
    with sqlite3.connect(folder / "catalog.db") as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    db.close()
    assert [p.order_number for p in service.get_products()] == ["demo1"]
    imported = service.import_product_source_contents(product_xml(2), MASTER)
    assert len(imported.new) == 1
    # What the ended import left behind goes once it is old enough to be nobody's.
    service._service.tidy_store(time.time() + 2 * 3600)
    assert len(list((folder / "knxprod").iterdir())) == 2
    service._service.close()


def test_a_product_file_that_cannot_be_stored(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = app.stored()
    (path,) = _write(tmp_path / "p", a__knxprod=knxprod(1))
    replace = Path.replace

    def failing(self: Path, target: Path) -> Path:
        if target.suffix == ".knxprod":
            raise OSError("disk full")
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", failing)
    app._load_product(path)
    app.finish()
    assert app._knxprod_msg == S.KNXPROD_IMPORT_FAILED.format(
        name="a.knxprod", error="disk full"
    )
    assert app.stored() == before
    # The fixture checks that no temporary file is left.
