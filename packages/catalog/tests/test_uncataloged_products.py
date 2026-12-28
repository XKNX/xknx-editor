"""Products of a project without ``Catalog.xml``: listed with the application programs the project
brought, until a product file with a catalog tells more, and deleted without what is in use."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from pathlib import Path

import pytest

from xknxeditor.catalog import CatalogService, ProductSummary
from xknxeditor.catalog.core import upload

_FIXTURE = (
    Path(__file__).parents[3]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
_HW = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A"
_PROGRAM, _PROGRAM_2 = (f"{_HW}_HP-7072-{v}-5CC3-O000A" for v in (21, 22))
_PRODUCT, _PRODUCT_2 = (f"{_HW}_P-5192.{n}" for n in (2000, 2001))
_APP = "M-0008_A-7072-21-5CC3-O000A"
_APP_2 = "M-0008_A-7072-22-5CC3-O000A"
_WHITE, _BLACK = "Button interface, 2-gang Komfort", "Black in the project"
_TABLES = ("uncataloged_products", "hardware_programs", "applications", "hardware")

Version = tuple[str, str]
ALL = {(p, h) for p in (_PRODUCT, _PRODUCT_2) for h in (_PROGRAM, _PROGRAM_2)}


def _product_data(
    *items: Version,
    applications: tuple[str, ...] = (_APP, _APP_2),
    needs_none: bool = False,
) -> bytes:
    """A hardware with two products and two programs, each with its own application program, of
    which only ``applications`` are in the file. With a ``Catalog.xml`` of ``items``; without
    items, a project's product data. With ``needs_none`` the second program names no application
    program, like that of a power supply."""
    ref = "" if needs_none else f'<ApplicationProgramRef RefId="{_APP_2}" />'
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(_FIXTURE) as src,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("/Hardware.xml"):
                data = data.replace(
                    b"</Products>",
                    f'<Product Id="{_PRODUCT_2}" Text="{_BLACK}" OrderNumber="5192 01"'
                    ' IsRailMounted="false" DefaultLanguage="en-US" /></Products>'.encode(),
                ).replace(
                    b"</Hardware2Programs>",
                    f'<Hardware2Program Id="{_PROGRAM_2}" MediumTypes="MT-0">'
                    f"{ref}</Hardware2Program></Hardware2Programs>".encode(),
                )
            elif name.endswith("/Catalog.xml"):
                if not items:
                    continue
                start = data.index(b"<CatalogItem ")
                end = data.index(b"/>", start) + 2
                listed = "".join(
                    f'<CatalogItem Id="{h}_CI-{p[-4:]}-1" Name="Catalog {p[-4:]}"'
                    f' Number="1" ProductRefId="{p}" Hardware2ProgramRefId="{h}"'
                    ' DefaultLanguage="en-US" />'
                    for p, h in items
                ).encode()
                data = data[:start] + listed + data[end:]
                data = (
                    data[: data.index(b"<Languages>")]
                    + data[data.index(b"</Languages>") + len(b"</Languages>") :]
                )
            elif name.endswith(f"/{_APP}.xml"):
                if _APP_2 in applications:
                    out.writestr(
                        name.replace(_APP, _APP_2),
                        data.replace(_APP.encode(), _APP_2.encode()).replace(
                            b'ApplicationVersion="33"', b'ApplicationVersion="34"', 1
                        ),
                    )
                if _APP not in applications:
                    continue
            out.writestr(name, data)
        if not items:
            out.writestr("P-0001/0.xml", b"project")
    return buffer.getvalue()


@pytest.fixture
def svc(tmp_path: Path) -> CatalogService:
    return CatalogService(tmp_path / "cat.xknxcatalog")


def _import_project(svc: CatalogService, *applications: str) -> Path:
    return svc.import_knxprod(
        _product_data(applications=applications or (_APP, _APP_2)),
        require_catalog=False,
    )


def _listed(svc: CatalogService) -> dict[Version, ProductSummary]:
    products = svc.list_products()
    found = {(p.product_ref_id, p.hardware2program_ref_id): p for p in products}
    assert len(found) == len(products)  # none twice
    return found


def _rows(tmp_path: Path) -> dict[str, int]:
    with sqlite3.connect(tmp_path / "cat.xknxcatalog") as db:
        return {
            t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _TABLES
        }


def test_the_products_of_a_project_are_listed(svc: CatalogService) -> None:
    _import_project(svc)
    listed = _listed(svc)
    # The file does not tell which product goes with which program: each with each.
    assert listed.keys() == ALL
    assert {
        version: (p.name, p.order_number, p.application_id, p.application_version)
        for version, p in listed.items()
    } == {
        (_PRODUCT, _PROGRAM): (_WHITE, "5192 00", _APP, 33),
        (_PRODUCT, _PROGRAM_2): (_WHITE, "5192 00", _APP_2, 34),
        (_PRODUCT_2, _PROGRAM): (_BLACK, "5192 01", _APP, 33),
        (_PRODUCT_2, _PROGRAM_2): (_BLACK, "5192 01", _APP_2, 34),
    }
    assert {p.manufacturer_name for p in listed.values()} == {"GIRA Giersiepen"}


def test_a_program_the_project_did_not_bring_is_not_listed(
    svc: CatalogService, tmp_path: Path
) -> None:
    _import_project(svc, _APP)
    # The project names both programs of the hardware.
    assert _rows(tmp_path)["hardware_programs"] == 2
    assert _listed(svc).keys() == {(_PRODUCT, _PROGRAM), (_PRODUCT_2, _PROGRAM)}
    assert svc.get_program_application_id(_PROGRAM_2) is None
    # Another project brings the other one.
    _import_project(svc, _APP_2)
    assert _listed(svc).keys() == ALL
    assert svc.get_application(_APP_2) is not None
    # A project that brings less takes nothing away.
    _import_project(svc, _APP)
    assert _listed(svc).keys() == ALL


def _needing_none(*applications: str) -> bytes:
    return _product_data(applications=applications, needs_none=True)


def test_a_product_that_needs_no_application_program_is_listed(
    svc: CatalogService,
) -> None:
    """A power supply is listed, but not a product whose application program is missing: the
    first program names one the project did not bring."""
    data = _needing_none()
    svc.import_knxprod(data, require_catalog=False)
    listed = _listed(svc)
    assert {
        version: (p.name, p.order_number, p.application_id, p.application_version)
        for version, p in listed.items()
    } == {
        (_PRODUCT, _PROGRAM_2): (_WHITE, "5192 00", None, None),
        (_PRODUCT_2, _PROGRAM_2): (_BLACK, "5192 01", None, None),
    }
    # Deleted, and back with the project; one a device uses keeps its program.
    for product in (_PRODUCT, _PRODUCT_2):
        deletion = svc.delete_product(product, needed={_PROGRAM_2})
        assert deletion is not None and deletion.removed_programs == []
    assert svc.list_products() == []
    svc.import_knxprod(data, require_catalog=False)
    assert _listed(svc).keys() == listed.keys()


def test_products_that_need_none_are_listed_with_the_others(
    svc: CatalogService,
) -> None:
    svc.import_knxprod(_needing_none(_APP), require_catalog=False)
    assert {v: p.application_id for v, p in _listed(svc).items()} == {
        (product, program): app
        for product in (_PRODUCT, _PRODUCT_2)
        for program, app in ((_PROGRAM, _APP), (_PROGRAM_2, None))
    }


def test_a_product_that_needs_none_imported_by_an_older_version_is_listed(
    svc: CatalogService, tmp_path: Path
) -> None:
    svc.import_knxprod(_needing_none(), require_catalog=False)
    with sqlite3.connect(tmp_path / "cat.xknxcatalog") as db:
        db.execute("DELETE FROM uncataloged_products")
    svc.tidy_store()
    assert _listed(svc).keys() == {(_PRODUCT, _PROGRAM_2), (_PRODUCT_2, _PROGRAM_2)}


def test_a_program_known_from_a_product_file_is_not_the_projects(
    svc: CatalogService,
) -> None:
    """The catalog has the application program, but its own file lists only one product of it."""
    svc.import_knxprod(_product_data((_PRODUCT, _PROGRAM)))
    _import_project(svc, _APP_2)
    assert (_PRODUCT_2, _PROGRAM) not in _listed(svc)


def test_a_program_a_product_file_leaves_out_of_its_catalog_is_not_listed(
    svc: CatalogService,
) -> None:
    svc.import_knxprod(_product_data((_PRODUCT, _PROGRAM)))
    assert svc.get_program_application_id(_PROGRAM_2) == _APP_2
    assert _listed(svc).keys() == {(_PRODUCT, _PROGRAM)}


@pytest.mark.parametrize("project_first", [True, False])
def test_the_product_file_tells_the_versions_and_texts(
    svc: CatalogService, project_first: bool
) -> None:
    items = ((_PRODUCT, _PROGRAM), (_PRODUCT_2, _PROGRAM_2))
    if project_first:
        _import_project(svc)
    svc.import_knxprod(_product_data(*items))
    if not project_first:
        _import_project(svc)
    assert {v: p.name for v, p in _listed(svc).items()} == {
        (_PRODUCT, _PROGRAM): "Catalog 2000",
        (_PRODUCT_2, _PROGRAM_2): "Catalog 2001",
    }


def test_a_product_file_with_one_product_keeps_the_others_of_the_project(
    svc: CatalogService,
) -> None:
    _import_project(svc, _APP)
    svc.import_knxprod(_product_data((_PRODUCT, _PROGRAM)))
    assert {v: p.name for v, p in _listed(svc).items()} == {
        (_PRODUCT, _PROGRAM): "Catalog 2000",
        (_PRODUCT_2, _PROGRAM): _BLACK,
    }


def test_an_item_an_older_editor_imported_is_listed_once(
    svc: CatalogService, tmp_path: Path
) -> None:
    svc.import_knxprod(_product_data((_PRODUCT, _PROGRAM)))
    with sqlite3.connect(tmp_path / "cat.xknxcatalog") as db:
        db.execute(
            "INSERT INTO uncataloged_products VALUES (?, ?, 'Old')",
            (_PRODUCT, _PROGRAM),
        )
    assert [p.name for p in svc.list_products()] == ["Catalog 2000"]


def test_products_imported_by_an_older_version_are_listed_at_the_next_start(
    svc: CatalogService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = _import_project(svc, _APP)
    with sqlite3.connect(tmp_path / "cat.xknxcatalog") as db:
        db.execute("DELETE FROM uncataloged_products")
    assert svc.list_products() == []

    # A file that cannot be read now is tried again.
    read = upload.uncataloged_versions

    def refused(_path: str) -> dict[Version, str | None]:
        raise PermissionError

    monkeypatch.setattr(upload, "uncataloged_versions", refused)
    svc.tidy_store()
    assert svc.list_products() == []
    monkeypatch.setattr(upload, "uncataloged_versions", read)
    svc.tidy_store()
    assert _listed(svc).keys() == {(_PRODUCT, _PROGRAM), (_PRODUCT_2, _PROGRAM)}

    # Only once: a product deleted from the list does not come back.
    assert svc.delete_product(_PRODUCT_2) is not None
    svc.tidy_store()
    assert _listed(svc).keys() == {(_PRODUCT, _PROGRAM)}
    assert stored.exists()


def test_a_missing_file_does_not_keep_the_others_from_the_list(
    svc: CatalogService, tmp_path: Path
) -> None:
    _import_project(svc, _APP).unlink()
    _import_project(svc, _APP_2)
    with sqlite3.connect(tmp_path / "cat.xknxcatalog") as db:
        db.execute("DELETE FROM uncataloged_products")
        # Its program keeps the file that is gone.
        db.execute(
            "UPDATE hardware_programs SET knxprod_path = 'gone.knxprod' WHERE id = ?",
            (_PROGRAM,),
        )
    svc.tidy_store()
    assert _listed(svc).keys() == {(_PRODUCT, _PROGRAM_2), (_PRODUCT_2, _PROGRAM_2)}


def test_deleting_the_last_product_removes_its_data(
    svc: CatalogService, tmp_path: Path
) -> None:
    stored = _import_project(svc, _APP)
    plan = svc.plan_product_deletion(_PRODUCT, _PROGRAM)
    deletion = svc.delete_product(_PRODUCT, _PROGRAM)
    assert deletion is not None and deletion == plan
    # The other product still needs the program.
    assert deletion.removed_programs == [] and stored.exists()
    assert _listed(svc).keys() == {(_PRODUCT_2, _PROGRAM)}

    deletion = svc.delete_product(_PRODUCT_2)
    assert deletion is not None
    assert deletion.removed_programs == [_PROGRAM]
    assert deletion.removed_applications == [_APP]
    assert svc.list_products() == []
    assert svc.delete_product(_PRODUCT_2) is None
    # The hardware stays with the program the project only named.
    assert _rows(tmp_path) == {
        "uncataloged_products": 0,
        "hardware_programs": 1,
        "applications": 0,
        "hardware": 1,
    }


def test_one_version_is_deleted_and_comes_back_with_its_project(
    svc: CatalogService,
) -> None:
    _import_project(svc)
    deletion = svc.delete_product(_PRODUCT, _PROGRAM)
    assert deletion is not None and deletion.removed_programs == []
    assert _listed(svc).keys() == ALL - {(_PRODUCT, _PROGRAM)}
    # Every program is still there, so the file is not loaded again.
    _import_project(svc)
    assert _listed(svc).keys() == ALL


@pytest.mark.parametrize("needed", [_PROGRAM, _APP])
def test_what_is_needed_stays_when_its_product_is_deleted(
    svc: CatalogService, needed: str
) -> None:
    stored = _import_project(svc)
    for product in (_PRODUCT, _PRODUCT_2):
        plan = svc.plan_product_deletion(product, needed={needed})
        deletion = svc.delete_product(product, needed={needed})
        assert deletion is not None and deletion == plan
    assert deletion.removed_programs == [_PROGRAM_2]
    assert svc.list_products() == []
    assert svc.get_program_source(_PROGRAM) == (str(stored), "M-0008")
    assert svc.get_application(_APP) is not None
    # The project again lists them again.
    _import_project(svc)
    assert _listed(svc).keys() == ALL


def test_the_program_of_a_catalog_item_is_deleted_as_before(
    svc: CatalogService,
) -> None:
    svc.import_knxprod(_product_data((_PRODUCT, _PROGRAM)))
    deletion = svc.delete_product(_PRODUCT, needed={_PROGRAM})
    assert deletion is not None and deletion.removed_programs == [_PROGRAM]


def test_a_deleted_item_leaves_the_program_to_the_projects_other_product(
    svc: CatalogService,
) -> None:
    _import_project(svc, _APP)
    svc.import_knxprod(_product_data((_PRODUCT, _PROGRAM)))
    deletion = svc.delete_product(_PRODUCT)
    assert deletion is not None and deletion.removed_programs == []
    assert _listed(svc).keys() == {(_PRODUCT_2, _PROGRAM)}
    assert svc.get_hardware(_HW) is not None


@pytest.mark.parametrize("known", [False, True], ids=["new", "known_without_it"])
def test_a_program_that_cannot_be_read_is_not_listed(
    svc: CatalogService, tmp_path: Path, known: bool
) -> None:
    if known:
        # The catalog has the program, but not its application.
        _import_project(svc, _APP)
    content = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(_product_data())) as src,
        zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in src.namelist():
            broken = name.endswith(f"/{_APP_2}.xml")
            out.writestr(
                name, b"<KNX><NoSuchElement /></KNX>" if broken else src.read(name)
            )
    missing: list[str] = []
    svc.import_knxprod(
        content.getvalue(), require_catalog=False, unreadable=missing.append
    )
    assert missing == [_PROGRAM_2]
    assert _listed(svc).keys() == {(_PRODUCT, _PROGRAM), (_PRODUCT_2, _PROGRAM)}
    assert _rows(tmp_path)["uncataloged_products"] == 2
    # A project that has it readable adds it.
    _import_project(svc)
    assert _listed(svc).keys() == ALL


def _found(
    svc: CatalogService,
    version: int | None = None,
    mask: str | None = None,
    *,
    manufacturer: str = "M-0008",
    number: int = 0x7072,
) -> list[ProductSummary]:
    return svc.find_products_for_application(
        manufacturer_id=manufacturer,
        application_number=number,
        application_version=version,
        mask_version=mask,
    )


def _keys(products: list[ProductSummary]) -> list[Version]:
    return [(p.product_ref_id, p.hardware2program_ref_id) for p in products]


def test_the_products_of_a_project_are_found_by_their_application(
    svc: CatalogService,
) -> None:
    _import_project(svc)
    found = _found(svc)
    # The same as the list shows.
    assert {key: p for key, p in zip(_keys(found), found, strict=True)} == _listed(svc)
    assert len(found) == len(ALL)
    assert not any(p.has_catalog_item for p in found)
    first = {(_PRODUCT, _PROGRAM), (_PRODUCT_2, _PROGRAM)}
    assert set(_keys(_found(svc, 33))) == first
    assert set(_keys(_found(svc, 34))) == ALL - first
    mask = svc.product_facts(_PROGRAM)
    assert mask is not None and mask.mask_version is not None
    assert set(_keys(_found(svc, 33, mask.mask_version))) == first
    assert _found(svc, 33, "MV-0012") == []
    assert _found(svc, 35) == []
    assert _found(svc, number=0x7073) == []
    assert _found(svc, manufacturer="M-0083") == []


@pytest.mark.parametrize("project_first", [True, False])
def test_a_product_with_a_catalog_item_is_found_once_and_first(
    svc: CatalogService, tmp_path: Path, project_first: bool
) -> None:
    if project_first:
        _import_project(svc, _APP)
    svc.import_knxprod(_product_data((_PRODUCT_2, _PROGRAM)))
    if not project_first:
        _import_project(svc, _APP)
    with sqlite3.connect(tmp_path / "cat.xknxcatalog") as db:
        # As after an import by an older editor, which does not know this table.
        db.executemany(
            "INSERT OR IGNORE INTO uncataloged_products VALUES (?, ?, 'Old')",
            [(_PRODUCT, _PROGRAM), (_PRODUCT_2, _PROGRAM)],
        )
    found = _found(svc, 33)
    assert _keys(found) == [(_PRODUCT_2, _PROGRAM), (_PRODUCT, _PROGRAM)]
    assert [p.has_catalog_item for p in found] == [True, False]
    assert found[0].name == "Catalog 2001"


def test_a_product_without_its_application_program_is_not_found(
    svc: CatalogService,
) -> None:
    _import_project(svc, _APP)
    # The project names the second program, but did not bring its application program.
    assert set(_keys(_found(svc))) == {(_PRODUCT, _PROGRAM), (_PRODUCT_2, _PROGRAM)}


def test_a_product_whose_file_is_gone_is_not_found_until_it_is_back(
    svc: CatalogService,
) -> None:
    stored = _import_project(svc, _APP)
    assert _found(svc)
    stored.unlink()
    assert _found(svc) == []
    _import_project(svc, _APP)
    assert _found(svc)


def test_the_search_opens_no_product_file(
    svc: CatalogService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _import_project(svc)

    def refused(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a product file was opened")

    monkeypatch.setattr(zipfile, "ZipFile", refused)
    assert len(_found(svc)) == len(ALL)
