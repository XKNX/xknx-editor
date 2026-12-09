"""Write the shape of xknxproject's ``KNXProject`` (every TypedDict it holds, with its keys and
their types) as ``<version>.json`` in ``xknxeditor/proj/core/xknxproject_shapes`` (the shapes
ship with the package, this script does not), for the installed xknxproject:

    uv run --no-project --with xknxproject==3.12.0 python -I generate.py

Run it for each version of ``SUPPORTED_VERSIONS`` (``xknxproject_formats``) whose shape is not
here yet; ``test_xknxproject_formats`` checks the data of each format against its shape.
"""

from __future__ import annotations

import json
import sys
import types
import typing
from pathlib import Path
from typing import Any

from xknxproject.__version__ import __version__
from xknxproject.models import knxproject


def describe(annotation: Any, shapes: dict[str, Any]) -> dict[str, Any]:
    """A type as JSON; a TypedDict by name, its shape added to ``shapes``."""
    if annotation is type(None):
        return {"kind": "none"}
    if annotation in (str, int, bool, float):
        return {"kind": annotation.__name__}
    if typing.is_typeddict(annotation):
        name = annotation.__name__
        if name not in shapes:
            # Before the keys: a TypedDict may hold itself.
            shapes[name] = {}
            hints = typing.get_type_hints(annotation)
            shapes[name] = {
                "required": sorted(annotation.__required_keys__),
                "optional": sorted(annotation.__optional_keys__),
                "keys": {key: describe(hint, shapes) for key, hint in hints.items()},
            }
        return {"kind": "typeddict", "name": name}
    origin = typing.get_origin(annotation)
    arguments = typing.get_args(annotation)
    if origin in (typing.Union, types.UnionType):
        return {"kind": "union", "of": [describe(a, shapes) for a in arguments]}
    if origin is list:
        return {"kind": "list", "of": describe(arguments[0], shapes)}
    if origin is dict:
        return {
            "kind": "dict",
            "key": describe(arguments[0], shapes),
            "value": describe(arguments[1], shapes),
        }
    if origin is typing.Literal:
        return {"kind": "literal", "values": list(arguments)}
    raise TypeError(f"no shape for {annotation!r}")


def main() -> None:
    shapes: dict[str, Any] = {}
    root = describe(knxproject.KNXProject, shapes)
    target = (
        Path(__file__).parents[2]
        / "src/xknxeditor/proj/core/xknxproject_shapes"
        / f"{__version__}.json"
    )
    shape = {"xknxproject": __version__, "root": root["name"], "types": shapes}
    target.write_text(json.dumps(shape, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(f"{target}\n")


if __name__ == "__main__":
    main()
