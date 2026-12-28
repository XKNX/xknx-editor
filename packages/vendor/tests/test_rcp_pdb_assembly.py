"""Databases read from byte-built assemblies, intact and damaged."""

import struct
from pathlib import Path

import pytest

from packages.vendor.tests.rcp_assembly_support import (
    I4,
    I8,
    OBJECT,
    STRING,
    U4,
    U8,
    VOID,
    AssemblyBuilder,
    class_type,
    op,
    resource_stream,
    serialized,
    signature,
)
from xknxeditor.vendor.rcp.pdb import (
    Database,
    Expression,
    PdbError,
    extract_database,
    read_database,
)

_PD = "BJE.pp.ProductData."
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


_STATIC_OBJECT = signature(OBJECT, instance=False)


def _small() -> AssemblyBuilder:
    """An application with one channel and two texts."""
    builder = AssemblyBuilder()
    application = builder.product_type("Example.App", "Application")
    builder.product_type("Channel1", "Channel", outer=application)
    builder.channel_factory(builder.constructor(), 3)
    entries = {"First": "One", "Second": "Two"}
    builder.resource("Example.Texts.resources", resource_stream(entries))
    return builder


def _satellite(
    culture: str = "de",
    *,
    name: str = "ExampleDatabase.resources",
    version: tuple[int, int, int, int] = (1, 2, 3, 4),
) -> bytes:
    builder = AssemblyBuilder(name, version, culture, contracts=())
    entries = {"First": "Eins"}
    builder.resource("Example.Texts.de.resources", resource_stream(entries))
    return builder.build()


def _constructs(database: Database, type_name: str = "Example.App") -> list[str]:
    return [d.construct for d in database.diagnostics if d.type_name == type_name]


def test_definitions_fields_and_texts_of_a_complete_database() -> None:
    database = extract_database(_small().build(), satellites=(_satellite(),))
    assert (database.assembly_name, database.assembly_version) == (
        "ExampleDatabase",
        "1.2.3.4",
    )
    (application,) = database.applications
    assert application.children == ("Example.App+Channel1",)
    (channel,) = database.descendants("Example.App", "channel")
    assert channel.parent == "Example.App"
    assert channel.complete
    assert channel.fields == {
        "AppType": 0,
        "Name": "Example channel",
        "Num": 3,
        "DName": None,
        "DNum": 0,
        "Visible": 1,
        "DisplayOrder": 2,
        "ItemID": Expression("guid", ("00000000-0000-0000-0000-000000000003",)),
    }
    assert database.texts == {
        "": {"First": "One", "Second": "Two"},
        "de": {"First": "Eins"},
    }
    assert set(database.source_hashes) == {
        "ExampleDatabase",
        "ExampleDatabase.resources/de",
    }
    assert database.diagnostics == ()


def test_satellite_beside_the_database_is_read_unless_others_are_given(
    tmp_path: Path,
) -> None:
    path = tmp_path / "Example.dll"
    path.write_bytes(_small().build())
    assert set(read_database(path).texts) == {""}
    path.with_name("Example.resources.dll").write_bytes(_satellite("de"))
    assert set(read_database(path).texts) == {"", "de"}
    other = tmp_path / "other.dll"
    other.write_bytes(_satellite("fr"))
    assert set(read_database(path, satellites=(other,)).texts) == {"", "fr"}
    with pytest.raises(PdbError, match="count limit"):
        read_database(path, satellites=(other,) * 33)


@pytest.mark.parametrize(
    ("satellites", "reason"),
    [
        ((_satellite(name="Other.resources"),), "identity"),
        ((_satellite(version=(1, 2, 3, 5)),), "identity"),
        ((_satellite(culture=""),), "identity"),
        ((_satellite(), _satellite()), "Duplicate satellite culture"),
        ((b"",) * 33, "bundle size limit"),
    ],
)
def test_satellites_of_another_database_are_refused(
    satellites: tuple[bytes, ...], reason: str
) -> None:
    with pytest.raises(PdbError, match=reason):
        extract_database(_small().build(), satellites=satellites)


@pytest.mark.parametrize("contracts", [(), ("ProductData",), ("PDBEnums",)])
def test_databases_without_a_known_contract_are_refused(
    contracts: tuple[str, ...],
) -> None:
    with pytest.raises(PdbError, match="contract version: None"):
        extract_database(AssemblyBuilder(contracts=contracts).build())
    builder = AssemblyBuilder(contracts=contracts)
    for name in {"ProductData", "PDBEnums"} - set(contracts):
        builder.assembly_ref(name, "9.0.0.0")
    with pytest.raises(PdbError, match=r"9\.0\.0\.0"):
        extract_database(builder.build())


def test_repeated_assembly_references_stay_distinguishable() -> None:
    builder = _small()
    builder.assembly_ref("System", "2.0.0.0")
    builder.assembly_ref("System", "4.0.0.0")
    references = extract_database(builder.build()).assembly_references
    assert references["System"] == "2.0.0.0"
    assert references["System, Version=4.0.0.0"] == "4.0.0.0"
    builder.assembly_ref("System", "4.0.0.0")
    with pytest.raises(PdbError, match="Duplicate assembly reference"):
        extract_database(builder.build())
    builder = _small()
    builder.assembly_ref("ProductData", "4.0.337.0")
    with pytest.raises(PdbError, match="Ambiguous product contract"):
        extract_database(builder.build())


def test_every_truncated_file_is_a_domain_error() -> None:
    data = _small().build()
    for size in range(0, len(data), 7):
        with pytest.raises(PdbError):
            extract_database(data[:size])


def _change(table: int, row: int, column: int, value: int) -> bytes:
    builder = _small()
    builder.rows[table][row][column] = value
    return builder.build()


@pytest.mark.parametrize(
    ("table", "row", "column", "value", "reason"),
    [
        (2, 1, 3, 0xFFF1, "Invalid CLI metadata"),  # base type
        (41, 0, 0, 0x7FFF, "Invalid CLI metadata"),  # nested type
        (41, 0, 1, 3, "Cyclic"),  # type nested in itself
        (6, 0, 4, 0x7FFF, "Invalid CLI metadata"),  # method signature
        (10, 0, 0, 1 << 3 | 2, "Unsupported member owner"),  # module as owner
        (40, 0, 0, 0x7FFFFFFF, "Truncated"),  # resource offset
        (40, 0, 3, 1 << 2 | 1, "External manifest resource"),
    ],
)
def test_damaged_metadata_rows_are_domain_errors(
    table: int, row: int, column: int, value: int, reason: str
) -> None:
    with pytest.raises(PdbError, match=reason):
        extract_database(_change(table, row, column, value))


@pytest.mark.parametrize("count", [0, 2])
def test_exactly_one_assembly_identity_is_required(count: int) -> None:
    builder = _small()
    builder.rows[32] = builder.rows[32] * count
    with pytest.raises(PdbError, match="exactly one assembly identity"):
        extract_database(builder.build())


def test_resources_with_ambiguous_content_are_refused() -> None:
    builder = _small()
    builder.resource("Example.Texts.resources", b"")
    with pytest.raises(PdbError, match="Duplicate manifest resource"):
        extract_database(builder.build())
    builder = _small()
    builder.resource("Example.More.resources", resource_stream({"First": "Other"}))
    with pytest.raises(PdbError, match="Duplicate localized resource key"):
        extract_database(builder.build())


def test_resources_other_than_texts_are_listed_but_not_read() -> None:
    builder = _small()
    builder.resource("Example.Symbol.png", b"not a resource stream")
    builder.resource("Example.Mixed.resources", resource_stream({"Count": None}))
    database = extract_database(builder.build())
    assert "Count" not in database.texts[""]
    assert _constructs(database, "Example.Mixed.resources") == [
        "non-text resource Count: ResourceTypeCode(8)"
    ]


def _attribute(data: bytes, *parameters: bytes, name: str = "Application") -> Database:
    builder = AssemblyBuilder()
    application = builder.product_type("Example.App", "Application")
    constructor = builder.member_ref(
        f"{_PD}{name}Attribute", ".ctor", signature(VOID, *parameters)
    )
    builder.attribute(application, constructor, data)
    return extract_database(builder.build())


def test_attribute_arguments_and_named_values() -> None:
    data = b"\1\0" + serialized("Group") + serialized(None) + b"\3\0"
    data += b"\x54\x02" + serialized("Hidden") + b"\1"
    data += b"\x53\x0e" + serialized("Label") + serialized("K\u00fcche")
    data += b"\x54\x0e" + serialized("Hint") + serialized(None)
    database = _attribute(data, STRING, STRING)
    assert database.definitions["Example.App"].attributes == {
        "AttributeType": _APPLICATION_ATTRIBUTE,
        "Arguments": ("Group", None),
        "Hidden": True,
        "Label": "K\u00fcche",
        "Hint": None,
    }
    assert database.diagnostics == ()


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"\2\0\0\0", "Invalid custom attribute header"),
        (b"\1\0", "Truncated"),
        (b"\1\0\0\0\0", "Trailing attribute data"),
        (b"\1\0\x41\0", "field count limit"),
        (b"\1\0\1\0\x55", "Unsupported attribute field kind"),
        (b"\1\0\1\0\x54\x08\x01A", "Unsupported attribute field type"),
        (b"\1\0\1\0\x54\x02\xff", "Missing attribute field name"),
        (b"\1\0\1\0\x54\x02\x01A\2", "Invalid attribute boolean"),
        (b"\1\0\1\0\x54\x0e\x01A\x05x", "Truncated"),
        (b"\1\0\1\0\x54\x0e\x01A\x01\xff", "Invalid metadata string encoding"),
        (b"\1\0\1\0\x54\x0e\xe0", "Invalid compressed metadata integer"),
    ],
)
def test_damaged_attributes_are_reported_for_their_definition(
    data: bytes, reason: str
) -> None:
    database = _attribute(data)
    definition = database.definitions["Example.App"]
    assert definition.attributes == {}
    assert not definition.complete
    (construct,) = _constructs(database)
    assert reason in construct


def test_attributes_with_other_arguments_or_types_are_reported() -> None:
    assert _constructs(_attribute(b"\1\0\1\0\0\0\0\0", I4)) == [
        "Unsupported attribute argument type i4"
    ]
    assert _constructs(_attribute(b"\1\0\0\0", name="Unknown")) == [
        f"attribute {_PD}UnknownAttribute"
    ]


def test_signatures_keep_the_structure_of_their_types() -> None:
    builder = _small()
    channel = 3 | 2 << 24
    generic = class_type(builder.type_ref("Example.Map"))
    spec = builder.type_spec(
        b"\x15" + generic + b"\2" + class_type(channel) + b"\x1d" + STRING
    )
    kinds = (class_type(spec), b"\x10" + I4, b"\x0f" + U8, b"\x45\x18")
    builder.method("Example", signature(VOID, *kinds, instance=False), b"\x2a")
    method = extract_database(builder.build()).methods[-1]
    assert method.parameter_types == (
        "Example.Map<Example.App+Channel1,[]string>",
        "&i4",
        "*u8",
        "pinned native int",
    )


@pytest.mark.parametrize(
    ("blob", "reason"),
    [
        (b"\0\1\1", "Truncated"),
        (b"\0\0\1\1", "signature suffix"),
        (b"\0\x81\x01\1", "argument count limit"),
        (b"\0\0\x1b", "Unsupported signature element 0x1b"),
        (b"\0\0\x12\x03", "Invalid signature type token"),
        (b"\0\0\x12\xc0\x01\x00\x00", "Unresolved type token"),
        (b"\0\0\x12\x7e", "type specification"),
        (b"\0\0" + b"\x1d" * 16 + b"\1", "nesting limit"),
    ],
)
def test_damaged_signatures_are_refused(blob: bytes, reason: str) -> None:
    builder = _small()
    builder.method("Example", blob, b"\x2a")
    with pytest.raises(PdbError, match=reason):
        extract_database(builder.build())


@pytest.mark.parametrize(
    ("blob", "reason"),
    [
        (b"\x12\x06", "cyclic"),
        (b"\x1d\x12\x06", "cyclic"),
        (b"\1\1", "specification suffix"),
    ],
)
def test_damaged_type_specifications_are_refused(blob: bytes, reason: str) -> None:
    builder = _small()
    builder.type_spec(blob)
    with pytest.raises(PdbError, match=reason):
        extract_database(builder.build())


def _fat(code: bytes, *, flags: int = 0x3003, size: int | None = None) -> bytes:
    size = len(code) if size is None else size
    return struct.pack("<HHII", flags, 8, size, 0) + code


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (_fat(b"\x2a", flags=0x3001), "invalid method header"),
        (_fat(b"\x2a", flags=0x2003), "truncated fat header"),
        (_fat(b"\x2a", size=1 << 30), "Method body size limit"),
        (_fat(b"\x2a", size=1 << 16), "Invalid or ambiguous PE address"),
        (b"\x06\x24", "unknown opcode 0x0024"),
        (b"\x06\x20", "truncated ldc.i4 operand"),
        # sections that follow the code: too short, no exception table, too long
        (_fat(b"\0\0\0\x2a", flags=0x300B) + b"\1\3\0\0", "section length"),
        (_fat(b"\0\0\0\x2a", flags=0x300B) + b"\2\4\0\0", "unsupported method"),
        (_fat(b"\0\0\0\x2a", flags=0x300B) + b"\x41\xff\xff\xff", "section length"),
        (
            _fat(b"\0\0\0\x2a", flags=0x300B)
            + b"\1\x10\0\0"
            + struct.pack("<HHBHBI", 0, 0, 9, 1, 1, 0),
            "exception region outside method",
        ),
    ],
)
def test_damaged_method_bodies_only_affect_their_method(
    body: bytes, reason: str
) -> None:
    builder = _small()
    builder.method("get_Damaged", _STATIC_OBJECT, b"", body=body)
    builder.method(
        "get_Intact", signature(I4, instance=False), b"", body=b"\x0a\x1d\x2a"
    )
    definition = extract_database(builder.build()).definitions["Example.App+Channel1"]
    (diagnostic,) = definition.methods["get_Damaged"].diagnostics
    assert reason in diagnostic.construct
    assert "Damaged" not in definition.fields
    assert definition.fields["Intact"] == 7


@pytest.mark.parametrize("fat", [False, True])
def test_registration_catch_is_read_from_its_method_section(fat: bool) -> None:
    builder = _small()
    shared = _PD + "SuperGlobalParameterList"
    instance = builder.member_ref(shared, "get_Instance", _STATIC_OBJECT)
    add = builder.member_ref(shared, "Add", signature(VOID, OBJECT, I4, I4))
    handle = builder.member_ref(
        "System.Type", "GetTypeFromHandle", signature(OBJECT, OBJECT, instance=False)
    )
    prefix = b"\x1d\x0a"
    body = op(0x28, instance) + op(0xD0, 2 << 24 | 2) + op(0x28, handle)
    body += b"\x06\x06" + op(0x6F, add) + b"\xde\x03"
    code = prefix + body + b"\x26\xde\x00\x06\x2a"
    code += bytes(-len(code) % 4)  # the section starts on a multiple of four
    region = (0, 2, len(body), 2 + len(body), 3, builder.type_ref("System.Exception"))
    # An empty table in front, as sections may follow each other.
    data = _fat(code, flags=0x300B) + b"\x81\4\0\0"
    data += (
        b"\x41\x1c\0\0" + struct.pack("<6I", *region)
        if fat
        else b"\1\x10\0\0" + struct.pack("<HHBHBI", *region)
    )
    builder.method("get_Value", signature(I4, instance=False), b"", body=data)
    method = extract_database(builder.build()).methods[-1]
    assert method.understood, method.diagnostics
    assert method.cases[0].value == 7
    (effect,) = method.cases[0].effects
    assert effect.operation == "define-global"
    assert effect.arguments[0] == Expression("type", ("Example.App",))


def test_static_values_and_helpers_are_available_to_other_types() -> None:
    builder = AssemblyBuilder()
    builder.product_type("Example.App", "Application")
    builder.type_def("Example.Constants", "System.Object")
    table = builder.field("Table", b"\x1d\x05")
    raw = builder.field("Raw", I4, data=b"\x04\x05\x06")
    code = b"\x19" + op(0x8D, builder.type_ref("System.Byte")) + b"\x25" + op(0xD0, raw)
    initialize = builder.member_ref(
        "System.Runtime.CompilerServices.RuntimeHelpers",
        "InitializeArray",
        signature(VOID, OBJECT, OBJECT, instance=False),
    )
    code += op(0x28, initialize) + op(0x80, table) + b"\x2a"
    use = builder.method("Use", signature(I8, I8, instance=False), b"\x02\x2a")
    # Declared after the type that reads it: static values are extracted first.
    builder.product_type("Example.Second", "Application")
    builder.method("get_Table", _STATIC_OBJECT, op(0x7E, table) + b"\x2a")
    builder.method(
        "get_Used", signature(I8, instance=False), b"\x1e\x6a" + op(0x28, use) + b"\x2a"
    )
    builder.type_def("Example.Late", "System.Object")
    builder.method(".cctor", signature(VOID, instance=False), code)
    definition = extract_database(builder.build()).definitions["Example.Second"]
    assert definition.fields == {"Table": (4, 5, 6), "Used": 8}


def test_static_data_outside_the_file_is_reported() -> None:
    builder = _small()
    raw = builder.field("Raw", I4)
    code = b"\x19" + op(0x8D, builder.type_ref("System.Byte")) + b"\x25" + op(0xD0, raw)
    initialize = builder.member_ref(
        "System.Runtime.CompilerServices.RuntimeHelpers",
        "InitializeArray",
        signature(VOID, OBJECT, OBJECT, instance=False),
    )
    builder.method("get_Raw", _STATIC_OBJECT, code + op(0x28, initialize) + b"\x2a")
    method = extract_database(builder.build()).methods[-1]
    assert [d.construct for d in method.diagnostics] == ["Field has no static data"]


def test_factories_without_a_complete_definition_are_reported() -> None:
    builder = AssemblyBuilder()
    builder.product_type("Example.App", "Application")
    new = op(0x73, builder.constructor())
    builder.method("Create", _STATIC_OBJECT, new + b"\x2a")
    database = extract_database(builder.build())
    assert _constructs(database) == ["uninitialized or non-instance factory result"]
    assert database.definitions["Example.App"].fields == {}


def test_constructor_with_other_effects_does_not_supply_defaults() -> None:
    builder = AssemblyBuilder()
    builder.type_def("Example.App", _PD + "Application")
    field = builder.field("Extra", I4)
    base = builder.member_ref(_PD + "Application", ".ctor", signature(VOID))
    code = b"\x02" + op(0x28, base) + b"\x02\x17" + op(0x7D, field) + b"\x2a"
    constructor = builder.method(".ctor", signature(VOID), code)
    builder.method("Create", _STATIC_OBJECT, op(0x73, constructor) + b"\x2a")
    assert _constructs(extract_database(builder.build())) == [
        "unsupported constructor effects",
        "unresolved constructor Example.App",
    ]


def test_constructor_defaults_and_references_reach_the_created_object() -> None:
    builder = AssemblyBuilder()
    base = _PD + "Channel"
    set_type = builder.member_ref(base, "set_AppType", signature(VOID, I4))
    builder.product_type(
        "Example.Channel", "Channel", code=b"\x02\x19" + op(0x6F, set_type)
    )
    builder.channel_factory(builder.constructor(), 1)
    get = builder.member_ref(_PD + "Application", "get_Referenced", signature(OBJECT))
    add = builder.member_ref(
        _PD + "Referenced", "set_Item", signature(VOID, STRING, STRING)
    )
    code = b""
    for name in ("One", "Two"):
        code += b"\x02" + op(0x6F, get) + builder.ldstr(name) + builder.ldstr("Target")
        code += op(0x6F, add)
    builder.product_type("Example.App", "Application", code=code)
    initialize = builder.member_ref(
        _PD + "Application", "Initialize", signature(VOID, *[OBJECT] * 10)
    )
    new = op(0x73, builder.constructor()) + b"\x25" + b"\x14" * 9 + builder.guid(1)
    builder.method("Create", _STATIC_OBJECT, new + op(0x6F, initialize) + b"\x2a")
    definitions = extract_database(builder.build()).definitions
    assert definitions["Example.Channel"].fields["AppType"] == 3
    assert definitions["Example.App"].fields["Referenced"] == (
        ("One", "Target"),
        ("Two", "Target"),
    )


def test_recipes_list_their_constant_sizes_codes_and_offsets() -> None:
    builder = AssemblyBuilder()
    builder.product_type("Example.App", "Application")
    context = _PD + "CreateImageContext"
    allocate = builder.member_ref(context, "AllocParameters", signature(U4, U4))
    entry = builder.member_ref(
        context, "CreateStdFunctionTabEntry", signature(U4, U4, I4, OBJECT)
    )
    code = b"\x03\x1f\x0c" + op(0x6F, allocate) + b"\x0a"
    code += b"\x03\x06\x1a\x14" + op(0x6F, entry) + b"\x26"
    builder.method("CompileImage", signature(VOID, OBJECT), code + b"\x2a")
    (recipe,) = extract_database(builder.build()).definitions["Example.App"].recipes
    assert recipe.parameter_byte_counts == (12,)
    assert recipe.function_codes == (4,)
    assert recipe.object_index_offsets == ()


def _symbols(entries: list[tuple[int, bytes]], *, suffix: bytes = b"") -> Database:
    """A bitmap variable with built-in symbols, each a list step and a stored index."""
    builder = AssemblyBuilder()
    variable = _PD + "Variable_Bitmap"
    builder.product_type("Example.Symbol", "Variable_Bitmap")
    constructor = builder.constructor()

    def member(owner: str, name: str, result: bytes = VOID) -> int:
        return builder.member_ref(owner, name, signature(result))

    images = b"\x02" + op(0x7B, builder.field("images", OBJECT))
    box = op(0x8C, builder.type_ref("System.Int32"))
    arrays, assembly = "System.Collections.ArrayList", "System.Reflection.Assembly"
    code = images + b"\x2c\x07" + images + b"\x2a\x02"
    code += op(0x73, member(arrays, ".ctor")) + op(0x7D, 4 << 24 | 1) + b"\x15\x0a"
    code += op(0x28, member(assembly, "GetExecutingAssembly", OBJECT)) + b"\x0b"
    for number, (step, index) in enumerate(entries):
        code += images + b"\x07" + builder.ldstr(f"symbol{number}.png")
        code += op(0x6F, member(assembly, "GetManifestResourceStream", OBJECT))
        code += op(0x73, member("System.Drawing.Bitmap", ".ctor"))
        code += op(0x6F, member(arrays, "Add", I4)) + b"\x26\x02"
        code += op(0x28, member(variable, "get_IndexMap", OBJECT))
        code += b"\x06" + bytes([0x16 + step]) + b"\x58\x25\x0a" + box + index + box
        code += op(0x6F, member("System.Collections.Hashtable", "Add"))
    builder.method("get_ImageList", signature(OBJECT), code + suffix + images + b"\x2a")
    initialize = builder.member_ref(
        variable, "Initialize", signature(VOID, OBJECT, OBJECT)
    )
    create = op(0x73, constructor) + b"\x0a\x06\x06"
    create += op(0x6F, member(variable, "get_ImageList", OBJECT)) + builder.guid(1)
    create += op(0x6F, initialize) + b"\x06\x2a"
    builder.method("Create", _STATIC_OBJECT, create)
    return extract_database(builder.build())


def test_built_in_symbols_keep_list_order_and_stored_index() -> None:
    database = _symbols([(1, b"\x18"), (1, b"\x1f\x20"), (1, b"\x20\0\1\0\0")])
    assert database.definitions["Example.Symbol"].fields["ImageList"] == (
        (2, "symbol0.png"),
        (32, "symbol1.png"),
        (256, "symbol2.png"),
    )


@pytest.mark.parametrize(
    ("entries", "suffix"),
    [([], b""), ([(2, b"\x17")], b""), ([(1, b"\x17")], b"\0")],
)
def test_other_symbol_lists_leave_the_factory_unresolved(
    entries: list[tuple[int, bytes]], suffix: bytes
) -> None:
    database = _symbols(entries, suffix=suffix)
    definition = database.definitions["Example.Symbol"]
    assert "ImageList" not in definition.fields
    assert [d.construct for d in definition.methods["Create"].diagnostics] == [
        "Unresolved bitmap image list"
    ]
