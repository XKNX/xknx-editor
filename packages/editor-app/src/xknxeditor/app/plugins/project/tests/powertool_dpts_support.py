from xknxeditor.app.plugin_providers.powertool import PROVIDER
from xknxeditor.vendor.powertool import ChannelConfig, PowerToolConfig
from xknxeditor.vendor.powertool.project_writer import write_project_blob

from .powertool_support import current, native_project


def stored_project(
    tmp_path, monkeypatch, function="dim_rocker", values=None, service=None
):
    project, nid = native_project(tmp_path, monkeypatch, service, variant="02")
    config = PowerToolConfig(
        "02",
        (ChannelConfig(function, values or {}),) + (ChannelConfig("inactive"),) * 3,
    )
    original = write_project_blob(None, config)
    project.persist_device_blob(current(project, nid), "PT2EtsPlugin", original)
    state = PROVIDER.read(current(project, nid))
    project._svc.set_parameters(project._pid, nid, list(state.parameters.items()))
    project._svc.sync_device_com_objects(
        project._pid, nid, [(o.reference, None) for o in state.objects]
    )
    for row in project._svc.devices(project._pid)[0].com_objects:
        ga = project.create_group_address(f"1/0/{row.id}", "Linked object")
        project._svc.link_com_object(project._pid, row.id, ga, sending=True)
    project._refresh_device(nid)
    project._bump(structural=False)
    return project, nid, original
