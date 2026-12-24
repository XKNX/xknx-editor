"""Elements of product data that have another name from a schema version on.

Product data of an older schema can be lifted to a newer one by changing its namespace, as long as
the elements renamed in between get their new name too. An element under a name its schema does not
have makes the whole file unreadable.
"""

from __future__ import annotations

import re

# Old name -> (new name, first schema version with the new name). What this table must hold follows
# from the generated bindings: a test compares those of all versions.
RENAMED_ELEMENTS: dict[str, tuple[str, int]] = {
    "ParameterBlockRename": ("Rename", 12),
}

# A comment, a CDATA section or a processing instruction, whose text can look like a tag, or the
# beginning of a start or end tag up to and including one of the old names.
_OLD_TAG = re.compile(
    rb"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|(?P<open></?)(?P<name>"
    + b"|".join(name.encode() for name in RENAMED_ELEMENTS)
    + rb")(?=[\s/>])",
    re.DOTALL,
)


def current_element_names(xml_bytes: bytes, version: str) -> bytes:
    """``xml_bytes`` with the element names schema ``version`` has in place of the older ones.

    Only the names in start and end tags change, never a text or a value. The same object comes
    back when there is nothing to rename."""
    since = int(version) if version.isdigit() else 0
    names = {
        old.encode(): new.encode()
        for old, (new, first) in RENAMED_ELEMENTS.items()
        if since >= first and old.encode() in xml_bytes
    }
    if not names:
        return xml_bytes

    def rename(match: re.Match[bytes]) -> bytes:
        new = names.get(match["name"])
        return match[0] if new is None else match["open"] + new

    return _OLD_TAG.sub(rename, xml_bytes)
