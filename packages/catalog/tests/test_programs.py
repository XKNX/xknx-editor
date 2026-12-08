"""A hardware program resolves to its application independently of catalog items."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from xknxeditor.catalog import CatalogService
from xknxeditor.catalog.core.hardware import FactoryData
from xknxeditor.prod.archive import Archive
from xknxeditor.prod.registry import ApplicationFacts

_FIXTURE = (
    Path(__file__).parents[3]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)


def test_program_application_id_without_catalog_item(tmp_path: Path) -> None:
    db = tmp_path / "cat.xknxcatalog"
    svc = CatalogService(db)
    svc.import_knxprod(_FIXTURE.read_bytes())
    product = svc.list_products()[0]
    program = product.hardware2program_ref_id
    assert program is not None
    assert svc.get_program_application_id(program) == product.application_id

    with sqlite3.connect(db) as con:
        con.execute("DELETE FROM catalog_section_products")
    assert svc.list_products() == []
    assert svc.get_program_application_id(program) == product.application_id
    assert svc.get_program_application_id("M-0000_H-unknown_HP-0000-00-0000") is None


def test_coupler_capabilities(tmp_path: Path) -> None:
    from sqlalchemy.orm import Session as _Session

    from xknxeditor.catalog.models import HardwareProgramCouplerCapability

    service = CatalogService(tmp_path / "cat.xknxcatalog")
    service.import_knxprod(_FIXTURE.read_bytes())
    program = service.list_products()[0].hardware2program_ref_id
    assert program is not None
    assert service.coupler_capabilities(program) == set()
    with _Session(service._engine) as db:  # pyright: ignore[reportPrivateUsage]
        db.add(
            HardwareProgramCouplerCapability(
                hardware_program_id=program, capability="SecurityProxy"
            )
        )
        db.commit()
    assert service.coupler_capabilities(program) == {"SecurityProxy"}


def test_factory_image_from_the_hardware_program(tmp_path: Path) -> None:
    import base64
    import re
    import zipfile

    service = CatalogService(tmp_path / "cat.xknxcatalog")
    service.import_knxprod(_FIXTURE.read_bytes())
    program = service.list_products()[0].hardware2program_ref_id
    assert program is not None
    assert service.get_factory_image(program) is None
    assert service.get_factory_image("M-0000_H-unknown_HP-0000-00-0000") is None

    source = service.get_program_source(program)
    assert source is not None
    stored = Path(source[0])
    with zipfile.ZipFile(stored) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    hardware = entries["M-0008/Hardware.xml"].decode("utf-8")
    image = base64.b64encode(b"\x01\x02\x03").decode()
    stamp = base64.b64encode(b"\x04\x05").decode()

    def write(attributes: str) -> None:
        entries["M-0008/Hardware.xml"] = re.sub(
            rf'(<Hardware2Program\b[^>]*\bId="{re.escape(program)}")',
            rf"\1 {attributes}",
            hardware,
        ).encode("utf-8")
        with zipfile.ZipFile(stored, "w") as archive:
            for name, data in entries.items():
                archive.writestr(name, data)

    write(f'LoadedImage="{image}"')
    assert service.get_factory_image(program) == FactoryData(b"\x01\x02\x03")
    # The stamp of the factory state comes with the image.
    write(f'LoadedImage="{image}" CheckSums="{stamp}"')
    assert service.get_factory_image(program) == FactoryData(
        b"\x01\x02\x03", b"\x04\x05"
    )
    # A stamp without an image is of no use.
    write(f'CheckSums="{stamp}"')
    assert service.get_factory_image(program) is None
    write(f'LoadedImage="{image}"')

    stored.unlink()
    assert service.get_factory_image(program) is None


def test_ip_config_of_the_application(tmp_path: Path) -> None:
    import re
    import zipfile

    service = CatalogService(tmp_path / "cat.xknxcatalog")
    service.import_knxprod(_FIXTURE.read_bytes())
    product = service.list_products()[0]
    program = product.hardware2program_ref_id
    assert program is not None
    # Without the attribute the tool sets the IP configuration.
    assert service.get_ip_config(program) == "Tool"
    assert service.get_ip_config("M-0000_H-unknown_HP-0000-00-0000") is None

    source = service.get_program_source(program)
    assert source is not None
    stored = Path(source[0])
    with zipfile.ZipFile(stored) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    name = next(n for n in entries if n.endswith(f"{product.application_id}.xml"))
    entries[name] = re.sub(
        rb"(<ApplicationProgram\b)", rb'\1 IPConfig="Custom"', entries[name], count=1
    )
    with zipfile.ZipFile(stored, "w") as archive:
        for entry, data in entries.items():
            archive.writestr(entry, data)
    assert service.get_ip_config(program) == "Custom"


def test_second_application_of_the_hardware_program(tmp_path: Path) -> None:
    import re
    import zipfile

    service = CatalogService(tmp_path / "cat.xknxcatalog")
    service.import_knxprod(_FIXTURE.read_bytes())
    program = service.list_products()[0].hardware2program_ref_id
    assert program is not None
    # One application program only.
    assert service.get_second_application(program) is None
    assert service.get_second_application("M-0000_H-unknown_HP-0000-00-0000") is None

    source = service.get_program_source(program)
    assert source is not None
    stored = Path(source[0])
    with zipfile.ZipFile(stored) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    first = "M-0008_A-7072-21-5CC3-O000A"
    second = "M-0008_A-7072-43-1234"
    # A PEI program as second ApplicationProgramRef, as presence detectors have one.
    entries[f"M-0008/{second}.xml"] = (
        entries[f"M-0008/{first}.xml"]
        .decode("utf-8")
        .replace(first, second)
        .encode("utf-8")
    )
    entries["M-0008/Hardware.xml"] = re.sub(
        rf'(<ApplicationProgramRef RefId="{first}" */>)',
        rf'\1<ApplicationProgramRef RefId="{second}" />',
        entries["M-0008/Hardware.xml"].decode("utf-8"),
    ).encode("utf-8")
    with zipfile.ZipFile(stored, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    found = service.get_second_application(program)
    assert found is not None and found.id == second

    stored.unlink()
    assert service.get_second_application(program) is None


@pytest.mark.parametrize(
    "fixture", sorted(_FIXTURE.parent.glob("*.knxprod")), ids=lambda path: path.name
)
@pytest.mark.parametrize("legacy", [False, True])
def test_application_facts_read_only_the_xml_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool, fixture: Path
) -> None:
    db = tmp_path / "cat.xknxcatalog"
    service = CatalogService(db)
    service.import_knxprod(fixture.read_bytes())
    expected = {
        app.application_id: ApplicationFacts.from_program(
            service.load_application(app.application_id).program
        )
        for app in service.list_applications()
    }
    assert expected
    if legacy:
        with sqlite3.connect(db) as con:
            con.execute(
                "UPDATE applications SET application_number=NULL, application_version=NULL, "
                "mask_version=NULL, is_secure_enabled=NULL"
            )

    def unexpected_read(*_args: object) -> None:
        pytest.fail("facts must only stream the application XML header")

    monkeypatch.setattr(Archive, "get_application_xml", unexpected_read)
    for application_id, facts in expected.items():
        assert service.application_facts(application_id) == facts


def test_product_text_in_another_language(tmp_path: Path) -> None:
    import zipfile

    service = CatalogService(tmp_path / "cat.xknxcatalog")
    service.import_knxprod(_FIXTURE.read_bytes())
    summary = service.list_products()[0]
    program, product = summary.hardware2program_ref_id, summary.product_ref_id
    assert program is not None
    # Written in English, translated into nothing else.
    assert service.product_text(program, product, "en-US") is None
    assert service.product_text(program, product, "de-DE") is None
    assert (
        service.product_text("M-0000_H-unknown_HP-0000-00-0000", product, "de-DE")
        is None
    )

    source = service.get_program_source(program)
    assert source is not None
    stored = Path(source[0])
    with zipfile.ZipFile(stored) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    german = (
        '<Language Identifier="de-DE"><TranslationUnit RefId="x">'
        f'<TranslationElement RefId="{product}">'
        '<Translation AttributeName="Text" Text="Tasterschnittstelle 2fach" />'
        "</TranslationElement></TranslationUnit></Language></Languages>"
    )
    entries["M-0008/Hardware.xml"] = (
        entries["M-0008/Hardware.xml"]
        .decode("utf-8")
        .replace("</Languages>", german, 1)
        .encode("utf-8")
    )
    with zipfile.ZipFile(stored, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    assert (
        service.product_text(program, product, "de-DE") == "Tasterschnittstelle 2fach"
    )
    # The same language of another region.
    assert (
        service.product_text(program, product, "de-AT") == "Tasterschnittstelle 2fach"
    )
    assert service.product_text(program, product, "en-GB") is None
    assert service.product_text(program, product, "fr-FR") is None
    stored.unlink()
    assert service.product_text(program, product, "de-DE") is None
