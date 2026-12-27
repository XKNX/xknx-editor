from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameterBlock, UiTab

_APP_ID = "M-0008_A-7072-21-5CC3-O000A"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = (
            parent / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
        )
        if cand.exists():
            return cand
    raise FileNotFoundError("gira_2gang_button_interface.knxprod not found")


def _project(tmp_path: Path) -> tuple[ProjectService, list[int]]:
    cat = CatalogService(tmp_path / "c.xknxcatalog")
    cat.import_knxprod(_fixture())
    product = next(p for p in cat.get_products() if p.application_id == _APP_ID)
    app = cat.get_application(_APP_ID)
    assert app is not None
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    ids = []
    for name in ("A", "B"):
        node_id = proj.add_device(
            product.product_ref_id, product.hardware2program_ref_id, name, app
        )
        assert node_id is not None
        ids.append(node_id)
    return proj, ids


def _walk(nodes: Sequence[UiNode]) -> Iterator[UiNode]:
    for node in nodes:
        yield node
        if isinstance(node, (UiTab, UiParameterBlock)):
            yield from _walk(node.children)
