"""Tests for :class:`ChangeDeviceApplication` ("Change Application Program")."""

from pathlib import Path

from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.service import IpSecrets

OLD = "M-0001_A-0010-01-AAAA"
NEW = "M-0001_A-0020-01-BBBB"
PRODUCT = "M-0001_H-x-1_P-1"
OLD_H2P = "M-0001_H-x-1_HP-0010-01-AAAA"
NEW_H2P = "M-0001_H-x-1_HP-0020-01-BBBB"


def _project(tmp_path: Path) -> tuple[ProjectService, str, int, int]:
    svc = ProjectService()
    pid = svc.create(
        tmp_path / "p.xknx", "P-0001", group_address_style=GroupAddressStyle.THREE_LEVEL
    )
    seg = svc.topology(pid, 0).areas[0].lines[0].segments[0].id
    device_id = svc.add_device(
        pid,
        seg,
        PRODUCT,
        address=7,
        name="Kitchen",
        hardware2program_ref_id=OLD_H2P,
        application_program_ref_id=OLD,
        parameters=[(f"{OLD}_P-1_R-1", "42")],
        com_objects=[(f"{OLD}_O-1_R-1", None)],
        module_instances=[("MD-1_M-1_MI-1", "MD-1_M-1")],
    )
    assert device_id is not None
    ga = svc.create_group_address(pid, 0, 1, "GA")
    svc.link_com_object(pid, svc.devices(pid)[0].com_objects[0].id, ga, sending=True)
    svc.set_device_commissioning(
        pid,
        device_id,
        serial_number="AAECAwQF",
        individual_address_loaded=True,
        application_program_loaded=True,
        parameters_loaded=True,
        communication_part_loaded=True,
    )
    return svc, pid, device_id, ga


def _change(svc: ProjectService, pid: str, device_id: int) -> None:
    svc.change_device_application(
        pid,
        device_id,
        hardware2program_ref_id=NEW_H2P,
        new_app_id=NEW,
        com_objects=[(f"{NEW}_O-1_R-1", None), (f"{NEW}_O-2_R-2", "CH-1")],
        module_instances=[("MD-2_M-1_MI-1", "MD-2_M-1")],
    )


def test_change_starts_from_the_new_application_defaults(tmp_path: Path) -> None:
    svc, pid, device_id, ga = _project(tmp_path)
    _change(svc, pid, device_id)

    device = svc.devices(pid)[0]
    assert device.id == device_id
    assert (device.name, device.address, device.serial_number) == (
        "Kitchen",
        7,
        "AAECAwQF",
    )
    assert device.product_ref_id == PRODUCT
    assert device.hardware2program_ref_id == NEW_H2P
    assert device.application_program_ref_id == NEW
    assert device.parameters == []
    assert [(c.ref_id, c.channel_id, c.links) for c in device.com_objects] == [
        (f"{NEW}_O-1_R-1", None, []),
        (f"{NEW}_O-2_R-2", "CH-1", []),
    ]
    assert [(m.instance_id, m.ref_id) for m in device.module_instances] == [
        ("MD-2_M-1_MI-1", "MD-2_M-1")
    ]
    assert device.individual_address_loaded
    assert not device.application_program_loaded
    assert not device.parameters_loaded
    assert not device.communication_part_loaded
    assert svc.group_address(pid, ga) is not None


def test_change_undo_restores_the_device(tmp_path: Path) -> None:
    svc, pid, device_id, ga = _project(tmp_path)
    _change(svc, pid, device_id)
    assert svc.undo(pid)

    device = svc.devices(pid)[0]
    assert device.hardware2program_ref_id == OLD_H2P
    assert device.application_program_ref_id == OLD
    assert {p.ref_id: p.value for p in device.parameters} == {f"{OLD}_P-1_R-1": "42"}
    (co,) = device.com_objects
    assert co.ref_id == f"{OLD}_O-1_R-1"
    assert [(link.group_address_id, link.is_sending) for link in co.links] == [
        (ga, True)
    ]
    assert [m.instance_id for m in device.module_instances] == ["MD-1_M-1_MI-1"]
    assert device.application_program_loaded and device.parameters_loaded

    assert svc.redo(pid)
    device = svc.devices(pid)[0]
    assert device.hardware2program_ref_id == NEW_H2P
    assert [c.ref_id for c in device.com_objects] == [
        f"{NEW}_O-1_R-1",
        f"{NEW}_O-2_R-2",
    ]
    assert not device.application_program_loaded


def test_change_undo_takes_away_what_was_calculated_since(tmp_path: Path) -> None:
    """A calculated value is stored as no undo step, with the module instances and group
    objects that follow from it."""
    svc, pid, device_id, _ga = _project(tmp_path)

    def rows() -> tuple[list[str], ...]:
        device = svc.devices(pid)[0]
        return (
            [p.ref_id for p in device.parameters],
            [m.instance_id for m in device.module_instances],
            [c.ref_id for c in device.com_objects],
            [b.name for b in device.binary_data],
        )

    before = rows()
    _change(svc, pid, device_id)
    svc.store_calculated_parameters(
        pid,
        device_id,
        [(f"{NEW}_P-3_R-3", None, "2")],
        com_object_target=[(f"{NEW}_O-3_R-3", None)],
        app_program_id=NEW,
        module_instances=[("MD-2_M-2_MI-1", "MD-2_M-2")],
        binary_data={"Calculated": b"1"},
    )
    assert rows() == (
        [f"{NEW}_P-3_R-3"],
        ["MD-2_M-1_MI-1", "MD-2_M-2_MI-1"],
        [f"{NEW}_O-3_R-3"],
        ["Calculated"],
    )
    svc.undo(pid)
    assert rows() == before


def test_update_carries_values_settings_and_links(tmp_path: Path) -> None:
    svc, pid, device_id, ga = _project(tmp_path)
    svc.change_device_application(
        pid,
        device_id,
        hardware2program_ref_id=NEW_H2P,
        new_app_id=NEW,
        com_objects=[(f"{NEW}_O-1_R-1", None), (f"{NEW}_O-2_R-2", None)],
        parameters=[(f"{NEW}_P-1_R-1", "42")],
        com_object_data=[
            {"fields": {"priority": "High"}, "links": [[ga, True]]},
            None,
        ],
    )
    device = svc.devices(pid)[0]
    assert {p.ref_id: p.value for p in device.parameters} == {f"{NEW}_P-1_R-1": "42"}
    first, second = device.com_objects
    assert first.priority == "High"
    assert [(link.group_address_id, link.is_sending) for link in first.links] == [
        (ga, True)
    ]
    assert second.links == []

    assert svc.undo(pid)
    device = svc.devices(pid)[0]
    assert [c.ref_id for c in device.com_objects] == [f"{OLD}_O-1_R-1"]
    assert {p.ref_id for p in device.parameters} == {f"{OLD}_P-1_R-1"}
    assert svc.redo(pid)
    device = svc.devices(pid)[0]
    assert [len(c.links) for c in device.com_objects] == [1, 0]


def test_commissioning_records_the_mac_address(tmp_path: Path) -> None:
    svc, pid, device_id, _ = _project(tmp_path)
    svc.set_device_commissioning(pid, device_id, mac_address="E8:F6:0A:E0:62:3D")
    assert svc.devices(pid)[0].ip_config == {"MACAddress": "E8:F6:0A:E0:62:3D"}
    assert svc.undo(pid)
    assert svc.devices(pid)[0].ip_config is None


def test_undoing_a_change_keeps_the_tool_keys(tmp_path: Path) -> None:
    svc, pid, device_id, _ga = _project(tmp_path)
    svc.set_project_password(pid, "geheim")
    svc.set_secure_commissioning(pid, device_id, True)
    _change(svc, pid, device_id)
    # A download after the change gives the device its Tool Key.
    keys = svc.device_keys(pid, device_id)
    assert keys is not None and keys.tool_key is not None
    tool_key = keys.tool_key
    svc.set_tool_key_loaded(pid, device_id, tool_key)
    assert svc.undo(pid)  # the application change
    keys = svc.device_keys(pid, device_id)
    assert keys is not None
    assert (keys.tool_key, keys.loaded_tool_key) == (tool_key, tool_key)
    svc.close(pid)


def test_an_unload_clears_what_the_device_no_longer_holds(tmp_path: Path) -> None:
    svc, pid, device_id, _ = _project(tmp_path)
    svc.set_device_commissioning(
        pid, device_id, mac_address="E8:F6:0A:E0:62:3D", ip_address="192.168.1.5"
    )
    row = svc.devices(pid)[0]
    row.extra_attributes = {"LoadedImage": "AAEC", "CheckSums": "AQ==", "Keep": "1"}
    svc.set_device_commissioning(
        pid,
        device_id,
        individual_address_loaded=False,
        clear_load_data=True,
        clear_network=True,
    )
    row = svc.devices(pid)[0]
    assert row.serial_number == ""
    assert row.ip_config == {}
    assert row.extra_attributes == {"Keep": "1"}
    assert svc.undo(pid)
    row = svc.devices(pid)[0]
    assert row.serial_number == "AAECAwQF"
    assert row.ip_config == {
        "MACAddress": "E8:F6:0A:E0:62:3D",
        "IPAddress": "192.168.1.5",
    }
    assert row.extra_attributes == {
        "LoadedImage": "AAEC",
        "CheckSums": "AQ==",
        "Keep": "1",
    }


def test_an_unload_keeps_a_fixed_ip_address(tmp_path: Path) -> None:
    svc, pid, device_id, _ = _project(tmp_path)
    svc.devices(pid)[0].ip_config = {"Assign": "Fixed", "IPAddress": "10.0.0.2"}
    svc.set_device_commissioning(pid, device_id, clear_network=True)
    assert svc.devices(pid)[0].ip_config == {"Assign": "Fixed", "IPAddress": "10.0.0.2"}


_BI_OLD, _BI_NEW = f"{OLD}_BI-1", f"{NEW}_BI-4"
_PASSWORD = "Projekt-Passwort-9"


def _change_tunnels(tmp_path: Path) -> tuple[ProjectService, str, int, IpSecrets]:
    """A secure IP device with two tunnels, changed to an application that has only the first,
    with its secrets before."""
    svc, pid, device_id, _ga = _project(tmp_path)
    svc.set_project_password(pid, _PASSWORD)
    svc.set_secure_commissioning(pid, device_id, True)
    svc.ensure_ip_secrets(pid, device_id, [_BI_OLD, f"{OLD}_BI-2"])
    before = svc.ip_secrets(pid, device_id)
    svc.change_device_application(
        pid,
        device_id,
        hardware2program_ref_id=NEW_H2P,
        new_app_id=NEW,
        com_objects=[],
        bus_interfaces={_BI_OLD: _BI_NEW},
    )
    return svc, pid, device_id, before


def _passwords(secrets: IpSecrets) -> dict[str, str | None]:
    return {b.ref_id: b.password for b in secrets.bus_interfaces}


def test_the_bus_interfaces_get_the_ids_of_the_new_application(tmp_path: Path) -> None:
    svc, pid, device_id, before = _change_tunnels(tmp_path)
    old = _passwords(before)
    after = svc.ip_secrets(pid, device_id)
    assert after.management_password == before.management_password
    assert after.device_authentication_code == before.device_authentication_code
    changed = {_BI_NEW: old[_BI_OLD], f"{OLD}_BI-2": old[f"{OLD}_BI-2"]}
    assert _passwords(after) == changed

    # The secrets of the stored step are encrypted again with a new project password.
    assert svc.undo(pid)
    assert svc.ip_secrets(pid, device_id) == before
    svc.set_project_password(pid, "Another-1")
    assert svc.redo(pid)
    assert _passwords(svc.ip_secrets(pid, device_id)) == changed
    assert svc.undo(pid)
    assert svc.ip_secrets(pid, device_id) == before
    svc.close(pid)


def test_a_bus_interface_of_the_new_application_is_not_replaced(tmp_path: Path) -> None:
    svc, pid, device_id, _before = _change_tunnels(tmp_path)
    secrets = svc.ip_secrets(pid, device_id)
    assert not svc.rename_bus_interfaces(pid, device_id, {f"{OLD}_BI-2": _BI_NEW})
    assert svc.ip_secrets(pid, device_id) == secrets
    ((found, _program, application, refs),) = svc.foreign_bus_interfaces(pid)
    assert (found, application) == (device_id, NEW)
    assert refs == svc.bus_interface_refs(pid, device_id) == [_BI_NEW, f"{OLD}_BI-2"]
    svc.close(pid)


def test_the_changed_tunnels_survive_export_and_import(tmp_path: Path) -> None:
    svc, pid, device_id, _before = _change_tunnels(tmp_path)
    secrets = svc.ip_secrets(pid, device_id)
    svc.close(pid)
    out = tmp_path / "out.knxproj"
    export_knxproj(tmp_path / "p.xknx", out, password=_PASSWORD)
    pid = import_knxproj(out, tmp_path / "again.xknx", password=_PASSWORD)
    assert svc.open(tmp_path / "again.xknx", _PASSWORD) == pid
    (device,) = svc.devices(pid)
    assert svc.ip_secrets(pid, device.id) == secrets
    svc.close(pid)
