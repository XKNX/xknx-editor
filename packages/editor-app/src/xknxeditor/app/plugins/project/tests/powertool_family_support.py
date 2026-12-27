from packages.vendor.tests.powertool_fixtures import open_archive
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.powertool.family_codec import PROFILES

from .powertool_blob_support import host_blob
from .powertool_support import current

CASES = [
    ("DI-3", "ObjektRTR"),
    ("DI-4", "PraesenzStandard"),
    ("DI-5", "PraesenzKomfort"),
    ("DI-11", "ObjektRTRunified"),
    ("DI-12", "SoloRTR3"),
    ("DI-13", "SoloRTR3oBE"),
]


def family_project(tmp_path, monkeypatch, case, profile, service=None):
    number, main, pei, _ = PROFILES[profile]
    with open_archive("host-products.zip") as archive:
        apps = [
            parse_application_xml(
                archive.read(
                    next(
                        n
                        for n in archive.namelist()
                        if n.startswith(f"M-0007/M-0007_A-{number:04X}-{version:02X}-")
                    )
                ),
                "M-0007",
            )[0]
            for version in (main, pei)
        ]
    project = service or ProjectService(
        CatalogService(tmp_path / "catalog.xknxcatalog")
    )
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(
        project, "_second_application_source", lambda _: lambda: apps[1]
    )
    monkeypatch.setattr(project, "_resolve_app", lambda *args: apps[0])
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", profile, apps[0])
    assert node_id is not None
    project.persist_device_blob(
        current(project, node_id), "PT2EtsPlugin", host_blob(case)
    )
    return project, node_id
