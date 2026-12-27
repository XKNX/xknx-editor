"""A project whose product data has an application program that cannot be read: only its own devices
have no parameters and group objects, a note names them, and they are complete once the product is
in the catalog. The programs are written for this test."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from editor_gui.strings import S
from xknxeditor.app.import_note_texts import note_text, notes_title
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.import_unreadable_product_support import (
    _app,
    _service,
    broken,
    exported_project,
    product_file,
)
from xknxeditor.prod import parse_cache
from xknxeditor.prod.errors import ImportCancelled
from xknxeditor.proj.core.import_notes import UNREADABLE_PRODUCTS, ImportLoss

_BROKEN = 2
_NOTE = ImportLoss(UNREADABLE_PRODUCTS, 2, "Dimmer ORDER-2 (1.1.2 Hall, 1.1.3 Kitchen)")


@pytest.fixture(name="source")
def _source(tmp_path: Path) -> Path:
    return exported_project(tmp_path)


def _content(service: ProjectService) -> dict[str, tuple[str, int]]:
    """The value and the number of links of each device that can be edited."""
    content: dict[str, tuple[str, int]] = {}
    for device in service.devices:
        assert device.app is not None and device.dynamic_ui is not None
        (co,) = device.com_objects
        assert co.db_id is not None
        content[device.name] = (
            device.dynamic_ui.get_value(f"{device.app.id}_P-1_R-1"),
            len(service.get_links_for_com_object(co.db_id)),
        )
    return content


_ALL = {"Door": ("41", 1), "Hall": ("42", 1), "Kitchen": ("43", 1), "Garden": ("44", 1)}
_REST = {name: _ALL[name] for name in ("Door", "Garden")}


@pytest.fixture(name="other", params=[False, True], ids=["one process", "helper"])
def _other(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Any:
    """The editor on a computer whose catalog is empty."""
    monkeypatch.setattr(
        parse_cache,
        "worker_processes",
        lambda sizes: int(request.param and bool(sizes)),
    )
    # In a folder of its own, as the parse cache is next to the catalog.
    folder = tmp_path / "other"
    folder.mkdir()
    service = _service(folder / "c.xknxcatalog")
    yield service
    service.close()


def test_only_its_own_devices_are_without_parameters(
    source: Path, tmp_path: Path, other: ProjectService
) -> None:
    other.import_knxproj(
        broken(source, tmp_path / "p.knxproj", _BROKEN), tmp_path / "p.xknx"
    )
    assert _content(other) == _REST
    assert [d.name for d in other.unloaded_devices] == ["Hall", "Kitchen"]
    # What the window after the import shows, also when the project is opened later.
    assert other.get_import_notes() == [_NOTE]
    other.open(tmp_path / "p.xknx")
    assert _content(other) == _REST
    assert other.get_import_notes() == [_NOTE]


def test_all_programs_are_broken(
    source: Path, tmp_path: Path, other: ProjectService
) -> None:
    other.import_knxproj(
        broken(source, tmp_path / "p.knxproj", 1, 2, 3), tmp_path / "p.xknx"
    )
    assert _content(other) == {}
    (note,) = other.get_import_notes()
    assert (note.code, note.count) == (UNREADABLE_PRODUCTS, 4)
    assert note.detail == (
        "Dimmer ORDER-2 (1.1.2 Hall, 1.1.3 Kitchen); "
        "Push Button ORDER-1 (1.1.1 Door); Sensor ORDER-3 (1.1.4 Garden)"
    )


def test_nothing_to_note(source: Path, tmp_path: Path, other: ProjectService) -> None:
    other.import_knxproj(source, tmp_path / "p.xknx")
    assert _content(other) == _ALL
    assert other.get_import_notes() == []


def test_a_product_the_catalog_has_is_not_noted(
    source: Path, tmp_path: Path, other: ProjectService
) -> None:
    other._catalog.import_knxprod(  # pyright: ignore[reportPrivateUsage]
        product_file(tmp_path / "dimmer.knxprod", _BROKEN)
    )
    other.import_knxproj(
        broken(source, tmp_path / "p.knxproj", _BROKEN), tmp_path / "p.xknx"
    )
    assert _content(other) == _ALL
    assert other.get_import_notes() == []


@pytest.mark.parametrize("project", ["open", "opened again"])
def test_the_devices_are_complete_once_the_product_is_loaded(
    source: Path, tmp_path: Path, other: ProjectService, project: str
) -> None:
    other.import_knxproj(
        broken(source, tmp_path / "p.knxproj", _BROKEN), tmp_path / "p.xknx"
    )
    if project != "open":
        other.close()
    other._catalog.import_knxprod_contents(  # pyright: ignore[reportPrivateUsage]
        product_file(tmp_path / "dimmer.knxprod", _BROKEN)
    )
    if project == "open":
        other.refresh_catalog_resolution(rebuild=True)  # as every import of a product
    else:
        other.open(tmp_path / "p.xknx")
    assert _content(other) == _ALL
    assert other.unloaded_devices == []


def test_the_devices_are_complete_once_the_file_can_be_read(
    source: Path, tmp_path: Path, other: ProjectService
) -> None:
    dest = tmp_path / "p.xknx"
    other.import_knxproj(broken(source, tmp_path / "p.knxproj", _BROKEN), dest)
    other.import_knxproj(source, dest)
    assert _content(other) == _ALL
    assert other.get_import_notes() == []


def test_a_project_opens_completely_once_the_editor_reads_the_program(
    source: Path, tmp_path: Path, other: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project has the product data it was imported with: a later version of the editor that
    can read it needs nothing else."""
    parse = parse_cache.to_ir

    def not_yet(xml: bytes, version: str) -> Any:
        if _app(_BROKEN).encode() in xml:
            raise ValueError("not supported")
        return parse(xml, version)

    dest = tmp_path / "p.xknx"
    with monkeypatch.context() as older:
        older.setattr(parse_cache, "worker_processes", lambda _sizes: 0)
        older.setattr(parse_cache, "to_ir", not_yet)
        other.import_knxproj(source, dest)
        assert _content(other) == _REST
        other.close()
    other.open(dest)
    assert _content(other) == _ALL


@pytest.mark.parametrize("error", [MemoryError(), OSError("disk full")])
def test_what_is_no_fault_of_the_program_is_not_noted(
    source: Path,
    tmp_path: Path,
    other: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    parse = parse_cache.to_ir

    def fail(xml: bytes, version: str) -> Any:
        if _app(_BROKEN).encode() in xml:
            raise error
        return parse(xml, version)

    monkeypatch.setattr(parse_cache, "worker_processes", lambda _sizes: 0)
    monkeypatch.setattr(parse_cache, "to_ir", fail)
    other.import_knxproj(source, tmp_path / "p.xknx")
    assert len(other.unloaded_devices) == 4
    assert other.get_import_notes() == []


def test_cancel_while_the_programs_are_read(
    source: Path, tmp_path: Path, other: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancel = threading.Event()
    parse = parse_cache.to_ir

    def then_cancel(xml: bytes, version: str) -> Any:
        cancel.set()
        return parse(xml, version)

    monkeypatch.setattr(parse_cache, "worker_processes", lambda _sizes: 0)
    monkeypatch.setattr(parse_cache, "to_ir", then_cancel)
    with pytest.raises(ImportCancelled):
        other.import_knxproj(
            broken(source, tmp_path / "p.knxproj", _BROKEN),
            tmp_path / "p.xknx",
            cancel=cancel,
        )
    assert not (tmp_path / "p.xknx").exists()
    assert other._catalog.get_products() == []  # pyright: ignore[reportPrivateUsage]


def test_the_note_says_what_to_do() -> None:
    text = note_text(_NOTE)
    assert text.startswith("2 devices cannot be edited")
    assert _NOTE.detail in text
    assert "online catalog" in text and ".knxprod" in text
    one = note_text(ImportLoss(UNREADABLE_PRODUCTS, 1, "Dimmer (1.1.1)"))
    assert one.startswith("1 device cannot be edited")
    assert notes_title([_NOTE]) == S.IMPORT_NOTES_TITLE_MISSING
