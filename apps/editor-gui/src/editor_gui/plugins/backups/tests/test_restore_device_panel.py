"""Restoring one device of a backup that keeps its group addresses in the data of its plug-in."""

# pyright: reportPrivateUsage=false, reportUnknownMemberType=false, reportUnknownVariableType=false

from __future__ import annotations

from pathlib import Path

import pytest

from editor_gui.plugins.logger import LogService
from editor_gui.plugins.project.tests.rcp_groups_support import configured
from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
from xknxeditor.app.plugins.backups.service import BackupService
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.base import Logger


@pytest.mark.parametrize("deleted", [False, True])
def test_a_panel_gets_its_data_back_without_deleted_group_addresses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, deleted: bool
) -> None:
    with configured(tmp_path, monkeypatch) as (project, node_id, group):
        backups = BackupService(
            project, project.catalog.io_lock, Logger(LogService(), "backups")
        )
        backups.set_settings(BackupSettings(folder=str(tmp_path / "backups")))

        def data() -> bytes:
            return project._binary_entries(node_id)[rcp.STORED_BLOB_NAME].data

        original = data()
        backup = backups.create().future.result(timeout=60)
        assert backup is not None
        # Deleting a group address takes it out of the panel's data as well.
        project.remove_group_address(group)
        without = data()
        assert without != original
        assert project.plugin_data(node_id).groups == {}
        if not deleted:
            assert project.create_group_address("1/1/1", "Light") is not None

        with backups.unpacked(backup) as unpacked:
            restored = backups.restore_device(unpacked, node_id)

        assert restored.not_restored == ()
        assert [link.group_address for link in restored.left_out_links] == (
            ["1/1/1"] if deleted else []
        )
        groups = set(project.plugin_data(node_id).groups.values())
        assert groups == (set() if deleted else {(1 << 11) + (1 << 8) + 1})
        assert (data() == original) is not deleted
        # What the links are in the data and in the project: a download refuses others.
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        found = rcp.PROVIDER.read(device)
        assert found is not None
        # The configuration is compiled from the data, so it is loaded as a whole.
        row = project._svc.device_row(project.pid, node_id)
        assert not row.application_program_loaded
        backups.wait_idle(30)
