"""The project data in the format of each xknxproject Home Assistant may have installed: exactly
the keys and types of that version's ``KNXProject`` (the shapes generated from its TypedDicts,
see ``tests/xknxproject_shapes/generate.py``)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.home_assistant.project_model import (
    _Builder,  # pyright: ignore[reportPrivateUsage]
    build_project_model,
)
from editor_gui.plugins.home_assistant.tests.test_project_model import (
    TOOL,
    _import,  # pyright: ignore[reportPrivateUsage]
    _source,  # pyright: ignore[reportPrivateUsage]
    _with_trades_and_tree,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.plugins.home_assistant.xknxproject_formats import (
    INSTALLED_VERSION,
    SUPPORTED_VERSIONS,
    adapt,
    major_minor,
    stamped_version,
    target_format,
)

_SHAPES = Path(__file__).parent.parent / "xknxproject_shapes"
# The release of each format whose shape is checked.
_RELEASES = {"3.9": "3.9.0", "3.10": "3.10.0", "3.11": "3.11.1", "3.12": "3.12.0"}


def _shape(release: str) -> dict[str, Any]:
    return json.loads((_SHAPES / f"{release}.json").read_text(encoding="utf-8"))


def _violations(
    value: Any, kind: dict[str, Any], types: dict[str, Any], path: str = ""
) -> list[str]:
    """Where ``value`` is not of the shape ``kind``: a missing or extra key, a wrong type."""
    match kind["kind"]:
        case "none":
            return [] if value is None else [f"{path}: {value!r} is not None"]
        case "str" | "int" | "float" | "bool":
            expected = {"str": str, "int": int, "float": float, "bool": bool}[
                kind["kind"]
            ]
            fits = isinstance(value, expected) and (
                expected is bool or not isinstance(value, bool)
            )
            return [] if fits else [f"{path}: {value!r} is not {kind['kind']}"]
        case "literal":
            fits = value in kind["values"]
            return [] if fits else [f"{path}: {value!r} not in {kind['values']}"]
        case "union":
            found = [_violations(value, k, types, path) for k in kind["of"]]
            return [] if any(not f for f in found) else [e for f in found for e in f]
        case "list":
            if not isinstance(value, list):
                return [f"{path}: {value!r} is not a list"]
            return [
                e
                for index, item in enumerate(value)  # pyright: ignore[reportUnknownArgumentType]
                for e in _violations(item, kind["of"], types, f"{path}[{index}]")
            ]
        case "dict":
            if not isinstance(value, dict):
                return [f"{path}: {value!r} is not a dict"]
            return [
                e
                for key, item in value.items()  # pyright: ignore[reportUnknownVariableType]
                for e in (
                    _violations(key, kind["key"], types, f"{path}<key {key!r}>")
                    + _violations(item, kind["value"], types, f"{path}/{key}")
                )
            ]
        case "typeddict":
            shape = types[kind["name"]]
            if not isinstance(value, dict):
                return [f"{path}: {value!r} is not a {kind['name']}"]
            keys = set(value)  # pyright: ignore[reportUnknownArgumentType]
            errors = [
                f"{path}/{k}: missing" for k in shape["required"] if k not in keys
            ]
            errors += [f"{path}/{k}: extra" for k in sorted(keys - set(shape["keys"]))]
            for key, item_kind in shape["keys"].items():
                if key in value:
                    errors += _violations(value[key], item_kind, types, f"{path}/{key}")
            return errors
        case other:
            raise AssertionError(f"unknown kind {other}")


def _check(model: Any, release: str) -> list[str]:
    shape = _shape(release)
    return _violations(
        model, {"kind": "typeddict", "name": shape["root"]}, shape["types"]
    )


@pytest.fixture(scope="module")
def model(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The model of a real project with trades and a group object tree, in the format of the
    installed xknxproject; one of its objects also in a module instance and with a text
    parameter, which the project has none of."""
    folder = tmp_path_factory.mktemp("formats")
    project = _import(folder, _with_trades_and_tree(folder))
    data = json.loads(json.dumps(build_project_model(project, tool_version=TOOL)))
    first = next(iter(data["communication_objects"].values()))
    first["module_def"] = {"definition": "MD-1", "root_number": 1}
    first["text_parameter"] = {"identifier": "MD-1_M-1_MI-1_P-2_R-2", "value": "Hall"}
    return data


def test_the_editors_own_version_is_the_newest_supported_one() -> None:
    assert major_minor(INSTALLED_VERSION) == SUPPORTED_VERSIONS[-1]
    # A shape for each supported format.
    assert set(_RELEASES) == set(SUPPORTED_VERSIONS)
    for release in _RELEASES.values():
        assert _shape(release)["xknxproject"] == release


@pytest.mark.parametrize(("target", "release"), sorted(_RELEASES.items()))
def test_the_model_has_exactly_the_shape_of_each_format(
    model: dict[str, Any], target: str, release: str
) -> None:
    original = copy.deepcopy(model)
    adapted = adapt(model, target, release)
    assert _check(adapted, release) == []
    assert adapted["info"]["xknxproject_version"] == release
    # The model it was made from is as it was.
    assert model == original


@pytest.mark.parametrize(("target", "release"), sorted(_RELEASES.items()))
def test_a_group_address_of_a_function_without_a_name_of_its_own_gets_an_empty_one(
    target: str, release: str
) -> None:
    """A function's reference to a group address without a name of its own: xknxproject reads
    none, but its types and Home Assistant want a text."""
    ref = {"address": "29/0/4", "name": None, "project_uid": 7, "role": "SwitchOnOff"}
    model: dict[str, Any] = {"functions": {"F-3": {"group_addresses": {"29/0/4": ref}}}}

    adapted = adapt(model, target, release)

    assert adapted["functions"]["F-3"]["group_addresses"]["29/0/4"] == {
        **ref,
        "name": "",
    }
    assert ref["name"] is None


def _model_without_product_data() -> dict[str, Any]:
    """The model of a device whose application program is not in the catalog: its group objects
    have no name, text, function text or size, and the second one is linked."""
    builder = _Builder(_source(), {}, {1: 1, 2: 2, 3: 3})
    return json.loads(json.dumps(builder.build(tool_version=TOOL, language_code=None)))


@pytest.mark.parametrize(("target", "release"), sorted(_RELEASES.items()))
def test_a_group_object_without_product_data_is_left_out(
    target: str, release: str
) -> None:
    """No known number, flags or size: Home Assistant would show values that look real. The
    object is out of the data with its ids, the group addresses stay."""
    model = _model_without_product_data()
    objects = model["communication_objects"]
    linked = objects["1.1.7/O-1_R-1"]
    assert linked["group_address_links"]
    assert linked["object_size"] is None
    original = copy.deepcopy(model)

    adapted = adapt(model, target, release)

    assert _check(adapted, release) == []
    assert adapted["communication_objects"] == {}
    assert adapted["devices"]["1.1.7"]["communication_object_ids"] == []
    assert adapted["devices"]["1.1.7"]["channels"] == {}
    assert adapted["group_addresses"].keys() == model["group_addresses"].keys()
    assert all(
        ga["communication_object_ids"] == []
        for ga in adapted["group_addresses"].values()
    )
    assert any(
        ga["communication_object_ids"] for ga in model["group_addresses"].values()
    )
    if target in ("3.11", "3.12"):
        assert adapted["devices"]["1.1.7"]["group_object_tree"] == []
    # The model is as the builder made it.
    assert model == original


def _object(**changes: Any) -> dict[str, Any]:
    obj: dict[str, Any] = {
        "name": "Switch",
        "number": 1,
        "text": "Switch",
        "function_text": "On/Off",
        "object_size": "1 bit",
        "flags": {
            "read": True,
            "write": True,
            "communication": True,
            "transmit": True,
            "update": False,
            "read_on_init": False,
        },
        "dpas": None,
        "channel": None,
        "group_address_links": ["1/0/1"],
    }
    return {**obj, **changes}


def _mixed_model() -> dict[str, Any]:
    """A device with product data (``1.1.1``, one object) and one without (``1.1.2``, three
    objects: no number, no size, one flag unknown), all linked to the same group address."""
    unknown = {
        "1.1.2/O-1": _object(number=None),
        "1.1.2/O-2": _object(object_size=None),
        "1.1.2/O-3": _object(flags={**_object()["flags"], "read": None}),
    }
    node = {
        "type": "Channel",
        "identifier": "CH-1",
        "name": "A",
        "communication_object_ids": ["1.1.2/O-1", "1.1.2/O-2"],
        "nodes": [],
    }
    return {
        "communication_objects": {"1.1.1/O-1": _object(), **unknown},
        "devices": {
            "1.1.1": {
                "communication_object_ids": ["1.1.1/O-1"],
                "channels": {
                    "CH-1": {
                        "identifier": "CH-1",
                        "communication_object_ids": ["1.1.1/O-1"],
                    }
                },
                "group_object_tree": [
                    {**node, "communication_object_ids": ["1.1.1/O-1"]}
                ],
            },
            "1.1.2": {
                "communication_object_ids": list(unknown),
                "channels": {
                    "CH-1": {
                        "identifier": "CH-1",
                        "communication_object_ids": ["1.1.2/O-1"],
                    },
                    "CH-2": {
                        "identifier": "CH-2",
                        "communication_object_ids": ["1.1.2/O-3", "1.1.2/O-3"],
                    },
                },
                "group_object_tree": [node],
            },
        },
        "group_addresses": {
            "1/0/1": {
                "address": "1/0/1",
                "name": "Light",
                "communication_object_ids": ["1.1.1/O-1", *unknown],
            }
        },
    }


@pytest.mark.parametrize(("target", "release"), sorted(_RELEASES.items()))
def test_only_the_objects_without_product_data_are_left_out(
    target: str, release: str
) -> None:
    model = _mixed_model()
    original = copy.deepcopy(model)

    adapted = adapt(model, target, release)

    # The object of the device with product data is as it was, in every list.
    assert adapted["communication_objects"] == {"1.1.1/O-1": _object()}
    devices = adapted["devices"]
    assert devices["1.1.1"]["communication_object_ids"] == ["1.1.1/O-1"]
    assert devices["1.1.1"]["channels"] == model["devices"]["1.1.1"]["channels"]
    assert devices["1.1.2"]["communication_object_ids"] == []
    assert devices["1.1.2"]["channels"] == {}
    # The group address stays, with the one object left.
    assert adapted["group_addresses"]["1/0/1"] == {
        **model["group_addresses"]["1/0/1"],
        "communication_object_ids": ["1.1.1/O-1"],
    }
    if target in ("3.11", "3.12"):
        assert (
            devices["1.1.1"]["group_object_tree"]
            == model["devices"]["1.1.1"]["group_object_tree"]
        )
        assert devices["1.1.2"]["group_object_tree"] == []
    assert model == original


@pytest.mark.parametrize(("target", "release"), sorted(_RELEASES.items()))
def test_a_channel_keeps_the_objects_that_are_known(target: str, release: str) -> None:
    model = _mixed_model()
    channel = model["devices"]["1.1.1"]["channels"]["CH-1"]
    channel["communication_object_ids"] = ["1.1.1/O-1", "1.1.2/O-1"]

    adapted = adapt(model, target, release)

    assert adapted["devices"]["1.1.1"]["channels"]["CH-1"][
        "communication_object_ids"
    ] == ["1.1.1/O-1"]


@pytest.mark.parametrize(("target", "release"), sorted(_RELEASES.items()))
def test_the_real_project_keeps_all_its_objects(
    model: dict[str, Any], target: str, release: str
) -> None:
    adapted = adapt(model, target, release)

    assert (
        adapted["communication_objects"].keys() == model["communication_objects"].keys()
    )
    assert {
        k: g["communication_object_ids"] for k, g in adapted["group_addresses"].items()
    } == {k: g["communication_object_ids"] for k, g in model["group_addresses"].items()}


@pytest.mark.parametrize(("target", "release"), sorted(_RELEASES.items()))
def test_a_none_in_an_object_with_product_data_becomes_an_empty_text(
    target: str, release: str
) -> None:
    """The object is known by its number, size and flags; its other texts may be missing."""
    model = _mixed_model()
    model["communication_objects"]["1.1.1/O-1"].update(
        name=None, text=None, function_text=None
    )

    adapted = adapt(model, target, release)

    obj = adapted["communication_objects"]["1.1.1/O-1"]
    assert (obj["name"], obj["text"], obj["function_text"]) == ("", "", "")
    assert obj["dpas"] is None
    assert obj["channel"] is None


@pytest.mark.parametrize(("target", "release"), sorted(_RELEASES.items()))
def test_a_field_that_may_be_none_stays_none(target: str, release: str) -> None:
    model: dict[str, Any] = {
        "info": {"guid": None, "xknxproject_version": INSTALLED_VERSION},
        "communication_objects": {
            "1.1.1/O-1": {
                "name": None,
                "channel": None,
                "dpas": None,
                "number": 1,
                "object_size": "1 bit",
                "flags": {},
            }
        },
    }

    adapted = adapt(model, target, release)

    obj = adapted["communication_objects"]["1.1.1/O-1"]
    assert obj["name"] == ""
    assert obj["channel"] is None
    assert obj["dpas"] is None
    # The guid is a text before 3.12.
    assert adapted["info"]["guid"] == ("" if target != "3.12" else None)


def test_a_none_in_a_list_is_filled_and_one_under_a_key_the_format_does_not_know_is_not() -> (
    None
):
    model: dict[str, Any] = {
        "group_ranges": {"1": {"name": None, "extra": None}},
        "locations": {"S-1": {"name": None, "devices": [None]}},
        "unknown": {"name": None},
    }

    adapted = adapt(model, "3.12", "3.12.0")

    assert adapted["group_ranges"]["1"]["name"] == ""
    assert adapted["group_ranges"]["1"]["extra"] is None
    assert adapted["unknown"] == {"name": None}
    assert adapted["locations"]["S-1"]["devices"] == [""]


def test_the_shapes_tell_the_formats_apart(model: dict[str, Any]) -> None:
    newest = adapt(model, "3.12", "3.12.0")
    errors = _check(newest, "3.10.0")
    assert "/trades: extra" in errors
    assert any(e.endswith("/module: missing") for e in errors)
    assert any(e.endswith("/module_def: extra") for e in errors)
    assert any(e.endswith("/product_id: extra") for e in errors)
    newest["info"]["guid"] = None
    assert _check(newest, "3.11.1") == ["/info/guid: None is not str"]
    assert _check(newest, "3.12.0") == []


def test_the_real_project_exercises_what_the_formats_differ_in(
    model: dict[str, Any],
) -> None:
    """The project the shapes are checked with has what the formats differ in."""
    objects = list(model["communication_objects"].values())
    assert any(o["module_def"] and o["text_parameter"] for o in objects)
    assert any(d["group_object_tree"] for d in model["devices"].values())
    assert any(t["trades"] for t in model["trades"])


def test_the_formats_differ_as_xknxproject_did() -> None:
    model: dict[str, Any] = {
        "info": {"guid": None, "xknxproject_version": INSTALLED_VERSION},
        "communication_objects": {
            "1.1.1/O-1": {
                "name": "Switch",
                "module_def": {"definition": "MD-1", "root_number": 1},
                "channel": None,
                "text_parameter": None,
            }
        },
        "devices": {"1.1.1": {"name": "Actuator", "product_id": "P", "trade_id": None}},
        "trades": [],
    }

    assert adapt(model, "3.12", "3.12.1")["info"] == {
        "guid": None,
        "xknxproject_version": "3.12.1",
    }
    assert adapt(model, "3.11", "3.11.1")["info"]["guid"] == ""
    for old in ("3.10", "3.9"):
        adapted = adapt(model, old, f"{old}.0")
        assert "trades" not in adapted
        # In its place, under its old name.
        assert list(adapted["communication_objects"]["1.1.1/O-1"]) == [
            "name",
            "module",
            "channel",
        ]
        assert adapted["communication_objects"]["1.1.1/O-1"]["module"] == {
            "definition": "MD-1",
            "root_number": 1,
        }
        assert adapted["devices"] == {"1.1.1": {"name": "Actuator"}}
    with pytest.raises(ValueError, match=r"3\.13 is not supported"):
        adapt(model, "3.13", "3.13.0")


def test_a_model_without_the_parts_is_adapted_too() -> None:
    """A part the model does not have is left out (a model of the tests' builders)."""
    assert adapt({}, "3.9", "3.9.0") == {"info": {"xknxproject_version": "3.9.0"}}


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("3.12.0", "3.12"),
        ("3.12.3", "3.12"),
        ("3.12.0b1", "3.12"),
        ("3.11.1", "3.11"),
        ("3.10.0", "3.10"),
        ("3.9.2", "3.9"),
        # Newer or older than the editor knows.
        ("3.13.0", None),
        ("4.0.0", None),
        ("3.8.1", None),
        ("unknown", None),
        # Not known (an older integration, or Home Assistant cannot tell): the editor's own.
        (None, SUPPORTED_VERSIONS[-1]),
        ("", SUPPORTED_VERSIONS[-1]),
    ],
)
def test_the_format_follows_home_assistants_version(
    version: str | None, expected: str | None
) -> None:
    assert target_format(version) == expected


def test_the_data_is_stamped_with_home_assistants_version() -> None:
    assert stamped_version("3.11.1") == "3.11.1"
    assert stamped_version(None) == INSTALLED_VERSION
    assert stamped_version("") == INSTALLED_VERSION
    assert major_minor("3") is None
    assert major_minor("03.010.0") == "3.10"
