"""What every copy of a device has besides its parameters and links: the IP settings (with a new
address in place of a fixed one, without the MAC address), the names of the channels and the texts
of the additional addresses."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.additional_addresses_support import _app
from editor_gui.plugins.project.tests.replace_device_support import _plugin
from xknxeditor.app.device import device_label
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.extended_copy import ExtendedCopyOptions, SourceKind
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.carry_over import shortfall_text
from xknxeditor.proj.core.paste import PasteOptions
from xknxeditor.proj.models import Device as DeviceRow

_CHANNELS = (
    '<ChannelInstances><ChannelInstance Id="CI-1" RefId="CH-1" Name="Door" IsActive="true" />'
    '<ChannelInstance Id="CI-2" RefId="CH-2" Description="Left" /></ChannelInstances>'
)

Lost = list[tuple[str, str]]


@pytest.fixture
def proj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    monkeypatch.setattr(
        service._catalog, "hardware_is_ip_enabled", lambda ref: ref != "HP-Wired"
    )
    monkeypatch.setattr(service._catalog, "ip_config", lambda _ref: "Tool")
    return service


def _device(proj: ProjectService, name: str = "Router", program: str = "HP-1") -> int:
    node_id = proj.add_device("P-1", program, name, _app(2))
    assert node_id is not None
    return node_id


def _fixed(
    proj: ProjectService,
    node_id: int,
    address: str = "10.0.0.7",
    mask: str | None = "255.255.255.0",
    gateway: str | None = "10.0.0.1",
) -> None:
    assert (
        proj.set_ip_settings(
            node_id,
            assign="Fixed",
            ip_address=address,
            subnet_mask=mask,
            default_gateway=gateway,
        )
        is None
    )


def _row(proj: ProjectService, node_id: int) -> DeviceRow:
    assert proj._pid is not None
    row = proj._svc.row(proj._pid, DeviceRow, node_id)
    assert row is not None
    return row


def _set(proj: ProjectService, node_id: int, **values: Any) -> None:
    """Store what an import brings along."""
    assert proj._pid is not None
    proj._svc.set_fields(proj._pid, [["device", node_id, values]])
    proj._bump()


def _texts(proj: ProjectService, node_id: int) -> list[tuple[str, str, str]]:
    return [
        (entry.name, entry.description, entry.comment)
        for entry in _row(proj, node_id).additional_addresses
    ]


def _duplicate(proj: ProjectService, node_id: int, lost: Lost, count: int) -> list[int]:
    return proj.clone_device(node_id, count, on_lost=lambda d, w: lost.append((d, w)))


def _paste(proj: ProjectService, node_id: int, lost: Lost, count: int) -> list[int]:
    segment = proj.device_segments()[node_id]
    return proj.paste(
        "device",
        [node_id],
        PasteTarget("segment", segment),
        PasteOptions(count=count),
        on_lost=lambda d, w: lost.append((d, w)),
    )


def _extended(proj: ProjectService, node_id: int, lost: Lost, count: int) -> list[int]:
    return proj.extended_copy(
        [node_id],
        ExtendedCopyOptions(source=SourceKind.DEVICES, count=count),
        on_lost=lambda d, w: lost.append((d, w)),
    )


Copy = Callable[[ProjectService, int, Lost, int], list[int]]
every_copy = pytest.mark.parametrize("copy", [_duplicate, _paste, _extended])


@every_copy
def test_copies_have_the_ip_settings_with_an_address_of_their_own(
    proj: ProjectService, copy: Copy
) -> None:
    source = _device(proj)
    _fixed(proj, source)
    # Taken: by another device, and as the one a device was last assigned.
    _fixed(proj, _device(proj, "Other"), "10.0.0.8")
    proj.set_ip_settings(_device(proj, "Automatic"), ip_address="10.0.0.10")
    _set(
        proj, source, ip_config={**_row(proj, source).ip_config, "MACAddress": "00:01"}
    )
    before = proj.cursor
    lost: Lost = []

    copies = copy(proj, source, lost, 2)

    def configs() -> list[Any]:
        return [_row(proj, node_id).ip_config for node_id in copies]

    wanted = [
        {
            "Assign": "Fixed",
            "IPAddress": address,
            "SubnetMask": "255.255.255.0",
            "DefaultGateway": "10.0.0.1",
        }
        for address in ("10.0.0.9", "10.0.0.11")
    ]
    assert configs() == wanted
    assert lost == []
    assert _row(proj, source).ip_config["IPAddress"] == "10.0.0.7"

    proj.undo()
    assert proj.cursor == before
    assert not {d.node_id for d in proj.devices} & set(copies)
    proj.redo()
    assert configs() == wanted


@every_copy
def test_an_assigned_address_stays_with_its_device(
    proj: ProjectService, copy: Copy
) -> None:
    source = _device(proj)
    _set(
        proj,
        source,
        ip_config={
            "Assign": "Auto",
            "IPAddress": "10.0.0.7",
            "SubnetMask": "255.255.255.0",
            "DefaultGateway": "255.255.255.255",
            "MACAddress": "00:01",
        },
    )
    lost: Lost = []
    (new,) = copy(proj, source, lost, 1)
    assert _row(proj, new).ip_config == {
        "Assign": "Auto",
        "SubnetMask": "255.255.255.0",
    }
    assert lost == []


@pytest.mark.parametrize(
    ("address", "mask"),
    [
        # Which addresses belong to its network is not known.
        ("10.0.0.7", None),
        # The other address of the network is the one of the gateway.
        ("10.0.0.2", "255.255.255.252"),
    ],
)
def test_a_copy_that_finds_no_fixed_address_says_so(
    proj: ProjectService, address: str, mask: str | None
) -> None:
    source = _device(proj)
    _fixed(proj, source, address, mask)
    lost: Lost = []
    (new,) = _duplicate(proj, source, lost, 1)
    config = _row(proj, new).ip_config
    assert config is not None
    assert "IPAddress" not in config
    assert (config["Assign"], config.get("SubnetMask")) == ("Fixed", mask)
    label = f"{proj.find_device_by_node_id(source).individual_address} Router"
    assert lost == [(label, M.CONFIGURE_IP_ADDRESS)]


def test_a_fixed_address_that_is_missing_is_nothing_to_tell(
    proj: ProjectService,
) -> None:
    source = _device(proj)
    proj.set_ip_settings(source, assign="Fixed")
    lost: Lost = []
    (new,) = _duplicate(proj, source, lost, 1)
    assert _row(proj, new).ip_config == {"Assign": "Fixed"}
    assert lost == []


def test_an_address_the_application_sets_is_not_copied(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _device(proj)
    _fixed(proj, source)
    monkeypatch.setattr(proj._catalog, "ip_config", lambda _ref: "Custom")
    (new,) = _duplicate(proj, source, [], 1)
    assert "IPAddress" not in (_row(proj, new).ip_config or {})


def test_the_ip_settings_of_a_device_that_shows_none_are_named(
    proj: ProjectService,
) -> None:
    source = _device(proj, "Dimmer", "HP-Wired")
    lost: Lost = []
    (new,) = _duplicate(proj, source, lost, 1)
    assert lost == []
    _set(proj, source, ip_config={"Assign": "Fixed", "IPAddress": "10.0.0.7"})
    (new,) = _duplicate(proj, source, lost, 1)
    assert _row(proj, new).ip_config is None
    assert [what for _, what in lost] == [M.CONFIGURE_IP_CONFIG]


@every_copy
def test_copies_have_the_channel_names_and_the_texts_of_additional_addresses(
    proj: ProjectService, copy: Copy
) -> None:
    source = _device(proj)
    assert proj._pid is not None
    proj._svc.set_additional_address_name(proj._pid, source, 1, "Laptop")
    proj._svc.set_additional_address_description(proj._pid, source, 2, "Server")
    _set(proj, source, extra_subtrees={"ChannelInstances": _CHANNELS})
    taken = {entry.address for entry in proj.additional_addresses(source)}
    lost: Lost = []

    (new,) = copy(proj, source, lost, 1)

    def check() -> None:
        assert _texts(proj, new) == [("Laptop", "", ""), ("", "Server", "")]
        # Its own addresses.
        own = {entry.address for entry in proj.additional_addresses(new)}
        assert len(own) == 2 and None not in own and not own & taken
        assert _row(proj, new).extra_subtrees == {"ChannelInstances": _CHANNELS}

    check()
    assert lost == []
    proj.undo()
    assert proj.find_device_by_node_id(new) is None
    proj.redo()
    check()


def test_a_copy_without_parameters_does_not_say_which_channels_are_active(
    proj: ProjectService,
) -> None:
    source = _device(proj)
    _set(proj, source, extra_subtrees={"ChannelInstances": _CHANNELS})
    (new,) = proj.clone_device(source, include_params=False)
    channels = (_row(proj, new).extra_subtrees or {})["ChannelInstances"]
    assert 'Name="Door"' in channels and 'Description="Left"' in channels
    assert "IsActive" not in channels


@pytest.mark.parametrize("raw", ["<ChannelInstances", "<ChannelInstances />"])
def test_channels_that_hold_nothing_are_left_out(
    proj: ProjectService, raw: str
) -> None:
    source = _device(proj)
    _set(proj, source, extra_subtrees={"ChannelInstances": raw})
    (new,) = _duplicate(proj, source, [], 1)
    assert _row(proj, new).extra_subtrees is None


def test_a_copy_on_no_line_keeps_the_texts_for_later(proj: ProjectService) -> None:
    source = _device(proj)
    assert proj._pid is not None
    proj._svc.set_additional_address_name(proj._pid, source, 2, "Laptop")
    building = proj.create_space(None, "Building", "House")
    space = proj.create_space(building, "Room", "Hall")
    lost: Lost = []
    (new,) = proj.paste(
        "device",
        [source],
        PasteTarget("space", space),
        PasteOptions(),
        on_lost=lambda d, w: lost.append((d, w)),
    )
    assert proj.device_segments().get(new) is None
    assert _texts(proj, new) == [("", "", ""), ("Laptop", "", "")]
    assert [a.address for a in _row(proj, new).additional_addresses] == [None, None]
    # Only the line is told, not the texts.
    assert lost == [("1.1.1 Router", shortfall_text("current_line"))]


def test_texts_without_room_for_the_additional_addresses_are_named(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _device(proj)
    assert proj._pid is not None
    proj._svc.set_additional_address_name(proj._pid, source, 1, "Laptop")
    real = proj._svc._line_numbers_in_use
    # One number is left, for the copy itself.
    monkeypatch.setattr(
        proj._svc,
        "_line_numbers_in_use",
        lambda state, line, **kw: real(state, line, **kw) | set(range(3, 256)),
    )
    lost: Lost = []
    (new,) = _duplicate(proj, source, lost, 1)
    assert _texts(proj, new) == []
    assert [what for _, what in lost] == [M.CONFIGURE_ADDITIONAL_ADDRESSES]


@every_copy
def test_tunnel_settings_are_named_and_passwords_stay_with_the_source(
    proj: ProjectService, copy: Copy
) -> None:
    source = _device(proj)
    interface = '<BusInterface RefId="BI-1" Password="secret" PasswordHash="abc"{} />'
    lost: Lost = []
    for text, named in (("", []), (' Name="Laptop"', [M.TOOLS_REPLACE_TUNNELS])):
        raw = f"<BusInterfaces>{interface.format(text)}</BusInterfaces>"
        _set(proj, source, extra_subtrees={"BusInterfaces": raw})
        (new,) = copy(proj, source, lost, 1)
        assert "secret" not in str(_row(proj, new).extra_subtrees)
        assert [what for _, what in lost] == named


def test_a_replacement_has_none_of_this_from_its_template(proj: ProjectService) -> None:
    target, template = _device(proj, "Old"), _device(proj, "Template")
    assert proj._pid is not None
    _fixed(proj, template)
    proj._svc.set_additional_address_name(proj._pid, template, 1, "Laptop")
    _set(
        proj,
        template,
        extra_subtrees={
            "ChannelInstances": _CHANNELS,
            "BusInterfaces": '<BusInterfaces><BusInterface Name="A" /></BusInterfaces>',
        },
    )
    _, errors = _plugin(proj).tools_replace_device(target, template)
    assert errors == []
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    row = _row(proj, new)
    assert not row.ip_config and not row.extra_subtrees
    assert _texts(proj, new) == [("", "", ""), ("", "", "")]


def _told(plugin: ProjectPlugin) -> list[str]:
    told: list[str] = []
    plugin._api.tell_refused = lambda reason: told.append(reason or "")  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return told


def _new_ips(proj: ProjectService, before: set[int]) -> str:
    items = [
        f"{address} ({device_label(proj.find_device_by_node_id(node_id))})"
        for node_id, address in proj.new_ip_addresses(before).items()
    ]
    return S.COPY_NEW_IP.format(items=", ".join(items))


def test_the_new_fixed_addresses_are_told(proj: ProjectService) -> None:
    source = _device(proj)
    _fixed(proj, source)
    plugin = _plugin(proj)
    told = _told(plugin)
    segment = proj.device_segments()[source]

    before = {source}
    plugin._on_duplicate_config(source, True, False)
    assert told.pop() == _new_ips(proj, before)
    assert list(proj.new_ip_addresses(before).values()) == ["10.0.0.8"]

    before = {d.node_id for d in proj.devices}
    target, options = PasteTarget("segment", segment), PasteOptions(count=2)
    assert plugin._paste("device", [source], target, options) is None
    assert told.pop() == _new_ips(proj, before)
    assert list(proj.new_ip_addresses(before).values()) == ["10.0.0.9", "10.0.0.10"]

    before = {d.node_id for d in proj.devices}
    results: list[object] = []
    plugin._on_extended_copy(
        [source],
        ExtendedCopyOptions(source=SourceKind.DEVICES),
        False,
        results.append,
    )
    assert results == [(1, [_new_ips(proj, before)])]

    # Of many only the first are named.
    before = {d.node_id for d in proj.devices}
    assert plugin._paste("device", [source], target, PasteOptions(count=11)) is None
    (text,) = told
    assert text.count("10.0.0.") == 10 and "…" in text


def test_a_copy_without_a_fixed_address_is_nothing_to_tell(
    proj: ProjectService,
) -> None:
    source = _device(proj)
    proj.set_ip_settings(source, ip_address="10.0.0.7")
    plugin = _plugin(proj)
    told = _told(plugin)
    plugin._on_duplicate_config(source, True, False)
    assert told == []


def test_the_step_of_a_copy_has_only_what_earlier_versions_read(
    proj: ProjectService,
) -> None:
    """They cannot undo a step with a field they do not know."""
    source = _device(proj)
    _fixed(proj, source)
    _set(proj, source, extra_subtrees={"ChannelInstances": _CHANNELS})
    assert proj._pid is not None
    (plain,) = (
        entry.data
        for entry in proj._svc.history(proj._pid)
        if entry.event_type == "AddDevice"
    )
    _duplicate(proj, source, [], 1)
    (step,) = (
        entry.data["events"]
        for entry in proj._svc.history(proj._pid)
        if entry.event_type == "Composite"
    )
    assert {event["type"] for event in step} == {"AddDevice", "SetFields"}
    (added,) = (e["data"] for e in step if e["type"] == "AddDevice")
    assert set(added) == set(plain)
