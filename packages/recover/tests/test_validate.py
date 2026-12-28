"""Tests for cross-device group-communication validation."""

from __future__ import annotations

import pytest

from xknxeditor.recover import (
    LinkWarning,
    RecoveredParameters,
    validate_group_communication,
)
from xknxeditor.recover.recover import RecoveredDevice
from xknxeditor.recover.tables_decode import DecodedGroupObject, DecodedLink


def _group_object(
    number: int,
    *,
    communication: bool,
    read: bool = False,
    transmit: bool = False,
) -> DecodedGroupObject:
    return DecodedGroupObject(
        number=number,
        priority="Low",
        communication=communication,
        read=read,
        write=False,
        transmit=transmit,
        update=False,
        read_on_init=None,
        size_code=1,
        object_size="1 Bit",
    )


def _device(
    address: str,
    links: list[DecodedLink],
    group_objects: dict[int, DecodedGroupObject] | None = None,
) -> RecoveredDevice:
    return RecoveredDevice(
        address=address,
        application_id="M-0001_A-0001-00-0001",
        device_address=None,
        group_addresses=sorted({link.group_address for link in links}),
        links=links,
        group_objects={} if group_objects is None else group_objects,
        parameters=RecoveredParameters(values={}, unknown=[]),
    )


BUTTON = _group_object(1, communication=True, transmit=True)
ACTUATOR = _group_object(1, communication=True)
READ_RESPONDER = _group_object(1, communication=True, read=True)
TRANSMIT_ONLY = _group_object(1, communication=False, transmit=True)


@pytest.mark.parametrize(
    ("objects", "expected"),
    [
        pytest.param(
            [BUTTON, ACTUATOR],
            [],
            id="button_and_actuator",
        ),
        pytest.param(
            [ACTUATOR, ACTUATOR],
            [LinkWarning(0x0B00, "no_sender", 0, 2)],
            id="two_actuators",
        ),
        pytest.param(
            [ACTUATOR],
            [LinkWarning(0x0B00, "no_sender", 0, 1)],
            id="one_actuator",
        ),
        pytest.param(
            [BUTTON, BUTTON],
            [LinkWarning(0x0B00, "multiple_senders", 2, 0)],
            id="two_buttons",
        ),
        pytest.param(
            [TRANSMIT_ONLY],
            [LinkWarning(0x0B00, "no_sender", 0, 1)],
            id="transmit_without_communication",
        ),
        pytest.param(
            [READ_RESPONDER],
            [],
            id="read_responder_supplies_value",
        ),
        pytest.param(
            [None],
            [],
            id="unknown_flags_supply_value",
        ),
        pytest.param(
            [BUTTON, None],
            [],
            id="unknown_flags_with_button",
        ),
    ],
)
def test_link_roles_from_group_object_flags(
    objects: list[DecodedGroupObject | None],
    expected: list[LinkWarning],
) -> None:
    """Each device links its first object to the same group address."""
    devices = [
        _device(
            f"1.1.{index}",
            [DecodedLink(0x0B00, 1, sending=True)],
            None if group_object is None else {1: group_object},
        )
        for index, group_object in enumerate(objects, start=1)
    ]
    assert validate_group_communication(devices) == expected


def test_non_sending_link_is_not_a_sender() -> None:
    devices = [
        _device(
            "1.1.1",
            [DecodedLink(0x0B00, 1, sending=False)],
            {1: _group_object(1, communication=True, transmit=True)},
        )
    ]
    assert validate_group_communication(devices) == [
        LinkWarning(0x0B00, "no_sender", 0, 1)
    ]


def test_no_sender_and_multiple_senders_flagged() -> None:
    devices = [
        # GA 0x0B00: one sender + one receiver -> healthy, not reported.
        _device(
            "1.1.1",
            [DecodedLink(0x0B00, 1, sending=True)],
            {1: _group_object(1, communication=True, transmit=True)},
        ),
        _device(
            "1.1.2",
            [DecodedLink(0x0B00, 1, sending=False)],
            {1: _group_object(1, communication=True)},
        ),
        # GA 0x0B01: only receivers -> no_sender.
        _device("1.1.3", [DecodedLink(0x0B01, 2, sending=False)]),
        # GA 0x0B02: two senders -> multiple_senders.
        _device(
            "1.1.4",
            [
                DecodedLink(0x0B02, 3, sending=True),
                DecodedLink(0x0B02, 4, sending=True),
            ],
            {
                3: _group_object(3, communication=True, transmit=True),
                4: _group_object(4, communication=True, transmit=True),
            },
        ),
    ]
    warnings = {w.group_address: w for w in validate_group_communication(devices)}
    assert set(warnings) == {0x0B01, 0x0B02}
    assert warnings[0x0B01] == LinkWarning(0x0B01, "no_sender", 0, 1)
    assert warnings[0x0B02] == LinkWarning(0x0B02, "multiple_senders", 2, 0)


def test_healthy_links_have_no_warnings() -> None:
    devices = [
        _device(
            "1.1.1",
            [DecodedLink(0x0B00, 1, sending=True)],
            {1: _group_object(1, communication=True, transmit=True)},
        ),
        _device(
            "1.1.2",
            [DecodedLink(0x0B00, 1, sending=False)],
            {1: _group_object(1, communication=True)},
        ),
    ]
    assert validate_group_communication(devices) == []


def test_warnings_are_sorted_by_group_address() -> None:
    devices = [
        _device(
            "1.1.1",
            [
                DecodedLink(0x0B03, 1, sending=True),
                DecodedLink(0x0B01, 2, sending=True),
                DecodedLink(0x0B02, 3, sending=True),
            ],
            {
                1: _group_object(1, communication=True),
                2: _group_object(2, communication=True),
                3: _group_object(3, communication=True),
            },
        )
    ]
    assert [w.group_address for w in validate_group_communication(devices)] == [
        0x0B01,
        0x0B02,
        0x0B03,
    ]
