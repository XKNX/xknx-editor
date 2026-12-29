"""Pictures of any size, with and without transparency, made into MDT symbols."""

import struct
import warnings
import zlib
from io import BytesIO
from typing import Any
from zipfile import ZipFile

import pytest
from PIL import Image, ImageDraw

from xknxeditor.vendor.mdt import encode_symbol, profile_for_application
from xknxeditor.vendor.mdt.symbols import (
    MAX_IMAGE_PIXELS,
    SymbolImageTooLarge,
    decode_symbol,
    export_symbol_library,
    import_symbol_image,
    import_symbol_library,
    read_symbols,
)

BLACK = (0, 0, 0, 255)
CLEAR = (0, 0, 0, 0)


def saved(image: Image.Image, image_format: str = "PNG", **options: Any) -> bytes:
    stream = BytesIO()
    image.save(stream, format=image_format, **options)
    return stream.getvalue()


def black_box(data: bytes) -> tuple[int, int, int, int] | None:
    """Where the symbol is black on the device: left, top, right, bottom (exclusive)."""
    shown = decode_symbol(encode_symbol(import_symbol_image(data).grayscale))
    return Image.frombytes("L", (64, 64), bytes(v ^ 255 for v in shown)).getbbox()


def alpha_bmp(pixels: list[tuple[int, int, int, int]]) -> bytes:
    """A 64 by 64 BMP with an alpha channel, which Pillow reads but does not write."""
    body = b"".join(struct.pack("4B", b, g, r, a) for r, g, b, a in pixels)
    header = struct.pack("<IiiHHIIiiII", 108, 64, -64, 1, 32, 3, len(body), 0, 0, 0, 0)
    masks = struct.pack("<4I", 0xFF0000, 0xFF00, 0xFF, 0xFF000000)
    header = (header + masks).ljust(108, b"\0")
    start = 14 + len(header)
    return struct.pack("<2sIHHI", b"BM", start + len(body), 0, 0, start) + header + body


def png_of_size(width: int, height: int) -> bytes:
    """The start of a PNG that says it has this size, without its pixels."""
    head = b"IHDR" + struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + head
        + struct.pack(">I", zlib.crc32(head))
    )


@pytest.mark.parametrize(
    ("size", "drawn", "expected"),
    [
        ((128, 128), (32, 32, 96, 64), (16, 16, 48, 32)),
        ((24, 24), (6, 6, 18, 12), (16, 16, 48, 32)),
        # 64 by 16, so 24 white rows above and below.
        ((200, 50), (0, 0, 200, 50), (0, 24, 64, 40)),
        ((50, 200), (0, 0, 50, 200), (24, 0, 40, 64)),
        ((1000, 1), (0, 0, 1000, 1), (0, 31, 64, 32)),
        ((1, 1), (0, 0, 1, 1), (0, 0, 64, 64)),
    ],
)
@pytest.mark.parametrize("mode", ["RGB", "RGBA", "L", "P"])
def test_a_picture_is_fitted_and_centered(size, drawn, expected, mode) -> None:
    picture = Image.new("RGBA", size, CLEAR if mode == "RGBA" else "white")
    left, top, right, bottom = drawn
    ImageDraw.Draw(picture).rectangle((left, top, right - 1, bottom - 1), fill=BLACK)
    data = saved(picture.convert(mode))
    assert black_box(data) == expected
    assert not import_symbol_image(data).all_white


def test_a_black_symbol_on_a_transparent_background() -> None:
    picture = Image.new("RGBA", (64, 64), CLEAR)
    picture.paste(BLACK, (10, 20, 30, 40))
    # Half transparent edges are mixed with white.
    picture.putpixel((9, 20), (0, 0, 0, 51))
    picture.putpixel((9, 21), (0, 0, 0, 204))
    result = import_symbol_image(saved(picture)).grayscale
    expected = bytearray(b"\xff" * 4096)
    for y in range(20, 40):
        expected[y * 64 + 10 : y * 64 + 30] = bytes(20)
    expected[20 * 64 + 9] = 204
    expected[21 * 64 + 9] = 51
    assert result == bytes(expected)


@pytest.mark.parametrize("mode", ["P", "L", "RGB", "1"])
def test_one_transparent_color(mode) -> None:
    """A color of the palette, or the one color a PNG names as transparent."""
    background, ink = {"P": (1, 0), "RGB": ("red", "black")}.get(mode, (255, 0))
    picture = Image.new(mode, (64, 64), background)
    if mode == "P":
        # The background is black too, so only its transparency tells it apart.
        picture.putpalette([0, 0, 0] * 256)
    picture.paste(ink, (10, 20, 30, 40))
    transparent = (255, 0, 0) if mode == "RGB" else background
    data = saved(picture, transparency=transparent)
    result = import_symbol_image(data).grayscale
    assert black_box(data) == (10, 20, 30, 40)
    assert set(result) == {0, 255}


@pytest.mark.parametrize("image_format", ["PNG", "BMP"])
@pytest.mark.parametrize("mode", ["1", "L", "P", "RGB"])
def test_a_plain_picture_of_the_right_size_stays_as_before(mode, image_format) -> None:
    picture = Image.frombytes("L", (64, 64), bytes(range(256)) * 16).convert(mode)
    rgb = picture.convert("RGB").tobytes()
    before = bytes(sum(rgb[i : i + 3]) // 3 for i in range(0, len(rgb), 3))
    assert import_symbol_image(saved(picture, image_format)).grayscale == before


def test_packed_data_stays_as_before() -> None:
    pixels = bytes([0, 255]) * 2048
    assert import_symbol_image(encode_symbol(pixels)) == (pixels, False)
    # No remark on a white symbol that MDT's own format holds.
    assert not import_symbol_image(encode_symbol(b"\xff" * 4096)).all_white


def test_a_bmp_with_an_alpha_channel() -> None:
    pixels = [BLACK if i % 64 < 32 else CLEAR for i in range(4096)]
    assert black_box(alpha_bmp(pixels)) == (0, 0, 32, 64)
    # A channel left at zero does not mean transparency.
    unused = [CLEAR if i % 64 < 32 else (255, 255, 255, 0) for i in range(4096)]
    assert black_box(alpha_bmp(unused)) == (0, 0, 32, 64)


@pytest.mark.parametrize(
    ("background", "ink", "all_white"),
    [
        (CLEAR, (255, 255, 255, 255), True),
        ((255, 255, 255, 255), (200, 200, 200, 255), True),
        (CLEAR, BLACK, False),
        # Nothing to see in the picture either.
        (CLEAR, CLEAR, False),
        ((255, 255, 255, 255), (255, 255, 255, 255), False),
    ],
)
def test_a_picture_without_anything_black(background, ink, all_white) -> None:
    picture = Image.new("RGBA", (100, 100), background)
    picture.paste(ink, (20, 20, 80, 80))
    assert import_symbol_image(saved(picture)).all_white is all_white


@pytest.mark.parametrize(
    "size", [(4097, 4096), (12000, 12000), (50000, 50000), (MAX_IMAGE_PIXELS + 1, 1)]
)
def test_a_huge_picture_is_refused_before_it_is_unpacked(
    size, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unpacked(*_args: object) -> None:
        raise AssertionError("The picture was unpacked")

    monkeypatch.setattr("PIL.ImageFile.ImageFile.load", unpacked)
    data = png_of_size(*size) + b"\0\0\0\0IDAT" + struct.pack(">I", zlib.crc32(b"IDAT"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        with pytest.raises(SymbolImageTooLarge, match="4096 x 4096"):
            import_symbol_image(data)


def test_the_largest_picture_allowed() -> None:
    picture = Image.new("L", (4096, 4096), 255)
    picture.paste(0, (0, 0, 2048, 4096))
    assert black_box(saved(picture)) == (0, 0, 32, 64)


@pytest.mark.parametrize("size", [(64, 64), (128, 128)])
def test_a_damaged_picture_is_refused(size) -> None:
    noise = Image.effect_noise(size, 100)
    data = saved(noise)
    with pytest.raises(ValueError, match="Invalid symbol image"):
        import_symbol_image(data[: len(data) // 2])
    # A chunk with a wrong length, so that the next one is not found.
    length = data.index(b"IDAT") - 4
    broken = data[:length] + struct.pack(">I", 100) + data[length + 4 :]
    with pytest.raises(ValueError, match="Invalid symbol image"):
        import_symbol_image(broken)


def test_stored_symbols_ignore_transparency_and_keep_their_size() -> None:
    profile = profile_for_application("M-0083_A-0054-14-0D63")
    assert profile is not None
    # Black everywhere without the alpha channel.
    bmp = alpha_bmp([BLACK if i % 64 < 32 else CLEAR for i in range(4096)])
    entries = {"Symbol_3_bmp": bmp, "Symbol_3_data": encode_symbol(bytes(4096))}
    assert [s.grayscale for s in read_symbols(entries, profile)] == [bytes(4096)]
    entries["Symbol_3_bmp"] = saved(Image.new("RGB", (128, 128), "black"), "BMP")
    with pytest.raises(ValueError, match="64 by 64"):
        read_symbols(entries, profile)


@pytest.mark.parametrize("size", [(63, 64), (64, 64), (128, 128)])
def test_a_library_ignores_transparency_and_takes_only_its_size(size) -> None:
    profile = profile_for_application("M-0083_A-0054-14-0D63")
    assert profile is not None
    white = dict.fromkeys(range(profile.slots), encode_symbol(b"\xff" * 4096))
    bmp = (
        alpha_bmp([BLACK if i % 64 < 32 else CLEAR for i in range(4096)])
        if size == (64, 64)
        else saved(Image.new("RGB", size, "black"), "BMP")
    )
    archive = BytesIO()
    with (
        ZipFile(BytesIO(export_symbol_library(white, profile))) as source,
        ZipFile(archive, "w") as target,
    ):
        for name in source.namelist():
            target.writestr(name, bmp if name == "Symbol_4.bmp" else source.read(name))
    if size == (64, 64):
        symbols = import_symbol_library(archive.getvalue(), profile)
        assert symbols[3].grayscale == bytes(4096)
    else:
        with pytest.raises(ValueError, match="64 by 64"):
            import_symbol_library(archive.getvalue(), profile)
