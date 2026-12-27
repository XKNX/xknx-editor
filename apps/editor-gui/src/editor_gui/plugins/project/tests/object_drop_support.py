from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.widgets import group_objects_widgets
from xknxeditor.app.device import ComObject, Device

from ._tree_user import TreeUser, build_project

_TREE = "group addresses"
_TABLE = "group objects"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


class _User(TreeUser):
    """The user at a tree, with the group objects of Alpha in the table below it."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, files: Path, folder: Path, tree: str
    ) -> None:
        # Of each row by the number of its object, the place of its checkbox.
        self.boxes: dict[str, tuple[imgui.ImVec2, imgui.ImVec2]] = {}
        real = group_objects_widgets.checkbox

        def checkbox(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            self.boxes[label] = (imgui.get_item_rect_min(), imgui.get_item_rect_max())
            return result

        monkeypatch.setattr(group_objects_widgets, "checkbox", checkbox)
        super().__init__(monkeypatch, files, folder, tree, _TABLE)

    def panel(self, tree: str) -> Any:
        return self if tree == _TABLE else super().panel(tree)

    @property
    def table(self) -> Any:
        return self.plugin._configure_panel._group_objects_table

    @property
    def device(self) -> Device:
        device = self.project.find_device_by_node_id(self.id("Alpha"))
        assert device is not None
        return device

    def render(self) -> None:
        self.boxes.clear()
        self.table.render(
            self.device,
            self.device.get_visible_com_objects(),
            self.plugin._links_for_com_object,
            self.plugin._all_group_addresses,
        )

    # -- the table -----------------------------------------------------------------------------

    @property
    def objects(self) -> list[ComObject]:
        return self.device.get_visible_com_objects()

    def check(self, *objects: ComObject) -> None:
        self.table._selected = {co.id for co in objects}
        self.frames()

    @property
    def table_window(self) -> Any:
        """The window the table scrolls in."""
        return next(
            window
            for window in imgui.get_current_context().windows
            if "##group_objects" in window.name and window.active
        )

    def box(self, co: ComObject, flag: str = "") -> tuple[float, float]:
        """The middle of the checkbox of the row of ``co`` (or of its ``flag``)."""
        row = f"{self.device.node_id}_{co.id}"
        low, high = self.boxes[f"##{row}_{flag}" if flag else f"##sel_{row}"]
        return (low.x + high.x) / 2, (low.y + high.y) / 2

    def carry(self, name: str) -> None:
        """Take the row ``name`` of the tree with the mouse."""
        self._to(name)
        self.button(True)
        pos = imgui.get_io().mouse_pos
        self.point(pos.x + 12, pos.y + 4)

    def point(self, x: float, y: float) -> None:
        imgui.get_io().add_mouse_pos_event(x, y)
        self.frames(2)

    def hover(self, co: ComObject, x: float | None = None) -> None:
        """Move over the row of ``co``, at ``x`` in the table."""
        at, y = self.box(co)
        self.point(at if x is None else self.table_window.inner_rect.min.x + x, y)

    @property
    def lit(self) -> bool:
        """Whether the place under the pointer lights up as one that takes the drop."""
        return internal.is_drag_drop_payload_being_accepted()

    @property
    def not_allowed(self) -> bool:
        return imgui.get_mouse_cursor() == imgui.MouseCursor_.not_allowed

    def let_go(self) -> None:
        self.button(False)
        self.frames(3)

    def drop(self, name: str, co: ComObject) -> bool:
        """Drag the row ``name`` onto the row of ``co``; whether it was accepted."""
        self.carry(name)
        self.hover(co)
        lit = self.lit
        assert self.not_allowed is not lit
        self.let_go()
        return lit

    def links(self, *objects: ComObject) -> list[list[str]]:
        """The names of the group addresses of each object as linked, the sending one with "*"."""
        names = {ga.id: ga.name for ga in self.project.group_addresses}
        return [
            [
                names[link.group_address_id] + "*" * link.is_sending
                for link in sorted(
                    self.project.get_links_for_com_object(co.db_id or 0),
                    key=lambda link: link.id,
                )
            ]
            for co in objects
        ]

    def add_addresses(self, count: int) -> list[int]:
        """New group addresses, 2/1/10 "New 10" and on; their ids."""
        made = [
            self.project.create_group_address(f"2/1/{number}", f"New {number}")
            for number in range(10, 10 + count)
        ]
        return [ga_id for ga_id in made if ga_id is not None]

    def types(self) -> dict[str, str | None]:
        return {ga.name: ga.datapoint_type for ga in self.project.group_addresses}


def _user(
    monkeypatch: pytest.MonkeyPatch, files: Path, folder: Path, tree: str
) -> Iterator[_User]:
    from editor_gui.plugins.project.ui import paste_special
    from editor_gui.widgets.tests._tree_input import input_context

    paste_special._Clipboard.copied = None  # pyright: ignore[reportPrivateUsage]
    with input_context():
        made = _User(monkeypatch, files, folder, tree)
        try:
            yield made
        finally:
            made.project.close()


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_User]:
    for made in _user(monkeypatch, files, tmp_path, _TREE):
        for row in ("##gr1", "##gr2", "##gr3", "##gr4", "##gr5"):
            made.arrow(row)
        yield made


def _refuse_security(user: _User, *objects: ComObject) -> None:
    """These objects require KNX Secure, and their device is commissioned in the clear."""
    ids = {co.db_id for co in objects}
    user.project.com_object_requires_security = lambda db_id: db_id in ids  # type: ignore[method-assign]
