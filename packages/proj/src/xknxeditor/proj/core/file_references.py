"""References of an application program to the files of its manufacturer.

Up to project/14 ``HelpFile``, ``ContextHelpFile`` and ``IconFile`` of an application program hold the
path of a file as text (``6\\info\\berker.hlp``); from project/20 on they hold the id of an entry of the
manufacturer's ``Baggages.xml``. A path left in data of the newer schemas is read as such an id and
makes the whole archive unreadable.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from html import unescape
from xml.sax.saxutils import quoteattr

# The first schema version in which the attributes hold ids.
FILE_IDS_SINCE = 20

_NAMES = (b"HelpFile", b"IconFile")  # b"HelpFile" is also in b"ContextHelpFile"
_FILE_ATTRIBUTES = {b"HelpFile", b"ContextHelpFile", b"IconFile"}
_PROGRAM_TAG = re.compile(rb"""<ApplicationProgram(?=\s)(?:[^>"']|"[^"]*"|'[^']*')*>""")
# The translation of one of them. Neither a path nor an id holds "<" or ">".
_TRANSLATION_TAG = re.compile(
    rb"""<Translation\s(?:[^<>]*\s)?AttributeName\s*=\s*"""
    rb"""["'](?:HelpFile|ContextHelpFile|IconFile)["'][^<>]*>"""
)
_ATTRIBUTE = re.compile(rb"""\s+(?P<name>[\w:.-]+)\s*=\s*(?P<value>"[^"]*"|'[^']*')""")
_BAGGAGE_ID = re.compile(r"M-[0-9A-Fa-f]{4}_BG-")


def current_file_references(data: bytes, listing: Callable[[], bytes]) -> bytes:
    """The application program ``data`` with ids in place of the paths of its files.

    ``listing`` returns the ``Baggages.xml`` of the manufacturer (empty when there is none); it is
    only read when ``data`` has a path. A file that is not listed there does not come with the
    product data: its reference is left out, in a translation the text is empty. The same object
    comes back when there is no path."""
    if not any(name in data for name in _NAMES):
        return data
    ids: dict[str, str] | None = None

    def current(value: bytes) -> str | None:
        """The id for the quoted ``value``, "" without one, None when it is no path."""
        nonlocal ids
        text = unescape(value[1:-1].decode("utf-8", "replace"))
        if not text or _BAGGAGE_ID.match(text):
            return None
        if ids is None:
            ids = _ids_by_path(listing())
        return ids.get(_path_key(text), "")

    def program_attribute(match: re.Match[bytes]) -> bytes:
        name = match["name"]
        if name not in _FILE_ATTRIBUTES or (new := current(match["value"])) is None:
            return match[0]
        return b" " + name + b"=" + quoteattr(new).encode() if new else b""

    def translated_attribute(match: re.Match[bytes]) -> bytes:
        if match["name"] != b"Text" or (new := current(match["value"])) is None:
            return match[0]
        return b" Text=" + quoteattr(new).encode()

    changed = _PROGRAM_TAG.sub(
        lambda tag: _ATTRIBUTE.sub(program_attribute, tag[0]), data
    )
    changed = _TRANSLATION_TAG.sub(
        lambda tag: _ATTRIBUTE.sub(translated_attribute, tag[0]), changed
    )
    return data if changed == data else changed


def _path_key(path: str) -> str:
    """``path`` as it is compared: names of files do not depend on case."""
    return path.replace("/", "\\").strip("\\").lower()


def _ids_by_path(listing: bytes) -> dict[str, str]:
    """The ids of the files of a ``Baggages.xml`` by their path."""
    if not listing:
        return {}
    try:
        root = ET.fromstring(listing)
    except ET.ParseError:
        return {}
    return {
        _path_key(f"{element.get('TargetPath', '')}\\{element.get('Name', '')}"): id_
        for element in root.iter()
        if element.tag.rsplit("}", 1)[-1] == "Baggage" and (id_ := element.get("Id"))
    }
