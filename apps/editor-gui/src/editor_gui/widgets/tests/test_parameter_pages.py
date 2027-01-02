from __future__ import annotations

from dataclasses import replace

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import parameter_widgets
from editor_gui.widgets.parameter_widgets import (
    ParameterPage,
    build_pages,
    com_object_channels,
    filter_pages,
    render_ui_tree,
)
from xknxeditor.app.device import Device
from xknxeditor.app.word_search import search_words
from xknxeditor.namespaces.intermediate.parameter_block_layout_t import (
    ParameterBlockLayout,
)
from xknxeditor.prod.parser_v2.ui import (
    NumberWidget,
    UiComObject,
    UiNode,
    UiParameter,
    UiParameterBlock,
    UiTab,
)


def _com_object(ref_id: str) -> UiComObject:
    return UiComObject(
        ref_id=ref_id,
        name=ref_id,
        function_text="",
        number=1,
        dpt_codes=(),
        object_size=1,
        priority="Low",
        communication=True,
        read=False,
        write=True,
        transmit=False,
        update=False,
        read_on_init=False,
        read_locked=False,
        write_locked=False,
        transmit_locked=False,
        update_locked=False,
        read_on_init_locked=False,
    )


def _param(ref_id: str, label: str) -> UiParameter:
    return UiParameter(
        ref_id=ref_id,
        label=label,
        value="0",
        default_value="0",
        widget=NumberWidget(min=0, max=10),
    )


def _block(
    block_id: str, text: str, *children: UiNode, **kwargs: object
) -> UiParameterBlock:
    return UiParameterBlock(id=block_id, text=text, children=children, **kwargs)  # type: ignore[arg-type]


def _tree() -> list[UiNode]:
    return [
        UiTab(
            id="general",
            name="General",
            independent=True,
            children=(_block("B-1", "Common", _param("P-1", "Startup delay")),),
        ),
        UiTab(
            id="CH-1",
            text="Presence",
            icon="sphere",
            children=(
                _block("B-2", "Settings", _param("P-2", "Lux threshold")),
                _block(
                    "B-3",
                    "PM 1",
                    _param("P-3", "Mode"),
                    _block("B-4", "Inputs", _param("P-4", "Input A")),
                    _block("B-5", "", _param("P-5", "Inline value"), inline=True),
                    icon="sphere",
                ),
            ),
        ),
    ]


def test_channels_and_pages() -> None:
    pages = build_pages(_tree(), "1")
    assert [p.label for p in pages] == ["Common", "Presence"]
    channel = pages[1]
    assert channel.icon == "sphere"
    assert not channel.selectable
    assert [p.label for p in channel.children] == ["Settings", "PM 1"]
    pm = channel.children[1]
    assert [p.label for p in pm.children] == ["Inputs"]
    shown = [n.ref_id for n in pm.content if isinstance(n, UiParameter)]
    assert shown == ["P-3"]
    assert any(isinstance(n, UiParameterBlock) and n.inline for n in pm.content)


def test_group_objects_belong_to_the_channel_holding_them() -> None:
    """A group object's channel is the channel tab around it, named as the page tree names it
    (repeated module instances with their index); a channel-independent block is no channel, and
    an object listed twice keeps the place it is listed first."""
    tree: list[UiNode] = [
        UiTab(
            id="general",
            independent=True,
            children=(_block("B-1", "Common", _com_object("O-0")),),
        ),
        UiTab(
            id="X_MD-1_MI-1_CH-1",
            text="G,",
            children=(_block("B-2", "Inputs", _com_object("O-1")),),
        ),
        UiTab(
            id="X_MD-1_MI-2_CH-1",
            text="G,",
            children=(_com_object("O-2"), _com_object("O-1")),
        ),
        UiTab(id="CH-9", text="Logic", children=(_com_object("O-3"),)),
    ]
    channels = com_object_channels(tree)
    assert channels == {
        "O-1": ("X_MD-1_MI-1_CH-1", "G 1", 1),
        "O-2": ("X_MD-1_MI-2_CH-1", "G 2", 2),
        "O-3": ("CH-9", "Logic", 3),
    }
    # A channel's page carries the same id, for "Show in Bus Diagram".
    pages = build_pages(
        [UiTab(id="CH-9", text="Logic", children=(_param("P-1", "Mode"),))], "1"
    )
    assert pages[0].channel == "CH-9"


def test_grid_page_keeps_its_cells() -> None:
    grid = _block(
        "B-6",
        "Grid",
        _block("B-7", "", _param("P-6", "Cell"), cell="1,1"),
        layout=ParameterBlockLayout.GRID,
    )
    (page,) = build_pages([grid], "1")
    assert page.children == ()
    assert page.content == grid.children


def test_parameters_outside_pages_get_a_general_page() -> None:
    pages = build_pages([_param("P-1", "Loose")], "1")
    assert len(pages) == 1
    assert pages[0].selectable
    assert pages[0].key == "1_root"


def test_duplicate_keys_are_made_unique() -> None:
    pages = build_pages(
        [
            _block("B-1", "A", _param("P-1", "x")),
            _block("B-1", "B", _param("P-2", "y")),
        ],
        "1",
    )
    assert len({p.key for p in pages}) == 2


def test_filter_keeps_matching_pages_and_their_parents() -> None:
    pages = filter_pages(build_pages(_tree(), "1"), ("input", "a"))
    assert [p.label for p in pages] == ["Presence"]
    (pm,) = pages[0].children
    assert pm.label == "PM 1"
    assert not pm.selectable
    assert [p.label for p in pm.children] == ["Inputs"]
    assert pm.children[0].selectable


def test_filter_finds_words_of_the_pages_and_blocks_above_in_any_order() -> None:
    def found(text: str) -> list[str]:
        """The selectable pages left, below the pages leading to them."""

        def walk(pages: tuple[ParameterPage, ...], path: str) -> list[str]:
            return [
                name
                for page in pages
                for name in (
                    *([f"{path}{page.label}"] if page.selectable else []),
                    *walk(page.children, f"{path}{page.label}/"),
                )
            ]

        return walk(filter_pages(build_pages(_tree(), "1"), search_words(text)), "")

    for text in ("presence lux", "LUX presence", "threshold settings"):
        assert found(text) == ["Presence/Settings"], text
    assert found("mode 1 pm") == ["Presence/PM 1"]
    # A page that has every word with those above it stays with all in it.
    assert found("inputs presence") == ["Presence/PM 1/Inputs"]
    assert found("lux mode") == []


def test_a_channel_whose_pages_sit_in_an_inline_list_opens_its_first_page() -> None:
    channel = UiTab(
        id="openknx",
        name="OpenKNX",
        children=(
            _block(
                "PB-2",
                "",
                _block("PB-3", "Allgemein", _param("P-1", "Startup delay")),
                _block("PB-4", "Erweitert", _param("P-2", "Heartbeat")),
                inline=True,
                layout=ParameterBlockLayout.LIST,
            ),
        ),
    )
    (page,) = build_pages([channel], "d")
    assert not page.selectable
    assert [c.label for c in page.children] == ["Allgemein", "Erweitert"]


def _groups() -> list[UiNode]:
    """A page that only groups others, one of them with a group in it, and a page after it."""
    return [
        _block(
            "G-1",
            "Inputs",
            _block("G-2", "Left", _block("B-1", "Input A", _param("P-1", "Mode"))),
            _block("B-2", "Input B", _param("P-2", "Delay")),
        ),
        _block("B-3", "Outputs", _param("P-3", "Mode")),
    ]


def test_a_page_that_only_groups_others_is_not_selectable() -> None:
    group, outputs = build_pages(_groups(), "1")
    assert not group.selectable
    left, input_b = group.children
    assert not left.selectable
    assert [p.selectable for p in (*left.children, input_b, outputs)] == [True] * 3


@pytest.mark.parametrize(
    ("chosen", "shown"),
    [("", "P-1"), ("1_G-1", "P-1"), ("1_B-3", "P-3"), ("1_G-4", "P-4")],
)
def test_the_first_page_with_content_opens_instead_of_a_group(
    monkeypatch: pytest.MonkeyPatch, chosen: str, shown: str
) -> None:
    """``chosen``: the page selected before, such as one whose parameters an edit has hidden."""
    nodes = [*_groups(), _block("G-4", "More", _block("B-4", "X", _param("P-4", "X")))]
    monkeypatch.setattr(parameter_widgets, "_selected_pages", {1: chosen})
    drawn: list[str] = []
    real = parameter_widgets._render_param_table  # pyright: ignore[reportPrivateUsage]

    def record(device: Device, params: list[UiParameter], *args: object) -> object:
        drawn.extend(p.ref_id for p in params)
        return real(device, params, *args)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(parameter_widgets, "_render_param_table", record)
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(900, 600))
        imgui.begin("Parameters")
        render_ui_tree(Device(1, "Device", None, "1.1.1"), nodes, lambda *_: None)
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(context)
    assert drawn == [shown]


def test_an_inline_block_with_parameters_keeps_its_channel_selectable() -> None:
    channel = UiTab(
        id="ch",
        name="Channel",
        children=(
            _block(
                "PB-1",
                "",
                _param("P-1", "Mode"),
                _block("PB-2", "Details", _param("P-2", "Delay")),
                inline=True,
                layout=ParameterBlockLayout.LIST,
            ),
        ),
    )
    (page,) = build_pages([channel], "d")
    assert page.selectable
    assert [c.label for c in page.children] == ["Details"]


def test_channels_with_no_parameters_are_dropped_from_the_page_tree() -> None:
    # A device may carry channels that only group communication objects (no parameters), beside the
    # channel that holds the parameters. Those com-object-only channels (and empty ones) are not
    # parameter pages and must not appear in the page tree - they only clutter it with dead entries.
    tree: list[UiNode] = [
        UiTab(
            id="general",
            name="General",
            independent=True,
            children=(_block("B-1", "Common", _param("P-1", "Startup delay")),),
        ),
        UiTab(
            id="CH-1", text="Objects", children=(_com_object("O-1"), _com_object("O-2"))
        ),
        UiTab(id="CH-2", text="Empty", children=()),
        UiTab(
            id="CH-3",
            text="Outputs",
            children=(_block("B-2", "Output A", _param("P-2", "Mode")),),
        ),
    ]
    pages = build_pages(tree, "d")
    labels = [p.label for p in pages]
    assert "Objects" not in labels  # com-object-only channel dropped
    assert "Empty" not in labels  # empty channel dropped
    assert "Common" in labels  # real parameters kept
    assert "Outputs" in labels  # channel leading to a parameter page kept


def test_parameter_blocks_with_no_parameters_are_dropped_from_the_page_tree() -> None:
    # A device may carry empty placeholder ParameterBlocks beside its real pages (e.g. ABB
    # AE/S4 "Blank 1"/"Blank 2": the only parameters they reference are Dummy-type with
    # Access="None", so the block emits with no children). Such a block is not a parameter
    # page and must not appear.
    tree: list[UiNode] = [
        _block("B-1", "Common", _param("P-1", "Startup delay")),
        _block("B-2", "Blank 1"),  # no children
        _block("B-3", "Blank 2"),  # no children
        _block(
            "B-4",
            "Parent with sub-page",
            _block("B-5", "Nested", _param("P-2", "Mode")),
        ),
    ]
    labels = [p.label for p in build_pages(tree, "d")]
    assert "Blank 1" not in labels
    assert "Blank 2" not in labels
    assert "Common" in labels  # real parameter page kept
    assert (
        "Parent with sub-page" in labels
    )  # kept because it leads to a selectable child


def test_filter_finds_a_page_by_the_value_of_a_parameter() -> None:
    pages = build_pages(
        [
            _block("B-1", "Names", replace(_param("P-1", "Text"), value="Kitchen")),
            _block("B-2", "Other", _param("P-2", "Delay")),
        ],
        "1",
    )
    assert [p.label for p in filter_pages(pages, ("kitchen",))] == ["Names"]


def test_filter_leaves_out_what_only_a_hidden_block_holds() -> None:
    hidden = _block(
        "B-3", "Calculation", replace(_param("P-1", "x"), value="42"), hidden=True
    )
    pages = build_pages([_block("B-1", "First", _param("P-2", "Delay"), hidden)], "1")
    assert filter_pages(pages, ("42",)) == ()


def test_a_parameter_edited_while_searching_stays_on_its_page() -> None:
    """The spin arrow of the first match, pressed twice: both steps change that parameter, not
    the one that would have moved in its place."""
    device = Device(1, "Device", None, "1.1.1")
    values = {"P-1": "5", "P-2": "5"}
    drawn: list[str] = []
    press: list[int] = [0]

    def spin(widget_id: str, **_: object) -> int:
        drawn.append(widget_id)
        return press.pop() if press else 0

    def change(_device: Device, ref_id: str, value: str) -> None:
        values[ref_id] = value

    def frame(search: str) -> int:
        nodes: list[UiNode] = [
            _block(
                "B-1",
                "Times",
                *(replace(_param(r, f"Delay {r}"), value=v) for r, v in values.items()),
            )
        ]
        drawn.clear()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(900, 600))
        imgui.begin("Parameters")
        render_ui_tree(device, nodes, change, filter_text=search)
        imgui.end()
        imgui.end_frame()
        return len(drawn)

    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(parameter_widgets, "_spin_buttons", spin)
        try:
            for _ in range(2):
                assert frame("5") == 2
            for _ in range(2):
                press[:] = [1]
                frame("5")
            assert values == {"P-1": "7", "P-2": "5"}
            assert frame("5") == 2
            # Another search text finds by the values as they are now.
            assert frame("7") == 1
            assert frame("5") == 1
        finally:
            imgui.destroy_context(context)


def test_a_word_of_an_inline_block_counts_for_its_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    block = _block(
        "B-2", "Extras", _param("P-1", "Delay"), _param("P-2", "Level"), inline=True
    )
    nodes: list[UiNode] = [_block("B-1", "Times", _param("P-3", "Delay"), block)]
    drawn: list[str] = []
    real = parameter_widgets._render_param_table  # pyright: ignore[reportPrivateUsage]

    def record(device: Device, params: list[UiParameter], *args: object) -> object:
        drawn.extend(p.ref_id for p in params)
        return real(device, params, *args)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(parameter_widgets, "_render_param_table", record)
    device = Device(77, "Device", None, "1.1.1")
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        for text, expected in (
            ("extras delay", ["P-1"]),
            ("DELAY extras times", ["P-1"]),
            ("extras", ["P-1", "P-2"]),
            ("extras cellar", []),
        ):
            drawn.clear()
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(900, 600))
            imgui.begin("Parameters")
            render_ui_tree(device, nodes, lambda *_: None, filter_text=text)
            imgui.end()
            imgui.end_frame()
            assert drawn == expected, text
    finally:
        imgui.destroy_context(context)
