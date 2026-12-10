"""Stored symbol payloads and the panel's language resource image."""

from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .blob import MAX_PROJECT_SIZE, RcpError
from .compile_model import ProjectView
from .image import Image
from .project import Project


class _ResourceTree(ET.TreeBuilder):
    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise RcpError("Language resources cannot contain document types")


def system_texts(items: tuple[str | None, ...], address: int) -> bytes:
    """Build little-endian text pointers and aligned, terminated UTF-8 strings."""
    address += address & 1
    pointers = bytearray()
    payload = bytearray()
    for text in items:
        pointer = address + 4 * len(items) + len(payload)
        if not 0 <= pointer < 1 << 32:
            raise RcpError("System text pointer exceeds the image address range")
        pointers.extend(struct.pack("<I", pointer))
        payload.extend((text or "").encode("utf-8") + b"\0")
        payload.extend(bytes(len(payload) & 1))
        if len(payload) + len(pointers) > MAX_PROJECT_SIZE:
            raise RcpError("System text image is too large")
    return bytes(pointers + payload)


@dataclass(frozen=True)
class Language:
    firmware: bool
    texts: tuple[str | None, ...] = ()
    font_sizes: tuple[int, ...] = ()

    @classmethod
    def from_xml(cls, data: bytes) -> Language:
        if len(data) > MAX_PROJECT_SIZE:
            raise RcpError("Language resource is too large")
        try:
            root = ET.fromstring(data, parser=ET.XMLParser(target=_ResourceTree()))
            header = root.find("Header")
            if header is None:
                raise RcpError("Language resource has no header")
            firmware = header.findtext("IsFirmwarePart")
            if firmware not in ("true", "false"):
                raise RcpError("Language resource has no firmware designation")
            sizes = tuple(int(header.findtext(f"Fontsize{i}", "0")) for i in (1, 2, 3))
            if any(not 0 <= n <= 255 for n in sizes):
                raise RcpError("Invalid language font size")
            return cls(
                firmware == "true",
                tuple(i.findtext("Text") for i in root.iter("Item")),
                sizes,
            )
        except (ET.ParseError, ValueError) as exc:
            raise RcpError(f"Invalid language resource: {exc}") from exc


@dataclass(frozen=True)
class Assets:
    language: Language
    symbols: bytes = b""
    font: bytes = b""
    font_address: int | None = None

    def image(self, base: int) -> bytes:
        """Link the three asset segments; fixed-address font bytes cannot be relocated."""
        result = bytearray(struct.pack(">10I", 40, 0, 0, 0, 0, 0, 0, 0, 0, 0))
        text = (
            b""
            if self.language.firmware
            else system_texts(self.language.texts, base + 40)
        )
        for slot, data in ((28, text), (32, self.symbols), (36, self.font)):
            if data:
                address = base + len(result)
                if slot == 36 and self.font_address != address:
                    raise RcpError(
                        "The stored font cannot be relocated; regenerate it with the source tool"
                    )
                struct.pack_into(">I", result, slot, address)
                result.extend(data)
                if slot != 36:
                    result.extend(bytes(-len(result) % 4))
        if any(self.language.font_sizes) and not self.font:
            raise RcpError(
                "A new font image is required; font generation is not implemented"
            )
        return bytes(result)

    @classmethod
    def from_project(
        cls, project: Project, *, language: Language | None = None
    ) -> Assets:
        view = ProjectView(project)
        texts = view.member(project.root, "rcpSystemTexts")
        if texts is not None:
            font = view.member(texts, "rcpFont")
            sizes = () if font is None else tuple(view.bytes(font, "sizes"))
            text_values: list[str | None] = []
            for item in view.collection(texts, "textList"):
                text = view.member(item, "text")
                if text is not None and not isinstance(text, str):
                    raise RcpError("Invalid stored system text")
                text_values.append(text)
            language = Language(
                bool(view.member(texts, "isFirmwarePart")),
                tuple(text_values),
                sizes,
            )
        if language is None:
            raise RcpError(
                "Import the panel's system language resource before compiling"
            )
        symbols = view.member(project.root, "rcpUserBitmaps")
        data = bytearray()
        if symbols is not None:
            used: set[int] = set()
            for symbol in view.collection(symbols, "symbols"):
                if not view.number(symbol, "referenceCount"):
                    continue
                index = view.number(symbol, "index")
                if not 0 <= index <= 255 or index in used:
                    raise RcpError("Invalid or duplicate stored symbol index")
                used.add(index)
                data.append(index)
                for name in ("bigImage", "smallImage"):
                    payload = view.member(symbol, name)
                    if payload is None:
                        raise RcpError(
                            f"Symbol {index} requires a new image; symbol generation is not implemented"
                        )
                    values = view.bytes(payload)
                    if not values:
                        raise RcpError(f"Symbol {index} has no {name} payload")
                    data.extend(values)
        font_data = b""
        font_address: int | None = None
        if (
            any(language.font_sizes)
            and project.container is not None
            and not project.changed
        ):
            section = next(
                (s for s in project.container.sections if s.tag == b"SYSB"), None
            )
            if section is not None:
                image = Image.read(section.data)
                resource = next((r for r in image.resources if r.index == 5), None)
                if resource is not None and len(resource.data) >= 40:
                    font_address = struct.unpack_from(">I", resource.data, 36)[0]
                    start = font_address - resource.address
                    if 40 <= start < len(resource.data):
                        font_data = resource.data[start:]
                    elif font_address:
                        raise RcpError("Stored font pointer is outside its resource")
        return cls(language, bytes(data), font_data, font_address)
