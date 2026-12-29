"""Where a parameter is found in a device's parameter tree."""

from xknxeditor.app.device_channels import find_parameter, placed_parameters
from xknxeditor.prod.parser_v2.ui import UiParameter, UiParameterBlock, UiTab
from xknxeditor.prod.parser_v2.ui.parameter import TextWidget


def _parameter(ref_id: str) -> UiParameter:
    return UiParameter(ref_id=ref_id, label=ref_id, value="", widget=TextWidget())


_TREE = (
    UiTab(
        id="CIB-1",
        name="Independent",
        independent=True,
        children=(
            UiParameterBlock(
                id="PB-1",
                text="General",
                children=(
                    UiParameterBlock(
                        id="PB-2", name="Grid", inline=True, children=(_parameter("a"),)
                    ),
                    UiParameterBlock(
                        id="PB-3",
                        name="Hidden",
                        hidden=True,
                        children=(_parameter("b"),),
                    ),
                ),
            ),
        ),
    ),
    UiTab(
        id="CH-1",
        text="Groups",
        children=(
            UiParameterBlock(
                id="M-1_MI-1_PB-1", text="ECG ,", children=(_parameter("c"),)
            ),
            UiParameterBlock(
                id="M-1_MI-2_PB-1", text="ECG ,", children=(_parameter("d"),)
            ),
            # A page with only a name shows that.
            UiParameterBlock(id="PB-4", name="Times", children=(_parameter("e"),)),
        ),
    ),
)


def test_a_parameter_is_found_with_the_pages_the_page_tree_shows() -> None:
    pages = {}
    for ref_id in "abcde":
        found = find_parameter(_TREE, ref_id)
        assert found is not None
        assert found[0].ref_id == ref_id
        pages[ref_id] = found[1]
    assert pages == {
        "a": ("General",),
        "b": ("General",),
        "c": ("Groups", "ECG 1"),
        "d": ("Groups", "ECG 2"),
        "e": ("Groups", "Times"),
    }


def test_a_parameter_that_is_not_in_the_tree_is_not_found() -> None:
    assert find_parameter(_TREE, "z") is None


def test_a_parameter_in_a_hidden_block_is_not_shown() -> None:
    everything = [p.ref_id for p, _pages in placed_parameters(_TREE)]
    shown = [p.ref_id for p, _pages in placed_parameters(_TREE, hidden=False)]
    assert (everything, shown) == (list("abcde"), list("acde"))
