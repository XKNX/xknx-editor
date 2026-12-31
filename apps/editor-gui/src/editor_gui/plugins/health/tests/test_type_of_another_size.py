"""An edit of the data type of group addresses tells once which linked group objects it does not fit,
with the words of Health, and MCP returns the same."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _data
from fastmcp import Client

from editor_gui.plugins.health.tests.editor_support import Editor, editor
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.group_address_import_support import _import
from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.health.service import CHECK_SIZE_MISMATCH

# pyright: reportPrivateUsage=false

__all__ = ["editor"]


def _one_bit(e: Editor) -> ComObject:
    return next(
        co
        for co in e.button().get_visible_com_objects()
        if co.object_size == "1 Bit" and co.flags.communication
    )


def _linked(e: Editor, count: int = 1) -> tuple[ComObject, list[int]]:
    """Group addresses of the type 1.001 linked to one group object of 1 bit; what linking them
    told is taken."""
    co = _one_bit(e)
    ids = [e.group_address(f"1/1/{n}") for n in range(1, count + 1)]
    for ga in ids:
        e.link(co, ga)
    e.project.take_notices()
    return co, ids


def _told(e: Editor) -> list[str]:
    taken = e.project.take_notices()
    assert {level for level, _ in taken} <= {"warning"}
    return [text for _, text in taken]


def _health(e: Editor) -> list[str]:
    return [finding.message for finding in e.found(CHECK_SIZE_MISMATCH)]


def _in_details(e: Editor, ids: Sequence[int], dpt: str) -> None:
    for ga in ids:
        assert e.project.set_element_dpt(ga, dpt) is None


def _in_menu(e: Editor, ids: Sequence[int], dpt: str) -> None:
    assert e.project.set_group_addresses_dpt(ids, dpt) is None


_EDITS = pytest.mark.parametrize("edit", [_in_details, _in_menu])
type _Edit = Callable[[Editor, Sequence[int], str], None]


@_EDITS
def test_the_message_is_what_health_finds(editor: Editor, edit: _Edit) -> None:
    co, ids = _linked(editor, 2)
    edit(editor, ids, "9.001")
    (text,) = _told(editor)
    assert text.splitlines() == _health(editor)
    for line, address in zip(text.splitlines(), ("1/1/1", "1/1/2"), strict=True):
        for part in (address, f"{co.number} {co.name}", "1 Bit", "9.001", "2 Bytes"):
            assert part in line
    # The edit is made, and told once.
    assert {ga.datapoint_type for ga in editor.project.group_addresses} == {"DPST-9-1"}
    assert _told(editor) == []


@_EDITS
def test_many_addresses_are_one_message_that_counts_the_rest(
    editor: Editor, edit: _Edit
) -> None:
    _, ids = _linked(editor, 20)
    edit(editor, ids, "9.001")
    (text,) = _told(editor)
    lines = text.splitlines()
    assert lines[:-1] == _health(editor)[:5]
    assert lines[-1] == S.GA_IMPORT_MORE.format(count=15)


@_EDITS
@pytest.mark.parametrize(
    "dpt",
    [
        "1.002",  # another subtype
        "DPT-1",
        "",  # taken away
        "24.001",  # of variable length
        "DPT-9999",  # unknown
    ],
)
def test_no_message_where_nothing_is_known_to_be_wrong(
    editor: Editor, edit: _Edit, dpt: str
) -> None:
    _, ids = _linked(editor, 2)
    edit(editor, ids, dpt)
    assert _told(editor) == _health(editor) == []


@_EDITS
def test_no_message_for_a_hidden_object(
    editor: Editor, edit: _Edit, monkeypatch: pytest.MonkeyPatch
) -> None:
    co, ids = _linked(editor)
    shown = Device.get_visible_com_objects

    def without_it(device: Device) -> list[ComObject]:
        return [other for other in shown(device) if other.db_id != co.db_id]

    monkeypatch.setattr(Device, "get_visible_com_objects", without_it)
    edit(editor, ids, "9.001")
    assert _told(editor) == _health(editor) == []


@_EDITS
def test_undo_and_redo_tell_nothing(editor: Editor, edit: _Edit) -> None:
    _, ids = _linked(editor)
    edit(editor, ids, "9.001")
    assert len(_told(editor)) == 1
    edit(editor, ids, "1.001")
    assert _told(editor) == []
    for step in (editor.project.undo, editor.project.redo, editor.project.undo):
        step()
        assert _told(editor) == []
    # The type that does not fit is back, which only Health tells.
    assert len(_health(editor)) == 1


def test_an_edit_undone_before_it_is_told_is_not_told(editor: Editor) -> None:
    _, ids = _linked(editor)
    editor.project.set_group_address_dpt(ids[0], "9.001")
    editor.project.undo()
    assert _told(editor) == []


def test_only_the_addresses_an_edit_changes_are_told(editor: Editor) -> None:
    _, ids = _linked(editor, 3)
    editor.project.set_group_addresses_dpt(ids[:2], "9.001")
    assert len(_told(editor)) == 1
    editor.project.set_group_addresses_dpt(ids, "9.001")
    (text,) = _told(editor)
    assert "1/1/3" in text
    assert "1/1/1" not in text
    editor.project.set_group_addresses_dpt(ids, "9.001")
    assert _told(editor) == []


def test_a_refused_edit_tells_nothing(editor: Editor) -> None:
    _, ids = _linked(editor)
    assert editor.project.set_group_addresses_dpt(ids, "nonsense")
    assert editor.project.set_group_addresses_dpt([*ids, 99999], "9.001")
    assert editor.project.set_element_dpt(ids[0], "nonsense")
    assert _told(editor) == []


def test_another_project_does_not_get_the_message(
    editor: Editor, tmp_path: Path
) -> None:
    _, ids = _linked(editor)
    editor.project.set_group_address_dpt(ids[0], "9.001")
    editor.project.new(tmp_path / "other.xknx")
    assert _told(editor) == []


def _file(folder: Path, rows: str) -> Path:
    path = folder / "table.csv"
    path.write_text("Name;Room;Address;Data type\n" + rows, encoding="utf-8")
    return path


def test_an_import_names_those_whose_type_it_changed(
    editor: Editor, tmp_path: Path
) -> None:
    _, ids = _linked(editor, 3)
    # Wrong before, and still the same after the import, which gives it another name.
    editor.project.set_group_address_dpt(ids[1], "9.001")
    editor.project.take_notices()
    text = _import(
        editor.project,
        _file(
            tmp_path,
            "One;A;1/1/1;5.001\nTwo;A;1/1/2;9.001\nThree;A;1/1/3;1.002\nNew;A;1/1/9;9.001\n",
        ),
    )
    (expected,) = (line for line in _health(editor) if "1/1/1" in line)
    assert text.splitlines()[-1] == expected
    # Only its new name is told.
    assert [line for line in text.splitlines() if "1/1/2" in line] == [
        '1/1/2: "Light 1/1/2" -> "Two"'
    ]
    # The result says it, so no message beside it.
    assert _told(editor) == []


def test_an_import_of_an_xml_file_names_them_too(
    editor: Editor, tmp_path: Path
) -> None:
    _linked(editor)
    path = tmp_path / "addresses.xml"
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        '<GroupRange Name="M" RangeStart="2048" RangeEnd="4095">'
        '<GroupRange Name="N" RangeStart="2304" RangeEnd="2559">'
        '<GroupAddress Name="One" Address="1/1/1" DPTs="DPST-9-1"/>'
        "</GroupRange></GroupRange></GroupAddress-Export>",
        encoding="utf-8",
    )
    assert _import(editor.project, path).splitlines()[-1:] == _health(editor)


async def test_mcp_returns_what_the_message_says(
    editor: Editor, tmp_path: Path
) -> None:
    co, ids = _linked(editor, 2)
    device = editor.project.devices[0]

    def entry(ga: int, address: str) -> dict[str, Any]:
        return {
            "group_address_id": ga,
            "group_address": address,
            "datapoint_type": "9.001",
            "datapoint_type_size": "2 Bytes",
            "node_id": device.node_id,
            "individual_address": device.individual_address or "",
            "com_object_ref_id": co.id,
            "com_object_number": co.number,
            "com_object_name": co.name,
            "object_size": "1 Bit",
        }

    both = [entry(ids[0], "1/1/1"), entry(ids[1], "1/1/2")]
    one, several = "project_set_group_address_dpt", "project_set_group_addresses_dpt"
    async with Client(build_server(editor.ctx)) as client:
        made = await _data(client, one, group_address="1/1/1", dpt="9.001")
        assert made["size_mismatches"] == both[:1]
        assert len(_told(editor)) == 1
        made = await _data(client, one, group_address="1/1/1", dpt="1.002")
        assert "size_mismatches" not in made

        made = await _data(client, several, group_address_ids=ids, dpt="9.001")
        assert made["size_mismatches"] == both
        assert len(_told(editor)) == 1
        made = await _data(client, several, group_address_ids=ids, dpt=None)
        assert "size_mismatches" not in made

        operations = [
            {
                "op": "set_group_address_dpt",
                "params": {"group_address_id": ga, "dpt": "9.001"},
            }
            for ga in ids
        ]
        preview = await _data(
            client, "project_batch", operations=operations, dry_run=True
        )
        assert [r["size_mismatches"] for r in preview["results"]] == [
            both[:1],
            both[1:],
        ]
        # Nothing was changed yet, so nothing is told.
        assert _told(editor) == []
        applied = await _data(client, "project_batch", operations=operations)
        assert [r["result"]["size_mismatches"] for r in applied["results"]] == [
            both[:1],
            both[1:],
        ]
        (text,) = _told(editor)
        assert text.splitlines() == _health(editor)

        await _data(client, several, group_address_ids=ids, dpt="1.001")
        table = _file(tmp_path, "One;A;1/1/1;9.001\nTwo;A;1/1/2;1.001\n")
        imported = await _data(
            client, "project_import_group_addresses", source=str(table)
        )
        assert imported["size_mismatches"] == both[:1]
        assert _told(editor) == []


def test_linking_objects_of_a_new_address_tells_nothing_of_its_size(
    editor: Editor,
) -> None:
    """The type is set before there are links: only an edit of the type is told with the sizes.
    The link itself tells that the types differ."""
    co = _one_bit(editor)
    ga = editor.group_address("1/1/1", "9.001")
    editor.link(co, ga)
    (text,) = _told(editor)
    assert "1.001 " in text and "9.001 " in text
    assert "1 Bit" not in text and "2 Bytes" not in text


def test_nested_edits_are_noticed_by_each_caller(editor: Editor) -> None:
    _, ids = _linked(editor, 2)
    project = editor.project
    with project.noticing_size_mismatches() as outer:
        project.set_group_address_dpt(ids[0], "9.001")
        with project.noticing_size_mismatches() as inner:
            project.set_group_address_dpt(ids[1], "9.001")
    assert [found.group_address.id for found in inner] == [ids[1]]
    assert [found.group_address.id for found in outer] == ids
