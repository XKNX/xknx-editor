"""What tells that a product file differs from the product the catalog keeps from a project: its
application programs, which ones it names, and its factory image."""

from __future__ import annotations

import io
import os
import time
import zipfile
from pathlib import Path

import pytest

from xknxeditor.catalog import CatalogService, DifferingProgram

_HW = "M-00FA_H-demo-1"
_PRODUCT = f"{_HW}_P-demo"
_PROGRAM = f"{_HW}_HP-A001-01-0000"
_APP, _PEI, _OTHER = (f"M-00FA_A-A00{n}-01-0000" for n in (1, 2, 3))
_KNX = '<KNX xmlns="http://knx.org/xml/project/20">'
_MASTER = (
    f'{_KNX}<MasterData Id="MD-1" Version="1" Signature="AA=="><Manufacturers>'
    '<Manufacturer Id="M-00FA" KnxManufacturerId="250" Name="Demo Maker"/>'
    '<Manufacturer Id="M-00FB" KnxManufacturerId="251" Name="Other Maker"/>'
    "</Manufacturers></MasterData></KNX>"
)
_IMAGE = {"LoadedImage": "AAEC", "CheckSums": "AQI="}


def _data(content: str, manufacturer: str = "M-00FA") -> str:
    return (
        f'<?xml version="1.0" encoding="utf-8"?>\n{_KNX}<ManufacturerData>'
        f'<Manufacturer RefId="{manufacturer}">{content}</Manufacturer>'
        "</ManufacturerData></KNX>"
    )


def _application(app: str, name: str) -> str:
    kind = "PeiProgram" if app == _PEI else "ApplicationProgram"
    return _data(
        f'<ApplicationPrograms><ApplicationProgram Id="{app}" ApplicationNumber="40961"'
        f' ApplicationVersion="1" ProgramType="{kind}" MaskVersion="MV-07B0"'
        f' Name="{name}" LoadProcedureStyle="MergedProcedure" PeiType="0"'
        ' DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false">'
        "<Static><Code/><ParameterTypes/><Parameters/><ParameterRefs/><ComObjectTable/>"
        '<ComObjectRefs/><AddressTable MaxEntries="1"/><AssociationTable MaxEntries="1"/>'
        "<LoadProcedures/><Options/></Static><Dynamic/></ApplicationProgram>"
        "</ApplicationPrograms>"
    )


def _product(
    applications: dict[str, str] | None = None,
    *,
    names: tuple[str, ...] = (_APP,),
    image: dict[str, str] | None = None,
    folder: str = "M-00FA",
) -> bytes:
    """A ``.knxprod`` whose hardware program names the application programs ``names``, with those
    of ``applications`` (name by id) and the attributes ``image``."""
    refs = "".join(f'<ApplicationProgramRef RefId="{app}"/>' for app in names)
    attributes = "".join(f' {key}="{value}"' for key, value in (image or {}).items())
    hardware = _data(
        f'<Hardware><Hardware Id="{_HW}" Name="Demo" SerialNumber="1" VersionNumber="1"'
        ' HasIndividualAddress="true" HasApplicationProgram="true"><Products>'
        f'<Product Id="{_PRODUCT}" Text="Demo" OrderNumber="demo" IsRailMounted="false"'
        ' DefaultLanguage="en-US"/></Products><Hardware2Programs>'
        f'<Hardware2Program Id="{_PROGRAM}" MediumTypes="MT-0"{attributes}>{refs}'
        "</Hardware2Program></Hardware2Programs></Hardware></Hardware>",
        folder,
    )
    catalog = _data(
        f'<Catalog><CatalogSection Id="{folder}_CS-1" Name="Demo" Number="1">'
        f'<CatalogItem Id="{_PROGRAM}_CI-demo-1" Name="Demo" Number="1"'
        f' ProductRefId="{_PRODUCT}" Hardware2ProgramRefId="{_PROGRAM}"/>'
        "</CatalogSection></Catalog>",
        folder,
    )
    buffer = io.BytesIO()
    members = {
        "knx_master.xml": _MASTER,
        f"{folder}/Hardware.xml": hardware,
        f"{folder}/Catalog.xml": catalog,
    }
    for app, name in (applications or {_APP: "App"}).items():
        members[f"{folder}/{app}.xml"] = _application(app, name)
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
        for path, text in members.items():
            # A fixed time: the same product made twice is the same file, whatever the clock.
            out.writestr(
                zipfile.ZipInfo(path, (2026, 1, 1, 0, 0, 0)), text, zipfile.ZIP_DEFLATED
            )
    return buffer.getvalue()


def _rewritten(content: bytes, member: str, *changes: tuple[str, str]) -> bytes:
    """The product file with ``changes`` (old, new) in its files whose name ends with ``member``."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(content)) as source,
        zipfile.ZipFile(buffer, "w") as target,
    ):
        for name in source.namelist():
            text = source.read(name).decode()
            if name.endswith(member):
                for old, new in changes:
                    assert old in text
                    text = text.replace(old, new)
            target.writestr(name, text)
    return buffer.getvalue()


def _with_folder(content: bytes, other: bytes, members: str = "") -> bytes:
    """The product file ``content`` with the folders of ``other`` as well: the files there whose
    name ends with ``members``."""
    buffer = io.BytesIO(content)
    with (
        zipfile.ZipFile(io.BytesIO(other)) as source,
        zipfile.ZipFile(buffer, "a") as target,
    ):
        for name in source.namelist():
            if name not in target.namelist() and name.endswith(members):
                target.writestr(name, source.read(name))
    return buffer.getvalue()


_OTHER_HW = "M-00FA_H-demo-2"
_OTHER_PROGRAM = _PROGRAM.replace(_HW, _OTHER_HW)


def _of_other_hardware(content: bytes) -> bytes:
    """The product file with its hardware program as one of another hardware."""
    return _rewritten(
        _rewritten(content, "/Hardware.xml", (_HW, _OTHER_HW)),
        "/Catalog.xml",
        (_HW, _OTHER_HW),
    )


def _with_hardware(content: bytes) -> bytes:
    """The product file with its hardware as another hardware as well."""

    def twice(text: str, first: str, last: str) -> str:
        start = text.index(first)
        end = text.index(last, start) + len(last)
        return text[:end] + text[start:end].replace(_HW, _OTHER_HW) + text[end:]

    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(content)) as source,
        zipfile.ZipFile(buffer, "w") as target,
    ):
        for name in source.namelist():
            text = source.read(name).decode()
            if name.endswith("/Hardware.xml"):
                text = twice(text, "<Hardware ", "</Hardware>")
            elif name.endswith("/Catalog.xml"):
                text = twice(text, "<CatalogItem ", "/>")
            target.writestr(name, text)
    return buffer.getvalue()


@pytest.fixture
def svc(tmp_path: Path) -> CatalogService:
    return CatalogService(tmp_path / "cat.xknxcatalog")


def _differing_programs(svc: CatalogService, content: bytes) -> list[DifferingProgram]:
    heard: list[DifferingProgram] = []
    svc.import_knxprod_contents(content, differing=heard.append)
    return heard


def _differing(svc: CatalogService, content: bytes) -> list[str]:
    return [program.program_id for program in _differing_programs(svc, content)]


_BOTH = {_APP: "App", _PEI: "Pei"}


@pytest.mark.parametrize(
    ("project", "file", "told"),
    [
        (_product(), _product(), False),
        (_product({_APP: "Changed"}), _product(), True),
        # The same hardware program with another application program.
        (_product({_OTHER: "App"}, names=(_OTHER,)), _product(), True),
        # The second application program (the PEI program).
        (
            _product(_BOTH, names=(_APP, _PEI)),
            _product(_BOTH, names=(_APP, _PEI)),
            False,
        ),
        (
            _product(_BOTH | {_PEI: "Changed"}, names=(_APP, _PEI)),
            _product(_BOTH, names=(_APP, _PEI)),
            True,
        ),
        (_product(_BOTH, names=(_APP, _PEI)), _product(), True),
        (_product(names=(_APP, _PEI)), _product(_BOTH, names=(_APP, _PEI)), True),
        # Only named in the file: there is nothing to compare with.
        (
            _product(_BOTH, names=(_APP, _PEI)),
            _product(names=(_APP, _PEI)),
            False,
        ),
        # The factory image and its stamp.
        (_product(image=_IMAGE), _product(image=_IMAGE), False),
        (_product(image=_IMAGE), _product(), True),
        (_product(), _product(image=_IMAGE), False),
        (
            _product(image=_IMAGE | {"LoadedImage": "AAED"}),
            _product(image=_IMAGE),
            True,
        ),
        (_product(image=_IMAGE | {"CheckSums": "AQM="}), _product(image=_IMAGE), True),
        # Written with line breaks.
        (
            _product(image=_IMAGE | {"LoadedImage": "AA&#10;EC"}),
            _product(image=_IMAGE),
            False,
        ),
        # In the folder of another manufacturer.
        (_product({_APP: "Changed"}, folder="M-00FB"), _product(), True),
    ],
    ids=[
        "same",
        "application",
        "other application named",
        "same second application",
        "second application",
        "second application only in the project",
        "second application only in the file",
        "second application only named in the file",
        "same image",
        "image only in the project",
        "image only in the file",
        "other image",
        "other stamp",
        "line breaks",
        "other folder",
    ],
)
def test_what_differs_from_the_product_of_a_project_is_told(
    svc: CatalogService, project: bytes, file: bytes, told: bool
) -> None:
    svc.import_knxprod(project, require_catalog=False)
    assert _differing(svc, file) == ([_PROGRAM] if told else [])


@pytest.mark.parametrize(
    ("project", "file", "told"),
    [
        (_product({_APP: "Changed"}), _product(), True),
        (_product(), _product(), False),
        # The second application program (the PEI program), with another first one.
        (
            _product({_OTHER: "App", _PEI: "Changed"}, names=(_OTHER, _PEI)),
            _product(_BOTH, names=(_APP, _PEI)),
            True,
        ),
        # Without the application program, so there is nothing to load from the project.
        (_product({_OTHER: "App"}, names=(_OTHER, _APP)), _product(), False),
        # The hardware program is no other one of the file: names and image are its own.
        (_product(image=_IMAGE), _product(), False),
        (_product({_OTHER: "App"}, names=(_OTHER,)), _product(), False),
    ],
    ids=[
        "application",
        "same",
        "second application",
        "only named in the project",
        "other image",
        "other application",
    ],
)
def test_another_program_with_the_same_application_is_compared(
    svc: CatalogService, project: bytes, file: bytes, told: bool
) -> None:
    svc.import_knxprod(_of_other_hardware(project), require_catalog=False)
    assert _differing(svc, file) == ([_OTHER_PROGRAM] if told else [])


def _application_name(svc: CatalogService) -> str | None:
    """The name of the application program that devices get."""
    application = svc.get_application(_APP)
    return None if application is None else application.name


_FILE_ONLY = _product()
_BOTH_HARDWARE = _with_hardware(_product())


@pytest.mark.parametrize(
    ("project", "file", "kept", "used"),
    [
        (_product({_APP: "Changed"}), _FILE_ONLY, {_PROGRAM: True}, "Changed"),
        # Read through the hardware program with the first id: the one of the file, which is new
        # in the catalog,
        (
            _of_other_hardware(_product({_APP: "Changed"})),
            _FILE_ONLY,
            {_OTHER_PROGRAM: False},
            "App",
        ),
        # also when the file has the hardware program of the project as well.
        (
            _of_other_hardware(_product({_APP: "Changed"})),
            _BOTH_HARDWARE,
            {_OTHER_PROGRAM: False},
            "App",
        ),
        # Through the one of the project, which the file does not have.
        (
            _product({_APP: "Changed"}),
            _of_other_hardware(_FILE_ONLY),
            {_PROGRAM: False},
            "Changed",
        ),
        (
            _with_hardware(_product({_APP: "Changed"})),
            _of_other_hardware(_FILE_ONLY),
            {_PROGRAM: False, _OTHER_PROGRAM: False},
            "Changed",
        ),
        (
            _with_hardware(_product({_APP: "Changed"})),
            _BOTH_HARDWARE,
            {_PROGRAM: True, _OTHER_PROGRAM: True},
            "Changed",
        ),
        # The image is read through the hardware program itself.
        (
            _of_other_hardware(_product(image=_IMAGE)),
            _BOTH_HARDWARE,
            {_OTHER_PROGRAM: True},
            "App",
        ),
    ],
    ids=[
        "same hardware",
        "other hardware, file's used",
        "same hardware, file's used",
        "other hardware, project's used",
        "same hardware, read through another one of the project",
        "all in the file",
        "image",
    ],
)
def test_the_data_is_told_as_kept_only_when_it_is_used_and_can_be_replaced(
    svc: CatalogService,
    project: bytes,
    file: bytes,
    kept: dict[str, bool],
    used: str,
) -> None:
    svc.import_knxprod(project, require_catalog=False)
    differing = _differing_programs(svc, file)
    assert {program.program_id: program.kept for program in differing} == kept
    assert _application_name(svc) == used
    if not any(kept.values()):
        return
    # Deleted and loaded again, the products are back, with the data of the file.
    products = svc.list_products()
    for product_id in {p.product_ref_id for p in products}:
        svc.delete_product(product_id)
    assert _differing(svc, file) == []
    assert {p.product_ref_id for p in svc.list_products()} >= {
        p.product_ref_id for p in products if p.hardware2program_ref_id in kept
    }
    assert _application_name(svc) == "App"


def test_every_folder_with_the_application_is_compared(svc: CatalogService) -> None:
    changed = _product({_APP: "Changed"}, folder="M-00FB")
    svc.import_knxprod(_with_folder(_product(), changed), require_catalog=False)
    assert _differing(svc, _product()) == [_PROGRAM]
    # In the same folders, a file has the same application programs.
    assert _differing(svc, _with_folder(_product(), changed)) == []


def test_a_folder_without_the_hardware_program_is_compared(svc: CatalogService) -> None:
    changed = _product({_APP: "Changed"}, folder="M-00FB")
    project = _with_folder(_product(), changed, f"{_APP}.xml")
    svc.import_knxprod(project, require_catalog=False)
    # With another project the hardware is one of the other manufacturer, so the application
    # program is loaded from its folder.
    another = _product({_OTHER: "Other"}, names=(_OTHER,), folder="M-00FB")
    for member in ("/Hardware.xml", "/Catalog.xml"):
        another = _rewritten(another, member, ("_HP-A001", "_HP-A003"))
    svc.import_knxprod(another, require_catalog=False)
    application = svc.get_application(_APP)
    assert application is not None and application.name == "Changed"
    assert _differing(svc, _product()) == [_PROGRAM]


def test_folders_with_the_same_application_do_not_differ(svc: CatalogService) -> None:
    both = _with_folder(_product(), _product(folder="M-00FB"))
    svc.import_knxprod(both, require_catalog=False)
    assert _differing(svc, _product()) == []


def test_an_application_in_the_other_folder_is_another_one(svc: CatalogService) -> None:
    # The folders of two manufacturers have two application programs of the same id.
    one = _with_folder(_product(), _product({_APP: "Changed"}, folder="M-00FB"))
    other = _with_folder(_product({_APP: "Changed"}), _product(folder="M-00FB"))
    svc.import_knxprod(one, require_catalog=False)
    assert _differing(svc, other) == [_PROGRAM]


_LANGUAGES = (
    '</ApplicationPrograms><Languages><Language Identifier="de-DE">'
    f'<TranslationUnit RefId="{_APP}" Version="1"><TranslationElement RefId="{_APP}">'
    '<Translation AttributeName="Name" Text="Anwendung"/></TranslationElement>'
    "</TranslationUnit></Language></Languages>"
)


def _options(min_ets_version: str, behavior: str = "DefaultValue") -> bytes:
    return _rewritten(
        _product(),
        f"{_APP}.xml",
        (' Linkable="', f' MinEtsVersion="{min_ets_version}" Linkable="'),
        ("<Options/>", f'<Options DownloadInvisibleParameters="{behavior}"/>'),
    )


@pytest.mark.parametrize(
    ("project", "file", "told"),
    [
        (
            _rewritten(_product(), f"{_APP}.xml", ("project/20", "project/14")),
            _product(),
            False,
        ),
        (
            _rewritten(_product(), f"{_APP}.xml", ("project/20", "project/23")),
            _product(),
            False,
        ),
        (
            _product(),
            _rewritten(
                _product(), f"{_APP}.xml", ("</ApplicationPrograms>", _LANGUAGES)
            ),
            False,
        ),
        # Below ETS 5.0 a download does not look at the option.
        (_options("4.0"), _options("5.0"), True),
        (_options("5.0"), _options("5.7"), False),
        (_options("4.0", "Background"), _options("5.0", "Background"), False),
    ],
    ids=[
        "older schema",
        "newer schema",
        "translations",
        "ETS version that changes the download",
        "other ETS version",
        "option for the ETS version without effect",
    ],
)
def test_how_the_file_was_made_makes_no_difference_unless_a_download_does(
    svc: CatalogService, project: bytes, file: bytes, told: bool
) -> None:
    svc.import_knxprod(project, require_catalog=False)
    assert _differing(svc, file) == ([_PROGRAM] if told else [])


@pytest.mark.parametrize(
    "files",
    [
        r'HelpFile="250\info\demo.hlp"',
        'HelpFile="M-00FA_BG--demo.2Echm" IconFile="M-00FA_BG--icons.2Ezip"',
    ],
)
def test_the_help_and_icon_files_make_no_difference(
    svc: CatalogService, files: str
) -> None:
    """An export of a project writes them in another way or leaves them out."""
    svc.import_knxprod(_product(), require_catalog=False)
    loaded = _rewritten(
        _product(), f"{_APP}.xml", (' Linkable="', f' {files} Linkable="')
    )
    assert _differing(svc, loaded) == []


def test_an_application_that_cannot_be_read_is_another_one(
    svc: CatalogService,
) -> None:
    broken = _rewritten(
        _product(folder="M-00FB"), f"{_APP}.xml", ("</Static>", "</Broken>")
    )
    svc.import_knxprod(_with_folder(_product(), broken), require_catalog=False)
    assert _differing(svc, _product()) == [_PROGRAM]


def test_a_second_declaration_of_the_program_is_compared_too(
    svc: CatalogService,
) -> None:
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(_product())) as source,
        zipfile.ZipFile(buffer, "w") as target,
    ):
        for name in source.namelist():
            data = source.read(name)
            if name.endswith("/Hardware.xml"):
                start = data.index(b"<Hardware2Program ")
                end = data.index(b"</Hardware2Programs>")
                again = data[start:end].replace(
                    b"MediumTypes", b'LoadedImage="AAEC" MediumTypes'
                )
                data = data[:end] + again + data[end:]
            target.writestr(name, data)
    svc.import_knxprod(buffer.getvalue(), require_catalog=False)
    assert _differing(svc, _product()) == [_PROGRAM]


def test_a_new_database_still_knows_what_came_from_a_project(tmp_path: Path) -> None:
    db = tmp_path / "cat.xknxcatalog"
    svc = CatalogService(db)
    # With a Catalog.xml, so nothing in the file itself tells where it came from.
    svc.import_knxprod(_product({_APP: "Changed"}), require_catalog=False)
    svc.close()
    db.unlink()
    svc = CatalogService(db)
    assert svc.take_in_store().taken == 1
    assert _differing(svc, _product()) == [_PROGRAM]


def test_the_content_loaded_as_a_product_file_counts_as_one(
    svc: CatalogService,
) -> None:
    svc.import_knxprod(_product(), require_catalog=False)
    assert _differing(svc, _product()) == []
    assert _differing(svc, _product({_APP: "Changed"})) == []


def test_the_mark_goes_with_the_stored_file(svc: CatalogService) -> None:
    stored = svc.import_knxprod(_product(), require_catalog=False)
    mark = stored.with_suffix(".project")
    assert mark.exists()
    svc.delete_product(_PRODUCT)
    assert not stored.exists() and not mark.exists()


def test_a_mark_without_its_stored_file_is_removed_once_old(
    svc: CatalogService,
) -> None:
    stored = svc.import_knxprod(_product(), require_catalog=False)
    left_over = stored.with_name("0123.project")
    left_over.touch()
    os.utime(left_over, (time.time() - 7200,) * 2)
    svc.tidy_store()
    assert not left_over.exists()
    assert stored.with_suffix(".project").exists()
