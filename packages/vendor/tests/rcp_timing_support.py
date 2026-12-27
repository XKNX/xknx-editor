from uuid import UUID

from packages.vendor.tests.rcp_defaults_support import product_database
from xknxeditor.vendor.rcp.pdb.model import Case, Definition, Expression, Method


def timing_database():
    database = product_database()
    prefix = "BJE.RCP.ProductDatabase."

    def add(name, base, kind="parameter", **fields):
        full = prefix + name
        fields = {
            "ItemID": Expression(
                "guid", (str(UUID(int=100 + len(database.definitions))),)
            ),
            **fields,
        }
        definition = Definition(
            full, "BJE.pp.ProductData." + base, kind, full.rsplit("+", 1)[0]
        )
        definition.fields = fields
        definition.methods["Create"] = Method(
            "Create",
            1,
            (Case((), Expression("instance", (full, tuple(fields.items())))),),
            (),
        )
        database.definitions[full] = definition

    add(
        "Unused+Delay",
        "Timer",
        Type=14,
        Init=258,
        Mask=65535,
        Size=2,
        Text="Delay",
        Visible=1,
        Range="Delay+Range",
        Factor="Delay+Factor",
        Variable="Duration",
    )
    add(
        "Unused+Delay+Range",
        "Parameter",
        Type=8,
        Init=1,
        Mask=255,
        Size=1,
        Variable="Ranges",
    )
    add(
        "Unused+Delay+Factor",
        "Parameter",
        Type=10,
        Init=2,
        Mask=255,
        Size=1,
        Variable="Factor",
    )
    add(
        "Unused+Clock",
        "Parameter",
        Type=17,
        Init=0,
        Mask=65535,
        Size=2,
        Text="Clock",
        Visible=1,
    )
    add(
        "Unused+Duration",
        "Variable_Timer",
        "variable",
        Min=0,
        Max=25_000_000,
        Step=1000,
        Format="%8.3tus",
    )
    add(
        "Unused+Ranges",
        "Variable_Enum",
        "variable",
        Options=((0, "Off"), (100_000, "Short"), (1_000_000, "Long")),
    )
    add("Unused+Factor", "Variable_UnSigned", "variable", Min=1, Max=25)
    add(
        "Unused+Text",
        "Parameter",
        Type=11,
        Init=0,
        Mask=0,
        Size=13,
        Text="Text",
        Visible=1,
        Variable="TextBounds",
    )
    add("Unused+TextBounds", "Variable_String", "variable", Init="", Length=13)
    for definition in database.definitions.values():
        definition.children = tuple(
            d.type_name
            for d in database.definitions.values()
            if d.parent == definition.type_name
        )
    return database
