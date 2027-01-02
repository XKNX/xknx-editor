"""The Group Addresses tree and the window for linking show a group with the same text, also Free
style ranges that have the same name or none."""

from __future__ import annotations

from pathlib import Path

import pytest

from editor_gui.widgets.tests._tree_input import input_context
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle

from .device_config_copy_paste_support import _add, _fixture
from .object_drop_support import _User


def _build(folder: Path, style: GroupAddressStyle) -> None:
    """A project with the device Alpha and groups in ``style``."""
    folder.mkdir()
    catalog = CatalogService(folder / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    project.new(folder / "p.xknx", group_address_style=style)
    _add(project, catalog, "Alpha")
    if style is GroupAddressStyle.FREE:
        for name, first, last in (("R1", 1, 100), ("R1", 101, 200), ("", 201, 300)):
            assert project.create_free_group_range(None, name, first, last) is not None
    else:
        main = project.create_group_range(None, "Lights", 1)
        assert main is not None
        if style is GroupAddressStyle.THREE_LEVEL:
            assert project.create_group_range(main, "Ground", 2) is not None
    project.close()


@pytest.mark.parametrize(
    ("style", "expected"),
    [
        (GroupAddressStyle.FREE, ["1-100  R1", "101-200  R1", "201-300  [{id}]"]),
        (GroupAddressStyle.TWO_LEVEL, ["1  Lights"]),
        (GroupAddressStyle.THREE_LEVEL, ["1  Lights", "1/2  Ground"]),
    ],
)
def test_tree_and_link_window_show_the_same_groups(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    style: GroupAddressStyle,
    expected: list[str],
) -> None:
    files, folder = tmp_path / "files", tmp_path / "opened"
    _build(files, style)
    folder.mkdir()
    with input_context():
        user = _User(monkeypatch, files, folder, "group addresses")
        try:
            tree = user.project.get_group_range_tree()
            user.frames(3)
            if tree[0].children:
                user.arrow(f"###gr{tree[0].id}")
            user.press(f"##add{user.objects[0].db_id}")
            if tree[0].children:
                user.arrow(f"##grpick{tree[0].id}")
            user.frames(3)

            def shown(branch: str) -> list[str]:
                return [
                    label.split("##")[0]
                    for label in user.drawn
                    if f"#{branch}" in label
                ]

            assert shown("grpick") == [text.format(id=tree[-1].id) for text in expected]
            in_tree = [
                label.split("##")[0]
                for label in user.drawn
                if label.rsplit("#", 1)[-1].removeprefix("gr").isdigit()
            ]
            assert in_tree == shown("grpick")
        finally:
            user.project.close()
