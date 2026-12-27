"""Lossless project streams and ordered binary containers."""

from __future__ import annotations

import copy
import io
import struct
import zipfile
import zlib
from dataclasses import dataclass

from xknxeditor.vendor.powertool.nrbf import (
    Document,
    Limits,
    Record,
    read_document,
    write_document,
)

from .blob import MAX_PROJECT_SIZE, RcpError

LIMITS = Limits(size=MAX_PROJECT_SIZE, records=4_000_000, cells=16_000_000)
_ENTRY = "rcpblob.tmp"


@dataclass(frozen=True)
class Section:
    tag: bytes
    data: bytes


@dataclass(frozen=True)
class Container:
    """A validated sequence of sections, including opaque sections and a zero trailer."""

    sections: tuple[Section, ...]
    trailer: bytes = b"\0" * 8

    @classmethod
    def read(cls, data: bytes) -> Container:
        if len(data) > MAX_PROJECT_SIZE:
            raise RcpError("RCP container is too large")
        result: list[Section] = []
        offset = 0
        while offset < len(data):
            if len(result) >= 4096:
                raise RcpError("RCP section count limit exceeded")
            if not any(data[offset:]):
                break
            if len(data) - offset < 8:
                raise RcpError("Truncated RCP section header")
            tag, length = struct.unpack_from("<4sI", data, offset)
            offset += 8
            if not tag.isalpha() or length > len(data) - offset:
                raise RcpError("Invalid RCP section tag or length")
            result.append(Section(tag, data[offset : offset + length]))
            offset += length
        for tag in (b"RCPX", b"SYSB"):
            count = sum(s.tag == tag for s in result)
            if count > 1 or (tag == b"RCPX" and count != 1):
                raise RcpError("Missing or duplicate RCP project/image section")
        return cls(tuple(result), data[offset:])

    def payload(self, tag: bytes) -> bytes:
        for section in self.sections:
            if section.tag == tag:
                return section.data
        raise RcpError(f"Missing RCP section {tag!r}")

    def replace(self, tag: bytes, data: bytes | None) -> Container:
        sections = tuple(
            Section(tag, data) if section.tag == tag and data is not None else section
            for section in self.sections
            if section.tag != tag or data is not None
        )
        if data is not None and not any(s.tag == tag for s in self.sections):
            sections += (Section(tag, data),)
        return Container(sections, self.trailer)

    def write(self) -> bytes:
        result = (
            b"".join(
                struct.pack("<4sI", s.tag, len(s.data)) + s.data for s in self.sections
            )
            + self.trailer
        )
        Container.read(result)
        return result


def _archive_entries(
    data: bytes, *, replacement: bytes | None = None
) -> tuple[list[tuple[zipfile.ZipInfo, bytes]], bytes]:
    from xknxeditor.prod.vd.archive import read_entry

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if sum(i.filename == _ENTRY for i in infos) != 1:
                raise RcpError("Missing or duplicate RCP archive project")
            if sum(i.file_size for i in infos) > MAX_PROJECT_SIZE:
                raise RcpError("RCP archive is too large")
            entries: list[tuple[zipfile.ZipInfo, bytes]] = []
            for info in infos:
                if info.flag_bits & 1 or info.compress_type not in (0, 8):
                    raise RcpError("Unsupported RCP archive compression or encryption")
                payload = (
                    replacement
                    if info.filename == _ENTRY and replacement is not None
                    else read_entry(archive, info)
                )
                entries.append((info, payload))
            return entries, archive.comment
    except (
        zipfile.BadZipFile,
        RuntimeError,
        NotImplementedError,
        EOFError,
        zlib.error,
    ) as exc:
        raise RcpError(f"Invalid RCP archive: {exc}") from exc


def _zip_project(stream: bytes, original: bytes | None = None) -> bytes:
    if original is None:
        info = zipfile.ZipInfo(_ENTRY, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        entries, comment = [(info, stream)], b""
    else:
        # Project already checked the original member when loading it.
        entries, comment = _archive_entries(original, replacement=stream)
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w") as archive:
        archive.comment = comment
        for info, payload in entries:
            archive.writestr(copy.copy(info), payload)
    return target.getvalue()


def packaged(data: bytes) -> bytes:
    """The project file ``data`` as a container: a raw project packaged, a container as is."""
    if data[:1] != b"\0":
        return data
    return Container((Section(b"RCPX", _zip_project(data)),)).write()


def unpack_project(data: bytes) -> tuple[Container | None, bytes]:
    """Return the container, if present, and its original stream without parsing the graph."""
    if data[:1] == b"\0":
        return None, data
    container = Container.read(data)
    entries, _ = _archive_entries(container.payload(b"RCPX"))
    return container, next(
        payload for info, payload in entries if info.filename == _ENTRY
    )


class Project:
    """A typed graph with its original bytes; unchanged saves preserve every input byte."""

    def __init__(self, data: bytes) -> None:
        self.container, stream = unpack_project(data)
        self._nans: dict[bytes, float] = {}
        try:
            self.document = read_document(stream, LIMITS, self._nans)
        except (ValueError, UnicodeError) as exc:
            raise RcpError(f"Invalid RCP project: {exc}") from exc
        root = self.document.resolve(self.document.root)
        if (
            not isinstance(root, Record)
            or root.type_name != "BJE.rcp.RCPData.InnerProject"
        ):
            raise RcpError("Not an RCP project")
        # Version 2 lacks only the channel name and super-global lists.
        version = root.members.get("version")
        if version not in (2, 3):
            raise RcpError(f"Unsupported RCP project version {version}")
        self._original = data
        self._stream = stream
        self._baseline: Document | None = None

    @property
    def original_stream(self) -> bytes:
        """The validated input stream, including its original padding."""
        return self._stream

    @property
    def changed(self) -> bool:
        # Read again from the input when first asked: most projects are only read.
        if self._baseline is None:
            self._baseline = read_document(self._stream, LIMITS, self._nans)
        return self.document != self._baseline

    def stream(self, *, force: bool = False) -> bytes:
        """Return a raw project file; force reserializes the graph for validation."""
        if not force and not self.changed:
            return self._stream
        try:
            return write_document(self.document, LIMITS, preserve_unreferenced=True)
        except (ValueError, UnicodeError) as exc:
            raise RcpError(f"Cannot serialize RCP project: {exc}") from exc

    def save(self, *, changed: bool | None = None) -> bytes:
        """Preserve the input format and discard an obsolete compiled image after edits.

        ``changed`` can be supplied by a caller that tracked all edits to the graph.
        """
        if changed is None:
            changed = self.changed
        if not changed:
            return self._original
        stream = self.stream(force=True)
        if self.container is None:
            return stream
        archive = _zip_project(stream, self.container.payload(b"RCPX"))
        return self.container.replace(b"RCPX", archive).replace(b"SYSB", None).write()

    def as_container(self) -> bytes:
        """Package a raw project, preserving an existing container when present."""
        if self.container is not None:
            return self.save()
        return packaged(self.stream())

    @property
    def root(self) -> Record:
        value = self.document.resolve(self.document.root)
        assert isinstance(value, Record)
        return value
