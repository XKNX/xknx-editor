"""Reading a Busch-Jaeger SmartTouch back from a device that serves the image the editor
programs into it: only the function table and the blocks switched on are read, the panel comes
back as it was configured, and the added device has the navigation data. The names of the fault
and alarm messages, logic functions and scene actuators are not kept on the device."""

import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.smarttouch import is_panel_application
from editor_gui.plugins.project.tests.test_smarttouch import (
    blob,
    current,
    expected_blob,
    project_with,
    synthetic_app,
    touch,
)
from editor_gui.plugins.project.tests.test_smarttouch_genuine import _blob_structure
from editor_gui.plugins.recover import smarttouch
from editor_gui.plugins.recover.service import (
    RecoverEntry,
    RecoverService,
    _search_hooks,
)
from editor_gui.programming import _image_for
from packages.vendor.tests.smarttouch_fixtures import product
from xknxeditor.recover import RecoveredDevice
from xknxeditor.recover import recover as recover_mod
from xknxeditor.recover.dossier import DeviceDossier
from xknxeditor.recover.read_config import RawGroupCommunication
from xknxeditor.recover.tables_decode import DecodedGroupObject, DecodedLink
from xknxeditor.vendor.smarttouch import ROOT
from xknxeditor.vendor.smarttouch.blob import read_project_data
from xknxeditor.vendor.smarttouch.recover import OFF, Gate, Kind, Plan

_REPO = next(p for p in Path(__file__).parents if (p / "packages/vendor").is_dir())
GENUINE = Path(
    os.environ.get(
        "XKNX_SMARTTOUCH_PROJECT", _REPO / ".references/bjtouch/~touch.knxproj"
    )
)
ON = b"\xb0\x00"


class FakeDevice:
    """A device that answers memory reads from its relative segments (object index -> base
    address and data) and keeps the reads it answered."""

    def __init__(self, segments: dict[int, tuple[int, bytes]]) -> None:
        self.segments = segments
        self.reads: list[tuple[int, int]] = []

    @classmethod
    def programmed(cls, device: Any) -> "FakeDevice":
        """A device holding the image the editor programs for ``device``."""
        image = _image_for(device)
        segments: dict[int, tuple[int, bytes]] = {}
        for n, segment in enumerate(device.app.program.static.code.relative_segment):
            data = next(
                b.memory.data
                for b in image.application_segments
                if b.object_index == segment.load_state_machine
                and b.memory.address == (segment.offset or 0)
            )
            segments[segment.load_state_machine] = ((n + 1) << 20, data)
        return cls(segments)

    def image(self) -> dict[int, bytes]:
        return {index: data for index, (_, data) in self.segments.items()}

    async def read_device_descriptor(self) -> int:
        return 0x07B0

    async def read_table_reference(self, object_index: int) -> int:
        return self.segments[object_index][0]

    async def read_memory(
        self, address: int, size: int, *, user: bool = False
    ) -> bytes:
        assert size > 0 and not user
        self.reads.append((address, size))
        for base, data in self.segments.values():
            if base <= address and address + size <= base + len(data):
                return data[address - base : address - base + size]
        raise AssertionError(f"Nothing at {address:#x}")


async def _read_back(
    monkeypatch: pytest.MonkeyPatch,
    fake: FakeDevice,
    application: Any,
    links: tuple[DecodedLink, ...] = (),
    group_objects: dict[int, DecodedGroupObject] | None = None,
) -> RecoveredDevice:
    """Read ``fake`` back as the recover plugin does, its tables giving ``links``."""

    async def dossier(_programmer: Any) -> DeviceDossier:
        return DeviceDossier()

    async def communication(*_args: Any, **_kwargs: Any) -> RawGroupCommunication:
        return RawGroupCommunication(
            None,
            sorted({link.group_address for link in links}),
            list(links),
            dict(group_objects or {}),
        )

    async def properties(*_args: Any, **_kwargs: Any) -> dict[Any, bytes]:
        return {}

    monkeypatch.setattr(recover_mod, "read_dossier", dossier)
    monkeypatch.setattr(recover_mod, "read_group_communication", communication)
    monkeypatch.setattr(recover_mod, "read_property_values", properties)
    return await recover_mod.recover_device(
        fake,  # type: ignore[arg-type]
        application,
        address="1.1.250",
        segment_read=smarttouch.segment_reader(application),
        **_search_hooks(application),
    )


def _add(
    proj: ProjectService, recovered: RecoveredDevice, application: Any, refs: Any
) -> int:
    entry = RecoverEntry(
        address=recovered.address,
        mask_version=0x07B0,
        application=application,
        product_ref_id=refs[0],
        hardware2program_ref_id=refs[1],
        recovered=recovered,
    )
    service = RecoverService(SimpleNamespace(project=proj))  # type: ignore[arg-type]
    assert service._add_recovered(entry), entry.error
    assert entry.device_id is not None
    return entry.device_id


def _panel(proj: ProjectService, node_id: int) -> dict[str, Any]:
    """The panel of a device without the names of its functions."""
    panel = proj.smarttouch(node_id)
    return {
        **panel,
        **{
            key: [{**f, "name": ""} for f in panel[key]]
            for key in ("alarms", "logic_functions", "scene_actuators")
        },
    }


def _read_size(fake: FakeDevice) -> int:
    return sum(size for _, size in fake.reads)


def _check_round_trip(
    proj: ProjectService, original: int, recovered_id: int, fake: FakeDevice
) -> None:
    assert _panel(proj, recovered_id) == _panel(proj, original)
    # The recovered parameters program the bytes the device holds.
    assert FakeDevice.programmed(current(proj, recovered_id)).image() == fake.image()
    stored = blob(proj, recovered_id)
    assert stored is not None and stored == expected_blob(proj, recovered_id)
    ours, theirs = read_project_data(stored), blob(proj, original)
    assert theirs is not None
    assert _blob_structure(ours) == _blob_structure(read_project_data(theirs))


# -- always on ------------------------------------------------------------------------------


def test_hooks_of_other_applications() -> None:
    other = SimpleNamespace(id="M-0083_A-018B-31-369F")
    assert smarttouch.segment_reader(other) is None  # type: ignore[arg-type]
    assert _search_hooks(other)["known_values"] is None  # type: ignore[arg-type]
    # A panel's application without a function table reads like any other.
    app = synthetic_app()
    assert is_panel_application(app.id) and not smarttouch.supports(app)
    assert smarttouch.editable_parameter_refs(app) == frozenset()
    assert smarttouch.known_values(app) is None


def test_device_added_with_its_parameters_gets_its_navigation_data(
    tmp_path, monkeypatch
) -> None:
    app = synthetic_app()
    proj, node_id = project_with(tmp_path, monkeypatch, app)
    try:
        edits = touch(proj, node_id).add_main_homepage()
        added = proj.add_device("P-1", "HP-1", "Panel", app, parameters=edits)
        assert added is not None and blob(proj, added) is None
        proj.sync_binary_data(added, dict(edits))
        assert blob(proj, added) == expected_blob(proj, added)
        cursor = proj.cursor
        # In step already: nothing is stored again.
        proj.sync_binary_data(added, dict(edits))
        assert proj.cursor == cursor
        # Without a main homepage a panel needs none.
        proj.sync_binary_data(node_id, {"x": "1"})
        assert blob(proj, node_id) is None and proj.cursor == cursor
    finally:
        proj.close()


def _reader_plan() -> Plan:
    gates = tuple(Gate(50 + 6 * n, f"fc{n}", (Kind("1", ON),)) for n in range(3))
    return Plan("RS-04", 44, gates, frozenset({"RS-04"}))


def _reader_app(monkeypatch: pytest.MonkeyPatch, default: bytes) -> Any:
    monkeypatch.setattr(smarttouch, "plan", lambda _program: _reader_plan())
    ui = SimpleNamespace(encode_to_memory=lambda: {"RS-04": default})
    return SimpleNamespace(
        id="M-0007_A-6136-32-0000", program=None, dynamic_ui=lambda: ui
    )


def _reader_segment(flags: tuple[bytes, ...], fill: int) -> bytearray:
    """64 octets of ``fill`` with a table of three blocks at 44."""
    data = bytearray([fill]) * 64
    data[44:46] = (3).to_bytes(2, "big")
    for n, (offset, flag) in enumerate(zip((10, 20, 30), flags, strict=True)):
        data[46 + 6 * n : 52 + 6 * n] = offset.to_bytes(4, "big") + flag
    return data


async def test_reader_reads_the_table_and_the_blocks_switched_on(monkeypatch) -> None:
    default = _reader_segment((OFF, OFF, ON), 0)
    device = _reader_segment((ON, OFF, ON), 7)
    application = _reader_app(monkeypatch, bytes(default))
    read = smarttouch.segment_reader(application)
    assert read is not None
    fake = FakeDevice({4: (0x1000, bytes(device))})
    data = await read(fake, "RS-04", 0x1000, 64)  # type: ignore[arg-type]
    # Before the first block, the first block and the last one (switched on by default too),
    # and the table; the second block as the defaults write it.
    assert data == bytes(device[:20] + default[20:30] + device[30:])
    assert _read_size(fake) == 20 + 14 + 2 + 18
    # A segment without parameters is not read.
    assert await read(fake, "RS-03", 0x1000, 64) is None  # type: ignore[arg-type]


async def test_reader_reads_all_of_a_segment_whose_table_does_not_fit(
    monkeypatch,
) -> None:
    default = _reader_segment((OFF, OFF, ON), 0)
    device = _reader_segment((ON, OFF, ON), 7)
    device[46:50] = (40).to_bytes(4, "big")
    application = _reader_app(monkeypatch, bytes(default))
    read = smarttouch.segment_reader(application)
    assert read is not None
    fake = FakeDevice({4: (0x1000, bytes(device))})
    assert await read(fake, "RS-04", 0x1000, 64) == bytes(device)  # type: ignore[arg-type]
    device[44:46] = b"\xff\xff"
    fake = FakeDevice({4: (0x1000, bytes(device))})
    assert await read(fake, "RS-04", 0x1000, 64) == bytes(device)  # type: ignore[arg-type]
    assert fake.reads[-1] == (0x1000, 64)


# -- the real SmartTouch 7 application (optional local product file) -----------------------


@pytest.fixture
def smarttouch7(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, product())
    yield proj, node_id
    proj.close()


def _configure(proj: ProjectService, node_id: int) -> None:
    """A panel with every kind of item: homepages, rooms on the top level and on a floor, room
    pages, controls of several types and sizes, a fault message, logic functions and a scene
    actuator."""
    proj.smarttouch_add_main_homepage(node_id)
    second = proj.smarttouch_add_page(node_id, name="Zweite Seite")
    kitchen = proj.smarttouch_add_room(node_id, name="Küche")
    floor = proj.smarttouch_add_floor(node_id, name="Erdgeschoss")
    bath = proj.smarttouch_add_room(node_id, floor, name="Bad")
    proj.smarttouch_add_room(node_id, floor, name="Flur")
    kitchen_pages = [proj.smarttouch(node_id)["rooms"][0]["pages"][0]["id"]]
    kitchen_pages.append(proj.smarttouch_add_page(node_id, kitchen, name="Herd"))
    bath_page = next(
        r["pages"][0]["id"]
        for f in proj.smarttouch(node_id)["floors"]
        for r in f["rooms"]
        if r["id"] == bath
    )
    for page, function_code, position, name in (
        (ROOT, 1, 0, "Licht"),
        (ROOT, 4, 2, "Dimmer"),
        (ROOT, 9, 8, "Szene"),
        (ROOT, 12, 15, "Weiter"),
        (second, 7, 0, "Rollo"),
        (second, 10, 4, "Anzeige"),
        (kitchen_pages[0], 2, 0, "Wippe"),
        (kitchen_pages[1], 6, 5, "Wert"),
        (bath_page, 3, 0, "Spiegel"),
        (bath_page, 13, 3, "Radio"),
    ):
        proj.smarttouch_add_control(node_id, page, function_code, position, name)
    (rocker,) = proj.smarttouch(node_id)["rooms"][0]["pages"][0]["controls"]
    assert rocker["columns"] == 1 and 2 in rocker["resize_columns"]
    proj.smarttouch_resize_control(node_id, rocker["id"], 2)
    proj.smarttouch_set_alarms_enabled(node_id, True)
    proj.smarttouch_add_alarm(node_id, "Wasser")
    proj.smarttouch_add_logic_function(node_id, "Und")
    proj.smarttouch_add_logic_function(node_id, "Vergleich")
    proj.smarttouch_add_scene_actuator(node_id, "Abend")
    # A logic function of a type that shares its flag with others.
    instance = proj.smarttouch(node_id)["logic_functions"][1]["instance"]
    proj.smarttouch_set_parameter(node_id, f"{instance}_P-2_R-2", "5")


async def test_round_trip_of_a_configured_panel(smarttouch7, monkeypatch) -> None:
    proj, node_id = smarttouch7
    _configure(proj, node_id)
    device = current(proj, node_id)
    application = device.app
    panel = proj.smarttouch(node_id)
    assert len(panel["homepages"]) == 2 and len(panel["floors"][0]["rooms"]) == 2
    assert panel["logic_functions"][1]["function_code"] == 5
    assert panel["rooms"][0]["pages"][0]["controls"][0]["columns"] == 2
    control = panel["homepages"][0]["controls"][0]["instance"]
    linked = next(co for co in device.com_objects if co.id.startswith(control))
    link = DecodedLink(0x0901, linked.number, True)
    flags = DecodedGroupObject(
        linked.number,
        "low",
        True,
        False,
        True,
        True,
        False,
        None,
        0,
        linked.object_size,
    )
    fake = FakeDevice.programmed(device)
    recovered = await _read_back(
        monkeypatch, fake, application, (link,), {linked.number: flags}
    )
    assert recovered.parameters.complete
    # The function table and the blocks switched on, a small part of the segment; the segment
    # without parameters is not read.
    size = len(fake.segments[4][1])
    assert {address >> 20 for address, _ in fake.reads} == {fake.segments[4][0] >> 20}
    assert _read_size(fake) < size // 10
    (row,) = (r for r in proj._svc.devices(proj._pid) if r.id == node_id)
    added = _add(
        proj, recovered, application, (row.product_ref_id, row.hardware2program_ref_id)
    )
    _check_round_trip(proj, node_id, added, fake)
    co = current(proj, added).find_com_object(linked.id)
    assert co is not None and co.flags.write and not co.flags.read
    assert len(proj.get_links_for_com_object(co.db_id)) == 1
    # The names the device keeps no copy of are those of the product.
    assert [f["name"] for f in proj.smarttouch(added)["logic_functions"]] != [
        f["name"] for f in panel["logic_functions"]
    ]
    # Undone, the device with its navigation data is gone in one step.
    assert proj.undo()
    assert proj.find_device_by_node_id(added) is None


async def test_the_read_back_takes_the_panel_hooks(monkeypatch) -> None:
    import editor_gui.plugins.recover.service as module

    application = product()
    seen: dict[str, Any] = {}

    async def recover_device_at(*_args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        raise ValueError("Not read")

    monkeypatch.setattr(module, "recover_device_at", recover_device_at)
    api = SimpleNamespace(
        project=SimpleNamespace(project_code_page=lambda: None),
        connection=SimpleNamespace(
            xknx=object(), interface_max_apdu_length=15, master=None
        ),
    )
    service = RecoverService(api)  # type: ignore[arg-type]
    monkeypatch.setattr(service, "_factory_image", lambda _entry: None)
    entry = RecoverEntry("1.1.1", 0x07B0, application=application)
    await service._recover([entry])
    assert entry.error == "Not read"
    assert seen["segment_read"] is not None and seen["known_values"] is not None
    assert seen["editable_parameter_refs"] == smarttouch.editable_parameter_refs(
        application
    )
    assert seen["parameter_candidates"] == ()


async def test_snapshot_searched_again_keeps_the_panel(
    smarttouch7, monkeypatch
) -> None:
    from xknxeditor.recover import (
        RecoveryEffort,
        devices_from_snapshot,
        search_again,
        snapshots_json,
    )

    proj, node_id = smarttouch7
    _configure(proj, node_id)
    device = current(proj, node_id)
    recovered = await _read_back(monkeypatch, FakeDevice.programmed(device), device.app)
    (snapshot,) = devices_from_snapshot(snapshots_json([recovered]))
    again = search_again(
        snapshot, device.app, RecoveryEffort.FAST, **_search_hooks(device.app)
    )
    assert again.parameters.complete
    assert again.parameters.values == recovered.parameters.values


# -- the panels of a project made with the configuration tool (optional local file) ----------


@pytest.mark.skipif(
    not GENUINE.is_file(), reason="Optional SmartTouch project is not installed"
)
async def test_round_trip_of_the_genuine_panels(tmp_path, monkeypatch) -> None:
    proj = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.import_knxproj(GENUINE, tmp_path / "touch.xknx")
    try:
        panels = [d.node_id for d in proj.devices if proj.is_smarttouch(d)]
        assert len(panels) == 2
        for n, node_id in enumerate(panels):
            device = current(proj, node_id)
            fake = FakeDevice.programmed(device)
            recovered = await _read_back(monkeypatch, fake, device.app)
            assert recovered.parameters.complete
            recovered = replace(recovered, address=f"1.1.{240 + n}")
            (row,) = (r for r in proj._svc.devices(proj._pid) if r.id == node_id)
            added = _add(
                proj,
                recovered,
                device.app,
                (row.product_ref_id, row.hardware2program_ref_id),
            )
            _check_round_trip(proj, node_id, added, fake)
    finally:
        proj.close()
