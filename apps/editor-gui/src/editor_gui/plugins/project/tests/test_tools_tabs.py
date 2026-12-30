"""The tabs of the Tools panel as a user goes through them, on a real project: what is chosen is
what is written to the file, moved in one undo step or compared."""

from __future__ import annotations

import csv
import io
import re
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools
from xknxeditor.app import csv_file, settings
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.tests.waiting import wait_until

from ._tree_user import TreeUser, build_project, tree_user


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


class Tools:
    """The user at the Tools panel. ``told`` is what the last frames said, ``path`` what the next
    file dialog is closed with ("": canceled)."""

    def __init__(
        self, user: TreeUser, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.user = user
        self.project = user.project
        self.folder = folder
        self.told: list[str] = []
        self.path = ""
        self.asked: list[str] = []
        self.opened: list[str] = []
        self.saved: list[str] = []

        def dialog(answer: Callable[[str], Any]) -> Callable[..., Any]:
            def ask(_title: str, default: str = "", *_args: Any) -> Any:
                self.asked.append(default)
                path = self.path
                return SimpleNamespace(
                    ready=lambda *_: True, result=lambda: answer(path)
                )

            return ask

        monkeypatch.setattr(file_dialogs, "save_file", dialog(str))
        monkeypatch.setattr(
            file_dialogs, "open_file", dialog(lambda path: [path] if path else [])
        )
        monkeypatch.setattr(
            file_dialogs, "saved", lambda path: self.saved.append(str(path))
        )
        monkeypatch.setattr(tools, "open_path", self.opened.append)
        monkeypatch.setattr(csv_file, "separator", lambda: ",")
        for name in ("text", "text_disabled", "text_colored", "text_wrapped"):
            self._listen(monkeypatch, name)

    def _listen(self, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        real: Any = getattr(imgui, name)

        def text(*args: Any) -> None:
            self.told.append(args[-1])
            real(*args)

        monkeypatch.setattr(imgui, name, text)

    def open(self, tab: str) -> None:
        self.user.panel("tools").open_tab(tab)
        self.user.frames(3)

    def tells(self) -> str:
        """What the panel says now."""
        self.user.frames()
        self.told.clear()
        self.user.frames()
        return "\n".join(self.told)

    def check(self, *names: str, prefix: str = "lb") -> None:
        for name in names:
            self.user.press(f"##{prefix}{self.user.id(name)}")

    def fields(self, *wanted: str) -> None:
        """Leave only the label fields ``wanted`` checked."""
        for field in tools.label_render.FIELD_IDS:
            if (field in tools.label_render.DEFAULT_FIELDS) != (field in wanted):
                self.user.press(f"##fld_{field}")

    def compared(self) -> str:
        """What the panel says once the comparison ended."""
        wait_until(
            lambda: S.BTN_CANCEL not in self.user.drawn,
            "the end of the comparison",
            step=self.user.frames,
        )
        return self.tells()


@pytest.fixture
def panel(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Tools]:
    # What the Labels tab remembers stays within one test.
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: config)
    with tree_user(monkeypatch, files, tmp_path, "tools") as user:
        yield Tools(user, tmp_path, monkeypatch)


def test_there_are_tabs_only_with_a_project(panel: Tools) -> None:
    keys = [tab.key for tab in panel.user.panel("tools").tabs()]
    assert keys == ["copy", "replace", "compare", "shift", "labels", "diff", "topology"]
    panel.project.close()
    assert panel.user.panel("tools").tabs() == []
    assert panel.tells() == S.TOOLS_NO_PROJECT


@pytest.mark.parametrize("tab", ["copy", "replace", "shift"])
def test_a_project_without_devices_says_so(panel: Tools, tab: str) -> None:
    for device in list(panel.project.devices):
        panel.project.remove_device(device.node_id)
    panel.open(tab)
    assert S.TOOLS_NO_DEVICES in panel.tells()


# -- Labels ------------------------------------------------------------------------------------


def test_labels_that_cannot_be_written_are_told(panel: Tools) -> None:
    panel.open("labels")
    panel.user.press(f"##lb{panel.project.devices[0].node_id}")
    panel.path = str(panel.folder / "missing" / "labels.csv")
    panel.user.press(S.TOOLS_LABELS_EXPORT)
    panel.user.frames(3)
    # Windows errors show the path with its backslashes escaped.
    assert repr(panel.path) in panel.tells()
    assert panel.saved == []


def test_the_checked_devices_and_fields_are_exported_as_csv(panel: Tools) -> None:
    project, alpha = panel.project, panel.user.id("Alpha")
    com_object = next(
        co.db_id for d in project.devices if d.node_id == alpha for co in d.com_objects
    )
    two = next(ga.id for ga in project.group_addresses if ga.name == "Two")
    assert com_object is not None
    project.link_com_object_to_ga(com_object, two, is_sending=True)
    project.set_device_commissioning(alpha, serial_number="AAgBAgME")
    panel.open("labels")
    # Checked in another order than the columns have.
    panel.check("Gamma", "Alpha", "Beta")
    panel.check("Beta")
    panel.fields("gas", "serial", "location", "name", "ia")
    panel.path = str(panel.folder / "list")
    panel.user.press(S.TOOLS_LABELS_EXPORT)
    panel.user.frames(2)

    written = panel.folder / "list.csv"
    rows = list(csv.reader(io.StringIO(written.read_text("utf-8-sig"))))
    names = S.TOOLS_LABEL_FIELDS
    building = project.get_space_tree()[0].name
    assert rows == [
        [names[field] for field in ("ia", "name", "location", "serial", "gas")],
        [
            "1.1.1",
            "Alpha",
            f"{building} / Ground / Kitchen",
            "0008:01020304",
            "1/1/2 Two",
        ],
        ["1.1.3", "Gamma", "", "", ""],
    ]
    assert panel.saved == [str(written)]
    # A table is not shown in the browser, as the pages to print are.
    assert panel.opened == []
    assert S.TOOLS_LABELS_DONE.format(path=written) in panel.tells()


def test_a_canceled_export_writes_nothing_and_can_be_repeated(panel: Tools) -> None:
    panel.open("labels")
    panel.check("Alpha")
    before = set(panel.folder.iterdir())
    panel.user.press(S.TOOLS_LABELS_EXPORT)
    assert panel.asked == ["labels.csv"]
    assert set(panel.folder.iterdir()) == before
    assert panel.saved == []
    panel.path = str(panel.folder / "labels.csv")
    panel.user.press(S.TOOLS_LABELS_EXPORT)
    assert panel.saved == [panel.path]


def test_an_export_needs_a_device_and_a_field(panel: Tools) -> None:
    panel.open("labels")
    panel.user.press(S.TOOLS_LABELS_EXPORT)
    panel.check("Alpha")
    panel.fields()
    assert S.TOOLS_LABELS_NO_FIELDS in panel.tells()
    panel.user.press(S.TOOLS_LABELS_EXPORT)
    assert panel.asked == []


def test_the_legend_is_a_page_opened_in_the_browser(panel: Tools) -> None:
    panel.open("labels")
    panel.check("Alpha")
    panel.fields("ia", "name")
    panel.user.press(S.TOOLS_LABELS_MODE_LEGEND)
    panel.path = str(panel.folder / "legend")
    panel.user.press(S.TOOLS_LABELS_EXPORT_HTML)
    page = panel.folder / "legend.html"
    assert panel.asked == ["labels.html"]
    cells = re.findall(r"<td[^>]*>(.*?)</td>", page.read_text("utf-8"))
    assert cells == ["1.1.1", "Alpha"]
    assert panel.saved == panel.opened == [str(page)]


@pytest.mark.parametrize(("columns", "pages"), [(None, 1), ("1", 3)])
def test_a_label_sheet_has_the_grid_asked_for(
    panel: Tools, columns: str | None, pages: int
) -> None:
    panel.open("labels")
    panel.check("Alpha", "Beta", "Gamma")
    panel.user.press(S.TOOLS_LABELS_MODE_SHEET)
    if columns is not None:
        panel.user.press(S.TOOLS_LABELS_SHEET_CUSTOM)
        panel.user.type(S.TOOLS_LABELS_GRID_COLS, columns)
        panel.user.type(S.TOOLS_LABELS_GRID_ROWS, "1")
    panel.path = str(panel.folder / "sheet.html")
    panel.user.press(S.TOOLS_LABELS_EXPORT_HTML)
    page = Path(panel.path).read_text("utf-8")
    assert page.count("<div class='sheet'>") == pages
    assert re.findall(r"<div class='ia'>(.*?)</div>", page) == [
        "1.1.1",
        "1.1.2",
        "1.1.3",
    ]


def _addresses_at(page: str) -> dict[tuple[str, str], str]:
    found = re.findall(r"left:([\d.]+)mm;top:([\d.]+)mm;.*?class='ia'>(.*?)<", page)
    return {(left, top): address for left, top, address in found}


def test_a_started_sheet_goes_on_at_the_label_chosen(panel: Tools) -> None:
    panel.open("labels")
    panel.check("Alpha", "Beta")
    panel.user.press(S.TOOLS_LABELS_MODE_SHEET)
    assert _place(1, 1, 1, 65) in panel.tells()
    panel.user.type(S.TOOLS_LABELS_FIRST, "10")
    assert _place(2, 5, 10, 65) in panel.tells()
    # Not saved: nothing was printed.
    panel.path = ""
    panel.user.press(S.TOOLS_LABELS_EXPORT_HTML)
    assert _place(2, 5, 10, 65) in panel.tells()
    panel.path = str(panel.folder / "sheet.html")
    panel.user.press(S.TOOLS_LABELS_EXPORT_HTML)
    assert _addresses_at(Path(panel.path).read_text("utf-8")) == {
        ("167.15", "31.9"): "1.1.1",
        ("4.75", "53.1"): "1.1.2",
    }
    # The next sheet can be a full one.
    assert _place(1, 1, 1, 65) in panel.tells()


def _place(row: int, column: int, number: int, last: int) -> str:
    return S.TOOLS_LABELS_FIRST_PLACE.format(
        row=row, column=column, number=number, last=last
    )


def test_the_first_label_is_one_of_the_sheet(panel: Tools) -> None:
    panel.open("labels")
    panel.user.press(S.TOOLS_LABELS_MODE_SHEET)
    panel.user.type(S.TOOLS_LABELS_FIRST, "66")
    assert _place(13, 5, 65, 65) in panel.tells()
    panel.user.type(S.TOOLS_LABELS_FIRST, "-2")
    assert _place(1, 1, 1, 65) in panel.tells()
    # A smaller sheet (3 x 8) does not have the label chosen before.
    panel.user.type(S.TOOLS_LABELS_FIRST, "40")
    panel.user.press(S.TOOLS_LABELS_SHEET_CUSTOM)
    assert _place(8, 3, 24, 24) in panel.tells()
    panel.check("Alpha")
    panel.path = str(panel.folder / "sheet.html")
    panel.user.press(S.TOOLS_LABELS_EXPORT_HTML)
    page = Path(panel.path).read_text("utf-8")
    assert _addresses_at(page) == {("139.2", "250.2"): "1.1.1"}


def test_the_legend_does_not_use_up_a_sheet(panel: Tools) -> None:
    panel.open("labels")
    panel.check("Alpha")
    panel.user.press(S.TOOLS_LABELS_MODE_SHEET)
    panel.user.type(S.TOOLS_LABELS_FIRST, "4")
    panel.user.press(S.TOOLS_LABELS_MODE_LEGEND)
    panel.path = str(panel.folder / "legend.html")
    panel.user.press(S.TOOLS_LABELS_EXPORT_HTML)
    assert panel.saved == [panel.path]
    panel.user.press(S.TOOLS_LABELS_MODE_SHEET)
    assert _place(1, 4, 4, 65) in panel.tells()


def test_the_settings_of_the_labels_are_there_after_a_restart(
    panel: Tools, files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved: list[dict[str, Any]] = []
    real = settings.save_settings

    def save(name: str, data: dict[str, Any]) -> bool:
        if name == "labels":
            saved.append(data)
        return real(name, data)

    monkeypatch.setattr(settings, "save_settings", save)
    panel.open("labels")
    panel.user.press(S.TOOLS_LABELS_MODE_SHEET)
    saved.clear()
    panel.user.press(S.TOOLS_LABELS_SHEET_CUSTOM)
    # Only what was changed is written, and once: the measures are shown now, not changed.
    assert len(saved) == 1
    panel.fields("ia", "gas")
    panel.user.type(S.TOOLS_LABELS_GRID_COLS, "4")
    panel.user.type(S.TOOLS_LABELS_GRID_ROWS, "9")
    panel.user.type(S.TOOLS_LABELS_FIRST, "7")
    # As a field gives back what was typed as 48.7.
    panel.user.panel("tools")._label_grid.label_w_mm = 48.70000076293945
    panel.user.frames()
    assert saved[-1]["label_w_mm"] == 48.7
    written = len(saved)
    panel.user.frames(5)
    assert len(saved) == written

    folder = panel.folder / "again"
    folder.mkdir()
    with tree_user(monkeypatch, files, folder, "tools") as user:
        again = Tools(user, folder, monkeypatch)
        again.open("labels")
        # The first label belongs to the sheet that was in the printer.
        assert _place(1, 1, 1, 36) in again.tells()
        again.check("Alpha")
        again.path = str(folder / "sheet.html")
        user.press(S.TOOLS_LABELS_EXPORT_HTML)
        page = Path(again.path).read_text("utf-8")
    assert "width:48.7mm;height:33.9mm" in page
    assert _addresses_at(page) == {("7.2", "12.9"): "1.1.1"}
    assert user.panel("tools")._label_fields == {"ia", "gas"}


# -- Shift Addresses ---------------------------------------------------------------------------


def test_checked_devices_move_in_one_undo_step(panel: Tools) -> None:
    panel.open("shift")
    before, steps = panel.user.devices(), panel.user.steps()
    panel.check("Beta", "Gamma", prefix="sh")
    panel.user.press(S.TOOLS_SHIFT_RUN)
    assert panel.user.devices() == before | {"Beta": "1.1.3", "Gamma": "1.1.4"}
    assert panel.user.steps() == steps + 1
    assert M.TOOLS_SHIFT_DONE(2).format(count=2) in panel.tells()
    # They are no longer checked: a second click moves nothing.
    panel.user.press(S.TOOLS_SHIFT_RUN)
    assert panel.user.steps() == steps + 1
    panel.project.undo()
    assert panel.user.devices() == before


def test_group_addresses_are_moved_after_choosing_them(panel: Tools) -> None:
    panel.open("shift")
    panel.user.press(S.TOOLS_SHIFT_MODE_GA)
    two = next(ga.id for ga in panel.project.group_addresses if ga.name == "Two")
    steps = panel.user.steps()
    panel.user.press(f"##shga{two}")
    panel.user.press(S.TOOLS_SHIFT_GA_RUN)
    assert {ga.name: ga.address for ga in panel.project.group_addresses} == {
        "One": "1/1/1",
        "Two": "1/1/3",
        "Three": "1/2/1",
        "Four": "2/1/1",
    }
    assert panel.user.steps() == steps + 1
    # Back to the devices, of which none is checked.
    panel.user.press(S.TOOLS_SHIFT_MODE_IA)
    panel.user.press(S.TOOLS_SHIFT_RUN)
    assert panel.user.steps() == steps + 1


def test_no_group_addresses_to_shift(panel: Tools) -> None:
    for ga in list(panel.project.group_addresses):
        panel.project.remove_group_address(ga.id)
    panel.open("shift")
    panel.user.press(S.TOOLS_SHIFT_MODE_GA)
    assert S.TOOLS_SHIFT_NO_GAS in panel.tells()


# -- Project Diff ------------------------------------------------------------------------------


def test_the_chosen_project_is_compared(panel: Tools, files: Path) -> None:
    other = panel.folder / "other.xknx"
    shutil.copy(files / "p.xknx", other)
    panel.project.set_device_name(panel.user.id("Alpha"), "Alpha", "Renamed")
    steps = panel.user.steps()
    panel.open("diff")
    # Canceled first: nothing is compared.
    panel.user.press(S.TOOLS_DIFF_PICK)
    assert S.TOOLS_DIFF_COMPARED_WITH.format(name="") not in panel.compared()
    panel.path = str(other)
    panel.user.press(S.TOOLS_DIFF_PICK)
    told = panel.compared()
    assert S.TOOLS_DIFF_COMPARED_WITH.format(name="other.xknx") in told
    assert S.TOOLS_DIFF_COUNT(1).format(count=1) in told
    assert (
        S.TOOLS_DIFF_VALUES.format(
            field=S.TOOLS_DIFF_FIELD["name"],
            current="Renamed",
            other="Alpha",
            name="other.xknx",
        )
        in told
    )
    assert panel.user.steps() == steps


def test_a_file_that_is_no_project_is_told(panel: Tools) -> None:
    broken = panel.folder / "broken.knxproj"
    broken.write_bytes(b"no archive")
    panel.open("diff")
    panel.path = str(broken)
    panel.user.press(S.TOOLS_DIFF_PICK)
    told = panel.compared()
    assert S.TOOLS_DIFF_COMPARED_WITH.format(name="broken.knxproj") in told
    assert S.TOOLS_DIFF_IDENTICAL not in told
    assert told.splitlines()[-1] != S.TOOLS_DIFF_COMPARED_WITH.format(
        name="broken.knxproj"
    )


def test_a_protected_project_is_compared_with_its_password(panel: Tools) -> None:
    project = panel.project
    protected = panel.folder / "protected.xknx"
    project.set_project_password("right")
    project.copy_to(protected)
    project.set_project_password(None)
    panel.open("diff")
    panel.path = str(protected)
    panel.user.press(S.TOOLS_DIFF_PICK)
    assert S.TOOLS_DIFF_PASSWORD_PROMPT in panel.compared()
    panel.user.type("##diff_password", "wrong")
    told = panel.compared()
    assert M.TOOLS_DIFF_WRONG_PASSWORD in told
    assert S.TOOLS_DIFF_PASSWORD_PROMPT in told
    panel.user.type("##diff_password", "right")
    told = panel.compared()
    assert S.TOOLS_DIFF_PASSWORD_PROMPT not in told
    assert S.TOOLS_DIFF_IDENTICAL in told
