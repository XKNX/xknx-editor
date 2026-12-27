"""Databases read from byte-built assemblies, intact and damaged."""

import pytest

from packages.vendor.tests.rcp_assembly_support import (
    STRING,
    VOID,
    AssemblyBuilder,
    op,
    serialized,
    signature,
)
from xknxeditor.vendor.rcp.pdb import extract_database

_APPLICATION_ATTRIBUTE = "BJE.pp.ProductData.ApplicationAttribute"


def test_attributes_the_extraction_does_not_use_keep_the_database_readable() -> None:
    builder = AssemblyBuilder()
    application = builder.product_type("Example.App", "Application")
    known = builder.member_ref(_APPLICATION_ATTRIBUTE, ".ctor", signature(VOID, STRING))
    data = b"\1\0" + serialized("Group") + b"\0\0"
    builder.attribute(application, known, data)
    builder.attribute(builder.type_ref("Example.Elsewhere"), known, data)
    builder.type_def("Example.MarkAttribute", "System.Attribute")
    own = builder.method(".ctor", signature(VOID), b"\x2a")
    builder.attribute(application, own, b"\1\0\0\0")
    database = extract_database(builder.build())
    definition = database.definitions["Example.App"]
    assert definition.attributes["Arguments"] == ("Group",)
    assert [d.construct for d in definition.diagnostics] == [
        "attribute Example.MarkAttribute"
    ]


@pytest.mark.parametrize(
    "entry",
    [
        b"\x03\x00\xd8\x00",  # half of a surrogate pair
        b"\x09a\0b\0",  # longer than the heap
        b"\x0aa\0b\0",
        b"\xff",  # no length
    ],
)
def test_damaged_string_constants_are_reported(entry: bytes) -> None:
    builder = AssemblyBuilder()
    builder.product_type("Example.App", "Application")
    # The heap ends on a multiple of four, without padding behind the entry.
    builder.user_strings += bytes(-(len(builder.user_strings) + len(entry)) % 4)
    token = 0x70 << 24 | len(builder.user_strings)
    builder.user_strings += entry
    getter = signature(STRING, instance=False)
    builder.method("get_Damaged", getter, op(0x72, token) + b"\x2a")
    definition = extract_database(builder.build()).definitions["Example.App"]
    assert "Damaged" not in definition.fields
    assert not definition.methods["get_Damaged"].understood


def test_string_constants_keep_every_character() -> None:
    builder = AssemblyBuilder()
    builder.product_type("Example.App", "Application")
    texts = {"get_A": "", "get_B": "\ufeffmark", "get_C": "K\u00fcche \U0001f4a1"}
    for name, text in texts.items():
        code = builder.ldstr(text) + b"\x2a"
        builder.method(name, signature(STRING, instance=False), code)
    definition = extract_database(builder.build()).definitions["Example.App"]
    assert definition.fields == {"A": "", "B": texts["get_B"], "C": texts["get_C"]}
