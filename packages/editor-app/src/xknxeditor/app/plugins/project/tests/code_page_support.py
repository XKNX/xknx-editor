from __future__ import annotations

from pathlib import Path

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.application import parse_application_xml


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "packages" / "prod" / "tests" / "fixtures"
        if candidate.exists():
            return candidate / "calculations_application.xml"
    raise FileNotFoundError("calculations_application.xml")


def add_text_device(project: ProjectService) -> int:
    # An application that encodes its text parameters with the project's codepage.
    xml = _fixture().read_text(encoding="utf-8")
    xml = xml.replace(
        "</Static>",
        '<Options TextParameterEncodingSelector="UseProjectCodePage" /></Static>',
        1,
    )
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    node_id = project.add_device("P-1", "HP-1", "Calc", app, address=5)
    assert node_id is not None
    return node_id
