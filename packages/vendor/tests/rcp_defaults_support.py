from uuid import UUID

from xknxeditor.vendor.rcp.pdb.model import (
    Case,
    Database,
    Definition,
    DefinitionKind,
    Expression,
    Method,
    Value,
)


def factory(definition: Definition, **updates: Value) -> None:
    """Update a definition's fields and the factory that reports them."""
    definition.fields.update(updates)
    definition.methods["Create"] = Method(
        "Create",
        1,
        (
            Case(
                (),
                Expression(
                    "instance", (definition.type_name, tuple(definition.fields.items()))
                ),
            ),
        ),
        (),
    )


def product_database() -> Database:
    items: list[Definition] = []

    def add(name: str, kind: DefinitionKind, base: str, **fields: Value) -> Definition:
        identity = len(items) + 1
        full_name = "BJE.RCP.ProductDatabase." + name
        fields["ItemID"] = Expression("guid", (str(UUID(int=identity)),))
        definition = Definition(
            full_name,
            "BJE.pp.ProductData." + base,
            kind,
            full_name.rsplit("+", 1)[0] if "+" in name else None,
        )
        definition.fields = fields
        definition.methods["Create"] = Method(
            "Create",
            identity,
            (Case((), Expression("instance", (full_name, tuple(fields.items())))),),
            (),
        )
        items.append(definition)
        return definition

    add("Device", "product", "Product", Name="Panel", DisplayOrder=1)
    add(
        "Device+Channel",
        "channel",
        "Channel",
        Name="Channel",
        Num=0,
        AppType=0,
        Visible=1,
        Applications=("Unused",),
    )
    add("Unused", "application", "Application", Name="Unused", Type=0, Auto=0)
    add(
        "Unused+Value",
        "parameter",
        "Parameter",
        Init=7,
        Mask=255,
        Size=1,
        Type=10,
        Text="Value",
        Visible=1,
    )
    for item in items:
        item.children = tuple(d.type_name for d in items if d.parent == item.type_name)
    return Database(
        "PDB_6136_30M_101",
        "1.0.2.0",
        "synthetic",
        {d.type_name: d for d in items},
        {},
        (),
        (),
        assembly_references={"ProductData": "4.5.470.0"},
    )
