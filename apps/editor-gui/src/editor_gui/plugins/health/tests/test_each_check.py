"""Each check on a real project: silent, then speaking after one change, silent again once the
cause is put right, and back with undo. The window, the export and MCP give the same findings, and
a click in the window leads to the element named."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _data
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui.plugins.cockpit.service import CockpitService
from editor_gui.plugins.health.strings import S
from editor_gui.plugins.health.tests.editor_support import (
    Editor,
    Target,
    editor,
)
from editor_gui.plugins.project.tests.device_resolution_support import _open
from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.health.service import (
    CHECK_BUS_CURRENT,
    CHECK_COUPLER_WITHOUT_FILTER_TABLE,
    CHECK_DOWNLOAD_PENDING,
    CHECK_DUPLICATE_ADDRESS,
    CHECK_DUPLICATE_GROUP_ADDRESS,
    CHECK_DUPLICATE_IP_ADDRESS,
    CHECK_GATEWAY_OUTSIDE,
    CHECK_GROUP_TABLES_TOO_SMALL,
    CHECK_INCOMPLETE_IP_SETTINGS,
    CHECK_INVALID_ADDRESS,
    CHECK_INVALID_GROUP_ADDRESS,
    CHECK_INVALID_IP_ADDRESS,
    CHECK_INVALID_SUBNET_MASK,
    CHECK_MISSING_APPLICATION,
    CHECK_NO_ADDRESS,
    CHECK_NO_DATAPOINT_TYPE,
    CHECK_NO_VALUE_SOURCE,
    CHECK_ROUTER_WITHOUT_SECURED_ROUTING,
    CHECK_SECURE_TABLES_TOO_SMALL,
    CHECK_SEVERAL_SENDERS,
    CHECK_SIZE_MISMATCH,
    CHECK_UNLINKED_OBJECTS,
    CHECKS,
    HealthService,
    Severity,
)
from xknxeditor.app.plugins.project.tests._couplers import segment_of
from xknxeditor.app.plugins.project.tests.device_resolution_support import _fixture
from xknxeditor.app.plugins.project.tests.duplicate_group_addresses_support import (
    make_duplicate,
)
from xknxeditor.app.plugins.project.tests.outgrown_tables_support import make_site
from xknxeditor.download.tables import GroupTableLimits
from xknxeditor.proj.core.medium import MEDIUM_TP

# pyright: reportPrivateUsage=false

_IMPORTED = (
    Path(__file__).parents[7]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)

__all__ = ["editor"]


# What a case does to the project, one change each.
@dataclass
class Steps:
    cause: Callable[[], object]
    targets: list[Target]
    # Puts it right in one undo step; None where the cause itself is undone and redone.
    fix: Callable[[], object] | None
    # The row of the Topology the finding leads to, for one about a line or a segment.
    topology: tuple[str, int] | None = None


def _no_address(e: Editor) -> Steps:
    node = e.add("sensor", 5)
    return Steps(
        lambda: e.project.park_device(node),
        [(node, None)],
        lambda: e.set_address(node, "1.1.5"),
    )


def _duplicate_address(e: Editor) -> Steps:
    first, second = e.add("sensor", 5), e.add("sensor", 6)
    return Steps(
        lambda: e.set_number(second, 5),
        [(first, None), (second, None)],
        lambda: e.set_address(second, "1.1.6"),
    )


def _device_and_tunnel(e: Editor) -> Steps:
    device, interface = e.add("sensor", 5), e.interface(10, 200, 201)
    return Steps(
        lambda: e.set_tunnel(interface, 2, 5),
        [(device, None), (interface, None)],
        lambda: e.project.set_additional_address(interface, 2, "1.1.201"),
    )


def _tunnels_of_two_interfaces(e: Editor) -> Steps:
    first, second = e.interface(10, 200, 201), e.interface(11, 202, 203)
    return Steps(
        lambda: e.set_tunnel(second, 1, 201),
        [(first, None), (second, None)],
        lambda: e.project.set_additional_address(second, 1, "1.1.204"),
    )


def _tunnels_of_one_interface(e: Editor) -> Steps:
    interface = e.interface(10, 200, 201)
    return Steps(
        lambda: e.set_tunnel(interface, 2, 200),
        [(interface, None)],
        lambda: e.project.set_additional_address(interface, 1, None),
    )


def _invalid_address(e: Editor) -> Steps:
    node = e.add("sensor", 255)
    return Steps(
        lambda: e.set_number(node, 256),
        [(node, None)],
        lambda: e.set_address(node, "1.1.255"),
    )


def _coupler(e: Editor) -> Steps:
    for area in e.project.get_areas():
        for line in e.project.get_lines(area.id):
            if (area.area_number, line.line_number) == (1, 0):
                e.project.set_line_medium(line.id, MEDIUM_TP)
    node = e.add("line coupler", 0)
    return Steps(
        lambda: e.set_address(node, "1.1.5"),
        [(node, None)],
        lambda: e.set_address(node, "1.1.0"),
    )


def _duplicate_group_address(e: Editor) -> Steps:
    first, second = e.group_address("1/1/1"), e.group_address("1/1/2")
    return Steps(
        lambda: make_duplicate(e.project, second, first),
        [(None, first), (None, second)],
        lambda: e.project.set_group_address_address(second, "1/1/2"),
    )


def _invalid_group_address(e: Editor) -> Steps:
    ga = e.group_address("31/7/255")

    def beyond() -> None:
        e.project._svc.set_fields(
            cast(str, e.project._pid), [["group_address", ga, {"address": 65536}]]
        )
        e.project._bump()

    return Steps(
        beyond,
        [(None, ga)],
        lambda: e.project.set_group_address_address(ga, "31/7/255"),
    )


def _incomplete_ip(e: Editor) -> Steps:
    node = e.fixed_ip(250, "192.168.1.10")
    return Steps(
        lambda: e.set_ip(node, SubnetMask=None),
        [(node, None)],
        lambda: e.project.set_ip_settings(node, subnet_mask="255.255.255.0"),
    )


def _duplicate_ip(e: Editor) -> Steps:
    first, second = e.fixed_ip(250, "192.168.1.10"), e.fixed_ip(251, "192.168.1.11")
    return Steps(
        lambda: e.project.set_ip_settings(second, ip_address="192.168.1.10"),
        [(first, None), (second, None)],
        lambda: e.project.set_ip_settings(second, ip_address="192.168.1.12"),
    )


def _invalid_ip(e: Editor) -> Steps:
    node = e.fixed_ip(250, "192.168.1.254")
    return Steps(
        lambda: e.set_ip(node, IPAddress="192.168.1.255"),
        [(node, None)],
        lambda: e.project.set_ip_settings(node, ip_address="192.168.1.254"),
    )


def _invalid_mask(e: Editor) -> Steps:
    node = e.fixed_ip(250, "192.168.1.10")
    return Steps(
        lambda: e.set_ip(node, SubnetMask="255.0.255.0"),
        [(node, None)],
        lambda: e.project.set_ip_settings(node, subnet_mask="255.255.0.0"),
    )


def _gateway(e: Editor) -> Steps:
    node = e.fixed_ip(250, "192.168.1.10")
    e.project.set_ip_settings(node, default_gateway="192.168.1.1")
    return Steps(
        lambda: e.project.set_ip_settings(node, default_gateway="192.168.2.1"),
        [(node, None)],
        lambda: e.project.set_ip_settings(node, default_gateway="192.168.1.2"),
    )


def _secured_routing(e: Editor) -> Steps:
    project = e.project
    project.set_project_password("secret")
    area = next(a for a in project.get_areas() if a.area_number == 1)
    assert project.create_line(area.id, 2, "", "MT-0") is not None
    nodes = [e.add("secure ip router", 0, line) for line in (1, 2)]
    for node in nodes:
        assert project.set_secure_commissioning(e.device(node), True)
    return Steps(
        lambda: project.set_secure_commissioning(e.device(nodes[1]), False),
        [(nodes[1], None)],
        lambda: project.set_secure_commissioning(e.device(nodes[1]), True),
    )


def _secure_tables(e: Editor) -> Steps:
    e.button()
    # The limits it sets are of the catalog's application, which goes with the editor.
    site = make_site(e.project, pytest.MonkeyPatch())
    return Steps(
        lambda: e.project.remove_device(site.plain),
        [(site.receiver, None)],
        lambda: e.project.unlink_com_object_from_ga(site.link(site.sender)),
    )


def _group_tables(e: Editor) -> Steps:
    device = e.button()
    device.table_limits = GroupTableLimits(addresses=2)
    co = device.get_visible_com_objects()[0]
    addresses = [e.group_address(f"1/1/{n}") for n in (1, 2, 3)]
    links = [e.link(co, ga) for ga in addresses[:2]]
    return Steps(
        lambda: e.link(co, addresses[2]),
        [(device.node_id, None)],
        lambda: e.project.unlink_com_object_from_ga(links[0]),
    )


def _size_mismatch(e: Editor) -> Steps:
    device = e.button()
    co = next(
        co for co in device.get_visible_com_objects() if co.object_size == "1 Bit"
    )
    ga = e.group_address("1/1/1", "1.001")
    e.link(co, ga)
    return Steps(
        lambda: e.project.set_group_address_dpt(ga, "3.007"),
        [(device.node_id, ga)],
        lambda: e.project.set_group_address_dpt(ga, "1.002"),
    )


def _missing_application(e: Editor) -> Steps:
    node = e.add("sensor", 5)
    e.add("line coupler", 0)

    def delete() -> None:
        product = next(p for p in e.catalog.get_products() if p.name == "sensor")
        deletion = e.catalog.delete_product(
            product.product_ref_id, product.hardware2program_ref_id
        )
        assert deletion is not None
        e.project.forget_deleted_product(deletion)

    return Steps(delete, [(node, None)], lambda: e.project.remove_device(node))


def _download_pending(e: Editor) -> Steps:
    device = e.button()
    ga = e.group_address("1/1/1")
    e.project.record_download(device.node_id, "full")
    return Steps(
        lambda: e.link(device.get_visible_com_objects()[0], ga),
        [(device.node_id, None)],
        # A download is no edit: undo does not take it back.
        None,
    )


def _unlinked_objects(e: Editor) -> Steps:
    device = e.button()
    ga = e.group_address("1/1/1")
    objects = [co for co in device.get_visible_com_objects() if co.flags.communication]
    links = [e.link(co, ga) for co in objects]
    return Steps(
        lambda: e.project.unlink_com_object_from_ga(links[-1]),
        [(device.node_id, None)],
        lambda: e.link(objects[-1], ga),
    )


def _no_datapoint_type(e: Editor) -> Steps:
    ga = e.group_address("1/1/1", "1.001")
    return Steps(
        lambda: e.project.set_group_address_dpt(ga, None),
        [(None, ga)],
        lambda: e.project.set_group_address_dpt(ga, "1.001"),
    )


def _sender_and_receiver(e: Editor) -> tuple[Device, ComObject, ComObject]:
    device = e.button()
    objects = device.get_visible_com_objects()
    sender = next(co for co in objects if co.flags.transmit)
    receiver = next(co for co in objects if not co.flags.transmit and not co.flags.read)
    return device, sender, receiver


def _no_value_source(e: Editor) -> Steps:
    _device, sender, receiver = _sender_and_receiver(e)
    ga = e.group_address("1/1/1")
    link = e.link(sender, ga)
    e.link(receiver, ga)
    return Steps(
        lambda: e.project.unlink_com_object_from_ga(link),
        [(None, ga)],
        lambda: e.project.set_group_address_written_by_another_program(ga, True),
    )


def _bus_current(e: Editor) -> Steps:
    line = next(
        ln
        for area in e.project.get_areas()
        for ln in e.project.get_lines(area.id)
        if ln.main_segment_id == segment_of(e.project, 1, 1)
    )
    e.add("power supply", 1)
    e.add("actuator", 2)
    return Steps(
        lambda: e.add("actuator", 3),
        [(None, None)],
        lambda: e.add("power supply", 4),
        ("line", line.id),
    )


def _several_senders(e: Editor) -> Steps:
    device, sender, receiver = _sender_and_receiver(e)
    ga = e.group_address("1/1/1")
    e.link(sender, ga)
    e.link(receiver, ga)

    def transmit(on: bool) -> None:
        e.project.set_flag(e.device(device.node_id), receiver.id, "transmit", on)

    return Steps(lambda: transmit(True), [(None, ga)], lambda: transmit(False))


_CASES: dict[str, tuple[Severity, Callable[[Editor], Steps]]] = {
    CHECK_DUPLICATE_ADDRESS: (Severity.ERROR, _duplicate_address),
    CHECK_INVALID_ADDRESS: (Severity.ERROR, _invalid_address),
    CHECK_COUPLER_WITHOUT_FILTER_TABLE: (Severity.WARNING, _coupler),
    CHECK_DUPLICATE_GROUP_ADDRESS: (Severity.ERROR, _duplicate_group_address),
    CHECK_INVALID_GROUP_ADDRESS: (Severity.ERROR, _invalid_group_address),
    CHECK_INCOMPLETE_IP_SETTINGS: (Severity.ERROR, _incomplete_ip),
    CHECK_DUPLICATE_IP_ADDRESS: (Severity.ERROR, _duplicate_ip),
    CHECK_INVALID_IP_ADDRESS: (Severity.ERROR, _invalid_ip),
    CHECK_INVALID_SUBNET_MASK: (Severity.ERROR, _invalid_mask),
    CHECK_GATEWAY_OUTSIDE: (Severity.WARNING, _gateway),
    CHECK_ROUTER_WITHOUT_SECURED_ROUTING: (Severity.WARNING, _secured_routing),
    CHECK_SECURE_TABLES_TOO_SMALL: (Severity.ERROR, _secure_tables),
    CHECK_GROUP_TABLES_TOO_SMALL: (Severity.ERROR, _group_tables),
    CHECK_SIZE_MISMATCH: (Severity.ERROR, _size_mismatch),
    CHECK_BUS_CURRENT: (Severity.WARNING, _bus_current),
    CHECK_NO_ADDRESS: (Severity.WARNING, _no_address),
    CHECK_MISSING_APPLICATION: (Severity.WARNING, _missing_application),
    CHECK_DOWNLOAD_PENDING: (Severity.WARNING, _download_pending),
    CHECK_UNLINKED_OBJECTS: (Severity.INFO, _unlinked_objects),
    CHECK_NO_DATAPOINT_TYPE: (Severity.WARNING, _no_datapoint_type),
    CHECK_NO_VALUE_SOURCE: (Severity.WARNING, _no_value_source),
    CHECK_SEVERAL_SENDERS: (Severity.INFO, _several_senders),
}


# Further causes of a check, by what they are.
_MORE_CASES: dict[str, tuple[str, Callable[[Editor], Steps]]] = {
    "device and tunnel": (CHECK_DUPLICATE_ADDRESS, _device_and_tunnel),
    "tunnels of two interfaces": (CHECK_DUPLICATE_ADDRESS, _tunnels_of_two_interfaces),
    "tunnels of one interface": (CHECK_DUPLICATE_ADDRESS, _tunnels_of_one_interface),
}
_ALL_CASES = [
    *(pytest.param(check, prepare, id=check) for check, (_, prepare) in _CASES.items()),
    *(
        pytest.param(check, prepare, id=name)
        for name, (check, prepare) in _MORE_CASES.items()
    ),
]


def test_every_check_has_a_case() -> None:
    assert tuple(_CASES) == CHECKS


@pytest.mark.parametrize(("check", "prepare"), _ALL_CASES)
async def test_a_check_speaks_goes_with_its_cause_and_comes_back_with_undo(
    editor: Editor, check: str, prepare: Callable[[Editor], Steps]
) -> None:
    severity = _CASES[check][0]
    steps = prepare(editor)
    project = editor.project
    # The same project but for the cause: silent.
    assert editor.targets(check) == []
    steps.cause()
    spoken = editor.found(check)
    assert editor.targets(check) == steps.targets
    assert {f.severity for f in spoken} == {severity}
    assert all(f.message for f in spoken)
    await editor.assert_same_everywhere()

    if steps.fix is None:
        assert project.undo()
        assert editor.targets(check) == []
        assert project.redo()
        assert editor.found(check) == spoken
        assert project.undo()
    else:
        steps.fix()
        assert editor.targets(check) == []
        await editor.assert_same_everywhere()
        assert project.undo()
        assert editor.found(check) == spoken
        assert project.redo()
    assert editor.targets(check) == []


@pytest.mark.parametrize(("check", "prepare"), _ALL_CASES)
def test_a_click_leads_to_the_element_named(
    editor: Editor, check: str, prepare: Callable[[Editor], Steps]
) -> None:
    steps = prepare(editor)
    steps.cause()
    editor.show_only(check)
    if steps.topology is not None:
        editor.press(editor.found(check)[0].message)
        editor.release()
        assert editor.project.take_requested_topology_element() == steps.topology
        assert editor.project.take_focus_topology()
        assert editor.led_to() == (None, None)
        return
    if steps.targets == [(None, None)]:
        # A plain line: it names no element.
        assert editor.rows == {}
        return
    assert sum(map(len, editor.rows.values())) == len(steps.targets)
    messages = [f.message for f in editor.found(check)]
    for i, (node, ga) in enumerate(steps.targets):
        editor.press(messages[i], messages[:i].count(messages[i]))
        editor.release()
        if check == CHECK_MISSING_APPLICATION:
            # The editor has nothing of it to show, a message tells what to do.
            assert editor.led_to() == (None, None)
            continue
        # The device where a finding is about a device and a group address.
        assert editor.led_to() == ((node, None) if node is not None else (None, ga))


@pytest.mark.parametrize("name", _MORE_CASES)
def test_the_device_overview_says_the_same(editor: Editor, name: str) -> None:
    check, prepare = _MORE_CASES[name]
    steps = prepare(editor)
    overview = CockpitService(editor.project)

    def shown() -> list[tuple[int, str]]:
        """What the overview tells of the findings the window has, by device."""
        messages = {f.message for f in editor.found(check)}
        return sorted(
            (row.node_id, message)
            for row in overview.rows()
            for _, message in row.issues
            if message in messages
        )

    assert shown() == []
    steps.cause()
    found = editor.found(check)
    assert found
    assert shown() == sorted((cast(int, f.device_node_id), f.message) for f in found)


async def test_only_a_product_without_an_application_program_needs_no_address(
    editor: Editor,
) -> None:
    project = editor.project
    unknown = project.add_device("P-1", "HP-1", "Unknown", None, no_address=True)
    assert unknown is not None
    # A product whose hardware program loads no application, as a power supply's.
    product = next(p for p in editor.catalog.get_products() if p.name == "sensor")
    with sqlite3.connect(editor.folder / "catalog.xknxcatalog") as db:
        db.execute(
            "UPDATE hardware_programs SET application_id = NULL WHERE id = ?",
            (product.hardware2program_ref_id,),
        )
    supply = project.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        "Power supply",
        None,
        no_address=True,
    )
    assert supply is not None
    assert not editor.device(supply).has_application
    assert [d.node_id for d in project.unloaded_devices] == [unknown]
    assert editor.targets(CHECK_NO_ADDRESS) == [(unknown, None)]
    await editor.assert_same_everywhere()


def _same_named(editor: Editor, kind: str) -> tuple[str, list[Target]]:
    """Two elements with findings of the same text, in the order of the list."""
    if kind == "device":
        nodes = [editor.add("sensor", n) for n in (5, 6)]
        for node in nodes:
            editor.project.park_device(node)
        return CHECK_NO_ADDRESS, [(node, None) for node in nodes]
    first, second = (editor.group_address(a) for a in ("1/1/1", "1/1/2"))
    editor.project.rename_group_address(first, "Light")
    editor.project.rename_group_address(second, "Light")
    make_duplicate(editor.project, second, first)
    for ga in (first, second):
        editor.project.set_group_address_dpt(ga, None)
    return CHECK_NO_DATAPOINT_TYPE, [(None, first), (None, second)]


def _remove(editor: Editor, target: Target) -> None:
    node, ga = target
    if node is not None:
        editor.project.remove_device(node)
    else:
        assert ga is not None
        editor.project.remove_group_address(ga)


@pytest.mark.parametrize("kind", ["device", "group address"])
def test_an_element_deleted_under_the_mouse_opens_no_other(
    editor: Editor, kind: str
) -> None:
    check, (first, second) = _same_named(editor, kind)
    editor.show_only(check)
    assert editor.targets(check) == [first, second]
    message = editor.found(check)[0].message
    assert editor.found(check)[1].message == message
    # The first of the two rows: the second one moves to its place.
    assert len(editor.rows[message]) == 2
    editor.press(message)
    _remove(editor, first)
    editor.frame()
    editor.release()
    assert editor.targets(check) == [second]
    assert editor.led_to() == (None, None)


def test_two_findings_of_a_check_about_one_device_are_rows_of_their_own(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = editor.fixed_ip(250, "192.168.1.10")
    editor.set_ip(node, IPAddress=None, SubnetMask=None)
    assert editor.targets(CHECK_INCOMPLETE_IP_SETTINGS) == [(node, None)] * 2
    ids: list[int] = []
    selectable = imgui.selectable

    def record_id(label: str, *args: Any) -> Any:
        result = selectable(label, *args)
        ids.append(imgui.get_item_id())
        return result

    monkeypatch.setattr(imgui, "selectable", record_id)
    editor.show_only(CHECK_INCOMPLETE_IP_SETTINGS)
    assert len(ids) == len(set(ids)) == 2
    for finding in editor.found(CHECK_INCOMPLETE_IP_SETTINGS):
        editor.press(finding.message)
        editor.release()
        assert editor.led_to() == (node, None)


async def test_a_hidden_check_is_left_out_of_the_window_and_both_exports(
    editor: Editor,
) -> None:
    editor.group_address("1/1/1", None)
    editor.project.park_device(editor.add("sensor", 5))
    editor.health.set_checks_hidden([CHECK_NO_DATAPOINT_TYPE], True)
    findings = editor.health.findings()
    shown = editor.panel.visible(findings)
    assert {f.check for f in findings} - {f.check for f in shown} == {
        CHECK_NO_DATAPOINT_TYPE
    }
    async with Client(build_server(editor.ctx)) as client:
        listed = await _data(client, "project_health", include_hidden=False)
        exported = await _data(client, "project_health_export")
    assert [i["message"] for i in listed["items"]] == [f.message for f in shown]
    assert exported["csv"] == editor.health.export_labels(shown).to_csv(shown, ",")


def test_an_element_renamed_under_the_mouse_still_opens(editor: Editor) -> None:
    ga = editor.group_address("1/1/1", None)
    editor.show_only(CHECK_NO_DATAPOINT_TYPE)
    editor.press(editor.found(CHECK_NO_DATAPOINT_TYPE)[0].message)
    editor.project.rename_group_address(ga, "Renamed")
    editor.frame()
    editor.release()
    assert editor.led_to() == (None, ga)


def test_a_finding_whose_element_is_gone_opens_nothing(editor: Editor) -> None:
    """While a task holds the project the list still has the findings of before."""
    node, ga = editor.add("sensor", 5), editor.group_address("1/1/1")
    editor.project.remove_device(node)
    editor.project.remove_group_address(ga)
    editor.plugin._navigate(node)
    editor.plugin._navigate_ga(ga)
    assert editor.led_to() == (None, None)


def _menu(
    editor: Editor, message: str, item: str, *, before: Callable[[], None]
) -> bool:
    """Open the context menu of the row ``message`` with the mouse, do ``before`` while it is
    open, then choose ``item``; whether the menu was still there."""
    at = editor.rows[message][0]
    imgui.get_io().add_mouse_pos_event(at.x + 6, at.y + 4)
    editor.frame()
    imgui.get_io().add_mouse_button_event(1, True)
    editor.frame()
    imgui.get_io().add_mouse_button_event(1, False)
    editor.frame()
    editor.frame()
    assert imgui.get_current_context().open_popup_stack
    before()
    chosen: list[str] = []
    real = imgui.menu_item_simple

    def menu_item_simple(label: str, *args: Any) -> bool:
        real(label, *args)
        if label != item or chosen:
            return False
        chosen.append(label)
        return True

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(imgui, "menu_item_simple", menu_item_simple)
        editor.frame()
        editor.frame()
    return bool(chosen)


@pytest.mark.parametrize("deleted", [0, 1], ids=["the one above", "its own"])
def test_an_open_menu_stays_with_its_finding(editor: Editor, deleted: int) -> None:
    """The finding below moves up when one goes: the menu does not act on that one."""
    _device, _sender, receiver = _sender_and_receiver(editor)
    gas = [editor.group_address(f"1/1/{n}") for n in (1, 2, 3)]
    for ga in gas:
        editor.link(receiver, ga)
    editor.show_only(CHECK_NO_VALUE_SOURCE)
    assert editor.targets(CHECK_NO_VALUE_SOURCE) == [(None, ga) for ga in gas]
    middle = editor.found(CHECK_NO_VALUE_SOURCE)[1].message
    shown = _menu(
        editor,
        middle,
        S.HEALTH_MARK_WRITTEN,
        before=lambda: editor.project.remove_group_address(gas[deleted]),
    )
    marked = {
        g.id for g in editor.project.group_addresses if g.has_another_program_sender
    }
    assert (shown, marked) == ((True, {gas[1]}) if deleted == 0 else (False, set()))


async def test_an_empty_project_and_one_with_nothing_wrong(editor: Editor) -> None:
    editor.frame()
    assert editor.health.findings() == []
    assert S.HEALTH_ALL_GOOD in editor.disabled
    await editor.assert_same_everywhere()

    device, sender, receiver = _sender_and_receiver(editor)
    objects = [co for co in device.get_visible_com_objects() if co.flags.communication]
    one_bit = [co for co in objects if co.object_size == "1 Bit"]
    assert sender in one_bit and receiver in one_bit
    for co in objects:
        editor.link(
            co,
            editor.group_address(
                f"1/1/{len(editor.project.group_addresses) + 1}", _type_of(co)
            ),
        )
    for ga in editor.project.group_addresses:
        editor.project.set_group_address_written_by_another_program(ga.id, True)
    editor.project.record_download(device.node_id, "full")
    editor.frame()
    assert editor.health.findings() == []
    assert S.HEALTH_ALL_GOOD in editor.disabled
    await editor.assert_same_everywhere()


def test_the_menu_leads_to_the_line_too(editor: Editor) -> None:
    steps = _bus_current(editor)
    steps.cause()
    editor.show_only(CHECK_BUS_CURRENT)
    message = editor.found(CHECK_BUS_CURRENT)[0].message
    assert _menu(editor, message, S.HEALTH_GO_TO_LINE, before=lambda: None)
    assert editor.project.take_requested_topology_element() == steps.topology


def _type_of(co: ComObject) -> str:
    return {"1 Bit": "1.001", "4 Bit": "3.007", "1 Byte": "5.001", "2 Bytes": "9.001"}[
        co.object_size
    ]


def test_a_closed_project_has_no_findings(editor: Editor) -> None:
    editor.group_address("1/1/1", None)
    assert editor.health.findings()
    editor.project.close()
    editor.frame()
    assert editor.health.findings() == []
    assert editor.disabled == [S.HEALTH_EMPTY]


async def test_a_project_without_product_data(editor: Editor) -> None:
    """The devices cannot be shown: what is known of them without their application counts, and
    nothing is guessed about their group objects."""
    device, _sender, receiver = _sender_and_receiver(editor)
    ga = editor.group_address("1/1/1")
    editor.link(receiver, ga)
    nodes = [editor.add("sensor", 5), editor.add("sensor", 6)]
    editor.set_number(nodes[1], 5)
    assert editor.targets(CHECK_NO_VALUE_SOURCE) == [(None, ga)]
    assert editor.targets(CHECK_UNLINKED_OBJECTS) == [(device.node_id, None)]
    for product in editor.catalog.get_products():
        deletion = editor.catalog.delete_product(
            product.product_ref_id, product.hardware2program_ref_id
        )
        if deletion is not None:
            editor.project.forget_deleted_product(deletion)
    assert editor.project.devices == [] and len(editor.project.unloaded_devices) == 3
    assert {f.check for f in editor.health.findings()} == {
        CHECK_DUPLICATE_ADDRESS,
        CHECK_MISSING_APPLICATION,
        CHECK_DOWNLOAD_PENDING,
    }
    assert editor.targets(CHECK_DUPLICATE_ADDRESS) == [(n, None) for n in nodes]
    assert {n for n, _ in editor.targets(CHECK_DOWNLOAD_PENDING)} == {
        device.node_id,
        *nodes,
    }
    await editor.assert_same_everywhere()

    # The product data is back in the catalog: so is what it tells.
    editor.catalog.import_knxprod(editor.folder / "couplers.knxprod")
    editor.catalog.import_knxprod(_fixture())
    editor.project.refresh_catalog_resolution()
    assert editor.targets(CHECK_MISSING_APPLICATION) == []
    assert editor.targets(CHECK_NO_VALUE_SOURCE) == [(None, ga)]
    assert editor.targets(CHECK_UNLINKED_OBJECTS) == [(device.node_id, None)]


async def test_an_import_from_another_program(editor: Editor) -> None:
    editor.project.import_knxproj(_IMPORTED, editor.folder / "imported.xknx")
    project = editor.project
    findings = editor.health.findings()
    assert findings and {f.check for f in findings} <= set(CHECKS)
    nodes = {d.node_id for d in (*project.devices, *project.unloaded_devices)}
    addresses = {ga.id for ga in project.group_addresses}
    assert all(f.device_node_id in {None, *nodes} for f in findings)
    assert all(f.ga_id in {None, *addresses} for f in findings)
    # Each group address without a datapoint type, and no other.
    assert {ga for _, ga in editor.targets(CHECK_NO_DATAPOINT_TYPE)} == {
        ga.id for ga in project.group_addresses if not ga.datapoint_type
    }
    await editor.assert_same_everywhere()


def test_a_task_that_starts_between_two_reads_hides_no_finding(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A background task takes the project while the checks read it: all reads after that would
    be empty, and what is wrong missing from the list until the next edit."""
    editor.group_address("1/1/1", None)
    project = editor.project
    lock, done = project.io_lock, threading.Event()
    tasks: list[threading.Thread] = []
    pending = project.pending_downloads

    def pending_downloads() -> dict[int, tuple[str, ...]]:
        tried = threading.Event()

        def task() -> None:
            taken = lock.acquire(blocking=False)
            tried.set()
            if taken:
                done.wait(30)
                lock.release()

        tasks.append(threading.Thread(target=task))
        tasks[-1].start()
        assert tried.wait(30)
        return pending()

    monkeypatch.setattr(project, "pending_downloads", pending_downloads)
    try:
        first = editor.found(CHECK_NO_DATAPOINT_TYPE)
    finally:
        done.set()
        for thread in tasks:
            thread.join()
    assert len(tasks) == 1 and len(first) == 1
    # The lock is free again, and nothing is read anew.
    assert not project.loading
    assert editor.found(CHECK_NO_DATAPOINT_TYPE) == first
    assert len(tasks) == 1


def test_findings_after_a_restart_are_the_same(editor: Editor) -> None:
    _CASES[CHECK_SEVERAL_SENDERS][1](editor).cause()
    before = editor.health.findings()
    path = editor.project.path
    assert before and path is not None
    editor.project.close()
    reopened = _open(CatalogService(editor.folder / "catalog.xknxcatalog"), path)
    try:
        assert HealthService(reopened).findings() == before
    finally:
        reopened.close()


def test_the_finding_of_unlinked_objects_shows_those_without_a_link(
    editor: Editor,
) -> None:
    """With a click on it and with its menu; another finding only opens the device."""
    device = editor.button()
    editor.show_only(CHECK_UNLINKED_OBJECTS)
    message = editor.found(CHECK_UNLINKED_OBJECTS)[0].message
    editor.press(message)
    editor.release()
    request = editor.project.requested_group_object
    assert request is not None
    assert (request.node_id, request.com_object_id) == (device.node_id, None)
    assert editor.led_to() == (device.node_id, None)
    # Another device is shown now: nothing is asked for any more.
    assert editor.project.requested_group_object is None
    editor.frame()
    assert _menu(editor, message, S.HEALTH_GO_TO_DEVICE, before=lambda: None)
    assert editor.project.requested_group_object is not None
    assert editor.led_to() == (device.node_id, None)
    editor.plugin._navigate(device.node_id)
    assert editor.project.requested_group_object is None


def test_the_unlinked_objects_of_a_removed_device_open_nothing(editor: Editor) -> None:
    node = editor.button().node_id
    editor.project.remove_device(node)
    editor.plugin._navigate_without_link(node)
    assert editor.project.requested_group_object is None
    assert editor.led_to() == (None, None)
