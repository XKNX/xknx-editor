from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction_base import (
    ParameterTypeTypeRestrictionBase,
)
from xknxeditor.prod.parser_v2.ui import UiParameter, UiParameterBlock, UiTab
from xknxeditor.prod.parser_v2.ui.parameter import EnumChoice, EnumWidget, TextWidget

_GLASS = "M-0083_A-008A-28-7B00"
_SMART_55 = "M-0083_A-0098-11-29A3"
_ENUM = EnumWidget(
    (EnumChoice(value=0, label="x", id="EN-0"),), ParameterTypeTypeRestrictionBase.VALUE
)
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
