"""Ordered image recipes, resource references and optional original projects."""

import struct
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from packages.vendor.tests.rcp_fixtures import local_raw_projects
from xknxeditor.vendor.rcp.assets import Assets, Language, system_texts
from xknxeditor.vendor.rcp.blob import RcpError
from xknxeditor.vendor.rcp.compile_model import Object, Parameter
from xknxeditor.vendor.rcp.compiler import compile_project, merge
from xknxeditor.vendor.rcp.image import Image
from xknxeditor.vendor.rcp.parameters import ParameterSpec
from xknxeditor.vendor.rcp.pdb import read_database
from xknxeditor.vendor.rcp.pdb.evaluation import Values
from xknxeditor.vendor.rcp.pdb.model import (
    Case,
    Database,
    Effect,
    Expression,
    Method,
    Value,
)
from xknxeditor.vendor.rcp.profiles import PROFILES, Profile
from xknxeditor.vendor.rcp.project import Project
from xknxeditor.vendor.rcp.recipes import Context, Runtime, apply_recipe
from xknxeditor.vendor.rcp.tables import (
    Address,
    Association,
    format_tables,
    recover_tables,
)


def compiler_database() -> Database:
    from packages.vendor.tests.test_rcp_defaults import product_database

    database = product_database()
    product = database.products[0]
    context = "BJE.pp.ProductData.CreateImageContext::AdditionalData"
    table = Expression("result", (1,))
    product.methods["PreCompileImage"] = recipe(
        Effect(1, "new", "System.Collections.Hashtable", ()),
        Effect(
            2,
            "call",
            "System.Collections.Hashtable::Add",
            (table, "App2StartAddress", 0x5A1000),
        ),
        Effect(3, "store", context, (CTX, table)),
    )
    parameter = database.of_kind("parameter")[0]
    parameter.fields["AddressAttribute"] = 1
    parameter.methods["Create"] = Method(
        "Create",
        1,
        (),
        (
            Case(
                (),
                Expression(
                    "instance", (parameter.type_name, tuple(parameter.fields.items()))
                ),
            ),
        ),
        (),
    )
    channel = Expression(
        "element",
        (
            Expression("field", ("BJE.pp.ProductData.CreateImageData::Channels", DATA)),
            Expression("argument", (3,)),
        ),
    )
    parameters = Expression(
        "field",
        ("BJE.pp.ProductData.CreateImageData+ChannelData::ParameterData", channel),
    )
    database.applications[0].methods["CompileImage"] = recipe(
        call(1, "CreateStdParameters", 1, parameters, None),
        call(2, "CreateStdFunctionTabEntry", Expression("result", (1,)), 1, None),
    )
    return database


def test_fresh_synthetic_project_compiles_with_language_resource() -> None:
    from xknxeditor.vendor.rcp.defaults import create_project

    database = compiler_database()
    project = create_project(database, 7)
    compiled = compile_project(
        project, database, individual_address=0x1101, language=Language(True)
    )
    image = compiled.image
    assert image.version == 2
    assert image.resources[0].data[28:30] == b"\7\0"
    assert image.resources[0].mask is not None and image.resources[0].mask[29] == 0
    assert Image.read(image.write()) == image
    assert compiled.functions == ((28, 1),)


def test_original_font_payload_is_preserved_only_without_graph_changes() -> None:
    from xknxeditor.vendor.rcp.defaults import create_project
    from xknxeditor.vendor.rcp.graph import Graph

    database = compiler_database()
    project = create_project(database, 7)
    graph = Graph(project.document)
    font = graph.object("Example.Font", {"sizes": graph.array((10, 0, 0), primitive=2)})
    texts = graph.object(
        "Example.Language", {"rcpFont": font, "isFirmwarePart": True, "textList": None}
    )
    graph.set(project.root, "rcpSystemTexts", texts)
    image = compile_project(
        project, database, individual_address=0x1101, first_download=True
    ).image
    payload = Assets(
        Language(True, font_sizes=(10,)), font=b"font bytes", font_address=0x5A1028
    ).image(0x5A1000)
    resource = replace(
        image.resources[1], address=0x5A1000, data=payload, mask=b"\xff" * len(payload)
    )
    image = replace(
        image, resources=(image.resources[0], resource, *image.resources[2:])
    )
    saved = Project(project.as_container())
    assert saved.container is not None
    saved = Project(saved.container.replace(b"SYSB", image.write()).write())
    assert Assets.from_project(saved).image(0x5A1000) == payload
    saved.root.members["newProject"] = False
    with pytest.raises(RcpError, match="font generation"):
        Assets.from_project(saved).image(0x5A1000)


CTX = Expression("argument", (1,))
DATA = Expression("argument", (2,))
PARAMETERS = Expression(
    "field", ("BJE.pp.ProductData.CreateImageData::GlobalParameters", DATA)
)


def call(offset: int, name: str, *args: Value) -> Effect:
    return Effect(
        offset, "call", "BJE.pp.ProductData.CreateImageContext::" + name, (CTX, *args)
    )


def recipe(*effects: Effect, cases: tuple[Case, ...] | None = None) -> Method:
    return Method("CompileImage", 0, (), cases or (Case((), None, effects),), ())


def test_recipe_applies_masks_before_later_explicit_writes() -> None:
    fields: dict[str, Runtime] = {
        "GlobalParameters": (
            Parameter("bits", ParameterSpec(0, 1, 8, 15, initial=128), 5),
            Parameter("word", ParameterSpec(1, 2, 10), 0xABCD),
        )
    }
    method = recipe(
        call(1, "CreateStdParameters", 3, PARAMETERS, None),
        call(2, "ApplyByteParameter", 0, 32, 48),
        call(3, "ApplyWordParameter", 1, 0x1234, True),
    )
    result = apply_recipe(Context(), method, fields, 0, Values())
    assert result.parameters == b"\xa5\x12\x34"
    assert len(result.parameter_map) == 2


def test_recipe_shifts_and_combines_the_channel_into_a_byte() -> None:
    value = Expression("or", (Expression("shl", (Expression("argument", (3,)), 4)), 1))
    method = recipe(
        call(1, "AllocParameters", 1), call(2, "ApplyByteParameter", 0, value)
    )
    assert apply_recipe(Context(), method, {}, 2, Values()).parameters == b"\x21"


def test_recipe_writes_texts_in_the_context_code_page() -> None:
    fields: dict[str, Runtime] = {
        "GlobalParameters": (Parameter("text", ParameterSpec(0, 5, 11), "Süd"),)
    }
    method = recipe(call(1, "CreateStdParameters", 5, PARAMETERS, None))
    assert (
        apply_recipe(Context(), method, fields, 0, Values()).parameters
        == b"S\xc3\xbcd\0"
    )
    assert (
        apply_recipe(Context(encoding="cp1252"), method, fields, 0, Values()).parameters
        == b"S\xfcd\0\0"
    )


def test_recipe_discards_unselected_allocations_and_rejects_unknown_calls() -> None:
    condition = Expression("result", (1,))
    result = apply_recipe(
        Context(),
        recipe(
            cases=(
                Case(
                    (Expression("truth", (condition,)),),
                    None,
                    (call(1, "AllocParameters", 3),),
                ),
                Case(
                    (Expression("not", (condition,)),),
                    None,
                    (call(1, "AllocParameters", 5),),
                ),
            )
        ),
        {},
        0,
        Values(),
    )
    assert result.parameters == bytes(5)
    with pytest.raises(RcpError, match="Unsupported recipe call"):
        apply_recipe(result, recipe(call(1, "Unrecognized")), {}, 0, Values())


def test_context_flags_and_associations_depend_on_links() -> None:
    item = Object(2, 8, True, True, True, True, True, True, ())
    context = Context()
    assert context.create_objects((item,), rcp_flags=True) == 0
    assert context.objects[2].flags == 0xAB
    assert len(context.objects) == 3
    context.create_objects(
        (
            replace(
                item, position=0, links=(Address(1, speaker=True), Address(2, True))
            ),
        ),
        rcp_flags=True,
    )
    assert context.objects[3].flags == 0xFF
    assert context.associations == [Association(0, 3, True), Association(1, 3, False)]


def test_all_device_links_contribute_speaker_flags_before_object_encoding() -> None:
    from xknxeditor.vendor.rcp.compile_model import Channel, Device
    from xknxeditor.vendor.rcp.pdb.model import Definition
    from xknxeditor.vendor.rcp.recipes import compile_device

    app = Definition("Example.Application", "", "application", None)
    channel = Expression(
        "element",
        (
            Expression("field", ("BJE.pp.ProductData.CreateImageData::Channels", DATA)),
            Expression("argument", (3,)),
        ),
    )
    objects = Expression(
        "field",
        (
            "BJE.pp.ProductData.CreateImageData+ChannelData::CommunicationObjectData",
            channel,
        ),
    )
    app.methods["CompileImage"] = recipe(
        call(1, "CreateRcpCommunicationObjects", objects, DATA, None)
    )
    first = Object(
        0,
        0,
        False,
        False,
        True,
        False,
        False,
        False,
        (Address(9), Address(4)),
        (False, True),
    )
    second = replace(first, links=(Address(9, speaker=True),), senders=(False,))
    product = Definition("Example.Product", "", "product", None)
    result = compile_device(
        Device(
            product,
            (),
            (
                Channel("one", app, 1, (), (first,), Values()),
                Channel("two", app, 2, (), (second,), Values()),
            ),
            Values(),
        )
    )
    assert result.addresses == [Address(9, speaker=True), Address(4)]
    assert result.objects[0].flags == 0x4F
    assert result.associations[:2] == [
        Association(1, 0, True),
        Association(0, 0, False),
    ]


def test_internal_only_connections_do_not_emit_an_empty_speaker_property(
    monkeypatch,
) -> None:
    from xknxeditor.vendor.rcp import compiler
    from xknxeditor.vendor.rcp.defaults import create_project
    from xknxeditor.vendor.rcp.tables import Object as TableObject

    database = compiler_database()
    project = create_project(database, 7)
    context = Context(
        addresses=[Address(1, True)],
        associations=[Association(0, 0, True)],
        objects=[TableObject(7, 0)],
        additional={"App2StartAddress": 0x5A1000},
    )
    monkeypatch.setattr(compiler, "compile_device", lambda device, **_: context)
    result = compile_project(
        project, database, individual_address=0, language=Language(True)
    )
    assert all((p.object_index, p.pid) != (1, 53) for p in result.image.properties)
    assert result.image.resources[2].data == b"\0\0"


def test_merge_relocates_objects_functions_and_preserves_input_fragments() -> None:
    first = Context(
        parameters=bytearray(b"\x00\x01"),
        functions=[
            {"ParamOffset": 0, "FunctionCode": 1, "ObjectIndexParameterOffset": 0}
        ],
    )
    first.create_objects(
        (Object(0, 0, True, False, True, False, False, False, (Address(9),)),),
        rcp_flags=True,
    )
    second = Context(
        parameters=bytearray(b"\x00\x01"),
        functions=[
            {"ParamOffset": 0, "FunctionCode": 2, "ObjectIndexParameterOffset": 0}
        ],
    )
    second.create_objects(
        (Object(0, 0, False, True, True, False, False, False, (Address(9),)),),
        rcp_flags=True,
    )
    result = merge((first, second))
    assert result.parameters == b"\x00\x01\x00\x02"
    assert second.parameters == b"\x00\x01"
    assert result.functions[1] == {
        "ParamOffset": 2,
        "FunctionCode": 2,
        "ObjectIndexParameterOffset": 0,
    }
    tables = format_tables(
        tuple(result.addresses), tuple(result.associations), tuple(result.objects)
    )
    recovered = recover_tables(tables)
    assert len(recovered.addresses) == 1
    assert [(a.address, a.object_index) for a in recovered.associations] == [
        (9, 0),
        (9, 1),
    ]


@pytest.mark.parametrize("count", [-1, 1 << 32])
def test_recipe_capacity_is_checked_before_allocation(count: int) -> None:
    with pytest.raises(RcpError, match="capacity"):
        apply_recipe(
            Context(), recipe(call(1, "AllocParameters", count)), {}, 0, Values()
        )


def test_language_texts_and_asset_pointer_alignment() -> None:
    data = system_texts(("ä", None, "x"), 0x1001)
    assert struct.unpack_from("<3I", data) == (0x100E, 0x1012, 0x1014)
    assert data[12:] == b"\xc3\xa4\0\0\0\0x\0"
    assets = Assets(Language(False, ("ab",)), symbols=b"\x80ab")
    image = assets.image(0x5A1000)
    assert struct.unpack_from(">3I", image, 28) == (0x5A1028, 0x5A1030, 0)
    assert image[48:] == b"\x80ab\0"
    with pytest.raises(RcpError, match="font generation"):
        Assets(Language(True, font_sizes=(10,))).image(0x1000)
    font = Assets(Language(True, font_sizes=(10,)), font=b"stored", font_address=0x1028)
    assert font.image(0x1000)[40:] == b"stored"
    with pytest.raises(RcpError, match="cannot be relocated"):
        font.image(0x2000)


def test_language_resource_rejects_document_types_and_missing_header() -> None:
    with pytest.raises(RcpError, match="document types"):
        Language.from_xml(b'<!DOCTYPE x [<!ENTITY a "x">]><x>&a;</x>')
    with pytest.raises(RcpError, match="header"):
        Language.from_xml(b"<x/>")
    assert Language.from_xml(
        b"<SystemRessource><Header><IsFirmwarePart>true</IsFirmwarePart></Header></SystemRessource>"
    ) == Language(True, (), (0, 0, 0))


def local_project(source: str) -> tuple[Path, Project]:
    roots = tuple(Path(__file__).resolve().parents[3].glob(".*/rcp"))
    if not roots:
        pytest.skip("Local panel files are not installed")
    root = roots[0]
    if source.startswith("DI-"):
        archives = tuple(root.glob("*.knxproj"))
        if not archives:
            pytest.skip("Local project archive is not installed")
        with zipfile.ZipFile(archives[0]) as archive:
            names = [
                n
                for n in archive.namelist()
                if n.endswith(source + "_SystemBDownload.dat")
            ]
            if not names:
                pytest.skip("Local panel configuration is not installed")
            data = archive.read(names[0])
    else:
        files = local_raw_projects(f"PDB_{source}_100C_102")
        if not files:
            pytest.skip("Local raw project is not installed")
        data = files[0].read_bytes()
    return root, Project(data)


@pytest.mark.parametrize("source", ["6136", "6936", "DI-9", "DI-10"])
def test_optional_compile_projects_is_deterministic_and_address_independent(
    source: str,
) -> None:
    root, project = local_project(source)
    family = "6136" if source in ("6136", "DI-9") else "6936"
    path = root / "bin" / f"PDB_{family}_100C_102.dll"
    if not path.is_file():
        pytest.skip("Local product database is not installed")
    database = read_database(path)
    original = project.save()
    compiled = compile_project(project, database, individual_address=0x1101)
    again = compile_project(project, database, individual_address=0x1101)
    assert again.image.write() == compiled.image.write()
    moved = compile_project(project, database, individual_address=0x1102)
    assert moved.image.resources == compiled.image.resources
    assert moved.image.properties == compiled.image.properties
    data = compiled.image.write()
    assert data[:2] + data[4:] == moved.image.write()[:2] + moved.image.write()[4:]
    assert Image.read(data) == compiled.image
    assert project.save() == original
    assert compiled.image.version == 3
    app = compiled.image.resources[0].data
    pointers = struct.unpack_from(">7I", app)
    count = int.from_bytes(app[pointers[6] : pointers[6] + 2], "big")
    assert count == len(compiled.functions)
    assert len(app) == pointers[6] + 2 + 5 * count
    assert all(28 <= address <= pointers[6] for address, _ in compiled.functions)


@pytest.mark.parametrize("source", ["DI-9", "DI-10"])
def test_optional_byte_exact_compiled_reference(source: str) -> None:
    root, project = local_project(source)
    reference = root / f"{source}.sysb"
    if not reference.is_file():
        pytest.skip("No compiled resource-image reference is installed")
    expected = reference.read_bytes()
    header = Image.read(expected)
    family = "6136" if source == "DI-9" else "6936"
    path = root / "bin" / f"PDB_{family}_100C_102.dll"
    if not path.is_file():
        pytest.skip("Local product database is not installed")
    result = compile_project(
        project,
        read_database(path),
        individual_address=header.individual_address,
        domain_address=header.domain_address,
    )
    assert result.image.write() == expected


@pytest.mark.parametrize("profile", [p for p in PROFILES if p.code >= 7])
def test_optional_compile_fresh_profiles(profile: Profile) -> None:
    from xknxeditor.vendor.rcp.defaults import create_project

    roots = tuple(Path(__file__).resolve().parents[3].glob(".*/rcp"))
    if not roots:
        pytest.skip("Local panel files are not installed")
    path = roots[0] / "bin" / (profile.assembly + ".dll")
    if not path.is_file():
        pytest.skip("Local product database is not installed")
    database = read_database(path)
    project = create_project(database, profile.code)
    compilation = compile_project(
        project, database, individual_address=0, language=Language(True)
    )
    assert Image.read(compilation.image.write()) == compilation.image
    assert compilation.functions
    assert compilation.image.version == (3 if profile.code > 12 else 2)
