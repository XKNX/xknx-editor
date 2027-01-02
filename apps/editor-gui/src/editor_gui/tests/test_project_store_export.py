"""End-to-end behaviour of the ETS 6 ProjectStore ("License with a Dongle") export, including the
browser-UI folder download path."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from xml.etree import ElementTree as ET

import pytest
from starlette.testclient import TestClient

import xknxeditor.app.master_data
from editor_gui import file_dialogs, web
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.web_support import _event, _is_event, _receive_until, _ws
from editor_gui.web import dialogs
from editor_gui.web.dialogs import WebDialog
from editor_gui.web.server import WebHub
from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.app import export_snapshot, settings
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.knxproj_export import export_knxproj
from xknxeditor.proj.core.project_store import StoreFormat, ets5hash, project_mask

# pyright: reportPrivateUsage=false

_INSTALLER_GUID = "8084aff1-f6d2-4368-b7f8-186ae9dadcaa"
_GIRA_APP = "M-0008_A-7072-21-5CC3-O000A"
_SECOND_ABB_PROD = "M-0002_H-SECOND-1_P-SECOND"
_SECOND_ABB_HP = "M-0002_H-SECOND-1_HP-B001-01-0001"
_SECOND_ABB_APP = "M-0002_A-B001-01-0001"


class _StoreApp(KnxGuiApp):
    """Minimal app harness exercising KnxGuiApp._export_to_ets6_projectstore."""

    def __init__(self, project: ProjectService) -> None:
        self._project_service = project
        self._catalog_service = project._catalog
        self._ui_executor = MainThreadExecutor()
        self._myknx_thread = None
        self._log = MagicMock()
        self._flash_toast = MagicMock()
        self._show_export_failure = MagicMock()
        self._show_ets_result = MagicMock()
        self._export_remove_unused = False
        self._export_schema = "23"
        self._ets_is5 = False
        self._projectstore_format = StoreFormat.ETS6
        self._progress_running = False
        self._progress_cancel = None

    def set_progress(
        self, fraction: float | None, stage: str = "", *, note: str = ""
    ) -> None:
        pass

    def run_store_export(self, store: Path) -> None:
        session = self._project_service.download_generation
        self._export_to_ets6_projectstore(
            store, _INSTALLER_GUID, session, create_copy=False
        )
        assert self._myknx_thread is not None
        self._myknx_thread.join(60)
        assert not self._myknx_thread.is_alive()


def _write_second_abb_knxprod(path: Path) -> Path:
    """A minimal project/20 .knxprod for manufacturer M-0002 (same manufacturer as the imported
    project fixture) carrying a childless <ParameterType/> and ObjectSize="Variable"."""
    ns = "http://knx.org/xml/project/20"
    with zipfile.ZipFile(knxproj_fixture()) as src:
        master = src.read("knx_master.xml")
    hardware = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<KNX xmlns="{ns}" CreatedBy="ETS5" ToolVersion="5.7.1428.39779">'
        f'<ManufacturerData><Manufacturer RefId="M-0002"><Hardware>'
        f'<Hardware Id="M-0002_H-SECOND-1" Name="Second ABB" SerialNumber="2" VersionNumber="1"'
        f' HasIndividualAddress="true" HasApplicationProgram="true">'
        f'<Products><Product Id="{_SECOND_ABB_PROD}" Text="Second ABB" OrderNumber="ABB-2"'
        f' IsRailMounted="true" DefaultLanguage="en-US" /></Products>'
        f'<Hardware2Programs><Hardware2Program Id="{_SECOND_ABB_HP}" MediumTypes="MT-0">'
        f'<ApplicationProgramRef RefId="{_SECOND_ABB_APP}" />'
        f"</Hardware2Program></Hardware2Programs>"
        f"</Hardware></Hardware></Manufacturer></ManufacturerData></KNX>"
    ).encode()
    catalog = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<KNX xmlns="{ns}" CreatedBy="ETS5" ToolVersion="5.7.1428.39779">'
        f'<ManufacturerData><Manufacturer RefId="M-0002"><Catalog>'
        f'<CatalogSection Id="M-0002_CS-1" Name="All" Number="1" DefaultLanguage="en-US">'
        f'<CatalogItem Id="M-0002_H-SECOND-1_HP-B001-01-0001_CI-1" Name="Second ABB" Number="1"'
        f' ProductRefId="{_SECOND_ABB_PROD}" Hardware2ProgramRefId="{_SECOND_ABB_HP}"'
        f' DefaultLanguage="en-US" />'
        f"</CatalogSection></Catalog></Manufacturer></ManufacturerData></KNX>"
    ).encode()
    application = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<KNX xmlns="{ns}" CreatedBy="MT" ToolVersion="1.0.0.0">'
        f'<ManufacturerData><Manufacturer RefId="M-0002"><ApplicationPrograms>'
        f'<ApplicationProgram Id="{_SECOND_ABB_APP}" ApplicationNumber="1" ApplicationVersion="1"'
        f' ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Second ABB"'
        f' LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"'
        f' DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">'
        f"<Static>"
        f'<ParameterTypes><ParameterType Id="{_SECOND_ABB_APP}_PT-Empty" Name="Empty" /></ParameterTypes>'
        f'<ComObjectTable><ComObject Id="{_SECOND_ABB_APP}_O-1" Name="Var" Text="Var" Number="1"'
        f' FunctionText="Var" ObjectSize="Variable" ReadFlag="Enabled" WriteFlag="Enabled"'
        f' CommunicationFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled"'
        f' ReadOnInitFlag="Disabled" /></ComObjectTable>'
        f'<ComObjectRefs><ComObjectRef Id="{_SECOND_ABB_APP}_O-1_R-1" RefId="{_SECOND_ABB_APP}_O-1" /></ComObjectRefs>'
        f"</Static>"
        f'<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{_SECOND_ABB_APP}_PB-1" Text="General">'
        f'<ComObjectRefRef RefId="{_SECOND_ABB_APP}_O-1_R-1" />'
        f"</ParameterBlock></ChannelIndependentBlock></Dynamic>"
        f"</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"
    ).encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("knx_master.xml", master)
        zf.writestr("M-0002/Hardware.xml", hardware)
        zf.writestr("M-0002/Catalog.xml", catalog)
        zf.writestr(f"M-0002/{_SECOND_ABB_APP}.xml", application)
    return path


@pytest.fixture
def project_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[ProjectService, CatalogService, Path]]:
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: config)
    patch_app_global(monkeypatch, "config_dir", lambda: config)
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: False)
    monkeypatch.setattr(xknxeditor.app.master_data, "master_xml_bytes", lambda: None)
    catalog = CatalogService(tmp_path / "catalog.xknxcatalog")
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    yield project, catalog, tmp_path
    project.close()


def test_store_export_merges_same_manufacturer_heals_xml_matches_modules_and_zips_for_browser(
    project_env: tuple[ProjectService, CatalogService, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Browser-UI ProjectStore export of an imported project plus catalog devices (including one
    from the same manufacturer as the imported device and one module-based Gira device):
    - merges M-0002/Hardware.xml so both devices' Hardware2Program/Product refs exist;
    - heals older-schema / childless ParameterType / ObjectSize=Variable XML to schema 23;
    - writes the Gira device's ModInst with the real Module RefId, RepeatIndex and Arguments,
      matching export_knxproj;
    - downloads a complete ZIP over the browser UI including nested M-XXXX files, sidecars, .store
      descriptors and empty BinaryData/UserFiles/AddinData folders."""
    project, catalog, tmp_path = project_env
    gira_path = (
        knxproj_fixture().parents[3]
        / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
    )
    second_abb_path = _write_second_abb_knxprod(tmp_path / "second_abb.knxprod")
    catalog.import_knxprod(gira_path)
    catalog.import_knxprod(second_abb_path)

    project.import_knxproj(knxproj_fixture(), tmp_path / "project.xknx")

    gira_prod = next(p for p in catalog.get_products() if p.application_id == _GIRA_APP)
    gira_app = catalog.get_application(_GIRA_APP)
    assert gira_app is not None and gira_prod.hardware2program_ref_id is not None
    project.add_device(
        gira_prod.product_ref_id, gira_prod.hardware2program_ref_id, "Gira", gira_app
    )

    abb_app = catalog.get_application(_SECOND_ABB_APP)
    assert abb_app is not None
    project.add_device(_SECOND_ABB_PROD, _SECOND_ABB_HP, "Second ABB", abb_app)

    # Compare against the .knxproj export of the same project.
    inputs = project.export_inputs()
    knxproj_out = tmp_path / "ref.knxproj"
    export_knxproj(
        tmp_path / "project.xknx",
        knxproj_out,
        schema="23",
        extra_files=None,
        catalog_sources=lambda devs, miss: _catalog_sources(catalog, devs, miss),
        module_arguments=inputs.module_arguments,
        group_object_trees=inputs.group_object_trees,
    )
    with zipfile.ZipFile(knxproj_out) as zf:
        z0 = next(n for n in zf.namelist() if n.endswith("/0.xml"))
        knx_ns = {"k": "http://knx.org/xml/project/23"}
        knx_gira = next(
            di
            for di in ET.fromstring(zf.read(z0)).findall(".//k:DeviceInstance", knx_ns)
            if di.get("Name") == "Gira"
        )
        knx_mods = [
            (
                m.get("Id"),
                m.get("RefId"),
                m.get("RepeatIndex"),
                [
                    (a.get("RefId"), a.get("Value"))
                    for a in m.findall("k:Arguments/k:Argument", knx_ns)
                ],
            )
            for m in knx_gira.findall("k:ModuleInstances/k:ModuleInstance", knx_ns)
        ]

    # Run the ProjectStore export through the browser UI's select_folder -> saved -> ZIP path.
    web_files = tmp_path / "web_files"
    hub = WebHub(web_files)
    monkeypatch.setattr(web, "active_hub", hub)
    monkeypatch.setattr(dialogs, "_remember_download", lambda *_args: None)
    app = _StoreApp(project)

    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        _receive_until(socket, _is_event("control"))
        client.get("/")

        dialog = file_dialogs.select_folder("Select store", "", offer_download=True)
        assert isinstance(dialog, WebDialog)
        dialog.answer({"ok": True, "name": "ProjectStore", "download": True})
        store = Path(dialog.result())

        app.run_store_export(store)
        app._log.error.assert_not_called()
        app._show_export_failure.assert_not_called()
        app._show_ets_result.assert_called_once()

        hub.go_to("done")
        downloads: dict[str, bytes] = {}
        for msg in _receive_until(socket, _is_event("go")):
            if _is_event("download")(msg):
                ev = _event(msg)
                resp = client.get(f"/{ev['url']}")
                assert resp.status_code == 200
                downloads[ev["name"]] = resp.content

    assert list(downloads) == ["ProjectStore.zip"]
    assert project.pid is not None
    pid = project.pid
    with zipfile.ZipFile(io.BytesIO(downloads["ProjectStore.zip"])) as zf:
        names = set(zf.namelist())
        prefix = f"ProjectStore/{pid}/"

        # 1. Core store files, .store descriptors, sidecars and empty layout folders.
        assert f"{prefix}storeVersion" in names
        assert f"{prefix}{pid}.store" in names
        assert f"{prefix}M-0002/M-0002.store" in names
        assert f"{prefix}M-0008/M-0008.store" in names
        assert f"{prefix}M-0002.signature" not in names
        for empty_dir in ("BinaryData/", "UserFiles/", "AddinData/"):
            assert f"{prefix}{empty_dir}" in names

        # 2. Same-manufacturer merge + ETS 6 schema healing.
        abb_hw = zf.read(f"{prefix}M-0002/Hardware.xml").decode("utf-8-sig")
        assert "M-0002_H-2CDG.20110.20121.20R0011-1_HP-A066-14-550B" in abb_hw
        assert _SECOND_ABB_HP in abb_hw
        assert _SECOND_ABB_PROD in abb_hw
        assert "http://knx.org/xml/project/23" in abb_hw

        abb_app_xml = zf.read(f"{prefix}M-0002/{_SECOND_ABB_APP}.xml").decode(
            "utf-8-sig"
        )
        assert "http://knx.org/xml/project/23" in abb_app_xml
        assert "<TypeNone/>" in abb_app_xml
        assert 'ObjectSize="LegacyVarData"' in abb_app_xml

        # 3. Gira module instances match the .knxproj export (RefId, RepeatIndex, Arguments).
        area2 = zf.read(f"{prefix}{pid}-0_A-2")
        proj_info = ET.fromstring(zf.read(f"{prefix}P").decode("utf-8-sig")).find(
            "ProjInfo"
        )
        assert proj_info is not None
        mask = project_mask(proj_info.get("Guid", ""), pid)
        assert zf.read(f"{prefix}{pid}-0_A-2.ets5hash").decode("ascii") == ets5hash(
            area2, mask
        )
        store_gira = next(
            di
            for di in ET.fromstring(area2.decode("utf-8-sig")).findall(".//DI")
            if di.get("Name") == "Gira"
        )
        store_mods = [
            (
                m.get("Id"),
                m.get("RefId"),
                m.get("RepeatIndex"),
                [
                    (a.get("RefId"), a.get("Value"))
                    for a in m.findall("Arguments/Argument")
                ],
            )
            for m in store_gira.findall("ModInsts/ModInst")
        ]
        assert store_mods == knx_mods
        assert len(store_mods) == 2
        assert all(m[1] and "_M-" in m[1] and m[2] and m[3] for m in store_mods)


def _catalog_sources(catalog: CatalogService, devs: object, miss: object) -> object:
    from xknxeditor.app.plugins.project.knxproj_manufacturer import (
        collect_manufacturer_bundle,
    )

    refs = {
        d.hardware2program or d.product  # type: ignore[attr-defined]
        for d in devs  # type: ignore[attr-defined]
    } - {""}
    bundle = collect_manufacturer_bundle(refs, catalog, miss)  # type: ignore[arg-type]
    return bundle.extra_files, bundle.master_xml, bundle.has_product_members


@pytest.mark.parametrize("bundle_fails", [False, True])
def test_store_export_fails_loudly_when_product_data_is_missing(
    project_env: tuple[ProjectService, CatalogService, Path],
    monkeypatch: pytest.MonkeyPatch,
    bundle_fails: bool,
) -> None:
    """When a device's product data is absent (or collecting the manufacturer bundle fails and
    nothing stored covers it), the ProjectStore export must refuse to write/download a broken
    store and show the export failure dialog."""
    project, catalog, tmp_path = project_env
    gira_path = (
        knxproj_fixture().parents[3]
        / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
    )
    catalog.import_knxprod(gira_path)
    gira_prod = next(p for p in catalog.get_products() if p.application_id == _GIRA_APP)
    gira_app = catalog.get_application(_GIRA_APP)
    assert gira_app is not None and gira_prod.hardware2program_ref_id is not None

    project.new(tmp_path / "missing.xknx")
    project.add_device(
        gira_prod.product_ref_id, gira_prod.hardware2program_ref_id, "Gira", gira_app
    )
    # Neither stored in the project nor returned by the catalog bundle.
    if bundle_fails:
        monkeypatch.setattr(
            export_snapshot,
            "collect_manufacturer_bundle",
            MagicMock(side_effect=OSError("archive unreadable")),
        )
    else:
        monkeypatch.setattr(
            export_snapshot,
            "collect_manufacturer_bundle",
            lambda *_args, **_kwargs: SimpleNamespace(extra_files={}),
        )

    web_files = tmp_path / "web_files"
    hub = WebHub(web_files)
    monkeypatch.setattr(web, "active_hub", hub)
    monkeypatch.setattr(dialogs, "_remember_download", lambda *_args: None)
    app = _StoreApp(project)

    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        _receive_until(socket, _is_event("control"))
        client.get("/")

        dialog = file_dialogs.select_folder("Select store", "", offer_download=True)
        assert isinstance(dialog, WebDialog)
        dialog.answer({"ok": True, "name": "ProjectStore", "download": True})
        store = Path(dialog.result())

        app.run_store_export(store)

        hub.go_to("done")
        downloaded = [
            _event(msg)["name"]
            for msg in _receive_until(socket, _is_event("go"))
            if _is_event("download")(msg)
        ]

    assert downloaded == []
    assert project.pid is not None
    assert not (store / project.pid).exists()
    app._log.error.assert_called_once()
    app._show_export_failure.assert_called_once()
    args, kwargs = app._show_export_failure.call_args
    assert "heading" not in kwargs
    assert args[1].startswith(S.PROJECTSTORE_MISSING.split("{references}")[0])
    assert gira_prod.hardware2program_ref_id in args[1]


def test_store_export_warns_when_project_has_no_lines_and_devices_are_unassigned(
    project_env: tuple[ProjectService, CatalogService, Path],
) -> None:
    """When a project has no lines, add_device puts devices on no line. Exporting to ProjectStore
    still writes the store and tells the user how many devices are missing in ETS."""
    project, catalog, tmp_path = project_env
    gira_path = (
        knxproj_fixture().parents[3]
        / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
    )
    catalog.import_knxprod(gira_path)
    gira_prod = next(p for p in catalog.get_products() if p.application_id == _GIRA_APP)
    gira_app = catalog.get_application(_GIRA_APP)
    assert gira_app is not None and gira_prod.hardware2program_ref_id is not None

    project.new(tmp_path / "no_lines.xknx")
    # Remove all areas/lines so add_device places the device on no line.
    assert project._pid is not None
    for area in list(project._svc.topology(project._pid, 0).areas):
        for line in list(area.lines):
            project.remove_line(line.id)
        project.remove_area(area.id)
    project.add_device(
        gira_prod.product_ref_id, gira_prod.hardware2program_ref_id, "Gira", gira_app
    )

    store = tmp_path / "store"
    app = _StoreApp(project)
    app.run_store_export(store)

    assert project.pid is not None
    assert (store / project.pid / f"{project.pid}.store").is_file()
    app._show_export_failure.assert_not_called()
    app._show_ets_result.assert_called_once()
    message = app._show_ets_result.call_args.args[0]
    assert S.PROJECTSTORE_UNASSIGNED_OMITTED(1).format(count=1) in message
    assert S.MYKNX_DONGLE_COPY.format(folder=project.pid) in message


def test_store_export_warns_when_some_devices_are_on_line_and_some_on_none(
    project_env: tuple[ProjectService, CatalogService, Path],
) -> None:
    """When some devices are on a line and others are on no line (both loose editor devices and
    imported unassigned_devices_xml), the on-line devices are exported and the user is told the
    exact omitted count."""
    from sqlalchemy.orm import Session

    from xknxeditor.proj.db import make_engine, url_for
    from xknxeditor.proj.models import Installation

    project, catalog, tmp_path = project_env
    gira_path = (
        knxproj_fixture().parents[3]
        / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
    )
    catalog.import_knxprod(gira_path)
    gira_prod = next(p for p in catalog.get_products() if p.application_id == _GIRA_APP)
    gira_app = catalog.get_application(_GIRA_APP)
    assert gira_app is not None and gira_prod.hardware2program_ref_id is not None

    path = tmp_path / "mixed.xknx"
    project.new(path)
    project.add_device(
        gira_prod.product_ref_id,
        gira_prod.hardware2program_ref_id,
        "On Line",
        gira_app,
    )
    project.add_device(
        gira_prod.product_ref_id,
        gira_prod.hardware2program_ref_id,
        "No Line",
        gira_app,
        unassigned=True,
    )
    # Also add one imported unassigned XML entry to confirm both sources are counted.
    project.close()
    engine = make_engine(url_for(path))
    with Session(engine) as session:
        inst = session.query(Installation).one()
        inst.unassigned_devices_xml = ['<DeviceInstance Id="P-0001-0_DI-99" />']
        session.commit()
    engine.dispose()
    project.open(path)

    store = tmp_path / "store"
    app = _StoreApp(project)
    app.run_store_export(store)

    assert project.pid is not None
    area2 = (store / project.pid / f"{project.pid}-0_A-2").read_bytes()
    dis = ET.fromstring(area2.decode("utf-8-sig")).findall(".//DI")
    assert [d.get("Name") for d in dis] == ["On Line"]
    app._show_export_failure.assert_not_called()
    app._show_ets_result.assert_called_once()
    message = app._show_ets_result.call_args.args[0]
    assert S.PROJECTSTORE_UNASSIGNED_OMITTED(2).format(count=2) in message
    assert S.MYKNX_DONGLE_COPY.format(folder=project.pid) in message


def test_the_result_names_again_what_is_left_out(
    project_env: tuple[ProjectService, CatalogService, Path],
) -> None:
    project, _catalog, tmp_path = project_env
    project.new(tmp_path / "trades.xknx")
    project.create_trade(None, "Lighting")
    app = _StoreApp(project)
    app.run_store_export(tmp_path / "store")
    message = app._show_ets_result.call_args.args[0]
    assert S.PROJECTSTORE_LEFT_OUT_DONE in message
    assert "- Trades (1)" in message
    # The log has the kinds and numbers too.
    assert app._log.info.call_args.kwargs["left_out"] == "trades=1"


def test_the_result_of_a_project_without_any_of_it_has_no_notice(
    project_env: tuple[ProjectService, CatalogService, Path],
) -> None:
    project, _catalog, tmp_path = project_env
    project.new(tmp_path / "plain.xknx")
    assert project.left_out_of_store() == []
    app = _StoreApp(project)
    app.run_store_export(tmp_path / "store")
    assert S.PROJECTSTORE_LEFT_OUT_DONE not in app._show_ets_result.call_args.args[0]
    app._log.warning.assert_not_called()


def test_no_open_project_leaves_nothing_out(
    project_env: tuple[ProjectService, CatalogService, Path],
) -> None:
    assert project_env[0].left_out_of_store() == []
