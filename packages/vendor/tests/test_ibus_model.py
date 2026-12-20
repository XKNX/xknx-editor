"""The page model of the i-bus Tool port: inputs, actions, the request helpers, the labels."""

from __future__ import annotations

import pytest

from xknxeditor.vendor import ibus
from xknxeditor.vendor.ibus import families, labels
from xknxeditor.vendor.ibus.bus import Bus, finished
from xknxeditor.vendor.ibus.model import (
    Action,
    Choice,
    Column,
    Device,
    IbusError,
    Label,
    Page,
    Param,
    Product,
    Table,
    Values,
)


@pytest.mark.parametrize(
    ("param", "value", "checked"),
    [
        (Param("n", "N", maximum=10), 3, 3),
        (Param("n", "N", maximum=10), 3.0, 3),
        (Param("x", "X", "float", maximum=2), 1, 1.0),
        (Param("b", "B", "bool"), True, True),
        (Param("c", "C", "choice", choices=(Choice(4, "Four"),)), 4, 4),
    ],
)
def test_param_takes_values_in_range(
    param: Param, value: object, checked: object
) -> None:
    result = param.check(value)
    assert result == checked and type(result) is type(checked)


@pytest.mark.parametrize(
    ("param", "value"),
    [
        (Param("n", "N", maximum=10), 11),
        (Param("n", "N", minimum=1), 0),
        (Param("n", "N"), 1.5),
        (Param("n", "N"), True),
        (Param("n", "N"), "3"),
        (Param("x", "X", "float"), float("inf")),
        (Param("b", "B", "bool"), 1),
        (Param("c", "C", "choice", choices=(Choice(4, "Four"),)), 5),
        (Param("c", "C", "choice", choices=(Choice(4, "Four"),)), True),
    ],
)
def test_param_refuses_other_values(param: Param, value: object) -> None:
    with pytest.raises(ValueError):
        param.check(value)


def test_action_checks_its_arguments_and_takes_defaults() -> None:
    action = Action("a", "A", (Param("n", "N", maximum=5, default=2),))
    assert action.check({}) == {"n": 2}
    assert action.check({"n": 5}) == {"n": 5}
    with pytest.raises(ValueError, match="Unknown argument"):
        action.check({"m": 1})


def test_page_finds_its_blocks_and_actions() -> None:
    row = Action("row", "Row")
    apply = Action("apply", "Apply")
    page = Page(
        "p",
        "P",
        (Values("v", "V", ()), Table("t", "T", (Column("c", "C"),), (row,), apply)),
        (Action("page", "Page"),),
    )
    assert isinstance(page.block("v"), Values)
    assert page.action("page")[1] is None
    assert page.action("row") == (row, page.block("t"))
    assert page.action("apply") == (apply, page.block("t"))
    with pytest.raises(ValueError):
        page.block("x")
    with pytest.raises(ValueError):
        page.action("x")


def test_label_is_its_text() -> None:
    assert str(Label("On")) == "On"


class _Property:
    def __init__(self, answers: list[bytes], confirmation: bytes = b"\x01") -> None:
        self.answers = answers
        self.confirmation = confirmation
        self.writes: list[tuple[int, int, bytes, int]] = []

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
    ) -> bytes:
        assert count == len(data) and not verify
        self.writes.append((object_index, property_id, data, start_index))
        return self.confirmation

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        return bytes((0,)) + data


def test_finished() -> None:
    assert finished(b"\x7f") and finished(b"\x82")
    assert not finished(b"\x7e") and not finished(b"")


async def test_request_waits_for_the_answer() -> None:
    device = _Property([b"\x7e", b"\x7d", b"\x82\x01"])
    bus = Bus(device, interval=0)
    assert await bus.request(7, 201, b"\x02\x01", count=2) == b"\x82\x01"
    assert device.writes == [(7, 201, b"\x02\x01", 1)]


async def test_request_ends_after_its_attempts_or_timeout() -> None:
    bus = Bus(_Property([b"\x7e"]), interval=0)
    with pytest.raises(IbusError, match="did not answer request 2"):
        await bus.request(7, 201, b"\x02", attempts=3)
    with pytest.raises(IbusError, match="did not answer"):
        await bus.request(7, 201, b"\x02", timeout=0.01, interval=0.001)


async def test_an_empty_confirmation_is_a_refusal() -> None:
    bus = Bus(_Property([b""], confirmation=b""), interval=0)
    with pytest.raises(IbusError, match="refused request 9"):
        await bus.write(5, 202, b"\x09", start=3)


async def test_function_and_read() -> None:
    device = _Property([b"\x05"])
    bus = Bus(device)
    assert await bus.function(0, 208, b"\x01") == b"\x00\x01"
    assert await bus.read(0, 9, count=9) == b"\x05"
    await bus.sleep(0)


def test_every_family_has_devices_and_examples() -> None:
    for family in families():
        assert family.examples(), family.__name__


def test_labels_hold_the_structure_and_label_constants() -> None:
    found = labels()
    assert {"DALI", "Write Groups", "No group", "Group 16"} <= found
    assert "" not in found


def test_a_param_without_default_starts_at_its_first_value():
    assert Param("on", "On", "bool").default is False
    assert Param("mode", "Mode", "choice", choices=(Choice(2, "B"),)).default == 2
    assert Param("mode", "Mode", "choice", choices=(Choice(0, "A"),)).default == 0
    assert Param("level", "Level", minimum=1, maximum=5).default == 1
    assert Param("level", "Level", "float", minimum=-2.5, maximum=-1).default == -2.5
    with pytest.raises(ValueError):
        Param("level", "Level", maximum=5, default=9)


def test_page_keys_are_unique():
    table = Table(
        "rows",
        "Rows",
        (Column("level", "Level"),),
        actions=(Action("identify", "Identify"),),
        apply=Action("write", "Write"),
    )
    with pytest.raises(ValueError, match="action"):
        Page("p", "P", (table,), (Action("write", "Write"),))
    with pytest.raises(ValueError, match="block"):
        Page("p", "P", (table, Values("rows", "Rows", ())))


class _Application:
    """Answers property 13 of the objects in ``answers``; others are absent."""

    def __init__(self, answers: dict[int, bytes | Exception]) -> None:
        self.answers = answers
        self.reads: list[int] = []

    async def read_property(self, object_index, property_id, *, count=1, start_index=1):
        assert property_id == 13 and count == 1
        self.reads.append(object_index)
        answer = self.answers.get(object_index, b"")
        if isinstance(answer, Exception):
            raise answer
        return answer


class _Gateway(Device):
    def pages(self):
        return ()

    async def read(self, bus, page, channel, *, item=None):
        raise AssertionError

    async def run(
        self, bus, page, action, channel, args, *, row=None, edits=None, item=None
    ):
        raise AssertionError


_RUNNING = bytes((0x00, 0x02, 0xA0, 0xAB, 0x14))


async def test_identify_takes_the_application_of_object_4_or_3() -> None:
    gateway = _Gateway(Product("DG/S 2.64.1.1"), 0x14)
    found = _Application({4: _RUNNING})
    await gateway.identify(Bus(found), 0xA0AB, 0x14)
    assert found.reads == [4]
    found = _Application({4: RuntimeError("no answer"), 3: _RUNNING})
    await gateway.identify(Bus(found), 0xA0AB, 0x14)
    assert found.reads == [4, 3]
    assert await Bus(_Application({3: _RUNNING})).application() == (2, 0xA0AB, 0x14)


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ({}, "no application"),
        ({4: bytes((0, 2, 0xA0, 0xAA, 0x14))}, "A0AA, not A0AB"),
        ({4: bytes((0, 2, 0xA0, 0xAB, 0x13))}, "version 1.3 .* version 1.4"),
    ],
)
async def test_identify_refuses_another_application(answers, message) -> None:
    gateway = _Gateway(Product("DG/S 2.64.1.1"), 0x14)
    with pytest.raises(IbusError, match=message):
        await gateway.identify(Bus(_Application(answers)), 0xA0AB, 0x14)


async def test_identify_refuses_a_manufacturer_the_application_is_not_of() -> None:
    gateway = _Gateway(Product("DG/S 2.64.1.1"), 0x14)
    foreign = _Application({4: bytes((0x00, 0x71, 0xA0, 0xAB, 0x14))})
    with pytest.raises(IbusError, match="manufacturer 0071"):
        await gateway.identify(
            Bus(foreign), 0xA0AB, 0x14, ibus.manufacturers(0xA0AB, 0x14)
        )
    # Without manufacturers given, any is taken.
    await gateway.identify(Bus(foreign), 0xA0AB, 0x14)
    await gateway.identify(
        Bus(_Application({4: _RUNNING})), 0xA0AB, 0x14, ibus.manufacturers(0xA0AB, 0x14)
    )


def test_the_manufacturers_of_an_application() -> None:
    assert ibus.manufacturers(0xA0AB, 0x14) == {ibus.ABB, ibus.BUSCH_JAEGER}
    assert ibus.manufacturers(0xA0AA, 0x14) == {ibus.ABB, ibus.BUSCH_JAEGER, ibus.VIMAR}
    assert ibus.manufacturers(0x0001, 0x10) == frozenset()


def test_one_device_per_application() -> None:
    assert ibus.device_for("M-0002_A-A0AB-14-1234") is ibus.device_for(
        "M-0002_A-A0AB-14-1234"
    )


async def test_transport_errors_become_ibus_errors() -> None:
    bus = Bus(_Application({4: TimeoutError("late")}))
    with pytest.raises(IbusError, match="Object 4, property 13: late") as raised:
        await bus.read(4, 13)
    assert isinstance(raised.value.__cause__, TimeoutError)
