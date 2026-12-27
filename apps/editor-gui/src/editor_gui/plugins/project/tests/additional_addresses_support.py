from __future__ import annotations

from pathlib import Path

from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = parent / "packages/prod/tests/fixtures/calculations_application.xml"
        if cand.exists():
            return cand
    raise FileNotFoundError("calculations_application.xml not found")


def _app(additional_addresses: int) -> Application:
    application = parse_application_xml(_fixture().read_bytes(), "M-00FA")[0]
    application.program.additional_addresses_count = additional_addresses
    # Header facts are taken when the application is built, so build it after the edit.
    return Application(
        application.program, application.version, application.manufacturer_id
    )
