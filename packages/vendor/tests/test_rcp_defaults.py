"""Fresh projects, instance references and all locally supplied current profiles."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from xknxeditor.vendor.powertool.nrbf import Record
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.graph import Graph
from xknxeditor.vendor.rcp.pdb import read_database
from xknxeditor.vendor.rcp.pdb.layout import Layout
from xknxeditor.vendor.rcp.pdb.model import (
    Case,
    Database,
    Definition,
    DefinitionKind,
    Expression,
    Method,
    PdbError,
    Value,
)
from xknxeditor.vendor.rcp.profiles import PROFILES, project_profile
from xknxeditor.vendor.rcp.project import Project
from xknxeditor.vendor.rcp.reader import read_project


def factory(definition: Definition, **updates: Value) -> None:
    """Update a definition's fields and the factory that reports them."""
    definition.fields.update(updates)
    definition.methods["Create"] = Method(
        "Create",
        1,
        (),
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
            (),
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


@pytest.fixture
def database() -> Database:
    return product_database()


def test_create_project_links_instances_and_keeps_original_type_ids(
    database: Database,
) -> None:
    project = create_project(database, 7, now=datetime(2026, 1, 2, tzinfo=UTC))
    graph = Graph(project.document)
    devices = [
        v
        for v in project.document.objects.values()
        if isinstance(v, Record) and v.type_name == "BJE.pp.Persistence.Device"
    ]
    assert len(devices) == 1
    device = devices[0]
    assert device.members["physAddr"] == 0
    assert device.members["applicationProgrammed"] is False
    assert device.members["projectedImage"] is None
    channel = graph.record(graph.items(device.members["prjChannels"])[0])
    assert graph.record(channel.members["device"]) is device
    application = graph.record(channel.members["prjApplication"])
    parameter = graph.record(graph.items(application.members["prjParameters"])[0])
    assert graph.record(parameter.members["prjChannel"]) is channel
    assert parameter.members["paramValue"] == 7
    assert parameter.members["itemID"] != device.members["productGuid"]
    panel = read_project(project.document)
    assert panel.functions[0].channels[0].settings[0].raw == 7
    stored = project.as_container()
    assert Project(stored).stream() == project.stream()
    assert Project(project.stream()).save() == project.stream()
    assert project_profile(project).code == 7
    other = create_project(database, 7, now=datetime(2026, 1, 2, tzinfo=UTC))
    assert other.stream() != project.stream()


def test_wrong_profile_and_unqualified_contract_are_refused(database: Database) -> None:
    with pytest.raises(PdbError, match="does not match"):
        create_project(database, 15)
    database.assembly_references["ProductData"] = "4.6.0.0"
    with pytest.raises(PdbError, match="contract"):
        create_project(database, 7)


@pytest.mark.parametrize("code", [p.code for p in PROFILES])
def test_optional_fresh_project_round_trip_for_each_profile(code: int) -> None:
    root = next(p for p in Path(__file__).parents if (p / "apps").exists())
    profile = next(p for p in PROFILES if p.code == code)
    paths = tuple(root.glob(f".*/rcp/bin/{profile.assembly}.dll"))
    if not paths:
        pytest.skip("Local product inputs are absent")
    database = read_database(paths[0])
    project = create_project(database, code)
    expected = Layout(database).defaults()
    panel = read_project(project.document)
    assert len(panel.functions) == len(expected)
    assert sum(len(f.channels) for f in panel.functions) == sum(
        len(d.channels) for d in expected
    )
    assert project_profile(project) == profile
    assert project.save() == Project(project.stream()).save()
    assert Project(project.as_container()).stream() == project.stream()
    assert read_project(Project(project.stream(force=True)).document) == panel
