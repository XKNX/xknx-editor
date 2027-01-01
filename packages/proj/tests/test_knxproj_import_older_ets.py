"""Importing projects of older ETS schemas: project/10 and /11 additional addresses are element
text, and project/14 acknowledgement marks sit on the ``<Connectors>`` links."""

from __future__ import annotations

import base64
import re
import zipfile
from collections.abc import Callable
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.core import knxproj_import

_FIXTURE = Path(__file__).parent / "fixtures" / "xknx_test_project_no_password.knxproj"


def test_read_additional_addresses_old_and_new_form() -> None:
    device = ET.fromstring(
        """
        <DeviceInstance Id="DI-1">
          <AdditionalAddresses>
            <Address>5</Address>
            <Address> 7
            </Address>
            <Address Address="9">11</Address>
            <Address Address="13" />
            <Address />
            <Address>not a number</Address>
          </AdditionalAddresses>
        </DeviceInstance>
        """
    )
    entries = knxproj_import._read_additional_addresses(device)
    assert [entry.address for entry in entries] == [5, 7, 9, 13, None, None]


def _ets4(tmp_path: Path, change: Callable[[bytes], bytes]) -> Path:
    """The fixture as a project/11 archive, its ``0.xml`` changed by ``change``."""
    path = tmp_path / "ets4.knxproj"
    with zipfile.ZipFile(_FIXTURE) as zin, zipfile.ZipFile(path, "w") as zout:
        for item in zin.infolist():
            name = item.filename
            data = zin.read(name)
            if name.endswith(".xml"):
                data = data.replace(
                    b"knx.org/xml/project/20", b"knx.org/xml/project/11"
                )
            if name.endswith("/0.xml"):
                data = change(
                    data.replace(b"Locations>", b"Buildings>").replace(
                        b"<Space ",
                        b'<BuildingPart Comment="Old house" CompletionStatus="Tested" ',
                    )
                )
            if name.endswith("/project.xml"):
                name = name.replace("/project.xml", "/Project.xml")
            zout.writestr(name, data)
    return path


def _ets4_with_additional_addresses(tmp_path: Path) -> Path:
    """The fixture as a project/11 archive with two text-only extra addresses on a device."""
    return _ets4(
        tmp_path,
        lambda data: data.replace(
            b"</DeviceInstance>",
            b"<AdditionalAddresses><Address>2</Address>"
            b"<Address>3</Address></AdditionalAddresses></DeviceInstance>",
            1,
        ),
    )


def test_an_ets4_project_imports_text_additional_addresses(tmp_path: Path) -> None:
    ets4 = _ets4_with_additional_addresses(tmp_path)
    xknx = tmp_path / "p.xknx"
    pid = import_knxproj(ets4, xknx)
    svc = ProjectService()
    svc.open(xknx)
    device = next(d for d in svc.devices(pid) if svc.additional_addresses(pid, d.id))
    entries = svc.additional_addresses(pid, device.id)
    assert [entry.octet for entry in entries] == [2, 3]
    segment = device.segment
    assert segment is not None
    line = next(
        line
        for area in svc.topology(pid, 0).areas
        for line in area.lines
        if line.id == segment.line_id
    )
    assert svc.next_free_individual_address(pid, line.id) not in {2, 3}
    svc.close(pid)


def test_read_com_object_acknowledges_from_connectors() -> None:
    device = ET.fromstring(
        """
        <DeviceInstance Id="DI-1">
          <ComObjectInstanceRefs>
            <ComObjectInstanceRef RefId="O-1_R-1">
              <Connectors>
                <Send GroupAddressRefId="P-1-0_GA-1" />
                <Receive GroupAddressRefId="P-1-0_GA-2" Acknowledge="true" />
                <Receive GroupAddressRefId="P-1-0_GA-3" Acknowledge="false" />
                <Receive GroupAddressRefId="P-1-0_GA-4" Acknowledge="1" />
              </Connectors>
            </ComObjectInstanceRef>
            <ComObjectInstanceRef RefId="O-2_R-1" Acknowledges="GA-7">
              <Connectors>
                <Send GroupAddressRefId="P-1-0_GA-8" Acknowledge="true" />
              </Connectors>
            </ComObjectInstanceRef>
            <ComObjectInstanceRef RefId="O-3_R-1" Text="with no mark">
              <Connectors>
                <Send GroupAddressRefId="P-1-0_GA-9" />
              </Connectors>
            </ComObjectInstanceRef>
            <ComObjectInstanceRef RefId="O-4_R-1" Text="nested connectors">
              <Other>
                <Connectors>
                  <Send GroupAddressRefId="P-1-0_GA-10" Acknowledge="true" />
                </Connectors>
              </Other>
            </ComObjectInstanceRef>
            <ComObjectInstanceRef RefId="O-5_R-1">
              <Connectors>
                <Send GroupAddressRefId="P-1-0_GA-11" Acknowledge="true" />
              </Connectors>
            </ComObjectInstanceRef>
          </ComObjectInstanceRefs>
          <BusInterfaces>
            <BusInterface RefId="BI-1">
              <Connectors>
                <Connector GroupAddressRefId="P-1-0_GA-12" Acknowledge="true" />
              </Connectors>
            </BusInterface>
          </BusInterfaces>
        </DeviceInstance>
        """
    )
    overrides = dict(knxproj_import._read_com_object_text_overrides(device))
    ov = knxproj_import._CoirOverride
    assert overrides[("O-1_R-1", None)] == ov(acknowledges="GA-2 GA-4")
    assert overrides[("O-2_R-1", None)] == ov(acknowledges="GA-7")
    assert overrides[("O-3_R-1", None)] == ov(text="with no mark", acknowledges=None)
    assert overrides[("O-4_R-1", None)] == ov(
        text="nested connectors", acknowledges=None
    )
    assert overrides[("O-5_R-1", None)] == ov(acknowledges="GA-11")


@pytest.mark.parametrize("schema", ["14", "20", "23"])
def test_an_acknowledged_link_survives_export_and_import(
    tmp_path: Path, schema: str
) -> None:
    src = tmp_path / f"src-{schema}.xknx"
    pid = import_knxproj(_FIXTURE, src)
    svc = ProjectService()
    svc.open(src)
    already = svc.acknowledged_links(pid)
    co_id, existing_ga_id = next(
        (co.id, link.group_address_id)
        for device in svc.devices(pid)
        for co in device.com_objects
        for link in co.links
        if (co.id, link.group_address_id) not in already
    )
    existing_address = svc.group_address(pid, existing_ga_id).address
    used = {ga.address for ga in svc.group_addresses(pid)}
    new_address = next(a for a in range(1, 0x10000) if a not in used)
    new_ga_id = svc.create_group_address(pid, 0, new_address, "Acknowledged")
    svc.link_com_object(pid, co_id, new_ga_id)
    svc.set_com_object_acknowledgement(pid, co_id, new_ga_id, True)
    acked = svc.acknowledged_links(pid)
    assert (co_id, new_ga_id) in acked
    assert (co_id, existing_ga_id) not in acked
    svc.close(pid)

    out = tmp_path / f"out-{schema}.knxproj"
    export_knxproj(src, out, schema=schema)
    again = tmp_path / f"again-{schema}.xknx"
    rpid = import_knxproj(out, again)
    rsvc = ProjectService()
    rsvc.open(again)
    ga_ids = {ga.address: ga.id for ga in rsvc.group_addresses(rpid)}
    marked_ga_id = ga_ids[new_address]
    unmarked_ga_id = ga_ids[existing_address]
    wanted = {marked_ga_id, unmarked_ga_id}
    round_co = next(
        co
        for device in rsvc.devices(rpid)
        for co in device.com_objects
        if wanted <= {link.group_address_id for link in co.links}
    )
    acked = rsvc.acknowledged_links(rpid)
    assert (round_co.id, marked_ga_id) in acked
    assert (round_co.id, unmarked_ga_id) not in acked
    rsvc.close(rpid)


# The attributes of a ``<DeviceInstance>`` for what is loaded, and the fields of the device.
_LOADED = {
    "IndividualAddressLoaded": "individual_address_loaded",
    "ApplicationProgramLoaded": "application_program_loaded",
    "CommunicationPartLoaded": "communication_part_loaded",
    "MediumConfigLoaded": "medium_config_loaded",
    "ParametersLoaded": "parameters_loaded",
}


def _device_with(attributes: dict[str, str], place: str) -> Callable[[bytes], bytes]:
    """Give the device of the fixture ``attributes``; ``place``: "addressed", "no address" or
    "no line"."""

    def change(data: bytes) -> bytes:
        text = data.decode()
        found = re.search(r"<DeviceInstance .*?</DeviceInstance>", text, re.DOTALL)
        assert found is not None
        added = "".join(f' {name}="{value}"' for name, value in attributes.items())
        device = found[0].replace("<DeviceInstance", "<DeviceInstance" + added, 1)
        if place != "addressed":
            device = re.sub(r' Address="\d+"', "", device, count=1)
        if place != "no line":
            return text.replace(found[0], device).encode()
        text = text.replace(found[0], "")
        assert text.count("</Topology>") == 1
        return text.replace(
            "</Topology>",
            f"<UnassignedDevices>{device}</UnassignedDevices></Topology>",
        ).encode()

    return change


def _loaded_after_import(knxproj: Path, xknx: Path) -> dict[str, bool]:
    """What the only device of the project has loaded, by the attribute's name."""
    pid = import_knxproj(knxproj, xknx)
    svc = ProjectService()
    svc.open(xknx)
    (device,) = svc.devices(pid)
    loaded = {name: getattr(device, field) for name, field in _LOADED.items()}
    svc.close(pid)
    return loaded


_PLACES = ["addressed", "no address", "no line"]


@pytest.mark.parametrize("place", _PLACES)
@pytest.mark.parametrize(("yes", "no"), [("1", "0"), ("true", "false")])
def test_what_is_loaded_is_read_in_both_spellings(
    tmp_path: Path, place: str, yes: str, no: str
) -> None:
    cases = [set(_LOADED), set[str](), *({name} for name in _LOADED)]
    cases.append(set(_LOADED) - {"CommunicationPartLoaded"})
    for number, loaded in enumerate(cases):
        folder = tmp_path / str(number)
        folder.mkdir()
        attributes = {name: yes if name in loaded else no for name in _LOADED}
        source = _ets4(folder, _device_with(attributes, place))
        assert _loaded_after_import(source, folder / "p.xknx") == {
            name: name in loaded for name in _LOADED
        }


@pytest.mark.parametrize("place", _PLACES)
def test_a_device_that_says_nothing_has_nothing_loaded(
    tmp_path: Path, place: str
) -> None:
    source = _ets4(tmp_path, _device_with({}, place))
    assert _loaded_after_import(source, tmp_path / "p.xknx") == dict.fromkeys(
        _LOADED, False
    )


@pytest.mark.parametrize("place", _PLACES)
def test_what_is_loaded_survives_export_and_import(tmp_path: Path, place: str) -> None:
    attributes = dict.fromkeys(_LOADED, "1") | {"CommunicationPartLoaded": "0"}
    source = _ets4(tmp_path, _device_with(attributes, place))
    expected = {name: value == "1" for name, value in attributes.items()}
    assert _loaded_after_import(source, tmp_path / "p.xknx") == expected
    out = tmp_path / "out.knxproj"
    export_knxproj(tmp_path / "p.xknx", out, schema="20")
    with zipfile.ZipFile(out) as archive:
        name = next(n for n in archive.namelist() if n.endswith("/0.xml"))
        # An attribute written twice would not parse.
        root = ET.fromstring(archive.read(name))
    (device,) = root.iter("{http://knx.org/xml/project/20}DeviceInstance")
    assert {name: device.get(name) for name in _LOADED} == {
        name: "true" if loaded else None for name, loaded in expected.items()
    }
    assert _loaded_after_import(out, tmp_path / "again.xknx") == expected


def test_unreadable_raw_data_leaves_what_xknxproject_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(*_args: object) -> None:
        raise ValueError("unreadable")

    monkeypatch.setattr(knxproj_import, "_read_one_device_extras", unreadable)
    attributes = dict.fromkeys(_LOADED, "true") | {"ParametersLoaded": "false"}
    source = _ets4(tmp_path, _device_with(attributes, "addressed"))
    assert _loaded_after_import(source, tmp_path / "p.xknx") == {
        name: value == "true" for name, value in attributes.items()
    }


@pytest.mark.parametrize("attribute", ["AutoCopy", "DoNotCopy"])
@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", True), ("true", True), ("0", False), ("false", False), (None, False)],
)
def test_the_copy_flag_of_saved_data_is_read_in_both_spellings(
    tmp_path: Path, attribute: str, value: str | None, expected: bool
) -> None:
    flag = "" if value is None else f' {attribute}="{value}"'
    content = base64.b64encode(b"saved").decode()
    entry = (
        f'<BinaryData Id="B-1" Name="Store"{flag}><Data>{content}</Data></BinaryData>'
    )
    source = _ets4(
        tmp_path,
        lambda data: data.replace(
            b"</DeviceInstance>",
            f"<BinaryData>{entry}</BinaryData></DeviceInstance>".encode(),
            1,
        ),
    )
    xknx = tmp_path / "p.xknx"
    pid = import_knxproj(source, xknx)
    svc = ProjectService()
    svc.open(xknx)
    (device,) = svc.devices(pid)
    (saved,) = device.binary_data
    assert (saved.name, saved.data, saved.do_not_copy) == ("Store", b"saved", expected)
    svc.close(pid)
