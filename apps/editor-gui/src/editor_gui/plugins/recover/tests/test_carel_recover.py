"""Reading a Carel Modbus-KNX gateway back: the objects in use, those sending cyclically and the
size of a register variable follow from settings the device keeps, and a gateway read back
from the image the editor programs comes back as it was configured, without its texts."""

import asyncio
import dataclasses
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.project.service_mixins.carel import parameter_keys
from editor_gui.plugins.project.tests.test_carel import imported
from editor_gui.plugins.project.tests.test_smarttouch import project_with
from editor_gui.plugins.recover import carel
from editor_gui.plugins.recover.service import _search_hooks
from editor_gui.plugins.recover.tests.test_smarttouch_recover import (
    FakeDevice,
    _add,
    _read_back,
)
from packages.vendor.tests.carel_fixtures import OBJECTS, product, synthetic
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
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

    # Objects 1 and 2 in use: a register of two registers sending every 30 s, a coil.
    memory = {
        parameter(gateway.LAST_OBJECT): "1",
        parameter(gateway.key("intervalCyclicSendDis", 1)): "30",
        parameter(gateway.key("modBusType", 1)): str(rules.HOLDING_REGISTER),
        parameter(gateway.key("numOfRegs", 1)): "2",
        parameter(gateway.key("intervalCyclicSendDis", 2)): "0",
        parameter(gateway.key("modBusType", 2)): str(rules.COIL),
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
    # Nothing read: no object is in use.
    memory.clear()
    found = dict(values({}))
    assert {value("enable", n) for n in range(1, OBJECTS + 1)} == {"0"}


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

        recovered = asyncio.run(_read_back(monkeypatch, fake, app))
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
        assert [(co.number, co.id) for co in device.com_objects] == [
            (co.number, co.id) for co in original.com_objects
        ]
    finally:
        proj.close()
