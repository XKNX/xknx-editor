"""The parameter search finds a setting by an option it offers but that is not chosen: behind the
direct hits, on one line with their number."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import parameter_widgets
from editor_gui.widgets.parameter_widgets import (
    ParameterPage,
    build_pages,
    filter_pages,
    option_pages,
    render_ui_tree,
)
from xknxeditor.app.device import Device
from xknxeditor.app.word_search import search_words
from xknxeditor.namespaces.intermediate import ParameterTypeTypeRestrictionBase
from xknxeditor.namespaces.intermediate.parameter_block_layout_t import (
    ParameterBlockLayout,
)
from xknxeditor.prod.parser_v2.ui import (
    UiNode,
    UiParameter,
    UiParameterBlock,
    UiSeparator,
    UiTab,
)
from xknxeditor.prod.parser_v2.ui.parameter import EnumChoice, EnumWidget, TextWidget

_FUNCTIONS = EnumWidget(
    choices=(
        EnumChoice(value=0, label="Switching", id="0"),
        EnumChoice(value=1, label="Blinds", id="1"),
        EnumChoice(value=2, label="Dimming", id="2"),
    ),
    base=next(iter(ParameterTypeTypeRestrictionBase)),
)


def _function(ref_id: str, value: str = "0") -> UiParameter:
    return UiParameter(
        ref_id=ref_id,
        label="Function",
        value=value,
        default_value="0",
        widget=_FUNCTIONS,
    )


def _text(ref_id: str, label: str, value: str = "") -> UiParameter:
    return UiParameter(ref_id=ref_id, label=label, value=value, widget=TextWidget())


def _block(
    block_id: str, text: str, *children: UiNode, **kwargs: object
) -> UiParameterBlock:
    return UiParameterBlock(id=block_id, text=text, children=children, **kwargs)  # type: ignore[arg-type]


def _tree(values: dict[str, str] | None = None) -> list[UiNode]:
    """Channel A with "Function" on its page and in a grid, channel B with it and a name."""
    value = {"A": "0", "G": "0", "B": "0"} | (values or {})
    return [
        UiTab(
            id="A",
            text="Channel A",
            children=(
                _block("A-1", "General", _function("A", value["A"])),
                _block(
                    "A-2",
                    "Inputs",
                    _block(
                        "A-3",
                        "Contacts",
                        replace(_function("G", value["G"]), cell="1,1"),
                        replace(_text("T", "Name"), cell="1,2"),
                        layout=ParameterBlockLayout.GRID,
                        inline=True,
                    ),
                ),
            ),
        ),
        UiTab(
            id="B",
            text="Channel B",
            children=(
                _block(
                    "B-1",
                    "General",
                    _function("B", value["B"]),
                    _text("N", "Name", "South blinds"),
                ),
            ),
        ),
    ]


def _hits(pages: tuple[ParameterPage, ...], path: str = "") -> list[tuple[str, ...]]:
    return [
        row
        for page in pages
        for row in (
            *(
                (f"{path}{page.label}", hit.param.ref_id, hit.option)
                for hit in page.option_hits
            ),
            *_hits(page.children, f"{path}{page.label}/"),
        )
    ]


def _by_option(text: str, tree: list[UiNode] | None = None) -> list[tuple[str, ...]]:
    return _hits(option_pages(build_pages(tree or _tree(), "1"), search_words(text)))


def test_what_only_an_option_has_is_listed_with_it() -> None:
    assert _by_option("blinds") == [
        ("Channel A/General", "A", "Blinds"),
        ("Channel A/Inputs", "G", "Blinds"),
        ("Channel B/General", "B", "Blinds"),
    ]
    # The headings above and the label count.
    assert _by_option("dimming function inputs") == [
        ("Channel A/Inputs", "G", "Dimming")
    ]
    # Found as it is: by the value shown, the label, or a heading with all words.
    assert _by_option("switching") == []
    assert _by_option("function") == []
    assert _by_option("channel general") == []
    assert _by_option("blinds", _tree({"A": "1"}))[0][1] == "G"


def test_an_option_in_a_hidden_block_is_not_found() -> None:
    hidden = _block("H", "Calculation", _function("H"), hidden=True)
    assert _by_option("blinds", [_block("P", "Page", _text("T", "Name"), hidden)]) == []


def test_the_direct_hits_stay_as_they_were() -> None:
    pages = filter_pages(build_pages(_tree(), "1"), search_words("blinds"))
    assert [page.label for page in pages] == ["Channel B"]


def test_the_heading_of_a_block_on_the_page_stands_above_its_parameters() -> None:
    block = _block("X", "Extras", _function("X"))
    (page,) = option_pages(
        build_pages(
            [
                _block(
                    "P", "Page", _function("P"), block, layout=ParameterBlockLayout.GRID
                )
            ],
            "1",
        ),
        ("blinds",),
    )
    assert [(h.param.ref_id, h.headings) for h in page.option_hits] == [
        ("P", ()),
        ("X", ("Extras",)),
    ]


class _Window:
    """The parameter view over a tree of made-up parameters, drawn frame by frame."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.device = Device(4711, "Device", None, "1.1.1")
        self.values: dict[str, str] = {}
        self.width = 900.0
        self.drawn: list[tuple[str, str]] = []  # (ref id, note) on the page
        self.lines: list[str] = []  # the labels in the page tree
        self.line_at = (0.0, 0.0)
        self.changes: list[tuple[str, str]] = []
        table = parameter_widgets._render_param_table  # pyright: ignore[reportPrivateUsage]
        node = imgui.tree_node_ex

        def record_table(
            device: Device, params: list[UiParameter], *args: object, **kwargs: object
        ) -> object:
            notes = kwargs.get("notes")
            assert notes is None or isinstance(notes, dict)
            self.drawn += [(p.ref_id, (notes or {}).get(p.ref_id, "")) for p in params]
            for param in params:
                for index, (ref, value) in enumerate(self.changes):
                    if ref == param.ref_id:
                        del self.changes[index]
                        args[0](device, ref, value)  # type: ignore[operator]
                        break
            return table(device, params, *args, **kwargs)  # pyright: ignore

        def record_node(label: str, *args: object) -> bool:
            self.lines.append(label.split("###")[0].strip())
            opened = bool(node(label, *args))  # type: ignore[call-overload]
            if "@options" in label:
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                self.line_at = (low.x + 30, (low.y + high.y) / 2)
            return opened

        monkeypatch.setattr(parameter_widgets, "_render_param_table", record_table)
        monkeypatch.setattr(imgui, "tree_node_ex", record_node)
        self.nodes = _tree()

    def _change(self, _device: Device, ref_id: str, value: str) -> None:
        self.values[ref_id] = value
        self.nodes = _tree(self.values)

    def frame(self, search: str) -> None:
        self.drawn.clear()
        self.lines.clear()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(self.width, 600))
        imgui.begin("Parameters")
        render_ui_tree(self.device, self.nodes, self._change, filter_text=search)
        imgui.end()
        imgui.end_frame()

    def click_line(self, search: str) -> None:
        """Click the line of the parameters found by an option."""
        io = imgui.get_io()
        io.add_mouse_pos_event(*self.line_at)
        self.frame(search)
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frame(search)
        io.add_mouse_pos_event(-1.0, -1.0)
        self.frame(search)


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    monkeypatch.setattr(parameter_widgets, "_selected_pages", {})
    try:
        yield _Window(monkeypatch)
    finally:
        monkeypatch.undo()
        imgui.destroy_context(context)


def test_beside_direct_hits_the_others_stand_behind_one_line(window: _Window) -> None:
    for _ in range(2):
        window.frame("blinds")
        assert window.lines == ["Channel B", "General", "Found by an Option (3)"]
        assert window.drawn == [("N", "")]
    window.click_line("blinds")
    window.frame("blinds")
    assert window.lines[2:] == [
        "Found by an Option (3)",
        "Channel A",
        "General",
        "Inputs",
        "Channel B",
        "General",
    ]
    window.click_line("blinds")
    assert window.lines[-1] == "Found by an Option (3)"
    window.click_line("blinds")
    assert len(window.lines) == 8
    # Another search closes the line again.
    window.frame("blind")
    assert window.lines[-1] == "Found by an Option (3)"


def test_without_direct_hits_the_first_page_with_an_option_is_shown(
    window: _Window,
) -> None:
    window.frame("dimming")
    assert window.lines[0] == "Found by an Option (3)"
    assert len(window.lines) == 6
    assert window.drawn == [("A", "Option: Dimming")]


def test_the_page_shown_stays_when_an_option_on_it_is_found(window: _Window) -> None:
    window.frame("south")
    page = build_pages(window.nodes, "4711")[1].children[0].key
    parameter_widgets._selected_pages[4711] = page  # pyright: ignore[reportPrivateUsage]
    window.frame("dimming")
    assert window.drawn == [("B", "Option: Dimming")]


def test_after_the_search_the_page_itself_is_shown(window: _Window) -> None:
    window.frame("dimming")
    (line,) = parameter_widgets._page_cache[4711][2]  # pyright: ignore[reportPrivateUsage]
    parameter_widgets._selected_pages[4711] = line.children[1].children[0].key  # pyright: ignore[reportPrivateUsage]
    window.frame("dimming")
    assert window.drawn == [("B", "Option: Dimming")]
    window.frame("")
    assert window.drawn == [("B", ""), ("N", "")]


def test_a_parameter_stays_in_its_place_when_the_option_is_chosen(
    window: _Window,
) -> None:
    window.frame("dimming")
    window.changes = [("A", "2")]
    window.frame("dimming")
    assert window.values == {"A": "2"}
    for _ in range(2):
        window.frame("dimming")
        assert window.lines[0] == "Found by an Option (3)"
        assert window.drawn == [("A", "Option: Dimming")]
    # Another search finds it by the value it shows now.
    window.frame("dimmin")
    assert window.lines[-1] == "Found by an Option (2)"
    assert window.drawn == [("A", "")]


def test_searching_changes_no_value(window: _Window) -> None:
    for text in ("blinds", "dimming", "function", "b", ""):
        for width in (900.0, 320.0):
            window.width = width
            window.frame(text)
            window.frame(text)
    assert window.values == {}


def test_the_drop_down_of_a_narrow_window_has_the_line_too(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.width = 320.0
    monkeypatch.setattr(parameter_widgets, "begin_combo", lambda *_: True)
    monkeypatch.setattr(parameter_widgets, "end_combo", lambda: None)
    entries: list[str] = []
    real = imgui.selectable

    def selectable(label: str, *args: object) -> object:
        entries.append(label.split("##")[0])
        return real(label, *args)  # type: ignore[call-overload]

    monkeypatch.setattr(imgui, "selectable", selectable)
    window.frame("blinds")
    window.frame("blinds")
    entries.clear()
    window.lines.clear()
    window.frame("blinds")
    assert (window.lines, entries) == (["Found by an Option (3)"], ["General"])
    window.click_line("blinds")
    entries.clear()
    window.frame("blinds")
    assert entries == ["General", "General", "Inputs", "General"]


def test_a_heading_of_the_page_is_drawn_above_what_is_below_it(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn: list[str | None] = []
    real = parameter_widgets._render_separator  # pyright: ignore[reportPrivateUsage]

    def separator(sep: UiSeparator) -> None:
        drawn.append(sep.text)
        real(sep)

    monkeypatch.setattr(parameter_widgets, "_render_separator", separator)
    inner = _block("Y", "Times", _function("Y"), layout=ParameterBlockLayout.GRID)
    outer = _block("X", "Extras", inner, layout=ParameterBlockLayout.GRID)
    window.nodes = [
        _block("P", "Page", _function("P"), outer, layout=ParameterBlockLayout.GRID)
    ]
    window.frame("blinds")
    assert drawn == ["Extras > Times"]
    assert window.drawn == [("P", "Option: Blinds"), ("Y", "Option: Blinds")]
