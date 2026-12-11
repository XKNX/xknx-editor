"""Conditional native edits retain identities and fail atomically."""

import pytest

from packages.vendor.tests.rcp_fixtures import local_raw_projects
from packages.vendor.tests.test_rcp_defaults import factory, product_database
from xknxeditor.vendor.rcp.compile_model import ProjectView
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.edit import Editor, edit_project
from xknxeditor.vendor.rcp.pdb.model import Case, Expression, Method
from xknxeditor.vendor.rcp.project import Project


def test_parameter_edit_round_trip_and_noop() -> None:
    database = product_database()
    original = create_project(database, 7).as_container()
    edit = {
        "action": "parameter",
        "channel": "Device+Channel",
        "parameter": "Value",
        "value": "17",
    }
    updated = edit_project(original, database, [edit])
    editor = Editor(Project(updated), database)
    field = editor.field(editor.channel("Device+Channel"), "Value")
    assert (field.value, field.default) == ("17", "7")
    assert edit_project(updated, database, [edit]) == updated
    before = ProjectView(Project(original))
    after = ProjectView(Project(updated))
    assert before.member(before.devices()[0], "itemID") == after.member(
        after.devices()[0], "itemID"
    )
    assert before.text(before.devices()[0], "productTypeName") == after.text(
        after.devices()[0], "productTypeName"
    )


def version_two(stream: bytes, version: int = 2) -> bytes:
    """``stream`` as an older RCP tool saves it: version 2, without the channel name and
    super-global lists."""
    from dataclasses import replace

    from xknxeditor.vendor.powertool.nrbf import read_document, write_document
    from xknxeditor.vendor.rcp.project import LIMITS

    document = read_document(stream, LIMITS)
    root = document.resolve(document.root)
    assert not isinstance(root, (list, bytes, str)) and root is not None
    missing = ("channelNameList", "superGlobalList")
    info = document.classes[document.root.id]
    kept = [i for i, name in enumerate(info.members) if name not in missing]
    document.classes[document.root.id] = replace(
        info,
        members=tuple(info.members[i] for i in kept),
        types=tuple(info.types[i] for i in kept),
    )
    for name in missing:
        del root.members[name]
    root.members["version"] = version
    return write_document(document, LIMITS)


def test_a_version_2_project_is_edited_read_and_compiled() -> None:
    from packages.vendor.tests.test_rcp_compiler import compiler_database
    from xknxeditor.vendor.rcp.assets import Language
    from xknxeditor.vendor.rcp.compiler import compile_project
    from xknxeditor.vendor.rcp.reader import read_panel

    database = product_database()
    original = version_two(create_project(database, 7).stream())
    with pytest.raises(ValueError, match="version 1"):
        Project(version_two(create_project(database, 7).stream(), 1))
    updated = edit_project(
        original,
        database,
        [{"action": "name", "channel": "Device+Channel", "name": "Kitchen"}],
    )
    project = Project(updated)
    assert project.root.members["version"] == 2
    assert "channelNameList" not in project.root.members
    editor = Editor(project, database)
    assert editor.text(editor.channel("Device+Channel"), "name") == "Kitchen"
    assert "Kitchen" in [
        c.name for f in read_panel(updated).functions for c in f.channels
    ]
    compiled = compile_project(
        Project(version_two(create_project(compiler_database(), 7).stream())),
        compiler_database(),
        individual_address=0x1101,
        language=Language(True),
    )
    assert compiled.image.resources


def test_failed_edit_list_does_not_change_source() -> None:
    database = product_database()
    original = create_project(database, 7).as_container()
    with pytest.raises(ValueError, match="mask"):
        edit_project(
            original,
            database,
            [
                {"action": "name", "channel": "Device+Channel", "name": "Kitchen"},
                {
                    "action": "parameter",
                    "channel": "Device+Channel",
                    "parameter": "Value",
                    "value": "256",
                },
            ],
        )
    editor = Editor(Project(original), database)
    assert editor.text(editor.channel("Device+Channel"), "name") == "Channel"


def test_invalid_application_is_refused() -> None:
    database = product_database()
    original = create_project(database, 7).stream()
    with pytest.raises(ValueError, match="not allowed"):
        edit_project(
            original,
            database,
            [
                {
                    "action": "application",
                    "channel": "Device+Channel",
                    "application": "Missing",
                }
            ],
        )


def test_conditional_parameter_uses_current_value() -> None:
    database = product_database()
    definition = database.definitions["BJE.RCP.ProductDatabase.Unused+Value"]
    definition.attributes["Conditional"] = True
    definition.methods["CanCreate"] = Method("CanCreate", 100, (), (Case((), 1),), ())
    project = create_project(database, 7)
    editor = Editor(project, database)
    editor.apply(
        [
            {
                "action": "parameter",
                "channel": "Device+Channel",
                "parameter": "Value",
                "value": "21",
            }
        ]
    )
    assert editor.field(editor.channel("Device+Channel"), "Value").value == "21"
    assert definition.methods["Create"].cases[0].value == Expression(
        "instance", (definition.type_name, tuple(definition.fields.items()))
    )


def test_built_in_symbols_are_choices_and_user_symbols_stay_read_only() -> None:
    from uuid import UUID

    from xknxeditor.vendor.rcp.pdb.model import Definition

    database = product_database()
    prefix = "BJE.RCP.ProductDatabase."
    symbols = Definition(
        prefix + "Var_Symbol", "BJE.pp.ProductData.Variable_Bitmap", "variable", None
    )
    pictures = "BJE_RCP_ProductDatabase.VectorPictures."
    factory(
        symbols,
        ItemID=Expression("guid", (str(UUID(int=30)),)),
        ImageList=((31, pictures + "StandBy.bmp"), (13, pictures + "Komfort.bmp")),
    )
    database.definitions[symbols.type_name] = symbols
    parameter = database.definitions[prefix + "Unused+Value"]
    factory(parameter, Type=20, Variable="Var_Symbol", Init=31)
    original = create_project(database, 7).as_container()
    editor = Editor(Project(original), database)
    field = editor.field(editor.channel("Device+Channel"), "Value")
    assert (field.value, field.writable) == ("31", True)
    assert field.choices == (("31", "StandBy"), ("13", "Komfort"))
    edit = {
        "action": "parameter",
        "channel": "Device+Channel",
        "parameter": "Value",
        "value": "13",
    }
    editor = Editor(Project(edit_project(original, database, [edit])), database)
    assert editor.field(editor.channel("Device+Channel"), "Value").value == "13"
    with pytest.raises(ValueError, match="allowed choice"):
        edit_project(original, database, [{**edit, "value": "14"}])
    factory(parameter, SubType=2)
    editor = Editor(Project(original), database)
    field = editor.field(editor.channel("Device+Channel"), "Value")
    assert not field.writable and not field.choices


def test_optional_first_generation_symbol_lists() -> None:
    from pathlib import Path

    from xknxeditor.vendor.rcp.pdb import read_database
    from xknxeditor.vendor.rcp.pdb.evaluation import Values
    from xknxeditor.vendor.rcp.pdb.layout import Layout

    root = next(p for p in Path(__file__).parents if (p / "apps").is_dir())
    assemblies = tuple(root.glob(".*/rcp/bin/PDB_6136_100C.dll"))
    if not assemblies:
        pytest.skip("Local product database is absent")
    database = read_database(assemblies[0])
    layout = Layout(database)
    lists = {
        d.type_name.rsplit(".", 1)[-1]: layout.fields(d, Values()).get("ImageList")
        for d in database.of_kind("variable")
        if d.base_type.endswith(".Variable_Bitmap")
    }
    assert len(lists) == 11
    assert all(isinstance(images, tuple) and images for images in lists.values())
    assert lists["Var_SymbolRTR"][0] == (
        31,
        "BJE_RCP_ProductDatabase.VectorPictures.StandBy.bmp",
    )
    assert len(lists["Var_SymbolRTR"]) == 5


def editing_database():
    from copy import deepcopy
    from uuid import UUID

    from xknxeditor.vendor.rcp.pdb.model import Definition

    database = product_database()
    prefix = "BJE.RCP.ProductDatabase."

    channel = database.definitions[prefix + "Device+Channel"]
    factory(channel, Applications=("Unused", "Switch"))
    switch = deepcopy(database.definitions[prefix + "Unused"])
    switch.type_name = prefix + "Switch"
    factory(
        switch, ItemID=Expression("guid", (str(UUID(int=20)),)), Name="Switch", Type=1
    )
    mode = deepcopy(database.definitions[prefix + "Unused+Value"])
    mode.type_name = prefix + "Switch+Mode"
    mode.parent = switch.type_name
    factory(
        mode,
        ItemID=Expression("guid", (str(UUID(int=21)),)),
        Init=0,
        Mask=1,
        Text="Mode",
    )
    parameter = deepcopy(mode)
    parameter.type_name = prefix + "Switch+Level"
    factory(
        parameter,
        ItemID=Expression("guid", (str(UUID(int=22)),)),
        Init=5,
        Mask=255,
        Text="Level",
    )
    output = Definition(
        prefix + "Switch+Output",
        "BJE.pp.ProductData.ProdObject",
        "object",
        switch.type_name,
    )
    factory(
        output,
        ItemID=Expression("guid", (str(UUID(int=23)),)),
        Name="Output",
        Type=1,
        Position=0,
        Communication=1,
    )
    condition = Expression(
        "beq",
        (Expression("parameter", (Expression("parameter-list", ("List",)), "Mode")), 1),
    )
    for definition in (parameter, output):
        definition.attributes["Conditional"] = True
        definition.methods["CanCreate"] = Method(
            "CanCreate", 2, (), (Case((), condition),), ()
        )
    switch.children = (mode.type_name, parameter.type_name, output.type_name)
    database.definitions.update(
        (d.type_name, d) for d in (switch, mode, parameter, output)
    )
    return database


def test_type_change_conditional_objects_links_and_cache_integrity() -> None:
    database = editing_database()
    project = create_project(database, 7)
    editor = Editor(project, database)
    editor.apply(
        [
            {
                "action": "application",
                "channel": "Device+Channel",
                "application": "Switch",
            }
        ]
    )
    channel = editor.channel("Device+Channel")
    application, _, _ = editor.context(channel)
    assert editor.collection(application, "communicationObjects") == ()
    editor.apply(
        [
            {
                "action": "parameter",
                "channel": "Device+Channel",
                "parameter": "Mode",
                "value": "1",
            }
        ]
    )
    application, _, _ = editor.context(channel)
    obj = editor.collection(application, "communicationObjects")[0]
    original_identity = editor.member(obj, "itemID")
    assert editor.field(channel, "Level").value == "5"
    editor.apply(
        [
            {
                "action": "links",
                "channel": "Device+Channel",
                "object": "Switch+Output",
                "links": [
                    {
                        "address": 2305,
                        "sending": True,
                        "name": "Light",
                        "external_id": "host-identity",
                    },
                    {"address": 1, "internal": True, "name": "Local"},
                ],
            }
        ]
    )
    links = editor.collection(obj, "associations")
    assert len(links) == 2
    for link in links:
        action = editor.member(link, "action")
        assert link in editor.collection(action, "associations")
        assert editor.member(link, "communicationObject") is obj
    assert (
        editor.text(editor.member(links[0], "action"), "externalGroupAddressID")
        == "host-identity"
    )
    editor.apply(
        [
            {
                "action": "flags",
                "channel": "Device+Channel",
                "object": "Switch+Output",
                "flags": {"read": True, "transmit": False},
            }
        ]
    )
    assert editor.member(obj, "readInitialized") is True
    assert editor.member(obj, "read") is True
    assert editor.member(obj, "isSend") is False
    reparsed = Editor(Project(project.stream()), database)
    assert (
        reparsed.member(
            reparsed.collection(
                reparsed.context(reparsed.channel("Device+Channel"))[0],
                "communicationObjects",
            )[0],
            "itemID",
        )
        == original_identity
    )
    editor.apply(
        [
            {
                "action": "links",
                "channel": "Device+Channel",
                "object": "Switch+Output",
                "links": [{"address": 2305}],
            }
        ]
    )
    assert editor.collection(obj, "associations")[0] is links[0]
    assert editor.member(links[0], "send") is False
    assert editor.collection(editor.member(links[1], "action"), "associations") == ()
    editor.apply(
        [
            {
                "action": "parameter",
                "channel": "Device+Channel",
                "parameter": "Mode",
                "value": "0",
            }
        ]
    )
    assert editor.collection(application, "communicationObjects") == ()
    assert editor.collection(editor.member(links[0], "action"), "associations") == ()
    with pytest.raises(ValueError, match="unavailable"):
        editor.field(channel, "Level")
    factory = editor.member(
        project.root, "project", "persObject", "database", "factory"
    )
    assert editor.graph.items(editor.member(factory, "prjObjects", "Values")) == []


def test_link_validation_and_native_profile_cache_keys() -> None:
    database = editing_database()
    project = create_project(database, 7)
    editor = Editor(project, database)
    cache = editor.member(
        project.root, "project", "persObject", "productFactory", "elements"
    )
    keys = editor.graph.items(editor.member(cache, "Keys"))
    assert keys and all(editor.graph.record(k).type_name == "System.Guid" for k in keys)
    editor.apply(
        [
            {
                "action": "application",
                "channel": "Device+Channel",
                "application": "Switch",
            },
            {
                "action": "parameter",
                "channel": "Device+Channel",
                "parameter": "Mode",
                "value": "1",
            },
        ]
    )
    for links, error in [
        (
            [{"address": 1, "sending": True}, {"address": 2, "sending": True}],
            "one address",
        ),
        ([{"address": 1}, {"address": 1}], "Duplicate"),
        ([{"address": 32768, "internal": True}], "range"),
        ([{"address": 0xF800}], "range"),
    ]:
        with pytest.raises(ValueError, match=error):
            edit_project(
                project.stream(),
                database,
                [
                    {
                        "action": "links",
                        "channel": "Device+Channel",
                        "object": "Switch+Output",
                        "links": links,
                    }
                ],
            )


def test_optional_original_application_change_and_field_round_trip() -> None:
    from pathlib import Path

    from xknxeditor.vendor.rcp.pdb import read_database
    from xknxeditor.vendor.rcp.reader import read_panel

    root = next(p for p in Path(__file__).parents if (p / "apps").is_dir())
    sources = local_raw_projects("PDB_6936_100C_102")
    assemblies = tuple(root.glob(".*/rcp/bin/PDB_6936_100C_102.dll"))
    if not sources or not assemblies:
        pytest.skip("Local product and project inputs are absent")
    database = read_database(assemblies[0])
    original = sources[0].read_bytes()
    editor = Editor(Project(original), database)
    candidate = next(
        c
        for d in editor.devices()
        for c in editor.tree(d, "prjChannels")
        if "App_HPInactive" in dict(editor.applications(c))
        and editor.context(c)[1].type_name.endswith("App_HPControl")
    )
    key = editor.text(candidate, "typeName")
    before = {
        editor.text(c, "typeName")
        for d in editor.devices()
        for c in editor.tree(d, "prjChannels")
    }
    changed = edit_project(
        original,
        database,
        [{"action": "application", "channel": key, "application": "App_HPInactive"}],
    )
    parsed = Editor(Project(changed), database)
    assert parsed.context(parsed.channel(key))[1].type_name.endswith("App_HPInactive")
    after = {
        parsed.text(c, "typeName")
        for d in parsed.devices()
        for c in parsed.tree(d, "prjChannels")
    }
    assert after == {name for name in before if not name.startswith(key + "+")}
    assert read_panel(changed)
    assert Project(changed).stream(force=True)
    assert editor.context(candidate)[1].type_name.endswith("App_HPControl")
