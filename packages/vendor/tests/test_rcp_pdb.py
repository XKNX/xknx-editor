"""Optional checks against locally supplied product database assemblies."""

from pathlib import Path

import pytest

from xknxeditor.vendor.rcp.pdb import PdbError, extract_database, read_database


@pytest.mark.parametrize(
    (
        "profile",
        "applications",
        "parameters",
        "objects",
        "channels",
        "products",
        "methods",
    ),
    [
        ("100C", 127, 6325, 489, 2164, 10, 29607),
        ("100M", 127, 6321, 489, 2164, 10, 29598),
        ("30M", 123, 5884, 442, 887, 9, 23190),
    ],
)
def test_optional_product_databases(
    profile: str,
    applications: int,
    parameters: int,
    objects: int,
    channels: int,
    products: int,
    methods: int,
) -> None:
    root = Path(__file__).resolve().parents[3]
    files = tuple(root.glob(f".*/rcp/bin/PDB_6136_{profile}_101.dll"))
    if not files:
        pytest.skip("Local RCP product database files are not installed")
    assert len(files) == 1
    database = read_database(files[0])
    assert len(database.applications) == applications
    assert len(database.of_kind("parameter")) == parameters
    assert len(database.of_kind("object")) == objects
    assert len(database.of_kind("channel")) == channels
    assert len(database.products) == products
    assert len(database.methods) == methods
    for definition in database.definitions.values():
        if definition.kind in {
            "product",
            "application",
            "parameter",
            "object",
            "channel",
        }:
            assert definition.methods["Create"].understood
            assert "ItemID" in definition.fields
        for method in definition.methods.values():
            if method.name in {
                "CanCreate",
                "get_Applications",
                "get_Type",
                "get_Visible",
            }:
                assert method.understood, method.diagnostics
        assert all(recipe.method.understood for recipe in definition.recipes)
    example = database.definitions["BJE.RCP.ProductDatabase.App_CtrlSwitch"]
    assert len(database.descendants(example.type_name, "parameter")) == 39
    assert len(database.descendants(example.type_name, "object")) == 2
    (recipe,) = example.recipes
    assert recipe.parameter_byte_counts == (214,)
    assert recipe.function_codes == (1,)
    assert recipe.object_index_offsets == (2,)
    assert len(database.texts[""]) == 1843
    adjacent = files[0].with_name(files[0].stem + ".resources.dll")
    if adjacent.exists():
        assert len(database.texts["de"]) == 1843
        assert len(database.texts["de"].keys() & database.texts[""].keys()) == 1842
    assert database.diagnostics
    assert all(
        d.type_name and d.method and d.offset >= 0 and d.construct
        for d in database.diagnostics
    )


@pytest.mark.parametrize("data", [b"", b"not a PE image", b"MZ" + b"\xff" * 128])
def test_invalid_images_raise_domain_errors(data: bytes) -> None:
    with pytest.raises(PdbError):
        extract_database(data)


def test_missing_database_raises_domain_error(tmp_path: Path) -> None:
    with pytest.raises(PdbError, match="Cannot read product database"):
        read_database(tmp_path / "missing.dll")
