"""Icons and pictures an application ships as images.

Single-coloured icons are drawn in the text colour (not a fully opaque one: that is a colour,
e.g. of an enumeration entry). The grey parts of other images on a
transparent background are inverted when they would hardly stand out from the theme's
background: dark greys on a dark theme, light greys on a light one. Only greys that border the
transparent background count: a light fill inside a coloured outline stands out from its outline.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING

from imgui_bundle import hello_imgui, imgui
from PIL import Image

# numpy is imported by the functions that need it, so that it does not slow down the start.
if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True, slots=True)
class Icon:
    texture: imgui.ImTextureRef
    # Single-coloured icons are stored white and drawn tinted with the text colour.
    tinted: bool


@dataclass(frozen=True, slots=True)
class Picture:
    texture: imgui.ImTextureRef
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class RgbaPng:
    """A decoded PNG: its header and its pixels (rows, columns, RGBA)."""

    header: bytes
    pixels: NDArray[np.uint8]


# Keyed by the image key and whether the background is dark.
_cache: dict[tuple[str, bool], Icon | None] = {}
_pictures: dict[tuple[str, bool], Picture | None] = {}
# Largest channel difference of a pixel that still counts as grey.
_GREY_SPREAD = 16
# Share (percent, by opacity) of the greys that must border the transparent background for them
# to be inverted: below it, they are fills inside outlines plus a few smoothed edge pixels.
_BORDER_SHARE = 2
# The most pixels of an image that is shown (4096 x 4096): each takes four bytes, several times
# while the image is adapted to the theme.
_MOST_PIXELS = 1 << 24
# How much more image data than its pixels need a PNG that is shown may have: some programs
# write a few bytes too many.
_SPARE_DATA = 1 << 16
# The samples of a pixel by the colour type of a PNG: grey, RGB, palette, grey and RGB with alpha.
_SAMPLES = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
# First column and row, and the steps to the next ones, of the passes of an interlaced PNG.
_PASSES = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)
# The formats shown besides PNG.
_FORMATS = ("BMP", "GIF", "JPEG", "PPM", "PSD", "TGA")


def _chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    chunks: list[tuple[bytes, bytes]] = []
    pos = len(_PNG_SIGNATURE)
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        chunks.append((kind, data[pos + 8 : pos + 8 + length]))
        pos += 12 + length
    return chunks


def _chunk(kind: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)


def _image_data_size(
    width: int, height: int, bits_per_pixel: int, interlaced: bool
) -> int:
    """How many bytes the unpacked image data of a PNG has: per row of pixels its filter type and
    the pixels, filled up to a whole byte."""
    total = 0
    for left, top, across, down in _PASSES if interlaced else ((0, 0, 1, 1),):
        columns = max(width - left + across - 1, 0) // across
        rows = max(height - top + down - 1, 0) // down
        if columns:
            total += rows * (1 + (columns * bits_per_pixel + 7) // 8)
    return total


def _unpacks_to_at_most(packed: bytes, limit: int) -> bool:
    """Whether the zlib stream ``packed`` has at most ``limit`` bytes, unpacked in parts and only
    up to there. False also for one that cannot be unpacked; its checksum does not matter, nor
    that it ends too early."""
    # Without its two bytes of header, which may name a too small window.
    unpacker = zlib.decompressobj(-zlib.MAX_WBITS)
    step = 1 << 16
    total = 0
    try:
        for start in range(2, len(packed), step):
            part = packed[start : start + step]
            while True:
                size = len(unpacker.decompress(part, step))
                total += size
                if total > limit:
                    return False
                part = unpacker.unconsumed_tail
                if size < step:
                    break
            if unpacker.eof:
                break
    except zlib.error:
        return False
    return True


def _png_can_be_shown(data: bytes) -> bool:
    """:func:`_can_be_shown` for a PNG, which may also not have (much) more image data than its
    pixels need."""
    # A PNG begins with its header chunk.
    if len(data) < 29 or data[12:16] != b"IHDR":
        return False
    width, height, depth, colour, interlace = struct.unpack_from(">IIBBxxB", data, 16)
    samples = _SAMPLES.get(colour)
    if samples is None or depth > 16 or width * height > _MOST_PIXELS:
        return False
    size = _image_data_size(width, height, samples * depth, interlace != 0)
    packed = b"".join(p for kind, p in _chunks(data) if kind == b"IDAT")
    return _unpacks_to_at_most(packed, size + _SPARE_DATA)


def _can_be_shown(data: bytes) -> bool:
    """Whether ``data`` begins as an image of a known format with at most ``_MOST_PIXELS``."""
    if data.startswith(_PNG_SIGNATURE):
        return _png_can_be_shown(data)
    try:
        with Image.open(BytesIO(data), formats=_FORMATS) as image:
            width, height = image.size
    except (
        Image.DecompressionBombError,
        OSError,
        ValueError,
        SyntaxError,
        struct.error,
    ):
        return False
    return width * height <= _MOST_PIXELS


def decode_rgba(data: bytes) -> RgbaPng | None:
    """``data`` decoded if it is an 8 bit RGBA PNG without interlacing, of at most
    ``_MOST_PIXELS``."""
    if not data.startswith(_PNG_SIGNATURE):
        return None
    try:
        chunks = _chunks(data)
        header = next(payload for kind, payload in chunks if kind == b"IHDR")
        width, height, depth, colour, _, _, interlace = struct.unpack(
            ">IIBBBBB", header
        )
        if depth != 8 or colour != 6 or interlace != 0 or not width or not height:
            return None
        if width * height > _MOST_PIXELS:
            return None
        packed = b"".join(p for kind, p in chunks if kind == b"IDAT")
        # Pillow's decoder overlooks a missing checksum, and reserves the memory for the size in
        # the header before it looks at the data.
        size = height * (1 + width * 4)
        unpacker = zlib.decompressobj()
        # A byte more than the pixels need tells whether there is more, which is ignored.
        unpacked = len(unpacker.decompress(packed, size + 1))
        if unpacked < size or (unpacked == size and not unpacker.eof):
            return None
        image = Image.frombytes("RGBA", (width, height), packed, "zip", "RGBA", 0)
    except (StopIteration, struct.error, zlib.error, ValueError):
        return None
    import numpy as np

    pixels = np.frombuffer(image.tobytes(), np.uint8).reshape(height, width, 4)
    return RgbaPng(header, pixels)


def _encode_rgba(header: bytes, pixels: NDArray[np.uint8]) -> bytes:
    import numpy as np

    # Every row starts with its filter type, 0 for none.
    rows = np.pad(pixels.reshape(len(pixels), -1), ((0, 0), (1, 0)))
    return (
        _PNG_SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(rows.tobytes()))
        + _chunk(b"IEND", b"")
    )


def white_png(png: RgbaPng) -> bytes | None:
    """``png`` re-encoded in white with its alpha, if it is single-coloured with transparent
    parts (a glyph); a fully opaque one is a colour and keeps it."""
    alpha = png.pixels[..., 3]
    if (alpha == 255).all():
        return None
    visible = png.pixels[alpha != 0][:, :3]
    if (visible != visible[:1]).any():
        return None
    pixels = png.pixels.copy()
    pixels[..., :3] = 255
    return _encode_rgba(png.header, pixels)


def _bordering(clear: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """The pixels that are ``clear`` or next to a clear one, also diagonally."""
    row = clear.copy()
    row[:, 1:] |= clear[:, :-1]
    row[:, :-1] |= clear[:, 1:]
    border = row.copy()
    border[1:] |= row[:-1]
    border[:-1] |= row[1:]
    return border


def readable_png(png: RgbaPng, dark_background: bool) -> bytes | None:
    """``png`` with its grey pixels inverted when, on average, those bordering its transparent
    parts are as dark (or as light) as the background, if it has transparent parts; ``None``
    when it is kept (an image without transparent parts brings its own background, and greys
    that hardly border them are fills inside outlines)."""
    import numpy as np

    red, green, blue, alpha = (png.pixels[..., channel] for channel in range(4))
    clear = alpha == 0
    if not clear.any():
        return None
    lightest = np.maximum(np.maximum(red, green), blue)
    darkest = np.minimum(np.minimum(red, green), blue)
    grey = lightest - darkest <= _GREY_SPREAD
    # The visible greys and the brightness of those bordering the transparent background,
    # weighted by their opacity.
    weight = int(alpha[grey].sum(dtype=np.int64))
    edge = png.pixels[grey & ~clear & _bordering(clear)].astype(np.int64)
    bordering = int(edge[:, 3].sum())
    brightness = int((edge[:, :3].sum(axis=1) * edge[:, 3]).sum())
    if not bordering or bordering * 100 < weight * _BORDER_SHARE:
        return None
    if (brightness / (3 * bordering) < 128) != dark_background:
        return None
    pixels = png.pixels.copy()
    # x ^ 255 is 255 - x.
    pixels[..., :3] ^= np.where(grey, np.uint8(255), np.uint8(0))[..., None]
    return _encode_rgba(png.header, pixels)


def dark_background() -> bool:
    """Whether the theme's window background is dark."""
    c = imgui.get_style().color_(imgui.Col_.window_bg)
    return 0.299 * c.x + 0.587 * c.y + 0.114 * c.z < 0.5


def has_icon(key: str) -> bool:
    """Whether the icon for ``key`` was loaded (or found missing) before for this theme."""
    return (key, dark_background()) in _cache


def load_icon(key: str, data: bytes | None) -> Icon | None:
    """The texture for an icon image, created once per ``key`` and theme brightness."""
    dark = dark_background()
    if (key, dark) in _cache:
        return _cache[(key, dark)]
    icon: Icon | None = None
    if data and _can_be_shown(data):
        png = decode_rgba(data)
        white = white_png(png) if png else None
        shown = white or (readable_png(png, dark) if png else None) or data
        texture = _texture(shown, f"icon:{key}:{_variant(dark)}")
        if texture is not None:
            icon = Icon(texture[0], white is not None)
    _cache[(key, dark)] = icon
    return icon


def has_picture(key: str) -> bool:
    """Whether the picture for ``key`` was loaded (or found missing) before for this theme."""
    return (key, dark_background()) in _pictures


def load_picture(key: str, data: bytes | None) -> Picture | None:
    """The texture for a picture, created once per ``key`` and theme brightness."""
    dark = dark_background()
    if (key, dark) in _pictures:
        return _pictures[(key, dark)]
    picture: Picture | None = None
    if data and _can_be_shown(data):
        png = decode_rgba(data)
        shown = (readable_png(png, dark) if png else None) or data
        texture = _texture(shown, f"picture:{key}:{_variant(dark)}")
        if texture is not None:
            picture = Picture(*texture)
    _pictures[(key, dark)] = picture
    return picture


def _texture(data: bytes, key: str) -> tuple[imgui.ImTextureRef, float, float] | None:
    """A texture for an encoded image and its size, None when it cannot be decoded. In the web
    mode the browser decodes and holds it."""
    from editor_gui import web

    if web.active_hub is not None:
        return web.encoded_texture(data)
    try:
        image = hello_imgui.image_and_size_from_encoded_data(data, key)
    except RuntimeError:
        return None
    if image.size.x <= 0:
        return None
    return imgui.ImTextureRef(image.texture_id), image.size.x, image.size.y


def _variant(dark: bool) -> str:
    return "dark" if dark else "light"


def draw_icon(icon: Icon, pos: imgui.ImVec2, size: float) -> None:
    """Draw ``icon`` as a ``size`` square at screen position ``pos``."""
    colour = imgui.get_color_u32(imgui.Col_.text) if icon.tinted else 0xFFFFFFFF
    imgui.get_window_draw_list().add_image(
        icon.texture,
        pos,
        imgui.ImVec2(pos.x + size, pos.y + size),
        imgui.ImVec2(0, 0),
        imgui.ImVec2(1, 1),
        colour,
    )


def draw_direction_arrow(
    pos: imgui.ImVec2, side: int, color: int, *, up: bool, down: bool
) -> None:
    """Draw an arrow that points up, down or both ways, or a dash for neither, as a ``side``
    square at screen position ``pos``. Its edges are on whole pixels, sharp at every scaling."""
    draw = imgui.get_window_draw_list()
    stroke = max(1, round(side / 6))
    # As odd or even as the square, so that the stem is exactly in its middle.
    stroke += (side - stroke) % 2
    left, top = round(pos.x), round(pos.y)
    right, bottom = left + side, top + side
    near, far = (side - stroke) // 2, (side + stroke) // 2
    if not (up or down):
        draw.add_rect_filled(
            imgui.ImVec2(left, top + near), imgui.ImVec2(right, top + far), color
        )
        return
    # Two heads leave room for the stem between them.
    head = side // 3 if up and down else side // 2
    middle = left + side / 2
    draw.add_rect_filled(
        # One pixel into the heads, whose smoothed edges would leave a gap.
        imgui.ImVec2(left + near, top + (head - 1 if up else 0)),
        imgui.ImVec2(left + far, bottom - (head - 1 if down else 0)),
        color,
    )
    if up:
        draw.add_triangle_filled(
            imgui.ImVec2(middle, top),
            imgui.ImVec2(right, top + head),
            imgui.ImVec2(left, top + head),
            color,
        )
    if down:
        draw.add_triangle_filled(
            imgui.ImVec2(middle, bottom),
            imgui.ImVec2(left, bottom - head),
            imgui.ImVec2(right, bottom - head),
            color,
        )
