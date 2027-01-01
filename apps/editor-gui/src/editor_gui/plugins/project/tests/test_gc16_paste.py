"""An MDT DALI gateway that has lamps keeps their names, groups and types on each of its DALI
channels when a configuration is pasted; everything else comes from the source."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client

from editor_gui.plugins.project.tests.gc16_support import APP, NAME, SECOND, XML
from xknxeditor.app.device import Device
from xknxeditor.app.plugin_blob_readers.dali_backup import gc16
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.views import RemovedLink
from xknxeditor.dali.backup_store import (
    BackupStore,
    dump_backup_store,
    load_backup_store,
)
from xknxeditor.prod import parse_application_xml
from xknxeditor.proj.models import Device as DeviceRow

MDT = ("M-0083_A-0155-40-0000", "M-0083_A-0154-40-0000")
NAMES = (NAME, SECOND)
SINGLE = "16"
# The ECG module of each channel (two ECGs on the first, one on the second).
ECG_MODULES = (2, 3)
GROUP_NAME = "MD-1_M-1_MI-1_P-1_R-1"
MODES = ("P-1_R-1", "P-2_R-2")

type Lamp = tuple[str, str, str]  # name, group, type
OWN: Lamp = ("Own", SINGLE, "6")
FOREIGN: Lamp = ("Foreign", "1", "8")


def _gateway_xml(app_id: str) -> str:
    """The application with a group object for each ECG that is in no group."""
    xml = XML
    for md, number in ((f"{APP}_MD-2", 10), (f"{APP}_MD-3", 20)):
        start = xml.index(f'<ModuleDef Id="{md}"')
        end = xml.index("</ModuleDef>", start)
        module = (
            xml[start:end]
            .replace(
                "</ParameterRefs></Static>",
                f'</ParameterRefs><ComObjects><ComObject Id="{md}_O-0-1" Name="Switch"'
                f' Text="Switch" Number="{number}" BaseNumber="{md}_A-2" FunctionText="Lamp"'
                ' ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled"'
                ' CommunicationFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled"'
                ' ReadOnInitFlag="Disabled" /></ComObjects><ComObjectRefs>'
                f'<ComObjectRef Id="{md}_O-0-1_R-1" RefId="{md}_O-0-1" /></ComObjectRefs>'
                "</Static>",
            )
            .replace(
                "</ParameterBlock>",
                f'<choose ParamRefId="{md}_P-2_R-2"><when test="{SINGLE}">'
                f'<ComObjectRefRef RefId="{md}_O-0-1_R-1" /></when></choose>'
                "</ParameterBlock>",
            )
        )
        xml = xml[:start] + module + xml[end:]
    return xml.replace(APP, app_id).replace('RefId="M-006C"', 'RefId="M-0083"')


@pytest.fixture(params=MDT)
def project(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ProjectService]:
    app = parse_application_xml(_gateway_xml(request.param).encode(), "M-0083")[0]
    monkeypatch.setattr(ProjectService, "_resolve_app", lambda *_args: app)
    monkeypatch.setattr(ProjectService, "_application_source", lambda *_args: None)
    service = _build_ctx(tmp_path).api.project
    service.new(tmp_path / "gateways.xknx")
    yield service
    service.close()


def _device(project: ProjectService, node_id: int) -> Device:
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _refs(app_id: str, channel: int, ecg: int = 0) -> list[str]:
    module = f"{app_id}_MD-{ECG_MODULES[channel]}_M-{ecg + 1}_MI-1"
    return [f"{module}_P-{n}_R-{n}" for n in (1, 2, 3)]


def _saved(channel: int, lamp: Lamp, *, found: bool) -> bytes:
    store = BackupStore.defaults(individual_address="1.1.1", project="P")
    store.groups[0].description = f"Group of {lamp[0]}"
    ecg = store.ecgs[0]
    ecg.description, ecg.groupindex, ecg.type = lamp[0], int(lamp[1]), int(lamp[2])
    if found:
        ecg.short_address = 7
        gear = store.devecgs[7]
        gear.type, gear.short_address, gear.long_address = 6, 7, 0xABC000 + channel
    return dump_backup_store(store)


def _gateway(
    project: ProjectService,
    name: str,
    lamp: Lamp | None,
    channels: tuple[int, ...] = (0, 1),
    *,
    data: bool = True,
    found: bool = True,
) -> int:
    """A gateway with ``lamp`` as the first ECG of ``channels``, in the parameters and, with
    ``data``, in the saved DALI data."""
    app: Any = project._resolve_app("", "")
    node_id = project.add_device("P-1", "HP-1", name, app)
    assert node_id is not None and project._pid is not None
    if lamp is None:
        return node_id
    values = {f"{app.id}_{GROUP_NAME}": f"Group of {lamp[0]}"}
    for channel in channels:
        values |= zip(_refs(app.id, channel), lamp, strict=True)
    project.edit_params(_device(project, node_id), list(values.items()), mode="raw")
    for channel in channels if data else ():
        project._svc.upsert_device_binary_data(
            project._pid, node_id, NAMES[channel], _saved(channel, lamp, found=found)
        )
    project._bump()
    return node_id


def _lamp(project: ProjectService, node_id: int, channel: int) -> Lamp:
    """The first ECG of ``channel`` in the parameters."""
    device = _device(project, node_id)
    assert device.app is not None
    name, group, kind = (
        device.get_param_value(ref) or "" for ref in _refs(device.app.id, channel)
    )
    return name, group, kind


def _entries(project: ProjectService, node_id: int) -> dict[str, bytes]:
    assert project._pid is not None
    row = project._svc.row(project._pid, DeviceRow, node_id)
    assert row is not None
    return {entry.name: bytes(entry.data) for entry in row.binary_data}


def _saved_lamp(project: ProjectService, node_id: int, channel: int) -> Lamp:
    ecg = load_backup_store(_entries(project, node_id)[NAMES[channel]]).ecgs[0]
    return ecg.description, str(ecg.groupindex), str(ecg.type)


def _link(project: ProjectService, node_id: int, address: int) -> dict[int, list[int]]:
    """Link every group object of the gateway to a group address of its own."""
    for co in _device(project, node_id).get_visible_com_objects():
        group = project.create_group_address_value(address + co.number, "Lamp")
        assert co.db_id is not None and group is not None
        project.link_com_object_to_ga(co.db_id, group, is_sending=True)
    return _links(project, node_id)


def _links(project: ProjectService, node_id: int) -> dict[int, list[int]]:
    return {
        co.number: [
            link.group_address_id for link in project.get_links_for_com_object(co.db_id)
        ]
        for co in _device(project, node_id).get_visible_com_objects()
        if co.db_id is not None
    }


def _paste(
    project: ProjectService, source: int, target: int, **options: Any
) -> list[str]:
    """What was told that the target did not get."""
    clip = project.copy_device_config(source)
    assert clip is not None
    lost: list[str] = []
    assert project.paste_device_config(
        target, clip, on_lost=lambda _device, what: lost.append(what), **options
    )[0]
    return lost


def _data_lost(*channels: int) -> list[str]:
    return [S.COPY_LOST_PLUGIN_DATA.format(name=NAMES[n]) for n in channels]


@pytest.mark.parametrize("channels", [(0,), (0, 1)], ids=["one", "two"])
@pytest.mark.parametrize("links", [False, True], ids=["without links", "with links"])
def test_the_target_keeps_its_lamps_and_their_links(
    project: ProjectService, channels: tuple[int, ...], links: bool
) -> None:
    source = _gateway(project, "Source", FOREIGN, channels)
    target = _gateway(project, "Target", OWN, channels)
    linked = _link(project, target, 0x0A00)
    assert list(linked) == [11, 21][: len(channels)]
    data = _entries(project, target)
    removed: list[RemovedLink] = []
    steps = len(project.history())

    lost = _paste(project, source, target, include_links=links, removed=removed)

    assert len(project.history()) == steps + 1
    assert lost == [S.COPY_LOST_DALI_DEVICES, *_data_lost(*channels)]
    assert removed == []
    assert _links(project, target) == linked
    for channel in channels:
        assert _lamp(project, target, channel) == OWN
        assert _saved_lamp(project, target, channel) == OWN
    # The names of the groups still come from the source, in the saved data too.
    device = _device(project, target)
    assert device.app is not None
    assert device.get_param_value(f"{device.app.id}_{GROUP_NAME}") == "Group of Foreign"
    store = load_backup_store(_entries(project, target)[NAME])
    assert store.groups[0].description == "Group of Foreign"
    assert store.devecgs[7].long_address == 0xABC000
    after = _entries(project, target)

    assert project.undo()
    assert _entries(project, target) == data
    assert _links(project, target) == linked
    assert project.redo()
    assert _entries(project, target) == after
    assert [_lamp(project, target, channel) for channel in channels] == (
        [OWN] * len(channels)
    )


@pytest.mark.parametrize("own", [0, 1])
def test_each_channel_is_decided_on_its_own(project: ProjectService, own: int) -> None:
    source = _gateway(project, "Source", FOREIGN)
    target = _gateway(project, "Target", OWN, (own,))
    other = 1 - own

    lost = _paste(project, source, target)

    assert S.COPY_LOST_DALI_DEVICES in lost
    assert _lamp(project, target, own) == _saved_lamp(project, target, own) == OWN
    assert _lamp(project, target, other) == FOREIGN
    assert _saved_lamp(project, target, other) == FOREIGN


def test_a_gateway_without_lamps_gets_all_of_the_source(
    project: ProjectService,
) -> None:
    source = _gateway(project, "Source", FOREIGN)
    target = _gateway(project, "Target", OWN, data=False)
    _paste(project, source, target)
    for channel in (0, 1):
        assert _lamp(project, target, channel) == FOREIGN
        assert _saved_lamp(project, target, channel) == FOREIGN


def test_planned_lamps_are_no_lamps_found_on_the_line(project: ProjectService) -> None:
    source = _gateway(project, "Source", FOREIGN)
    target = _gateway(project, "Target", OWN, found=False)
    assert _paste(project, source, target) == _data_lost(0, 1)
    assert _lamp(project, target, 0) == _lamp(project, target, 1) == FOREIGN


def test_data_that_cannot_be_read_may_name_lamps(project: ProjectService) -> None:
    source = _gateway(project, "Source", FOREIGN)
    target = _gateway(project, "Target", OWN, (0,))
    assert project._pid is not None
    project._svc.upsert_device_binary_data(project._pid, target, NAME, b"no XML")
    project._bump()
    _paste(project, source, target)
    assert _lamp(project, target, 0) == OWN
    assert _entries(project, target)[NAME] == b"no XML"


@pytest.mark.parametrize(
    ("lamp", "found", "told"),
    [
        (None, False, False),
        (("", "32", "6"), False, False),
        (("", "32", "6"), True, True),
        (("Lamp", "32", "6"), False, True),
        (("", "1", "6"), False, True),
        (("", "32", "8"), False, True),
    ],
    ids=["nothing", "defaults", "found", "name", "group", "type"],
)
def test_it_is_told_when_the_source_had_lamps(
    project: ProjectService, lamp: Lamp | None, found: bool, told: bool
) -> None:
    source = _gateway(project, "Source", lamp, data=found, found=found)
    target = _gateway(project, "Target", OWN)
    lost = _paste(project, source, target)
    assert (S.COPY_LOST_DALI_DEVICES in lost) == told
    assert _lamp(project, target, 0) == OWN


def test_the_source_counts_only_on_the_channels_with_lamps_of_the_target(
    project: ProjectService,
) -> None:
    source = _gateway(project, "Source", FOREIGN, (1,), data=False)
    target = _gateway(project, "Target", OWN, (0,))
    assert _paste(project, source, target) == []


def test_without_parameters_nothing_is_left_out(project: ProjectService) -> None:
    source = _gateway(project, "Source", FOREIGN)
    target = _gateway(project, "Target", OWN)
    clip = project.copy_device_config(source)
    assert clip is not None
    before, lost = _entries(project, target), list[str]()
    assert project.paste_device_config(
        target,
        clip,
        include_params=False,
        on_lost=lambda _device, what: lost.append(what),
    )[0]
    assert lost == []
    assert _entries(project, target) == before


def test_what_makes_a_channel_one_with_lamps(project: ProjectService) -> None:
    node_id = _gateway(project, "Gateway", OWN)
    first, second = project._binary_entries(node_id).values()
    assert gc16.channels_with_lamps((first, second)) == {0, 1}
    store = BackupStore.defaults(individual_address="1.1.1")
    empty = replace(first, data=dump_backup_store(store))
    assert gc16.channels_with_lamps((empty, second)) == {1}
    assert gc16.channels_with_lamps((replace(first, data=b""),)) == set()
    assert gc16.channels_with_lamps((replace(first, name="Store"),)) == set()
    # Found on the line, but no ECG yet.
    store.devecgs[3].type = 6
    found = replace(first, data=dump_backup_store(store))
    assert gc16.channels_with_lamps((found,)) == {0}
    # An ECG of the project with an address, without the table of the lamps found.
    store.devecgs[3].type = -1
    store.ecgs[3].short_address = 0
    assigned = replace(first, data=dump_backup_store(store))
    assert gc16.channels_with_lamps((assigned,)) == {0}


async def test_an_mcp_client_is_told_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = parse_application_xml(_gateway_xml(MDT[0]).encode(), "M-0083")[0]
    monkeypatch.setattr(ProjectService, "_resolve_app", lambda *_args: app)
    monkeypatch.setattr(ProjectService, "_application_source", lambda *_args: None)
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "mcp.xknx")
    try:
        source = _gateway(project, "Source", FOREIGN)
        target = _gateway(project, "Target", OWN)
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client,
                "project_copy_device_configuration",
                source_node_id=source,
                target_node_ids=[target],
            )
        (item,) = result["items"]
        label = f"{_device(project, source).individual_address} Source"
        assert item["ok"] and item["removed_links"] == []
        assert item["not_copied"] == [
            {"device": label, "what": what}
            for what in (S.COPY_LOST_DALI_DEVICES, *_data_lost(0, 1))
        ]
        assert _lamp(project, target, 0) == _lamp(project, target, 1) == OWN
    finally:
        project.close()
