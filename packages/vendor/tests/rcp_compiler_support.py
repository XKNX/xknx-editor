import zipfile
from pathlib import Path

import pytest

from packages.vendor.tests.rcp_fixtures import local_raw_projects
from xknxeditor.vendor.rcp.pdb.model import (
    Case,
    Database,
    Effect,
    Expression,
    Method,
    Value,
)
from xknxeditor.vendor.rcp.project import Project


def compiler_database() -> Database:
    from packages.vendor.tests.rcp_defaults_support import product_database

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


CTX = Expression("argument", (1,))
DATA = Expression("argument", (2,))


def call(offset: int, name: str, *args: Value) -> Effect:
    return Effect(
        offset, "call", "BJE.pp.ProductData.CreateImageContext::" + name, (CTX, *args)
    )


def recipe(*effects: Effect, cases: tuple[Case, ...] | None = None) -> Method:
    return Method("CompileImage", 0, cases or (Case((), None, effects),), ())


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
