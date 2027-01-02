"""Configured connections: their connection strings, the address check, names, the same
interface and the BusConnections XML import and export (#351)."""

from __future__ import annotations

from dataclasses import replace

import pytest
from xknx.exceptions import ConversionError, XKNXException
from xknx.io.util import validate_ip
from xknx.knxip import HPAI

from xknxeditor.app.plugins.connection.configured import (
    ConfiguredConnection,
    Conflict,
    export_xml,
    find_same,
    host_error,
    host_valid,
    import_xml,
    merge_changes,
    merge_imported,
    parse_fields,
    parse_parameter,
    unique_name,
)
from xknxeditor.app.plugins.connection.messages import S

# As a configured connection file of the reference holds them.
_TCP = (
    'Type=IpTunneling;HostAddress=192.168.16.103;ProtocolType=Tcp;Name="IP Tunneling"'
)
_UDP = (
    "Type=IpTunneling;HostAddress=192.168.16.103;ProtocolType=Udp;"
    'Name="IP Tunneling UDP"'
)


def test_the_connection_string_leaves_the_defaults_out() -> None:
    plain = ConfiguredConnection("Home", "192.168.0.221")
    assert (
        plain.to_parameter() == "Type=IpTunneling;HostAddress=192.168.0.221;Name=Home"
    )
    assert plain.endpoint == "192.168.0.221"
    other = ConfiguredConnection("Brücktal", "192.168.97.24", 3700, "Udp", use_nat=True)
    assert other.to_parameter() == (
        "Type=IpTunneling;HostAddress=192.168.97.24;IpPort=3700;ProtocolType=Udp;"
        "UseNat=True;Name=Brücktal"
    )
    assert other.endpoint == "192.168.97.24:3700"
    # NAT only for UDP
    tcp = ConfiguredConnection("A", "h", protocol="Tcp", use_nat=True)
    assert "UseNat" not in tcp.to_parameter()


def test_names_are_quoted_as_needed() -> None:
    assert (
        ConfiguredConnection("IP Tunneling", "h")
        .to_parameter()
        .endswith('Name="IP Tunneling"')
    )
    assert (
        ConfiguredConnection('Say "hi"', "h")
        .to_parameter()
        .endswith("Name='Say \"hi\"'")
    )
    both = ConfiguredConnection('It\'s "x"', "h").to_parameter()
    assert both.endswith('Name="It\'s ""x"""')
    assert parse_parameter(both) == ConfiguredConnection('It\'s "x"', "h")


@pytest.mark.parametrize(
    "connection",
    [
        ConfiguredConnection("IP Tunneling", "192.168.16.103"),
        ConfiguredConnection("a;b=c", "knx.example.com", 1234, "Tcp"),
        ConfiguredConnection("", "10.0.0.1", protocol="Udp", use_nat=True),
    ],
)
def test_a_connection_string_reads_back(connection: ConfiguredConnection) -> None:
    assert parse_parameter(connection.to_parameter()) == connection


def test_the_reference_strings_are_read() -> None:
    assert parse_parameter(_TCP) == ConfiguredConnection(
        "IP Tunneling", "192.168.16.103", protocol="Tcp"
    )
    assert parse_parameter(_UDP) == ConfiguredConnection(
        "IP Tunneling UDP", "192.168.16.103", protocol="Udp"
    )
    # Keys in any case, the port as this editor wrote it before.
    assert parse_parameter("type=iptunneling;hostaddress=h;Port=3672") == (
        ConfiguredConnection("", "h", 3672)
    )
    assert parse_fields('A=1; B = "x;y" ;C') == {"a": "1", "b": "x;y"}


@pytest.mark.parametrize(
    "text", ["Type=Usb;DevicePath=x", "Type=IpTunneling;Name=x", "", "garbage"]
)
def test_no_tunnelling_connection(text: str) -> None:
    assert parse_parameter(text) is None


def test_the_older_notation_is_read() -> None:
    """As ETS 5 stores a connection: no ``Type``, the address as ``IpAddr`` (#2296)."""
    assert parse_parameter("Name=Example;IpAddr=192.0.2.10;Port=3671;") == (
        ConfiguredConnection("Example", "192.0.2.10", 3671)
    )
    assert parse_parameter('name="My House";ipaddr=" 192.0.2.10 ";port=3700') == (
        ConfiguredConnection("My House", "192.0.2.10", 3700)
    )
    # Fields that are not known in it are not guessed at.
    assert parse_parameter("IpAddr=192.0.2.10;ProtocolType=Tcp;UseNat=True;X=1") == (
        ConfiguredConnection("", "192.0.2.10")
    )


@pytest.mark.parametrize(
    "port",
    ["", ";Port=", ";Port=abc", ";Port=0", ";Port=65536", ";Port=-1", ";Port=²"],
)
def test_the_older_notation_without_a_usable_port_uses_the_default(port: str) -> None:
    assert parse_parameter(f"Name=Example;IpAddr=192.0.2.10{port}") == (
        ConfiguredConnection("Example", "192.0.2.10", 3671)
    )


@pytest.mark.parametrize(
    "text",
    [
        "Name=Example;Port=3671",
        "Name=Example;IpAddr=;Port=3671",
        "Name=Example;IpAddr=192.0.2.300;Port=3671",
        "Name=Example;IpAddr=0.0.0.0;Port=3671",
        "Name=Example;IpAddr=fe80::1;Port=3671",
        "Name=Example;IpAddr=224.0.23.12;Port=3671",
        "Type=Usb;IpAddr=192.0.2.10;Port=3671",
        "Type=IpRouting;IpAddr=192.0.2.10;Port=3671",
        "Type=;IpAddr=192.0.2.10;Port=3671",
        "Type=IpTunneling;IpAddr=192.0.2.10;Port=3671",
        "HostAddress=192.0.2.10;Port=3671",
    ],
)
def test_no_tunnel_in_the_older_notation(text: str) -> None:
    assert parse_parameter(text) is None


@pytest.mark.parametrize(
    ("host", "valid"),
    [
        ("192.168.0.221", True),
        ("knx-gateway.local", True),
        ("gateway", True),
        ("0.0.0.0", False),
        ("255.255.255.255", False),
        ("224.0.23.12", False),
        ("239.255.255.255", False),
        ("192.168.0", False),
        ("192.168.0.300", False),
        ("-bad.example", False),
        ("bad_name", False),
        ("", False),
        ("a" * 256, False),
    ],
)
def test_host_check(host: str, valid: bool) -> None:
    assert host_valid(host) is valid


_IPV6 = ["fe80::1", "::1", "fe80::1%en0", "::ffff:192.0.2.1", "2001:db8::5", "ff02::1"]


@pytest.mark.parametrize("host", [*_IPV6, " fe80::1 ", "[fe80::1]", "[fe80::1]:3700"])
def test_an_ipv6_address_is_refused_with_its_own_reason(host: str) -> None:
    assert not host_valid(host)
    assert host_error(host) == S.CONFIGURED_HOST_IPV6


@pytest.mark.parametrize("host", ["[gateway]", "fe80:::1", "[", "10.0.0.1:3700"])
def test_what_only_looks_like_an_ipv6_address_is_no_valid_address(host: str) -> None:
    assert host_error(host) == S.CONFIGURED_HOST_INVALID


@pytest.mark.parametrize("host", _IPV6)
async def test_xknx_cannot_connect_to_an_ipv6_address(host: str) -> None:
    """Why it is refused. Once this fails, xknx can, and the check may go."""
    if not host.startswith("::ffff:"):  # Linux resolves these to the IPv4 address
        with pytest.raises(XKNXException):
            await validate_ip(host)
    with pytest.raises(ConversionError):
        HPAI(host, 3671).to_knx()


def test_a_stored_ipv6_address_keeps_its_port() -> None:
    stored = "Type=IpTunneling;HostAddress=fe80::1;IpPort=3700;Name=Old"
    connection = parse_parameter(stored)
    assert connection == ConfiguredConnection("Old", "fe80::1", 3700)
    assert connection.to_parameter() == stored
    assert import_xml(export_xml([connection])) == [connection]


def test_unique_names() -> None:
    assert unique_name("IP Tunneling", []) == "IP Tunneling"
    assert unique_name("IP Tunneling", ["IP Tunneling"]) == "IP Tunneling (1)"
    assert (
        unique_name("IP Tunneling", ["IP Tunneling", "IP Tunneling (1)"])
        == "IP Tunneling (2)"
    )


def test_the_same_interface_is_address_and_port() -> None:
    tcp = ConfiguredConnection("A", "192.168.16.103", protocol="Tcp")
    udp = ConfiguredConnection("B", "192.168.16.103", protocol="Udp", use_nat=True)
    assert tcp.same_interface(udp)
    assert not tcp.same_interface(ConfiguredConnection("A", "192.168.16.103", 3672))
    assert find_same([udp], tcp) == 0
    assert find_same([], tcp) is None


def test_export_and_import() -> None:
    connections = [
        ConfiguredConnection("Home", "192.168.0.221", protocol="Tcp"),
        ConfiguredConnection("Brücktal", "192.168.97.24", 3700),
    ]
    data = export_xml(connections)
    assert data.startswith(b"<?xml")
    assert b'xmlns="http://knx.org/xml/busconnections/60"' in data
    assert import_xml(data) == connections
    reference = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<BusConnections xmlns="http://knx.org/xml/busconnections/60">\n'
        f'  <BusConnection ConnectionString="{_TCP.replace(chr(34), "&quot;")}" />\n'
        '  <BusConnection ConnectionString="Type=Usb;DevicePath=x" />\n'
        "</BusConnections>\n"
    ).encode()
    assert import_xml(reference) == [
        ConfiguredConnection("IP Tunneling", "192.168.16.103", protocol="Tcp")
    ]
    with pytest.raises(ValueError):
        import_xml(b"not xml")


def test_imported_connections_are_merged() -> None:
    home = ConfiguredConnection("Home", "192.168.0.221")
    existing = [home]
    imported = [
        ConfiguredConnection(
            "Home", "192.168.0.221", protocol="Tcp"
        ),  # the same: left out
        ConfiguredConnection("Home", "192.168.97.24"),  # another interface: a new name
        ConfiguredConnection("Other", "192.168.0.221"),  # another name: added
    ]
    merged, added = merge_imported(existing, imported)
    assert added == 2
    assert [c.name for c in merged] == ["Home", "Home (1)", "Other"]
    assert existing == [home]


@pytest.mark.parametrize("port", ["²", "9" * 5000], ids=["superscript", "too-long"])
def test_unreadable_port_uses_the_default(port: str) -> None:
    assert parse_parameter(f"Type=IpTunneling;HostAddress=h;IpPort={port}") == (
        ConfiguredConnection("", "h")
    )


_A = ConfiguredConnection("A", "192.0.2.1")
_B = ConfiguredConnection("B", "192.0.2.2")
_C = ConfiguredConnection("C", "192.0.2.3")
_MINE = replace(_A, name="Mine")
_THEIRS = replace(_A, port=3700)


def test_an_entry_keeps_its_key_when_it_is_changed() -> None:
    assert _MINE.key == _A.key != _B.key
    assert ConfiguredConnection("A", "192.0.2.1") == _A
    assert ConfiguredConnection("A", "192.0.2.1").key != _A.key


@pytest.mark.parametrize(
    ("draft", "stored", "merged", "conflicts"),
    [
        ([_A, _B], [_A, _B], [_A, _B], []),
        ([_A, _B, _C], [_A, _B], [_A, _B, _C], []),
        ([_A, _B], [_A, _B, _C], [_A, _B, _C], []),
        ([_MINE, _B], [_A, replace(_B, port=1)], [_MINE, replace(_B, port=1)], []),
        ([_MINE, _B], [_A], [_MINE], []),
        ([_B], [_A], [], []),
        ([_B], [_B], [_B], []),
        ([_MINE, _B], [_MINE, _B], [_MINE, _B], []),
        ([_MINE, _B], [_THEIRS, _B], [_MINE, _B], [Conflict(_MINE, _THEIRS)]),
        ([_B], [_THEIRS, _B], [_THEIRS, _B], [Conflict(None, _THEIRS)]),
        ([_MINE, _B], [_B], [_B, _MINE], [Conflict(_MINE, None)]),
        (
            [_A, _B, replace(_C)],
            [_A, _B, ConfiguredConnection("C", "192.0.2.3")],
            [_A, _B, _C],
            [],
        ),
    ],
    ids=[
        "nothing",
        "added-here",
        "added-elsewhere",
        "different-entries-changed",
        "changed-here-other-deleted-elsewhere",
        "different-entries-deleted",
        "same-entry-deleted",
        "same-change",
        "both-changed",
        "deleted-here-changed-elsewhere",
        "changed-here-deleted-elsewhere",
        "same-added",
    ],
)
def test_changes_made_elsewhere_are_merged(
    draft: list[ConfiguredConnection],
    stored: list[ConfiguredConnection],
    merged: list[ConfiguredConnection],
    conflicts: list[Conflict],
) -> None:
    assert merge_changes([_A, _B], draft, stored) == (merged, conflicts)


def test_an_entry_in_use_here_is_not_dropped_when_deleted_elsewhere() -> None:
    assert merge_changes([_A, _B], [_A, _B], [_B]) == ([_B], [])
    assert merge_changes([_A, _B], [_A, _B], [_B], used=[_A.key]) == (
        [_B, _A],
        [Conflict(_A, None)],
    )


def test_a_control_character_in_a_name_leaves_the_file_readable() -> None:
    connection = ConfiguredConnection(name="Router\x0bhall", host="192.0.2.1")
    (read,) = import_xml(export_xml([connection]))
    assert (read.name, read.host) == ("Router hall", "192.0.2.1")
