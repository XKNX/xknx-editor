from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _server(tmp_path: Path, proj: ProjectService) -> Any:
    folder = tmp_path / "server"
    folder.mkdir()
    ctx = _build_ctx(folder)
    ctx.api.project = proj
    ctx.api.catalog = proj._catalog  # pyright: ignore[reportPrivateUsage]
    return build_server(ctx)
