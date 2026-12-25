"""A project whose product data has an application program that cannot be read: only its own devices
have no parameters and group objects, a note names them, and they are complete once the product is
in the catalog. The programs are written for this test."""

from __future__ import annotations

import threading
import zipfile
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from editor_gui.import_note_texts import note_text, notes_title
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.knxproj_manufacturer import catalog_export_sources
from editor_gui.plugins.project.service import ProjectService
from editor_gui.strings import S
from xknxeditor.prod import parse_cache
from xknxeditor.prod.errors import ImportCancelled
from xknxeditor.proj import export_knxproj
from xknxeditor.proj.core.import_notes import UNREADABLE_PRODUCTS, ImportLoss

_MID = "M-00FA"
_NAMES = {1: "Push Button", 2: "Dimmer", 3: "Sensor"}
_BROKEN = 2
_NOTE = ImportLoss(UNREADABLE_PRODUCTS, 2, "Dimmer ORDER-2 (1.1.2 Hall, 1.1.3 Kitchen)")


def _app(number: int) -> str:
    return f"{_MID}_A-000{number}-01-0000"


def _program(number: int) -> str:
    return f"{_MID}_H-{number}_HP-1"


def _knx(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<KNX xmlns="http://knx.org/xml/project/23">{body}</KNX>'
    )


def _product_data(body: str) -> str:
    return _knx(
        f'<ManufacturerData><Manufacturer RefId="{_MID}">{body}</Manufacturer>'
        "</ManufacturerData>"
    )


def _application(number: int) -> str:
    app = _app(number)
    return _product_data(
        f'<ApplicationPrograms><ApplicationProgram Id="{app}" '
        f'ApplicationNumber="{number}" ApplicationVersion="1" '
        'ProgramType="ApplicationProgram" MaskVersion="MV-0701" Name="App" '
        'LoadProcedureStyle="DefaultProcedure" PeiType="0" DefaultLanguage="en-US" '
        'DynamicTableManagement="false" Linkable="false"><Static><Code />'
        f'<ParameterTypes><ParameterType Id="{app}_PT-N" Name="N"><TypeNumber '
        'SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />'
        f'</ParameterType></ParameterTypes><Parameters><Parameter Id="{app}_P-1" '
        f'Name="Delay" ParameterType="{app}_PT-N" Text="Delay" Value="5" />'
        f'</Parameters><ParameterRefs><ParameterRef Id="{app}_P-1_R-1" '
        f'RefId="{app}_P-1" /></ParameterRefs><ComObjectTable><ComObject '
        f'Id="{app}_O-1" Name="A" Text="Switch" Number="1" FunctionText="Switch" '
        'ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" '
        'CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" '
        'ReadOnInitFlag="Disabled" DatapointType="DPST-1-1" /></ComObjectTable>'
        f'<ComObjectRefs><ComObjectRef Id="{app}_O-1_R-1" RefId="{app}_O-1" />'
        '</ComObjectRefs><AddressTable MaxEntries="10" /><AssociationTable '
        'MaxEntries="10" /><LoadProcedures /></Static><Dynamic>'
        f'<ChannelIndependentBlock><ParameterBlock Id="{app}_PB-1" Name="Main" '
        f'Text="Main"><ParameterRefRef RefId="{app}_P-1_R-1" /><ComObjectRefRef '
        f'RefId="{app}_O-1_R-1" /></ParameterBlock></ChannelIndependentBlock>'
        "</Dynamic></ApplicationProgram></ApplicationPrograms>"
    )


def _hardware(number: int) -> str:
    hardware = f"{_MID}_H-{number}"
    return (
        f'<Hardware Id="{hardware}" Name="{_NAMES[number]}" SerialNumber="{number}" '
        'VersionNumber="1" BusCurrent="10" HasIndividualAddress="true" '
        f'HasApplicationProgram="true"><Products><Product Id="{hardware}_P-1" '
        f'Text="{_NAMES[number]}" OrderNumber="ORDER-{number}" IsRailMounted="false" '
        'DefaultLanguage="en-US" /></Products><Hardware2Programs>'
        f'<Hardware2Program Id="{_program(number)}" MediumTypes="MT-0">'
        f'<ApplicationProgramRef RefId="{_app(number)}" /></Hardware2Program>'
        "</Hardware2Programs></Hardware>"
    )


def _catalog_item(number: int) -> str:
    return (
        f'<CatalogItem Id="{_program(number)}_CI-1" Name="{_NAMES[number]}" '
        f'Number="{number}" ProductRefId="{_MID}_H-{number}_P-1" '
        f'Hardware2ProgramRefId="{_program(number)}" DefaultLanguage="en-US" />'
    )


_MASTER = _knx(
    '<MasterData Id="MD-1" Version="1" Signature="AA=="><MediumTypes><MediumType '
    'Id="MT-0" Number="0" Name="TP" Text="TP" DomainAddressLength="0" /></MediumTypes>'
    '<MaskVersions><MaskVersion Id="MV-0701" MaskVersion="1793" Name="7.1" '
    'MediumTypeRefId="MT-0" ManagementModel="Bcu2" /></MaskVersions><Manufacturers>'
    f'<Manufacturer Id="{_MID}" KnxManufacturerId="250" Name="Test" /></Manufacturers>'
    "</MasterData>"
)


def product_file(dest: Path, *numbers: int) -> Path:
    """A ``.knxprod`` with the products ``numbers``."""
    items = "".join(map(_catalog_item, numbers))
    with zipfile.ZipFile(dest, "w") as archive:
        archive.writestr("knx_master.xml", _MASTER)
        for number in numbers:
            archive.writestr(f"{_MID}/{_app(number)}.xml", _application(number))
        hardware = "".join(map(_hardware, numbers))
        archive.writestr(
            f"{_MID}/Hardware.xml", _product_data(f"<Hardware>{hardware}</Hardware>")
        )
        archive.writestr(
            f"{_MID}/Catalog.xml",
            _product_data(
                f'<Catalog><CatalogSection Id="{_MID}_CS-1" Name="All" Number="1" '
                f'DefaultLanguage="en-US">{items}</CatalogSection></Catalog>'
            ),
        )
    return dest


def _service(catalog: Path) -> ProjectService:
    service = ProjectService(CatalogService(catalog))
    service.set_logger(Logger(LogService(), "project"))
    return service


def _changed(source: Path, dest: Path, change: Callable[[str, bytes], bytes]) -> Path:
    """``source`` written to ``dest`` with every file as ``change`` returns it."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(dest, "w") as new:
        for name in old.namelist():
            new.writestr(name, change(name, old.read(name)))
    return dest


def broken(source: Path, dest: Path, *numbers: int) -> Path:
    """The project ``source`` with an element no schema knows in the programs ``numbers``."""
    names = {f"{_MID}/{_app(number)}.xml" for number in numbers}

    def change(name: str, data: bytes) -> bytes:
        if name not in names:
            return data
        assert b"</Dynamic>" in data
        return data.replace(b"</Dynamic>", b"<NoSuchElement /></Dynamic>")

    return _changed(source, dest, change)


def exported_project(tmp_path: Path) -> Path:
    """A ``.knxproj`` with a device of the first and third product, and two of the second; each
    with a value of its own, and its group object linked."""
    service = _service(tmp_path / "own.xknxcatalog")
    catalog = service._catalog  # pyright: ignore[reportPrivateUsage]
    catalog.import_knxprod(product_file(tmp_path / "all.knxprod", 1, 2, 3))
    path = tmp_path / "own.xknx"
    service.new(path)
    ga = service.create_group_address("1/2/3", "Light")
    assert ga is not None
    for index, (number, name) in enumerate(
        ((1, "Door"), (2, "Hall"), (2, "Kitchen"), (3, "Garden")), start=1
    ):
        node_id = service.add_device(
            f"{_MID}_H-{number}_P-1",
            _program(number),
            name,
            catalog.get_application(_app(number)),
        )
        assert node_id is not None
        device = service.find_device_by_node_id(node_id)
        assert device is not None
        service.set_param(device, f"{_app(number)}_P-1_R-1", str(40 + index))
        device = service.find_device_by_node_id(node_id)
        assert device is not None
        (co,) = device.com_objects
        assert co.db_id is not None
        assert service.link_com_object_to_ga(co.db_id, ga, True) is not None
    service.close()
    dest = tmp_path / "source.knxproj"
    export_knxproj(
        path,
        dest,
        schema="23",
        catalog_sources=partial(catalog_export_sources, catalog=catalog),
        master_xml=_MASTER.encode(),
    )
    return dest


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
