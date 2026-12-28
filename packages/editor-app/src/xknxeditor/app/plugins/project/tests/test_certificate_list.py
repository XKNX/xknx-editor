"""Project Info reads the certificates once per revision."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import event

from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.com_object_edit_reads_support import (
    _wait_for_product_data,
)
from xknxeditor.proj.core.fdsk import Fdsk

_SERIAL = bytes.fromhex("00fa12345678")
_OTHER = bytes.fromhex("00fa87654321")


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, project, _ = _project_with_device(tmp_path)
    project.set_project_password("test")
    yield project
    project.close()


@pytest.mark.parametrize("with_certificates", [False, True])
def test_certificate_reads_per_revision(
    proj: ProjectService, with_certificates: bool
) -> None:
    proj.clone_device(proj.devices[0].node_id, count=5)
    assert len(proj.devices) == 6
    if with_certificates:
        for device, serial in zip(proj.devices[:2], (_SERIAL, _OTHER), strict=True):
            proj.add_device_certificate(Fdsk(serial, bytes(range(16))).label)
            proj.set_device_commissioning(
                device.node_id, serial_number=serial_to_project(serial)
            )
    _wait_for_product_data(proj)
    proj.set_project_name("Renamed")
    assert proj.pid is not None
    engine = proj._svc._state(proj.pid).engine
    reads = 0

    def count(*args: object) -> None:
        nonlocal reads
        reads += 1

    event.listen(engine, "before_cursor_execute", count)
    try:
        certificates = proj.device_certificate_list()
        assert len(certificates) == (2 if with_certificates else 0)
        assert reads <= (2 if with_certificates else 1)
        reads = 0
        assert proj.device_certificate_list() == certificates
        assert reads == 0
    finally:
        event.remove(engine, "before_cursor_execute", count)


def test_certificate_owners_follow_edits(proj: ProjectService) -> None:
    first = proj.devices[0].node_id
    (second,) = proj.clone_device(first)
    for serial in (_OTHER, _SERIAL):
        proj.add_device_certificate(Fdsk(serial, bytes(range(16))).label)
    assert proj.device_certificate_list() == [(_OTHER, ""), (_SERIAL, "")]
    for node in (first, second):
        proj.set_device_commissioning(node, serial_number=serial_to_project(_SERIAL))
    assert proj.device_certificate_list()[1][1].startswith("1.1.2 ")
    proj.set_device_name(second, proj.devices[1].name, "Hall")
    both = [(_OTHER, ""), (_SERIAL, "1.1.2 Hall")]
    assert proj.device_certificate_list() == both
    assert proj.set_device_individual_address(first, "1.1.1", "1.1.3")
    assert proj.device_certificate_list()[1] == (_SERIAL, "1.1.3 Button")
    assert proj.undo() and proj.device_certificate_list() == both
    proj.remove_device(second)
    assert proj.device_certificate_list() == [(_OTHER, ""), (_SERIAL, "1.1.1 Button")]
    assert proj.undo() and proj.device_certificate_list() == both
    assert proj.redo()
    proj.remove_device(first)
    assert proj.device_certificate_list() == [(_OTHER, ""), (_SERIAL, "")]


def test_certificate_list_after_restore_and_switch(
    proj: ProjectService, tmp_path: Path
) -> None:
    proj.add_device_certificate(Fdsk(_SERIAL, bytes(range(16))).label)
    backup = tmp_path / "backup.xknx"
    proj.copy_to(backup)
    proj.remove_device_certificate(_SERIAL)
    assert proj.device_certificate_list() == []
    proj.replace_with(backup, "test")
    assert proj.device_certificate_list() == [(_SERIAL, "")]
    proj.new(tmp_path / "other.xknx")
    assert proj.device_certificate_list() == []
