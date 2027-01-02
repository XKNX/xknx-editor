import json
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.config_app_host.archive import Archive
from xknxeditor.config_app_host.delta import Comparison, compare, verify

ID = "P-0001-0_DI-9"
GA = {7: "P-0001-0_GA-2", 9: "P-0001-0_GA-5"}
DATA = "P-0001/BinaryData/bin.dat"
BIN = '<BinaryData><BinaryData Name="Blob" Id="bin" DoNotCopy="true" RefId="BD-1"/></BinaryData>'
PARAM = '<ParameterInstanceRefs><ParameterInstanceRef RefId="P-1" Value="1"/><ParameterInstanceRef RefId="P-2" Value="2"/></ParameterInstanceRefs>'
OBJECTS = '<ComObjectInstanceRefs><ComObjectInstanceRef RefId="O-1" ChannelId="C1" Links="GA-2 GA-5"/><ComObjectInstanceRef RefId="O-1" ChannelId="C2" Text="x"/></ComObjectInstanceRefs>'


def archive(body: str = "", **attrs: str) -> Archive:
    attributes = " ".join(f'{k}="{v}"' for k, v in attrs.items())
    xml = f"""<KNX><Project Id="P-0001"><Installation>
    <Line Address="1"><DeviceInstance Address="1" Id="{ID}" {attributes}>{body}</DeviceInstance>
    <DeviceInstance Id="other" Name="Other" ParametersLoaded="true"/></Line>
    <GroupAddress Id="{GA[7]}" Address="10"/><GroupAddress Id="{GA[9]}" Address="11"/>
    </Installation></Project></KNX>"""
    return Archive(
        "P-0001",
        {
            "P-0001/0.xml": xml.encode(),
            "P-0001/project.xml": b'<KNX><Project Id="P-0001"><ProjectInformation Guid="a" Name="Example"/></Project></KNX>',
            "P-0001.info": json.dumps(
                dict(ProjectGuid="a", ProjectName="Example", IsPasswordProtected=False)
            ).encode(),
            "P-0001.signature": b"signature",
        },
    )


def diff(before: Archive, after: Archive) -> Comparison:
    return compare(before, after, ID, GA, 19, "app")


def test_format_and_bookkeeping() -> None:
    before = archive(PARAM, ParametersLoaded="true")
    after = archive(PARAM + "<GroupObjectTree/>", LastModified="other")
    del after.files["P-0001.signature"]
    after.files["P-0001/0.xml"] = after.files["P-0001/0.xml"].replace(
        b' ParametersLoaded="true"', b""
    )
    for name in ("0", "project"):
        root = after.xml(name)
        if name == "project":
            next(root.iter("ProjectInformation")).set("LastUsedPuid", "10")
        ET.indent(root)
        after.files[f"P-0001/{name}.xml"] = ET.tostring(root)
    report = diff(before, after)
    assert not report.blocks and not report.outside and not report.changes


def test_reset_repeated_modules_and_new_arguments() -> None:
    first = '<ModuleInstance Id="MI-1" RefId="MD-1" RepeatIndex="1"/>'
    second = '<ModuleInstance Id="MI-2" RefId="MD-1" RepeatIndex="2"><Arguments><Argument RefId="A" Value="b"/></Arguments></ModuleInstance>'
    before = archive(PARAM + f"<ModuleInstances>{first}{second}</ModuleInstances>")
    after = archive(
        '<ParameterInstanceRefs><ParameterInstanceRef RefId="P-1" Value="x"/></ParameterInstanceRefs><ModuleInstances>'
        + second.replace('Value="b"', 'Value="c"')
        + first.replace("MI-1", "MI-3")
        + "</ModuleInstances>"
    )
    edit = diff(before, after).edit
    assert edit.parameters == {"P-1": "x", "P-2": None}
    assert edit.modules["MI-1"] is None
    assert edit.modules["MI-2"].arguments == (("A", "c"),)
    assert edit.modules["MI-3"].repeat == "1"


def test_payload_only_empty_absent_and_conflict() -> None:
    a, b = archive(BIN), archive(BIN)
    a.files[DATA] = b"one"
    b.files[DATA] = b"two"
    changed = diff(a, b)
    assert changed.edit.binary["Blob"].data == b"two" and not changed.outside
    assert changed.edit.binary["Blob"].do_not_copy
    verify(b, ID, GA, changed.expected)
    with pytest.raises(ValueError):
        verify(a, ID, GA, changed.expected)
    b.files[DATA] = b""
    assert diff(archive(BIN), b).blocks
    inline = archive(
        BIN.replace("/></BinaryData>", "><Data>dHdv</Data></BinaryData></BinaryData>")
    )
    assert not diff(inline, archive(BIN)).blocks
    inline.files[DATA] = b"conflict"
    with pytest.raises(ValueError, match="Conflicting"):
        diff(a, inline)


def test_channel_sender_and_absent_object() -> None:
    report = diff(archive(OBJECTS), archive(OBJECTS.replace("GA-2 GA-5", "GA-5 GA-2")))
    assert list(report.edit.objects) == [("O-1", "C1")]
    assert report.edit.objects["O-1", "C1"].links == (9, 7)
    assert not report.blocks
    assert not diff(
        archive(),
        archive(
            '<ComObjectInstanceRefs><ComObjectInstanceRef IsActive="true" RefId="O-1"/></ComObjectInstanceRefs>'
        ),
    ).changes
    assert diff(archive(OBJECTS), archive()).edit.objects["O-1", "C1"].links == ()


def test_outside_and_dependent_changes() -> None:
    before = archive(OBJECTS)
    after = archive(OBJECTS, Name="Change")
    name = "P-0001/0.xml"
    after.files[name] = after.files[name].replace(b'Name="Other"', b'Name="Different"')
    result = diff(before, after)
    assert result.outside == ["DeviceInstance/other", "0.xml"] and not result.blocks
    after.files[name] = after.files[name].replace(b'Address="10"', b'Address="12"')
    after.files["P-0001.info"] = after.files["P-0001.info"].replace(b'"a"', b'"b"')
    after.files["M-00FA/Hardware.xml"] = b"changed"
    assert set(diff(before, after).blocks) == {
        "GroupAddress",
        "P-0001.info",
        "M-00FA/Hardware.xml",
    }


@pytest.mark.parametrize(
    "attr",
    [
        "NewSetting",
        "Hardware2ProgramRefId",
        "ApplicationProgramRefId",
        "ParametersLoaded",
    ],
)
def test_unsupported_or_programmed(attr: str) -> None:
    assert diff(archive(), archive(**{attr: "true"})).blocks


@pytest.mark.parametrize("name", ["0", "project"])
def test_secret_anywhere_blocks(name: str) -> None:
    after = archive(Name="Changed")
    key = f"P-0001/{name}.xml"
    after.files[key] = after.files[key].replace(
        b"<KNX>", b'<KNX xmlns:x="test" x:Password="">'
    )
    with pytest.raises(ValueError, match="Secret"):
        diff(archive(), after)


def test_duplicate_binary_ownership() -> None:
    after = archive(BIN)
    name = "P-0001/0.xml"
    after.files[name] = after.files[name].replace(
        b'ParametersLoaded="true"/>', f">{BIN}</DeviceInstance>".encode()
    )
    with pytest.raises(ValueError, match="Duplicate"):
        diff(archive(BIN), after)


def test_changed_shared_configuration_blocks() -> None:
    after = archive(Name="Changed")
    key = "P-0001/project.xml"
    after.files[key] = after.files[key].replace(
        b"</Project>",
        b'<AddinData><AddinData AddinId="A">notes</AddinData></AddinData></Project>',
    )
    report = diff(archive(), after)
    assert report.blocks == ["Project"]
    assert report.outside == ["AddinData", "project.xml"]


def test_empty_entry_of_an_app_is_no_change() -> None:
    after = archive(Name="Changed")
    key = "P-0001/project.xml"
    after.files[key] = after.files[key].replace(
        b'Name="Example"/>',
        b'Name="Example">\n  <AddinData>\n    <AddinData AddinId="A" Name="ProjectNotes"></AddinData>\n  </AddinData>\n</ProjectInformation>',
    )
    report = diff(archive(), after)
    assert (report.blocks, report.outside) == ([], [])
    assert report.changes == {"Device": ["Name"]}


def test_binary_cannot_change_owner_without_changing_payload() -> None:
    before = archive(BIN)
    after = archive(Name="Changed")
    key = "P-0001/0.xml"
    after.files[key] = after.files[key].replace(
        b'ParametersLoaded="true"/>', f">{BIN}</DeviceInstance>".encode()
    )
    before.files[DATA] = after.files[DATA] = b"same"
    assert "BinaryData" in diff(before, after).blocks


def test_new_address_does_not_resolve_from_suffix() -> None:
    after = archive(OBJECTS.replace("GA-2", "GA-3"))
    with pytest.raises(ValueError, match="Unknown group address"):
        diff(archive(OBJECTS), after)


def test_inconsistent_project_metadata_blocks() -> None:
    after = archive(Name="Changed")
    key = "P-0001/project.xml"
    after.files[key] = after.files[key].replace(b'Guid="a"', b'Guid="b"')
    assert "P-0001.info" in diff(archive(), after).blocks


def test_new_xml_member_cannot_introduce_secret() -> None:
    after = archive(Name="Changed")
    after.files["extra.xml"] = b'<Data ToolKey=""/>'
    with pytest.raises(ValueError, match="Secret"):
        diff(archive(), after)


def test_case_change_cannot_look_like_payload_removal() -> None:
    before = archive(BIN)
    after = archive(BIN)
    before.files[DATA] = after.files[DATA.replace("bin.dat", "BIN.dat")] = b"example"
    assert "BinaryData" in diff(before, after).blocks


@pytest.mark.parametrize("path", ["P-0001.info", "other.dat", "P-0001/project.xml"])
def test_archive_boundary(tmp_path, path: str) -> None:
    import zipfile

    from xknxeditor.config_app_host.archive import SecretInProject, read_archive

    result = archive(Name="Edited")
    if path.endswith(".xml"):
        result.files[path] = result.files[path].replace(
            b"<ProjectInformation ", b'<ProjectInformation ProjectPassword="" '
        )
    else:
        result.files[path] = b"enc1:"
    with zipfile.ZipFile(tmp_path / "project", "w") as file:
        for key, data in result.files.items():
            file.writestr(key, data)
    with pytest.raises(SecretInProject):
        read_archive(tmp_path / "project")


def test_inherited_security() -> None:
    before, after = archive(), archive(OBJECTS)
    for file, mode in ((before, "On"), (after, "Off")):
        data = file.files["P-0001/0.xml"]
        file.files["P-0001/0.xml"] = data.replace(
            b"<GroupAddress ",
            f'<GroupRange Security="{mode}"><GroupAddress '.encode(),
            1,
        ).replace(b'Address="10"/>', b'Address="10"/></GroupRange>')
    assert "GroupAddress" in diff(before, after).blocks


@pytest.mark.parametrize(
    "content", [OBJECTS, '<ModuleInstance Id="MI-1"/>', "<Nodes><Unexpected/></Nodes>"]
)
def test_misplaced_configuration(content: str) -> None:
    with pytest.raises(ValueError):
        diff(
            archive(OBJECTS),
            archive(OBJECTS + f"<GroupObjectTree>{content}</GroupObjectTree>"),
        )


def test_binary_ids_are_archive_local() -> None:
    app = archive(BIN.replace("Blob", "Gerät"))
    app.files[DATA] = b"new"
    preview = archive(
        BIN.replace("Blob", "Gerät").replace('Id="bin"', 'Id="Ger.C3.A4t"')
    )
    preview.files[DATA.replace("bin.dat", "Ger.C3.A4t.dat")] = b"new"
    verify(preview, ID, GA, diff(archive(), app).expected)
    with pytest.raises(ValueError):
        verify(archive(), ID, GA, diff(archive(), app).expected)


def test_new_device_and_user_files_are_excluded():
    result = archive(Name="Edited")
    key = "P-0001/0.xml"
    result.files[key] = result.files[key].replace(
        b"</Line>", b'<DeviceInstance Id="added"/></Line><UserFiles/>'
    )
    result.files["P-0001/UserFiles/new.txt"] = b"data"
    report = diff(archive(), result)
    assert {"DeviceInstance/added", "UserFiles", "P-0001/UserFiles/new.txt"} <= set(
        report.outside
    )
    assert report.blocks


def test_other_device_move_and_payload_are_named():
    for moved in (False, True):
        before, after = archive(), archive(Name="Changed")
        path = "P-0001/0.xml"
        if moved:
            after.files[path] = after.files[path].replace(
                b'<DeviceInstance Id="other"',
                b'</Line><Line Address="2"><DeviceInstance Id="other"',
            )
        else:
            for item in (before, after):
                item.files[path] = item.files[path].replace(
                    b'ParametersLoaded="true"/>',
                    b'ParametersLoaded="true">' + BIN.encode() + b"</DeviceInstance>",
                )
            after.files[DATA] = b"other"
        assert "DeviceInstance/other" in diff(before, after).outside
