"""Resource reads, explicit losses and conservative function parameter reconstruction."""

import struct
from dataclasses import replace

import pytest

from packages.vendor.tests.test_rcp_compiler import compiler_database
from packages.vendor.tests.test_rcp_defaults import factory
from xknxeditor.vendor.rcp.assets import Language
from xknxeditor.vendor.rcp.blob import RcpError
from xknxeditor.vendor.rcp.compiler import compile_project
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.pdb.model import Recipe
from xknxeditor.vendor.rcp.recovery import (
    DeviceImage,
    functions,
    read_device_image,
    recover,
)
from xknxeditor.vendor.rcp.tables import (
    Address,
    Association,
    Object,
    format_tables,
    recover_tables,
)


def sample():
    database = compiler_database()
    app = database.applications[0]
    app.recipes = (Recipe(app.methods["CompileImage"], (1,), (1,), ()),)
    compiled = compile_project(
        create_project(database, 7),
        database,
        individual_address=0x1101,
        language=Language(True),
    )
    return database, DeviceImage.from_image(compiled.image)


def test_compiled_function_reconstructs_stored_value_and_reports_missing_identities():
    database, image = sample()
    result = recover(image, database)
    assert len(result.functions) == 1
    function = result.functions[0]
    assert function.candidates == (database.applications[0].type_name,)
    assert [(p.offset, p.value.value) for p in function.parameters] == [(28, 7)]
    assert function.parameters[0].value.losses
    assert result.losses
    assert not function.issues


def test_a_shared_function_code_does_not_select_an_application_by_default():
    database, image = sample()
    app = replace(database.applications[0], type_name="Example.SecondApplication")
    database.definitions[app.type_name] = app
    function = recover(image, database).functions[0]
    assert len(function.candidates) == 2
    assert not function.parameters
    assert function.issues == ("Function code has no unique application identity",)


def test_applications_sharing_a_function_code_recover_the_fields_they_store_alike():
    from copy import deepcopy

    database, image = sample()
    app = database.applications[0]
    second = replace(app, type_name="BJE.RCP.ProductDatabase.Second")
    value = deepcopy(database.definitions[app.type_name + "+Value"])
    value.type_name, value.parent = second.type_name + "+Value", second.type_name
    database.definitions.update({second.type_name: second, value.type_name: value})
    function = recover(image, database).functions[0]
    assert [(p.key, p.offset, p.value.value) for p in function.parameters] == [
        ("Value", 28, 7)
    ]
    assert function.issues == ("Function code has no unique application identity",)
    factory(value, Mask=15)
    assert not recover(image, database).functions[0].parameters


@pytest.mark.parametrize(
    ("updates", "recovered"),
    [({"Type": 20}, True), ({"Type": 20, "SubType": 2}, False), ({"Type": 21}, False)],
)
def test_only_built_in_symbol_indexes_are_recovered(updates, recovered):
    database, image = sample()
    factory(database.of_kind("parameter")[0], **updates)
    function = recover(image, database).functions[0]
    assert [p.value.value for p in function.parameters] == ([7] if recovered else [])
    assert recovered or any("Symbol resource identity" in i for i in function.issues)


def test_conditional_and_overwritten_parameters_are_not_recovered():
    from xknxeditor.vendor.rcp.pdb.model import Case, Effect, Expression

    database, image = sample()
    parameter = database.of_kind("parameter")[0]
    parameter.attributes["Conditional"] = True
    function = recover(image, database).functions[0]
    assert not function.parameters
    assert "presence is unknown" in function.issues[0]
    parameter.attributes["Conditional"] = False
    app = database.applications[0]
    method = app.methods["CompileImage"]
    write = Effect(
        5,
        "call",
        "BJE.pp.ProductData.CreateImageContext::ApplyByteParameter",
        (Expression("argument", (1,)), Expression("result", (1,)), 9),
    )
    app.methods["CompileImage"] = replace(
        method, cases=(Case((), None, (*method.cases[0].effects, write)),)
    )
    function = recover(image, database).functions[0]
    assert not function.parameters
    assert "overwrites" in function.issues[0]


@pytest.mark.parametrize("position,value", [(0, 27), (24, 27), (24, 0xFFFF)])
def test_bad_headers_are_refused(position, value):
    _, image = sample()
    data = bytearray(image.application)
    struct.pack_into(">I", data, position, value)
    with pytest.raises(RcpError, match="pointer"):
        functions(bytes(data))


class Memory:
    def __init__(self, image: DeviceImage):
        self.bases = {1: 0x4000, 2: 0x5000, 3: 0x9000, 4: 0xFFF0}
        self.memory = {
            1: image.tables.addresses,
            2: image.tables.associations,
            3: image.tables.objects,
            4: image.application,
        }
        self.speakers = image.tables.speakers
        self.reads = []
        self.width = 2 if image.tables.short else 4

    async def read_table_reference(self, object_index):
        return self.bases[object_index]

    async def read_property_element_size(self, object_index, property_id):
        assert (object_index, property_id) == (2, 23)
        return self.width

    async def read_property(self, object_index, property_id, *, start_index=1, count=1):
        assert (object_index, property_id) == (1, 53)
        if start_index == 0:
            assert count == 1
            return len(self.speakers).to_bytes(2, "big")
        assert 1 <= count <= 10
        return self.speakers[start_index - 1 : start_index - 1 + count]

    async def read_memory(self, address, count, *, user=False):
        assert user == (address >= 0x10000)
        assert user or address + count <= 0x10000
        self.reads.append((address, count, user))
        for key, base in self.bases.items():
            if base <= address and address + count <= base + len(self.memory[key]):
                return self.memory[key][address - base : address - base + count]
        raise AssertionError(f"Unexpected read {address:x}+{count}")


@pytest.mark.parametrize("short", [False, True])
async def test_memory_from_compiled_image_recovers_tables_and_crosses_boundary(short):
    database, image = sample()
    tables = format_tables(
        (Address(0x1201, speaker=True), Address(5, internal=True)),
        (Association(0, 0, True), Association(1, 0, False)),
        (Object(0x8F, 3),),
        short=short,
    )
    image = replace(image, tables=tables)
    memory = Memory(image)
    actual = await read_device_image(memory)
    assert actual == image
    result = recover(actual, database)
    assert result.tables.objects == (Object(0x8F, 3),)
    assert result.tables.addresses == (Address(0x1201, speaker=True),)
    assert result.tables.associations[1].internal
    assert result.tables.associations[1].address == 0xF800
    assert any(user for _, _, user in memory.reads)
    assert any(not user for _, _, user in memory.reads)


@pytest.mark.parametrize(
    ("count", "held", "recovered"),
    [
        # The panel of #488: 16 elements from its last download, 136 addresses since.
        (136, b"\x01" + bytes(14) + b"\x80", b"\x01" + bytes(14) + b"\x80\x00"),
        (9, b"\x01\xff\xff", b"\x01\x01"),
        (0, b"\x00", b"\x00"),
    ],
)
async def test_the_speaker_bitmap_is_read_as_long_as_the_device_holds_it(
    count, held, recovered
):
    _, image = sample()
    tables = format_tables(
        tuple(Address(0x0801 + i) for i in range(count)), (), (Object(0x8F, 3),)
    )
    memory = Memory(replace(image, tables=replace(tables, speakers=held)))
    actual = await read_device_image(memory)
    assert actual.tables.speakers == recovered
    speakers = [a.speaker for a in recover_tables(actual.tables).addresses]
    assert [i for i, speaker in enumerate(speakers) if speaker] == (
        [0, 127] if count == 136 else [0, 8] if count == 9 else []
    )


async def test_a_speaker_bitmap_beyond_the_address_capacity_is_refused():
    _, image = sample()
    memory = Memory(image)
    memory.speakers = bytes(257)
    with pytest.raises(RcpError, match="capacity"):
        await read_device_image(memory)


async def test_outside_user_memory_is_refused_without_a_memory_request_to_it():
    _, image = sample()
    memory = Memory(image)
    memory.bases[4] = 0x5A1000
    with pytest.raises(RcpError, match="20-bit"):
        await read_device_image(memory)
    assert all(address < 1 << 20 for address, _, _ in memory.reads)


async def test_unknown_association_width_is_refused_before_reading_tables():
    _, image = sample()
    memory = Memory(image)
    memory.width = 3
    with pytest.raises(RcpError, match="element size"):
        await read_device_image(memory)
    assert not memory.reads


def test_truncated_function_count_is_refused():
    _, image = sample()
    with pytest.raises(RcpError, match="count"):
        functions(image.application[:-1])


@pytest.mark.parametrize("source", ["6136", "6936", "DI-9", "DI-10", "DI-12", "DI-13"])
def test_optional_original_compilation_recovery_matches_mapped_values(source):
    from packages.vendor.tests.test_rcp_compiler import local_project
    from xknxeditor.vendor.rcp.parameters import recover_parameter
    from xknxeditor.vendor.rcp.pdb import read_database
    from xknxeditor.vendor.rcp.profiles import project_profile

    root, project = local_project(source)
    profile = project_profile(project)
    path = root / "bin" / (profile.assembly + ".dll")
    if not path.is_file():
        pytest.skip("Local product database is not installed")
    database = read_database(path)
    compiled = compile_project(project, database, individual_address=0x1101)
    image = DeviceImage.from_image(compiled.image)
    encoding = profile.encoding
    result = recover(image, database, encoding=encoding)
    assert len(result.functions) == len(compiled.functions)
    mapped = {
        (28 + offset + p.spec.offset, p.key): (offset, p)
        for offset, p in compiled.parameter_map
    }
    checked = 0
    for function in result.functions:
        for parameter in function.parameters:
            keys = [
                (parameter.offset, key)
                for key in (
                    (parameter.key,)
                    if len(function.candidates) == 1
                    else tuple(c + "+" + parameter.key for c in function.candidates)
                )
                if (parameter.offset, key) in mapped
            ]
            assert len(keys) == 1
            base, original = mapped[keys[0]]
            expected = recover_parameter(
                image.application,
                original.spec,
                base=28 + base,
                utf8=encoding is None,
                encoding=encoding,
            )
            assert parameter.value == expected
            checked += 1
    assert checked > 0
    assert result.losses
