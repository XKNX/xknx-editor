from packages.vendor.tests.powertool_fixtures import open_archive
from xknxeditor.app.plugin_providers.powertool import PROVIDER
from xknxeditor.vendor.powertool import ChannelConfig, PowerToolConfig
from xknxeditor.vendor.powertool.project_writer import write_project_blob

from .powertool_support import current, native_project


def flag_project(tmp_path, monkeypatch, sample, resolved, service=None):
    project, nid = native_project(tmp_path, monkeypatch, service=service, variant="02")
    if sample:
        with open_archive("reported-samples.zip") as archive:
            data = archive.read(sample + ".dat")
    else:
        config = PowerToolConfig(
            "02",
            (
                ChannelConfig("short_long_button"),
                ChannelConfig("short_long_button"),
                ChannelConfig("blind_rocker"),
                ChannelConfig("inactive"),
            ),
            object_flags={
                "channel_0/short_long_button/object_1": 71,
                "channel_1/short_long_button/object_0": 71,
            },
        )
        data = write_project_blob(None, config)
    project.persist_device_blob(current(project, nid), "PT2EtsPlugin", data)
    state = PROVIDER.read(current(project, nid))
    project._svc.set_parameters(project._pid, nid, list(state.parameters.items()))
    project._svc.sync_device_com_objects(
        project._pid, nid, [(o.reference, None) for o in state.objects]
    )
    rows = project._svc.devices(project._pid)[0].com_objects
    assert len(rows) == 6
    for index, row in enumerate(rows):
        row.read_flag = row.read_flag_override = False
        for flag in ("communication", "write", "transmit", "update", "read_on_init"):
            value = flag in ("communication", "transmit") or (
                flag in ("write", "update") and index < 4
            )
            setattr(row, flag + "_flag", value)
            setattr(row, flag + "_flag_override", value)
            if index in (1, 2):
                setattr(row, flag + "_flag_override", None)
                if not resolved:
                    setattr(row, flag + "_flag", None)
        ga = project.create_group_address(f"1/0/{index + 1}", "Linked object")
        project._svc.link_com_object(project._pid, row.id, ga, sending=True)
    project._refresh_device(nid)
    project._bump(structural=False)
    return project, nid, data
