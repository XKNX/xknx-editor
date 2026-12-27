"""What each symbol edit changes, what it leaves alone, and what undo brings back."""

import shutil
from collections.abc import Callable
from concurrent.futures import Future
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from packages.vendor.tests.mdt_symbol_resources_support import symbol_archive
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import OperationState, ProgramQueue
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.mdt_service_support import add_device
from xknxeditor.app.plugins.project.tests.mdt_service_support import project as project
from xknxeditor.vendor.mdt import encode_symbol, profile_for_application
from xknxeditor.vendor.mdt.layout import parameter_map
from xknxeditor.vendor.mdt.symbols import export_symbol_library

PUSH_BUTTON = "M-0083_A-008A-11-0000"  # 36 slots, the first two reserved, two libraries
CENTRAL = "M-0083_A-0054-14-0D63"  # 20 slots, one library
LAYOUT = "M-0083_A-018C-10-0000"
OLD = encode_symbol(bytes(4096))
NEW = encode_symbol(b"\xff" * 4096)


def pixels(slot: int) -> bytes:
    """An image of its own for every slot: one black row and one black pixel."""
    image = bytearray(b"\xff" * 4096)
    image[64 * slot : 64 * slot + 64] = bytes(64)
    image[4095 - slot] = 0
    return bytes(image)


def stored(project: ProjectService, node: int) -> dict[str, bytes]:
    """All data of the configuration app the project holds for the device."""
    device = project.find_device_by_node_id(node)
    assert device is not None and project._pid is not None
    profile = project.mdt_dca_profile(device)
    assert profile is not None
    return dict(project._svc.device_addin_data(project._pid, node, profile.app_id))


def changed(before: dict[str, bytes], after: dict[str, bytes]) -> set[str]:
    return {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}


def keys(*slots: int) -> set[str]:
    return {f"Symbol_{slot}_{kind}" for slot in slots for kind in ("bmp", "data")}


def push_button(project: ProjectService, address: int = 5) -> int:
    """A device with a symbol of its own in every slot, also the reserved ones, the newer
    library selected and an entry the editor does not know."""
    node = add_device(project, PUSH_BUTTON, address=address)
    target = project.prepare_mdt_symbol_read(node)
    project.apply_mdt_symbol_read(
        target, {slot: encode_symbol(pixels(slot)) for slot in range(36)}
    )
    assert project._pid is not None
    project._svc.set_device_addin_data(
        project._pid, node, "M0083-A0041", {"Lib": b"\x01", "Other": b"kept"}
    )
    project._bump(structural=False)
    return node


def push_button_library() -> bytes:
    return symbol_archive(app_id="M0083-A0041", application=PUSH_BUTTON)


def custom_library(app_id: str = PUSH_BUTTON) -> bytes:
    """A library file with the images of the next slot each."""
    profile = profile_for_application(app_id)
    assert profile is not None
    return export_symbol_library(
        {slot: encode_symbol(pixels(slot + 1)) for slot in range(profile.slots)},
        profile,
    )


def damaged(archive: bytes, member: str) -> bytes:
    """``archive`` compressed, with a compressed block of ``member`` that is no longer one."""
    output = BytesIO()
    with (
        ZipFile(BytesIO(archive)) as source,
        ZipFile(output, "w", ZIP_DEFLATED) as target,
    ):
        for name in source.namelist():
            target.writestr(name, source.read(name))
        start = target.getinfo(member).header_offset + 30 + len(member)
    data = bytearray(output.getvalue())
    data[start] = 0xFF
    return bytes(data)


def test_each_edit_changes_exactly_its_slots(project: ProjectService) -> None:
    node = push_button(project)
    neighbour = push_button(project, address=6)
    project.import_mdt_default_library(node, push_button_library())
    before = stored(project, node)
    untouched = stored(project, neighbour)

    def step(edit: Callable[[], None], expected: set[str]) -> dict[str, bytes]:
        cursor = project.cursor
        edit()
        after = stored(project, node)
        assert changed(before, after) == expected
        assert project.cursor == cursor + 1
        assert stored(project, neighbour) == untouched
        assert project.undo()
        assert stored(project, node) == before
        assert project.redo()
        assert stored(project, node) == after
        assert project.undo()
        return after

    after = step(lambda: project.set_mdt_symbol(node, 7, pixels(40).hex()), keys(7))
    assert after["Symbol_7_data"] == encode_symbol(pixels(40))
    after = step(lambda: project.set_mdt_symbol(node, 7, None), keys(7))
    assert not keys(7) & after.keys()
    # The newer library is selected, its pixels are all white.
    after = step(lambda: project.restore_mdt_symbol(node, 35), keys(35))
    assert after["Symbol_35_data"] == NEW
    # The reserved slots are no part of a library file.
    after = step(
        lambda: project.import_mdt_symbol_library(node, custom_library()),
        keys(*range(2, 36)),
    )
    for slot in range(2, 36):
        assert after[f"Symbol_{slot}_data"] == encode_symbol(pixels(slot + 1))
    after = step(
        lambda: project.load_mdt_default_symbols(node, new_library=False),
        keys(*range(36)) | {"Lib"},
    )
    assert after == {"Lib": b"\x00", "Other": b"kept"}
    after = step(lambda: project.set_mdt_symbol_library(node, False), {"Lib"})
    assert after["Lib"] == b"\x00"


def test_exported_library_gives_the_same_symbols_again(project: ProjectService) -> None:
    node = push_button(project)
    before = stored(project, node)
    archive = project.export_mdt_symbol_library(node)
    for slot in range(2, 36):
        project.set_mdt_symbol(node, slot, None)
    project.import_mdt_symbol_library(node, archive)
    assert stored(project, node) == before
    # Inverted twice they are the same again, too.
    project.import_mdt_symbol_library(node, archive, invert=True)
    inverted = stored(project, node)
    assert changed(before, inverted) == keys(*range(2, 36))
    project.import_mdt_symbol_library(
        node, project.export_mdt_symbol_library(node), invert=True
    )
    assert stored(project, node) == before


def test_default_library_serves_all_matching_devices_and_changes_none(
    project: ProjectService,
) -> None:
    node = push_button(project)
    same = add_device(project, PUSH_BUTTON, address=6)
    other = add_device(project, CENTRAL, address=7)
    project.set_mdt_symbol(other, 0, pixels(3).hex())
    before = [stored(project, n) for n in (node, same, other)]
    cursor = project.cursor
    project.import_mdt_default_library(node, push_button_library())
    assert project.cursor == cursor + 1
    assert [stored(project, n) for n in (node, same, other)] == before
    for n, data in ((node, NEW), (same, OLD)):
        defaults = project.mdt_symbols(n)["defaults"]
        assert [s["slot"] for s in defaults] == list(range(36))
        assert {bytes.fromhex(s["data_hex"]) for s in defaults} == {data}
        assert project.mdt_symbols(n)["default_libraries"] == [False, True]
    assert project.mdt_symbols(other)["defaults"] == []
    assert project.undo()
    assert project.mdt_symbols(node)["defaults"] == []
    assert [stored(project, n) for n in (node, same, other)] == before


@pytest.mark.parametrize("kind", ["library", "defaults"])
@pytest.mark.parametrize(
    "content", ["empty", "text", "truncated", "damaged", "other device", "other kind"]
)
def test_unusable_file_changes_nothing(
    project: ProjectService, kind: str, content: str
) -> None:
    node = push_button(project)
    good = custom_library() if kind == "library" else push_button_library()
    if kind == "library":
        member, load = "Symbol_9.bmp", project.import_mdt_symbol_library
        other_device, other_kind = custom_library(CENTRAL), push_button_library()
    else:
        member = "images/New_Symbol_Lib_v_01/Symbol_9.data"
        load = project.import_mdt_default_library
        # Complete, but for another version of the application.
        other_device = symbol_archive(
            app_id="M0083-A0041", application="M-0083_A-008A-12-0000"
        )
        other_kind = custom_library()
    data = {
        "empty": b"",
        "text": b"no library",
        "truncated": good[: len(good) // 2],
        "damaged": damaged(good, member),
        "other device": other_device,
        "other kind": other_kind,
    }[content]
    before, view, cursor = (
        stored(project, node),
        project.mdt_symbols(node),
        project.cursor,
    )
    with pytest.raises(ValueError, match=r"\w"):
        load(node, data)
    assert project.cursor == cursor
    assert stored(project, node) == before
    assert project.mdt_symbols(node) == view
    # The same file, undamaged, is taken.
    load(node, good)
    assert project.cursor == cursor + 1


def test_slot_device_or_application_that_does_not_fit_is_refused(
    project: ProjectService,
) -> None:
    node = push_button(project)
    central = add_device(project, CENTRAL, address=6)
    layout = add_device(project, LAYOUT, address=7)
    other = add_device(project, "M-0083_A-0001-01-0000", address=8)
    missing = 999
    before, cursor = stored(project, node), project.cursor
    symbol = pixels(0).hex()

    for slot in (-1, 0, 1, 36, True, "2"):
        for value in (symbol, None):
            with pytest.raises(ValueError, match="outside"):
                project.set_mdt_symbol(node, slot, value)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="outside"):
        project.set_mdt_symbol(central, 20, symbol)
    for device in (layout, other, missing):
        for edit in (
            lambda n: project.set_mdt_symbol(n, 2, symbol),
            lambda n: project.load_mdt_default_symbols(n),
            lambda n: project.import_mdt_symbol_library(n, custom_library()),
            lambda n: project.import_mdt_default_library(n, push_button_library()),
            lambda n: project.export_mdt_symbol_library(n),
            lambda n: project.mdt_symbols(n),
            lambda n: project.prepare_mdt_symbol_read(n),
        ):
            with pytest.raises(ValueError, match="no MDT symbol"):
                edit(device)
        with pytest.raises(ValueError, match="not available"):
            project.restore_mdt_symbol(device, 2)
    for device in (central, layout, other, missing):
        with pytest.raises(ValueError, match="no selectable"):
            project.set_mdt_symbol_library(device, True)
    for wrong in (1, "yes", None):
        with pytest.raises(ValueError, match="boolean"):
            project.set_mdt_symbol_library(node, wrong)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="boolean"):
            project.load_mdt_default_symbols(node, new_library=wrong)  # type: ignore[arg-type]
    for device in (node, central, other, missing):
        with pytest.raises(ValueError, match="no MDT layout"):
            project.mdt_layout(device)
        with pytest.raises(ValueError, match="no MDT layout"):
            project.set_mdt_layout(device, 1, "Room", "V", [])
    assert project.cursor == cursor
    assert stored(project, node) == before


def test_symbols_and_layout_wait_for_the_programming(project: ProjectService) -> None:
    node = push_button(project)
    project.import_mdt_default_library(node, push_button_library())
    layout = layout_device(project, address=6)
    target = project.prepare_mdt_symbol_read(node)
    before, page, cursor = (
        stored(project, node),
        project.mdt_layout(layout),
        project.cursor,
    )
    refused: list[str] = []
    project.set_programming_guard(lambda _: "programming", refused.append)
    edits: tuple[Callable[[], None], ...] = (
        lambda: project.set_mdt_symbol(node, 2, None),
        lambda: project.restore_mdt_symbol(node, 2),
        lambda: project.set_mdt_symbol_library(node, False),
        lambda: project.load_mdt_default_symbols(node),
        lambda: project.import_mdt_symbol_library(node, custom_library()),
        lambda: project.set_mdt_layout(layout, 1, "Room", "V", []),
    )
    for edit in edits:
        edit()
    assert refused == ["programming"] * len(edits)
    with pytest.raises(ValueError, match="programming"):
        project.apply_mdt_symbol_read(target, dict.fromkeys(range(36), OLD))
    assert project.cursor == cursor
    assert stored(project, node) == before
    assert project.mdt_layout(layout) == page


@pytest.mark.parametrize("change", ["closed", "other project", "reopened", "address"])
@pytest.mark.parametrize("queued", [False, True], ids=["service", "queue"])
def test_late_symbol_readout_stays_out_of_a_changed_project(
    project: ProjectService, tmp_path: Path, change: str, queued: bool
) -> None:
    node = push_button(project)
    # The other project has the same device, with the same id, address and symbols.
    twin = tmp_path / "twin.xknx"
    project.close()
    shutil.copy(tmp_path / "project.xknx", twin)
    project.open(tmp_path / "project.xknx")

    read: Future[dict[int, bytes]] = Future()
    target = project.prepare_mdt_symbol_read(node)
    connection = SimpleNamespace(
        read_mdt_symbols=Mock(return_value=read), xknx=object()
    )
    plugin = SimpleNamespace(
        _api=SimpleNamespace(project=project, connection=connection),
        program_queue=ProgramQueue(
            is_busy=lambda: False,
            start=lambda item: item.action.start() if item.action else None,
        ),
    )
    item = OperationsService.enqueue_action(plugin, node, "read_mdt_symbols")  # type: ignore[arg-type]
    connection.read_mdt_symbols.assert_called_once()

    if change == "address":
        assert project.set_device_individual_address(node, "1.1.5", "1.1.9")
    else:
        project.close()
        if change == "other project":
            project.open(twin)
        elif change == "reopened":
            project.open(tmp_path / "project.xknx")
    before = None if change == "closed" else stored(project, node)
    cursor = project.cursor

    symbols = dict.fromkeys(range(36), OLD)
    if queued:
        read.set_result(symbols)
        assert item.state is OperationState.FAILED
        assert item.message
        assert item.result is None
    else:
        with pytest.raises(ValueError, match=r"changed|no MDT symbol"):
            project.apply_mdt_symbol_read(target, symbols)
    assert project.cursor == cursor
    if before is not None:
        assert stored(project, node) == before
    else:
        project.open(tmp_path / "project.xknx")
        assert stored(project, node)["Symbol_2_data"] == encode_symbol(pixels(2))


def layout_device(project: ProjectService, address: int = 5) -> int:
    """A device with one page in both orientations, two functions and a group object."""
    fields: dict[str, str] = {}
    for (param, ref), (field, _, _) in parameter_map().items():
        suffix = f"P-{param}_R-{max(1, ref)}"
        fields[suffix] = "Home" if field == "PageName" else "0"
    return add_device(
        project,
        LAYOUT,
        {2: {"P-1_R-1": "Light"}, 3: fields},
        group_object=True,
        address=address,
    )


def test_layout_is_one_step_that_leaves_links_and_the_other_orientation(
    project: ProjectService,
) -> None:
    node = layout_device(project)
    device = project.find_device_by_node_id(node)
    assert device is not None
    co = device.get_visible_com_objects()[0]
    assert co.db_id is not None
    group = project.create_group_address_value(0x0A01, "Light")
    assert group is not None
    project.link_com_object_to_ga(co.db_id, group, is_sending=True)

    def state() -> tuple[object, ...]:
        current = project.find_device_by_node_id(node)
        assert current is not None and current.dynamic_ui is not None
        layout = project._mdt_layout(node)[1]
        return (
            layout.pages("V"),
            layout.pages("H"),
            {
                ref: current.get_param_value(ref)
                for ref in current.dynamic_ui.parameter_ref_ids()
            },
            project._capture_links(current),
        )

    before = state()
    assert before[3] == [(1, "1 Bit", group, True)]
    cursor = project.cursor
    tiles = [
        {"x": 10, "y": 700, "kind": 2, "function": 0},
        {"x": 10, "y": 20, "kind": 2, "function": 1, "color": 1, "transparency": 29},
    ]
    project.set_mdt_layout(node, 1, "Room", "V", tiles)
    after = state()
    assert project.cursor == cursor + 1
    page = project.mdt_layout(node)["pages"][0]
    assert page["name"] == "Room"
    assert [(t["y"], t["function"], t["color"]) for t in page["tiles"]] == [
        (20, 1, 1),
        (700, 0, 0),
    ]
    # Every value of the page is stored, also the flag that it was laid out here.
    layout = project._mdt_layout(node)[1]
    assert layout.values[layout.refs[1, "", "DCAFlag", 0]] == "1"
    assert layout.changes(layout.pages("V")[0]) == {}
    horizontal = project._mdt_layout(node)[1].pages("H")[0]
    assert horizontal.tiles == ()
    assert after[3] == before[3]
    assert project.undo()
    assert state() == before
    assert project.redo()
    assert state() == after
    # One tile less: its place is free again.
    project.set_mdt_layout(node, 1, "Room", "V", tiles[:1])
    assert len(project.mdt_layout(node)["pages"][0]["tiles"]) == 1
    assert project.undo()
    assert state() == after


@pytest.mark.parametrize(
    ("page", "tile"),
    [
        (2, {"x": 10, "y": 20, "kind": 2}),
        (0, {"x": 10, "y": 20, "kind": 2}),
        (1, {"x": 700, "y": 20, "kind": 2}),
        (1, {"x": 10, "y": 20, "kind": 7}),
        (1, {"x": 10, "y": 20, "kind": 2, "color": 3}),
    ],
    ids=["page", "status page", "position", "size", "color"],
)
def test_layout_that_does_not_fit_changes_nothing(
    project: ProjectService, page: int, tile: dict[str, int]
) -> None:
    node = layout_device(project)
    before, cursor = project.mdt_layout(node), project.cursor
    with pytest.raises(ValueError, match=r"\w"):
        project.set_mdt_layout(node, page, "Room", "V", [tile])
    assert project.cursor == cursor
    assert project.mdt_layout(node) == before
