from __future__ import annotations

from functools import cache

from packages.vendor.tests.smarttouch_fixtures import fixture_path
from xknxeditor.prod import Application, parse_application_xml


@cache
def _application(name: str) -> Application | None:
    path = fixture_path(f"apps/{name}.xml")
    if not path.is_file():
        return None
    return parse_application_xml(path.read_bytes(), name[:6])[0]
