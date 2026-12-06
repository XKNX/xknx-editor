"""The width of an MDT push button's function name on its display, shown after the text field
as "≈width/field", coloured by how well it fits and explained in a tooltip."""

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.widgets.mdt_display_text import (
    annotate_display_widths,
    function_name_fits,
)
from editor_gui.widgets.strings import S
from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction_base import (
    ParameterTypeTypeRestrictionBase,
)
from xknxeditor.prod.parser_v2.ui import UiParameter, UiParameterBlock, UiTab
from xknxeditor.prod.parser_v2.ui.parameter import EnumChoice, EnumWidget, TextWidget

_GLASS = "M-0083_A-008A-28-7B00"
_SMART_55 = "M-0083_A-0098-11-29A3"
_GLASS_ORDER = "BE-GT2TW.01"
_SMART_55_ORDER = "BE-TAS55T4.01"
_ENUM = EnumWidget(
    (EnumChoice(value=0, label="x", id="EN-0"),), ParameterTypeTypeRestrictionBase.VALUE
)
# Function name texts of the Glass Push Button II Smart: button 1 alone (half a tile), buttons
# 3/4 as a two-button function (the whole width), button 2 alone.
_HALF = f"{_GLASS}_UP-368_R-1201"
_FULL = f"{_GLASS}_UP-818_R-4315"
_HALF_2 = f"{_GLASS}_UP-88_R-225"


def _enum(ref: str, label: str) -> UiParameter:
    return UiParameter(ref_id=ref, label=label, value="0", widget=_ENUM)


def _text(ref: str, label: str, value: str) -> UiParameter:
    return UiParameter(
        ref_id=ref, label=label, value=value, widget=TextWidget(max_length=20)
    )


def _nodes(label: str = "Text") -> list[object]:
    # The labels play no part: a French product names the same parameters differently.
    return [
        UiTab(
            id="T-1",
            text="Taster 1",
            children=(
                UiParameterBlock(
                    id="B-1",
                    children=(
                        _text(f"{_GLASS}_P-1_R-1", label, "Beschattung Bereich"),
                        _enum(f"{_GLASS}_P-558_R-151", "Fonction bouton simple"),
                        _text(_HALF, label, "#Info#"),
                    ),
                ),
                UiParameterBlock(
                    id="B-2",
                    children=(
                        _text(_FULL, label, "Beschattung Bereich"),
                        _text(_HALF_2, label, "1234567890123("),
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


def test_function_name_texts_get_their_estimated_width() -> None:
    nodes, marks = annotate_display_widths(_GLASS, _GLASS_ORDER, _nodes())  # type: ignore[arg-type]
    params = _params(nodes)
    assert params[_HALF].suffix == "≈52/140 px"
    assert params[_FULL].suffix == "≈157/280 px"
    assert params[_HALF_2].suffix == "≈136/140 px"
    # A text that is no function name gets nothing, even when labelled "Text".
    assert params[f"{_GLASS}_P-1_R-1"].suffix is None
    assert set(marks) == {_HALF, _FULL, _HALF_2}
    assert marks[_HALF].status == "fits"
    assert marks[_HALF_2].status == "tight"


def test_the_product_language_does_not_matter() -> None:
    german, _ = annotate_display_widths(_GLASS, _GLASS_ORDER, _nodes("    Text"))  # type: ignore[arg-type]
    french, _ = annotate_display_widths(_GLASS, _GLASS_ORDER, _nodes("Texte"))  # type: ignore[arg-type]
    assert _params(german)[_FULL].suffix == _params(french)[_FULL].suffix


def test_the_tooltip_says_why_and_that_it_is_an_estimate() -> None:
    nodes = [
        _text(_HALF, "Text", "Beschattung Bereich"),
        _text(_HALF_2, "Text", "1234567890123("),
        _text(_FULL, "Text", "Licht"),
    ]
    _, marks = annotate_display_widths(_GLASS, _GLASS_ORDER, nodes)  # type: ignore[arg-type]
    assert marks[_HALF].status == "too_wide"
    assert (
        marks[_HALF].tooltip
        == f"{S.DISPLAY_TEXT_TOO_WIDE}\n\n{S.DISPLAY_TEXT_ESTIMATE}"
    )
    assert marks[_HALF_2].tooltip.startswith(S.DISPLAY_TEXT_TIGHT)
    assert marks[_FULL].tooltip == S.DISPLAY_TEXT_ESTIMATE


def test_the_smart_55_shows_its_character_limit() -> None:
    single = f"{_SMART_55}_MD-2_M-3_MI-1_UP-110_R-442"
    pair = f"{_SMART_55}_MD-1_M-2_MI-1_UP-144_R-506"
    nodes, marks = annotate_display_widths(
        _SMART_55,
        _SMART_55_ORDER,
        [_text(single, "Text", "Standard"), _text(pair, "Text", "Licht")],  # type: ignore[list-item]
    )
    params = _params(nodes)
    assert params[single].suffix == f"≈68.4/69.9 · {S.DISPLAY_TEXT_CHARACTERS(8, 7)}"
    assert params[pair].suffix == f"≈37.3/140 · {S.DISPLAY_TEXT_CHARACTERS(5, 13)}"
    # Narrow enough, but one character too many.
    assert marks[single].status == "too_wide"
    assert marks[single].tooltip == "\n\n".join(
        (
            S.DISPLAY_TEXT_TOO_MANY_CHARACTERS,
            S.DISPLAY_TEXT_ESTIMATE,
            S.DISPLAY_TEXT_DIGIT_UNIT,
        )
    )
    assert marks[pair].status == "fits"


def test_other_devices_stay_as_they_are() -> None:
    original = _nodes()
    nodes, marks = annotate_display_widths(
        "M-0083_A-0054-14-0D63", _GLASS_ORDER, original
    )  # type: ignore[arg-type]
    assert nodes is original
    assert marks == {}
    nodes, _ = annotate_display_widths(None, _GLASS_ORDER, original)  # type: ignore[arg-type]
    assert nodes is original
    # Another version of the application: its parameters are not known.
    nodes, _ = annotate_display_widths("M-0083_A-008A-27-1234", _GLASS_ORDER, original)  # type: ignore[arg-type]
    assert nodes is original
    # A Push Button Smart 86 on the same application: its display was not measured.
    nodes, _ = annotate_display_widths(_GLASS, "BE-TAS86T.01", original)  # type: ignore[arg-type]
    assert nodes is original


def test_function_name_fits_by_ref_id() -> None:
    fits = function_name_fits(_GLASS, _GLASS_ORDER, _nodes())  # type: ignore[arg-type]
    assert set(fits) == {_HALF, _FULL, _HALF_2}
    assert fits[_FULL].field == "full"
    assert fits[_FULL].fit.fits
    assert function_name_fits(None, _GLASS_ORDER, _nodes()) == {}  # type: ignore[arg-type]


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
    device = cast(
        Any,
        SimpleNamespace(
            node_id=7, app=SimpleNamespace(id=_GLASS), order_number=_GLASS_ORDER
        ),
    )
    nodes = cast(Any, _nodes())
    for _ in range(2):
        with pytest.raises(_Built):
            parameter_widgets.render_ui_tree(device, nodes, lambda *_: None)
    assert _params(built[0])[_HALF_2].suffix == "≈136/140 px"
    marks = parameter_widgets._display_marks[0]  # pyright: ignore[reportPrivateUsage]
    assert marks[_HALF_2].status == "tight"
    # The same nodes give the same pages' nodes, so the page cache holds.
    assert built[1] is built[0]
    # A device without known display widths gets its nodes as they are.
    other = cast(Any, SimpleNamespace(node_id=8, app=None))
    with pytest.raises(_Built):
        parameter_widgets.render_ui_tree(other, nodes, lambda *_: None)
    assert built[2] is nodes
    assert parameter_widgets._display_marks[0] == {}  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def frame() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    imgui.new_frame()
    imgui.begin("Parameters")
    yield
    imgui.end()
    imgui.end_frame()
    imgui.destroy_context(ctx)


@pytest.mark.parametrize(
    ("value", "color"),
    [("Licht", None), ("1234567890123(", "warning"), ("WWWWWWWWWWW", "error")],
)
def test_the_suffix_is_coloured_by_its_status(
    frame: None, monkeypatch: pytest.MonkeyPatch, value: str, color: str | None
) -> None:
    from editor_gui.widgets import parameter_widgets

    _, marks = annotate_display_widths(
        _GLASS, _GLASS_ORDER, [_text(_HALF, "Text", value)]
    )  # type: ignore[list-item]
    pushed: list[object] = []
    monkeypatch.setattr(
        parameter_widgets.theme,
        "status_color",
        lambda kind: pushed.append(kind) or imgui.ImVec4(),
    )
    parameter_widgets._render_suffix("≈x", marks[_HALF])  # pyright: ignore[reportPrivateUsage]
    assert pushed == ([] if color is None else [color])
