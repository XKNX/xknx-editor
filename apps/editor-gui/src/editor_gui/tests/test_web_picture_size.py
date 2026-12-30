"""Tests of the layout of the browser UI's pictures: their numbers are sorted so that they compress
well, arrive without any loss, and a list is sorted only when it is sent."""

from __future__ import annotations

import ctypes
import random
import struct
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from imgui_bundle import imgui
from starlette.testclient import TestClient

from editor_gui.tests.web_support import (
    _body,
    _chromium,
    _is_event,
    _Outage,
    _parse_frame,
    _receive_until,
    _serve,
    _ws,
)
from editor_gui.web import frames, server
from editor_gui.web.server import WebHub
from xknxeditor.app.tests.waiting import wait_until

_COMMAND = struct.pack("<ffffIIII", 0, 0, 640, 480, 7, 0, 0, 3)


@pytest.fixture
def context() -> Iterator[imgui.IO]:
    """A Dear ImGui context whose textures this backend handles."""
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1280, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield io
    imgui.destroy_context(ctx)


@pytest.fixture
def hub(tmp_path: Path) -> WebHub:
    return WebHub(tmp_path / "files")


@pytest.fixture
def packed(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """The lists sorted from now on."""
    lists: list[bytes] = []
    pack = frames._pack_list

    def counted(data: bytes, index_size: int) -> bytes:
        lists.append(data)
        return pack(data, index_size)

    monkeypatch.setattr(frames, "_pack_list", counted)
    return lists


def _render(mirror: frames.TextureMirror, *texts: str) -> list[bytes]:
    """One frame with a window per text, and a table of text in the last one."""
    imgui.get_io().delta_time = 1 / 60
    imgui.new_frame()
    for number, text in enumerate(texts):
        imgui.set_next_window_pos(imgui.ImVec2(10.0 + 400 * number, 10))
        imgui.set_next_window_size(imgui.ImVec2(390, 700))
        imgui.begin(f"Window {number}")
        imgui.text(text)
        imgui.end()
    imgui.render()
    return mirror.process(imgui.get_platform_io().textures)


def _render_table(mirror: frames.TextureMirror) -> None:
    imgui.get_io().delta_time = 1 / 60
    imgui.new_frame()
    imgui.set_next_window_pos(imgui.ImVec2(0, 0))
    imgui.set_next_window_size(imgui.ImVec2(1280, 800))
    imgui.begin("Devices")
    if imgui.begin_table("devices", 5, imgui.TableFlags_.borders):
        for row in range(35):
            for text in (
                f"1.1.{row}",
                f"Push-button {row * 7 % 31}",
                f"Room {row % 9}, floor {row % 3}",
                f"MDT-{row * 7919 % 10007}",
                "programmed" if row % 4 else "changed",
            ):
                imgui.table_next_column()
                imgui.text(text)
        imgui.end_table()
    imgui.end()
    imgui.render()
    mirror.process(imgui.get_platform_io().textures)


def _made_up_list(
    digest: bytes, vertices: int, indices: int, index_size: int, commands: int = 1
) -> frames.DrawList:
    """A list of any numbers at all, also those that are no floating-point number."""
    source = random.Random(f"{digest!r} {index_size}")
    data = (
        struct.pack("<III", vertices, indices, commands)
        + source.randbytes(vertices * 20 + indices * index_size)
        + _COMMAND * commands
    )
    return frames.DrawList(digest, data, index_size)


def _frame(index_size: int, *lists: frames.DrawList) -> frames.Frame:
    header = struct.pack("<BBHffffI", 1, index_size, 0, 0, 0, 640, 480, len(lists))
    return frames.Frame(header, lists)


_SIZES = ((4, 6), (5, 7), (1, 1), (0, 0), (300, 0), (0, 3), (1000, 1501))


def _made_up_frame(index_size: int) -> frames.Frame:
    return _frame(
        index_size,
        *(
            _made_up_list(
                bytes([index_size, number]) * 4, *size, index_size, number % 3
            )
            for number, size in enumerate(_SIZES)
        ),
    )


def _parts(item: frames.DrawList) -> tuple[bytes, bytes, bytes]:
    """The vertices, indices and commands of a list as ImGui has them."""
    vertices, indices, _ = struct.unpack_from("<III", item.data)
    index_start = 12 + vertices * 20
    end = index_start + indices * item.index_size
    return item.data[12:index_start], item.data[index_start:end], item.data[end:]


# --- without loss -----------------------------------------------------------------------------


@pytest.mark.parametrize("index_size", [2, 4])
def test_any_numbers_arrive_as_they_were(index_size: int) -> None:
    frame = _made_up_frame(index_size)
    parsed = _parse_frame(frame.body())
    assert parsed["index_size"] == index_size
    assert len(parsed["lists"]) == len(frame.lists)
    for got, item in zip(parsed["lists"], frame.lists, strict=True):
        vertices, indices, commands = _parts(item)
        assert got["vertex_bytes"] == vertices
        assert got["index_bytes"] == indices
        assert b"".join(struct.pack("<ffffIIII", *c) for c in got["commands"]) == (
            commands
        )


@pytest.mark.parametrize("scale", [1.0, 1.5])
def test_a_drawn_picture_arrives_as_it_was(context: imgui.IO, scale: float) -> None:
    mirror = frames.TextureMirror()
    for _ in range(3):
        _render_table(mirror)
    draw_data = imgui.get_draw_data()
    parsed = _parse_frame(frames.encode_frame(draw_data, 0, scale).body())
    assert parsed["lists"]
    moved = False
    for got, drawn in zip(parsed["lists"], draw_data.cmd_lists, strict=True):
        vertices = ctypes.string_at(
            drawn.vtx_buffer.data_address(), drawn.vtx_buffer.size() * 20
        )
        snapped = frames.snap_to_pixels(vertices, scale) if scale == 1.5 else vertices
        moved = moved or snapped != vertices
        assert got["vertex_bytes"] == snapped
        assert got["index_bytes"] == ctypes.string_at(
            drawn.idx_buffer.data_address(),
            drawn.idx_buffer.size() * parsed["index_size"],
        )
    assert moved == (scale == 1.5)


# --- small ------------------------------------------------------------------------------------


def test_a_table_of_text_needs_less_than_half(context: imgui.IO) -> None:
    mirror = frames.TextureMirror()
    for _ in range(3):
        _render_table(mirror)
    frame = frames.encode_frame(imgui.get_draw_data(), 0)
    as_drawn = frame.header + b"".join(
        b"\x00" + item.digest + item.data for item in frame.lists
    )
    before = len(zlib.compress(as_drawn, 1))
    now = len(frames.message(frames.KIND_FRAME, frame.body()))
    assert before > 10_000
    assert now * 2 <= before, f"{now} of {before} bytes"


# --- sorted only when sent --------------------------------------------------------------------


def test_an_unchanged_list_is_not_sorted_again(
    context: imgui.IO, packed: list[bytes]
) -> None:
    mirror = frames.TextureMirror()
    for _ in range(3):
        _render(mirror, "one", "unchanged")
    first = frames.encode_frame(imgui.get_draw_data(), 0)
    assert packed == []  # not while the app draws
    first.body()
    assert len(packed) == len(first.lists)
    packed.clear()

    _render(mirror, "two", "unchanged")
    second = frames.encode_frame(imgui.get_draw_data(), 0)
    parsed = _parse_frame(second.body(first.hashes))
    sent = [item["hash"] for item in parsed["lists"] if not item["kept"]]
    assert 0 < len(sent) < len(second.lists)
    assert packed == [item.data for item in second.lists if item.digest in sent]


def test_a_browser_that_left_out_a_frame_gets_the_list_sorted_before(
    context: imgui.IO, packed: list[bytes]
) -> None:
    mirror = frames.TextureMirror()
    for _ in range(3):
        _render(mirror, "one", "unchanged")
    first = frames.encode_frame(imgui.get_draw_data(), 0)
    first.body()
    _render(mirror, "two", "unchanged")
    second = frames.encode_frame(imgui.get_draw_data(), 0)
    # The other browser has neither of the frames.
    second.body()
    assert len(packed) == len(set(packed))
    assert len(packed) == len(first.hashes | second.hashes)


def test_two_browsers_get_a_list_sorted_once(hub: WebHub, packed: list[bytes]) -> None:
    lists = [_made_up_list(bytes([n]) * 8, 40, 60, 2) for n in range(3)]
    is_frame: Callable[[bytes], bool] = lambda m: m[0] == frames.KIND_FRAME  # noqa: E731
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as one,
        _ws(client) as two,
    ):
        for socket in (one, two):
            _receive_until(socket, _is_event("control"))
        for shown in (lists[:2], lists[1:]):
            hub.publish([], _frame(2, *shown))
            got = [_receive_until(socket, is_frame)[-1] for socket in (one, two)]
            assert got[0] == got[1]
            assert len(_parse_frame(_body(got[0])[1])["lists"]) == 2
    assert packed == [item.data for item in lists]


def test_lists_no_frame_shows_any_more_are_not_kept(context: imgui.IO) -> None:
    mirror = frames.TextureMirror()
    for _ in range(3):
        _render(mirror, "shown only once: 5702")
    frame = frames.encode_frame(imgui.get_draw_data(), 0)
    hashes = frame.hashes
    assert all(digest in frames._draw_lists for digest in hashes)
    del frame
    assert not any(digest in frames._draw_lists for digest in hashes)


# --- in the browser ---------------------------------------------------------------------------

# Keeps what the page gives to the graphics card.
_KEEP_ARRAYS = """
window.given = [];
const bufferData = WebGL2RenderingContext.prototype.bufferData;
WebGL2RenderingContext.prototype.bufferData = function (target, data, usage) {
  const bytes = new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  window.given.push([target === this.ARRAY_BUFFER ? "vertices" : "indices", data.constructor.name, [...bytes]]);
  return bufferData.call(this, target, data, usage);
};
"""


@pytest.mark.playwright
def test_the_page_has_the_arrays_of_the_server(hub: WebHub) -> None:
    with _chromium() as browser:
        page = browser.new_page()
        page.add_init_script(_KEEP_ARRAYS)
        page.goto(_serve(hub))
        wait_until(lambda: hub.size is not None)
        for index_size, array in ((2, "Uint16Array"), (4, "Uint32Array")):
            frame = _made_up_frame(index_size)
            page.evaluate("window.given = []")
            hub.publish([], frame)
            count = 2 * len(frame.lists)
            page.wait_for_function(f"() => window.given.length >= {count}")
            given: list[Any] = page.evaluate("window.given")[:count]
            for number, item in enumerate(frame.lists):
                vertices, indices, _ = _parts(item)
                assert given[2 * number] == ["vertices", "Uint32Array", [*vertices]]
                assert given[2 * number + 1] == ["indices", array, [*indices]]


def _white_picture(mirror: frames.TextureMirror) -> tuple[list[bytes], frames.Frame]:
    imgui.get_io().delta_time = 1 / 60
    imgui.new_frame()
    imgui.get_foreground_draw_list().add_rect_filled(
        imgui.ImVec2(0, 0), imgui.ImVec2(1280, 800), 0xFFFFFFFF
    )
    imgui.render()
    ordered = mirror.process(imgui.get_platform_io().textures)
    return ordered, frames.encode_frame(imgui.get_draw_data(), 0)


# Counts what each load of the page draws, beyond its reload.
_COUNT_DRAWN = """
const load = Number(sessionStorage.getItem("load") || 0) + 1;
sessionStorage.setItem("load", load);
const drawElements = WebGL2RenderingContext.prototype.drawElements;
WebGL2RenderingContext.prototype.drawElements = function (...args) {
  const key = "drawn" + load;
  sessionStorage.setItem(key, Number(sessionStorage.getItem(key) || 0) + 1);
  return drawElements.apply(this, args);
};
"""


@pytest.mark.playwright
def test_a_page_from_before_an_update_draws_nothing_of_the_new_layout(
    context: imgui.IO,
    hub: WebHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = (server._STATIC / "client.js").read_text(encoding="utf-8")
    old_script = script.replace(f"KIND_FRAME = {frames.KIND_FRAME}", "KIND_FRAME = 1")
    assert old_script != script
    with _chromium() as browser:
        network = _Outage(_serve(hub))
        page = browser.new_page()
        page.add_init_script(_COUNT_DRAWN)
        page.route(
            "**/client.js*",
            lambda route: route.fulfill(
                content_type="text/javascript", body=old_script
            ),
            times=1,
        )
        page.goto(network.url + network.path)
        wait_until(lambda: hub.size is not None)
        page.wait_for_function("() => window.xknxWebStats.events > 0")

        updated = WebHub(tmp_path / "updated")
        ordered, picture = _white_picture(updated.textures)
        updated.publish(ordered, picture)
        monkeypatch.setattr(server, "_PAGE_BUILD", "updated")
        network.restart(_serve(updated))

        page.wait_for_function("() => sessionStorage.getItem('drawn2')", timeout=15_000)
        assert page.evaluate("sessionStorage.getItem('drawn1')") is None
        assert page.evaluate("sessionStorage.getItem('load')") == "2"


def test_the_numbers_wrap_around() -> None:
    numbers = np.array([[0xFFFFFFFF, 0, 0x80000000, 1]], dtype="<u4")
    differences = [0xFFFFFFFF, 1, 0x80000000, 0x80000001]
    expected = b"".join(
        bytes(number >> 8 * place & 0xFF for number in differences)
        for place in range(4)
    )
    assert frames._pack_numbers(numbers) == expected
