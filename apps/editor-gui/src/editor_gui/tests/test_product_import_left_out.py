"""The result window of a product import names what of a product database could not be converted,
and marks the products whose program is missing."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.left_out import left_out_text
from editor_gui.strings import S
from editor_gui.theme import status_color
from xknxeditor.app.tests._product_files import product_xml, vd_file
from xknxeditor.prod import vd
from xknxeditor.prod.openknx import monolithic_to_knxprod
from xknxeditor.prod.vd import LeftOut, ProductWithoutProgram

from .product_import_support import _App, _send, _Server, _write
from .product_import_support import app as app
from .product_import_support import server as server
from .product_import_support import surroundings as surroundings

# pyright: reportPrivateUsage=false

# Product 2 is in the catalog without its program, product 9 is not imported.
_IN_CATALOG = ProductWithoutProgram(
    "M-00FA_H-demo2-1_P-demo2",
    "Demo 2",
    "demo2",
    "Demo Maker",
    "M-00FA_H-demo2-1_HP-A002-01-0000",
)
_ABSENT = ProductWithoutProgram(
    "M-00FA_H-demo9-1_P-demo9", "Demo 9", "demo9", "Demo Maker", None
)
_FILE = LeftOut("file", "docs\\a.txt", "The path leads out of the folder")
_PROGRAM = LeftOut("program", "Dimmer v1", "KeyError: 'X'", (_ABSENT, _IN_CATALOG))
_LOSSES = [_FILE, _PROGRAM]


@pytest.fixture
def losses(monkeypatch: pytest.MonkeyPatch) -> list[LeftOut]:
    """What the conversion of every product database leaves out; it holds the products 1 and 2."""
    parts: list[LeftOut] = []

    def convert(source: bytes, master_xml: bytes, **options: Any) -> bytes:
        for part in parts:
            options["left_out"](part)
        return monolithic_to_knxprod(product_xml(1, 2), master_xml)

    monkeypatch.setattr(vd, "vd_to_knxprod", convert)
    return parts


def _old(folder: Path, name: str = "old__vd5") -> str:
    return _write(folder, **{name: vd_file(b"dump", "x")})[0]


def _import(app: _App, way: str, path: str, server: _Server) -> str:
    """Import ``path`` in one of the three ways; what its lines start with."""
    if way == "file":
        app._load_product(path)
        prefix = ""
    elif way == "files":
        app._start_files_import([path])
        prefix = f"{Path(path).name}: "
    else:
        server.answers["/old.vd5"] = _send(Path(path).read_bytes())
        app._start_url_import(f"{server.url}/old.vd5")
        prefix = ""
    app.finish()
    return prefix


@pytest.mark.parametrize("way", ["file", "files", "address"])
def test_left_out_parts_are_named_with_their_reason(
    app: _App, server: _Server, tmp_path: Path, losses: list[LeftOut], way: str
) -> None:
    losses += _LOSSES
    prefix = _import(app, way, _old(tmp_path / "p"), server)
    # The program first: without it a product cannot be used.
    program = S.LEFT_OUT_PROGRAM.format(name="Dimmer v1", reason="KeyError: 'X'")
    file = S.LEFT_OUT_FILE.format(name=_FILE.name, reason=_FILE.reason)
    assert (app._knxprod_msg or "").splitlines() == [
        S.LEFT_OUT_HEADING.format(count=2),
        prefix + program,
        prefix + file,
    ]
    assert app._import_rows is not None
    assert [
        (row.order, row.imported, row.no_program, row.new)
        for row in app._import_rows[1]
    ] == [
        ("demo9", False, True, False),
        ("demo2", True, True, True),
        ("demo1", True, False, True),
    ]
    # Not imported, so not counted.
    assert app.in_catalog == ["demo1", "demo2"]
    assert "2" in (app.summary or "")


@pytest.mark.parametrize("way", ["file", "files", "address"])
def test_an_import_without_losses_looks_as_before(
    app: _App, server: _Server, tmp_path: Path, losses: list[LeftOut], way: str
) -> None:
    _import(app, way, _old(tmp_path / "p"), server)
    assert app._knxprod_msg is None
    assert app.listed == [("demo1", True), ("demo2", True)]
    assert app._import_rows is not None
    assert not any(row.no_program for row in app._import_rows[1])


@pytest.mark.parametrize("way", ["file", "files", "address"])
def test_losses_are_told_when_there_is_no_product(
    app: _App,
    server: _Server,
    tmp_path: Path,
    losses: list[LeftOut],
    monkeypatch: pytest.MonkeyPatch,
    way: str,
) -> None:
    losses.append(_FILE)
    monkeypatch.setitem(product_xml.__kwdefaults__, "items", 0)
    _import(app, way, _old(tmp_path / "p"), server)
    assert app._import_rows is None
    assert _FILE.reason in (app._knxprod_msg or "")


def test_the_same_part_of_several_files(
    app: _App, tmp_path: Path, losses: list[LeftOut]
) -> None:
    losses.append(_PROGRAM)
    folder = tmp_path / "p"
    _old(folder, "a__vd5")
    _old(folder, "b__vd5")
    _write(folder, c__knxprod=b"broken")
    app._start_folder_import(str(folder))
    app.finish()
    skipped, left_out = (app._knxprod_msg or "").split("\n\n")
    assert "c.knxprod: " in skipped
    # Named for each file, but the product is listed once.
    assert [line.split(":")[0] for line in left_out.splitlines()[1:]] == [
        "a.vd5",
        "b.vd5",
    ]
    assert app._import_rows is not None
    orders = [row.order for row in app._import_rows[1]]
    assert orders == ["demo9", "demo2", "demo1"]


def test_a_long_list_is_cut_short_with_a_number() -> None:
    parts = [("", LeftOut("file", f"{n}.txt", "Broken")) for n in range(23)]
    lines = left_out_text(parts).splitlines()
    assert lines[0] == S.LEFT_OUT_HEADING.format(count=23)
    assert lines[-1] == S.LEFT_OUT_MORE.format(count=3)
    assert len(lines) == 1 + 20 + 1
    # Exactly as many as fit are all named.
    lines = left_out_text(parts[:20]).splitlines()
    assert len(lines) == 21
    assert "19.txt" in lines[-1]


def test_a_part_stays_on_one_line() -> None:
    text = left_out_text([("", LeftOut("program", "Dim\r\nmer", "Bad\nrow"))])
    assert text.splitlines()[1:] == [
        S.LEFT_OUT_PROGRAM.format(name="Dim mer", reason="Bad row")
    ]


def test_the_table_marks_the_products_without_a_program(
    app: _App, tmp_path: Path, losses: list[LeftOut], monkeypatch: pytest.MonkeyPatch
) -> None:
    losses += _LOSSES
    drawn: dict[str, Any] = {}
    draw: Callable[..., None] = imgui.text_colored

    def spy(color: Any, text: str) -> None:
        drawn[text] = color
        draw(color, text)

    monkeypatch.setattr(imgui, "text_colored", spy)
    app._load_product(_old(tmp_path / "p"))
    app.finish()
    missing = S.KNXPROD_STATUS_NO_PROGRAM
    assert set(drawn) == {
        f"{S.KNXPROD_STATUS_NOT_IMPORTED}  ·  {missing}",
        f"{S.KNXPROD_STATUS_NEW}  ·  {missing}",
        S.KNXPROD_STATUS_NEW,
    }
    for text, color in drawn.items():
        assert (color == status_color("warning")) is (missing in text)
