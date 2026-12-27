"""Reading a Carel Modbus-KNX gateway back: the objects in use, those sending cyclically and the
size of a register variable follow from settings the device keeps, and a gateway read back
from the image the editor programs comes back as it was configured, without its texts; its
group objects get the data point type of their KNX type and keep communicating unlinked."""

import asyncio
import dataclasses
from types import SimpleNamespace
from typing import Any

import pytest

from packages.vendor.tests.carel_fixtures import OBJECTS, product, synthetic
from xknxeditor.app.plugins.project.service_mixins.carel import parameter_keys
from xknxeditor.app.plugins.project.tests.carel_support import imported
from xknxeditor.app.plugins.project.tests.smarttouch_support import project_with
from xknxeditor.app.plugins.recover import carel
from xknxeditor.app.plugins.recover.service import _search_hooks
from xknxeditor.app.plugins.recover.tests.smarttouch_recover_support import (
    FakeDevice,
    _add,
    _read_back,
)
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.recover.tables_decode import DecodedGroupObject, DecodedLink
from xknxeditor.vendor.carel import gateway, rules


def test_hooks_of_other_applications() -> None:
    other: Any = SimpleNamespace(id="M-0083_A-018B-31-369F")
    assert carel.known_values(other) is None
    assert carel.editable_parameter_refs(other) == frozenset()
    assert _search_hooks(other)["known_values"] is None


def test_the_settings_without_a_copy_follow_from_those_with_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = synthetic()
    ui = app.dynamic_ui()
    assert ui is not None
    keys = parameter_keys(ui.indexer)
    assert carel.editable_parameter_refs(app) == frozenset(keys.values())

    def parameter(key: str) -> str:
        return ui.indexer.parameter_refs[keys[key]].ref_id

    # Objects 1 and 2 in use: a register of two registers sending every 30 s, a coil, each
    # ending its read chain.
    memory = {
        parameter(gateway.LAST_OBJECT): "1",
        parameter(gateway.key("intervalCyclicSendDis", 1)): "30",
        parameter(gateway.key("modBusType", 1)): str(rules.HOLDING_REGISTER),
        parameter(gateway.key("numOfRegs", 1)): "2",
        parameter(gateway.key("nextConnectedObj", 1)): "-1",
        parameter(gateway.key("intervalCyclicSendDis", 2)): "0",
        parameter(gateway.key("modBusType", 2)): str(rules.COIL),
        parameter(gateway.key("nextConnectedObj", 2)): "-1",
        # Not in use: what it holds tells nothing.
        parameter(gateway.key("intervalCyclicSendDis", 3)): "5",
    }

    def decoded(
        _self: DynamicUI, _segments: object, parameter_ids: list[str]
    ) -> dict[str, str | None]:
        return {p: memory[p] for p in parameter_ids if p in memory}

    monkeypatch.setattr(DynamicUI, "decode_memory_fields", decoded)
    values = carel.known_values(app)
    assert values is not None
    found = dict(values({}))

    def value(field: str, number: int) -> str | None:
        return found.get(keys[gateway.key(field, number)])

    assert [value("enable", n) for n in range(1, OBJECTS + 1)] == ["1", "1", "0", "0"]
    assert [value("enableCyclicSend", n) for n in range(1, OBJECTS + 1)] == [
        "1",
        "0",
        "0",
        "0",
    ]
    assert [value("dimension", n) for n in range(1, OBJECTS + 1)] == [
        "32",
        None,
        None,
        None,
    ]
    assert found[keys[gateway.NOTE]] == found[keys[gateway.TIMESTAMP]] == "0"
    # An import cleared them without the number of the last one: no read chain ends there.
    for n in (1, 2):
        memory[parameter(gateway.key("nextConnectedObj", n))] = "0"
    found = dict(values({}))
    assert {value("enable", n) for n in range(1, OBJECTS + 1)} == {"0"}
    # Nothing read (the segment could not be): nothing is known.
    memory.clear()
    assert values({}) == {}


def test_genuine_gateway_comes_back_as_it_was_configured(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = product()
    proj, node_id = project_with(tmp_path, monkeypatch, app)
    try:
        imported(proj, node_id)
        for variable in (0, 1, 2):
            proj.carel_add(node_id, variable)
        proj.carel_set_knx_type(node_id, 1, "DPT-9")
        proj.carel_set(node_id, 1, "endianness", "2")
        proj.carel_set(node_id, 1, "send_condition", str(rules.ON_DIFFERENCE))
        proj.carel_set(node_id, 1, "difference", "0.5")
        proj.carel_set(node_id, 3, "cyclic", "1")
        proj.carel_set(node_id, 3, "interval", "30")
        proj.carel_set_general(node_id, gateway.SLAVE_ADDRESS, 7)
        original = proj.find_device_by_node_id(node_id)
        assert original is not None
        fake = FakeDevice.programmed(original)

        # Object 1 linked; object 2 unlinked, its communication switched off by the download.
        linked = original.com_objects[0]
        unlinked = original.com_objects[1]
        assert linked.datapoint_type_override == "DPT-9"
        assert unlinked.flags.communication
        group_objects = {
            co.number: DecodedGroupObject(
                co.number,
                "low",
                co is linked,
                co.flags.read,
                co.flags.write,
                co.flags.transmit,
                co.flags.update,
                None,
                0,
                co.object_size,
            )
            for co in (linked, unlinked)
        }
        recovered = asyncio.run(
            _read_back(
                monkeypatch,
                fake,
                app,
                (DecodedLink(0x0803, linked.number, True),),
                group_objects,
            )
        )
        assert recovered.parameters.complete
        added = _add(proj, recovered, app, ("P-1", "HP-1"))
        device = proj.find_device_by_node_id(added)
        assert device is not None
        # The recovered parameters program the bytes the device holds.
        assert FakeDevice.programmed(device).image() == fake.image()
        before, after = proj.carel(node_id), proj.carel(added)
        # The device keeps no texts and not the crosstable chosen.
        texts = {"varname": "", "name": "0", "description": ""}
        assert after.datapoints == [
            dataclasses.replace(point, **texts) for point in before.datapoints
        ]
        assert after.general == dataclasses.replace(before.general, crosstable=0)
        assert after.tables == before.tables
        assert [
            (co.number, co.id, co.datapoint_type_override) for co in device.com_objects
        ] == [
            (co.number, co.id, co.datapoint_type_override)
            for co in original.com_objects
        ]
        assert device.com_objects[1].flags.communication
        (link,) = proj.get_links_for_com_object(device.com_objects[0].db_id)
        ga = proj.get_group_address(link.group_address_id)
        assert ga is not None and ga.datapoint_type == "DPT-9"
    finally:
        proj.close()
