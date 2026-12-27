from __future__ import annotations

from typing import Any

from xknxeditor.app.plugins.project.service import ProjectService


def _device(proj: ProjectService) -> Any:
    return proj.devices[0]


def _join_group(proj: ProjectService, node_id: int, ga_id: int) -> None:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    obj = next(c.db_id for c in device.get_visible_com_objects() if c.db_id is not None)
    assert proj.link_com_object_to_ga(obj, ga_id) is not None


def _secure_pair(proj: ProjectService) -> tuple[int, int]:
    """Two devices commissioned securely, the second one a copy of the first."""
    first = _device(proj).node_id
    second = proj.clone_device(first)[0]
    proj.set_project_password("test")
    for node in (first, second):
        device = proj.find_device_by_node_id(node)
        assert device is not None
        proj.set_secure_commissioning(device, True)
    return first, second


def _interface(proj: ProjectService) -> tuple[int, int]:
    """A secure device whose tunnel the shared group address is assigned to, and its peer."""
    from xknxeditor.proj.models import Device, GroupAddress

    interface, peer = _secure_pair(proj)
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    _join_group(proj, peer, ga)
    core, pid = proj._svc, proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    core.set_additional_address(pid, interface, 1, 100)
    session = core._state(pid).session  # pyright: ignore[reportPrivateUsage]
    session.get_one(GroupAddress, ga).source_id = "P-1_GA-1"
    row = session.get_one(Device, interface)
    row.extra_subtrees = {
        **(row.extra_subtrees or {}),
        "BusInterfaces": '<BusInterfaces><BusInterface RefId="BI-1"><Connectors>'
        '<Connector GroupAddressRefId="GA-1" /></Connectors></BusInterface>'
        "</BusInterfaces>",
    }
    session.commit()
    context = session.info["security_context"]
    context.interface_index = lambda *_: 1
    context.interface_secure = lambda _device, _ref, stored: stored
    # The next change of the devices would put another one in its place.
    core.set_security_context = lambda *_: None
    for node in (interface, peer):
        proj.record_download(node, "full")
    return interface, peer
