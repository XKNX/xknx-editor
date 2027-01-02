"""The background pictures of display level 0, kept in the data stream's ``Image`` section.

The plug-in holds up to ten pictures, each a Windows bitmap file under a unique name, ordered by
the bytes of their names. It saves them as ``<Image0>`` to ``<ImageN>``, each with a ``Name=``
and a ``Value=`` line (the file as upper-case hex), and reads ``Image0`` to ``Image9`` back.
Display level 0 names the picture it shows in its String 3, empty for none.

A picture is added from an image file of at most 133 x 48 pixels: placed at the top left on
white (also behind its transparent parts), every pixel that is not pure white is on, and it is
stored as a 1-bit bitmap whose set bits are the pixels that are off. The functions return a new
data stream; an unchanged stream keeps its ``Image`` section as it was.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from dataclasses import dataclass, replace
from io import BytesIO

from PIL import Image

from xknxeditor.vendor.lkext import (
    ENCODING,
    DBStream,
    LkExtError,
    RecordType,
    Section,
)
from xknxeditor.vendor.lkext.smartsensor.model import (
    ConfirmationRequired,
    ModelError,
    Text,
)

__all__ = [
    "HEIGHT",
    "LIMIT",
    "MESSAGES",
    "NO_PICTURE",
    "WIDTH",
    "Picture",
    "add_picture",
    "delete_picture",
    "image_section",
    "picture_name",
    "pictures",
    "pixels",
    "rename_picture",
    "to_bmp",
    "use_picture",
]

WIDTH = 133
HEIGHT = 48
LIMIT = 10

_TAG = "Image"
_STRIDE = (WIDTH + 31) // 32 * 4
_PALETTE = bytes((0, 0, 0, 0, 0xFF, 0xFF, 0xFF, 0))
_OFFSET = 14 + 40 + len(_PALETTE)
_WHITE = b"\xff\xff\xff"
_HEX = frozenset("0123456789ABCDEFabcdef")
# Trimmed from both ends of a name.
_BLANK = "".join(map(chr, range(0x21)))
_ERRORS = "surrogateescape"
# The formats offered in the file dialog.
_FORMATS = ("BMP", "PNG", "GIF", "JPEG", "TIFF")
_UNREADABLE = (OSError, ValueError, EOFError, Image.DecompressionBombError)

NO_PICTURE = Text("[no picture]", "[kein Bild]")
_LIMIT_REACHED = Text(
    "No further background pictures possible.",
    "Es können keine weiteren Hintergrundbilder geladen werden.\n"
    "Um ein neues Bild hinzuzufügen löschen Sie bitte ein vohandenes Hintergrundbild aus "
    "der Liste.",
)
_NOT_LOADED = Text(
    f"Picture couldn't be loaded.\nPlease load only pictures with formate:{HEIGHT} x {WIDTH}",
    "Das Bild kann nicht geladen werden.\n"
    f"Bitte laden sie nur Bilder mit dem Format:{HEIGHT} x {WIDTH}",
)
_CONVERTED = Text(
    "There are only monochrome pictures possible to display.\n"
    "The picture will be loaded and converted in 1Bit colour.",
    "Es können nur Monochrome Bilder angezeigt werden.\n"
    "Das Bild wird geladen und in 1Bit Farbtiefe konvertiert.",
)
_DELETE = Text(
    "Delete picture from the list?", "Soll das Bild aus der Liste gelöscht werden?"
)
_NAME_EXISTS = Text("Name already exists", "Name schon vorhanden")
_NEW_NAME = Text("Please type a new name in.", "Bitte geben Sie einen neuen Namen ein.")
_BAD_CHARACTER = Text(
    "The text contains a character that cannot be stored.",
    "Der Text enthält ein Zeichen, das nicht gespeichert werden kann.",
)
MESSAGES = (
    NO_PICTURE,
    _LIMIT_REACHED,
    _NOT_LOADED,
    _CONVERTED,
    _DELETE,
    _NAME_EXISTS,
    _NEW_NAME,
    _BAD_CHARACTER,
)


@dataclass(frozen=True)
class Picture:
    """A picture of the library: its name and its bitmap file."""

    name: str
    bmp: bytes


def pictures(stream: DBStream) -> tuple[Picture, ...]:
    """The pictures as the plug-in reads them, ordered as it lists them: ``Image0`` to
    ``Image9``, the first picture of each name, without those whose value is empty or not hex
    (an odd last character is ignored unchecked)."""
    section = stream.section(_TAG)
    if section is None:
        return ()
    nested = section.sections()
    found: dict[str, Picture] = {}
    for index in range(LIMIT):
        picture = next((s for s in nested if s.tag == f"{_TAG}{index}"), None)
        if picture is None:
            continue
        pairs = picture.pairs()
        name = _value(pairs, "Name")
        value = _value(pairs, "Value")
        value = value[: len(value) // 2 * 2]
        if value and _HEX.issuperset(value) and name not in found:
            found[name] = Picture(name, bytes.fromhex(value))
    return tuple(sorted(found.values(), key=_key))


def picture_name(file_name: str) -> str:
    """The name the plug-in gives a picture added from a file: the file name without folder
    and extension, in lower case."""
    for separator in "\\/:":
        file_name = file_name.rpartition(separator)[2]
    stem, dot, _ = file_name.rpartition(".")
    return (stem if dot else file_name).lower()


def add_picture(
    stream: DBStream, name: str, data: bytes, *, confirm: bool = False
) -> DBStream:
    """Adds the picture of an image file (BMP, PNG, GIF, JPEG or TIFF) of at most
    133 x 48 pixels.
    The plug-in tells before it converts a picture that is not black and white; without
    ``confirm`` that notice is raised as ``ConfirmationRequired``."""
    library = pictures(stream)
    if len(library) >= LIMIT:
        raise ModelError(_LIMIT_REACHED)
    rows, monochrome = _read(data)
    if not monochrome and not confirm:
        raise ConfirmationRequired(_CONVERTED)
    return _with(stream, (*library, Picture(_new_name(library, name), to_bmp(rows))))


def rename_picture(stream: DBStream, old: str, new: str) -> DBStream:
    """Renames a picture; display level 0 keeps showing it."""
    library = pictures(stream)
    picture = _find(library, old)
    others = tuple(p for p in library if p is not picture)
    name = _new_name(others, new)
    if name == old:
        return stream
    renamed = _with(stream, (*others, Picture(name, picture.bmp)))
    # An empty name is also display level 0's "none".
    return _point(renamed, old, name) if old else renamed


def delete_picture(stream: DBStream, name: str, *, confirm: bool = False) -> DBStream:
    """Deletes a picture after the plug-in's question; display level 0 shows none when it
    showed this one."""
    library = pictures(stream)
    picture = _find(library, name)
    if not confirm:
        raise ConfirmationRequired(_DELETE)
    return _point(
        _with(stream, tuple(p for p in library if p is not picture)), name, ""
    )


def use_picture(stream: DBStream, name: str | None) -> DBStream:
    """Lets display level 0 show this picture, None for none."""
    if name is not None:
        _find(pictures(stream), name)
    return _point(stream, None, name or "")


def pixels(bmp: bytes) -> list[list[bool]]:
    """The pixels the display shows, rows from the top, True for a pixel that is on. Like the
    compiler, this reads 48 rows of 20 bytes bottom-up from the offset in the file header,
    whatever the file's format, and takes a clear bit for a pixel that is on."""
    if len(bmp) < 14:
        raise LkExtError("The picture has no bitmap file header")
    offset = int.from_bytes(bmp[10:14], "little")
    raw = bmp[offset : offset + _STRIDE * HEIGHT]
    if len(raw) < _STRIDE * HEIGHT:
        raise LkExtError("The picture is smaller than the display")
    return [
        [
            not raw[(HEIGHT - 1 - y) * _STRIDE + (x >> 3)] & (0x80 >> (x & 7))
            for x in range(WIDTH)
        ]
        for y in range(HEIGHT)
    ]


def to_bmp(rows: Sequence[Sequence[bool]]) -> bytes:
    """The 1-bit bitmap file of 48 rows of 133 pixels (rows from the top, True for on): black
    and white palette, rows bottom-up in 20 bytes, a set bit for a pixel that is off."""
    if len(rows) != HEIGHT or any(len(row) != WIDTH for row in rows):
        raise LkExtError(f"A picture has {HEIGHT} rows of {WIDTH} pixels")
    bits = bytearray()
    for row in reversed(rows):
        line = bytearray(_STRIDE)
        for x, on in enumerate(row):
            if not on:
                line[x >> 3] |= 0x80 >> (x & 7)
        bits += line
    return (
        b"BM"
        + struct.pack("<IHHI", _OFFSET + len(bits), 0, 0, _OFFSET)
        + struct.pack("<IiiHHIIiiII", 40, WIDTH, HEIGHT, 1, 1, 0, len(bits), 0, 0, 2, 0)
        + _PALETTE
        + bits
    )


def _read(data: bytes) -> tuple[list[list[bool]], bool]:
    """The pixels of an image file placed at the top left (True for on: any colour but white)
    and whether the file is black and white (two colours at most)."""
    try:
        with Image.open(BytesIO(data), formats=_FORMATS) as image:
            width, height = image.size
            fits = width <= WIDTH and height <= HEIGHT
            rgb = _rgb(image) if fits else b""
            monochrome = image.mode == "1" or (
                image.mode == "P" and len(image.getpalette() or ()) <= 6
            )
    except _UNREADABLE as exc:
        raise ModelError(_NOT_LOADED) from exc
    if not fits:
        raise ModelError(_NOT_LOADED)
    return [
        [
            x < width
            and y < height
            and rgb[3 * (y * width + x) : 3 * (y * width + x) + 3] != _WHITE
            for x in range(WIDTH)
        ]
        for y in range(HEIGHT)
    ], monochrome


def _rgb(image: Image.Image) -> bytes:
    """The pixels as RGB bytes, seen on white where they are transparent; 16-bit samples are
    scaled to 8 bits first."""
    if image.mode.startswith("I"):
        image = image.convert("I").point(lambda value: value / 256)
    elif image.has_transparency_data:
        white = Image.new("RGBA", image.size, "white")
        image = Image.alpha_composite(white, image.convert("RGBA"))
    return image.convert("RGB").tobytes()


def _new_name(library: Sequence[Picture], name: str) -> str:
    """The name without blanks at its ends, after the checks of the plug-in's name input."""
    name = name.strip(_BLANK)
    if not name:
        raise ModelError(_NEW_NAME)
    if any(c < " " or c == "<" for c in name) or not _encodable(name):
        raise ModelError(_BAD_CHARACTER)
    if any(p.name == name for p in library):
        raise ModelError(_NAME_EXISTS, _NEW_NAME)
    return name


def _encodable(text: str) -> bool:
    try:
        text.encode(ENCODING)
    except UnicodeEncodeError:
        return False
    return True


def _find(library: Sequence[Picture], name: str) -> Picture:
    picture = next((p for p in library if p.name == name), None)
    if picture is None:
        raise LkExtError(f"There is no picture named {name!r}")
    return picture


def image_section(library: Sequence[Picture]) -> Section:
    """The ``Image`` section of these pictures, in the form the plug-in saves."""
    body = b"".join(
        b"<%s%d>\r\nName=%s\r\nValue=%s\r\n\r\n</%s%d>\r\n"
        % (
            _TAG.encode(),
            index,
            _encode(p.name),
            p.bmp.hex().upper().encode(),
            _TAG.encode(),
            index,
        )
        for index, p in enumerate(sorted(library, key=_key))
    )
    return Section.raw(_TAG, body)


def _with(stream: DBStream, library: Sequence[Picture]) -> DBStream:
    """The stream with an ``Image`` section of these pictures."""
    section = image_section(library)
    sections = list(stream.sections)
    index = next((i for i, s in enumerate(sections) if s.tag == _TAG), None)
    if index is None:
        sections.insert(0, section)
    else:
        sections[index] = section
    return replace(stream, sections=tuple(sections))


def _point(stream: DBStream, old: str | None, new: str) -> DBStream:
    """The stream with String 3 of display level 0 set to ``new`` where it is ``old`` (or
    always for None)."""
    return replace(
        stream,
        records=tuple(
            replace(r, strings=(*r.strings[:2], new, *r.strings[3:]))
            if r.record_type == RecordType.DISPLAY_LEVEL_0
            and (old is None or r.strings[2] == old)
            else r
            for r in stream.records
        ),
    )


def _key(picture: Picture) -> bytes:
    return _encode(picture.name)


def _encode(text: str) -> bytes:
    return text.encode(ENCODING, _ERRORS)


def _value(pairs: Sequence[tuple[str, str]], key: str) -> str:
    return next((value for name, value in pairs if name == key), "")
