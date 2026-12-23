"""MDT project operations without a local ETS project or a bus connection."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from packages.vendor.tests.test_mdt_firmware import metadata_archive
from packages.vendor.tests.test_mdt_symbol_resources import symbol_archive
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.mdt import encode_symbol
from xknxeditor.vendor.mdt.firmware import FirmwareInfo
from xknxeditor.vendor.mdt.layout import parameter_map
from xknxeditor.vendor.mdt.symbols import recovered_symbol_entries


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "project.xknx")
    try:
        yield service
    finally:
        service.close()


def add_device(
    project: ProjectService,
    app_id: str,
    modules: dict[int, dict[str, str]] | None = None,
) -> int:
    # DCA profiles are selected by application ID. Reuse a small application
    # for the device and keep all symbol data in the real project store.
    fixture = (
        Path(__file__).resolve().parents[7]
        / "packages/prod/tests/fixtures/calculations_application.xml"
    )
    xml = fixture.read_text(encoding="utf-8").replace("M-00FA_A-0001-01-0000", app_id)
    for module, fields in (modules or {}).items():
        mid = f"{app_id}_MD-{module}"
        params = refs = controls = ""
        for suffix, value in fields.items():
            ref = f"{mid}_{suffix}"
            param = ref.split("_R-")[0]
            kind = "N" if value.isdigit() else "T"
            params += (
                f'<Parameter Id="{param}" Name="{suffix}" Text="{suffix}" '
                f'ParameterType="{app_id}_PT-{kind}" Value="{value}" />'
            )
            refs += f'<ParameterRef Id="{ref}" RefId="{param}" />'
            controls += f'<ParameterRefRef RefId="{ref}" />'
        definition = f"""
            <ModuleDef Id="{mid}" Name="Module {module}">
              <Static><Parameters>{params}</Parameters><ParameterRefs>{refs}</ParameterRefs></Static>
              <Dynamic><ParameterBlock Id="{mid}_PB-1" Text="Page">{controls}</ParameterBlock></Dynamic>
            </ModuleDef>"""
        xml = xml.replace("</ModuleDefs>", definition + "</ModuleDefs>")
        instance = f'<Module Id="{mid}_M-{module}" RefId="{mid}" Name="M{module}" />'
        xml = xml.replace(
            "</ChannelIndependentBlock>", instance + "</ChannelIndependentBlock>"
        )
    app = parse_application_xml(xml.replace("M-00FA", "M-0083").encode(), "M-0083")[0]
    node = project.add_device("P-1", "HP-1", "MDT", app, address=5)
    assert node is not None
    return node


def test_defaults_overrides_and_library_round_trip(project: ProjectService) -> None:
    node = add_device(project, "M-0083_A-0054-14-0D63")
    project.set_mdt_symbol(node, 0, "ff" * 4096)
    white = encode_symbol(b"\xff" * 4096)
    assert project.mdt_symbol_payload(node) == {0: white}
    project.import_mdt_default_library(node, symbol_archive())
    assert project.mdt_symbols(node)["default_libraries"] == [False]
    effective = project.mdt_symbol_payload(node, include_defaults=True)
    assert len(effective) == 20
    assert effective[0] == effective[1] == white
    archive = project.export_mdt_symbol_library(node)

    project.restore_mdt_symbol(node, 0)
    assert project.mdt_symbol_payload(node) == {0: encode_symbol(bytes(4096))}
    project.load_mdt_default_symbols(node)
    assert project.mdt_symbols(node)["symbols"] == []
    project.import_mdt_symbol_library(node, archive)
    assert project.mdt_symbol_payload(node) == effective
    assert project.undo()
    assert project.mdt_symbols(node)["symbols"] == []
    assert project.redo()
    assert project.mdt_symbol_payload(node) == effective


def test_unavailable_libraries_leave_overrides_intact(project: ProjectService) -> None:
    node = add_device(project, "M-0083_A-0054-14-0D63")
    with pytest.raises(ValueError, match="No custom symbols"):
        project.mdt_symbol_payload(node)
    project.set_mdt_symbol(node, 1, "00" * 4096)
    cursor = project.cursor
    with pytest.raises(ValueError, match="not attached"):
        project.mdt_symbol_payload(node, include_defaults=True)
    with pytest.raises(ValueError, match="not available"):
        project.restore_mdt_symbol(node, 1)
    with pytest.raises(ValueError, match="only one"):
        project.load_mdt_default_symbols(node, new_library=True)
    with pytest.raises(ValueError, match="not attached"):
        project.load_mdt_default_symbols(node)
    with pytest.raises(ValueError, match="Invalid symbol library"):
        project.import_mdt_symbol_library(node, b"bad")
    with pytest.raises(ValueError, match="No pixels"):
        project.export_mdt_symbol_library(node)
    assert project.cursor == cursor
    assert project.mdt_symbol_payload(node) == {1: encode_symbol(bytes(4096))}


def test_read_back_protects_reserved_slots_and_forgets_library_choice(
    project: ProjectService,
) -> None:
    node = add_device(project, "M-0083_A-008A-11-0000")
    project.set_mdt_symbol_library(node, True)
    target = project.prepare_mdt_symbol_read(node)
    symbols = dict.fromkeys(range(36), encode_symbol(bytes(4096)))
    with pytest.raises(ValueError, match="complete"):
        project.apply_mdt_symbol_read(target, {2: symbols[2]})
    assert project.apply_mdt_symbol_read(target, symbols) == 36
    view = project.mdt_symbols(node)
    assert view["new_library"] is None
    assert [s["editable"] for s in view["slot_info"][:3]] == [False, False, True]
    for slot in (0, 1, 36):
        with pytest.raises(ValueError, match="outside"):
            project.set_mdt_symbol(node, slot, None)
    with pytest.raises(ValueError, match="grayscale"):
        project.set_mdt_symbol(node, 2, "00")
    assert project.mdt_symbol_payload(node) == symbols
    assert project.undo()
    assert project.mdt_symbols(node)["new_library"] is True
    assert project.mdt_symbols(node)["symbols"] == []


def test_stale_read_preserves_edits(project: ProjectService) -> None:
    node = add_device(project, "M-0083_A-008A-11-0000")
    target = project.prepare_mdt_symbol_read(node)
    project.set_mdt_symbol(node, 2, "ff" * 4096)
    with pytest.raises(ValueError, match="changed"):
        project.apply_mdt_symbol_read(target, {})
    assert project.mdt_symbol_payload(node) == {2: encode_symbol(b"\xff" * 4096)}
    project.set_mdt_symbol(node, 2, None)
    assert project.mdt_symbols(node)["symbols"] == []


def test_recovery_requires_matching_complete_data(project: ProjectService) -> None:
    node = add_device(project, "M-0083_A-0054-14-0D63")
    profile = project.mdt_dca_profile(project.devices[0])
    assert profile is not None
    symbols = dict.fromkeys(range(20), encode_symbol(bytes(4096)))
    entries = recovered_symbol_entries(symbols, profile)
    with pytest.raises(ValueError, match="does not match"):
        project.recover_mdt_dca(node, {"M0083-A0041": entries})
    with pytest.raises(ValueError, match="Invalid recovered"):
        project.recover_mdt_dca(node, {profile.app_id: {**entries, "Lib": b"\x01"}})
    project.recover_mdt_dca(node, {profile.app_id: entries})
    assert project.mdt_symbol_payload(node) == symbols


def test_firmware_catalog_requires_open_project(project: ProjectService) -> None:
    bundled = project.mdt_firmware_catalog()
    project.import_mdt_firmware_catalog(metadata_archive(), "sample.zip")
    assert project.mdt_firmware_catalog().source == "sample.zip"
    project.close()
    with pytest.raises(ValueError, match="No project open"):
        project.import_mdt_firmware_catalog(metadata_archive(), "other.zip")
    assert project.mdt_firmware_catalog() == bundled


def test_layout_validates_function_and_undo_restores_page(
    project: ProjectService,
) -> None:
    app_id = "M-0083_A-018C-10-0000"
    # One vertical page, with a single named function available to its tiles.
    fields = {}
    for (param, ref), (field, _, orientation) in parameter_map().items():
        if orientation != "H":
            suffix = f"P-{param}_R-{max(1, ref)}"
            fields[suffix] = "Home" if field == "PageName" else "0"
    node = add_device(project, app_id, {2: {"P-1_R-1": "Light"}, 3: fields})
    before = project.mdt_layout(node)
    assert before["functions"] == [{"number": 1, "name": "Light"}]
    assert before["pages"][0]["tiles"] == ()
    tile = {"x": 10, "y": 20, "kind": 2, "function": 1}
    with pytest.raises(ValueError, match="not available"):
        project.set_mdt_layout(node, 1, "Room", "V", [{**tile, "function": 2}])
    with pytest.raises(ValueError, match="Orientation"):
        project.set_mdt_layout(node, 1, "Room", "X", [tile])
    project.set_mdt_layout(node, 1, "Room", "V", [tile])
    page = project.mdt_layout(node)["pages"][0]
    assert page["name"] == "Room"
    assert page["tiles"] == ({**tile, "transparency": 255, "color": 0},)
    assert project.undo()
    assert project.mdt_layout(node) == before


def test_removed_device_rejects_pending_reads(project: ProjectService) -> None:
    node = add_device(project, "M-0083_A-0054-14-0D63")
    firmware = project.prepare_mdt_firmware_read(node)
    symbols = project.prepare_mdt_symbol_read(node)
    assert project.undo()
    with pytest.raises(ValueError, match="not an MDT device"):
        project.apply_mdt_firmware_read(
            firmware, FirmwareInfo(131, "1.2.3", None, None, None)
        )
    with pytest.raises(ValueError, match="no MDT symbol configuration"):
        project.apply_mdt_symbol_read(symbols, {})
    assert project.redo()
    assert project.mdt_firmware(node)["installed_version"] is None
    assert project.mdt_symbols(node)["symbols"] == []


def test_loading_defaults_switches_the_active_library(project: ProjectService) -> None:
    app_id = "M-0083_A-008A-11-0000"
    node = add_device(project, app_id)
    archive = symbol_archive(app_id="M0083-A0041", application=app_id)
    project.import_mdt_default_library(node, archive)

    project.load_mdt_default_symbols(node, new_library=True)
    assert project.mdt_symbols(node)["new_library"] is True
    assert project.mdt_symbol_payload(node, include_defaults=True)[2] == encode_symbol(
        b"\xff" * 4096
    )
    project.load_mdt_default_symbols(node, new_library=False)
    assert project.mdt_symbols(node)["new_library"] is False
    assert project.mdt_symbol_payload(node, include_defaults=True)[2] == encode_symbol(
        bytes(4096)
    )
