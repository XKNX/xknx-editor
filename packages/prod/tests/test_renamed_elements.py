"""Product data lifted to a newer schema is read also with an element under its old name."""

from __future__ import annotations

import pytest

from packages.prod.tests.test_channel_when_items import (
    APP,
    _xml,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameterBlock, UiTab


def _titles(nodes: tuple[UiNode, ...] | list[UiNode]) -> list[str]:
    titles: list[str] = []
    for node in nodes:
        if isinstance(node, (UiTab, UiParameterBlock)):
            titles += [node.text, *_titles(node.children)]
    return titles


@pytest.mark.parametrize("schema", ["11", "12", "20", "23"])
@pytest.mark.parametrize("name", ["Rename", "ParameterBlockRename"])
def test_a_page_is_renamed_under_both_names(schema: str, name: str) -> None:
    if (schema, name) == ("11", "Rename"):
        pytest.skip("schema 11 has the old name only")
    xml = _xml(
        f'<{name} Id="{APP}_R-1" RefId="{APP}_PB-1" Text="ParameterBlockRename" />'
    ).replace(b"project/20", f"project/{schema}".encode())
    ui = DynamicUI(parse_application_xml(xml, "M-00FA")[0].program)
    assert "Main" in _titles(ui.ui())
    ui.set_parameter_ref(f"{APP}_P-1_R-1", "1")
    # The text that reads like the old name stays.
    assert "ParameterBlockRename" in _titles(ui.ui())
    assert "Main" not in _titles(ui.ui())
