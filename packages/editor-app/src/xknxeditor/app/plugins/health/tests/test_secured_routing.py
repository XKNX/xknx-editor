"""Health names the KNXnet/IP routers that are cut off once a download secures the routing on the
IP backbone for others."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.csv_file import separator
from xknxeditor.app.device import Device, UnloadedDevice
from xknxeditor.app.plugins.health.messages import S
from xknxeditor.app.plugins.health.service import (
    CHECK_ROUTER_WITHOUT_SECURED_ROUTING,
    Finding,
    HealthService,
    Severity,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._couplers import add, open_project, segment_of


@pytest.fixture
def project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ProjectService]:
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )
    proj = open_project(tmp_path)
    proj.set_project_password("secret")
    area = next(a for a in proj.get_areas() if a.area_number == 1)
    for line in (2, 3):
        assert proj.create_line(area.id, line, "", "MT-0") is not None
    yield proj
    proj.close()


def _device(project: ProjectService, node_id: int) -> Device:
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _add(
    project: ProjectService,
    product: str,
    line: int,
    *,
    secured: bool = False,
    address: int = 0,
) -> int:
    node = add(project, product, segment_of(project, 1, line), address=address)
    # A device that supports it is commissioned securely by default.
    device = _device(project, node)
    if project.secure_commissioning(device) is not None:
        assert project.set_secure_commissioning(device, secured)
    return node


def _findings(project: ProjectService) -> list[Finding]:
    return [
        f
        for f in HealthService(project).findings()
        if f.check == CHECK_ROUTER_WITHOUT_SECURED_ROUTING
    ]


def _cut_off(project: ProjectService) -> list[int | None]:
    return [f.device_node_id for f in _findings(project)]


def _written_key(project: ProjectService, node_id: int) -> bytes | None:
    """The backbone key a download writes to the device."""
    config = project.ip_secure_config(_device(project, node_id))
    return config.backbone_key if config is not None else None


def test_each_router_that_is_cut_off_is_named_with_what_can_be_done(
    project: ProjectService,
) -> None:
    secured = _add(project, "secure ip router", 1, secured=True)
    plain = _add(project, "secure ip router", 2)
    old = _add(project, "ip router", 3)
    assert _written_key(project, secured) is not None
    found = {f.device_node_id: f for f in _findings(project)}
    assert found.keys() == {plain, old}
    assert {f.severity for f in found.values()} == {Severity.WARNING}
    assert found[plain].message == S.HEALTH_ROUTER_NOT_SECURED.format(
        device="1.2.0  secure ip router"
    )
    assert found[old].message == S.HEALTH_ROUTER_CANNOT_BE_SECURED.format(
        device="1.3.0  ip router"
    )
    # Also in the issues of the device overview.
    overview = HealthService(project).device_findings()
    assert all(finding in overview for finding in found.values())


def test_a_router_with_only_tunnels_in_its_product_data_can_be_secured(
    project: ProjectService,
) -> None:
    _add(project, "secure ip router", 1, secured=True)
    tunnels = _add(project, "secure tunnel router", 2)
    (finding,) = _findings(project)
    assert finding.device_node_id == tunnels
    assert finding.message == S.HEALTH_ROUTER_NOT_SECURED.format(
        device="1.2.0  secure tunnel router"
    )
    assert project.set_secure_commissioning(_device(project, tunnels), True)
    assert _written_key(project, tunnels) is not None
    assert _cut_off(project) == []


def test_a_router_with_only_tunnels_in_its_product_data_cuts_others_off(
    project: ProjectService,
) -> None:
    _add(project, "secure tunnel router", 1, secured=True)
    router = _add(project, "ip router", 2)
    assert _cut_off(project) == [router]


def test_nothing_when_all_or_none_are_secured(project: ProjectService) -> None:
    first = _add(project, "secure ip router", 1)
    second = _add(project, "secure ip router", 2)
    # None, also not with a key in the project.
    project.set_backbone_security("On")
    assert project.secure_backbone() is not None
    assert _cut_off(project) == []
    for node in (first, second):
        assert project.set_secure_commissioning(_device(project, node), True)
    assert _cut_off(project) == []


def test_nothing_while_the_security_of_the_backbone_is_off(
    project: ProjectService,
) -> None:
    secured = _add(project, "secure ip router", 1, secured=True)
    router = _add(project, "ip router", 2)
    health = HealthService(project)

    def found() -> list[int | None]:
        return [
            f.device_node_id
            for f in health.findings()
            if f.check == CHECK_ROUTER_WITHOUT_SECURED_ROUTING
        ]

    for mode, written, expected in (
        (None, True, [router]),
        ("Off", False, []),
        ("On", True, [router]),
    ):
        project.set_backbone_security(mode)
        assert (_written_key(project, secured) is not None) is written
        assert found() == expected


def test_interfaces_do_not_count(project: ProjectService) -> None:
    """Neither an IP interface nor a router that is only one (not at x.y.0), secured or not."""
    _add(project, "secure ip interface", 1, secured=True, address=10)
    _add(project, "secure ip router", 1, secured=True, address=11)
    router = _add(project, "ip router", 2)
    assert _cut_off(project) == []
    _add(project, "secure ip router", 1, secured=True)
    _add(project, "ip interface", 1, address=12)
    _add(project, "secure ip interface", 1, address=13)
    _add(project, "ip router", 1, address=14)
    _add(project, "ip interface", 3)
    assert _cut_off(project) == [router]


def test_a_parked_router_does_not_count(project: ProjectService) -> None:
    secured = _add(project, "secure ip router", 1, secured=True)
    router = _add(project, "ip router", 2)
    assert _cut_off(project) == [router]
    project.park_device(secured)
    assert _cut_off(project) == []


def test_it_goes_with_the_cause_and_comes_back_with_undo(
    project: ProjectService,
) -> None:
    _add(project, "secure ip router", 1, secured=True)
    plain = _add(project, "secure ip router", 2)
    health = HealthService(project)

    def found() -> list[int | None]:
        return [
            f.device_node_id
            for f in health.findings()
            if f.check == CHECK_ROUTER_WITHOUT_SECURED_ROUTING
        ]

    assert found() == [plain]
    assert project.set_secure_commissioning(_device(project, plain), True)
    assert found() == []
    project.undo()
    assert found() == [plain]
    project.redo()
    assert found() == []


def test_it_can_be_hidden_and_is_exported(project: ProjectService) -> None:
    _add(project, "secure ip router", 1, secured=True)
    _add(project, "ip router", 2)
    health = HealthService(project)
    (finding,) = _findings(project)
    _header, row = csv.reader(
        io.StringIO(health.export_csv([finding])), delimiter=separator()
    )
    assert row[:2] == [
        S.HEALTH_SEVERITY_WARNING,
        S.CHECK_ROUTER_WITHOUT_SECURED_ROUTING,
    ]
    assert row[3:5] == [finding.message, "1.2.0 ip router"]
    health.set_checks_hidden([CHECK_ROUTER_WITHOUT_SECURED_ROUTING], True)
    assert health.hidden_checks() == {CHECK_ROUTER_WITHOUT_SECURED_ROUTING}


def test_a_secured_router_without_its_application_counts_on_neither_side(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whether its download would secure the routing is not known. One commissioned in the clear
    is cut off in any case."""
    first = _add(project, "secure ip router", 1, secured=True)
    second = _add(project, "secure ip router", 2, secured=True)
    plain = _add(project, "ip router", 3)

    def unload(*nodes: int) -> None:
        devices = [_device(project, node) for node in (first, second, plain)]
        monkeypatch.setattr(
            ProjectService,
            "devices",
            property(lambda _self: [d for d in devices if d.node_id not in nodes]),
        )
        monkeypatch.setattr(
            ProjectService,
            "unloaded_devices",
            property(
                lambda _self: [
                    UnloadedDevice(d.node_id, d.name, "", d.individual_address, None)
                    for d in devices
                    if d.node_id in nodes
                ]
            ),
        )
        # Another revision, so nothing cached is used.
        project.set_backbone_security("On")

    unload(second, plain)
    assert _cut_off(project) == [plain]
    monkeypatch.undo()
    unload(first, second)
    assert _cut_off(project) == []
