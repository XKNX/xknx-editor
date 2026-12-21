"""Read and write the configuration value (``244_Info``) the plug-in stores per device.

The value is an 8-byte header (device id and payload length, both 32-bit little endian) and
the payload. The payload starts with a ``<BlobInfo>`` section (older plug-in versions leave it
out), followed by the data stream unless the plug-in keeps the stream in a file of its own
(``fBlobDataExtern=1``). The plug-in's export files hold the data stream alone.

The data stream is text with CR LF line ends: comment lines, then sections, each ``<tag>``, a
body and ``</tag>`` CR LF. ``<Version>``, the optional ``<Header>`` and ``<DB>`` come first and
hold lines; the sections after them differ between device families and are kept as they are.
Text is cp1252; bytes cp1252 leaves undefined are kept through a round trip.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from xknxeditor.vendor.lkext.records import (
    COMPANY_LINE,
    HEADER_LINE,
    LkExtError,
    Record,
)

__all__ = [
    "ENCODING",
    "INFO_NAME",
    "Blob",
    "DBStream",
    "Pairs",
    "Section",
    "read_blob",
    "read_stream",
    "write_blob",
    "write_stream",
]

INFO_NAME = "244_Info"
ENCODING = "cp1252"

type Pairs = tuple[tuple[str, str], ...]

_HEADER = struct.Struct("<II")
_CRLF = b"\r\n"
_ERRORS = "surrogateescape"


@dataclass(frozen=True)
class Section:
    """A section of the data stream; ``body`` is everything between ``<tag>`` and ``</tag>``."""

    tag: str
    body: bytes

    @classmethod
    def raw(cls, tag: str, content: bytes) -> Section:
        """A section with ``content`` between the tag lines, as the plug-in writes binary data."""
        return cls(tag, _CRLF + content + _CRLF)

    @property
    def content(self) -> bytes:
        """The body without one leading CR and LF (the LF only after the CR) and without one
        trailing LF and then one CR."""
        body = self.body
        start = 0
        if body.startswith(b"\r"):
            start = 2 if body.startswith(b"\n", 1) else 1
        end = len(body)
        if end > start and body[end - 1] == 0x0A:
            end -= 1
        if end > start and body[end - 1] == 0x0D:
            end -= 1
        return body[start:end]

    def pairs(self) -> Pairs:
        """The ``key=value`` lines of the content."""
        return _pairs(_lines(_decode(self.content)))

    def sections(self) -> tuple[Section, ...]:
        """The sections nested in the content, e.g. ``<Image0>`` in ``<Image>``."""
        return _split(self.content, 0)


@dataclass(frozen=True)
class DBStream:
    """The data stream. ``version`` and ``header`` are the ``key=value`` lines of their
    sections (``header`` is None without the section); ``sections`` are the sections after
    ``<DB>``, in order."""

    version: Pairs
    header: Pairs | None
    records: tuple[Record, ...]
    sections: tuple[Section, ...] = ()
    comments: tuple[str, ...] = (HEADER_LINE, COMPANY_LINE)

    def section(self, tag: str) -> Section | None:
        """The first section after ``<DB>`` with this tag."""
        return next((section for section in self.sections if section.tag == tag), None)


@dataclass(frozen=True)
class Blob:
    """The stored value. ``info`` holds the ``<BlobInfo>`` lines (None without the section);
    ``stream`` is None when the payload holds no data stream."""

    device_id: int
    info: Pairs | None
    stream: DBStream | None = None


def read_blob(data: bytes) -> Blob:
    """The value as stored."""
    if len(data) < _HEADER.size:
        raise LkExtError("Plug-in data is too short")
    device_id, length = _HEADER.unpack_from(data)
    if length + _HEADER.size != len(data):
        raise LkExtError(
            f"Plug-in data holds {len(data) - _HEADER.size} bytes, its header says {length}"
        )
    payload = data[_HEADER.size :]
    info: Pairs | None = None
    position = 0
    if payload.startswith(b"<BlobInfo>"):
        section, position = _next_section(payload, 0)
        info = _pairs(_body_lines(section))
    rest = payload[position:]
    return Blob(device_id, info, read_stream(rest) if rest else None)


def write_blob(blob: Blob) -> bytes:
    """The value to store."""
    payload = b""
    if blob.info is not None:
        payload = _write_section(_lines_section("BlobInfo", _pair_lines(blob.info)))
    if blob.stream is not None:
        payload += write_stream(blob.stream)
    return _HEADER.pack(blob.device_id, len(payload)) + payload


def read_stream(data: bytes) -> DBStream:
    """The data stream, as held in the stored value or in an export file."""
    comments: list[str] = []
    position = 0
    while position < len(data) and not data.startswith(b"<", position):
        end = data.find(_CRLF, position)
        if end < 0:
            raise LkExtError("Plug-in data stream has no sections")
        comments.append(_decode(data[position:end]))
        position = end + len(_CRLF)
    sections = list(_split(data, position))

    def take(tag: str) -> Section | None:
        return sections.pop(0) if sections and sections[0].tag == tag else None

    version = take("Version")
    header = take("Header")
    db = take("DB")
    if version is None or db is None:
        raise LkExtError("Plug-in data stream does not start with <Version> and <DB>")
    return DBStream(
        version=_pairs(_body_lines(version)),
        header=None if header is None else _pairs(_body_lines(header)),
        records=tuple(Record.from_line(line) for line in _body_lines(db)),
        sections=tuple(sections),
        comments=tuple(comments),
    )


def write_stream(stream: DBStream) -> bytes:
    """The data stream's bytes."""
    sections = [_lines_section("Version", _pair_lines(stream.version))]
    if stream.header is not None:
        sections.append(_lines_section("Header", _pair_lines(stream.header)))
    sections.append(
        _lines_section("DB", [record.to_line() for record in stream.records])
    )
    sections += stream.sections
    comments = "".join(f"{comment}\r\n" for comment in stream.comments)
    return _encode(comments) + b"".join(_write_section(section) for section in sections)


def _split(data: bytes, position: int) -> tuple[Section, ...]:
    sections: list[Section] = []
    while position < len(data):
        section, position = _next_section(data, position)
        sections.append(section)
    return tuple(sections)


def _next_section(data: bytes, position: int) -> tuple[Section, int]:
    """The section starting at ``position`` and the position after its line."""
    close = data.find(b">", position)
    if (
        not data.startswith(b"<", position)
        or data.startswith(b"/", position + 1)
        or close < 0
    ):
        raise LkExtError(f"Plug-in data has no section start at byte {position}")
    name = data[position + 1 : close]
    tag = _decode(name)
    closing = b"</" + name + b">"
    end = data.find(closing, close + 1)
    if end < 0:
        raise LkExtError(f"Plug-in data section <{tag}> has no end")
    after = end + len(closing)
    if not data.startswith(_CRLF, after):
        raise LkExtError(
            f"Plug-in data section <{tag}> is not followed by a line break"
        )
    return Section(tag, data[close + 1 : end]), after + len(_CRLF)


def _write_section(section: Section) -> bytes:
    name = _encode(section.tag)
    closing = b"</" + name + b">"
    if closing in section.body:
        raise ValueError(f"Section <{section.tag}> must not contain its end tag")
    return b"<" + name + b">" + section.body + closing + _CRLF


def _lines_section(tag: str, lines: list[str]) -> Section:
    return Section(tag, _encode("\r\n" + "".join(f"{line}\r\n" for line in lines)))


def _body_lines(section: Section) -> list[str]:
    """The lines of a section written as a line list: a line break after the tag, then every
    line with its own line break."""
    text = _decode(section.body)
    if not (text.startswith("\r\n") and text.endswith("\r\n")):
        raise LkExtError(f"Plug-in data section <{section.tag}> does not hold lines")
    return text[2:].split("\r\n")[:-1]


def _pairs(lines: list[str]) -> Pairs:
    pairs: list[tuple[str, str]] = []
    for line in lines:
        key, separator, value = line.partition("=")
        if not separator:
            raise LkExtError(f"Plug-in data line {line!r} is not key=value")
        pairs.append((key, value))
    return tuple(pairs)


def _pair_lines(pairs: Pairs) -> list[str]:
    return [f"{key}={value}" for key, value in pairs]


def _lines(text: str) -> list[str]:
    lines = text.split("\r\n")
    if not lines[-1]:
        lines.pop()
    return lines


def _encode(text: str) -> bytes:
    return text.encode(ENCODING, _ERRORS)


def _decode(data: bytes) -> str:
    return data.decode(ENCODING, _ERRORS)
