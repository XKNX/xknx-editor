"""Native gateway XML preserves values, section names and ordered associations."""

import pytest

from xknxeditor.dali.gira_xml import GatewayXml, ObjectAssociation, parse, serialize


def test_native_layout_round_trip() -> None:
    data = b"""<?xml version="1.0" encoding="UTF-8"?>
    <KnxDaliGateway><DeviceInfo><Application>49184</Application><Version>18</Version><Manufacturer>8</Manufacturer></DeviceInfo>
    <Common><Parameter UniqueNr="65014">4</Parameter></Common>
    <Group1><Parameter UniqueNr="1101">Desk &amp; lamp</Parameter><Parameter UniqueNr="1123">1</Parameter></Group1>
    <Single64><Parameter UniqueNr="64141">Window</Parameter></Single64>
    <Scene16><Parameter UniqueNr="316032">900</Parameter></Scene16>
    <Effects><Parameter UniqueNr="25700">4294967295</Parameter></Effects>
    <Effect1><Parameter UniqueNr="15701" /></Effect1>
    <DaliCommissioning><Parameter UniqueNr="501">1193046</Parameter></DaliCommissioning>
    <Objects><Object ObjectNr="17" Flags="220" MainType="5" SubType="1">1/2/3,1/2/4</Object><Object ObjectNr="18" Flags="12" /></Objects></KnxDaliGateway>"""
    document = parse(data)
    assert document.application == 0xC020
    assert document.parameters[1101] == "Desk & lamp"
    assert document.parameters[15701] == ""
    assert document.objects == (
        ObjectAssociation(17, 220, ("1/2/3", "1/2/4"), 5, 1),
        ObjectAssociation(18, 12),
    )
    assert parse(serialize(document)) == document
    assert b">2563,2564</Object>" in serialize(document)


@pytest.mark.parametrize(
    "body",
    [
        '<Common><Parameter UniqueNr="1">a</Parameter><Parameter UniqueNr="1">b</Parameter></Common>',
        '<Common><Parameter UniqueNr="1">a</Parameter></Common><Group1><Parameter UniqueNr="1">b</Parameter></Group1>',
        '<Objects><Object ObjectNr="1" Flags="4">0/0/0</Object></Objects>',
        '<Objects><Object ObjectNr="1" Flags="4">1/0/1,2049</Object></Objects>',
        '<Objects><Object ObjectNr="1" Flags="4"/><Object ObjectNr="1" Flags="4"/></Objects>',
        "<Unknown/>",
    ],
)
def test_invalid_files_are_rejected(body: str) -> None:
    with pytest.raises(ValueError):
        parse(
            (
                "<KnxDaliGateway><DeviceInfo><Application>49184</Application><Version>18</Version><Manufacturer>8</Manufacturer></DeviceInfo>"
                + body
                + "</KnxDaliGateway>"
            ).encode()
        )


def test_non_ascii_and_empty_values_round_trip() -> None:
    document = GatewayXml(49184, 18, 8, {"Group1": {1101: "Tür 東京", 1102: ""}})
    assert parse(serialize(document)) == document


@pytest.mark.parametrize("application", [0xC00C, 0xC00D, 0xC017])
def test_sibling_import_converts_to_tw_without_enabling_other_profiles(
    application: int,
) -> None:
    from xknxeditor.dali.gira_xml import for_profile
    from xknxeditor.dali.profiles import is_gira_gateway

    document = GatewayXml(
        application,
        18,
        8,
        {
            "Common": {724: "2", 65043: "1"},
            "DaliCommissioning": {601: "16777216", 501: "123"},
        },
    )
    converted = for_profile(document)
    assert converted.application == 0xC020
    assert converted.parameters[601] == "16777216"
    assert is_gira_gateway(f"M-0008_A-{application:04X}-12-1234") is (
        application == 0xC00D
    )
    if application == 0xC00C:
        assert converted.parameters[65014] == "2"
        assert converted.parameters[65049] == "2"
        assert converted.parameters[27701] == "1"
    else:
        assert converted.parameters == document.parameters


def test_r3_xml_converts_older_sibling_but_preserves_its_emergency_configuration() -> (
    None
):
    from xknxeditor.dali.gira_xml import for_profile
    from xknxeditor.dali.profiles import GIRA_R3

    source = GatewayXml(
        0xC00C,
        0x13,
        8,
        {
            "Common": {724: "2", 65043: "1"},
            "DaliCommissioning": {501: "1234", 601: "16777216"},
        },
        (ObjectAssociation(0, 4, ("1/0/1",)), ObjectAssociation(208, 4, ("1/0/2",))),
    )
    converted = for_profile(source, GIRA_R3)
    assert (converted.application, converted.version) == (0xC00D, 0x12)
    assert converted.parameters[65014] == "2" and converted.parameters[27701] == "1"
    assert [o.number for o in converted.objects] == [1, 1505]
    emergency = GatewayXml(
        0xC00D,
        0x12,
        8,
        {"Common": {65024: "1", 65026: "2"}, "Single1": {1597: "1", 1274: "1"}},
        (ObjectAssociation(432, 4, ("1/0/3",)),),
    )
    assert for_profile(emergency, GIRA_R3) == emergency
    for application, manufacturer in ((0xC020, 8), (0xC017, 6), (0xC017, 9)):
        with pytest.raises(ValueError, match="does not match"):
            for_profile(GatewayXml(application, 0x12, manufacturer, {}), GIRA_R3)


def test_emergency_conversion_requires_explicit_acknowledgement() -> None:
    from xknxeditor.dali.gira_xml import for_profile

    document = GatewayXml(
        0xC00D,
        18,
        8,
        {
            "Common": {65024: "1", 65026: "1", 775: "4"},
            "Single1": {1597: "1", 1262: "1", 1163: "1"},
        },
        (ObjectAssociation(432, 4), ObjectAssociation(434, 4)),
    )
    with pytest.raises(ValueError, match="confirm removal"):
        for_profile(document)
    result = for_profile(document, remove_individual_emergency=True)
    assert result.parameters == {65024: "0", 65026: "0", 1597: "0", 1163: "1"}
    assert [o.number for o in result.objects] == [434]
    assert document.parameters[65026] == "1"


@pytest.mark.parametrize("manufacturer,application", [(8, 0xC030), (9, 0xC020)])
def test_foreign_files_are_refused(manufacturer: int, application: int) -> None:
    from xknxeditor.dali.gira_xml import for_profile

    with pytest.raises(ValueError, match="does not match"):
        for_profile(GatewayXml(application, 18, manufacturer, {}))


def test_hager_files_keep_their_manufacturer() -> None:
    from xknxeditor.dali.gira_xml import for_profile
    from xknxeditor.dali.profiles import gira_gateway_profile

    hager = gira_gateway_profile("M-0009_A-C020-11-FB62-O000A")
    assert hager is not None
    document = GatewayXml(0xC020, 0x13, 9, {"Common": {65014: "2"}})
    assert for_profile(document, hager) == GatewayXml(
        0xC020, 0x11, 9, {"Common": {65014: "2"}}
    )
    for manufacturer, application in (
        (8, 0xC020),
        (9, 0xC017),
        (9, 0xC00D),
        (9, 0xC00C),
    ):
        with pytest.raises(ValueError, match="does not match"):
            for_profile(GatewayXml(application, 0x11, manufacturer, {}), hager)


@pytest.mark.parametrize("version", [17, 18, 19])
def test_same_application_accepts_file_version_variants(version: int) -> None:
    from xknxeditor.dali.gira_xml import for_profile

    document = GatewayXml(0xC020, version, 8, {"Common": {65014: "2"}})
    assert for_profile(document).parameters == document.parameters


@pytest.mark.parametrize(
    "groups,address,single,assigned",
    [(1, 0, 0, False), (0, 12, 0, False), (0, 12, 1, True), (1, 12, 0, True)],
)
def test_legacy_assignment_requires_configuration_and_discovered_address(
    groups: int, address: int, single: int, assigned: bool
) -> None:
    from xknxeditor.dali.gira_xml import for_profile

    converted = for_profile(
        GatewayXml(
            0xC00C,
            19,
            8,
            {"Common": {501: str(address), 601: str(groups), 1163: str(single)}},
        )
    )
    assert (converted.parameters.get(27701) == "1") == assigned


@pytest.mark.parametrize("extra,expected", [(1, 12), (2, 13)])
def test_legacy_objects_use_channel_and_global_number_conversion(
    extra: int, expected: int
) -> None:
    from xknxeditor.dali.gira_xml import for_profile

    converted = for_profile(
        GatewayXml(
            0xC00C,
            19,
            8,
            {"Group1": {1118: str(extra)}, "Group17": {17118: str(extra)}},
            tuple(
                ObjectAssociation(n, 4, ("1/0/1",))
                for n in (0, 6, 112, 117, 208, 209, 210, 215)
            ),
        )
    )
    assert [o.number for o in converted.objects] == [
        1,
        expected,
        209,
        208 + expected,
        1505,
        1543,
        1530,
    ]
    assert all(o.addresses == ("1/0/1",) for o in converted.objects)


@pytest.mark.parametrize("group", [17, 32])
@pytest.mark.parametrize(("extra", "offset"), [("1", 12), ("2", 13)])
def test_legacy_groups_from_17_have_an_extra_function_of_their_own(
    group: int, extra: str, offset: int
) -> None:
    from xknxeditor.dali.gira_xml import for_profile

    # The group 16 places before it has the other function.
    parameters = {
        group * 1000 + 118: extra,
        (group - 16) * 1000 + 118: "1" if extra == "2" else "2",
    }
    number = 112 + (group - 17) * 6 + 5
    converted = for_profile(
        GatewayXml(
            0xC00C, 19, 8, {"Groups": parameters}, (ObjectAssociation(number, 4),)
        )
    )
    assert [o.number for o in converted.objects] == [(group - 1) * 13 + offset]


@pytest.mark.parametrize(
    "element, attribute, value",
    [
        ("Parameter", "UniqueNr", None),
        ("Parameter", "UniqueNr", "invalid"),
        ("Object", "ObjectNr", None),
        ("Object", "ObjectNr", "invalid"),
        ("Object", "Flags", None),
        ("Object", "Flags", "invalid"),
        ("Object", "MainType", "invalid"),
        ("Object", "SubType", "invalid"),
    ],
)
def test_invalid_numeric_attributes_name_the_element(element, attribute, value):
    attrs = (
        {"UniqueNr": "7"}
        if element == "Parameter"
        else {"ObjectNr": "1", "Flags": "0", "MainType": "5", "SubType": "1"}
    )
    if value is None:
        attrs.pop(attribute)
    else:
        attrs[attribute] = value
    text = " ".join(f'{key}="{val}"' for key, val in attrs.items())
    section = "Common" if element == "Parameter" else "Objects"
    data = f"<KnxDaliGateway><DeviceInfo><Application>49184</Application><Version>18</Version><Manufacturer>8</Manufacturer></DeviceInfo><{section}><{element} {text} /></{section}></KnxDaliGateway>".encode()
    with pytest.raises(ValueError, match=f"{element} {attribute}"):
        parse(data)


@pytest.mark.parametrize("element", ["Application", "Version", "Manufacturer"])
def test_invalid_identity_names_the_element(element):
    data = b"<KnxDaliGateway><DeviceInfo><Application>49184</Application><Version>18</Version><Manufacturer>8</Manufacturer></DeviceInfo></KnxDaliGateway>"
    import re

    data = re.sub(
        rb"<" + element.encode() + rb">.*?</" + element.encode() + rb">",
        f"<{element}>bad</{element}>".encode(),
        data,
    )
    with pytest.raises(ValueError, match=element):
        parse(data)


@pytest.mark.parametrize("address", ["invalid", "1/2/500"])
def test_invalid_object_address_names_the_element(address):
    data = f'<KnxDaliGateway><DeviceInfo><Application>49184</Application><Version>18</Version><Manufacturer>8</Manufacturer></DeviceInfo><Objects><Object ObjectNr="1" Flags="0">{address}</Object></Objects></KnxDaliGateway>'.encode()
    with pytest.raises(ValueError, match="Object"):
        parse(data)


@pytest.mark.parametrize("mode", ["-1", "3", "99", "x"])
def test_unknown_error_feedback_mode_of_an_older_file_is_refused(mode: str) -> None:
    from xknxeditor.dali.gira_xml import for_profile

    document = GatewayXml(0xC00C, 18, 8, {"Common": {724: "1", 65043: mode}})
    with pytest.raises(ValueError):
        for_profile(document)


@pytest.mark.parametrize("value", [-1, 1 << 32])
def test_a_number_that_does_not_fit_is_a_value_error(value: int) -> None:
    from xknxeditor.dali.gira_gateway_model import swap_word

    with pytest.raises(ValueError):
        swap_word(value)


def test_a_value_xml_cannot_hold_is_refused() -> None:
    document = GatewayXml(0xC020, 18, 8, {"Common": {65014: "a\x0bb"}}, ())
    with pytest.raises(ValueError, match=r"U\+000B"):
        serialize(document)
