"""channel_apply_targets: map an edited parameter to the same parameter in every other repeated
channel (for the "apply to all channels" toggle), positionally within structurally-identical blocks."""

from __future__ import annotations

from xknxeditor.namespaces.intermediate import ParameterTypeTypeRestrictionBase
from xknxeditor.prod.parser_v2.ui import UiParameterBlock, UiTab
from xknxeditor.prod.parser_v2.ui.channel_parameters import channel_apply_targets
from xknxeditor.prod.parser_v2.ui.parameter import (
    CheckBoxWidget,
    EnumChoice,
    EnumWidget,
    NumberWidget,
    TextWidget,
    UiParameter,
)


def _p(ref_id: str, label: str, widget=None) -> UiParameter:
    return UiParameter(
        ref_id=ref_id, label=label, value="", widget=widget or TextWidget()
    )


def _channel(n: int) -> UiParameterBlock:
    # Same structure/labels every channel; only ref_ids and the block title differ.
    return UiParameterBlock(
        id=f"PB-{n}",
        name=f"PM {n}",
        text=f"PM {n}: ...",
        children=(
            _p(f"R-{n}-desc", "Beschreibung"),
            _p(f"R-{n}-delay", "Startverzögerung"),
            _p(f"R-{n}-active", "Kanalaktivität", CheckBoxWidget()),
        ),
    )


def _tree() -> list:
    return [
        UiTab(
            id="t",
            name="PM",
            text="Präsenzmelder",
            children=(
                UiParameterBlock(  # a non-repeated block -> never a channel target
                    id="PB-gen",
                    name="Allgemein",
                    text="Allgemein",
                    children=(_p("R-gen-x", "Etwas"),),
                ),
                _channel(1),
                _channel(2),
                _channel(3),
            ),
        )
    ]


def test_maps_to_same_param_in_other_channels():
    targets = channel_apply_targets(_tree(), "R-1-delay")
    assert targets == ["R-2-delay", "R-3-delay"]  # same position in PM2/PM3


def test_first_and_last_param_map():
    assert channel_apply_targets(_tree(), "R-2-desc") == ["R-1-desc", "R-3-desc"]
    assert channel_apply_targets(_tree(), "R-3-active") == ["R-1-active", "R-2-active"]


def test_non_repeated_block_has_no_targets():
    assert channel_apply_targets(_tree(), "R-gen-x") == []


def test_unknown_ref_is_empty():
    assert channel_apply_targets(_tree(), "R-nope") == []


def test_a_label_indented_in_one_channel_only_still_maps():
    # Makel's switch actuators indent "Status after Manual Mode operation" in O1 but not in O2
    # (#469): the channel is the same, so it is not skipped.
    second = _channel(2)
    indented = UiParameterBlock(
        id=second.id,
        name=second.name,
        text=second.text,
        children=(
            _p("R-2-desc", "   Beschreibung"),
            *second.children[1:],
        ),
    )
    tree = [
        UiTab(id="t", name="PM", text="Präsenzmelder", children=(_channel(1), indented))
    ]
    assert channel_apply_targets(tree, "R-1-delay") == ["R-2-delay"]
    assert channel_apply_targets(tree, "R-2-desc") == ["R-1-desc"]


def _function(n: int, on: str, off: str) -> UiParameterBlock:
    choices = tuple(
        EnumChoice(value=value, label=label, id=f"PT-{n}_EN-{value}")
        for value, label in enumerate((on, off))
    )
    widget = EnumWidget(choices=choices, base=ParameterTypeTypeRestrictionBase.VALUE)
    return UiParameterBlock(
        id=f"PB-{n}", text=f"C {n}", children=(_p(f"R-{n}", "When pressed", widget),)
    )


def test_choices_with_other_texts_are_another_parameter():
    # Each channel may have a parameter type of its own; what counts is what it offers.
    tree = [
        UiTab(
            id="t",
            children=(
                _function(1, "ON", "OFF"),
                _function(2, "ON", "OFF"),
                _function(3, "Forcing active, ON", "Forcing active, OFF"),
            ),
        )
    ]
    assert channel_apply_targets(tree, "R-1") == ["R-2"]
    assert channel_apply_targets(tree, "R-3") == []


def test_numbers_with_another_range_are_another_parameter():
    def channel(n: int, maximum: int) -> UiParameterBlock:
        number = NumberWidget(min=0, max=maximum)
        return UiParameterBlock(
            id=f"PB-{n}", text=f"C {n}", children=(_p(f"R-{n}", "Time", number),)
        )

    tree = [UiTab(id="t", children=(channel(1, 255), channel(2, 60), channel(3, 255)))]
    assert channel_apply_targets(tree, "R-1") == ["R-3"]
