"""The background picture library of display level 0.

The expected bitmaps and section bytes are written out from the plug-in's file layout, not
produced by the code under test.
"""

import struct
from collections.abc import Sequence
from io import BytesIO

import pytest
from lkext_smartsensor_compiler_display_support import (
    CHARSET,
    DISPLAY,
    LEVEL0,
    flash,
    rec,
    unit,
)
from PIL import EpsImagePlugin, Image

from xknxeditor.vendor.lkext import (
    DBStream,
    LkExtError,
    Record,
    RecordType,
    Section,
    read_stream,
    write_stream,
)
from xknxeditor.vendor.lkext.smartsensor import catalog
from xknxeditor.vendor.lkext.smartsensor.compiler import (
    background_image,
    compile_device,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.display import display
from xknxeditor.vendor.lkext.smartsensor.images import (
    LIMIT,
    Picture,
    add_picture,
    delete_picture,
    picture_name,
    pictures,
    pixels,
    rename_picture,
    to_bmp,
    use_picture,
)
from xknxeditor.vendor.lkext.smartsensor.model import ConfirmationRequired, ModelError

T = RecordType
WHITE, BLACK = (255, 255, 255), (0, 0, 0)
# A 1-bit bitmap of 133 x 48: 14 bytes file header, 40 bytes info header, 2 colours.
HEADER = (
    b"BM"
    + struct.pack("<IHHI", 1022, 0, 0, 62)
    + struct.pack("<IiiHHIIiiII", 40, 133, 48, 1, 1, 0, 960, 0, 0, 2, 0)
    + bytes.fromhex("00000000 ffffff00")
)
# A row with every pixel off: 133 set bits, then 3 clear ones and 3 bytes of padding.
OFF_ROW = b"\xff" * 16 + b"\xf8" + bytes(3)
BLANK = HEADER + OFF_ROW * 48


def new_picture(data: DBStream, name: str) -> DBStream:
    """Adds a picture with every pixel off."""
    return add_picture(data, name, BLANK)


def png(
    size: tuple[int, int], dots: dict[tuple[int, int], tuple[int, int, int]]
) -> bytes:
    image = Image.new("RGB", size, WHITE)
    for position, colour in dots.items():
        image.putpixel(position, colour)
    data = BytesIO()
    image.save(data, "PNG")
    return data.getvalue()


def black_white(
    on: Sequence[tuple[int, int]], size: tuple[int, int] = (133, 48)
) -> bytes:
    """A 1-bit BMP file, white with black dots."""
    image = Image.new("1", size, 1)
    for position in on:
        image.putpixel(position, 0)
    data = BytesIO()
    image.save(data, "BMP")
    return data.getvalue()


def stream(*records: Record, image: Section | None = None) -> DBStream:
    sections = (Section.raw("CompData", b"x"), Section.raw("CharSet", b"y"))
    if image is not None:
        sections = (image, *sections)
    return DBStream((("Application", "0x5012"),), None, records, sections)


def entry(index: int, name: str, value: str) -> bytes:
    return f"<Image{index}>\r\nName={name}\r\nValue={value}\r\n\r\n</Image{index}>\r\n".encode(
        "cp1252"
    )


def level_0(picture: str = "") -> Record:
    return rec(LEVEL0, T.DISPLAY_LEVEL_0, DISPLAY, strings={3: picture})


def used(data: DBStream) -> str:
    return next(r for r in data.records if r.record_type == T.DISPLAY_LEVEL_0).strings[
        2
    ]


def test_add_converts_every_colour_but_white_to_a_pixel_that_is_on() -> None:
    dots = {
        (0, 0): BLACK,
        (1, 0): (254, 255, 255),
        (2, 0): (255, 0, 0),
        (1, 1): (128, 128, 128),
    }
    with pytest.raises(ConfirmationRequired) as question:
        add_picture(stream(), "Logo", png((3, 2), dots))
    assert question.value.message() == (
        "There are only monochrome pictures possible to display.\n"
        "The picture will be loaded and converted in 1Bit colour."
    )
    result = pictures(add_picture(stream(), "Logo", png((3, 2), dots), confirm=True))
    # Rows run bottom-up; the picture sits at the top left, the rest is white.
    top = b"\x1f" + b"\xff" * 15 + b"\xf8" + bytes(3)
    second = b"\xbf" + b"\xff" * 15 + b"\xf8" + bytes(3)
    assert result == (Picture("Logo", HEADER + OFF_ROW * 46 + second + top),)


def test_a_black_and_white_file_is_added_without_question() -> None:
    result = pictures(add_picture(stream(), "Dots", black_white([(0, 47), (132, 0)])))
    bottom = b"\x7f" + b"\xff" * 15 + b"\xf8" + bytes(3)
    top = b"\xff" * 16 + b"\xf0" + bytes(3)
    assert result == (Picture("Dots", HEADER + bottom + OFF_ROW * 46 + top),)


def test_a_1_bit_file_with_another_palette_is_added_without_question() -> None:
    """A 1-bit file is converted by its colours: here index 0 is white, index 1 black."""
    bmp = (
        b"BM"
        + struct.pack("<IHHI", 66, 0, 0, 62)
        + struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 1, 0, 4, 0, 0, 2, 0)
        + bytes.fromhex("ffffff00 00000000")
        + bytes.fromhex("80000000")
    )
    palette = Image.new("P", (2, 1))
    palette.putpalette([*WHITE, *BLACK])
    palette.putpixel((1, 0), 1)
    one_bit_png = BytesIO()
    palette.save(one_bit_png, "PNG", bits=1)
    on_at = {0: b"\x7f", 1: b"\xbf"}
    for data, x in ((bmp, 0), (one_bit_png.getvalue(), 1)):
        result = pictures(add_picture(stream(), "Logo", data))
        top = on_at[x] + b"\xff" * 15 + b"\xf8" + bytes(3)
        assert result == (Picture("Logo", HEADER + OFF_ROW * 47 + top),)


def test_16_bit_grey_is_white_only_at_its_maximum() -> None:
    grey = Image.new("I;16", (4, 1))
    for x, value in enumerate((0, 256, 32768, 65535)):
        grey.putpixel((x, 0), value)
    data = BytesIO()
    grey.save(data, "PNG")
    result = pictures(add_picture(stream(), "Grau", data.getvalue(), confirm=True))
    top = b"\x1f" + b"\xff" * 15 + b"\xf8" + bytes(3)
    assert result == (Picture("Grau", HEADER + OFF_ROW * 47 + top),)


def _rgba() -> Image.Image:
    """A black pixel, a transparent black one, a transparent red one and a white one."""
    image = Image.new("RGBA", (4, 1))
    dots = ((*BLACK, 255), (*BLACK, 0), (255, 0, 0, 0), (*WHITE, 255))
    for x, colour in enumerate(dots):
        image.putpixel((x, 0), colour)
    return image


def _palette() -> Image.Image:
    """Like ``_rgba``, with a palette: colour 1 is black too, but transparent."""
    image = Image.new("P", (4, 1))
    image.putpalette([*BLACK, *BLACK, *WHITE, 255, 0, 0])
    for x, colour in enumerate((0, 1, 1, 2)):
        image.putpixel((x, 0), colour)
    return image


@pytest.mark.parametrize(
    ("image", "image_format", "options"),
    [
        pytest.param(_rgba(), "PNG", {}, id="RGBA"),
        pytest.param(_rgba().convert("LA"), "PNG", {}, id="LA"),
        pytest.param(_palette(), "PNG", {"transparency": 1}, id="palette PNG"),
        pytest.param(
            _palette(), "PNG", {"transparency": b"\xff\0"}, id="palette with alpha"
        ),
        pytest.param(_palette(), "GIF", {"transparency": 1}, id="palette GIF"),
        pytest.param(_rgba(), "TIFF", {}, id="RGBA TIFF"),
    ],
)
def test_transparent_parts_are_white(
    image: Image.Image, image_format: str, options: dict[str, object]
) -> None:
    data = BytesIO()
    image.save(data, image_format, **options)
    result = pictures(add_picture(stream(), "Logo", data.getvalue(), confirm=True))
    # Only the black pixel is on.
    top = b"\x7f" + b"\xff" * 15 + b"\xf8" + bytes(3)
    assert result == (Picture("Logo", HEADER + OFF_ROW * 47 + top),)


def test_a_half_transparent_colour_is_on() -> None:
    image = Image.new("RGBA", (1, 1), (*BLACK, 128))
    data = BytesIO()
    image.save(data, "PNG")
    result = pictures(add_picture(stream(), "Logo", data.getvalue(), confirm=True))
    assert sum(map(sum, pixels(result[0].bmp))) == 1


@pytest.mark.parametrize(
    "data", [png((134, 48), {}), png((133, 49), {}), b"no image", b""]
)
def test_a_picture_larger_than_the_display_or_no_image_is_refused(data: bytes) -> None:
    with pytest.raises(ModelError) as error:
        add_picture(stream(), "Big", data, confirm=True)
    assert error.value.message() == (
        "Picture couldn't be loaded.\nPlease load only pictures with formate:48 x 133"
    )
    assert error.value.message(german=True) == (
        "Das Bild kann nicht geladen werden.\n"
        "Bitte laden sie nur Bilder mit dem Format:48 x 133"
    )


@pytest.mark.parametrize("image_format", ["BMP", "PNG", "GIF", "JPEG", "TIFF"])
def test_the_formats_of_the_file_dialog_are_read(image_format: str) -> None:
    data = BytesIO()
    Image.new("RGB", (8, 8), BLACK).save(data, image_format)
    result = pictures(add_picture(stream(), "Logo", data.getvalue(), confirm=True))
    assert [picture.name for picture in result] == ["Logo"]
    assert sum(map(sum, pixels(result[0].bmp))) == 64


def test_only_the_formats_of_the_file_dialog_are_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    converted: list[object] = []

    def convert(*args: object, **_: object) -> object:
        converted.append(args)
        return Image.new("RGB", (133, 48), WHITE).im

    monkeypatch.setattr(EpsImagePlugin, "Ghostscript", convert)
    data = (
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 133 48\n%%EndComments\n"
        b"showpage\n%%EOF\n"
    )
    with pytest.raises(ModelError, match="couldn't be loaded"):
        add_picture(stream(), "Logo", data, confirm=True)
    assert converted == []


def test_pictures_are_saved_in_the_order_of_their_name_bytes() -> None:
    data = stream(image=Section.raw("Image", b""))
    for name in ("a", "ä", "€", "B"):
        data = new_picture(data, name)
    blank = BLANK.hex().upper()
    # cp1252: B 0x42, a 0x61, € 0x80, ä 0xE4.
    assert data.sections[0] == Section(
        "Image",
        b"\r\n"
        + entry(0, "B", blank)
        + entry(1, "a", blank)
        + entry(2, "€", blank)
        + entry(3, "ä", blank)
        + b"\r\n",
    )
    # The other sections stay where they were.
    assert [s.tag for s in data.sections] == ["Image", "CompData", "CharSet"]
    assert [p.name for p in pictures(data)] == ["B", "a", "€", "ä"]


def test_the_saved_section_parses_back() -> None:
    data = add_picture(stream(level_0()), "Logo", black_white([(5, 5)]))
    text = write_stream(data)
    value = pictures(data)[0].bmp.hex().upper()
    assert b"<Image>\r\n<Image0>\r\nName=Logo\r\nValue=" + value.encode() in text
    assert b"\r\n\r\n</Image0>\r\n\r\n</Image>\r\n<CompData>" in text
    section = read_stream(text).section("Image")
    assert section is not None
    assert [s.tag for s in section.sections()] == ["Image0"]
    assert section.sections()[0].pairs() == (("Name", "Logo"), ("Value", value))


def test_a_stream_without_image_section_gets_one_before_the_others() -> None:
    data = new_picture(stream(), "Neu")
    assert [s.tag for s in data.sections] == ["Image", "CompData", "CharSet"]
    assert pictures(data) == (Picture("Neu", BLANK),)


def test_deleting_the_last_picture_leaves_an_empty_section() -> None:
    data = delete_picture(new_picture(stream(), "Neu"), "Neu", confirm=True)
    assert data.sections[0] == Section("Image", b"\r\n\r\n")
    assert pictures(data) == ()


def test_pictures_are_read_as_the_plug_in_reads_them() -> None:
    body = (
        entry(0, "Logo", "0a0B")
        + entry(1, "Logo", "01")
        + entry(2, "Leer", "")
        + entry(3, "Kaputt", "0x")
        + entry(4, "Ungerade", "0a1")
        + entry(10, "Zehn", "00")
    )
    data = stream(image=Section.raw("Image", body))
    # The first picture of a name counts; only Image0 to Image9 are read.
    assert pictures(data) == (
        Picture("Logo", b"\x0a\x0b"),
        Picture("Ungerade", b"\x0a"),
    )
    assert pictures(stream()) == ()


def test_reading_and_selecting_keep_the_section_bytes() -> None:
    image = Section.raw("Image", entry(3, "Logo", "0a0b"))
    data = stream(level_0(), image=image)
    assert pictures(data) == (Picture("Logo", b"\x0a\x0b"),)
    selected = use_picture(data, "Logo")
    assert selected.sections == data.sections
    assert used(selected) == "Logo"
    assert used(use_picture(selected, None)) == ""
    with pytest.raises(LkExtError, match="no picture named 'Other'"):
        use_picture(data, "Other")


def test_names_are_trimmed_unique_and_storable() -> None:
    data = new_picture(stream(), "  Logo \t")
    assert [p.name for p in pictures(data)] == ["Logo"]
    with pytest.raises(ModelError) as error:
        new_picture(data, "Logo ")
    assert error.value.message() == "Name already exists\nPlease type a new name in."
    assert error.value.message(german=True) == (
        "Name schon vorhanden\nBitte geben Sie einen neuen Namen ein."
    )
    # Names differ in case and are compared as they are.
    assert [p.name for p in pictures(new_picture(data, "logo"))] == ["Logo", "logo"]
    with pytest.raises(ModelError, match="type a new name"):
        new_picture(data, " ")
    for name in ("Zeile\r\nZwei", "<Image>", "Ω"):
        with pytest.raises(ModelError, match="cannot be stored"):
            new_picture(data, name)


def test_the_library_holds_ten_pictures() -> None:
    data = stream()
    for index in range(LIMIT):
        data = new_picture(data, f"Bild {index}")
    assert len(pictures(data)) == 10
    for add in (
        lambda: new_picture(data, "Elf"),
        lambda: add_picture(data, "Elf", black_white([])),
    ):
        with pytest.raises(ModelError) as error:
            add()
        assert error.value.message() == "No further background pictures possible."


def test_delete_asks_and_display_level_0_shows_none_after_its_picture_is_gone() -> None:
    data = new_picture(new_picture(stream(level_0("Logo")), "Logo"), "Other")
    with pytest.raises(ConfirmationRequired) as question:
        delete_picture(data, "Logo")
    assert question.value.message(german=True) == (
        "Soll das Bild aus der Liste gelöscht werden?"
    )
    kept = delete_picture(data, "Other", confirm=True)
    assert [p.name for p in pictures(kept)] == ["Logo"]
    assert used(kept) == "Logo"
    gone = delete_picture(data, "Logo", confirm=True)
    assert [p.name for p in pictures(gone)] == ["Other"]
    assert used(gone) == ""
    with pytest.raises(LkExtError, match="no picture named"):
        delete_picture(data, "Missing", confirm=True)


def test_rename_keeps_the_picture_shown() -> None:
    data = new_picture(new_picture(stream(level_0("Logo")), "Logo"), "Other")
    renamed = rename_picture(data, "Logo", " Sonne ")
    assert pictures(renamed) == (Picture("Other", BLANK), Picture("Sonne", BLANK))
    assert used(renamed) == "Sonne"
    assert used(rename_picture(data, "Other", "Mond")) == "Logo"
    # A rename to the same name changes nothing.
    image = Section.raw("Image", entry(3, "Logo", "0a0b"))
    unchanged = stream(level_0("Logo"), image=image)
    assert rename_picture(unchanged, "Logo", " Logo ") == unchanged
    # A picture without name is renamed without display level 0 picking it.
    nameless = stream(level_0(), image=Section.raw("Image", entry(0, "", "0a")))
    named = rename_picture(nameless, "", "Logo")
    assert pictures(named) == (Picture("Logo", b"\x0a"),)
    assert used(named) == ""
    with pytest.raises(ModelError, match="already exists"):
        rename_picture(data, "Logo", "Other")


def test_picture_name_is_the_lower_case_file_name_without_extension() -> None:
    assert picture_name("C:\\Bilder\\Logo.Gross.BMP") == "logo.gross"
    assert picture_name("/home/user/Sonne.bmp") == "sonne"
    assert picture_name("ÄRGER") == "ärger"
    assert picture_name(".bmp") == ""


def test_pixels_read_the_rows_like_the_compiler() -> None:
    grid = [[(x * 7 + y * 3) % 5 == 0 for x in range(133)] for y in range(48)]
    assert pixels(to_bmp(grid)) == grid
    assert pixels(BLANK) == [[False] * 133 for _ in range(48)]
    # The rows start at the offset of the file header, whatever is before them.
    shifted = (
        BLANK[:10] + (70).to_bytes(4, "little") + BLANK[14:62] + bytes(8) + BLANK[62:]
    )
    assert pixels(shifted) == pixels(BLANK)
    with pytest.raises(LkExtError, match="smaller than the display"):
        pixels(BLANK[:-1])
    with pytest.raises(LkExtError, match="no bitmap file header"):
        pixels(b"BM")
    with pytest.raises(LkExtError, match="48 rows of 133 pixels"):
        to_bmp(grid[1:])


def test_an_added_picture_compiles_into_the_picture_block() -> None:
    on = [(x, y) for y in range(48) for x in range(133) if (x + 2 * y) % 7 == 0]
    data = add_picture(DBStream((), None, tuple(unit())), "Muster", black_white(on))
    data = use_picture(data, "Muster")
    bitmap = background_image(data)
    assert bitmap == pictures(data)[0].bmp
    output = compile_device(
        data.records,
        physical_address=0x1109,
        parts=(display,),
        charset=CHARSET,
        image=bitmap,
    )
    # 6 pages of 8 rows, one byte per column with the top row of the page in the high bit.
    pages = bytearray(133 * 6)
    for x, y in on:
        pages[(y // 8) * 133 + x] |= 0x80 >> (y % 8)
    assert flash(output, 0x108EF, 0x32F) == b"\0LCD-Image 1.0\x85\x30\x06" + pages


def test_the_texts_are_labels() -> None:
    labels = catalog.labels()
    assert labels["[no picture]"] == "[kein Bild]"
    assert labels["Name already exists"] == "Name schon vorhanden"
    assert labels["Delete picture from the list?"] == (
        "Soll das Bild aus der Liste gelöscht werden?"
    )
