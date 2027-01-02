"""Edits of data points and tiles, laid over the loaded project and saved with the logic."""

import base64
import io
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from xknxeditor.gira_x1 import edits
from xknxeditor.gira_x1 import service as service_module
from xknxeditor.gira_x1.content import Content, find_place, find_tile
from xknxeditor.gira_x1.gira_logic.edit import LogicEditor
from xknxeditor.gira_x1.service import GiraLogicError, GiraX1Service, is_protected
from xknxeditor.gira_x1.tests.gpa_support import (
    HALL_ADDRESS,
    HALL_BRIGHTNESS,
    HALL_LIGHT,
    HALL_ROOM,
    INTERNAL,
    KITCHEN_ROOM,
    LIGHT,
    LIGHT_ADDRESS,
    LIGHTS,
    LINK_INTERNAL,
    LINK_LIGHT,
    LOCKED_GPA,
    PROJECT,
    SWITCH,
    TILE,
    internal_datapoint,
    write_gpa,
)


def _loaded(tmp_path: Path) -> GiraX1Service:
    service = GiraX1Service()
    service.load(str(write_gpa(tmp_path)))
    return service


def _content(service: GiraX1Service) -> Content:
    assert service.project is not None
    return service.project.content


def _saved_and_loaded_again(service: GiraX1Service, tmp_path: Path) -> Content:
    target = tmp_path / "edited.gpa"
    service.save(str(target))
    again = GiraX1Service()
    again.load(str(target))
    return _content(again)


def _entries(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {n: archive.read(n) for n in archive.namelist()}


def test_a_renamed_data_point_keeps_its_logical_name(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    edit = service.change(
        lambda archive, content: edits.rename_datapoints(
            archive, content, {LIGHT: "Ceiling"}
        )
    )
    assert edit.messages == ["Renamed data point 'Kitchen Light' to 'Ceiling'"]
    assert service.project is not None
    assert service.project.unsaved_edits == 1
    again = _saved_and_loaded_again(service, tmp_path)
    assert again.datapoints[LIGHT].name == "Ceiling"
    assert again.datapoints[LIGHT].logical_name == "KitchenLight"


def test_a_name_another_data_point_has_or_an_empty_one_is_refused(
    tmp_path: Path,
) -> None:
    service = _loaded(tmp_path)
    with pytest.raises(
        GiraLogicError, match="another data point is named 'Hall Light'"
    ):
        service.change(
            lambda a, c: edits.rename_datapoints(a, c, {LIGHT: "Hall Light"})
        )
    with pytest.raises(GiraLogicError, match="the name is empty"):
        service.change(lambda a, c: edits.rename_datapoints(a, c, {LIGHT: "  "}))
    assert service.project is not None
    assert service.project.unsaved_edits == 0


def test_names_with_an_emoji_or_a_tab_are_taken_over(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    project = {LIGHT_ADDRESS: ["Kitchen \U0001f4a1"], HALL_ADDRESS: ["Hall\tLamp"]}
    service.change(lambda a, c: edits.take_project_names(a, c, project))
    names = {
        d.id: d.name
        for d in _saved_and_loaded_again(service, tmp_path).datapoints.values()
    }
    assert names[LIGHT] == "Kitchen \U0001f4a1"
    assert names[HALL_LIGHT] == "Hall Lamp"


@pytest.mark.parametrize(
    "character", ["\x00", "\x0b", "\x1f", "\ud83d", "\udca1", "\ufffe", "\uffff"]
)
def test_a_name_that_cannot_be_stored_is_named(tmp_path: Path, character: str) -> None:
    service = _loaded(tmp_path)
    project = {LIGHT_ADDRESS: ["Ceiling"], HALL_ADDRESS: [f"Hall{character}Lamp"]}
    with pytest.raises(GiraLogicError) as refused:
        service.change(lambda a, c: edits.take_project_names(a, c, project))
    text = str(refused.value)
    assert repr(f"Hall{character}Lamp") in text
    assert "characters that cannot be stored" in text
    assert text.isprintable()
    assert _content(service).datapoints[LIGHT].name == "Kitchen Light"


def test_a_tile_can_be_named_with_an_emoji(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    service.change(lambda a, c: edits.update_tile(a, c.tiles[TILE], name="\U0001f373"))
    assert _saved_and_loaded_again(service, tmp_path).tiles[TILE].name == "\U0001f373"


def test_a_dry_run_changes_nothing(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    edit = service.change(
        lambda a, c: edits.rename_datapoints(a, c, {LIGHT: "Ceiling"}), dry_run=True
    )
    assert edit.entries
    assert _content(service).datapoints[LIGHT].name == "Kitchen Light"


def test_group_addresses_of_a_data_point(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    service.change(
        lambda a, c: edits.set_addresses(
            a, c.datapoints[HALL_LIGHT], write=0, read=4000
        )
    )
    target = tmp_path / "edited.gpa"
    service.save(str(target))
    again = GiraX1Service()
    again.load(str(target))
    hall = _content(again).datapoints[HALL_LIGHT]
    assert (hall.write, hall.read) == (0, 4000)
    record = next(v for n, v in _entries(target).items() if HALL_LIGHT in n)
    assert b"<conf:WriteOperation>false</conf:WriteOperation>" in record
    assert b"<conf:ReadGroupAddress>4000</conf:ReadGroupAddress>" in record


def test_names_from_the_project_stay_unique(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    project = {HALL_ADDRESS: ["Hall"]}
    with pytest.raises(GiraLogicError, match="no KNX data point with id nope"):
        service.change(lambda a, c: edits.take_project_names(a, c, project, ["nope"]))
    service.change(lambda a, c: edits.take_project_names(a, c, project))
    names = {d.id: d.name for d in _content(service).datapoints.values()}
    assert (names[HALL_LIGHT], names[HALL_BRIGHTNESS]) == ("Hall", "Hall (2)")


def test_a_tile_renamed_with_new_parameters(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    service.change(
        lambda a, c: edits.update_tile(
            a,
            c.tiles[TILE],
            name="Ceiling",
            icon="lamp",
            parameters={"Description": "Over the table", "ShowStatus": False},
        )
    )
    tile = _saved_and_loaded_again(service, tmp_path).tiles[TILE]
    assert (tile.name, tile.icon) == ("Ceiling", "lamp")
    assert {p.name: p.value for p in tile.parameters} == {
        "Description": "Over the table",
        "ShowStatus": "False",
    }
    with pytest.raises(GiraLogicError, match="no parameter 'Colour'"):
        service.change(
            lambda a, c: edits.update_tile(
                a, c.tiles[TILE], parameters={"Colour": "red"}
            )
        )


def test_a_data_point_linked_to_an_empty_slot(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    edit = service.change(
        lambda a, c: edits.link_datapoint(
            a, c, c.tiles[TILE], "Status", c.datapoints[SWITCH]
        )
    )
    links = [n for n in edit.entries if n.endswith(".assoc")]
    assert len(links) == 2
    assert len({n.rsplit("/", 1)[1] for n in links}) == 1
    target = tmp_path / "edited.gpa"
    service.save(str(target))
    again = GiraX1Service()
    again.load(str(target))
    tile = _content(again).tiles[TILE]
    assert [(s.name, s.datapoints) for s in tile.slots] == [
        ("OnOff", (LIGHT,)),
        ("Status", (SWITCH,)),
    ]
    assert tile.slots[1].urn == "urn:gds:dp:X1.Sub:KnxGa:KitchenSwitch"
    written = _entries(target)
    link = next(v for n, v in written.items() if n in links and "/knxdatapoints/" in n)
    assert b'uaid="cv2kd"' in link
    assert LINK_LIGHT.encode() not in link


def test_a_linked_slot_is_only_replaced_when_asked(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    with pytest.raises(GiraLogicError, match="linked to a data point already"):
        service.change(
            lambda a, c: edits.link_datapoint(
                a, c, c.tiles[TILE], "OnOff", c.datapoints[SWITCH]
            )
        )
    edit = service.change(
        lambda a, c: edits.link_datapoint(
            a, c, c.tiles[TILE], "onoff", c.datapoints[SWITCH], replace=True
        )
    )
    assert sum(LINK_LIGHT in n for n, v in edit.entries.items() if v is None) == 2
    tile = _content(service).tiles[TILE]
    assert tile.slots[0].datapoints == (SWITCH,)
    assert not _content(service).references[LIGHT].tiles


def test_a_tile_copied_into_another_room(tmp_path: Path) -> None:
    service = _loaded(tmp_path)

    def copy(archive: edits.Archive, content: Content) -> edits.Edit:
        return edits.create_tile(
            archive,
            content,
            find_tile(content, "Kitchen Light"),
            "Hall Light",
            datapoints={"OnOff": content.datapoints[HALL_LIGHT]},
            location=find_place(content, "Hall", "Location"),
        )

    edit = service.change(copy)
    new_id = edit.created["tile"]
    again = _saved_and_loaded_again(service, tmp_path)
    tile = again.tiles[new_id]
    assert (tile.name, tile.type, tile.logical_name) == (
        "Hall Light",
        "Switch",
        "Switch-2",
    )
    assert tile.locations == (HALL_ROOM,)
    assert tile.trades == (LIGHTS,)
    assert tile.users == ("Owner",)
    # The copied slots have new ids, so their order is not that of the original.
    slots = {s.name: s for s in tile.slots}
    assert {n: s.datapoints for n, s in slots.items()} == {
        "OnOff": (HALL_LIGHT,),
        "Status": (),
    }
    assert slots["OnOff"].urn == "urn:gds:dp:X1.Sub:KnxGa:HallLight"
    assert again.tiles[TILE].locations == (KITCHEN_ROOM,)
    assert again.tiles[TILE].slots[0].datapoints == (LIGHT,)
    with pytest.raises(
        GiraLogicError, match="a tile named 'Hall Light' exists already"
    ):
        service.change(copy)


def test_a_tile_copied_where_links_name_paths_below_the_project(
    tmp_path: Path,
) -> None:
    source = write_gpa(tmp_path)
    relative = tmp_path / "relative.gpa"
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(relative, "w") as new:
        for info in old.infolist():
            data = old.read(info)
            if info.filename.endswith(".assoc"):
                data = data.replace(f'href="projects/${PROJECT}/'.encode(), b'href="')
            new.writestr(info, data)
    service = GiraX1Service()
    service.load(str(relative))
    edit = service.change(
        lambda a, c: edits.create_tile(
            a,
            c,
            c.tiles[TILE],
            "Hall Light",
            datapoints={"OnOff": c.datapoints[HALL_LIGHT]},
        )
    )
    copied = [v for n, v in edit.entries.items() if v and n.endswith(".assoc")]
    assert copied and not any(TILE.encode() in v for v in copied)
    service.change(lambda a, c: edits.delete_tile(a, c.tiles[TILE]))
    content = _content(service)
    (tile,) = content.tiles.values()
    assert {s.name: s.datapoints for s in tile.slots}["OnOff"] == (HALL_LIGHT,)
    assert tile.locations == (KITCHEN_ROOM,)


def test_a_deleted_tile_takes_its_slots_and_links(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    edit = service.change(lambda a, c: edits.delete_tile(a, c.tiles[TILE]))
    removed = [n for n, v in edit.entries.items() if v is None]
    assert len([n for n in removed if n.endswith(".assoc")]) == 8
    target = tmp_path / "edited.gpa"
    service.save(str(target))
    assert not any(TILE in n for n in _entries(target))
    again = GiraX1Service()
    again.load(str(target))
    content = _content(again)
    assert content.tiles == {}
    assert LIGHT in content.datapoints


def test_a_tile_another_record_names_is_not_deleted(tmp_path: Path) -> None:
    source = write_gpa(tmp_path)
    with zipfile.ZipFile(source, "a") as archive:
        archive.writestr(
            f"projects/${PROJECT}/dashboards/$d.xml",
            f"<Dashboard><Tile>{TILE}</Tile></Dashboard>",
        )
    service = GiraX1Service()
    service.load(str(source))
    with pytest.raises(GiraLogicError, match="still named by 1 other record"):
        service.change(lambda a, c: edits.delete_tile(a, c.tiles[TILE]))


def test_a_tile_is_deleted_after_a_commissioning(tmp_path: Path) -> None:
    # The project as it was commissioned, which names every tile of then.
    snapshot = f"projects/${PROJECT}/commissioningsnapshots/$s/projectzips/$z.bin"
    source = write_gpa(tmp_path)
    commissioned = source.read_bytes()
    with zipfile.ZipFile(source, "a") as archive:
        archive.writestr(snapshot, commissioned)
    service = GiraX1Service()
    service.load(str(source))
    service.change(lambda a, c: edits.delete_tile(a, c.tiles[TILE]))
    target = tmp_path / "edited.gpa"
    service.save(str(target))
    written = _entries(target)
    assert written[snapshot] == commissioned
    assert not any(TILE in n for n in written)


def test_a_project_protected_by_a_password(tmp_path: Path) -> None:
    locked = tmp_path / "locked.gpa"
    locked.write_bytes(base64.b64decode(LOCKED_GPA))
    assert is_protected(str(locked))
    assert not is_protected(str(write_gpa(tmp_path)))
    service = GiraX1Service()
    with pytest.raises(GiraLogicError, match="protected by a password"):
        service.load(str(locked))
    with pytest.raises(GiraLogicError, match="the password is wrong"):
        service.load(str(locked), password="guess")
    service.load(str(locked), password="secret")
    assert service.project is not None
    assert (service.project.project_name, service.project.protected) == ("Locked", True)
    service.load(str(write_gpa(tmp_path)), discard_changes=True)
    assert service.project.protected is False
    assert service._protected is None


def _open_error(path: Path, data: bytes, password: str) -> str:
    path.write_bytes(data)
    with pytest.raises(GiraLogicError) as refused:
        GiraX1Service().load(str(path), password=password)
    return str(refused.value)


def test_every_wrong_password_is_told(tmp_path: Path) -> None:
    locked = base64.b64decode(LOCKED_GPA)
    passed = 0
    for password in ["", *(f"pw{i}" for i in range(1500))]:
        with zipfile.ZipFile(io.BytesIO(locked)) as archive:
            try:
                archive.open(archive.infolist()[0], pwd=password.encode()).close()
                passed += 1
            except RuntimeError:
                continue
        assert _open_error(tmp_path / "l.gpa", locked, password) == (
            "the password is wrong"
        ), password
    # Those the archive's own check lets through: pw69 and some more.
    assert passed > 2
    for password in ("", "pw69", "pw1"):
        text = _open_error(tmp_path / "l.gpa", locked, password)
        assert text == "the password is wrong"


def _locked_twice(first: bytes, second: bytes) -> bytes:
    """An archive of the protected entry twice, with these bytes as the two entries."""
    data = base64.b64decode(LOCKED_GPA)
    start = data.index(b"PK\x01\x02")
    end = data.index(b"PK\x05\x06")
    directory = data[start:end]
    other = bytearray(directory)
    other[42:46] = start.to_bytes(4, "little")
    tail = bytearray(data[end:])
    tail[8:10] = tail[10:12] = (2).to_bytes(2, "little")
    tail[12:16] = (2 * len(directory)).to_bytes(4, "little")
    tail[16:20] = (2 * start).to_bytes(4, "little")
    return first + second + directory + bytes(other) + bytes(tail)


def test_a_damaged_protected_file_is_not_a_wrong_password(tmp_path: Path) -> None:
    locked = base64.b64decode(LOCKED_GPA)
    path = tmp_path / "l.gpa"
    # Cut off; damaged inside its one entry; with a wrong checksum.
    entry = bytearray(locked[: locked.index(b"PK\x01\x02")])
    inside = bytearray(locked)
    inside[110] ^= 0xFF
    checksum = bytearray(locked)
    checksum[locked.index(b"PK\x01\x02") + 16] ^= 0xFF
    for data in (locked[:-30], bytes(inside), bytes(checksum)):
        assert _open_error(path, data, "secret").startswith("the file cannot be read")
    # Damaged right at its start, but another entry tells that the password is right.
    broken = bytearray(entry)
    for at in range(57, 70):
        broken[at] ^= 0xFF
    for pair in ((entry, broken), (broken, entry)):
        data = _locked_twice(*map(bytes, pair))
        assert _open_error(path, data, "secret").startswith("the file cannot be read")
        assert _open_error(path, data, "pw69") == "the password is wrong"


def test_an_edit_needs_a_loaded_project() -> None:
    with pytest.raises(GiraLogicError, match="no Gira logic is loaded"):
        GiraX1Service().change(lambda a, c: edits.Edit())


def test_fields_keep_the_rest_of_the_record() -> None:
    raw = (
        b'\xef\xbb\xbf<conf:A xmlns:conf="x"><conf:EntityName kind="k">Old</conf:EntityName>'
        b"<conf:DataPointUrn /><conf:Other>1</conf:Other></conf:A>"
    )
    out = edits.set_fields(raw, {"EntityName": "New & more", "DataPointUrn": "u"})
    assert out == (
        b'\xef\xbb\xbf<conf:A xmlns:conf="x"><conf:EntityName kind="k">New &amp; more'
        b"</conf:EntityName><conf:DataPointUrn>u</conf:DataPointUrn><conf:Other>1</conf:Other>"
        b"</conf:A>"
    )
    with pytest.raises(edits.EditError, match="no field Missing"):
        edits.set_fields(raw, {"Missing": "x"})
    utf16 = (
        '<conf:A xmlns:conf="x"><conf:EntityName>Ä</conf:EntityName></conf:A>'.encode(
            "utf-16"
        )
    )
    assert "Ö" in edits.set_fields(utf16, {"EntityName": "Ö"}).decode("utf-16")


def test_a_saved_project_is_a_plain_archive(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    service.change(lambda a, c: edits.rename_datapoints(a, c, {LIGHT: "Ceiling"}))
    target = tmp_path / "edited.gpa"
    service.save(str(target))
    with zipfile.ZipFile(io.BytesIO(target.read_bytes())) as archive:
        assert not any(i.flag_bits & 0x1 for i in archive.infolist())
        assert not any(n.endswith("/") for n in archive.namelist())


def test_a_field_is_found_beside_quoted_brackets_and_nested_records() -> None:
    raw = (
        b'<conf:A xmlns:conf="x"><conf:Note text="a > b"><conf:EntityName>Inner'
        b"</conf:EntityName></conf:Note><!-- <conf:EntityName> -->"
        b"<conf:EntityName>Old</conf:EntityName></conf:A>"
    )
    out = edits.set_fields(raw, {"EntityName": "New"})
    assert b"<conf:EntityName>Inner</conf:EntityName>" in out
    assert out.endswith(b"<conf:EntityName>New</conf:EntityName></conf:A>")
    nested = (
        b'<conf:A xmlns:conf="x"><conf:EntityName><conf:B /></conf:EntityName></conf:A>'
    )
    with pytest.raises(edits.EditError, match="EntityName is no text field"):
        edits.set_fields(nested, {"EntityName": "x"})
    dotted = (
        '<conf:A xmlns:conf="x"><conf:Note\u00b71><conf:EntityName>Inner</conf:EntityName>'
        "</conf:Note\u00b71><conf:EntityName>Old</conf:EntityName></conf:A>"
    ).encode()
    out = edits.set_fields(dotted, {"EntityName": "New"})
    assert b"<conf:EntityName>Inner</conf:EntityName>" in out
    assert out.endswith(b"<conf:EntityName>New</conf:EntityName></conf:A>")


def test_an_edit_the_project_cannot_take_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _loaded(tmp_path)
    name = next(n for n in service.archive().names if n.endswith(f"${LIGHT}.xml"))
    with pytest.raises(GiraLogicError, match="would not be valid"):
        service.change(lambda a, c: edits.Edit(entries={name: b"<broken"}))

    def broken(self: object) -> None:
        raise RuntimeError("cannot be read")

    monkeypatch.setattr(LogicEditor, "project", broken)
    with pytest.raises(GiraLogicError, match="the edit was not made: cannot be read"):
        service.change(lambda a, c: edits.rename_datapoints(a, c, {LIGHT: "Ceiling"}))
    monkeypatch.undo()
    assert service.project is not None
    assert service.project.unsaved_edits == 0
    assert b"Ceiling" not in service.archive().read(name)
    service.change(lambda a, c: edits.rename_datapoints(a, c, {LIGHT: "Ceiling"}))
    before = service.project
    prj = service._state["prj"]

    def unreadable(*_args: object) -> None:
        raise RuntimeError("cannot be shown")

    # The project is read anew, but not what the tab shows of it.
    monkeypatch.setattr(service_module, "_snapshot", unreadable)
    with pytest.raises(GiraLogicError, match="the edit was not made"):
        service.change(lambda a, c: edits.rename_datapoints(a, c, {SWITCH: "Wall"}))
    monkeypatch.undo()
    assert service.project is before and before.unsaved_edits == 1
    assert service._state["prj"] is prj
    assert service._state["editor"].log == [
        "Renamed data point 'Kitchen Light' to 'Ceiling'"
    ]
    assert b"Ceiling" in service.archive().read(name)
    assert not any(
        b"Wall" in service.archive().read(n)
        for n in service.archive().names
        if SWITCH in n
    )
    service.change(lambda a, c: edits.rename_datapoints(a, c, {SWITCH: "Wall"}))
    assert service.project.unsaved_edits == 2


def test_names_from_the_project_for_some_data_points(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    project = {HALL_ADDRESS: ["Hall"]}
    service.change(
        lambda a, c: edits.take_project_names(a, c, project, [HALL_BRIGHTNESS])
    )
    names = {d.id: d.name for d in _content(service).datapoints.values()}
    assert (names[HALL_LIGHT], names[HALL_BRIGHTNESS]) == ("Hall Light", "Hall")


def test_names_that_differ_only_in_spaces_can_stay(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    service.change(
        lambda a, c: edits.rename_datapoints(
            a, c, {HALL_LIGHT: "Hall  Lamp", HALL_BRIGHTNESS: "Hall   Lamp"}
        )
    )
    project = {HALL_ADDRESS: ["Hall Lamp"]}
    edit = service.change(
        lambda a, c: edits.take_project_names(a, c, project, spacing=False)
    )
    assert not edit.entries
    service.change(lambda a, c: edits.take_project_names(a, c, project))
    names = {d.id: d.name for d in _content(service).datapoints.values()}
    assert (names[HALL_LIGHT], names[HALL_BRIGHTNESS]) == ("Hall Lamp", "Hall Lamp (2)")


@pytest.mark.parametrize("folder", ["knxdatapoints", "datapointviews"])
def test_a_link_stored_once_is_replaced(tmp_path: Path, folder: str) -> None:
    service = _loaded(tmp_path)
    # A second link, to copy, as the one of OnOff loses one of its files.
    service.change(
        lambda a, c: edits.link_datapoint(
            a, c, c.tiles[TILE], "Status", c.datapoints[HALL_BRIGHTNESS]
        )
    )
    files = [n for n in service.archive().names if LINK_LIGHT in n]
    dropped = next(n for n in files if n.rsplit("/", 2)[-2] == folder)
    service.change(
        lambda a, c: edits.Edit(entries={dropped: None}, messages=["dropped"])
    )
    assert _content(service).tiles[TILE].slots[0].datapoints == (LIGHT,)
    edit = service.change(
        lambda a, c: edits.link_datapoint(
            a, c, c.tiles[TILE], "OnOff", c.datapoints[SWITCH], replace=True
        )
    )
    assert {n for n, v in edit.entries.items() if v is None} >= set(files) - {dropped}
    assert not any(LINK_LIGHT in n for n in service.archive().names)
    content = _content(service)
    assert content.tiles[TILE].slots[0].datapoints == (SWITCH,)
    assert not content.references[LIGHT].tiles


def test_a_slot_linked_twice_is_linked_anew(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    archive, content = service.archive(), _content(service)
    light, switch = content.datapoints[LIGHT], content.datapoints[SWITCH]
    # A second link of OnOff, to the switch, stored below the switch only.
    old = next(
        n for n in archive.link_files[LINK_LIGHT] if n.startswith(light.path + "/")
    )
    uid = "11111111-0000-4000-8000-0000000000c0"
    text = (
        archive.read(old)
        .decode()
        .replace(light.path, switch.path)
        .replace(LIGHT, SWITCH)
        .replace(LINK_LIGHT, uid)
    )
    new = old.replace(light.path, switch.path).replace(LINK_LIGHT, uid)
    service.change(
        lambda a, c: edits.Edit(entries={new: text.encode()}, messages=["linked"])
    )
    assert _content(service).tiles[TILE].slots[0].datapoints == (LIGHT, SWITCH)
    service.change(
        lambda a, c: edits.link_datapoint(
            a, c, c.tiles[TILE], "OnOff", c.datapoints[SWITCH], replace=True
        )
    )
    slot = _content(service).tiles[TILE].slots[0]
    assert slot.datapoints == (SWITCH,)
    assert slot.urn.endswith(":KitchenSwitch")
    assert not any(LINK_LIGHT in n or uid in n for n in service.archive().names)


def test_a_slot_name_two_slots_share_needs_the_slot_id(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    content = _content(service)
    tile = content.tiles[TILE]
    on_off, status = tile.slots
    twins = replace(tile, slots=(on_off, replace(status, name="OnOff")))
    with pytest.raises(edits.EditError, match="2 slots of 'Kitchen Light' are named"):
        edits.link_datapoint(
            service.archive(), content, twins, "OnOff", content.datapoints[SWITCH]
        )
    service.change(
        lambda a, c: edits.link_datapoint(
            a, c, c.tiles[TILE], status.id, c.datapoints[SWITCH]
        )
    )
    assert _content(service).tiles[TILE].slots[1].datapoints == (SWITCH,)


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_a_tile_named_in_a_utf16_record_is_not_deleted(
    tmp_path: Path, encoding: str
) -> None:
    source = write_gpa(tmp_path)
    with zipfile.ZipFile(source, "a") as archive:
        archive.writestr(
            f"projects/${PROJECT}/dashboards/$d.xml",
            f"<Dashboard><Tile>{TILE}</Tile></Dashboard>".encode(encoding),
        )
    service = GiraX1Service()
    service.load(str(source))
    with pytest.raises(GiraLogicError, match="still named by 1 other record,"):
        service.change(lambda a, c: edits.delete_tile(a, c.tiles[TILE]))


def test_a_protected_project_edited_and_saved_opens_without_its_password(
    tmp_path: Path,
) -> None:
    locked = tmp_path / "locked.gpa"
    locked.write_bytes(base64.b64decode(LOCKED_GPA))
    service = GiraX1Service()
    service.load(str(locked), password="secret")
    record = "projects/$p.xml"
    service.change(
        lambda a, c: edits.Edit(
            entries={
                record: edits.set_fields(a.read(record), {"EntityName": "Opened"})
            },
            messages=["Renamed the project"],
        )
    )
    target = tmp_path / "opened.gpa"
    service.save(str(target))
    assert not is_protected(str(target))
    again = GiraX1Service()
    again.load(str(target))
    assert again.project is not None
    assert (again.project.project_name, again.project.protected) == ("Opened", False)


def test_a_failed_load_keeps_the_protected_file(tmp_path: Path) -> None:
    locked = tmp_path / "locked.gpa"
    locked.write_bytes(base64.b64decode(LOCKED_GPA))
    service = GiraX1Service()
    service.load(str(locked), password="secret")
    with pytest.raises(GiraLogicError):
        service.load(str(tmp_path / "missing.gpa"), discard_changes=True)
    assert service.project is not None
    assert (service.project.project_name, service.project.protected) == ("Locked", True)


def test_a_load_the_closing_project_overtook_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = tmp_path / "locked.gpa"
    locked.write_bytes(base64.b64decode(LOCKED_GPA))
    service = GiraX1Service()
    decrypted = service_module._decrypted

    def closing(path: str, password: str) -> bytes:
        data = decrypted(path, password)
        service.close()
        # The next KNX project's X1 logic is opened and edited meanwhile.
        service.load(str(write_gpa(tmp_path)))
        service.change(lambda a, c: edits.rename_datapoints(a, c, {LIGHT: "Ceiling"}))
        return data

    monkeypatch.setattr(service_module, "_decrypted", closing)
    with pytest.raises(GiraLogicError, match="closed while the logic was loading"):
        service.load(str(locked), password="secret")
    assert service.project is not None
    assert (service.project.project_name, service.project.unsaved_edits) == ("Home", 1)


def test_edits_made_after_the_user_agreed_to_discard_are_not_lost(
    tmp_path: Path,
) -> None:
    service = _loaded(tmp_path)
    service.change(lambda a, c: edits.rename_datapoints(a, c, {LIGHT: "Ceiling"}))
    seen = service.project
    # An AI tool edits once more after the user agreed.
    service.change(lambda a, c: edits.rename_datapoints(a, c, {SWITCH: "Wall"}))
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(GiraLogicError, match="the logic changed while it was asked"):
        service.load(str(write_gpa(other)), discard_changes=True, seen=seen)
    assert service.project is not None and service.project.unsaved_edits == 2
    service.load(str(write_gpa(other)), discard_changes=True, seen=service.project)
    assert service.project.unsaved_edits == 0


def test_nothing_of_the_logic_stays_in_the_copied_module(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    assert service.project is not None
    state = vars(service_module._upstream().server)["_state"]
    assert state == {"prj": None, "editor": None}


@pytest.mark.parametrize("once", [False, True])
def test_a_slot_linked_to_an_internal_data_point_is_only_replaced_when_asked(
    tmp_path: Path, once: bool
) -> None:
    service = _loaded(tmp_path)
    entries = internal_datapoint()
    if once:
        # Kept below the internal data point only.
        entries.pop(
            next(n for n in entries if "/datapointviews/" in n and INTERNAL not in n)
        )
    service.change(lambda a, c: edits.Edit(entries=entries, messages=["linked"]))

    def link(replace: bool) -> edits.Edit:
        return service.change(
            lambda a, c: edits.link_datapoint(
                a, c, c.tiles[TILE], "Status", c.datapoints[SWITCH], replace=replace
            )
        )

    with pytest.raises(GiraLogicError, match="linked to a data point already"):
        link(False)
    link(True)
    assert not any(LINK_INTERNAL in n for n in service.archive().names)
    slot = _content(service).tiles[TILE].slots[1]
    assert (slot.datapoints, slot.others) == ((SWITCH,), ())
