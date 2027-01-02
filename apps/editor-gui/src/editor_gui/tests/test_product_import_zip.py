"""Product files the way manufacturers hand them out: in a ZIP, and several at once. Every way of
importing takes them, with one result window."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import file_dialogs
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app import master_data
from xknxeditor.app.plugins.catalog import product_files
from xknxeditor.app.plugins.catalog.service import use_vd_password
from xknxeditor.app.tests._product_files import (
    knxprod,
    product_xml,
    release_zip,
    vd_file,
    zip_of,
)
from xknxeditor.prod import vd
from xknxeditor.prod.openknx import monolithic_to_knxprod
from xknxeditor.prod.vd import archive

from .product_import_support import _App, _send, _Server, _write
from .product_import_support import app as app
from .product_import_support import server as server
from .product_import_support import surroundings as surroundings

# pyright: reportPrivateUsage=false


@pytest.fixture(autouse=True)
def databases(monkeypatch: pytest.MonkeyPatch) -> None:
    """The table dump of a product database is the product XML itself; it is decrypted for real."""

    def convert(source: bytes, master_xml: bytes, **options: Any) -> bytes:
        monkeypatch.setattr(archive, "Dump", bytes)
        dump = archive.read_dump(
            source, passwords=options["passwords"], opened=options["opened"]
        )
        return monolithic_to_knxprod(cast(bytes, dump), master_xml)

    monkeypatch.setattr(vd, "vd_to_knxprod", convert)


def _old(number: int, password: str = "secret") -> bytes:
    return vd_file(product_xml(number), password)


def _import(app: _App, way: str, path: str, server: _Server) -> None:
    if way == "file":
        app._load_product(path)
    elif way == "files":
        app._start_files_import([path])
    elif way == "folder":
        app._start_folder_import(str(Path(path).parent))
    else:
        server.answers["/a.zip"] = _send(Path(path).read_bytes())
        app._start_url_import(f"{server.url}/a.zip")
    app.finish()


def _skipped(app: _App) -> dict[str, str]:
    heading, *lines = (app._knxprod_msg or "").splitlines()
    assert heading == S.KNXPROD_IMPORT_SKIPPED.format(count=len(lines))
    reasons: dict[str, str] = {}
    for line in lines:
        # The name of a file in a ZIP has a colon as well.
        found = re.fullmatch(r"((?:[^:]+\.zip: )?[^:]+): (.+)", line)
        assert found is not None
        reasons[found[1]] = found[2]
    return reasons


_WAYS = pytest.mark.parametrize("way", ["file", "files", "folder", "address"])


@_WAYS
def test_a_zip_with_one_product_file(
    app: _App, tmp_path: Path, server: _Server, way: str
) -> None:
    data = zip_of({"manual.pdf": b"%PDF", "sub/Dimmer.knxprod": knxprod(1)})
    (path,) = _write(tmp_path / "p", a__zip=data)
    _import(app, way, path, server)
    assert app.listed == [("demo1", True)]
    assert app._knxprod_msg is None
    assert app.refreshed == 1


@_WAYS
def test_the_others_in_a_zip_are_imported_beside_a_damaged_one(
    app: _App, tmp_path: Path, server: _Server, way: str
) -> None:
    data = zip_of(
        {
            "one.knxprod": knxprod(1),
            "bad.knxprod": b"broken",
            "two.vd5": vd_file(product_xml(2), "known"),
            "in.zip": zip_of({"x.knxprod": knxprod(3)}),
            "House.knxproj": b"x",
        }
    )
    (path,) = _write(tmp_path / "p", a__zip=data)
    use_vd_password("known")
    _import(app, way, path, server)
    assert app.listed == [("demo1", True), ("demo2", True)]
    reasons = _skipped(app)
    assert reasons.pop("a.zip: bad.knxprod")
    assert reasons == {
        "a.zip: in.zip": S.ZIP_IN_ZIP,
        "a.zip: House.knxproj": S.ZIP_HOLDS_PROJECT,
    }


@_WAYS
def test_a_zip_with_a_project_only(
    app: _App, tmp_path: Path, server: _Server, way: str
) -> None:
    before = app.stored()
    (path,) = _write(tmp_path / "p", a__zip=zip_of({"House.knxproj": b"x"}))
    _import(app, way, path, server)
    assert _skipped(app) == {"a.zip: House.knxproj": S.ZIP_HOLDS_PROJECT}
    assert app.listed == []
    assert app.stored() == before


@pytest.mark.parametrize("way", ["file", "address"])
def test_a_chosen_zip_without_products_is_told(
    app: _App, tmp_path: Path, server: _Server, way: str
) -> None:
    (path,) = _write(tmp_path / "p", a__zip=zip_of({"photo.jpg": b"x"}))
    _import(app, way, path, server)
    assert "neither a .knxprod" in (app._knxprod_msg or "")


def test_a_folder_names_only_the_zips_with_products(app: _App, tmp_path: Path) -> None:
    _write(
        tmp_path / "p",
        photos__zip=zip_of({"photo.jpg": b"x"}),
        nested__zip=zip_of({"photos.zip": zip_of({"photo.jpg": b"x"})}),
        bad__zip=zip_of({"bad.knxprod": b"broken"}),
        good__zip=zip_of({"good.knxprod": knxprod(1)}),
    )
    app._start_folder_import(str(tmp_path / "p"))
    app.finish()
    assert app.listed == [("demo1", True)]
    assert set(_skipped(app)) == {"bad.zip: bad.knxprod"}


def test_a_large_file_in_a_zip(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(product_files, "MAX_INPUT", 1 << 20)
    data = zip_of({"big.knxprod": bytes(2 << 20), "a.knxprod": knxprod(1)})
    app._load_product(*_write(tmp_path / "p", a__zip=data))
    app.finish()
    assert app.listed == [("demo1", True)]
    assert _skipped(app) == {"a.zip: big.knxprod": S.ZIP_TOO_LARGE}


def test_without_internet_only_files_that_need_master_data_fail(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(master_data, "master_xml_bytes", lambda: None)
    _write(
        tmp_path / "p",
        a__knxprod=knxprod(1),
        b__zip=zip_of({"b.knxprod": knxprod(2)}),
        c__zip=release_zip(3),
    )
    app._start_folder_import(str(tmp_path / "p"))
    app.finish()
    assert app.listed == [("demo1", True), ("demo2", True)]
    assert "KNX master data unavailable" in (app._knxprod_msg or "")
    assert "c.zip: " in (app._knxprod_msg or "")


# --- several files in File > Load KNX Product ----------------------------------------------------


def test_several_files_give_one_result(app: _App, tmp_path: Path) -> None:
    paths = _write(
        tmp_path / "p",
        a__knxprod=knxprod(1),
        b__zip=zip_of({"b.knxprod": knxprod(2)}),
        c__zip=release_zip(3),
        d__xml=product_xml(4),
        empty__knxprod=knxprod(5, items=0),
        photos__zip=zip_of({"photo.jpg": b"x"}),
    )
    app._load_product(*paths)
    app.finish()
    assert app.listed == [(f"demo{n}", True) for n in (1, 2, 3, 4)]
    reasons = _skipped(app)
    # Chosen one by one, so each is named.
    assert reasons["empty.knxprod"] == S.KNXPROD_IMPORT_NONE_INSIDE
    assert set(reasons) == {"empty.knxprod", "photos.zip"}


def test_the_dialog_takes_several_files_and_zips(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[Any, ...]] = []
    monkeypatch.setattr(file_dialogs, "open_file", lambda *args: asked.append(args))
    app._can_launch_file_dialog = lambda: True  # type: ignore[method-assign]
    app._files = file_dialogs.Asked()
    app._choose_product_file()
    ((_title, _folder, filters, options),) = asked
    assert "*.zip" in filters[1].split()
    assert options == pfd.opt.multiselect


class _Dialogs(SimpleNamespace):
    """An app in which every other dialog is closed."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_poll"):
            return lambda: None
        return None


def test_every_chosen_file_reaches_the_import(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded: list[tuple[str, ...]] = []
    app = _Dialogs(
        _load_product=lambda *paths: loaded.append(paths),
        _can_launch_file_dialog=lambda: True,
        _files=file_dialogs.Asked(),
    )
    chosen = SimpleNamespace(ready=lambda: True, result=lambda: ["/a.zip", "/b.vd5"])
    monkeypatch.setattr(file_dialogs, "open_file", lambda *_: chosen)
    KnxGuiApp._choose_product_file(cast(Any, app))
    for _ in range(2):
        KnxGuiApp._poll_dialogs(cast(Any, app))
    assert loaded == [("/a.zip", "/b.vd5")]


def test_a_project_among_the_files_is_imported_after_them(
    app: _App, tmp_path: Path
) -> None:
    prompted: list[tuple[str, list[str]]] = []
    app._prompt_import_dest = lambda source: prompted.append(  # type: ignore[method-assign]
        (Path(source).name, app.in_catalog)
    )
    paths = _write(
        tmp_path / "p", a__knxproj=b"x", b__knxprod=knxprod(1), c__knxproj=b"x"
    )
    app._load_product(*paths)
    app.finish()
    assert prompted == [("a.knxproj", ["demo1"])]
    assert app.listed == [("demo1", True)]
    assert _skipped(app) == {"c.knxproj": S.ZIP_HOLDS_PROJECT}


# --- passwords -----------------------------------------------------------------------------------


def _count_imports(app: _App, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    tried: list[str] = []
    import_contents = app._catalog_service.import_knxprod_contents

    def counted(file: Any, **options: Any) -> Any:
        tried.append(file.name)
        return import_contents(file, **options)

    monkeypatch.setattr(app._catalog_service, "import_knxprod_contents", counted)
    return tried


def test_only_the_file_that_needs_a_password_is_repeated(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tried = _count_imports(app, monkeypatch)
    paths = _write(
        tmp_path / "p",
        a__knxprod=knxprod(1),
        b__zip=zip_of({"old.vd5": _old(2), "new.knxprod": knxprod(3)}),
        c__vd5=_old(4, "another"),
    )
    app._load_product(*paths)
    app.finish()
    assert app.asks_password
    assert app._vd_password_files.splitlines() == ["b.zip: old.vd5", "c.vd5"]
    assert app._import_rows is None  # one result, once all is done
    app.enter_password("secret")
    app.finish()
    # The first password opened one of them, the other one is asked for again.
    assert app.asks_password
    assert app._vd_password_files == "c.vd5"
    app.enter_password("another")
    app.finish()
    assert app.listed == [(f"demo{n}", True) for n in (1, 2, 3, 4)]
    assert app._knxprod_msg is None
    first = ["a.knxprod", "b.zip: old.vd5", "b.zip: new.knxprod", "c.vd5"]
    assert tried == [*first, "b.zip: old.vd5", "c.vd5", "c.vd5"]


def test_without_the_password_the_others_are_listed(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app._load_product(
        *_write(tmp_path / "p", a__knxprod=knxprod(1), b__vd5=_old(2, "secret"))
    )
    app.finish()
    assert app.asks_password
    with monkeypatch.context() as patch:
        patch_app_global(
            patch, "dialog_buttons", lambda *labels: labels.index(S.BTN_CANCEL)
        )
        app.frames(1)
    app.finish()
    assert not app.asks_password
    assert app.listed == [("demo1", True)]
    assert _skipped(app) == {"b.vd5": S.KNXPROD_IMPORT_NO_PASSWORD}


# --- cancel ----------------------------------------------------------------------------------------


@_WAYS
def test_cancel_keeps_what_is_finished(
    app: _App,
    tmp_path: Path,
    server: _Server,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
) -> None:
    import_contents = app._catalog_service.import_knxprod_contents

    def cancelled_in_the_second(
        file: Any, *, cancel: threading.Event, **options: Any
    ) -> Any:
        if file.name.endswith("b.knxprod"):
            cancel.set()
        return import_contents(file, cancel=cancel, **options)

    monkeypatch.setattr(
        app._catalog_service, "import_knxprod_contents", cancelled_in_the_second
    )
    data = zip_of({f"{n}.knxprod": knxprod(i) for i, n in enumerate("abc", 1)})
    (path,) = _write(tmp_path / "p", a__zip=data)
    _import(app, way, path, server)
    assert app.listed == [("demo1", True)]
    assert app.in_catalog == ["demo1"]
    # Nothing of the second file is left in the store.
    assert len(app.stored()[1]) == 1


def test_a_failure_while_listing_the_products_is_told(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object) -> None:
        raise KeyError("facts")

    monkeypatch.setattr(app, "_product_import_rows", broken)
    app._load_product(*_write(tmp_path / "p", a__knxprod=knxprod(1)))
    app.finish()
    assert "KeyError" in (app._knxprod_msg or "")


def test_the_password_window_names_the_files(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn: set[str] = set()
    draw: Callable[[str], None] = imgui.text_wrapped

    def spy(text: str) -> None:
        drawn.add(text)
        draw(text)

    monkeypatch.setattr(imgui, "text_wrapped", spy)
    app._load_product(*_write(tmp_path / "p", a__vd5=_old(1)))
    app.finish()
    # One file alone is clear.
    assert not any("a.vd5" in text for text in drawn)
    app.enter_password("secret")
    app.finish()
    app._load_product(
        *_write(tmp_path / "q", b__vd5=_old(2, "x1"), c__knxprod=knxprod(3))
    )
    app.finish()
    assert "b.vd5" in drawn
