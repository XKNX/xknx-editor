"""The width of an MDT Glass Push Button II Smart function name on its display, shown after the
"Text" field as "width/field px"."""

import pytest

from editor_gui.widgets.mdt_display_text import (
    annotate_display_widths,
    display_text_fits,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction_base import (
    ParameterTypeTypeRestrictionBase,
)
from xknxeditor.prod.parser_v2.ui import UiParameter, UiParameterBlock, UiTab
from xknxeditor.prod.parser_v2.ui.parameter import EnumChoice, EnumWidget, TextWidget

_GLASS = "M-0083_A-008A-28-7B00"
_ENUM = EnumWidget(
    (EnumChoice(value=0, label="x", id="EN-0"),), ParameterTypeTypeRestrictionBase.VALUE
)


def _enum(ref: str, label: str) -> UiParameter:
    return UiParameter(ref_id=ref, label=label, value="0", widget=_ENUM)


def _text(ref: str, label: str, value: str) -> UiParameter:
    return UiParameter(
        ref_id=ref, label=label, value=value, widget=TextWidget(max_length=20)
    )


def _nodes() -> list[object]:
    return [
        UiTab(
            id="T-1",
            text="Taster 1",
            children=(
                UiParameterBlock(
                    id="B-1",
                    children=(
                        _text("P-1", "Beschreibung der Objekte", "Info"),
                        _enum("P-2", "Einzel-Tastenfunktion"),
                        _enum("P-3", "Funktionsname"),
                        _text("P-4", "    Text", "#Info#"),
                    ),
                ),
                UiParameterBlock(
                    id="B-2",
                    children=(
                        _enum("P-5", "Zwei-Tastenfunktion"),
                        _text("P-6", "Text", "Beschattung Bereich"),
                        _enum("P-7", "Einzel-Tastenfunktion"),
                        _text("P-8", "Text", "Beschattung Bereich"),
                    ),
                ),
            ),
        )
    ]


def _params(nodes: object) -> dict[str, UiParameter]:
    out: dict[str, UiParameter] = {}
    for node in nodes:  # type: ignore[attr-defined]
        if isinstance(node, UiParameter):
            out[node.ref_id] = node
        elif isinstance(node, (UiTab, UiParameterBlock)):
            out.update(_params(node.children))
    return out


def test_function_name_texts_get_their_width() -> None:
    nodes, too_wide = annotate_display_widths(_GLASS, _nodes())  # type: ignore[arg-type]
    params = _params(nodes)
    assert params["P-4"].suffix == "52/140 px"
    assert params["P-6"].suffix == "157/280 px"
    assert params["P-8"].suffix == "157/140 px"
    # The object description is no display text.
    assert params["P-1"].suffix is None
    assert too_wide == frozenset({"P-8"})


def test_other_devices_stay_as_they_are() -> None:
    original = _nodes()
    nodes, too_wide = annotate_display_widths("M-0083_A-0054-14-0D63", original)  # type: ignore[arg-type]
    assert nodes is original
    assert too_wide == frozenset()
    nodes, _ = annotate_display_widths(None, original)  # type: ignore[arg-type]
    assert nodes is original


def test_display_text_fits_by_ref_id() -> None:
    fits = display_text_fits(_GLASS, _nodes())  # type: ignore[arg-type]
    assert set(fits) == {"P-4", "P-6", "P-8"}
    assert fits["P-8"].field == 140
    assert fits["P-8"].over == 17
    assert fits["P-6"].fits


class _Built(Exception):
    pass


def test_the_parameter_page_shows_the_widths(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace
    from typing import Any, cast

    from editor_gui.widgets import parameter_widgets

    built: list[Any] = []

    def pages(_device: object, nodes: object, _needle: str) -> None:
        built.append(nodes)
        raise _Built

    monkeypatch.setattr(parameter_widgets, "_device_pages", pages)
    device = cast(Any, SimpleNamespace(node_id=7, app=SimpleNamespace(id=_GLASS)))
    nodes = cast(Any, _nodes())
    for _ in range(2):
        with pytest.raises(_Built):
            parameter_widgets.render_ui_tree(device, nodes, lambda *_: None)
    assert _params(built[0])["P-8"].suffix == "157/140 px"
    assert parameter_widgets._too_wide[0] == frozenset({"P-8"})  # pyright: ignore[reportPrivateUsage]
    # The same nodes give the same pages' nodes, so the page cache holds.
    assert built[1] is built[0]
    # A device without known display widths gets its nodes as they are.
    other = cast(Any, SimpleNamespace(node_id=8, app=None))
    with pytest.raises(_Built):
        parameter_widgets.render_ui_tree(other, nodes, lambda *_: None)
    assert built[2] is nodes
    assert parameter_widgets._too_wide[0] == frozenset()  # pyright: ignore[reportPrivateUsage]
