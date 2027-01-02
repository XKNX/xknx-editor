from dataclasses import replace

import pytest

from packages.vendor.tests.powertool_fixtures import open_archive
from xknxeditor.app.plugin_providers.powertool import PROVIDER
from xknxeditor.vendor.powertool.model import ChannelConfig, default_config
from xknxeditor.vendor.powertool.project_writer import write_project_blob

from .powertool_support import current, native_project


def original_blob(case="matrix/01-00018-App_DimmenWippeTBA"):
    with open_archive("original-projects.zip") as archive:
        return archive.read(case + "/project.blob")


def host_blob(device="DI-12"):
    with open_archive("host-projects.zip") as archive:
        return archive.read(device + ".blob")


def written_blob(function="switch_rocker"):
    """A blob of the variant 01 that the editor's writer builds, its first channel with
    ``function``: for how the editor handles a stored blob, not for the original's bytes."""
    config = default_config("01")
    channels = (ChannelConfig(function), *config.channels[1:])
    return write_project_blob(None, replace(config, channels=channels))


def stored_blob_cases(case="matrix/01-00001-default"):
    """Run a test with a blob the editor writes and with the original's ``case``, which
    omits the defaults; the second is skipped without the local archives."""
    return pytest.mark.parametrize("case", [None, case], ids=["written", "original"])


def stored_linked_project(
    tmp_path, monkeypatch, service=None, case=None, function="switch_rocker"
):
    """A device with a stored blob and two links per group object. The blob is the
    original's ``case`` when given, else one the editor writes (see :func:`written_blob`)."""
    project, nid = native_project(tmp_path, monkeypatch, service)
    original = original_blob(case) if case else written_blob(function)
    project.persist_device_blob(current(project, nid), "PT2EtsPlugin", original)
    state = PROVIDER.read(current(project, nid))
    pid = project._pid
    project._svc.set_parameters(pid, nid, list(state.parameters.items()))
    project._svc.sync_device_com_objects(
        pid, nid, [(o.reference, None) for o in state.objects]
    )
    for n, co in enumerate(project._svc.devices(pid)[0].com_objects, start=1):
        for index in range(2):
            ga = project.create_group_address(f"2/{index}/{n}", "Stored link")
            assert ga is not None
            project._svc.link_com_object(pid, co.id, ga)
    project._refresh_device(nid)
    project._bump(structural=False)
    return project, nid, original
