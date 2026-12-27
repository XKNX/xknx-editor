from packages.vendor.tests.powertool_fixtures import open_archive
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import parse_application_xml, parse_hardware_xml


def generic_project(tmp_path, monkeypatch, powerline=False, service=None):
    with open_archive("all-profile-products.zip") as archive:
        if powerline:
            prefix = "host/M-0007/"
            ids = [
                next(
                    n
                    for n in archive.namelist()
                    if n.startswith(prefix + "M-0007_A-6128-" + v)
                )
                for v in ("90-", "A0-")
            ]
        else:
            prefix = "smarttouch/M-0007/"
            hw = parse_hardware_xml(archive.read(prefix + "Hardware.xml"))
            program = next(
                p for p in hw.programs.values() if len(p.application_ref_ids) == 2
            )
            ids = [prefix + i + ".xml" for i in program.application_ref_ids]
        apps = [parse_application_xml(archive.read(i), "M-0007")[0] for i in ids]
    project = service or ProjectService(
        CatalogService(tmp_path / "catalog.xknxcatalog")
    )
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(
        project, "_second_application_source", lambda _: lambda: apps[1]
    )
    monkeypatch.setattr(project, "_resolve_app", lambda *a: apps[0])
    monkeypatch.setattr(project, "_application_source", lambda *a: None)
    node = project.add_device("P-1", "HP-1", "Panel", apps[0])
    assert node is not None
    return project, node
