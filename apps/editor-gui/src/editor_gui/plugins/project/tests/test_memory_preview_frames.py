"""The open Memory Preview encodes a device once, and again as soon as its image can have changed."""

from __future__ import annotations

import contextlib
import random
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from sqlalchemy import event

from editor_gui.plugins.project.tests.application_change_support import _setup
from editor_gui.plugins.project.ui.memory_preview import MemoryPreviewWindow
from xknxeditor.app.device import Device
from xknxeditor.app.memory_read import preview_segments
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter

_GIRA_APP = "M-0008_A-7072-21-5CC3-O000A"
_APP = "M-00FA_A-0001-01-0000"
_SEGMENT = f"{_APP}_RS-04-00000"
# A number at offset 0 (default 5), and a text at offset 2 (default "n=1").
_NUMBER = f"{_APP}_P-5_R-5"
_TEXT = f"{_APP}_P-6_R-6"


def _fixture(name: str) -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "packages" / "prod" / "tests" / "fixtures" / name
        if candidate.exists():
            return candidate
    raise FileNotFoundError(name)


def _text_application() -> Any:
    """An application with a number and a text in memory, encoded with the project's codepage."""
    xml = _fixture("calculations_application.xml").read_text(encoding="utf-8")
    code = (
        f'<Code><RelativeSegment Id="{_SEGMENT}" Offset="0" Size="22" '
        'LoadStateMachine="4" /></Code>'
    )
    xml = xml.replace("<Static>", f"<Static>{code}", 1)
    for number, offset, value in ((5, 0, "5"), (6, 2, "n=1")):
        start = xml.index(f'<Parameter Id="{_APP}_P-{number}"')
        end = xml.index("/>", start)
        assert f'Value="{value}"' in xml[start:end]
        memory = f'<Memory CodeSegment="{_SEGMENT}" Offset="{offset}" BitOffset="0" />'
        xml = f"{xml[:end]}>{memory}</Parameter>{xml[end + 2 :]}"
    xml = xml.replace(
        "</Static>",
        '<Options TextParameterEncodingSelector="UseProjectCodePage" /></Static>',
        1,
    )
    return parse_application_xml(xml.encode(), "M-00FA")[0]


def _image(number: int, text: bytes) -> dict[str, bytes]:
    return {_SEGMENT: number.to_bytes(2, "big") + text.ljust(20, b"\0")}


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    app = _text_application()
    for name, address in (("A", 5), ("B", 6)):
        assert proj.add_device("P-1", "HP-1", name, app, address=address) is not None
    yield proj
    proj.close()


@pytest.fixture
def frame() -> Iterator[Callable[[MemoryPreviewWindow], None]]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(900, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures

    def render(window: MemoryPreviewWindow) -> None:
        imgui.new_frame()
        window.render()
        imgui.end_frame()

    yield render
    imgui.destroy_context(context)


@pytest.fixture
def encoded(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[int]]:
    """The devices encoded and those a parameter map was built for."""
    calls: dict[str, list[int]] = {"encode_to_memory": [], "get_memory_param_map": []}
    for name, nodes in calls.items():
        real = getattr(Device, name)

        def counted(
            device: Device, _real: Any = real, _nodes: list[int] = nodes
        ) -> Any:
            _nodes.append(device.node_id)
            return _real(device)

        monkeypatch.setattr(Device, name, counted)
    return calls


def _window(project: ProjectService) -> MemoryPreviewWindow:
    window = MemoryPreviewWindow(
        lambda: project.devices,
        prepared_image=project.prepared_download,
        generation=lambda: project.generation,
    )
    window.open(project.devices[0])
    return window


def _param(window: MemoryPreviewWindow, offset: int) -> str:
    return window._param_maps[_SEGMENT][offset][1]


def test_frames_without_a_change_encode_once(project, frame, encoded) -> None:
    window = _window(project)
    for _ in range(5):
        frame(window)
        assert window._segments == _image(5, b"n=1")
        assert _param(window, 0) == "5"
    node = project.devices[0].node_id
    assert encoded == {"encode_to_memory": [node], "get_memory_param_map": [node]}


def test_an_edit_and_its_undo_and_redo_show_their_bytes(project, frame) -> None:
    window = _window(project)
    frame(window)
    project.set_param(project.devices[0], _TEXT, "abc")
    frame(window)
    assert window._segments == _image(5, b"abc")
    assert _param(window, 2) == "abc"
    assert project.undo()
    frame(window)
    assert window._segments == _image(5, b"n=1")
    assert _param(window, 2) == "n=1"
    assert project.redo()
    frame(window)
    assert window._segments == _image(5, b"abc")


def test_values_written_without_an_edit_are_shown(project, frame) -> None:
    window = _window(project)
    frame(window)
    device = project.devices[0]
    device.apply_param_values({_NUMBER: "258"})
    frame(window)
    assert window._segments == _image(258, b"n=1")
    # A script writes on the evaluator itself, and the device's own pages stay frozen meanwhile.
    ui = device.begin_script()
    assert ui is not None
    frame(window)
    ui.write_parameter(_TEXT, "script")
    frame(window)
    assert window._segments == _image(258, b"script")
    device.end_script()
    frame(window)
    assert window._segments == _image(258, b"script")


def test_nothing_is_kept_while_a_script_runs(project, frame, encoded) -> None:
    """The script evaluates on its own thread, so a frame can meet it halfway through a change."""
    window = _window(project)
    device = project.devices[0]
    assert device.begin_script() is not None
    for frames in (1, 2, 3):
        frame(window)
        assert len(encoded["encode_to_memory"]) == frames
        assert len(encoded["get_memory_param_map"]) == frames
    device.end_script()
    for _ in range(3):
        frame(window)
    assert len(encoded["encode_to_memory"]) == 4
    assert len(encoded["get_memory_param_map"]) == 4


def test_edits_tried_in_a_simulation_are_gone_after_it(project, frame) -> None:
    window = _window(project)
    ui = project.devices[0].dynamic_ui
    assert ui is not None
    frame(window)
    with ui.simulation():
        ui.apply_parameter_values({_NUMBER: "7"})
        frame(window)
        assert window._segments == _image(7, b"n=1")
    frame(window)
    assert window._segments == _image(5, b"n=1")


def test_the_code_page_changes_the_bytes_of_a_text(project, frame) -> None:
    project.set_project_code_page("iso-8859-7")
    project.set_param(project.devices[0], _TEXT, "Ω")
    window = _window(project)
    frame(window)
    assert window._segments == _image(5, b"\xd9")
    # Only the codepage changes: no parameter is evaluated again.
    project.set_project_code_page("utf-8")
    frame(window)
    assert window._segments == _image(5, "Ω".encode())
    assert project.undo()
    frame(window)
    assert window._segments == _image(5, b"\xd9")


def test_an_error_is_shown_until_the_value_is_corrected(project, frame) -> None:
    window = _window(project)
    frame(window)
    device = project.devices[0]
    device.apply_param_values({_NUMBER: "x"})
    for _ in range(3):
        frame(window)
        assert window._segments == {}
        assert window._encode_error is not None and "P-5_R-5" in window._encode_error
    device.apply_param_values({_NUMBER: "9"})
    frame(window)
    assert window._encode_error is None
    assert window._segments == _image(9, b"n=1")


def test_another_device_shows_its_own_bytes(project, frame) -> None:
    first, second = project.devices
    project.set_param(second, _TEXT, "second")
    window = _window(project)
    frame(window)
    assert window._segments == _image(5, b"n=1")
    # As the device selector and the button of the other device choose it.
    window._device = second
    frame(window)
    assert window._segments == _image(5, b"second")
    window.open(first)
    frame(window)
    assert window._segments == _image(5, b"n=1")


def test_a_released_or_replaced_device_is_shown_as_it_is_now(project, frame) -> None:
    window = _window(project)
    frame(window)
    device = project.devices[0]
    device.release_dynamic_ui()
    assert not device.evaluated
    frame(window)
    assert window._segments == _image(5, b"n=1")
    # The background evaluation puts another device in the place of this one.
    devices = [device]
    window = MemoryPreviewWindow(lambda: devices)
    window.open(device)
    frame(window)
    other = Device(device.node_id, device.name, device.app, device.individual_address)
    other.apply_param_values({_NUMBER: "3"})
    devices[0] = other
    frame(window)
    assert window._segments == _image(3, b"n=1")


def test_a_reopened_window_shows_the_edit_made_while_it_was_closed(
    project, frame
) -> None:
    window = _window(project)
    frame(window)
    window._show = False
    frame(window)
    project.set_param(project.devices[0], _TEXT, "later")
    frame(window)
    window.open(project.devices[0])
    frame(window)
    assert window._segments == _image(5, b"later")


@pytest.mark.parametrize("left", ["closed window", "closed project"])
def test_nothing_of_the_evaluation_is_kept_once_it_is_not_shown(left, frame) -> None:
    device = Device(1, "A", _text_application(), "1.1.1")
    devices = [device]
    window = MemoryPreviewWindow(lambda: devices)
    window.open(device)
    frame(window)
    assert window._kept is not None
    if left == "closed window":
        window._show = False
    else:
        devices.clear()
    frame(window)
    assert window._kept is None


def test_the_links_are_not_read_for_a_device_without_a_plug_in(
    tmp_path: Path,
    frame: Callable[[MemoryPreviewWindow], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its image holds the parameters only. For a coupler the links, the filter table and the
    security tables took long enough in each frame to stall the editor."""
    catalog, project, _ = _setup(tmp_path)
    collected: list[int] = []
    collect = project.group_communication_for

    def counted(device: Device) -> Any:
        collected.append(device.node_id)
        return collect(device)

    monkeypatch.setattr(project, "group_communication_for", counted)
    queries: list[str] = []

    def record(*args: Any) -> None:
        queries.append(str(args[2]))

    try:
        (device,) = project.devices
        com_object = next(co.db_id for co in device.com_objects if co.db_id is not None)
        address = project.create_group_address("1/0/1", "GA")
        assert address is not None
        assert project.link_com_object_to_ga(com_object, address) is not None
        window = _window(project)
        frame(window)
        assert window._segments
        assert project._pid is not None
        engine = project._svc._state(project._pid).engine
        event.listen(engine, "after_cursor_execute", record)
        for _ in range(3):
            frame(window)
        assert queries == []
        # Nor in the frame after a change.
        project.rename_group_address(address, "Other")
        frame(window)
        assert window._segments
        assert collected == []
    finally:
        project.close()
        catalog._service.close()


def test_a_prepared_image_is_asked_for_and_shown_in_every_frame(frame, encoded) -> None:
    device = Device(1, "A", _text_application(), "1.1.1")
    provided: list[bytes | None] = [b"one", b"two", None, b"three", None]
    images = iter(provided)

    def prepared(_device: Device) -> Any:
        data = next(images)
        if data is None:
            return None
        segment = SimpleNamespace(address=0x4000, data=data)
        return SimpleNamespace(
            image=SimpleNamespace(application_segments=(), segments=(segment,))
        )

    window = MemoryPreviewWindow(lambda: [device], prepared_image=prepared)
    window.open(device)
    for data in provided:
        frame(window)
        assert window._segments == (
            _image(5, b"n=1") if data is None else {"0x4000": data}
        )
        assert _param(window, 0) == "5"
    assert next(images, "asked every time") == "asked every time"
    assert encoded == {"encode_to_memory": [1], "get_memory_param_map": [1]}


def test_a_failing_provider_shows_its_error_and_not_the_kept_image(frame) -> None:
    device = Device(1, "A", _text_application(), "1.1.1")
    problems: list[str | None] = [None, "no preflight", None]
    answers = iter(problems)

    def prepared(_device: Device) -> None:
        problem = next(answers)
        if problem is not None:
            raise ValueError(problem)

    window = MemoryPreviewWindow(lambda: [device], prepared_image=prepared)
    window.open(device)
    for problem in problems:
        frame(window)
        assert window._encode_error == problem
        assert window._segments == ({} if problem else _image(5, b"n=1"))


def _walk(nodes: Any) -> Iterator[UiNode]:
    for node in nodes:
        yield node
        yield from _walk(getattr(node, "children", ()))


def _choices(device: Device) -> list[tuple[str, list[str]]]:
    """The settings shown now with the values a drop-down or a number offers."""
    ui = device.dynamic_ui
    assert ui is not None
    found: list[tuple[str, list[str]]] = []
    for node in _walk(device.get_ui()):
        if not isinstance(node, UiParameter):
            continue
        choice = ui.indexer.type_of(ui.local_ref_id(node.ref_id))
        values = [str(e.value) for e in getattr(choice, "enumeration", [])]
        if not values and hasattr(choice, "min_inclusive"):
            low, high = int(choice.min_inclusive), int(choice.max_inclusive)
            values = [str(low), str((low + high) // 2), str(high)]
        if len(values) > 1:
            found.append((node.ref_id, values))
    return found


@pytest.mark.parametrize("seed", range(2))
def test_random_edits_never_show_an_old_image(
    seed: int, tmp_path: Path, frame: Callable[[MemoryPreviewWindow], None]
) -> None:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_fixture("gira_2gang_button_interface.knxprod"))
    product = next(p for p in catalog.get_products() if p.application_id == _GIRA_APP)
    app = catalog.get_application(_GIRA_APP)
    assert app is not None
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx")
    for name in ("A", "B"):
        project.add_device(
            product.product_ref_id, product.hardware2program_ref_id, name, app
        )
    window = _window(project)
    rng = random.Random(seed)
    images: set[bytes] = set()

    def edit() -> None:
        device = rng.choice(project.devices)
        ref, values = rng.choice(_choices(device))
        # A refused edit leaves the state as it was, and so the image.
        with contextlib.suppress(ValueError):
            project.set_param(device, ref, rng.choice(values))

    def write() -> None:
        device = rng.choice(project.devices)
        ref, values = rng.choice(_choices(device))
        device.apply_param_values({ref: rng.choice([*values, None])})

    def flag() -> None:
        device = rng.choice(project.devices)
        objects = [c for c in device.get_visible_com_objects() if c.db_id is not None]
        if objects:
            co = rng.choice(objects)
            project.set_flag(device, co.id, "read", not co.flags.read)

    def undo() -> None:
        project.undo()
        if len(project.devices) < 2:
            project.redo()  # Not the devices themselves.

    steps: list[Callable[[], Any]] = [
        *[edit] * 5,
        write,
        flag,
        undo,
        undo,
        project.redo,
        lambda: window.open(rng.choice(project.devices)),
        lambda: rng.choice(project.devices).release_dynamic_ui(),
        lambda: None,
    ]
    for _ in range(60):
        rng.choice(steps)()
        frame(window)
        shown = cast(Device, window._device)
        fresh = preview_segments(shown, None)
        assert window._segments == {key: s.data for key, s in fresh.items()}
        assert window._param_maps == shown.get_memory_param_map()
        images.update(window._segments.values())
    # The edits did reach the memory.
    assert len(images) > 5
    project.close()


def test_the_window_forgets_its_device_only_when_the_project_closes(
    project, frame
) -> None:
    window = _window(project)
    frame(window)
    device = window._device
    assert device is not None
    window._get_devices = lambda: []  # another thread works on the project
    frame(window)
    assert window._device is device

    window.release()
    assert window._device is None
    assert not window._segments and not window._param_maps
    frame(window)
