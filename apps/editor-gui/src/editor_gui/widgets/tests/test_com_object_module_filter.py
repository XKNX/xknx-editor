"""Drive the real table through ImGui input; observe rendered rows and public callbacks."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.widgets.group_objects_widgets import GroupLink, GroupObjectsTable
from xknxeditor.app.device import Device
from xknxeditor.prod import load


@pytest.fixture
def device() -> Device:
    path = (
        Path(__file__).parents[6]
        / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
    )
    app = next(iter(load(path.read_bytes()).applications.values()))
    return Device(1, "Gira", app, "1.1.1")


class TableUI:
    def __init__(self, device: Device, monkeypatch: pytest.MonkeyPatch) -> None:
        self.device = device
        self.width = 950
        self.popup_height = 0.0
        self.preview = ""
        self.values: dict[str, Any] = {}
        self.disabled: dict[str, bool] = {}
        self.backgrounds: dict[str, tuple[float, float, float, float]] = {}
        self.rects: dict[str, tuple[float, float]] = {}
        self.texts: list[str] = []
        self.created: list[list[int]] = []
        self.links: dict[int, list[GroupLink]] = {}
        self.table = GroupObjectsTable(
            set_flag=lambda *_: None,
            on_link=lambda *_: None,
            on_unlink=lambda *_: None,
            on_auto_create_gas=lambda _device, objects, _start, _template: (
                self.created.append([co.number for co in objects])
            ),
        )
        for name in (
            "button",
            "checkbox",
            "begin_combo",
            "selectable",
            "input_text_with_hint",
        ):
            original = getattr(imgui, name)

            def record(
                label: str, *args: Any, _original: Any = original, **kwargs: Any
            ) -> Any:
                color = imgui.get_style().color_(imgui.Col_.frame_bg)
                self.backgrounds[label] = (color.x, color.y, color.z, color.w)
                result = _original(label, *args, **kwargs)
                if args:
                    self.values[label] = args[0]
                self.disabled[label] = bool(
                    imgui.get_current_context().current_item_flags
                    & imgui.ItemFlags_.disabled
                )
                if label == "##module_filter":
                    self.preview = args[0]
                    if result:
                        self.popup_height = imgui.get_window_size().y
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                self.rects[label] = ((low.x + high.x) / 2, (low.y + high.y) / 2)
                return result

            monkeypatch.setattr(imgui, name, record)
        text = imgui.text

        def record_text(value: str) -> None:
            self.texts.append(value)
            text(value)

        monkeypatch.setattr(imgui, "text", record_text)
        self._record_text("text_disabled", monkeypatch)
        self._record_text("text_wrapped", monkeypatch)

    def _record_text(self, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
        original = getattr(imgui, name)

        def record(value: str) -> None:
            self.texts.append(value)
            original(value)

        monkeypatch.setattr(imgui, name, record)

    def frame(self) -> None:
        self.texts.clear()
        self.rects.clear()
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(self.width, 650))
        imgui.begin("Objects", None, imgui.WindowFlags_.no_title_bar)
        self.table.render(
            self.device,
            self.device.get_visible_com_objects(),
            lambda db_id: self.links.get(db_id, []),
            lambda: [],
        )
        imgui.end()
        imgui.render()

    def click(self, label: str) -> None:
        assert label in self.rects, (
            f"Control missing: {label}; available: {list(self.rects)}"
        )
        io = imgui.get_io()
        io.add_mouse_pos_event(*self.rects[label])
        self.frame()
        io.add_mouse_button_event(0, True)
        self.frame()
        io.add_mouse_button_event(0, False)
        # A dialog the click opens shows once its size settled.
        for _ in range(4):
            self.frame()

    def click_at(self, x: float, y: float) -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(x, y)
        self.frame()
        io.add_mouse_button_event(0, True)
        self.frame()
        io.add_mouse_button_event(0, False)
        self.frame()
        self.frame()

    def checked(self, label: str) -> bool:
        assert label in self.rects, f"Checkbox missing: {label}"
        return bool(self.values[label])

    def search(self, text: str) -> None:
        """Replace the text of the search field above the table."""
        if "####object_search_clear" in self.rects and self.table._object_search:
            self.click("####object_search_clear")
        self.click("##object_search")
        imgui.get_io().add_input_characters_utf8(text)
        # The list follows in the frame after the one that takes the text.
        self.frame()
        self.frame()

    def show_links(self, choice: str) -> None:
        """Choose in the drop-down beside the search."""
        self.click("##link_filter")
        self.click(choice)
        self.frame()

    def link(self, number: int) -> None:
        self.links[number] = [(number, 1, "1/2/3  Kitchen", True)]

    def close_combo(self) -> None:
        io = imgui.get_io()
        io.add_key_event(imgui.Key.escape, True)
        self.frame()
        io.add_key_event(imgui.Key.escape, False)
        self.frame()

    def numbers(self) -> list[int]:
        return [
            co.number
            for co in self.device.get_visible_com_objects()
            if any(text.startswith(co.name) for text in self.texts)
        ]


@pytest.fixture
def ui(device: Device, monkeypatch: pytest.MonkeyPatch) -> Iterator[TableUI]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    table = TableUI(device, monkeypatch)
    table.frame()
    table.frame()
    yield table
    imgui.destroy_context(context)


def test_every_module_is_checked_at_first_and_unchecking_hides_its_objects(
    ui: TableUI,
) -> None:
    assert ui.numbers() == [254, 253, 262, 261]
    assert ui.preview == "All Modules Selected"
    ui.click("##module_filter")
    assert ui.popup_height < 180
    assert ui.checked("Channel 1 (...)")
    assert ui.checked("Channel 2 (...)")
    ui.click("Channel 2 (...)")
    ui.close_combo()
    assert ui.numbers() == [254, 253]
    assert ui.preview == "1 Module Selected"
    ui.click("##module_filter")
    ui.click("Channel 1 (...)")
    ui.close_combo()
    assert ui.numbers() == []
    assert ui.preview == "No Modules Selected"
    ui.click("##module_filter")
    ui.click("Channel 2 (...)")
    ui.click("Channel 1 (...)")
    ui.close_combo()
    # Every module checked again: no filter, as at first.
    assert ui.numbers() == [254, 253, 262, 261]
    assert ui.table._module_ids is None
    assert ui.preview == "All Modules Selected"


def test_all_and_none_check_and_uncheck_every_module_and_the_list_follows(
    ui: TableUI,
) -> None:
    """The buttons beside the search check every module, or none; the objects follow at once.
    No "All modules" entry is left in the list."""
    ui.click("##module_filter")
    assert "All Modules" not in ui.rects
    # Each button only while it changes something.
    assert ui.disabled["All##modules_all"]
    assert not ui.disabled["None##modules_none"]
    ui.click("None##modules_none")
    assert ui.disabled["None##modules_none"]
    assert not ui.disabled["All##modules_all"]
    assert not ui.checked("Channel 1 (...)")
    assert not ui.checked("Channel 2 (...)")
    assert ui.numbers() == []
    assert ui.preview == "No Modules Selected"
    ui.click("Channel 1 (...)")
    assert ui.numbers() == [254, 253]
    assert not ui.disabled["None##modules_none"]
    ui.click("All##modules_all")
    assert ui.disabled["All##modules_all"]
    assert ui.checked("Channel 1 (...)")
    assert ui.checked("Channel 2 (...)")
    assert ui.numbers() == [254, 253, 262, 261]
    assert ui.preview == "All Modules Selected"


def test_count_of_checked_modules_uses_the_plural_form(ui: TableUI) -> None:
    from xknxeditor.prod.application import parse_application_xml

    fixture = (
        Path(__file__).parents[6]
        / "packages/prod/tests/fixtures/object_tree_application.xml"
    )
    app = parse_application_xml(fixture.read_bytes(), "M-00FA")[0]
    ui.device = Device(2, "Tree", app, "1.2.10")
    ui.frame()
    ui.click("##module_filter")
    ui.click("None##modules_none")
    ui.click("Status")
    ui.click("Channel A")
    assert ui.preview == "2 Modules Selected"


def test_module_filter_has_no_external_label(ui: TableUI) -> None:
    assert "Modules" not in ui.rects
    assert "##module_filter" in ui.rects


def test_closed_module_filter_uses_field_background_without_changing_other_combos(
    ui: TableUI,
) -> None:
    from editor_gui.widgets.combo import begin_combo

    style = imgui.get_style()
    style.set_color_(imgui.Col_.frame_bg, imgui.ImVec4(1, 1, 1, 1))
    style.set_color_(imgui.Col_.text, imgui.ImVec4(0.1, 0.1, 0.1, 1))
    ui.frame()
    assert ui.backgrounds["##module_filter"] == pytest.approx((1, 1, 1, 1))
    imgui.new_frame()
    imgui.begin("Reference")
    if begin_combo("Other dropdown", "Choice"):
        imgui.end_combo()
    imgui.end()
    imgui.render()
    assert ui.backgrounds["Other dropdown"] == pytest.approx(
        (0.9424, 0.9424, 0.9424, 1)
    )
    color = style.color_(imgui.Col_.frame_bg)
    assert (color.x, color.y, color.z, color.w) == pytest.approx((1, 1, 1, 1))


@pytest.mark.parametrize("screen_height", [1000, 400])
def test_long_module_list_uses_more_room_but_at_most_sixty_percent(
    ui: TableUI, screen_height: int
) -> None:
    from xml.etree import ElementTree as ET

    from xknxeditor.prod.application import parse_application_xml

    fixture = (
        Path(__file__).parents[6]
        / "packages/prod/tests/fixtures/object_tree_application.xml"
    )
    root = ET.fromstring(fixture.read_bytes())
    dynamic = root.find(".//{*}Dynamic")
    assert dynamic is not None
    namespace = dynamic.tag.removesuffix("Dynamic")
    ET.register_namespace("", namespace[1:-1])
    dynamic.clear()
    for index in range(30):
        channel = ET.SubElement(
            dynamic,
            f"{namespace}Channel",
            {
                "Id": f"M-00FA_A-0005-01-0000_CH-{index}",
                "Text": f"Module {index}",
                "Name": f"Module {index}",
                "Number": str(index),
            },
        )
        ET.SubElement(
            channel,
            f"{namespace}ComObjectRefRef",
            {
                "RefId": "M-00FA_A-0005-01-0000_O-2_R-2",
            },
        )
    app = parse_application_xml(ET.tostring(root), "M-00FA")[0]
    ui.device = Device(2, "Many modules", app, "1.2.10")
    imgui.get_io().display_size = imgui.ImVec2(1000, screen_height)
    ui.frame()
    ui.frame()
    ui.click("##module_filter")
    assert min(300, screen_height * 0.5) < ui.popup_height <= screen_height * 0.6


def test_nested_modules_are_indented_and_selectable(ui: TableUI) -> None:
    from xknxeditor.prod.application import parse_application_xml

    fixture = (
        Path(__file__).parents[6]
        / "packages/prod/tests/fixtures/object_tree_application.xml"
    )
    app = parse_application_xml(fixture.read_bytes(), "M-00FA")[0]
    ui.device = Device(2, "Tree", app, "1.2.10")
    ui.frame()
    ui.click("##module_filter")
    assert ui.rects["Status"][0] > ui.rects["Channel A"][0]
    ui.click("None##modules_none")
    ui.click("Status")
    ui.close_combo()
    assert ui.numbers() == [3]
    ui.click("##module_filter")
    ui.click("Channel A")
    ui.close_combo()
    assert ui.numbers() == [6, 2, 3]


def test_hidden_selection_does_not_return_and_device_switch_clears_selection(
    ui: TableUI,
) -> None:
    ui.click("##objects_all")
    ui.click("##module_filter")
    ui.click("Channel 1 (...)")
    # The list stays open while modules are checked: a click below it closes it.
    ui.click_at(ui.width - 10, 640)
    ui.click("Create Group Addresses (2)")
    ui.click("Create Group Addresses (2)")
    assert ui.created == [[262, 261]]
    ui.click("##objects_all")
    ui.device = Device(2, "Other", ui.device.app, "1.1.2")
    ui.frame()
    assert "Create Group Addresses (0)" in ui.rects


@pytest.mark.parametrize("width", [950, 340])
def test_search_and_device_switch_work_on_wide_and_narrow_panels(
    ui: TableUI, width: int
) -> None:
    ui.width = width
    ui.frame()
    ui.click("##module_filter")
    ui.click("##module_search")
    imgui.get_io().add_input_characters_utf8("CHANNEL 2")
    ui.frame()
    assert "Channel 1 (...)" not in ui.rects
    assert "Channel 2 (...)" in ui.rects
    ui.click("Channel 2 (...)")
    ui.close_combo()
    assert ui.numbers() == [254, 253]
    ui.device = Device(2, "Other", ui.device.app, "1.1.2")
    ui.frame()
    assert ui.numbers() == [254, 253, 262, 261]
    ui.click("##module_filter")
    assert "Channel 1 (...)" in ui.rects
    assert "Channel 2 (...)" in ui.rects


def test_header_checkbox_checks_every_listed_object_or_none(ui: TableUI) -> None:
    """The checkbox before "#" replaces the All/None buttons above the table."""
    assert "All" not in ui.rects
    assert "None" not in ui.rects
    assert not ui.checked("##objects_all")
    ui.click("##objects_all")
    assert ui.checked("##objects_all")
    assert "Create Group Addresses (4)" in ui.rects
    ui.click("##sel_1_" + ui.device.get_visible_com_objects()[0].id)
    # One object unchecked: the header is unchecked too, and checks all again.
    assert not ui.checked("##objects_all")
    ui.click("##objects_all")
    assert "Create Group Addresses (4)" in ui.rects
    ui.click("##objects_all")
    assert "Create Group Addresses (0)" in ui.rects


def test_search_shows_only_the_objects_with_the_text_in_a_column(ui: TableUI) -> None:
    objects = {co.number: co for co in ui.device.get_visible_com_objects()}
    objects[253].description = "Hall light"
    objects[262].db_id = 7
    ui.links = {7: [(1, 2, "1/2/3  Kitchen", True)]}
    # The number, the description, and a linked group address by its address and its name.
    for text, expected in (
        ("261", [261]),
        ("HALL", [253]),
        ("1/2/3", [262]),
        ("kitchen", [262]),
        # Several words in any order, also when some are in a group address.
        ("light hall", [253]),
        ("262 kitchen", [262]),
        ("KITCHEN 262", [262]),
        ("hall kitchen", []),
        ("no such text", []),
    ):
        ui.search(text)
        assert ui.numbers() == expected, text
    ui.click("####object_search_clear")
    assert ui.numbers() == [254, 253, 262, 261]


def test_search_combines_with_the_module_filter(ui: TableUI) -> None:
    ui.click("##module_filter")
    ui.click("Channel 2 (...)")
    ui.click_at(ui.width - 10, 640)
    ui.search("26")
    assert ui.numbers() == []
    ui.search("25")
    assert ui.numbers() == [254, 253]


def test_bulk_actions_use_only_the_found_objects(ui: TableUI) -> None:
    ui.click("##objects_all")
    assert "Create Group Addresses (4)" in ui.rects
    ui.search("261")
    assert "Create Group Addresses (1)" in ui.rects
    # What the search hid is not checked again when it shows again.
    ui.click("####object_search_clear")
    assert "Create Group Addresses (1)" in ui.rects
    ui.click("Create Group Addresses (1)")
    ui.click("Create Group Addresses (1)")
    assert ui.created == [[261]]


def test_another_device_starts_without_the_search(ui: TableUI) -> None:
    ui.search("261")
    ui.device = Device(2, "Other", ui.device.app, "1.1.2")
    ui.frame()
    assert ui.numbers() == [254, 253, 262, 261]


ALL, LINKED, WITHOUT_LINK = "All##0", "Linked##1", "Without link##2"


@pytest.fixture
def linked(ui: TableUI) -> TableUI:
    """The objects 254, 253, 262 and 261; only 262 has a link."""
    for co in ui.device.get_visible_com_objects():
        co.db_id = co.number
    ui.link(262)
    ui.frame()
    return ui


def test_the_choice_shows_the_objects_with_or_without_a_link(linked: TableUI) -> None:
    assert linked.numbers() == [254, 253, 262, 261]
    assert "Shown: 4/4" in linked.texts
    linked.show_links(LINKED)
    assert linked.numbers() == [262]
    assert "Shown: 1/4" in linked.texts
    linked.show_links(WITHOUT_LINK)
    assert linked.numbers() == [254, 253, 261]
    assert "Shown: 3/4" in linked.texts
    linked.show_links(ALL)
    assert linked.numbers() == [254, 253, 262, 261]


def test_the_choice_combines_with_the_search_and_the_module_filter(
    linked: TableUI,
) -> None:
    linked.show_links(WITHOUT_LINK)
    linked.search("26")
    assert linked.numbers() == [261]
    assert "Shown: 1/4" in linked.texts
    linked.click("####object_search_clear")
    linked.click("##module_filter")
    linked.click("Channel 1 (...)")
    linked.click_at(linked.width - 10, 640)
    assert linked.numbers() == [261]
    linked.search("25")
    assert linked.numbers() == []
    assert "Shown: 0/4" in linked.texts


def test_an_object_linked_meanwhile_stays_until_the_choice_changes(
    linked: TableUI,
) -> None:
    linked.show_links(WITHOUT_LINK)
    linked.link(253)
    linked.frame()
    assert linked.numbers() == [254, 253, 261]
    # Also after a search that hid it.
    linked.search("261")
    linked.click("####object_search_clear")
    assert linked.numbers() == [254, 253, 261]
    linked.show_links(LINKED)
    assert linked.numbers() == [253, 262]
    # The same the other way round.
    linked.links.clear()
    linked.frame()
    assert linked.numbers() == [253, 262]
    linked.show_links(WITHOUT_LINK)
    assert linked.numbers() == [254, 253, 262, 261]


def test_another_device_starts_with_all_objects(linked: TableUI) -> None:
    linked.show_links(LINKED)
    first = linked.device
    linked.device = Device(2, "Other", first.app, "1.1.2")
    linked.frame()
    assert linked.numbers() == [254, 253, 262, 261]
    linked.device = first
    linked.frame()
    assert linked.numbers() == [254, 253, 262, 261]


def test_only_the_objects_shown_are_checked_and_get_addresses(linked: TableUI) -> None:
    linked.click("##objects_all")
    linked.show_links(WITHOUT_LINK)
    # The one that is hidden now is not checked any more, also when it shows again.
    assert "Create Group Addresses (3)" in linked.rects
    linked.show_links(ALL)
    assert "Create Group Addresses (3)" in linked.rects
    linked.show_links(LINKED)
    linked.click("##objects_all")
    linked.click("Create Group Addresses (1)")
    linked.click("Create Group Addresses (1)")
    assert linked.created == [[262]]


def test_only_the_objects_shown_are_copied_and_pasted_onto(linked: TableUI) -> None:
    pasted: list[int] = []

    def paste(db_id: int, *_args: Any) -> bool:
        pasted.append(db_id)
        return True

    linked.table._on_paste_links = paste
    linked.click("##objects_all")
    linked.show_links(LINKED)
    linked.click("Copy Links (1)")
    assert [len(c.links) for c in linked.table._link_clipboard] == [1]
    linked.table._link_clipboard *= 4
    linked.show_links(WITHOUT_LINK)
    linked.click("##objects_all")
    linked.click("Paste Links (3)")
    assert pasted == [254, 253, 261]


def test_it_tells_which_objects_health_does_not_count(linked: TableUI) -> None:
    def notes() -> list[str]:
        return [text for text in linked.texts if "Health" in text]

    objects = {co.number: co for co in linked.device.get_visible_com_objects()}
    for co in objects.values():
        co.flags.communication = True
    linked.show_links(WITHOUT_LINK)
    assert notes() == []
    objects[254].flags.communication = objects[262].flags.communication = False
    linked.frame()
    one = "1 of them has the flag “Communication” off, so Health does not count it."
    assert notes() == [one]
    objects[253].flags.communication = False
    linked.frame()
    several = (
        "2 of them have the flag “Communication” off, so Health does not count them."
    )
    assert notes() == [several]
    # One that is linked now is none without a link, though it is still shown.
    linked.link(253)
    linked.frame()
    assert notes() == [one]
    linked.show_links(ALL)
    assert notes() == []


@pytest.mark.parametrize(("width", "beside"), [(950, True), (340, False)])
def test_the_choice_is_beside_the_search_where_there_is_room(
    linked: TableUI, width: int, beside: bool
) -> None:
    linked.width = width
    linked.frame()
    linked.frame()
    search, choice = linked.rects["##object_search"], linked.rects["##link_filter"]
    assert (abs(search[1] - choice[1]) < 1) == beside
    assert choice[0] < width
    linked.show_links(LINKED)
    assert linked.numbers() == [262]
