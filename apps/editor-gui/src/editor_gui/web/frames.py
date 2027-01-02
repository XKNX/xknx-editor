"""Encode Dear ImGui's draw data and texture updates for the browser client.

Every message is one binary WebSocket message: a kind byte, then a zlib-compressed body
(little-endian throughout).

- **Frame** (``KIND_FRAME``): ``u8`` mouse cursor + 1 (0 = hidden), ``u8`` index size (2 or 4),
  ``u16`` 0, ``f32`` display x, y, width, height, ``u32`` draw-list count; per draw list ``u8``
  ``LIST_FULL`` or ``LIST_KEPT`` and its 8-byte content hash. A kept list is the one with that
  hash from the browser's previous frame (an unchanged window), so only changed lists travel. A
  full list follows with ``u32`` vertex, index and command counts, six blocks of numbers and per
  command ``f32`` clip rectangle[4], ``u32`` texture, vertex offset, index offset and element
  count. The blocks are the x, y, u, v (``f32``) and colour (``u32``) of all vertices, then all
  indices as ``u32``. They are sorted so that they compress well: each number is the difference
  between its 32 bits and those of the one before, as whole numbers that wrap around, and a block
  holds the lowest byte of all its numbers, then the second one of all, and so on.
- **Texture** (``KIND_TEXTURE``): ``u32`` id, ``u8`` operation, 3 padding bytes, ``u32`` texture
  width, height, then the rectangle x, y, width, height and its pixels. ``TEX_CREATE`` and
  ``TEX_UPDATE`` carry RGBA pixels of the rectangle, ``TEX_DESTROY`` none, ``TEX_ENCODED`` an
  encoded image (PNG) the browser decodes itself.
At a browser scale that is not a whole number (a zoom of 125 %, a display at 150 %), every
glyph and image is moved by less than a pixel so that it starts on a whole pixel of the
browser's display: text otherwise falls between pixel rows and columns and looks blurred.

- **Clipboard** (``KIND_CLIPBOARD``): the UTF-8 text the app copied.
- **Event** (``KIND_EVENT``): a UTF-8 JSON object for the page itself (file dialogs, downloads,
  links, control of the app).
"""

from __future__ import annotations

import ctypes
import hashlib
import itertools
import struct
import threading
import zlib
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

import numpy as np
from imgui_bundle import imgui

if TYPE_CHECKING:
    from collections.abc import Iterable

    import numpy.typing as npt

# Another number for every other layout of a frame (1 was the first one): a page still open from
# before an update then leaves out the frames that come until it has loaded itself again.
KIND_FRAME = 5
KIND_TEXTURE = 2
KIND_CLIPBOARD = 3
KIND_EVENT = 4

LIST_FULL = 0
LIST_KEPT = 1

TEX_CREATE = 1
TEX_UPDATE = 2
TEX_DESTROY = 3
TEX_ENCODED = 4

_VERTEX_SIZE = 20  # sizeof(ImDrawVert)
_VERTEX = np.dtype(
    [("x", "<f4"), ("y", "<f4"), ("u", "<f4"), ("v", "<f4"), ("col", "<u4")]
)
_FRAME_HEADER = struct.Struct("<BBHffffI")
_LIST_HEADER = struct.Struct("<III")
_LIST_REF = struct.Struct("<B8s")
_COMMAND = struct.Struct("<ffffIIII")
_TEXTURE_HEADER = struct.Struct("<IB3xIIIIII")
# Texture ids the browser knows; ImGui's own textures and encoded images share one sequence.
_texture_ids = itertools.count(1)


class TextureMessage(bytes):
    texture_id: int
    operation: int


def message(kind: int, body: bytes) -> bytes:
    """One wire message: the kind byte and the compressed body."""
    data = bytes((kind,)) + zlib.compress(body, 1)
    if kind == KIND_TEXTURE and len(body) >= _TEXTURE_HEADER.size:
        texture = TextureMessage(data)
        texture.texture_id, texture.operation = struct.unpack_from("<IB", body)
        return texture
    return data


def _index_size(draw_list: imgui.ImDrawList) -> int:
    """Bytes per ``ImDrawIdx`` (2 unless the build switched to 32-bit indices)."""
    buffer = draw_list.idx_buffer
    count = buffer.size()
    if count < 2:
        return 2
    raw = ctypes.string_at(buffer.data_address(), 4)
    first, second = struct.unpack("<HH", raw)
    return 2 if (first, second) == (buffer[0], buffer[1]) else 4


@dataclass(frozen=True, eq=False)
class DrawList:
    """One draw list as ImGui has it: the counts, vertices, indices and commands."""

    digest: bytes
    data: bytes
    index_size: int = 2

    @cached_property
    def packed(self) -> bytes:
        """The bytes for the browser (see the module docstring). Only the server thread asks for
        them, once a browser needs the list."""
        return _pack_list(self.data, self.index_size)


# The draw lists of the frames still in use, by their hash: a list that stays the same is one object
# in all of them, so it is packed once, whichever browser gets it with which frame.
_draw_lists: WeakValueDictionary[bytes, DrawList] = WeakValueDictionary()


@dataclass(frozen=True)
class Frame:
    """One encoded frame: its header and every draw list."""

    header: bytes
    lists: tuple[DrawList, ...]

    def same_as(self, other: Frame | None) -> bool:
        """Whether ``other`` draws exactly the same."""
        return (
            other is not None
            and other.header == self.header
            and [i.digest for i in other.lists] == [i.digest for i in self.lists]
        )

    def body(self, known: frozenset[bytes] = frozenset()) -> bytes:
        """The uncompressed message body; lists whose hash is in ``known`` are referenced only."""
        parts = [self.header]
        for item in self.lists:
            if item.digest in known:
                parts.append(_LIST_REF.pack(LIST_KEPT, item.digest))
            else:
                parts.append(_LIST_REF.pack(LIST_FULL, item.digest))
                parts.append(item.packed)
        return b"".join(parts)

    @property
    def hashes(self) -> frozenset[bytes]:
        return frozenset(item.digest for item in self.lists)


def encode_frame(
    draw_data: imgui.ImDrawData,
    cursor: int,
    scale: float = 1.0,
) -> Frame:
    """The frame of ``draw_data`` (see the module docstring), for a browser with ``scale``
    display pixels per unit."""
    lists = [draw_data.cmd_lists[i] for i in range(draw_data.cmd_lists.size())]
    index_size = next((_index_size(dl) for dl in lists if dl.idx_buffer.size() >= 2), 2)
    header = _FRAME_HEADER.pack(
        cursor + 1,
        index_size,
        0,
        draw_data.display_pos.x,
        draw_data.display_pos.y,
        draw_data.display_size.x,
        draw_data.display_size.y,
        len(lists),
    )
    encoded: list[DrawList] = []
    for draw_list in lists:
        data = _encode_list(draw_list, index_size, scale)
        digest = hashlib.blake2b(data, digest_size=8).digest()
        item = _draw_lists.get(digest)
        if item is None:
            item = _draw_lists[digest] = DrawList(digest, data, index_size)
        encoded.append(item)
    return Frame(header, tuple(encoded))


def _encode_list(
    draw_list: imgui.ImDrawList,
    index_size: int,
    scale: float,
) -> bytes:
    vertices = draw_list.vtx_buffer
    indices = draw_list.idx_buffer
    commands = draw_list.cmd_buffer
    vertex_bytes = ctypes.string_at(
        vertices.data_address(), vertices.size() * _VERTEX_SIZE
    )
    if scale != round(scale):
        vertex_bytes = snap_to_pixels(vertex_bytes, scale)
    parts = [
        _LIST_HEADER.pack(vertices.size(), indices.size(), commands.size()),
        vertex_bytes,
        ctypes.string_at(indices.data_address(), indices.size() * index_size),
    ]
    for i in range(commands.size()):
        command = commands[i]
        clip = command.clip_rect
        parts.append(
            _COMMAND.pack(
                clip.x,
                clip.y,
                clip.z,
                clip.w,
                int(command.get_tex_id()) & 0xFFFFFFFF,
                command.vtx_offset,
                command.idx_offset,
                command.elem_count,
            )
        )
    return b"".join(parts)


def _pack_list(data: bytes, index_size: int) -> bytes:
    """A list of :func:`_encode_list` with its numbers sorted for the compression, without loss."""
    vertex_count, index_count, _ = _LIST_HEADER.unpack_from(data)
    index_start = _LIST_HEADER.size + vertex_count * _VERTEX_SIZE
    command_start = index_start + index_count * index_size
    vertices = np.frombuffer(data[_LIST_HEADER.size : index_start], dtype="<u4")
    indices = np.frombuffer(data[index_start:command_start], dtype=f"<u{index_size}")
    return b"".join(
        (
            data[: _LIST_HEADER.size],
            _pack_numbers(vertices.reshape(vertex_count, _VERTEX_SIZE // 4).T),
            _pack_numbers(indices.astype("<u4").reshape(1, index_count)),
            data[command_start:],
        )
    )


def _pack_numbers(blocks: npt.NDArray[np.uint32]) -> bytes:
    """One block per row of 32-bit numbers: the differences, sorted by the place of their bytes."""
    differences = np.array(blocks, dtype="<u4", order="C")
    differences[:, 1:] -= blocks[:, :-1]
    split = differences.view(np.uint8).reshape(*blocks.shape, 4)
    return split.transpose(0, 2, 1).tobytes()


def snap_to_pixels(vertex_bytes: bytes, scale: float) -> bytes:
    """Move every glyph and image among the vertices so that its top left corner is on a whole
    pixel at ``scale`` pixels per unit. A glyph or an image is four vertices in a row that make a
    rectangle (top left, top right, bottom right, bottom left) on the screen and in the texture.
    The rest stays where it is: shapes of the white pixel, and the anti-aliased lines and rounded
    corners drawn from the texture, which take no height or no width of it."""
    vertices = np.frombuffer(vertex_bytes, dtype=_VERTEX).copy()
    if vertices.size < 4:
        return vertex_bytes
    x, y, u, v = (vertices[axis] for axis in ("x", "y", "u", "v"))
    tl, tr, br, bl = (slice(corner, vertices.size - 3 + corner) for corner in range(4))
    rect = (
        (y[tl] == y[tr])
        & (y[br] == y[bl])
        & (x[tl] == x[bl])
        & (x[tr] == x[br])
        & (v[tl] == v[tr])
        & (v[br] == v[bl])
        & (u[tl] == u[bl])
        & (u[tr] == u[br])
        & (u[tl] != u[tr])
        & (v[tl] != v[bl])
    )
    first = np.flatnonzero(rect)
    if first.size == 0:
        return vertex_bytes
    # Rectangles share no vertices: of overlapping matches, the first one counts.
    first = first[np.concatenate(([True], np.diff(first) >= 4))]
    for axis in (x, y):
        start = axis[first]
        shift = (np.round(start * scale) / scale - start).astype(np.float32)
        for corner in range(4):
            axis[first + corner] += shift
    return vertices.tobytes()


def texture_body(
    texture_id: int,
    operation: int,
    size: tuple[int, int],
    rect: tuple[int, int, int, int],
    pixels: bytes = b"",
) -> bytes:
    """The uncompressed body of a texture message."""
    return _TEXTURE_HEADER.pack(texture_id, operation, *size, *rect) + pixels


@dataclass
class _Mirror:
    """The browser's copy of one texture: its size and RGBA pixels (or the encoded image)."""

    width: int
    height: int
    pixels: bytearray
    encoded: bytes = b""


class TextureMirror:
    """Turns ImGui's texture requests into texture messages and keeps every texture's pixels, so a
    browser that connects later gets them all.

    :meth:`process` runs on the GUI thread each frame and marks the requests done, as a renderer
    backend does. :meth:`snapshot` runs on the server thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._textures: dict[int, _Mirror] = {}

    def process(self, textures: Iterable[imgui.ImTextureData]) -> list[bytes]:
        """Messages for every texture ImGui wants created, updated or destroyed."""
        out: list[bytes] = []
        for texture in textures:
            status = texture.status
            if status == imgui.ImTextureStatus.want_create:
                pixels = _rgba(texture, 0, 0, texture.width, texture.height)
                texture_id, msg = self.create(texture.width, texture.height, pixels)
                out.append(msg)
                texture.set_tex_id(texture_id)
                texture.set_status(imgui.ImTextureStatus.ok)
            elif status == imgui.ImTextureStatus.want_updates:
                texture_id = int(texture.get_tex_id())
                rect = texture.update_rect
                x, y, w, h = rect.x, rect.y, rect.w, rect.h
                pixels = _rgba(texture, x, y, w, h)
                out.append(self.update(texture_id, (x, y, w, h), pixels))
                texture.set_status(imgui.ImTextureStatus.ok)
            elif status == imgui.ImTextureStatus.want_destroy:
                texture_id = int(texture.get_tex_id())
                out.append(self.destroy(texture_id))
                texture.set_tex_id(0)
                texture.set_status(imgui.ImTextureStatus.destroyed)
        return out

    def create(self, width: int, height: int, pixels: bytes) -> tuple[int, bytes]:
        texture_id = next(_texture_ids)
        with self._lock:
            self._textures[texture_id] = _Mirror(width, height, bytearray(pixels))
        size = (width, height)
        return texture_id, message(
            KIND_TEXTURE,
            texture_body(texture_id, TEX_CREATE, size, (0, 0, *size), pixels),
        )

    def update(
        self, texture_id: int, rect: tuple[int, int, int, int], pixels: bytes
    ) -> bytes:
        with self._lock:
            mirror = self._textures[texture_id]
            _blit(mirror, *rect, pixels)
        return message(
            KIND_TEXTURE,
            texture_body(
                texture_id, TEX_UPDATE, (mirror.width, mirror.height), rect, pixels
            ),
        )

    def destroy(self, texture_id: int) -> bytes:
        with self._lock:
            self._textures.pop(texture_id, None)
        return message(
            KIND_TEXTURE, texture_body(texture_id, TEX_DESTROY, (0, 0), (0, 0, 0, 0))
        )

    def add_encoded(self, data: bytes, width: int, height: int) -> tuple[int, bytes]:
        """Register an encoded image (PNG): its texture id and the message for the browser."""
        texture_id = next(_texture_ids)
        with self._lock:
            self._textures[texture_id] = _Mirror(width, height, bytearray(), data)
        size = (width, height)
        return texture_id, message(
            KIND_TEXTURE,
            texture_body(texture_id, TEX_ENCODED, size, (0, 0, *size), data),
        )

    def ids(self) -> list[int]:
        with self._lock:
            return list(self._textures)

    def replacement(self, texture_id: int) -> bytes | None:
        with self._lock:
            mirror = self._textures.get(texture_id)
            if mirror is None:
                return None
            size = (mirror.width, mirror.height)
            pixels = mirror.encoded or bytes(mirror.pixels)
        operation = TEX_ENCODED if mirror.encoded else TEX_CREATE
        return message(
            KIND_TEXTURE,
            texture_body(texture_id, operation, size, (0, 0, *size), pixels),
        )

    def snapshot(self) -> list[bytes]:
        """A create message for every texture the browser needs."""
        return [msg for i in self.ids() if (msg := self.replacement(i)) is not None]


def _rgba(texture: imgui.ImTextureData, x: int, y: int, w: int, h: int) -> bytes:
    """The RGBA pixels of a rectangle of ``texture`` (an Alpha8 texture becomes white + alpha)."""
    pixels = texture.get_pixels_array()
    bpp = texture.bytes_per_pixel
    rows = pixels.reshape(texture.height, texture.width * bpp)
    block = rows[y : y + h, x * bpp : (x + w) * bpp]
    if bpp == 4:
        return block.tobytes()
    alpha = block.tobytes()
    out = bytearray(b"\xff" * (len(alpha) * 4))
    out[3::4] = alpha
    return bytes(out)


def _blit(mirror: _Mirror, x: int, y: int, w: int, h: int, pixels: bytes) -> None:
    """Copy an updated rectangle into the mirrored texture."""
    stride = mirror.width * 4
    row = w * 4
    for line in range(h):
        start = (y + line) * stride + x * 4
        mirror.pixels[start : start + row] = pixels[line * row : (line + 1) * row]


def png_size(data: bytes) -> tuple[int, int] | None:
    """Width and height of a PNG from its IHDR chunk, None for anything else."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return width, height
