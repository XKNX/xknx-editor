"""The saved time control of a DALI channel on its way to the gateway."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.app.dali_time_control import (
    complete_time_control,
    prepare_time_control,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.tests.dali_window import Gateway
from xknxeditor.dali.backup_store import (
    BackupStore,
    BackupTplCommand,
    BackupTplMember,
    dump_backup_store,
)
from xknxeditor.dali.connection import DaliCommissioningError

NAME = "DaliGC16-Backup-Store.1"


def _blob(
    *, member: str = "Dali.DcaApp.Group", used: bool = True, dirty: bool = True
) -> bytes:
    store = BackupStore.defaults(individual_address="1.1.5")
    store.ecgs[2].groupindex = 3
    if used:
        template = store.templates[1]
        template.mode, template.is_dirty = "Enabled", dirty
        template.members = [BackupTplMember(member, 2)]
        template.commands = [
            BackupTplCommand("SetValue", "30", "VFadeIn0", "07:30", "0011111")
        ]
    return dump_backup_store(store)


class _Project:
    """A project with one gateway that has saved data for its second channel."""

    def __init__(self, data: bytes | None) -> None:
        self.generation = 1
        self.saved: list[tuple[str, bytes]] = []
        entries = [] if data is None else [SimpleNamespace(name=NAME, data=data)]
        self.device: Any = SimpleNamespace(
            node_id=7,
            app=SimpleNamespace(id="M-0083_A-0154-40-0F69-O00EF"),
            binary_data=entries,
        )

    def find_device_by_node_id(self, _node_id: int) -> Any:
        return self.device

    def persist_dali_backup(
        self, _device: Any, name: str, data: bytes, **_: Any
    ) -> None:
        self.saved.append((name, data))


def test_the_saved_templates_are_written_and_read_back() -> None:
    project: Any = _Project(_blob())
    plan = prepare_time_control(project.device, 1)
    gateway, read = Gateway(), []
    asyncio.run(plan.program(read)(gateway.on(1)))
    assert plan.used == 1 and len(read) == 16
    assert (read[1].groups, read[1].mode) == ((2,), 1)
    assert gateway.sent == [("templates", 1, list(range(16)))]
    complete_time_control(project, project.device, plan, 1, 1)
    ((name, data),) = project.saved
    assert name == NAME
    assert data.startswith("<device ".encode("utf-16-le"))
    before, after = (ET.fromstring(d.decode("utf-16-le")) for d in (_blob(), data))
    for slot in before.findall("templates/*"):
        slot.set("isDirty", "False")
    assert ET.tostring(before) == ET.tostring(after)  # nothing else changed


def test_nothing_is_saved_when_nothing_was_marked() -> None:
    project: Any = _Project(_blob(dirty=False))
    plan = prepare_time_control(project.device, 1)
    complete_time_control(project, project.device, plan, 1, 1)
    assert not project.saved


@pytest.mark.parametrize("change", ["data", "project", "deleted"])
def test_a_project_changed_meanwhile_is_not_marked(change: str) -> None:
    project: Any = _Project(_blob())
    device = project.device
    plan = prepare_time_control(device, 1)
    if change == "data":
        device.binary_data = [SimpleNamespace(name=NAME, data=_blob(used=False))]
    elif change == "project":
        project.generation = 2
    else:
        project.device = None
    with pytest.raises(ValueError, match=r"project data changed"):
        complete_time_control(project, device, plan, 1, 1)
    assert not project.saved


def test_a_gateway_that_keeps_something_else_is_an_error() -> None:
    plan = prepare_time_control(_Project(_blob()).device, 1)
    gateway: Any = Gateway().on(1)
    kept = [replace(t, groups=()) for t in plan.templates]

    async def read_templates() -> list[Any]:
        return kept

    gateway.read_templates = read_templates
    read: list[Any] = []
    with pytest.raises(DaliCommissioningError, match="readback does not match"):
        asyncio.run(plan.program(read)(gateway))
    assert not read


def test_an_empty_time_control_is_told_from_a_used_one() -> None:
    assert prepare_time_control(_Project(_blob(used=False)).device, 1).used == 0


@pytest.mark.parametrize(
    ("data", "channel", "reason"),
    [
        (None, 1, S.DALI_NO_SAVED_TIME_CONTROL),
        (_blob(), 0, S.DALI_NO_SAVED_TIME_CONTROL),
        (_blob(member="Dali.DcaApp.ECG"), 1, "belongs to a group"),
        ("<device".encode("utf-16-le"), 1, "invalid DALI configuration"),
    ],
)
def test_what_cannot_be_programmed_is_refused_first(data, channel, reason) -> None:
    with pytest.raises((ValueError, DaliCommissioningError), match=reason):
        prepare_time_control(_Project(data).device, channel)
