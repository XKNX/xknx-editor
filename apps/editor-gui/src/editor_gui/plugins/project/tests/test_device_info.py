"""Device info: value formatting, the result sections and the queue item (no bus)."""

from __future__ import annotations

import functools
from collections.abc import Iterator
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from xknxeditor.app.device import object_size_text
from xknxeditor.app.device_info import (
    DeviceInfo,
    GroupObjectInfo,
    application_of_id,
    firmware_text,
    flags_text,
    group_objects,
    hex_value,
    is_system_b,
    read_device_info,
    reports_application,
    same_application,
    serial_text,
    size_text,
)
from xknxeditor.app.plugins.project.device_info_view import Toned, device_info_sections
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.program_queue import (
    DownloadTarget,
    OperationState,
    ProgramQueue,
    QueueItem,
)
from xknxeditor.download.errors import VerificationError
from xknxeditor.download.load_state import LoadState
from xknxeditor.namespaces.intermediate.application_program_static_t_options import (
    ApplicationProgramStaticOptions,
)
from xknxeditor.recover import AppId, RawGroupCommunication
from xknxeditor.recover.tables_decode import DecodedGroupObject, DecodedLink


def _object(number: int, **flags: bool) -> DecodedGroupObject:
    return DecodedGroupObject(
        number=number,
        priority="Low",
        communication=flags.get("c", False),
        read=flags.get("r", False),
        write=flags.get("w", False),
        transmit=flags.get("t", False),
        update=flags.get("u", False),
        read_on_init=flags.get("i", False),
        size_code=0,
        object_size="1 Bit",
    )


def test_value_formats() -> None:
    assert hex_value(b"Open") == "$4F70656E"
    assert hex_value(b"") is None
    assert serial_text(bytes.fromhex("00FAA7581922")) == "00FA:A7581922"
    assert firmware_text(0x000D) == "[0] 0.13"
    assert firmware_text(0x0841) == "[1] 1.1"
    assert size_text("1 Bit") == "1 bit"
    assert size_text("2 Bytes") == "2 Byte"
    assert size_text("1 Byte") == "1 Byte"
    assert size_text("LegacyVarData") == "Variable"
    assert size_text(None) is None


def test_object_size_text_of_the_group_object_lists() -> None:
    assert object_size_text("1 Bit") == "1 Bit"
    assert object_size_text("14 Bytes") == "14 Bytes"
    assert object_size_text("LegacyVarData") == "Variable"
    assert object_size_text("") == ""


def test_flags_in_read_write_communication_transmit_update_init_order() -> None:
    assert flags_text(_object(1, r=True, c=True, t=True)) == "R-CT--"
    assert flags_text(_object(2, w=True, c=True, u=True, i=True)) == "-WC-UI"


def test_same_application() -> None:
    app_id = AppId("M-00FA", 0xA012, 0x51)
    assert same_application("M-00FA_A-A012-51-9712", app_id)
    assert not same_application("M-00FA_A-A012-52-9712", app_id)
    assert not same_application("M-0083_A-A012-51-9712", app_id)


def test_group_objects_list_linked_objects_with_their_addresses() -> None:
    tables = RawGroupCommunication(
        device_address=None,
        group_addresses=[0x0B02, 0x0C00],
        links=[
            DecodedLink(0x0C00, 290, False),
            DecodedLink(0x0B02, 20, True),
            DecodedLink(0x1820, 290, False),
        ],
        group_objects={20: _object(20, r=True, c=True, t=True)},
    )
    assert group_objects(tables) == [
        GroupObjectInfo(20, "1 bit", "R-CT--", (0x0B02,)),
        GroupObjectInfo(290, None, None, (0x0C00, 0x1820)),
    ]


def test_sections_leave_out_unread_values() -> None:
    info = DeviceInfo(
        individual_address="1.0.27",
        mask_version=0x07B0,
        manufacturer_id=0x00FA,
        serial_number=bytes.fromhex("00FAA7581922"),
        firmware_version=0x000D,
        programming_mode=False,
        application=AppId("M-00FA", 0xA012, 0x51),
        application_load_state=LoadState.LOADED,
        address_table_load_state=LoadState.LOADED,
        group_objects=[GroupObjectInfo(20, "1 bit", "R-CT--", (0x0B02,))],
    )
    sections = device_info_sections(
        info,
        manufacturers={"M-00FA": "KNX Association"},
        application_name="LED-Dimmer",
        group_address=lambda value: f"{value >> 11}/{(value >> 8) & 7}/{value & 0xFF}",
    )
    assert [title for title, _ in sections] == [
        "General",
        "Application Program",
        "Group Communication",
    ]
    general = dict(sections[0][1])
    assert general["Mask Version"] == "07B0"
    assert general["Device Manufacturer"] == "KNX Association"
    assert general["Serial Number"] == "00FA:A7581922"
    assert general["Firmware Version"] == "[0] 0.13"
    assert general["Programming Mode"] == "Off"
    assert "Order Number" not in general
    assert sections[1][1] == [
        ("Application Program", "KNX Association LED-Dimmer"),
        ("Application Version", "5.1"),
        ("Load State", "Loaded"),
    ]
    assert sections[2][1] == [
        ("Address Table Load State", "Loaded"),
        ("Obj#20 (1 bit, R-CT--)", "1/3/2"),
    ]


def test_the_load_state_of_a_filter_table_is_shown() -> None:
    def rows(state: LoadState | None) -> list[tuple[str, str]]:
        info = DeviceInfo(
            individual_address="1.1.0",
            mask_version=0x0912,
            filter_table_load_state=state,
        )
        sections = device_info_sections(
            info, manufacturers={}, application_name=None, group_address=str
        )
        return [row for _title, rows in sections for row in rows]

    assert ("Filter Table Load State", "Loading") in rows(LoadState.LOADING)
    assert not any(label.startswith("Filter Table") for label, _ in rows(None))


def test_device_info_items_are_not_merged_with_downloads() -> None:
    started: list[QueueItem] = []
    futures: list[Future[Any]] = []
    finished: list[tuple[QueueItem, Any]] = []

    def start(item: QueueItem) -> Future[Any]:
        started.append(item)
        futures.append(Future())
        return futures[-1]

    queue = ProgramQueue(
        is_busy=lambda: bool(futures) and not futures[-1].done(),
        start=start,
        on_finished=lambda item, result: finished.append((item, result)),
    )
    queue.enqueue(
        QueueItem(node_id=1, address="1.0.27", name="D", scope=None, device_info=False)
    )
    queue.enqueue(QueueItem(node_id=2, address="1.0.28", name="E", scope=None))
    queue.enqueue(
        QueueItem(node_id=2, address="1.0.28", name="E", scope=None, device_info=True)
    )
    assert len(queue.active) == 3
    futures[0].set_result("info")
    assert finished == [(started[0], "info")]
    assert started[0].state is OperationState.FINISHED


def test_system_b_masks() -> None:
    assert is_system_b(0x07B0)
    assert is_system_b(0x57B0)
    assert not is_system_b(0x0705)
    assert not is_system_b(None)


def test_sections_compare_with_the_project() -> None:
    info = DeviceInfo(
        individual_address="1.0.27",
        programming_mode=True,
        error_code=0,
        application=AppId("M-00FA", 0xA012, 0x51),
        group_objects=[
            GroupObjectInfo(1, "1 bit", "", (0x0B02,)),
            GroupObjectInfo(2, "1 bit", "", (0x0B03,)),
        ],
    )
    sections = device_info_sections(
        info,
        manufacturers={},
        application_name=None,
        group_address=str,
        project_application=AppId("M-00FA", 0xA012, 0x50),
        expected={1: {0x0B02}, 2: {0x0B04}},
    )
    general = dict(sections[0][1])
    assert isinstance(general["Programming Mode"], Toned)
    assert general["Programming Mode"].tone == "differs"
    assert general["Status"] == "no fault reported"
    assert general["Status"].tone == "ok"
    version = dict(sections[1][1])["Application Version"]
    assert version.startswith("5.1") and "5.0" in version
    assert version.tone == "differs"
    objects = dict(sections[2][1])
    assert objects["Obj#1 (1 bit)"].tone == "ok"
    assert objects["Obj#2 (1 bit)"].tone == "differs"


@pytest.mark.parametrize(
    "project",
    [
        AppId("M-00FA", 0xA011, 0x60),
        # Another application with the same version.
        AppId("M-00FA", 0xA011, 0x51),
        AppId("M-0083", 0xA012, 0x51),
    ],
)
def test_another_application_is_marked_instead_of_its_version(project: AppId) -> None:
    info = DeviceInfo(
        individual_address="1.0.27", application=AppId("M-00FA", 0xA012, 0x51)
    )
    sections = device_info_sections(
        info,
        manufacturers={},
        application_name=None,
        group_address=str,
        project_application=project,
        project_application_label="Dimmer V6.0",
    )
    rows = dict(sections[1][1])
    # The versions of two applications say nothing about each other.
    assert rows["Application Version"] == "5.1"
    assert not isinstance(rows["Application Version"], Toned)
    application = rows["Application Program"]
    assert application.startswith("M-00FA A012 51") and "Dimmer V6.0" in application
    assert isinstance(application, Toned) and application.tone == "differs"


def test_the_application_of_the_project_is_not_marked() -> None:
    app_id = AppId("M-00FA", 0xA012, 0x51)
    sections = device_info_sections(
        DeviceInfo(individual_address="1.0.27", application=app_id),
        manufacturers={},
        application_name="Dimmer",
        group_address=str,
        project_application=app_id,
        project_application_label="Dimmer V5.1",
    )
    assert sections[1][1] == [
        ("Application Program", "M-00FA Dimmer"),
        ("Application Version", "5.1"),
    ]


def test_the_application_is_read_from_its_id() -> None:
    expected = AppId("M-0083", 0x0139, 0x20)
    assert application_of_id("M-0083_A-0139-20-1A2B") == expected
    # An application of the catalog that belongs to an OEM.
    assert application_of_id("M-0083_A-0139-20-1A2B-O0072") == expected
    assert application_of_id("HP-1") is None


_READ, _OTHER = bytes.fromhex("0008874007E0"), bytes.fromhex("0008874007E1")
_PLACEHOLDER = bytes(6)


@pytest.mark.parametrize(
    ("version", "stored", "read", "text"),
    [
        # The device runs another version: the project keeps its serial number.
        (0x10, _OTHER, _READ, S.READOUT_DIFFERS_FROM_PROJECT),
        # It runs the project's application: the serial number read is stored.
        (0x21, _OTHER, _READ, S.READOUT_REPLACED_IN_PROJECT),
        (0x21, _READ, _READ, None),
        (0x21, None, _READ, None),
        # One that cannot tell the device apart says nothing.
        (0x10, _OTHER, _PLACEHOLDER, None),
        (0x10, _PLACEHOLDER, _READ, None),
    ],
)
def test_another_serial_number_is_marked(
    tmp_path: Path, version: int, stored: bytes | None, read: bytes, text: str | None
) -> None:
    from editor_mcp.tests.server_support import _build_ctx

    from editor_gui.plugins.project.tests.device_reuse_support import _project
    from xknxeditor.app.plugins.project.operations_service import OperationsService

    project, (node_id, _other) = _project(tmp_path)
    try:
        api = replace(_build_ctx(tmp_path).api, project=project)
        operations = OperationsService(api)
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        if stored is not None:
            operations.set_serial_number(device, stored)
        item = QueueItem(
            node_id=node_id,
            address="1.1.1",
            name="A",
            scope=None,
            device_info=False,
            download_target=DownloadTarget.capture(project, device),
        )
        operations._on_operation_finished(  # pyright: ignore[reportPrivateUsage]
            item,
            DeviceInfo(
                individual_address="1.1.1",
                serial_number=read,
                application=AppId("M-0008", 0x7072, version),
            ),
        )
        assert item.details is not None
        general, program, *_ = item.details
        # The project has V2.1 of the application.
        mark = dict(program[1])["Application Version"]
        assert isinstance(mark, Toned) is (version != 0x21)
        assert version == 0x21 or "V2.1" in mark
        value = dict(general[1])["Serial Number"]
        if text is None:
            assert value == serial_text(read)
            assert not isinstance(value, Toned)
        else:
            assert value == f"{serial_text(read)}  " + text.format(
                value=serial_text(stored)
            )
            assert isinstance(value, Toned) and value.tone == "differs"
    finally:
        project.close()


def test_another_application_names_the_one_of_the_project(tmp_path: Path) -> None:
    from editor_mcp.tests.server_support import _build_ctx

    from editor_gui.plugins.project.tests.device_reuse_support import _project
    from xknxeditor.app.plugins.project.operations_service import OperationsService

    project, (node_id, _other) = _project(tmp_path)
    try:
        api = replace(_build_ctx(tmp_path).api, project=project)
        device = project.find_device_by_node_id(node_id)
        assert device is not None and device.app is not None
        item = QueueItem(
            node_id=node_id,
            address="1.1.1",
            name="A",
            scope=None,
            device_info=False,
            download_target=DownloadTarget.capture(project, device),
        )
        OperationsService(api)._on_operation_finished(  # pyright: ignore[reportPrivateUsage]
            item,
            DeviceInfo(
                individual_address="1.1.1", application=AppId("M-0008", 0x7073, 0x21)
            ),
        )
        rows = dict(dict(item.details)["Application Program"])
        assert device.app.name in rows["Application Program"]
        assert "V2.1" in rows["Application Program"]
        assert not isinstance(rows["Application Version"], Toned)
    finally:
        project.close()


# The project's application is M-0008 7072 21; a download may write 0002 as its manufacturer.
_PATCHED = AppId("M-0002", 0x7072, 0x21)


@pytest.fixture
def house(tmp_path: Path) -> Iterator[SimpleNamespace]:
    """A project device, and ``patch(bool)`` to set its application's option."""
    from editor_mcp.tests.server_support import _build_ctx

    from editor_gui.plugins.project.tests.device_reuse_support import _project
    from xknxeditor.app.plugins.project.operations_service import OperationsService

    project, (node_id, _other) = _project(tmp_path)
    device = project.find_device_by_node_id(node_id)
    assert device is not None and device.app is not None
    # Held, so that the option set below stays.
    program = device.app.program

    def patch(value: bool) -> None:
        program.static.options = ApplicationProgramStaticOptions(
            legacy_patch_manufacturer_id_in_task_segment=value
        )

    patch(True)
    api = replace(_build_ctx(tmp_path).api, project=project)
    yield SimpleNamespace(
        project=project,
        device=device,
        app=device.app,
        program=program,
        patch=patch,
        operations=OperationsService(api),
    )
    project.close()


def _finish(house: SimpleNamespace, application: AppId) -> dict[str, str]:
    """A readout of a device that runs ``application``, as its Application Program rows."""
    item = QueueItem(
        node_id=house.device.node_id,
        address="1.1.1",
        name="A",
        scope=None,
        device_info=False,
        download_target=DownloadTarget.capture(house.project, house.device),
    )
    house.operations._on_operation_finished(
        item,
        DeviceInfo(
            individual_address="1.1.1", serial_number=_READ, application=application
        ),
    )
    assert item.details is not None
    return dict(dict(item.details)["Application Program"])


def test_a_patched_manufacturer_is_the_projects_application(
    house: SimpleNamespace,
) -> None:
    patched = _finish(house, _PATCHED)
    assert house.operations.project_serial(house.device.node_id) == _READ
    assert not any(isinstance(value, Toned) for value in patched.values())
    # Shown like one with its own manufacturer.
    assert patched == _finish(house, replace(_PATCHED, manufacturer_id="M-0008"))


@pytest.mark.parametrize(
    ("flag", "application"),
    [
        (False, _PATCHED),
        (None, _PATCHED),
        (True, replace(_PATCHED, application_number=0x7073)),
        (True, replace(_PATCHED, application_version=0x22)),
        (True, replace(_PATCHED, manufacturer_id="M-0003")),
    ],
)
def test_another_application_is_not_taken_for_a_patched_one(
    house: SimpleNamespace, flag: bool | None, application: AppId
) -> None:
    if flag is None:
        house.program.static.options = None
    else:
        house.patch(flag)
    assert not reports_application(house.app, application)
    rows = _finish(house, application)
    assert house.operations.project_serial(house.device.node_id) is None
    assert isinstance(rows["Application Program"], Toned)
    # The catalog has the project's product, which 0002 alone does not name.
    assert house.operations._resolve_application(house.device, application) is None


def test_an_id_that_names_no_application_matches_none(house: SimpleNamespace) -> None:
    app = SimpleNamespace(id="HP-1", program=house.program)
    assert not reports_application(app, _PATCHED)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize("flag", [True, False])
async def test_the_tables_are_read_with_a_patched_manufacturer(
    house: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, flag: bool
) -> None:
    house.patch(flag)
    read_with: list[object] = []

    class Programmer:
        """A device with mask 0705, whose tables are only found through its application."""

        max_apdu_length = 15

        def __init__(self, *_: object, **__: object) -> None: ...

        async def read_device_descriptor(self) -> int:
            return 0x0705

        def __getattr__(self, _name: str) -> Any:
            async def refuse(*_: object, **__: object) -> object:
                raise VerificationError("refused")

            return refuse

    class Manager:
        async def open(self) -> object:
            return object()

        async def close(self) -> None: ...

    async def read_application_id(*_: object, **__: object) -> AppId:
        return _PATCHED

    async def read_group_communication(
        _programmer: object, application: object, **_: object
    ) -> RawGroupCommunication:
        read_with.append(application)
        return RawGroupCommunication(None, [0x0801], [DecodedLink(0x0801, 5, True)], {})

    monkeypatch.setattr("xknxeditor.recover.read_application_id", read_application_id)
    monkeypatch.setattr(
        "xknxeditor.recover.read_group_communication", read_group_communication
    )
    monkeypatch.setattr("xknxeditor.download.DeviceProgrammer", Programmer)
    monkeypatch.setattr(
        "xknxeditor.download.session.management_session", lambda *_: Manager()
    )
    info = await read_device_info(
        None,  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
        "1.1.1",
        functools.partial(house.operations._resolve_application, house.device),
        group_communication=True,
    )
    assert read_with == ([house.app] if flag else [])
    assert info.application_unknown is not flag
    assert info.group_objects_read is flag


def test_long_values_wrap_in_a_narrow_panel(monkeypatch: pytest.MonkeyPatch) -> None:
    from imgui_bundle import imgui

    from editor_gui.plugins.project.ui import program_queue as panel

    note = "differs from the project: MDT IP Interface with Secure V2.0"
    sections = [("General", [("Serial Number", Toned(note, "differs"))])]
    ends: list[tuple[float, float]] = []
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(800, 600)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        real = imgui.text_colored

        def text_colored(color: Any, text: str) -> None:
            real(color, text)
            ends.append((imgui.get_item_rect_max().x, imgui.get_item_rect_size().y))

        monkeypatch.setattr(panel.imgui, "text_colored", text_colored)
        for _ in range(3):
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(300, 400))
            imgui.begin("Operations")
            panel._render_result(sections)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage, reportArgumentType]
            line = imgui.get_text_line_height()
            imgui.end()
            imgui.end_frame()
        right, height = ends[-1]
        assert right <= 300
        assert height > line
    finally:
        imgui.destroy_context(context)


def test_unknown_application_is_reported_in_group_communication() -> None:
    info = DeviceInfo(individual_address="1.1.5", application_unknown=True)
    sections = device_info_sections(
        info, manufacturers={}, application_name=None, group_address=str
    )
    assert sections[-1][0] == "Group Communication"
    assert "not in the catalog" in sections[-1][1][-1][1]


def test_objects_the_device_has_no_group_address_for_differ() -> None:
    # The project links objects 45 and 133; the device holds only 133's group address.
    info = DeviceInfo(
        individual_address="1.0.47",
        group_objects=[GroupObjectInfo(133, "1 bit", "", (0x1820,))],
        group_objects_read=True,
    )
    sections = device_info_sections(
        info,
        manufacturers={},
        application_name=None,
        group_address=str,
        expected={45: {0x0016}, 133: {0x1820}, 200: set()},
    )
    objects = sections[-1][1]
    assert [label for label, _ in objects] == ["Obj#45", "Obj#133 (1 bit)"]
    missing = dict(objects)["Obj#45"]
    assert missing == "-"
    assert isinstance(missing, Toned) and missing.tone == "differs"


def test_without_the_tables_read_no_object_is_listed() -> None:
    info = DeviceInfo(individual_address="1.0.47", group_communication_error="timeout")
    sections = device_info_sections(
        info,
        manufacturers={},
        application_name=None,
        group_address=str,
        expected={45: {0x0016}},
    )
    assert not any(
        label.startswith("Obj#") for _, rows in sections for label, _ in rows
    )
