"""Additional individual addresses in the GUI service: assigned with a new device from its
application, edited with history labels, skipped by the next free address and handed to the
IP download."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import (
    ProjectService,
    additional_address_error_text,
)
from editor_gui.plugins.project.service_mixins.history_labels import _history_label
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.test_tools_project_switch import (
    _frame,
    _panel,
    _press,
    _Project,
)
from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj import AdditionalAddressError


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = parent / "packages/prod/tests/fixtures/calculations_application.xml"
        if cand.exists():
            return cand
    raise FileNotFoundError("calculations_application.xml not found")


def _app(additional_addresses: int) -> Application:
    application = parse_application_xml(_fixture().read_bytes(), "M-00FA")[0]
    application.program.additional_addresses_count = additional_addresses
    # Header facts are taken when the application is built, so build it after the edit.
    return Application(
        application.program, application.version, application.manufacturer_id
    )


@pytest.fixture
def app() -> Application:
    return _app(8)


@pytest.fixture
def proj(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    return service


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _add(
    proj: ProjectService,
    app: Application,
    name: str = "Interface",
    program: str = "HP-1",
) -> int:
    node_id = proj.add_device("P-1", program, name, app)
    assert node_id is not None
    return node_id


def _number(address: str) -> int:
    return int(address.rpartition(".")[2])


def _line(proj: ProjectService, node_id: int) -> str:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device.individual_address.rsplit(".", 1)[0]


def test_add_device_assigns_the_application_addresses(
    proj: ProjectService, app: Application
) -> None:
    node_id = _add(proj, app)
    line = _line(proj, node_id)
    assert [e.address for e in proj.additional_addresses(node_id)] == [
        f"{line}.{n}" for n in range(255, 247, -1)
    ]
    second = _add(proj, app, "Second")
    assert proj.additional_addresses(second)[0].address == f"{line}.247"
    # Undo removes the second device together with its addresses.
    proj.undo()
    assert proj.find_device_by_node_id(second) is None
    assert proj.get_device_info(second) is None


def test_device_added_without_addresses_when_the_line_is_full(
    proj: ProjectService,
) -> None:
    node_id = _add(proj, _app(255))
    assert proj.additional_addresses(node_id) == []


def test_set_address_name_and_description_with_history(
    proj: ProjectService, app: Application
) -> None:
    node_id = _add(proj, app)
    line = _line(proj, node_id)
    proj.set_additional_address(node_id, 1, "200")
    assert proj.history()[0].display_text == (
        f"Changed additional address of device 'Interface' from '{line}.255' to "
        f"'{line}.200'."
    )
    proj.set_additional_address_name(node_id, 1, "Visualisation")
    assert proj.history()[0].display_text == M.HISTORY_ADDITIONAL_ADDRESS_NAMES
    proj.set_additional_address_description(node_id, 1, "Tablet")
    assert proj.history()[0].display_text == (M.HISTORY_ADDITIONAL_ADDRESS_DESCRIPTIONS)
    entry = proj.additional_addresses(node_id)[0]
    assert (entry.address, entry.name, entry.description) == (
        f"{line}.200",
        "Visualisation",
        "Tablet",
    )
    with pytest.raises(AdditionalAddressError) as error:
        proj.set_additional_address(node_id, 2, f"{line}.200")
    assert additional_address_error_text(error.value) == (
        M.ADDITIONAL_ADDRESS_IN_USE.format(address=f"{line}.200")
    )
    proj.undo()
    proj.undo()
    proj.undo()
    assert proj.additional_addresses(node_id)[0].address == f"{line}.255"
    proj.redo()
    assert proj.additional_addresses(node_id)[0].address == f"{line}.200"


def test_assign_missing_addresses(proj: ProjectService, app: Application) -> None:
    node_id = _add(proj, app)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_additional_address(node_id, 3, None)
    assert proj.additional_addresses(node_id)[2].address is None
    proj.assign_additional_addresses(device)
    assert proj.history()[0].display_text == M.HISTORY_ASSIGN_ADDITIONAL_ADDRESSES
    assert all(e.address for e in proj.additional_addresses(node_id))
    with pytest.raises(AdditionalAddressError) as error:
        proj.assign_additional_addresses(device, 255)
    assert additional_address_error_text(error.value) == (
        M.ADDITIONAL_ADDRESSES_NOT_ENOUGH
    )


def test_next_free_device_number_skips_additional_addresses(
    proj: ProjectService, app: Application
) -> None:
    node_id = _add(proj, app)
    area, line = (int(part) for part in _line(proj, node_id).split("."))
    proj.set_additional_address(node_id, 1, "2")
    proj.set_additional_address(node_id, 2, "3")
    assert proj.next_free_device_number(area, line) == 4
    assert proj.next_free_device_number(area, 99) is None


def test_ip_download_gets_the_addresses(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _add(proj, app)

    def ip_enabled(_ref: str) -> bool:
        return True

    monkeypatch.setattr(proj._catalog, "hardware_is_ip_enabled", ip_enabled)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    config = proj.ip_download_config(device)
    assert config is not None
    assert tuple(config.additional_addresses) == tuple(range(255, 247, -1))
    # The friendly name: the device's own, else its product's (#438).
    proj.set_device_name(node_id, device.name, "Router Floor 1")
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    config = proj.ip_download_config(device)
    assert config is not None and config.friendly_name == "Router Floor 1"
    proj.set_device_name(node_id, "Router Floor 1", "")
    device = proj.find_device_by_node_id(node_id)
    assert device is not None

    class _Product:
        """A device row whose product is a KNX/IP router."""

        def __init__(self, row: object) -> None:
            self._row = row

        def __getattr__(self, name: str) -> object:
            return getattr(self._row, name)

        product_name = "KNX/IP Router"

    devices = proj._svc.devices
    monkeypatch.setattr(
        proj._svc, "devices", lambda pid: [_Product(row) for row in devices(pid)]
    )
    # The product's own text first (an ABB ABA/S 1.2.1 holds it), else the device's
    # product name when the product file lacks it.
    texts: list[str | None] = ["ABA/S1.2.1 Logic Controller", None]
    monkeypatch.setattr(
        proj._catalog, "product_text", lambda _program, _product: texts.pop(0)
    )
    config = proj.ip_download_config(device)
    assert config is not None
    assert config.friendly_name == "ABA/S1.2.1 Logic Controller"
    config = proj.ip_download_config(device)
    assert config is not None and config.friendly_name == "KNX/IP Router"


def test_history_label_without_a_label() -> None:
    assert (
        _history_label("SetDeviceAdditionalAddresses", {"device_id": 1, "entries": []})
        == M.HISTORY_ADDITIONAL_ADDRESSES
    )


def _plugin(proj: ProjectService) -> ProjectPlugin:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=proj, log=log)  # type: ignore[assignment]
    return plugin


def _replace(proj: ProjectService, target: int, template: int) -> tuple[int, list[str]]:
    return _plugin(proj).tools_replace_device(target, template)


def test_a_replacement_gets_its_additional_addresses_beside_the_old_address(
    proj: ProjectService, app: Application
) -> None:
    template = _add(proj, app)
    target = _add(proj, _app(0), "Old", "HP-2")
    line = _line(proj, target)
    # One of the highest free numbers, which additional addresses take first.
    assert proj.set_device_individual_address(target, f"{line}.2", f"{line}.247")
    assert _replace(proj, target, template) == (0, [])
    (new,) = (d for d in proj.devices if d.node_id != template)
    assert (new.individual_address, new.name) == (f"{line}.247", "Old")
    assert [e.address for e in proj.additional_addresses(new.node_id)] == [
        f"{line}.{n}" for n in range(246, 238, -1)
    ]


def test_a_replacement_without_room_for_its_additional_addresses_is_refused(
    proj: ProjectService,
) -> None:
    template = _add(proj, _app(200))
    target = _add(proj, _app(0), "Old", "HP-2")
    before = proj.history()
    mapped, (error,) = _replace(proj, target, template)
    assert mapped == 0
    assert error.endswith(M.ADDITIONAL_ADDRESSES_NOT_ENOUGH)
    assert proj.history() == before
    assert {d.node_id for d in proj.devices} == {target, template}
    # A plain copy is still made, without them.
    (copy,) = proj.clone_device(template)
    assert proj.additional_addresses(copy) == []


@pytest.mark.parametrize("parked", [True, False])
def test_a_replacement_is_no_worse_than_a_device_without_its_additional_addresses(
    proj: ProjectService, parked: bool
) -> None:
    # A copy added without its additional addresses, as the line is full, or a parked device.
    template = _add(proj, _app(200))
    if parked:
        target = _add(proj, _app(0), "Old", "HP-2")
        proj.park_device(target)
    else:
        (target,) = proj.clone_device(template)
    assert _replace(proj, target, template) == (0, [])
    (new,) = (d for d in proj.devices if d.node_id != template)
    assert new.node_id != target
    assert bool(new.individual_address) is not parked


def test_a_replacement_takes_over_the_additional_addresses(
    proj: ProjectService, app: Application
) -> None:
    template = _add(proj, app)
    target = _add(proj, _app(3), "Old", "HP-2")
    line = _line(proj, target)
    proj.set_additional_address(target, 1, "200")
    proj.set_additional_address_name(target, 1, "Visualisation")
    proj.set_additional_address_description(target, 3, "Tablet")
    before = proj.additional_addresses(target)
    steps = len(proj.history())

    assert _replace(proj, target, template) == (0, [])

    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    entries = proj.additional_addresses(new)
    assert entries[:3] == before
    assert (entries[0].address, entries[0].name) == (f"{line}.200", "Visualisation")
    addresses = [entry.address for entry in entries]
    assert None not in addresses and len(set(addresses)) == 8
    others = {entry.address for entry in proj.additional_addresses(template)}
    assert not others & set(addresses)

    assert len(proj.history()) == steps + 1
    assert proj.undo()
    assert proj.additional_addresses(target) == before
    assert proj.redo()
    assert proj.additional_addresses(new) == entries


def test_a_replacement_with_fewer_additional_addresses_names_them(
    proj: ProjectService, app: Application
) -> None:
    template = _add(proj, _app(1), "Template", "HP-2")
    target = _add(proj, app)
    first = proj.additional_addresses(target)[0]
    assert _replace(proj, target, template) == (0, [M.CONFIGURE_ADDITIONAL_ADDRESSES])
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert proj.additional_addresses(new) == [first]


def test_a_replacement_on_no_line_has_no_additional_addresses(
    proj: ProjectService, app: Application
) -> None:
    template = _add(proj, app)
    target = _add(proj, app, "Old")
    proj.set_additional_address_name(target, 1, "Visualisation")
    proj.unlink_device(target)
    assert _replace(proj, target, template) == (0, [M.CONFIGURE_ADDITIONAL_ADDRESSES])


def test_a_replacement_of_a_parked_device_keeps_its_additional_addresses(
    proj: ProjectService, app: Application
) -> None:
    template = _add(proj, app)
    target = _add(proj, app, "Old")
    proj.set_additional_address(target, 1, "200")
    proj.park_device(target)
    before = proj.additional_addresses(target)
    assert before[0].address is not None
    assert _replace(proj, target, template) == (0, [])
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert proj.additional_addresses(new) == before


def test_a_replacement_on_a_full_line_keeps_the_addresses_there_are(
    proj: ProjectService,
) -> None:
    # The line has no address for the last one, which the device did not have either.
    template = _add(proj, _app(4), "Template")
    proj.unlink_device(template)
    target = _add(proj, _app(4), "Old")
    proj.set_additional_address(target, 4, None)
    other = _add(proj, _app(0), "Other", "HP-2")
    segment = proj.device_segments()[other]
    assert proj._pid is not None
    area, line = (int(part) for part in _line(proj, other).split("."))
    while (number := proj.next_free_device_number(area, line)) is not None:
        proj._svc.add_device(proj._pid, segment, "P-9", address=number)
    before = proj.additional_addresses(target)
    assert [entry.address is None for entry in before] == [False] * 3 + [True]
    assert _replace(proj, target, template) == (0, [])
    new = max(d.node_id for d in proj.devices)
    assert proj.additional_addresses(new) == before


def test_an_additional_address_of_another_device_is_told_as_in_use(
    proj: ProjectService, app: Application
) -> None:
    interface = _add(proj, app)
    switch = _add(proj, _app(0), "Switch", "HP-2")
    taken = proj.additional_addresses(interface)[0].address
    assert taken is not None
    device = proj.find_device_by_node_id(switch)
    assert device is not None
    before = device.individual_address
    told: list[str] = []
    proj.set_programming_guard(lambda _node: None, told.append)
    assert not proj.set_device_individual_address(switch, before, taken)
    assert told == [M.TOPOLOGY_ADDRESS_IN_USE.format(address=taken)]
    device = proj.find_device_by_node_id(switch)
    assert device is not None and device.individual_address == before


def test_a_line_without_room_for_the_additional_addresses_is_told(
    proj: ProjectService,
) -> None:
    moved = _add(proj, _app(200))
    device = proj.find_device_by_node_id(moved)
    assert device is not None
    home = device.individual_address
    line = _line(proj, moved)
    area = next(a for a in proj.get_areas() if str(a.area_number) == line.split(".")[0])
    assert proj.create_line(area.id, 7, "Seven") is not None
    away = f"{area.area_number}.7.1"
    assert proj.set_device_individual_address(moved, home, away)
    other = _add(proj, _app(200), "Other", "HP-2")
    assert _line(proj, other) == line
    assert len(proj.additional_addresses(other)) == 200
    told: list[str] = []
    proj.set_programming_guard(lambda _node: None, told.append)
    assert not proj.set_device_individual_address(moved, away, f"{line}.2")
    assert told == [M.ADDITIONAL_ADDRESSES_NOT_ENOUGH]
    device = proj.find_device_by_node_id(moved)
    assert device is not None and device.individual_address == away


@pytest.mark.usefixtures("context")
def test_a_refused_shift_tells_its_reason_once(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    interface = _add(proj, app)
    switch = _add(proj, _app(0), "Switch", "HP-2")
    device = proj.find_device_by_node_id(switch)
    taken = proj.additional_addresses(interface)[0].address
    assert device is not None and taken is not None
    offset = _number(taken) - _number(device.individual_address)
    history = proj.history()
    told: list[str] = []
    proj.set_programming_guard(lambda _node: None, told.append)
    tools = _Project()
    tools.devices = proj.devices
    monkeypatch.setattr(tools, "shift", _plugin(proj).tools_shift_addresses)
    panel = _panel(tools)
    panel._selected_nodes = {switch}
    panel._shift_offset = offset
    _press(monkeypatch, S.TOOLS_SHIFT_RUN)
    _frame(panel, panel._render_shift_ia_tab)
    assert told == [M.TOPOLOGY_ADDRESS_IN_USE.format(address=taken)]
    # Beside the message, the panel counts the error and names the address.
    done, error = M.TOOLS_SHIFT_DONE(0), S.TOOLS_ERRORS(1)
    assert panel._status == (
        f"{done.format(count=0)}  {error.format(count=1)}\n{taken}: {M.OPERATION_FAILED}"
    )
    assert proj.history() == history
