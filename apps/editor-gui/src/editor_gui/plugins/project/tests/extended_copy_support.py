from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from editor_gui.plugins.project.plugin import ProjectPlugin
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _APP_ID,
    _fixture,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle


def _project(tmp_path: Path, style: GroupAddressStyle) -> ProjectService:
    cat = CatalogService(tmp_path / "c.xknxcatalog")
    cat.import_knxprod(_fixture())
    (product,) = cat.get_products()
    app = cat.get_application(_APP_ID)
    assert app is not None
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx", group_address_style=style)
    assert proj.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Button", app
    )
    return proj


def _plugin(proj: ProjectService) -> ProjectPlugin:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=proj, log=log, run_short=None)  # type: ignore[attr-defined]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return plugin


def _source(proj: ProjectService, name: str = "+UV1-DA3 Dimmer") -> Any:
    device = proj.devices[0]
    proj.set_device_name(device.node_id, device.name, name)
    device = proj.find_device_by_node_id(device.node_id)
    assert device is not None
    return device


def _objects(device: Any) -> list[Any]:
    return [co for co in device.get_visible_com_objects() if co.db_id is not None]


def _row(proj: ProjectService, model: Any, ident: int) -> Any:
    return proj._svc.row(proj._pid, model, ident)  # pyright: ignore[reportPrivateUsage]


def _set(proj: ProjectService, kind: str, ident: int, values: dict[str, Any]) -> None:
    proj._svc.set_fields(proj._pid, [[kind, ident, values]])  # pyright: ignore[reportPrivateUsage]


def _ga(proj: ProjectService, address: str, name: str, **kwargs: Any) -> int:
    ga = proj.create_group_address(address, name, **kwargs)
    assert ga is not None
    return ga
