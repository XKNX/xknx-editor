from packages.vendor.tests.rcp_defaults_support import factory, product_database
from xknxeditor.vendor.rcp.pdb.model import Case, Expression, Method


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
            "CanCreate", 2, (Case((), condition),), ()
        )
    switch.children = (mode.type_name, parameter.type_name, output.type_name)
    database.definitions.update(
        (d.type_name, d) for d in (switch, mode, parameter, output)
    )
    return database


def typed_database(other_type: int = 12):
    """:func:`editing_database` with the Switch's object 1 bit while Level is 5, else
    ``other_type``."""
    database = editing_database()
    level = Expression(
        "beq",
        (
            Expression("parameter", (Expression("parameter-list", ("List",)), "Level")),
            5,
        ),
    )
    database.definitions["BJE.RCP.ProductDatabase.Switch+Output"].methods[
        "get_Type"
    ] = Method(
        "get_Type",
        30,
        (Case((level,), 1), Case((Expression("not", (level,)),), other_type)),
        (),
    )
    return database
