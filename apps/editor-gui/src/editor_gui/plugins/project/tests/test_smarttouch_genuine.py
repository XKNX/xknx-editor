"""SmartTouch panels of a project made with the Busch-Jaeger configuration tool (an optional
local file, ``XKNX_SMARTTOUCH_PROJECT``): the panel read from the parameters matches the tool's
navigation data, which the editor rebuilds alike."""

import os
import re
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.vendor.smarttouch import ROOT
from xknxeditor.vendor.smarttouch.blob import BLOB_NAME, ProjectData, read_project_data

from .test_smarttouch import blob, current, expected_blob, touch

_REPO = next(p for p in Path(__file__).parents if (p / "packages/vendor").is_dir())
SOURCE = Path(
    os.environ.get(
        "XKNX_SMARTTOUCH_PROJECT", _REPO / ".references/bjtouch/~touch.knxproj"
    )
)

pytestmark = pytest.mark.skipif(
    not SOURCE.is_file(), reason="Optional SmartTouch project is not installed"
)


def _diff(path: str, ours: Any, theirs: Any, out: list[tuple[str, Any, Any]]) -> None:
    if is_dataclass(ours) and type(ours) is type(theirs):
        for f in fields(ours):
            _diff(
                f"{path}.{f.name}", getattr(ours, f.name), getattr(theirs, f.name), out
            )
    elif isinstance(ours, tuple) and isinstance(theirs, tuple):
        if len(ours) != len(theirs):
            out.append((f"{path}.len", len(ours), len(theirs)))
        for i, (a, b) in enumerate(zip(ours, theirs, strict=False)):
            _diff(f"{path}[{i}]", a, b, out)
    elif ours != theirs:
        out.append((path, ours, theirs))


def _name(item: Any) -> str:
    return next(
        (
            str(p.value)
            for p in item.parameters
            if p.name.endswith("-ControlName") and "oPtr" not in p.name
        ),
        "",
    )


def _blob_structure(data: ProjectData) -> dict[str, Any]:
    pages = (*data.start_pages, *data.pages)
    return {
        "homepages": [(p.id, _name(p)) for p in data.start_pages],
        "rooms": {r.id: (r.parent_id, _name(r)) for r in data.rooms},
        "floors": [(f.id, _name(f)) for f in data.floors],
        "pages": {p.id: (p.parent_id, _name(p)) for p in data.pages},
        "controls": {
            (p.id, c.index, c.position, c.display_name, c.function_code)
            for p in pages
            for c in p.controls or ()
        },
    }


def _panel_structure(panel: dict[str, Any]) -> dict[str, Any]:
    rooms = [*panel["rooms"], *(r for f in panel["floors"] for r in f["rooms"])]
    pages = [*panel["homepages"], *(p for r in rooms for p in r["pages"])]
    return {
        "homepages": [(p["id"], p["name"]) for p in panel["homepages"]],
        "rooms": {r["id"]: (r["parent"], r["name"]) for r in rooms},
        "floors": [(f["id"], f["name"]) for f in panel["floors"]],
        "pages": {p["id"]: (p["parent"], p["name"]) for r in rooms for p in r["pages"]},
        "controls": {
            (p["id"], c["slot"], c["position"], c["name"], c["function_code"])
            for p in pages
            for c in p["controls"]
        },
    }


def _at(data: Any, path: str) -> Any:
    """The part of ``data`` at a path of :func:`_diff` (without its ``blob`` root)."""
    for name, index in re.findall(r"\.(\w+)|\[(\d+)\]", path):
        data = getattr(data, name) if name else data[int(index)]
    return data


def _stale(
    differences: list[tuple[str, Any, Any]], ours: ProjectData
) -> tuple[int, int]:
    """How many differences are stale gate values and stale widths in the tool's data;
    anything else fails."""
    gates = widths = 0
    for path, mine, genuine in differences:
        if path.endswith(".value.value") and ".parameters[" in path:
            parameter = _at(
                ours, path.removeprefix("blob").removesuffix(".value.value")
            )
            assert "ModuleExists" in parameter.name, path
            assert (mine, genuine) == (1, 0), path
            gates += 1
        elif path.endswith(".control_size_column"):
            control = _at(
                ours, path.removeprefix("blob").removesuffix(".control_size_column")
            )
            assert control.function_code == 2 and mine == genuine + 1, path
            widths += 1
        else:
            raise AssertionError(f"{path}: ours={mine!r} genuine={genuine!r}")
    return gates, widths


def test_genuine_panels(tmp_path):
    from xknxeditor.vendor.smarttouch.project_data import project_data

    proj = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.import_knxproj(SOURCE, tmp_path / "touch.xknx")
    try:
        panels = [d.node_id for d in proj.devices if proj.is_smarttouch(d)]
        assert len(panels) == 2
        with_controls = 0
        for node_id in panels:
            stored = blob(proj, node_id)
            assert stored is not None
            genuine = read_project_data(stored)
            panel = proj.smarttouch(node_id)
            assert panel["has_main_homepage"] and panel["orphans"] == []
            assert _panel_structure(panel) == _blob_structure(genuine)

            device = current(proj, node_id)
            ours = project_data(
                touch(proj, node_id),
                device.dynamic_ui.get_parameter_ref,
                device.app.id,
                genuine,
            )
            differences: list[tuple[str, Any, Any]] = []
            _diff("blob", ours, genuine, differences)
            if any(p["controls"] for p in panel["homepages"]):
                with_controls += 1
                gates, widths = _stale(differences, ours)
                assert gates > 0 and widths == 1
            else:
                assert differences == []

            # A change rebuilds the navigation data; undoing it brings the tool's back.
            proj.smarttouch_rename(node_id, ROOT, "Start")
            assert blob(proj, node_id) == expected_blob(proj, node_id, genuine)
            assert read_project_data(blob(proj, node_id)).start_pages[0].parameters
            assert proj.undo()
            assert proj.device_binary_data(current(proj, node_id), BLOB_NAME) == stored
        assert with_controls == 1
    finally:
        proj.close()
