"""Observed panel memory is retained without invented authoring state."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from packages.vendor.tests.rcp_recovery_support import Memory, sample
from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import current, links
from xknxeditor.app.plugins.project.tests.rcp_create_support import fresh_project
from xknxeditor.app.plugins.recover.service import RecoverService
from xknxeditor.vendor.rcp.recovery_snapshot import Snapshot
from xknxeditor.vendor.rcp.tables import Address, Association, Object, format_tables


@pytest.mark.asyncio
async def test_read_apply_report_and_undo_preserve_native_recovery(
    tmp_path, monkeypatch
):
    project, node_id = fresh_project(tmp_path, monkeypatch)
    database, image = sample()
    monkeypatch.setattr(
        rcp.PROVIDER,
        "_cache",
        lambda: SimpleNamespace(database=lambda profile: database),
    )
    image = replace(
        image,
        tables=format_tables(
            (Address(0x901), Address(9, internal=True)),
            (Association(0, 0, True), Association(1, 1, False)),
            (Object(0xD7, 0), Object(0x8F, 0)),
        ),
    )
    project.create_group_address_value(0x901)
    device = current(project, node_id)
    memory = Memory(image)
    read = await rcp.PROVIDER.read_device(memory, device)
    assert read.communication.group_addresses == [0x901]
    assert len(read.communication.links) == 1
    assert read.snapshot == read.image.write()
    before = len(project.history())
    service = SimpleNamespace(_api=SimpleNamespace(project=project))
    recovered = SimpleNamespace(native_image=None, native_data=read.snapshot)
    result = RecoverService._apply_native(service, device, recovered, device.app)
    assert result is not None
    device, slots = result
    assert slots == {}
    assert len(project.history()) == before + 1
    saved = project.device_binary_data(device, rcp.STORED_BLOB_NAME)
    assert Snapshot.read(saved).image == image
    assert links(project, node_id) == {"1 Bit": {(0x901, True)}}
    observed = project.rcp_panel(device)
    assert len(observed.objects) == 2
    # The page adds the number of its rows.
    assert observed.functions[0].channels[0].name == "Group Objects"
    assert observed.objects[0].size == "1 Bit"
    assert observed.objects[0].dpt == ""
    assert observed.objects[1].links[0].internal
    report = rcp.PROVIDER.recovery_report(device)
    assert report["functions"][0]["parameters"][0]["value"]["value"] == 7
    assert report["losses"]
    capabilities = rcp.PROVIDER.capabilities(device)
    assert capabilities.readable and not capabilities.action_editor
    assert not capabilities.preflight and not capabilities.project_file_export
    assert all(
        not p.writable for s in rcp.PROVIDER.sections(device) for p in s.parameters
    )
    with pytest.raises(ValueError):
        project.export_plugin_image(device)
    project.undo()
    assert (
        project.device_binary_data(current(project, node_id), rcp.STORED_BLOB_NAME)
        is None
    )
    project.redo()
    assert (
        project.device_binary_data(current(project, node_id), rcp.STORED_BLOB_NAME)
        == saved
    )
    project.close()
    project._catalog._service.close()


@pytest.mark.parametrize("operation", ["rename", "number", "delete"])
def test_project_address_edits_preserve_recovered_memory(
    tmp_path, monkeypatch, operation
):
    project, node_id = fresh_project(tmp_path, monkeypatch)
    try:
        _, image = sample()
        image = replace(
            image,
            tables=format_tables(
                (Address(0x901),),
                (Association(0, 0, True),),
                (Object(0xD7, 0),),
            ),
        )
        group = project.create_group_address("1/1/1", "Light")
        assert group is not None
        device = current(project, node_id)
        snapshot = Snapshot(device.app.id, image).write()
        service = SimpleNamespace(_api=SimpleNamespace(project=project))
        recovered = SimpleNamespace(native_image=None, native_data=snapshot)
        assert RecoverService._apply_native(service, device, recovered, device.app)
        before = len(project.history())
        if operation == "rename":
            project.rename_group_address(group, "Kitchen")
        elif operation == "number":
            assert project.set_group_address_address(group, "2/0/1")
        else:
            project.remove_group_address(group)
        assert len(project.history()) == before + 1
        assert (
            project.device_binary_data(current(project, node_id), rcp.STORED_BLOB_NAME)
            == snapshot
        )
        expected = (
            {}
            if operation == "delete"
            else {"1 Bit": {(0x1001 if operation == "number" else 0x901, True)}}
        )
        assert links(project, node_id) == expected
        observed = project.rcp_panel(current(project, node_id))
        assert observed.objects[0].links[0].address == 0x901
        project.undo()
        assert project.get_group_address(group).name == "Light"
        assert links(project, node_id) == {"1 Bit": {(0x901, True)}}
        project.redo()
        assert links(project, node_id) == expected
        assert (
            project.device_binary_data(current(project, node_id), rcp.STORED_BLOB_NAME)
            == snapshot
        )
    finally:
        project.close()
        project._catalog._service.close()


@pytest.mark.parametrize("destination_kind", ["archive", "store"])
def test_recovery_is_not_exported_as_a_writable_attachment(
    tmp_path, monkeypatch, destination_kind
):
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export
    from xknxeditor.proj import export_knxproj
    from xknxeditor.proj.core.project_store_serialize import write_project_store

    project, node_id = fresh_project(tmp_path, monkeypatch)
    try:
        _, image = sample()
        device = current(project, node_id)
        snapshot = Snapshot(device.app.id, image).write()
        project.persist_device_blob(device, rcp.STORED_BLOB_NAME, snapshot)
        before = len(project.history())
        target = tmp_path / "existing"
        if destination_kind == "store":
            target.mkdir()
            sentinel = target / "original.txt"
        else:
            sentinel = target
        sentinel.write_bytes(b"unchanged destination")
        with pytest.raises(ValueError) as error:
            if destination_kind == "archive":
                export_knxproj(
                    project.working_path,
                    target,
                    binary_data_transform=binary_data_for_export,
                )
            else:
                write_project_store(
                    target,
                    project._svc.project(project._pid),
                    project._svc.installations(project._pid)[0],
                    "00000000-0000-0000-0000-000000000001",
                    binary_data_transform=binary_data_for_export,
                )
        assert str(error.value) == S.RCP_RECOVERY_READ_ONLY
        assert sentinel.read_bytes() == b"unchanged destination"
        assert len(project.history()) == before
        assert (
            project.device_binary_data(current(project, node_id), rcp.STORED_BLOB_NAME)
            == snapshot
        )
    finally:
        project.close()
        project._catalog._service.close()
