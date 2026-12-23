"""What can be wrong with a fixed IP address: values that are never right are refused when they are
set, whatever else is wrong can be stored and is told, so that it can be put right step by step."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.ip_settings import (
    IpFault,
    IpSettingsError,
    address_fault,
    fixed_address_faults,
    is_subnet_mask,
)
from xknxeditor.proj.models import Device


def _project(tmp_path: Path) -> tuple[ProjectService, str, int]:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    segment = next(ln for ln in area.lines if ln.address == 1).segments[0].id
    return svc, pid, svc.add_device(pid, segment, "P-1", address=5)


def _device(svc: ProjectService, pid: str, device: int) -> Device:
    found = svc._state(pid).session.get(Device, device)  # type: ignore[attr-defined]
    assert found is not None
    return found


@pytest.mark.parametrize(
    ("address", "fault"),
    [
        ("192.168.1.10", None),
        ("169.254.7.9", None),  # AutoIP
        ("223.255.255.254", None),
        ("0.0.0.0", IpFault.UNSPECIFIED),
        ("0.0.0.1", IpFault.UNSPECIFIED),  # "1", an address not typed to its end
        ("127.0.0.1", IpFault.LOOPBACK),
        ("224.0.23.12", IpFault.MULTICAST),
        ("239.255.255.255", IpFault.MULTICAST),
        ("255.255.255.255", IpFault.BROADCAST),
        ("192.168.001.010", IpFault.UNREADABLE),  # a download does not write it
        ("", IpFault.UNREADABLE),
        ("::1", IpFault.UNREADABLE),
    ],
)
def test_addresses_no_device_can_have(address: str, fault: IpFault | None) -> None:
    assert address_fault(address) is fault


@pytest.mark.parametrize(
    "mask",
    ["255.255.255.0", "255.255.254.0", "255.0.0.0", "128.0.0.0", "255.255.255.254"],
)
def test_subnet_masks(mask: str) -> None:
    assert is_subnet_mask(mask)


@pytest.mark.parametrize(
    "mask",
    ["1.2.3.4", "255.0.255.0", "0.0.0.255", "0.0.0.0", "255.255.255.255", "24", ""],
)
def test_no_subnet_masks(mask: str) -> None:
    assert not is_subnet_mask(mask)


def _fixed(
    address: str | None = "192.168.1.10",
    mask: str | None = "255.255.255.0",
    gateway: str | None = None,
) -> dict[str, str]:
    values = {"IPAddress": address, "SubnetMask": mask, "DefaultGateway": gateway}
    return {"Assign": "Fixed"} | {k: v for k, v in values.items() if v is not None}


@pytest.mark.parametrize(
    ("config", "faults"),
    [
        (_fixed(), []),
        (_fixed(gateway="192.168.1.1"), []),
        # Both spellings of "no default gateway".
        (_fixed(gateway="0.0.0.0"), []),
        (_fixed(gateway="255.255.255.255"), []),
        (_fixed(None, None), [IpFault.NO_ADDRESS, IpFault.NO_MASK]),
        (_fixed(None), [IpFault.NO_ADDRESS]),
        (_fixed(mask=None), [IpFault.NO_MASK]),
        (_fixed("224.0.23.12"), [IpFault.MULTICAST]),
        (_fixed(mask="1.2.3.4"), [IpFault.INVALID_MASK]),
        (_fixed("127.0.0.1", "1.2.3.4"), [IpFault.LOOPBACK, IpFault.INVALID_MASK]),
        (_fixed("192.168.1.0"), [IpFault.NETWORK_ADDRESS]),
        (_fixed("192.168.1.255"), [IpFault.NETWORK_BROADCAST]),
        # The last octet alone does not tell.
        (_fixed("192.168.1.255", "255.255.254.0"), [IpFault.NETWORK_BROADCAST]),
        (_fixed("192.168.0.255", "255.255.254.0"), []),
        (_fixed("192.168.1.128", "255.255.255.128"), [IpFault.NETWORK_ADDRESS]),
        # A network of two addresses has neither (RFC 3021).
        (_fixed("192.168.1.0", "255.255.255.254"), []),
        (_fixed(gateway="192.168.2.1"), [IpFault.GATEWAY_OUTSIDE]),
        (_fixed(gateway="224.0.0.1"), [IpFault.GATEWAY_OUTSIDE]),
        (_fixed(gateway="no"), [IpFault.GATEWAY_OUTSIDE]),
        # Without a network of its own there is nothing to compare the gateway with.
        (_fixed(mask=None, gateway="10.0.0.1"), [IpFault.NO_MASK]),
        (_fixed("224.0.23.12", gateway="10.0.0.1"), [IpFault.MULTICAST]),
    ],
)
def test_what_is_wrong_with_a_fixed_address(
    config: dict[str, str], faults: list[IpFault]
) -> None:
    assert fixed_address_faults(config) == faults


@pytest.mark.parametrize(
    ("change", "fault", "value"),
    [
        ({"ip_address": "224.0.23.12"}, IpFault.MULTICAST, "224.0.23.12"),
        ({"ip_address": "127.1"}, IpFault.LOOPBACK, "127.0.0.1"),
        ({"ip_address": "255.255.255.255"}, IpFault.BROADCAST, "255.255.255.255"),
        ({"ip_address": "0.0.0.0"}, IpFault.UNSPECIFIED, "0.0.0.0"),
        ({"subnet_mask": "1.2.3.4"}, IpFault.INVALID_MASK, "1.2.3.4"),
        ({"subnet_mask": "0.0.0.0"}, IpFault.INVALID_MASK, "0.0.0.0"),
        ({"default_gateway": "239.0.0.1"}, IpFault.MULTICAST, "239.0.0.1"),
        ({"default_gateway": "127.0.0.1"}, IpFault.LOOPBACK, "127.0.0.1"),
    ],
)
def test_values_that_are_never_right_are_refused(
    tmp_path: Path, change: dict[str, str], fault: IpFault, value: str
) -> None:
    svc, pid, device = _project(tmp_path)
    svc.set_device_ip_config(pid, device, assign="Fixed", ip_address="10.0.0.7")
    before = _device(svc, pid, device).ip_config
    with pytest.raises(IpSettingsError) as refused:
        # A good value beside it is not taken either.
        svc.set_device_ip_config(pid, device, **{"ip_address": "10.0.0.8", **change})
    assert (refused.value.fault, refused.value.value) == (fault, value)
    assert _device(svc, pid, device).ip_config == before


def test_the_fields_can_be_filled_in_one_after_the_other(tmp_path: Path) -> None:
    """Each step leaves something Health reports, which only the next one puts right."""
    svc, pid, device = _project(tmp_path)
    svc.set_device_ip_config(pid, device, assign="Fixed")
    svc.set_device_ip_config(pid, device, default_gateway="192.168.0.1")
    svc.set_device_ip_config(pid, device, subnet_mask="255.255.255.0")
    # The broadcast address of this network, a usable one in the next.
    svc.set_device_ip_config(pid, device, ip_address="192.168.0.255")
    config = _device(svc, pid, device).ip_config or {}
    assert fixed_address_faults(config) == [IpFault.NETWORK_BROADCAST]
    svc.set_device_ip_config(pid, device, subnet_mask="255.255.254.0")
    assert fixed_address_faults(_device(svc, pid, device).ip_config or {}) == []
    # And the default gateway is taken out again.
    svc.set_device_ip_config(pid, device, default_gateway="0.0.0.0")


def test_an_assigned_address_can_be_cleared(tmp_path: Path) -> None:
    svc, pid, device = _project(tmp_path)
    svc.set_device_ip_config(pid, device, ip_address="10.0.0.7")
    assert svc.set_device_ip_config(pid, device, ip_address="0.0.0.0")
    # Also where the application sets the address, whatever the project says beside it.
    svc.set_device_ip_config(pid, device, assign="Fixed", ip_address="10.0.0.7")
    assert svc.set_device_ip_config(
        pid, device, ip_address="0.0.0.0", tool_managed=False
    )
    with pytest.raises(IpSettingsError):
        svc.set_device_ip_config(pid, device, assign="Auto", ip_address="224.0.0.1")


def test_a_project_with_unusable_values_can_be_corrected_field_by_field(
    tmp_path: Path,
) -> None:
    svc, pid, device = _project(tmp_path)
    stored = _device(svc, pid, device)
    stored.ip_config = _fixed("224.0.23.12", "1.2.3.4", "127.0.0.1")
    assert svc.set_device_ip_config(pid, device, ip_address="192.168.1.10")
    assert stored.ip_config == _fixed("192.168.1.10", "1.2.3.4", "127.0.0.1")
