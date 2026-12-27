"""The IP settings of devices with a fixed address: what would leave a device unreachable after a
download is reported, however it came into the project."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, cast

import pytest

from editor_gui.plugins.project.tests.application_change_support import _setup
from editor_gui.strings import in_locale
from xknxeditor.app.plugins.health.messages import S
from xknxeditor.app.plugins.health.service import (
    CHECK_DOWNLOAD_PENDING,
    CHECK_DUPLICATE_IP_ADDRESS,
    CHECK_GATEWAY_OUTSIDE,
    CHECK_INCOMPLETE_IP_SETTINGS,
    CHECK_INVALID_IP_ADDRESS,
    CHECK_INVALID_SUBNET_MASK,
    CHECKS,
    Finding,
    HealthService,
    Severity,
)
from xknxeditor.app.plugins.health.tests.service_support import _Device, _Project
from xknxeditor.app.plugins.project.messages import S as PS
from xknxeditor.proj.models import Device

_IP_CHECKS = (
    CHECK_INCOMPLETE_IP_SETTINGS,
    CHECK_DUPLICATE_IP_ADDRESS,
    CHECK_INVALID_IP_ADDRESS,
    CHECK_INVALID_SUBNET_MASK,
    CHECK_GATEWAY_OUTSIDE,
)


def _config(
    address: str | None = "192.168.1.10",
    mask: str | None = "255.255.255.0",
    gateway: str | None = None,
) -> dict[str, str]:
    values = {"IPAddress": address, "SubnetMask": mask, "DefaultGateway": gateway}
    return {"Assign": "Fixed"} | {k: v for k, v in values.items() if v is not None}


def _found(project: Any) -> list[Finding]:
    findings = HealthService(cast(Any, project)).findings()
    return [f for f in findings if f.check in _IP_CHECKS]


def _router(config: dict[str, str]) -> _Project:
    return _Project(devices=[_Device(1, "Router", [], "1.1.1")], fixed_ips={1: config})


_LABEL = "1.1.1  Router"


@pytest.mark.parametrize(
    ("config", "check", "message"),
    [
        (
            _config(None),
            CHECK_INCOMPLETE_IP_SETTINGS,
            S.HEALTH_IP_NO_ADDRESS.format(device=_LABEL),
        ),
        (
            _config(mask=None),
            CHECK_INCOMPLETE_IP_SETTINGS,
            S.HEALTH_IP_NO_MASK.format(device=_LABEL),
        ),
        (
            _config("224.0.23.12"),
            CHECK_INVALID_IP_ADDRESS,
            f"{_LABEL}: {PS.IP_MULTICAST.format(address='224.0.23.12')}",
        ),
        (
            _config("127.0.0.1"),
            CHECK_INVALID_IP_ADDRESS,
            f"{_LABEL}: {PS.IP_LOOPBACK.format(address='127.0.0.1')}",
        ),
        (
            _config("0.0.0.0"),
            CHECK_INVALID_IP_ADDRESS,
            f"{_LABEL}: {PS.IP_UNSPECIFIED.format(address='0.0.0.0')}",
        ),
        (
            _config("255.255.255.255"),
            CHECK_INVALID_IP_ADDRESS,
            f"{_LABEL}: {PS.IP_BROADCAST.format(address='255.255.255.255')}",
        ),
        (
            _config("192.168.001.010"),
            CHECK_INVALID_IP_ADDRESS,
            S.HEALTH_IP_UNREADABLE.format(device=_LABEL, address="192.168.001.010"),
        ),
        (
            _config("192.168.1.0"),
            CHECK_INVALID_IP_ADDRESS,
            S.HEALTH_IP_NETWORK_ADDRESS.format(
                device=_LABEL, address="192.168.1.0", mask="255.255.255.0"
            ),
        ),
        (
            _config("192.168.1.255"),
            CHECK_INVALID_IP_ADDRESS,
            S.HEALTH_IP_NETWORK_BROADCAST.format(
                device=_LABEL, address="192.168.1.255", mask="255.255.255.0"
            ),
        ),
        (
            _config(mask="1.2.3.4"),
            CHECK_INVALID_SUBNET_MASK,
            f"{_LABEL}: {PS.IP_INVALID_MASK.format(mask='1.2.3.4')}",
        ),
    ],
)
def test_what_leaves_the_device_unreachable_is_an_error(
    config: dict[str, str], check: str, message: str
) -> None:
    (found,) = _found(_router(config))
    assert (found.check, found.severity, found.device_node_id, found.message) == (
        check,
        Severity.ERROR,
        1,
        message,
    )


def test_a_gateway_outside_the_network_is_a_warning() -> None:
    """The device still answers in its own network, where KNXnet/IP mostly stays."""
    (found,) = _found(_router(_config(gateway="10.0.0.1")))
    assert found.check == CHECK_GATEWAY_OUTSIDE
    assert (found.severity, found.device_node_id) == (Severity.WARNING, 1)
    assert found.message == S.HEALTH_IP_GATEWAY_OUTSIDE.format(
        device=_LABEL,
        gateway="10.0.0.1",
        address="192.168.1.10",
        mask="255.255.255.0",
    )


def test_an_address_and_a_mask_that_are_both_missing_are_two_findings() -> None:
    assert [f.message for f in _found(_router(_config(None, None)))] == [
        S.HEALTH_IP_NO_ADDRESS.format(device=_LABEL),
        S.HEALTH_IP_NO_MASK.format(device=_LABEL),
    ]


def test_every_device_of_a_duplicate_ip_address_is_reported() -> None:
    project = _Project(
        devices=[_Device(i, f"Device {i}", [], f"1.1.{i}") for i in (1, 2, 3)],
        # Its application is missing, its address counts all the same.
        unloaded_devices=[_Device(4, "Missing product", [], "1.1.4")],
        fixed_ips={
            1: _config(),
            2: _config("192.168.1.11"),
            3: _config(mask=None),
            4: _config("192.168.1.11"),
        },
    )
    found = [f for f in _found(project) if f.check == CHECK_DUPLICATE_IP_ADDRESS]
    assert [(f.device_node_id, f.severity) for f in found] == [
        (1, Severity.ERROR),
        (2, Severity.ERROR),
        (3, Severity.ERROR),
        (4, Severity.ERROR),
    ]
    assert found[0].message == S.HEALTH_IP_DUPLICATE.format(
        device="1.1.1  Device 1", address="192.168.1.10"
    )


def test_an_address_no_device_can_have_is_no_duplicate() -> None:
    project = _Project(
        devices=[_Device(i, f"Device {i}", [], f"1.1.{i}") for i in (1, 2)],
        fixed_ips={1: _config("224.0.23.12"), 2: _config("224.0.23.12")},
    )
    assert [f.check for f in _found(project)] == [CHECK_INVALID_IP_ADDRESS] * 2


def test_usable_settings_have_no_finding() -> None:
    assert _found(_router(_config(gateway="192.168.1.1"))) == []
    assert _found(_router(_config(gateway="0.0.0.0"))) == []


def test_the_device_overview_shows_them_too() -> None:
    project = _router(_config(None))
    checks = {f.check for f in HealthService(cast(Any, project)).device_findings()}
    assert CHECK_INCOMPLETE_IP_SETTINGS in checks
    assert set(_IP_CHECKS) <= set(CHECKS)


def test_a_project_that_brings_such_values_along_names_them_once_they_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog, project, _db = _setup(tmp_path)
    (device,) = project.devices
    try:
        core, pid = project._svc, cast(str, project._pid)  # pyright: ignore[reportPrivateUsage]
        session = core._state(pid).session  # pyright: ignore[reportPrivateUsage]
        row = session.get(Device, device.node_id)
        assert row is not None
        row.ip_config = _config("224.0.23.12", "1.2.3.4") | {"Assign": "Auto"}
        session.commit()
        monkeypatch.setattr(catalog, "hardware_is_ip_enabled", lambda _ref: True)
        monkeypatch.setattr(catalog, "ip_config", lambda _ref: "Tool")
        # Obtained automatically: these values are not used.
        assert _found(project) == []
        assert project.set_ip_settings(device.node_id, assign="Fixed") is None
        assert [f.check for f in _found(project)] == [
            CHECK_INVALID_IP_ADDRESS,
            CHECK_INVALID_SUBNET_MASK,
        ]
        # Put right one field after the other.
        assert project.set_ip_settings(device.node_id, ip_address="10.0.0.7") is None
        assert [f.check for f in _found(project)] == [CHECK_INVALID_SUBNET_MASK]
        assert project.set_ip_settings(device.node_id, subnet_mask="255.0.0.0") is None
        assert _found(project) == []
        assert project.undo()
        assert [f.check for f in _found(project)] == [CHECK_INVALID_SUBNET_MASK]
    finally:
        project.close()


def test_a_missing_product_file_does_not_hide_the_other_findings(
    tmp_path: Path,
) -> None:
    """The product file tells whether the editor writes the IP settings: without it nobody
    knows, and all other checks go on."""
    catalog, project, db = _setup(tmp_path)
    (device,) = project.devices
    try:
        with sqlite3.connect(db) as con:
            con.execute("UPDATE hardware SET is_ip_enabled = 1")
            files = [
                Path(f)
                for (f,) in con.execute("SELECT knxprod_path FROM hardware_programs")
            ]
        catalog.refresh()
        assert project.set_ip_settings(device.node_id, assign="Fixed") is None
        assert [f.check for f in _found(project)] == [CHECK_INCOMPLETE_IP_SETTINGS] * 2
        for file in set(files):
            assert file.is_relative_to(tmp_path)
            file.unlink()
        project._bump(structural=False)  # pyright: ignore[reportPrivateUsage]
        health = HealthService(project)
        assert _found(project) == []
        assert CHECK_DOWNLOAD_PENDING in {f.check for f in health.findings()}
        assert CHECK_DOWNLOAD_PENDING in {f.check for f in health.device_findings()}
    finally:
        project.close()


def test_the_reason_follows_the_device_as_the_language_writes_it() -> None:
    with in_locale("fr"):
        (found,) = _found(_router(_config("224.0.23.12")))
        prefix = S.HEALTH_IP_NO_MASK.format(device=_LABEL).split("masque")[0]
        assert found.message == prefix + PS.IP_MULTICAST.format(address="224.0.23.12")
