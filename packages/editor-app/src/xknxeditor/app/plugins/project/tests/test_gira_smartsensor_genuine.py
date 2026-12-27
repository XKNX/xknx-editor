"""SmartSensors of a project made with the plug-in (an optional local file,
``XKNX_SMARTSENSOR_PROJECT``, next to the plug-in's compiler output and a configuration export):
the editor gives their group objects and parameters what the plug-in gave them, compiles the
same output, exports the same file and writes their data back unchanged."""

from __future__ import annotations

import dataclasses
import html
import os
import re
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

import xknxeditor.app.settings as app_settings
from xknxeditor.app.device import Device
from xknxeditor.app.plugin_providers import gira_lkext as lkext
from xknxeditor.app.plugin_providers import provider_for
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import export_knxproj
from xknxeditor.vendor.lkext.x19 import parse_hex, read_x19

_REPO = next(p for p in Path(__file__).parents if (p / "packages/vendor").is_dir())
SOURCE = Path(
    os.environ.get(
        "XKNX_SMARTSENSOR_PROJECT",
        _REPO / ".references/gira_smartsensor/smarsensor.knxproj",
    )
)
ORACLE = SOURCE.parent / "Log" / "CompilerOutput.x19"
EXPORT = SOURCE.parent / "01.rbg"

pytestmark = pytest.mark.skipif(
    not SOURCE.is_file(), reason="Optional SmartSensor project is not installed"
)

_FLAGS = {
    "ReadFlag": "read",
    "WriteFlag": "write",
    "CommunicationFlag": "communication",
    "TransmitFlag": "transmit",
    "UpdateFlag": "update",
    "ReadOnInitFlag": "read_on_init",
}


@pytest.fixture(scope="module")
def project(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[ProjectService, Path]]:
    folder = tmp_path_factory.mktemp("smartsensor")
    (folder / "config").mkdir()
    patch = pytest.MonkeyPatch()
    patch.setattr(app_settings, "config_dir", lambda: folder / "config")
    proj = ProjectService(CatalogService(folder / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.import_knxproj(SOURCE, folder / "sensor.xknx")
    yield proj, folder
    proj.close()
    patch.undo()


def _instances() -> dict[str, str]:
    """The device instances of the project file by the last part of their address."""
    with zipfile.ZipFile(SOURCE) as archive:
        name = next(n for n in archive.namelist() if n.endswith("/0.xml"))
        xml = archive.read(name).decode("utf-8")
    instances: dict[str, str] = {}
    for instance in re.findall(r"<DeviceInstance .*?</DeviceInstance>", xml, re.S):
        address = re.search(r'<DeviceInstance [^>]*Address="(\d+)"', instance)
        if address is not None:
            instances[address.group(1)] = instance
    return instances


def _sensors(proj: ProjectService) -> list[Device]:
    return [d for d in proj.devices if provider_for(d) is lkext.PROVIDER]


def test_objects_and_parameters_are_those_of_the_plugin(
    project: tuple[ProjectService, Path],
) -> None:
    proj, _folder = project
    instances = _instances()
    sensors = _sensors(proj)
    assert len(sensors) == 5
    for device in sensors:
        instance = instances[device.individual_address.rsplit(".", 1)[1]]
        coirs = {
            attributes["RefId"]: attributes
            for attributes in (
                {k: html.unescape(v) for k, v in re.findall(r'(\w+)="([^"]*)"', m)}
                for m in re.findall(r"<ComObjectInstanceRef ([^>]*?)/?>", instance)
            )
        }
        pirs = dict(
            re.findall(
                r'<ParameterInstanceRef RefId="([^"]+)" Value="([^"]*)"', instance
            )
        )
        config = lkext.PROVIDER.read(device)
        assert device.app is not None
        for obj in config.objects:
            coir = coirs.pop(obj.reference.removeprefix(device.app.id + "_"))
            assert coir.get("Text") == obj.text
            for attribute, name in _FLAGS.items():
                if attribute in coir:
                    assert (coir[attribute] == "Enabled") == obj.flags[name]
        assert coirs == {}
        for ref, value in config.parameters.items():
            assert pirs.pop(ref, "0") == value
        assert pirs == {}


def test_compile_gives_the_plugin_output(project: tuple[ProjectService, Path]) -> None:
    if not ORACLE.is_file():
        pytest.skip("Optional compiler output is not installed")
    proj, _folder = project
    oracle = read_x19(ORACLE.read_bytes())
    eeprom = parse_hex(oracle.section("UserSoftwareUPCEEPROM"))
    ids = bytes(eeprom[0x6 + i] for i in range(0x50))
    device = next(d for d in _sensors(proj) if d.individual_address == "1.1.9")
    communication = proj.group_communication_for(device)
    assert communication is not None
    # The plug-in's run had the individual address 0.
    output = lkext.PROVIDER.compile(
        device, replace(communication, device_address=0), ids
    )
    assert [b.tag for b in output.blocks] == [b.tag for b in oracle.blocks]
    for block in oracle.blocks:
        lines = block.lines
        if block.tag == "BcuFirmware":
            lines = tuple(line for line in lines if not line.startswith("SX "))
        assert output.block(block.tag) == replace(block, lines=lines), block.tag


def test_configuration_export_is_the_plugin_file(
    project: tuple[ProjectService, Path],
) -> None:
    if not EXPORT.is_file():
        pytest.skip("Optional configuration export is not installed")
    proj, _folder = project
    device = next(d for d in _sensors(proj) if d.individual_address == "1.1.1")
    assert proj.export_plugin_project(device) == EXPORT.read_bytes()


def test_project_export_keeps_the_plugin_data(
    project: tuple[ProjectService, Path],
) -> None:
    proj, folder = project
    target = folder / "again.knxproj"
    export_knxproj(
        proj.working_path, target, binary_data_transform=binary_data_for_export
    )
    with zipfile.ZipFile(SOURCE) as original, zipfile.ZipFile(target) as exported:
        names = [n for n in original.namelist() if n.endswith("244.5FInfo.dat")]
        assert names
        written = {
            n.rsplit("/", 1)[1]: exported.read(n)
            for n in exported.namelist()
            if n.endswith("244.5FInfo.dat")
        }
        for name in names:
            assert written[name.rsplit("/", 1)[1]] == original.read(name), name


def test_flag_changes_keep_the_flags_the_project_does_not_show(
    project: tuple[ProjectService, Path],
) -> None:
    # Changes the project: runs after the tests that compare it with the file.
    proj, _folder = project
    device = next(d for d in _sensors(proj) if d.individual_address == "1.1.9")

    def flags() -> dict[int, tuple[bool, bool]]:
        current = proj.find_device_by_node_id(device.node_id)
        assert current is not None
        data = proj.device_binary_data(current, lkext.BLOB_NAME)
        assert data is not None
        _blob, model = lkext._open(data)  # pyright: ignore[reportPrivateUsage]
        return {
            obj.number: (obj.flags.status_request, obj.flags.transmit)
            for obj in model.objects()
        }

    def object_id(number: int) -> str:
        current = proj.find_device_by_node_id(device.node_id)
        assert current is not None
        return next(co.id for co in current.com_objects if co.number == number)

    before = flags()
    # Time, date and temperature are read at start; the project shows no such flag.
    assert before[0][0] and before[1][0] and before[14][0]
    current = proj.find_device_by_node_id(device.node_id)
    assert current is not None
    transmit = not before[14][1]
    proj.set_flag(current, object_id(14), "transmit", transmit)
    after = flags()
    assert after[14] == (True, transmit)
    assert {n: f for n, f in after.items() if n != 14} == {
        n: f for n, f in before.items() if n != 14
    }
    current = proj.find_device_by_node_id(device.node_id)
    assert current is not None
    proj.set_flag(current, object_id(0), "read_on_init", True)
    proj.set_flag(current, object_id(0), "read_on_init", False)
    assert flags()[0][0] is False


@pytest.mark.asyncio
async def test_recovery_gives_the_device_its_configuration_back(
    project: tuple[ProjectService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Replaces the configuration of 1.1.9: runs last.
    if not ORACLE.is_file():
        pytest.skip("Optional compiler output is not installed")
    from types import SimpleNamespace

    from xknxeditor.app.plugins.recover.service import RecoverService
    from xknxeditor.vendor.lkext.smartsensor import recover

    proj, _folder = project
    device = next(d for d in _sensors(proj) if d.individual_address == "1.1.9")
    image = recover.DeviceImage.from_output(read_x19(ORACLE.read_bytes()))

    async def read_device(programmer: object) -> recover.DeviceImage:
        return image

    monkeypatch.setattr(recover, "read_device", read_device)
    probed: list[bool] = []
    programmer = SimpleNamespace(skip_property_verify_probe=lambda: probed.append(True))
    read = await lkext.PROVIDER.read_device(programmer, device)
    assert probed == [True]
    assert read.snapshot == image.to_bytes()

    def links(node_id: int) -> set[tuple[int, int, bool]]:
        current = proj.find_device_by_node_id(node_id)
        assert current is not None
        return {
            (co.number, ga.raw, link.is_sending)
            for co in current.com_objects
            if co.db_id is not None
            for link in proj.get_links_for_com_object(co.db_id)
            if (ga := proj.get_group_address(link.group_address_id)) is not None
        }

    before = links(device.node_id)
    assert before == {
        (link.group_object_number, link.group_address, link.sending)
        for link in read.communication.links
    }
    with zipfile.ZipFile(SOURCE) as archive:
        stored = archive.read("P-044D/BinaryData/P-044D-0_DI-9_244.5FInfo.dat")
    _blob, original = lkext._open(stored)  # pyright: ignore[reportPrivateUsage]
    # A recovered configuration takes the character set imported as product data.
    lkext.PROVIDER.import_product_data((str(SOURCE),))
    service = SimpleNamespace(_api=SimpleNamespace(project=proj), _log=None)
    recovered = SimpleNamespace(
        native_image=None, native_data=read.snapshot, links=read.communication.links
    )
    result = RecoverService._apply_native(service, device, recovered, device.app)  # pyright: ignore[reportArgumentType, reportPrivateUsage]
    assert result is not None
    current, slots = result
    RecoverService._apply_links(service, current, recovered, slots)  # pyright: ignore[reportArgumentType, reportPrivateUsage]
    assert links(device.node_id) == before
    # The device keeps no update flag: the reconstruction sets it as the plug-in does.
    _blob, model = lkext._open(  # pyright: ignore[reportPrivateUsage]
        proj.device_binary_data(current, lkext.BLOB_NAME) or b""
    )
    assert {
        o.number: dataclasses.replace(o.flags, update=False) for o in model.objects()
    } == {
        o.number: dataclasses.replace(o.flags, update=False) for o in original.objects()
    }
    assert [o.reference for o in lkext.PROVIDER.read(current).objects] == [
        o.reference for o in lkext.PROVIDER.decode(device, stored).objects
    ]
    communication = proj.group_communication_for(current)
    assert communication is not None
    assert lkext.PROVIDER.compile(current, communication).blocks


def test_a_device_image_imports_as_its_configuration(
    project: tuple[ProjectService, Path],
) -> None:
    # Replaces the configuration of 1.1.9 again: runs after the recovery.
    if not ORACLE.is_file():
        pytest.skip("Optional compiler output is not installed")
    proj, _folder = project
    device = next(d for d in _sensors(proj) if d.individual_address == "1.1.9")
    communication = proj.group_communication_for(device)
    assert communication is not None
    before = {
        (link.com_object_ref_id, link.group_address, link.sending)
        for link in communication.links
    }
    lkext.PROVIDER.import_product_data((str(SOURCE),))
    capabilities = proj.plugin_capabilities(device)
    assert capabilities is not None and capabilities.compiled_file_import

    assert proj.import_plugin_project(device, ORACLE.read_bytes()) == []
    current = proj.find_device_by_node_id(device.node_id)
    assert current is not None
    communication = proj.group_communication_for(current)
    assert communication is not None
    assert {
        (link.com_object_ref_id, link.group_address, link.sending)
        for link in communication.links
    } == before
    assert lkext.PROVIDER.compile(current, communication).blocks
