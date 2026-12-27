"""What the catalog knows about a hardware program is read once: the views ask for it again after
every edit of the project, for every product in it."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import event

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _fixture,
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

_FACTS: dict[str, Callable[[CatalogService, str], object]] = {
    "without an application": lambda c, p: c.is_program_without_application(p),
    "plug-in needed": lambda c, p: c.requires_download_plugin(p),
    "IP device": lambda c, p: c.hardware_is_ip_enabled(p),
    "coupler capabilities": lambda c, p: c.coupler_capabilities(p),
    "media": lambda c, p: c.program_media(p),
    "roles": lambda c, p: c.program_roles([p]),
    "power": lambda c, p: c.program_power([p]),
}


@contextmanager
def _queries(catalog: CatalogService) -> Generator[list[str]]:
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    engine = cast(Any, catalog)._service._engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


@pytest.mark.parametrize("fact", _FACTS.values(), ids=_FACTS)
def test_a_fact_is_read_once_until_the_catalog_changes(
    tmp_path: Path, fact: Callable[[CatalogService, str], object]
) -> None:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    (product,) = catalog.get_products()
    program = product.hardware2program_ref_id
    known = fact(catalog, program)
    with _queries(catalog) as statements:
        assert fact(catalog, program) == known
    assert statements == []

    # What a caller does with the answer does not change the next one.
    answer = fact(catalog, program)
    if isinstance(answer, set | dict):
        cast("set[object] | dict[object, object]", answer).clear()
        assert fact(catalog, program) == known

    assert catalog.delete_product(product.product_ref_id) is not None
    with _queries(catalog) as statements:
        fact(catalog, program)
    assert statements
    catalog.import_knxprod(_fixture())
    assert fact(catalog, program) == known


def test_a_program_another_editor_adds_is_known(tmp_path: Path) -> None:
    """Several editors can run on one catalog: this one hears nothing of the import."""
    source = CatalogService(tmp_path / "source.xknxcatalog")
    source.import_knxprod(_fixture())
    program = source.get_products()[0].hardware2program_ref_id
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    for fact in _FACTS.values():
        fact(catalog, program)
    CatalogService(tmp_path / "c.xknxcatalog").import_knxprod(_fixture())
    for name, fact in _FACTS.items():
        assert fact(catalog, program) == fact(source, program), name


def _without_applications(archive: Path) -> bytes:
    """``archive`` as a project brings it that was exported without its application programs."""
    out = io.BytesIO()
    with zipfile.ZipFile(archive) as full, zipfile.ZipFile(out, "w") as lean:
        for name in full.namelist():
            if not name.endswith("Catalog.xml") and "_A-" not in name:
                lean.writestr(name, full.read(name))
    return out.getvalue()


def test_an_application_another_editor_adds_is_known(tmp_path: Path) -> None:
    """The device has something to load then: taken for one without an application, one that was
    never programmed would count as done."""
    (tmp_path / "source").mkdir()
    source, project, _product = _project_with_device(tmp_path / "source")
    program = source.get_products()[0].hardware2program_ref_id
    project.close()
    shared = tmp_path / "c.xknxcatalog"
    catalog = CatalogService(shared)
    catalog._import_knxprod_bytes(  # pyright: ignore[reportPrivateUsage]
        _without_applications(_fixture()), require_catalog=False
    )
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    file = tmp_path / "source" / "p.xknx"
    project.open(file)
    for fact in _FACTS.values():
        fact(catalog, program)
    assert catalog.is_program_without_application(program)
    assert project.pending_downloads() == {}

    CatalogService(shared).import_knxprod(_fixture())
    project.close()
    project.open(file)
    for name, fact in _FACTS.items():
        assert fact(catalog, program) == fact(source, program), name
    assert list(project.pending_downloads()) == [project.devices[0].node_id]
    project.close()


def test_an_error_after_the_import_forgets_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    service = cast(Any, catalog)._service
    stored = service.import_knxprod_contents
    generation = catalog.generation

    def fails(*args: Any, **kwargs: Any) -> None:
        stored(*args, **kwargs)
        raise OSError("locked")

    monkeypatch.setattr(service, "import_knxprod_contents", fails)
    for imported in (catalog.import_knxprod, catalog.import_knxprod_contents):
        with pytest.raises(OSError, match="locked"):
            imported(_fixture())
        assert catalog.generation > generation
        generation = catalog.generation


def test_a_program_the_catalog_lacks_is_known_once_imported(tmp_path: Path) -> None:
    source = CatalogService(tmp_path / "source.xknxcatalog")
    source.import_knxprod(_fixture())
    program = source.get_products()[0].hardware2program_ref_id
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    assert catalog.program_media(program) is None
    assert catalog.program_roles([program]) == catalog.program_power([program]) == {}
    catalog.import_knxprod(_fixture())
    assert catalog.program_media(program) == source.program_media(program) is not None
    assert list(catalog.program_roles([program])) == [program]
    assert list(catalog.program_power([program])) == [program]


def test_an_answer_overtaken_by_an_import_is_not_kept(tmp_path: Path) -> None:
    """A download is imported without the lock, while the views read."""
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    read = catalog._service.program_media  # pyright: ignore[reportPrivateUsage]

    def overtaken(program: str) -> object:
        answer = read(program)
        catalog.import_knxprod(_fixture())
        return answer

    program = "M-0008_H-1_HP-1"
    cast(Any, catalog)._service.program_media = overtaken
    assert catalog.program_media(program) is None
    asked: list[str] = []
    cast(Any, catalog)._service.program_media = asked.append
    catalog.program_media(program)
    assert asked == [program]


def test_an_edit_asks_the_catalog_nothing_new(tmp_path: Path) -> None:
    catalog, project, _product = _project_with_device(tmp_path)
    (device,) = project.devices

    def shown() -> None:
        """What the trees and the lists of the group addresses read after an edit."""
        project.pending_downloads()
        _ = project.group_addresses

    shown()
    with _queries(catalog) as statements:
        project.set_device_name(device.node_id, device.name, "Renamed")
        shown()
    assert statements == []
    project.close()
