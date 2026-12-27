from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from xknxeditor.catalog import ProductSummary

# pyright: reportPrivateUsage=false


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _product(i: int, name: str = "", version: int = 0x10) -> ProductSummary:
    return ProductSummary(
        product_ref_id=f"P-{i}",
        hardware2program_ref_id=f"H-{i}-{version}",
        name=name or f"Actuator {i:03}",
        order_number=f"A{i:03}",
        application_id=None,
        manufacturer_id=f"M-{i % 2}",
        manufacturer_name=("Beta", "alpha")[i % 2],
        application_version=version,
    )
