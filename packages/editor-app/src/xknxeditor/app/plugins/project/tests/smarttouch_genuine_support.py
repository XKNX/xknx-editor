import os
from pathlib import Path
from typing import Any

from xknxeditor.vendor.smarttouch.blob import ProjectData

_REPO = next(p for p in Path(__file__).parents if (p / "packages/vendor").is_dir())
SOURCE = Path(
    os.environ.get(
        "XKNX_SMARTTOUCH_PROJECT", _REPO / ".references/bjtouch/~touch.knxproj"
    )
)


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
