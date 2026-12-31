"""A .knxproj picked in the "Load KNX Product" dialog must be imported as a project, not catalog.

The file filter is only advisory on macOS, so a full project archive (.knxproj) can be selected
in the catalog-import dialog. Feeding it to the catalog importer only extracts the embedded product
XMLs and builds no devices, which looks like "the project loaded but has no devices".
``KnxGuiApp._load_product`` therefore routes a .knxproj to the project importer (as "Open Project"
already does). These tests drive that routing decision against a stub so no imgui app is built,
and the product import worker with its Cancel.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui.classic import KnxGuiApp, _import_summary
from editor_gui.strings import S
from editor_gui.tests.product_import_support import _App, _write
from editor_gui.tests.product_import_support import app as app
from editor_gui.tests.product_import_support import surroundings as surroundings
from xknxeditor.app.plugins.catalog.product_files import ProductFile
from xknxeditor.app.plugins.catalog.service import ImportedProducts
from xknxeditor.app.plugins.catalog.tests import _catalog_window as variants
from xknxeditor.app.tests._product_files import knxprod, vd_file
from xknxeditor.prod.errors import ImportCancelled


def _stub() -> SimpleNamespace:
    calls: dict[str, list[Any]] = {"prompt_import": [], "products": []}

    def start(job: Any, sources: Callable[[], Any]) -> None:
        # Record that the catalog import would have started, without running it.
        calls["products"].append((job, list(sources())))

    return SimpleNamespace(
        _calls=calls,
        _prompt_import_dest=lambda source: calls["prompt_import"].append(source),
        _start_product_import=start,
    )


def _load(stub: SimpleNamespace, path: str) -> None:
    KnxGuiApp._load_product(stub, path)  # type: ignore[arg-type]


def test_knxproj_routes_to_project_importer() -> None:
    stub = _stub()
    _load(stub, "/Users/hco/Documents/KNX/Wilhelmshohe.knxproj")
    assert stub._calls["prompt_import"] == [
        "/Users/hco/Documents/KNX/Wilhelmshohe.knxproj"
    ]
    assert stub._calls["products"] == []  # catalog import must not start for a .knxproj


def test_knxproj_routing_is_case_insensitive() -> None:
    stub = _stub()
    _load(stub, "/tmp/Project.KNXPROJ")
    assert stub._calls["prompt_import"] == ["/tmp/Project.KNXPROJ"]
    assert stub._calls["products"] == []


def test_knxprod_still_loads_as_catalog() -> None:
    stub = _stub()
    _load(stub, "/tmp/product.knxprod")
    assert (
        stub._calls["prompt_import"] == []
    )  # a real product goes to the catalog importer
    ((job, sources),) = stub._calls["products"]
    assert job.progress == S.PROGRESS_LOAD_KNXPROD
    assert sources == [("product.knxprod", Path("/tmp/product.knxprod"))]


def test_product_database_import_can_be_cancelled(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    labels: list[str] = []
    run_bg = app._run_bg

    def import_contents(
        file: ProductFile, *, cancel: threading.Event, **_: object
    ) -> ImportedProducts:
        assert file.name == "old.vd5"
        cancel.set()  # the user pressed Cancel during the conversion
        raise ImportCancelled

    monkeypatch.setattr(
        app._catalog_service, "import_knxprod_contents", import_contents
    )
    monkeypatch.setattr(
        app,
        "_run_bg",
        lambda text, fn, **options: (labels.append(text), run_bg(text, fn, **options)),
    )
    app._load_product(*_write(tmp_path / "p", old__vd5=vd_file(b"dump", "x")))
    app.finish()
    assert labels == [S.PROGRESS_CONVERT_VD]
    assert app._knxprod_msg == S.IMPORT_CANCELLED
    assert app.refreshed == 0


def test_devices_of_the_open_project_load_after_the_import(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps: list[str] = []

    def import_contents(file: ProductFile, **_: object) -> ImportedProducts:
        steps.append(f"import {file.name}")
        return ImportedProducts([], frozenset())

    def refresh(*, rebuild: bool) -> None:
        # Rebuilt in the worker: on the next frame it would block the window.
        steps.append(f"refresh rebuild={rebuild}")

    monkeypatch.setattr(
        app._catalog_service, "import_knxprod_contents", import_contents
    )
    app._project_service = cast(
        Any, SimpleNamespace(refresh_catalog_resolution=refresh)
    )
    app._load_product(*_write(tmp_path / "p", product__knxprod=b"x"))
    app.finish()
    assert steps == ["import product.knxprod", "refresh rebuild=True"]
    assert app._knxprod_msg == S.KNXPROD_IMPORT_NO_PRODUCTS.format(
        name="product.knxprod"
    )


def test_cancel_in_the_progress_modal() -> None:
    progress: list[tuple[float | None, str]] = []
    stub = SimpleNamespace(
        _progress_cancel=None,
        set_progress=lambda fraction, stage="": progress.append((fraction, stage)),
    )
    cancel = threading.Event()
    KnxGuiApp._offer_cancel(stub, cancel)  # type: ignore[arg-type]
    stub._progress_cancel()
    assert cancel.is_set()
    assert progress == [(None, S.PROGRESS_CANCELLING)]
    KnxGuiApp._cancel_no_longer_possible(stub)  # type: ignore[arg-type]
    assert stub._progress_cancel is None


def test_conversion_progress() -> None:
    progress: list[tuple[float | None, str]] = []
    stub = SimpleNamespace(
        set_progress=lambda fraction, stage="": progress.append((fraction, stage))
    )
    KnxGuiApp._conversion_progress(stub, 1, 4)  # type: ignore[arg-type]
    KnxGuiApp._conversion_progress(stub, 4, 4)  # type: ignore[arg-type]
    assert progress == [
        (0.25, S.PROGRESS_APPLICATION_PROGRAMS.format(done=1, total=4)),
        (None, S.PROGRESS_LOAD_KNXPROD),
    ]


def test_parsed_share() -> None:
    # The bar follows the application XML parsed; once it is, the catalog stores it.
    progress: list[tuple[float | None, str]] = []
    stub = SimpleNamespace(
        set_progress=lambda fraction, stage="": progress.append((fraction, stage))
    )
    KnxGuiApp._parsed_share(stub, 0.4)  # type: ignore[arg-type]
    KnxGuiApp._parsed_share(stub, 1.0)  # type: ignore[arg-type]
    assert progress == [(0.4, S.PROGRESS_LOAD_KNXPROD), (None, S.PROGRESS_LOAD_KNXPROD)]


def test_files_import_stops_at_cancel(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The first file imports, the user cancels during the second: the third is not read and the
    # first file's versions are listed.
    imported: list[str] = []
    import_contents = app._catalog_service.import_knxprod_contents

    def cancelled_in_the_second(
        file: ProductFile, *, cancel: threading.Event, **options: Any
    ) -> ImportedProducts:
        imported.append(file.name)
        if file.name == "b.knxprod":
            cancel.set()
        return import_contents(file, cancel=cancel, **options)

    monkeypatch.setattr(
        app._catalog_service, "import_knxprod_contents", cancelled_in_the_second
    )
    app._start_files_import(
        _write(
            tmp_path / "p",
            a__knxprod=knxprod(1),
            b__knxprod=knxprod(2),
            c__knxprod=knxprod(3),
        )
    )
    app.finish()
    assert imported == ["a.knxprod", "b.knxprod"]
    assert app.listed == [("demo1", True)]
    assert app.in_catalog == ["demo1"]
    assert app._knxprod_msg is None


@pytest.mark.parametrize(
    ("count", "new", "text"),
    [
        (1, 1, "Imported 1 new product version from a.knxprod:"),
        (12, 12, "Imported 12 new product versions from a.knxprod:"),
        (1, 0, "1 product version from a.knxprod, already in the catalog:"),
        (12, 0, "12 product versions from a.knxprod, all already in the catalog:"),
        (12, 1, "Imported 12 product versions from a.knxprod, 1 of them new:"),
        (12, 3, "Imported 12 product versions from a.knxprod, 3 of them new:"),
    ],
)
def test_import_summary(count: int, new: int, text: str) -> None:
    """The import tells how many of the listed product versions are new."""
    assert _import_summary(count, new, "a.knxprod") == text


@pytest.mark.parametrize("white_first", [True, False])
def test_a_variant_of_a_known_product_counts_as_new(
    app: _App, tmp_path: Path, white_first: bool
) -> None:
    files = _write(
        tmp_path / "p",
        white__knxprod=variants.knxprod((variants.WHITE, variants.OLD)),
        black__knxprod=variants.knxprod((variants.BLACK, variants.OLD)),
    )
    order = files if white_first else files[::-1]
    for new in (1, 0):
        for path in order:
            app._load_product(path)
            app.finish()
            assert app._import_rows is not None
            assert app._import_rows[0] == _import_summary(1, new, Path(path).name)
