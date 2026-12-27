"""Databases read from byte-built assemblies, intact and damaged."""

from packages.vendor.tests.rcp_assembly_support import (
    STRING,
    VOID,
    AssemblyBuilder,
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
