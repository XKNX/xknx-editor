"""The width of the fields and labels in the details of a group, a group address, the backbone, an
area, a line, a segment, a trade and a function: in the narrow panel of the default layout the
fields keep half of it and the labels wrap, in every language."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import element_details
from editor_gui.plugins.project.ui.element_details import ElementDetailsPanel
from editor_gui.strings import get_locale, set_locale
from editor_gui.widgets import bidi, text_layout, wrapping
from xknxeditor.app.languages import LANGUAGES
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import (
    ElementDetails,
    FunctionOfGroupAddress,
    ProjectService,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle

Rect = tuple[float, float, float, float]

# The panel on the right of the default layout, a fifth of a window 1280 or 1440 wide.
NOTEBOOK = (256.0, 288.0)
WIDE = 700.0
_FONTS = Path(text_layout.__file__).parent.parent / "assets/fonts"
_LANGUAGES = [language.code for language in LANGUAGES]
_HEBREW = "נכתב על ידי תוכנה אחרת"


def _made(value: int | None) -> int:
    assert value is not None
    return value


def _new(folder: Path, name: str, style: GroupAddressStyle) -> ProjectService:
    project = ProjectService(CatalogService(folder / f"{name}.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(folder / f"{name}.xknx", group_address_style=style)
    return project


@pytest.fixture(scope="module")
def elements(
    tmp_path_factory: pytest.TempPathFactory,
) -> dict[str, tuple[ElementDetails, tuple[int, str] | None]]:
    """The details of an element of each kind, with its number of devices and bus current."""
    folder = tmp_path_factory.mktemp("details")
    found: dict[str, tuple[ElementDetails, tuple[int, str] | None]] = {}

    def add(name: str, project: ProjectService, kind: str, element_id: int) -> None:
        details = project.element_details(kind, element_id)
        assert details is not None
        found[name] = details, project.bus_load_texts(kind, element_id)

    p = _new(folder, "three", GroupAddressStyle.THREE_LEVEL)
    main = _made(p.create_group_range(None, "Lighting", 15))
    middle = _made(p.create_group_range(main, "Switching", 7))
    add("main group", p, "group_range", main)
    add("middle group", p, "group_range", middle)
    address = _made(p.create_group_address("15/7/255", "Lamp"))
    add("group address", p, "group_address", address)
    backbone = next(a for a in p.get_areas() if a.area_number == 0)
    add("backbone", p, "backbone", backbone.id)
    area = _made(p.create_area(15, "House"))
    line = _made(p.create_line(area, 15, "Line"))
    add("area", p, "area", area)
    add("line", p, "line", line)
    add("segment", p, "segment", _made(p.add_segment(line, "Part")))
    radio = _made(p.create_line(area, 14, "Radio"))
    assert not p.set_element_medium("line", radio, "MT-2")
    assert not p.set_element_domain_address("line", radio, None)
    add("radio line", p, "line", radio)
    add("trade", p, "trade", _made(p.create_trade(None, "Trade")))
    building = p.get_space_tree()[0].id
    room = _made(p.create_space(building, "Room", "Living"))
    add("function", p, "function", _made(p.create_function(room, "FT-1", "Light")))
    lamp = _made(p.create_function(room, "FT-7", "Shutter at the Terrace Door " * 3))
    within = _made(p.create_group_address("15/7/254", "Lamp"))
    p.add_function_group_address(lamp, within, "CurrentAbsolutePositionSlatPercentage")
    add("group address in a function", p, "group_address", within)
    functions_of[within] = p.functions_of_group_address(within)
    assert functions_of[within]
    p.close()
    free = _new(folder, "free", GroupAddressStyle.FREE)
    add(
        "free range",
        free,
        "group_range",
        _made(free.create_free_group_range(None, "All", 1, 2047)),
    )
    free.close()
    assert found["radio line"][0].domain_address
    assert found["free range"][0].title_kind == "group_range"
    return found


class Panel:
    """The details in a window as wide as asked for, at a display scaling: where each field,
    button and line of a label was drawn."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.scale = 1.0
        self.load: tuple[int, str] | None = None
        self.panel = ElementDetailsPanel(
            on_rename=lambda _k, _i, _n: None,
            on_set_description=lambda _k, _i, _d: None,
            on_set_address=lambda _k, _i, _a: None,
            get_bus_load=lambda _k, _i: self.load,
            get_functions=lambda i: functions_of.get(i, ()),
        )
        self.fields: dict[str, Rect] = {}
        self.buttons: dict[str, Rect] = {}
        self.labels: list[tuple[list[str], Rect]] = []
        self.left = self.right = 0.0
        self._lines: list[str] | None = None
        monkeypatch.setattr(hello_imgui, "dpi_window_size_factor", lambda: self.scale)

        def noted(into: dict[str, Rect], real: Callable[..., Any]) -> Any:
            def item(label: str, *args: Any, **kwargs: Any) -> Any:
                result = real(label, *args, **kwargs)
                into[label] = self._rect()
                return result

            return item

        for name in (
            "input_text",
            "input_text_with_hint",
            "input_text_multiline",
            "begin_combo",
        ):
            monkeypatch.setattr(imgui, name, noted(self.fields, getattr(imgui, name)))
        monkeypatch.setattr(imgui, "button", noted(self.buttons, imgui.button))
        monkeypatch.setattr(imgui, "text_link", noted(self.buttons, imgui.text_link))

        # Each line of a label as it is given to ImGui or to the wrapped text.
        real_text, real_line = imgui.text, text_layout.draw_text
        real_label = ElementDetailsPanel._label  # pyright: ignore[reportPrivateUsage]

        def text(line: str) -> None:
            if self._lines is not None:
                self._lines.append(line)
            real_text(line)

        def draw_text(line: str) -> None:
            if self._lines is not None:
                self._lines.append(line)
            real_line(line)

        def label(text: str, above: bool) -> None:
            self._lines = []
            real_label(text, above)
            self.labels.append((self._lines, self._rect()))
            self._lines = None

        monkeypatch.setattr(imgui, "text", text)
        monkeypatch.setattr(wrapping.text_layout, "draw_text", draw_text)
        monkeypatch.setattr(self.panel, "_label", label)

    @staticmethod
    def _rect() -> Rect:
        low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        return low.x, low.y, high.x, high.y

    def scaled(self, scale: float) -> None:
        """Show everything ``scale`` times as large, as the editor does."""
        style = imgui.get_style()
        style.scale_all_sizes(scale / self.scale)
        style.font_scale_dpi = scale
        self.scale = scale

    def show(
        self,
        element: tuple[ElementDetails, tuple[int, str] | None],
        width: float,
    ) -> None:
        """Draw the element in a window ``width`` wide (at 100 %)."""
        details, self.load = element
        for _ in range(3):
            for noted in (self.fields, self.buttons, self.labels):
                noted.clear()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(
                imgui.ImVec2(width * self.scale, 900 * self.scale)
            )
            imgui.begin("Details")
            self.left = imgui.get_cursor_screen_pos().x
            self.right = self.left + imgui.get_content_region_avail().x
            self.panel.render(details)
            imgui.end()
            imgui.end_frame()

    def label(self, text: str) -> tuple[list[str], Rect]:
        """The lines of a label and where it stands."""
        return next(
            (lines, rect)
            for lines, rect in self.labels
            if "".join(lines).replace(" ", "") == text.replace(" ", "")
        )


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch) -> Iterator[Panel]:
    before = get_locale()
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename(None)
    io.display_size = imgui.ImVec2(1600, 2000)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.fonts.add_font_from_file_ttf(str(_FONTS / "XKNXSans-Regular.ttf"), 14.0)
    for fallback in ("NotoSansSC-Regular.otf", "NotoSansHebrew-Regular.ttf"):
        config = imgui.ImFontConfig()
        config.merge_mode = True
        io.fonts.add_font_from_file_ttf(str(_FONTS / fallback), 14.0, config)
    # The editor's spacing (see theme.apply_style).
    style = imgui.get_style()
    style.window_padding = imgui.ImVec2(10.0, 10.0)
    style.frame_padding = imgui.ImVec2(8.0, 4.0)
    style.item_spacing = imgui.ImVec2(8.0, 6.0)
    style.cell_padding = imgui.ImVec2(6.0, 4.0)
    yield Panel(monkeypatch)
    set_locale(before)
    imgui.destroy_context(ctx)


@pytest.fixture
def right_to_left() -> Iterator[None]:
    """Texts drawn as the editor draws those of such a language (before ``panel``, which notes
    them as they are given to ImGui)."""
    bidi.uninstall()
    bidi.install()
    yield
    bidi.uninstall()


def _overlap(a: Rect, b: Rect) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _check_room(panel: Panel, name: str) -> None:
    """Each field has half of the panel, and each label stands whole beside or above it."""
    room = panel.right - panel.left
    assert panel.fields, name
    for item, (left, _top, right, _bottom) in panel.fields.items():
        # The address follows its prefix ("15/"), which is part of what is read there.
        share = 0.4 if item == "##element_address" else 0.5
        assert right - left >= room * share - 1, (name, item)
    items = [*panel.fields.items(), *panel.buttons.items()]
    for item, rect in items:
        assert rect[2] <= panel.right + 1, (name, item)
    for lines, rect in panel.labels:
        assert rect[0] >= panel.left and rect[2] <= panel.right + 1, (name, lines)
        for item, other in items:
            assert not _overlap(rect, other), (name, lines, item)
    # No label is written over the next one.
    for (_, upper), (_, lower) in zip(panel.labels, panel.labels[1:], strict=False):
        assert upper[3] <= lower[1], name


def _check_words(panel: Panel, name: str) -> None:
    """The labels show every word, and none cut in two."""
    expected = [
        label
        for label, _field in panel.panel._rows(  # pyright: ignore[reportPrivateUsage]
            element_of[name][0]
        )
    ]
    assert len(panel.labels) == len(expected)
    for label, (lines, _rect) in zip(expected, panel.labels, strict=True):
        places = {0, *text_layout.break_opportunities(label), len(label)}
        at = 0
        for line in lines:
            at = label.index(line, at)
            assert at in places, (name, label, lines)
            at += len(line)
        assert at == len(label), (name, label, lines)


# The elements of the running test, for the labels they should have.
element_of: dict[str, tuple[ElementDetails, tuple[int, str] | None]] = {}
# The building functions of its group addresses.
functions_of: dict[int, tuple[FunctionOfGroupAddress, ...]] = {}


@pytest.fixture(autouse=True)
def _elements(
    elements: dict[str, tuple[ElementDetails, tuple[int, str] | None]],
) -> None:
    element_of.update(elements)


@pytest.mark.parametrize("scale", [1.0, 2.0])
@pytest.mark.parametrize("language", _LANGUAGES)
def test_the_fields_keep_half_of_a_narrow_panel(
    panel: Panel, language: str, scale: float
) -> None:
    set_locale(language)
    panel.scaled(scale)
    for width in NOTEBOOK:
        for name, element in element_of.items():
            panel.show(element, width)
            _check_room(panel, name)
            _check_words(panel, name)
            # The labels stand beside their fields, not above them.
            assert panel.fields["##element_name"][0] > panel.labels[0][1][2], name
    panel.show(element_of["radio line"], NOTEBOOK[0])
    # The button that makes a new domain address is below its field.
    ((text, button),) = panel.buttons.items()
    shown = "".join(text.split("##")[0].split())
    assert shown == "".join(S.DOMAIN_ADDRESS_GENERATE.split())
    assert button[1] >= panel.fields["##element_domain"][3]


@pytest.mark.parametrize("scale", [1.0, 2.0])
@pytest.mark.parametrize("language", _LANGUAGES)
def test_each_label_is_on_one_line_beside_its_field_in_a_wide_panel(
    panel: Panel, language: str, scale: float
) -> None:
    set_locale(language)
    panel.scaled(scale)
    for name, element in element_of.items():
        panel.show(element, WIDE)
        _check_room(panel, name)
        fields_left = panel.fields["##element_description"][0]
        for lines, rect in panel.labels:
            assert len(lines) == 1, (name, lines)
            assert rect[2] < fields_left, (name, lines)
        name_label, name_field = panel.labels[0][1], panel.fields["##element_name"]
        assert name_field[1] < name_label[1] < name_label[3] < name_field[3]
    panel.show(element_of["radio line"], WIDE)
    (button,) = panel.buttons.values()
    domain = panel.fields["##element_domain"]
    assert button[0] > domain[2] and button[1] == domain[1]


def test_what_a_group_address_is_for_is_never_cut(
    panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    below: list[str] = []
    real = imgui.text_disabled
    monkeypatch.setattr(
        imgui, "text_disabled", lambda text: (below.append(text), real(text))[1]
    )
    element = element_of["group address in a function"]
    ((function,),) = functions_of.values()
    role = M.FUNCTION_ROLE(function.role)
    places = " > ".join(function.places)
    # Beside the name where both fit, else below it.
    panel.show(element, 1500.0)
    assert [label.partition("##")[0] for label in panel.buttons] == [
        f"{function.name} ({role})"
    ]
    assert below[-1] == places
    panel.show(element, NOTEBOOK[0])
    (label,) = panel.buttons
    assert label.partition("##")[0].endswith("…")
    assert below[-1] == f"{role}\n{places}"


def test_labels_an_element_does_not_show_take_no_room(panel: Panel) -> None:
    set_locale("de")
    lefts: dict[str, float] = {}
    for name in ("main group", "area"):
        panel.show(element_of[name], WIDE)
        lefts[name] = panel.fields["##element_name"][0]
    # Only the group shows "Von einem anderen Programm geschrieben".
    assert lefts["main group"] > lefts["area"] + 80


def test_the_first_line_of_a_wrapped_label_is_level_with_its_field(
    panel: Panel,
) -> None:
    set_locale("de")
    panel.show(element_of["main group"], NOTEBOOK[0])
    lines, rect = panel.label(S.GA_WRITTEN_BY_ANOTHER_PROGRAM)
    assert len(lines) > 1
    _security, below = panel.label(M.GA_SECURITY)
    field = panel.fields["##element_security"]
    padding = imgui.get_style().frame_padding.y
    # The label on one line and the wrapped one start equally far below their rows' tops.
    assert below[1] == field[1] + padding
    description = panel.fields["##element_description"]
    assert rect[1] == pytest.approx(  # pyright: ignore[reportUnknownMemberType]
        description[3] + imgui.get_style().cell_padding.y * 2 + padding, abs=1
    )


@pytest.mark.parametrize("scale", [1.0, 2.0])
def test_labels_stand_above_their_fields_where_a_word_does_not_fit(
    panel: Panel, scale: float
) -> None:
    set_locale("de")
    panel.scaled(scale)
    for name, element in element_of.items():
        panel.show(element, 150.0)
        _check_room(panel, name)
        _check_words(panel, name)
        left, top, right, _bottom = panel.fields["##element_name"]
        assert top >= panel.labels[0][1][3], name
        # The field has all of the width.
        assert right - left >= (panel.right - panel.left) * 0.85, name


@pytest.mark.usefixtures("right_to_left")
def test_a_language_written_from_right_to_left(
    panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Hebrew:
        """The texts of the editor, the labels in Hebrew."""

        def __getattr__(self, name: str) -> str:
            hebrew = {
                "CONFIGURE_NAME": "שם",
                "CONFIGURE_DESCRIPTION": "תיאור",
                "GA_ADDRESS": "כתובת",
                "GA_SECURITY": "אבטחה",
                "GA_WRITTEN_BY_ANOTHER_PROGRAM": _HEBREW,
            }
            return hebrew.get(name) or getattr(M if hasattr(M, name) else S, name)

    monkeypatch.setattr(element_details, "S", Hebrew())
    monkeypatch.setattr(element_details, "M", Hebrew())
    drawn: list[str] = []
    real_order = text_layout.visual_order

    def order(text: str) -> str:
        drawn.append(real_order(text))
        return drawn[-1]

    monkeypatch.setattr(text_layout, "visual_order", order)
    for name in ("main group", "group address"):
        for scale in (1.0, 2.0):
            panel.scaled(scale)
            drawn.clear()
            panel.show(element_of[name], 230.0)
            _check_room(panel, name)
            _check_words(panel, name)
            lines, _rect = panel.label(_HEBREW)
            # The sentence starts on the first line, each line drawn from right to left.
            assert len(lines) > 1 and lines[0].startswith("נכתב")
            assert drawn[-len(lines) :] == [line[::-1] for line in lines]
