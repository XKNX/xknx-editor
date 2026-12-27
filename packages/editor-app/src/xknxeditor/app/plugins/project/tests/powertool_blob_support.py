from packages.vendor.tests.powertool_fixtures import open_archive
from xknxeditor.app.plugin_providers.powertool import PROVIDER

from .powertool_support import current, native_project


def original_blob(case="matrix/01-00018-App_DimmenWippeTBA"):
    with open_archive("original-projects.zip") as archive:
        return archive.read(case + "/project.blob")


def host_blob(device="DI-12"):
    with open_archive("host-projects.zip") as archive:
        return archive.read(device + ".blob")


def stored_linked_project(
    tmp_path, monkeypatch, service=None, case="matrix/01-00001-default"
):
    project, nid = native_project(tmp_path, monkeypatch, service)
    original = original_blob(case)
    project.persist_device_blob(current(project, nid), "PT2EtsPlugin", original)
    state = PROVIDER.read(current(project, nid))
    pid = project._pid
    project._svc.set_parameters(pid, nid, list(state.parameters.items()))
    project._svc.sync_device_com_objects(
        pid, nid, [(o.reference, None) for o in state.objects]
    )
    for co in project._svc.devices(pid)[0].com_objects:
        for index in range(2):
            ga = project.create_group_address(f"1/{co.id}/{index + 1}", "Stored link")
            project._svc.link_com_object(pid, co.id, ga)
    project._refresh_device(nid)
    project._bump(structural=False)
    return project, nid, original
