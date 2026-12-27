from __future__ import annotations

import random
import struct
import subprocess
import sys
import tracemalloc
import zlib
from io import BytesIO

import pytest
from imgui_bundle import imgui
from PIL import Image

from editor_gui.widgets import icons


def white_png(data: bytes) -> bytes | None:
    png = icons.decode_rgba(data)
    return icons.white_png(png) if png else None


def readable_png(data: bytes, dark_background: bool) -> bytes | None:
    png = icons.decode_rgba(data)
    return icons.readable_png(png, dark_background) if png else None


def _predictor(filter_type: int, left: int, up: int, up_left: int) -> int:
    """What a PNG filter subtracts from a byte."""
    if filter_type == 4:
        p = left + up - up_left
        return min((left, up, up_left), key=lambda value: abs(p - value))
    return (0, left, up, (left + up) // 2)[filter_type]


def _png(
    pixels: list[tuple[int, int, int, int]], width: int, filter_type: int = 0
) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    height = len(pixels) // width
    rows = b""
    above = bytes(width * 4)
    for y in range(height):
        line = b"".join(bytes(p) for p in pixels[y * width : (y + 1) * width])
        rows += bytes([filter_type]) + bytes(
            (
                line[i]
                - _predictor(
                    filter_type,
                    line[i - 4] if i >= 4 else 0,
                    above[i],
                    above[i - 4] if i >= 4 else 0,
                )
            )
            & 0xFF
            for i in range(len(line))
        )
        above = line
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def _pixels(data: bytes) -> list[tuple[int, ...]]:
    with Image.open(BytesIO(data)) as image:
        assert (image.format, image.mode) == ("PNG", "RGBA")
        raw = image.tobytes()
    return [tuple(raw[i : i + 4]) for i in range(0, len(raw), 4)]


def test_single_colour_icon_turns_white_keeping_alpha() -> None:
    src = _png([(0, 0, 0, 255), (0, 0, 0, 0), (0, 0, 0, 128), (0, 0, 0, 0)], 2, 1)
    result = white_png(src)
    assert result is not None
    assert _pixels(result) == [
        (255, 255, 255, 255),
        (255, 255, 255, 0),
        (255, 255, 255, 128),
        (255, 255, 255, 0),
    ]


def test_coloured_icon_is_kept() -> None:
    assert white_png(_png([(255, 0, 0, 255), (0, 0, 255, 255)], 2)) is None


def test_a_colour_swatch_keeps_its_colour() -> None:
    # A fully opaque single-coloured image (an enumeration entry's colour) is no glyph.
    assert white_png(_png([(255, 0, 0, 255)] * 4, 2)) is None


def test_not_a_png() -> None:
    assert white_png(b"<svg/>") is None


def test_dark_greys_are_inverted_on_a_dark_background_and_colours_kept() -> None:
    src = _png(
        [(0, 0, 0, 255), (64, 160, 64, 255), (250, 250, 245, 128), (0, 0, 0, 0)], 2, 1
    )
    result = readable_png(src, dark_background=True)
    assert result is not None
    assert _pixels(result) == [
        (255, 255, 255, 255),
        (64, 160, 64, 255),
        (5, 5, 10, 128),
        (255, 255, 255, 0),
    ]


def test_dark_greys_are_kept_on_a_light_background() -> None:
    src = _png([(0, 0, 0, 255), (64, 160, 64, 255), (0, 0, 0, 0), (0, 0, 0, 0)], 2)
    assert readable_png(src, dark_background=False) is None


def test_light_greys_are_inverted_on_a_light_background() -> None:
    src = _png([(240, 240, 240, 255), (0, 0, 0, 0), (30, 30, 30, 64)], 3)
    result = readable_png(src, dark_background=False)
    assert result is not None
    pixels = _pixels(result)
    assert (pixels[0], pixels[2]) == ((15, 15, 15, 255), (225, 225, 225, 64))
    assert readable_png(src, dark_background=True) is None


def test_picture_without_greys_is_kept() -> None:
    src = _png([(64, 160, 64, 255), (0, 0, 0, 0)], 2)
    assert readable_png(src, dark_background=True) is None


def test_opaque_picture_is_kept() -> None:
    src = _png([(0, 0, 0, 255), (255, 255, 255, 255)], 2)
    assert readable_png(src, dark_background=True) is None
    assert readable_png(src, dark_background=False) is None


def _framed(
    size: int, fill: tuple[int, int, int, int], outline: tuple[int, int, int, int]
):  # type: ignore[no-untyped-def]
    """A ``size`` square of ``fill`` inside a one-pixel ``outline``, on a one-pixel transparent
    margin."""
    clear = (0, 0, 0, 0)
    side = size + 4
    pixels: list[tuple[int, int, int, int]] = []
    for y in range(side):
        for x in range(side):
            if x in (0, side - 1) or y in (0, side - 1):
                pixels.append(clear)
            elif x in (1, side - 2) or y in (1, side - 2):
                pixels.append(outline)
            else:
                pixels.append(fill)
    return _png(pixels, side)


def test_a_light_fill_inside_a_coloured_outline_is_kept() -> None:
    # The white inside a blue frame (a drawn device, a dialog) needs no contrast to the
    # background: the frame gives it.
    src = _framed(20, (255, 255, 255, 255), (77, 120, 180, 255))
    assert readable_png(src, dark_background=False) is None
    assert readable_png(src, dark_background=True) is None


def test_a_light_grey_shape_on_the_background_is_inverted() -> None:
    # Its edge borders the background: on a light theme it would hardly show.
    grey = (230, 230, 230, 255)
    src = _framed(20, grey, grey)
    result = readable_png(src, dark_background=False)
    assert result is not None
    assert _pixels(result)[24 * 2 + 2] == (25, 25, 25, 255)
    assert readable_png(src, dark_background=True) is None


def test_a_dark_fill_inside_a_light_grey_outline_follows_the_outline() -> None:
    # Only the outline borders the background, so its light grey decides, however much dark
    # fill it holds; every grey turns with it.
    src = _framed(20, (40, 40, 40, 255), (235, 235, 235, 255))
    assert readable_png(src, dark_background=True) is None
    result = readable_png(src, dark_background=False)
    assert result is not None
    pixels = _pixels(result)
    assert pixels[24 + 1] == (20, 20, 20, 255)
    assert pixels[24 * 2 + 2] == (215, 215, 215, 255)


_BLACK, _CLEAR = (0, 0, 0, 255), (0, 0, 0, 0)
_RED, _BLUE = (255, 0, 0, 255), (0, 0, 255, 255)


@pytest.mark.parametrize("width", [2, 1])
@pytest.mark.parametrize("pixels", [[_CLEAR, _BLACK], [_BLACK, _CLEAR]])
def test_a_grey_borders_the_background_on_any_side(
    pixels: list[tuple[int, int, int, int]], width: int
) -> None:
    assert readable_png(_png(pixels, width), dark_background=True) is not None


def test_a_few_greys_on_the_border_do_not_count() -> None:
    # One white corner of the outline against the white fill: below the share that decides.
    white = (255, 255, 255, 255)
    pixels = _pixels(_framed(20, white, (77, 120, 180, 255)))
    pixels[24 + 1] = white
    src = _png([(r, g, b, a) for r, g, b, a in pixels], 24)
    assert readable_png(src, dark_background=False) is None
    assert readable_png(src, dark_background=True) is None


def test_how_far_the_channels_of_a_grey_may_differ() -> None:
    assert readable_png(_png([(0, 0, 16, 255), _CLEAR], 2), True) is not None
    assert readable_png(_png([(0, 0, 17, 255), _CLEAR], 2), True) is None


def test_translucent_pixels_are_no_transparent_background() -> None:
    src = _png([_BLACK, (0, 0, 0, 128), _RED, _BLUE], 2)
    assert readable_png(src, dark_background=True) is None


@pytest.mark.parametrize(
    ("pixels", "glyph"),
    [
        pytest.param([_RED, _CLEAR], True, id="invisible pixels of another colour"),
        pytest.param([(200, 0, 0, 128)] * 2, True, id="translucent all over"),
        pytest.param([_RED, (0, 0, 255, 128), _CLEAR], False, id="translucent colour"),
        pytest.param([_RED, (255, 90, 0, 255), _CLEAR], False, id="same red only"),
    ],
)
def test_what_is_a_single_coloured_glyph(
    pixels: list[tuple[int, int, int, int]], glyph: bool
) -> None:
    assert (white_png(_png(pixels, len(pixels))) is not None) == glyph


@pytest.mark.parametrize("filter_type", range(5))
def test_every_png_filter_is_reversed(filter_type: int) -> None:
    colours = [(x * 37 % 256, x * 91 % 256, x * 53 % 256, 200) for x in range(10)]
    src = _png([(0, 0, 0, 255), (0, 0, 0, 0), *colours], 4, filter_type)
    result = readable_png(src, dark_background=True)
    assert result is not None
    assert _pixels(result) == [
        (255, 255, 255, 255),
        (255, 255, 255, 0),
        (255, 255, 255, 200),
        *colours[1:],
    ]


# A black glyph on a transparent background: white as an icon, inverted on a dark theme.
_GLYPH = _png([(0, 0, 0, 255), (0, 0, 0, 0), (0, 0, 0, 128), (0, 0, 0, 0)], 2)
_IDAT = _GLYPH.index(b"IDAT") + 4
_IEND = _GLYPH.index(b"IEND") - 4


def _with_rows(rows: bytes) -> bytes:
    """The glyph with other image data: each row's filter type and its bytes, uncompressed."""
    packed = zlib.compress(rows)
    crc = zlib.crc32(b"IDAT" + packed)
    return (
        _GLYPH[: _IDAT - 8]
        + struct.pack(">I", len(packed))
        + b"IDAT"
        + packed
        + struct.pack(">I", crc)
        + _GLYPH[_IEND:]
    )


def _header(offset: int, value: int) -> bytes:
    """The glyph with one byte of its header (after the signature and chunk head) changed."""
    data = bytearray(_GLYPH)
    data[16 + offset] = value
    return bytes(data)


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(_header(12, 1), id="interlaced"),
        pytest.param(_header(9, 2), id="rgb"),
        pytest.param(_header(9, 3), id="palette"),
        pytest.param(_header(8, 16), id="16 bit"),
        pytest.param(_header(7, 3), id="fewer rows than the header says"),
        pytest.param(_header(0, 0x7F), id="absurd width"),
        pytest.param(_header(3, 0), id="no width"),
        pytest.param(_GLYPH[: _IDAT + 6], id="cut off"),
        pytest.param(_GLYPH[:20], id="cut off in the header"),
        pytest.param(_GLYPH[:8], id="signature only"),
        pytest.param(
            # The last byte of the compressed data belongs to its checksum.
            _GLYPH[: _IEND - 5] + bytes([_GLYPH[_IEND - 5] ^ 1]) + _GLYPH[_IEND - 4 :],
            id="wrong checksum of the pixels",
        ),
        pytest.param(_with_rows(bytes(2 * 9 - 1)), id="last row too short"),
        pytest.param(_with_rows(b"\x07" + bytes(2 * 9 - 1)), id="unknown filter"),
    ],
)
def test_other_and_damaged_pngs_are_kept(data: bytes) -> None:
    assert white_png(data) is None
    assert readable_png(data, dark_background=True) is None
    assert readable_png(data, dark_background=False) is None


def test_a_glyph_with_other_image_data_is_still_read() -> None:
    # What makes the damaged ones above differ is the damage, not how they are built.
    assert white_png(_with_rows(bytes(2 * 9))) is not None


def test_image_data_in_several_chunks_is_joined() -> None:
    def chunk(payload: bytes) -> bytes:
        crc = zlib.crc32(b"IDAT" + payload)
        head = struct.pack(">I", len(payload)) + b"IDAT"
        return head + payload + struct.pack(">I", crc)

    packed = _GLYPH[_IDAT : _IEND - 4]
    parts = chunk(packed[:7]) + chunk(packed[7:])
    src = _GLYPH[: _IDAT - 8] + parts + _GLYPH[_IEND:]
    assert white_png(src) == white_png(_GLYPH) is not None


def test_a_wrong_chunk_checksum_does_not_matter() -> None:
    # The four bytes before IEND: the checksum of the IDAT chunk.
    src = _GLYPH[: _IEND - 4] + bytes(4) + _GLYPH[_IEND:]
    result = white_png(src)
    assert result is not None
    assert [p[3] for p in _pixels(result)] == [255, 0, 128, 0]


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """The encoded images handed to the renderer, on a dark theme with nothing loaded yet."""
    images: list[bytes] = []

    def texture(data: bytes, _key: str) -> tuple[imgui.ImTextureRef, float, float]:
        images.append(data)
        return imgui.ImTextureRef(1), 2.0, 2.0

    monkeypatch.setattr(icons, "_texture", texture)
    monkeypatch.setattr(icons, "dark_background", lambda: True)
    monkeypatch.setattr(icons, "_cache", {})
    monkeypatch.setattr(icons, "_pictures", {})
    return images


def test_icons_and_pictures_are_shown_adapted_or_as_they_are(
    shown: list[bytes],
) -> None:
    mixed = _png([(0, 0, 0, 255), (64, 160, 64, 255), (0, 0, 0, 0), (0, 0, 0, 0)], 2)
    glyph = icons.load_icon("glyph", _GLYPH)
    icon = icons.load_icon("mixed", mixed)
    assert glyph is not None and glyph.tinted
    assert icon is not None and not icon.tinted
    other = _header(9, 2)  # a PNG that is not decoded here
    assert icons.load_icon("other", other) is not None
    assert icons.load_picture("mixed", mixed) is not None
    assert icons.load_picture("other", other) is not None
    assert icons.load_picture("none", None) is None
    assert [_pixels(data)[0] for data in (shown[0], shown[1], shown[3])] == [
        (255, 255, 255, 255)
    ] * 3
    assert _pixels(shown[1])[1] == (64, 160, 64, 255)
    assert (shown[2], shown[4]) == (other, other)


def test_nothing_is_inverted_that_stands_out_from_a_light_theme(
    shown: list[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(icons, "dark_background", lambda: False)
    src = _png([_BLACK, _RED, _CLEAR, _CLEAR], 2)
    icons.load_icon("dark", src)
    icons.load_picture("dark", src)
    assert shown == [src, src]


def test_no_more_is_unpacked_than_the_pixels_need() -> None:
    data = _with_rows(bytes(2 * 9) + bytes(20_000_000))
    tracemalloc.start()
    try:
        assert white_png(data) is not None
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()


def _raw_png(header: tuple[int, ...], packed: bytes) -> bytes:
    """A PNG with the header (width, height, depth, colour type, interlaced) and the compressed
    image data ``packed``."""
    width, height, depth, colour, interlaced = header

    def chunk(kind: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(kind + payload)
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, depth, colour, 0, 0, interlaced)
    return (
        _GLYPH[:8] + chunk(b"IHDR", ihdr) + chunk(b"IDAT", packed) + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize(
    ("header", "size"),
    [
        pytest.param((5, 3, 8, 6, 0), 3 * (1 + 20), id="RGBA"),
        pytest.param((5, 3, 8, 2, 0), 3 * (1 + 15), id="RGB"),
        pytest.param((5, 3, 8, 3, 0), 3 * (1 + 5), id="palette"),
        pytest.param((5, 3, 4, 3, 0), 3 * (1 + 3), id="palette of 16"),
        pytest.param((5, 3, 1, 0, 0), 3 * (1 + 1), id="black and white"),
        pytest.param((5, 3, 16, 4, 0), 3 * (1 + 20), id="grey with alpha, 16 bit"),
        # The passes have 1, 1, 0, 1, 3, 2 + 2 and 5 pixels.
        pytest.param((5, 3, 8, 3, 1), 2 + 2 + 2 + 4 + 2 * 3 + 6, id="interlaced"),
        pytest.param(
            (5, 3, 8, 6, 1), 5 + 5 + 5 + 13 + 2 * 9 + 21, id="interlaced RGBA"
        ),
    ],
)
def test_a_png_with_much_more_image_data_than_its_pixels_need_is_not_shown(
    shown: list[bytes],
    monkeypatch: pytest.MonkeyPatch,
    header: tuple[int, ...],
    size: int,
) -> None:
    monkeypatch.setattr(icons, "_SPARE_DATA", 10)
    exact, spare, larger = (
        _raw_png(header, zlib.compress(bytes(size + more))) for more in (0, 10, 11)
    )
    assert icons.load_icon("larger", larger) is None
    assert icons.load_picture("larger", larger) is None
    assert shown == []
    for name, data in (("exact", exact), ("spare", spare)):
        assert icons.load_icon(name, data) is not None
        assert icons.load_picture(name, data) is not None


@pytest.mark.parametrize("colour", [2, 3, 6])
def test_far_too_much_image_data_is_not_unpacked(
    shown: list[bytes], colour: int
) -> None:
    data = _raw_png((5, 3, 8, colour, 0), zlib.compress(bytes(20_000_000)))
    tracemalloc.start()
    try:
        assert icons.load_icon("larger", data) is None
        assert icons.load_picture("larger", data) is None
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()
    assert shown == []


@pytest.mark.parametrize("mode", ["1", "L", "LA", "P", "RGB", "RGBA", "I;16"])
def test_a_png_of_every_kind_is_shown(shown: list[bytes], mode: str) -> None:
    file = BytesIO()
    # Opaque or without grey, so shown as it is; with more image data than one step unpacks.
    Image.effect_noise((400, 300), 50).convert(
        "I;16" if mode == "I;16" else "RGB"
    ).convert(mode).save(file, "PNG")
    data = file.getvalue()
    assert icons.load_icon("picture", data) is not None
    assert icons.load_picture("picture", data) is not None
    assert shown == [data, data]


def test_image_data_is_judged_by_its_size_only(shown: list[bytes]) -> None:
    header = (2, 2, 8, 2, 0)
    packed = zlib.compress(bytes(2 * 7))
    wrong_checksum = _raw_png(header, packed[:-1] + b"\0")
    # The header names a window of 256 bytes, the data goes back further.
    small_window = b"\x08\x1d" + zlib.compress(random.Random(1).randbytes(600) * 2)[2:]
    assert icons.load_picture("checksum", wrong_checksum) is not None
    window = _raw_png((1199, 1, 8, 0, 0), small_window)
    assert icons.load_picture("window", window) is not None
    assert len(shown) == 2
    broken = _raw_png(header, packed[:2] + b"\xff" * 8)
    assert icons.load_picture("broken", broken) is None
    assert icons.load_picture("no colour type", _header(9, 5)) is None


@pytest.mark.parametrize("image_format", ["PNG", "JPEG", "BMP", "GIF"])
def test_an_image_with_too_many_pixels_is_not_shown(
    shown: list[bytes], monkeypatch: pytest.MonkeyPatch, image_format: str
) -> None:
    monkeypatch.setattr(icons, "_MOST_PIXELS", 100)
    images: list[bytes] = []
    for width in (10, 11):
        file = BytesIO()
        Image.new("RGB", (width, 10)).save(file, image_format)
        images.append(file.getvalue())
    fitting, larger = images
    assert icons.load_icon("larger", larger) is None
    assert icons.load_picture("larger", larger) is None
    assert shown == []
    assert icons.load_icon("fitting", fitting) is not None
    assert icons.load_picture("fitting", fitting) is not None
    assert shown == [fitting, fitting]


def test_an_image_far_too_large_is_not_shown(shown: list[bytes]) -> None:
    huge = _GLYPH[:16] + struct.pack(">II", 60_000, 60_000) + _GLYPH[24:]
    assert icons.load_picture("huge", huge) is None
    assert shown == []


def test_the_pixels_of_an_image_too_large_are_not_unpacked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert icons.decode_rgba(_GLYPH) is not None
    monkeypatch.setattr(icons, "_MOST_PIXELS", 3)
    monkeypatch.setattr(
        icons.zlib, "decompressobj", lambda: pytest.fail("the pixels were unpacked")
    )
    assert icons.decode_rgba(_GLYPH) is None


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"<svg/>", id="no image"),
        pytest.param(_GLYPH[:20], id="cut off in the header"),
        pytest.param(
            _GLYPH[:8] + struct.pack(">I", 4) + b"tEXt" + bytes(8) + _GLYPH[8:],
            id="another chunk before the header",
        ),
        pytest.param(
            b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 2 +X 2\n" + bytes(16),
            id="another format",
        ),
    ],
)
def test_what_does_not_begin_as_a_known_image_is_not_shown(
    shown: list[bytes], data: bytes
) -> None:
    assert icons.load_icon("unknown", data) is None
    assert icons.load_picture("unknown", data) is None
    assert shown == []


def test_icons_and_pictures_are_decoded_once(
    shown: list[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Neither a glyph nor in need of a change, so both checks look at its pixels.
    src = _png([_RED, _BLUE, _CLEAR, _CLEAR], 2)
    decoded: list[int] = []
    decode = icons.decode_rgba

    def counted(data: bytes) -> icons.RgbaPng | None:
        decoded.append(len(data))
        return decode(data)

    monkeypatch.setattr(icons, "decode_rgba", counted)
    assert icons.load_icon("coloured", src) is not None
    assert icons.load_icon("coloured", src) is not None
    assert shown == [src]
    assert len(decoded) == 1
    assert icons.load_picture("coloured", src) is not None
    assert icons.load_picture("coloured", src) is not None
    assert shown == [src, src]
    assert len(decoded) == 2


def test_numpy_is_loaded_with_the_first_picture_only() -> None:
    # Importing it takes a noticeable part of the start.
    code = "import sys, editor_gui.widgets.icons; sys.exit('numpy' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
