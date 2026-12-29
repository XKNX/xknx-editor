"""The saved scenes of a DALI channel on their way to the gateway."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.app.dali_saved_scenes import (
    complete_saved_scenes,
    prepare_saved_scenes,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.tests.dali_window import Gateway
from xknxeditor.dali import MdtDaliCommissioner
from xknxeditor.dali.backup_store import (
    BackupSceneItem,
    BackupStore,
    dump_backup_store,
)
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.profiles import profile_for
from xknxeditor.dali.properties import PropertyType
from xknxeditor.dali.structs import SceneItemValue

APP = "M-0083_A-0154-40-0F69-O00EF"
THEBEN = "M-0048_A-DA11-21-0001"
NAME = "DaliGC16-Backup-Store.1"


def _blob(*, target: str = "Dali.DcaApp.Group", planned: bool = True) -> bytes:
    """Scene 2 has values and is changed, 5 has values, 7 was emptied, the others are unknown."""
    store = BackupStore.defaults(individual_address="1.1.5")
    store.ecgs[2].groupindex = 3
    if planned:
        for index, dirty in ((1, True), (4, False)):
            store.scenes[index].items = [BackupSceneItem(target, 2, value=40)]
            store.scenes[index].is_dirty = dirty
        store.scenes[1].description = "Evening"
        store.scenes[1].knx_scene, store.scenes[1].fade_time = 20, 7
        store.scenes[6].is_dirty = True
    return dump_backup_store(store)


class _Project:
    """A project with one gateway that has saved data for its second channel."""

    def __init__(self, data: bytes | None) -> None:
        self.generation = 1
        self.saved: list[tuple[str, bytes]] = []
        entries = [] if data is None else [SimpleNamespace(name=NAME, data=data)]
        self.device: Any = SimpleNamespace(
            node_id=7, app=SimpleNamespace(id=APP), binary_data=entries
        )

    def find_device_by_node_id(self, _node_id: int) -> Any:
        return self.device

    def persist_dali_backup(
        self, _device: Any, name: str, data: bytes, **_: Any
    ) -> None:
        self.saved.append((name, data))


def test_the_scenes_the_project_knows_are_sent_and_marked() -> None:
    project: Any = _Project(_blob())
    plan = prepare_saved_scenes(project.device, 1)
    assert (plan.replaced, plan.emptied) == ([1, 4], [6])
    assert (plan.name(1), plan.name(4)) == ("Evening", "")
    gateway = Gateway()
    asyncio.run(plan.program(gateway.on(1), [6]))
    assert gateway.sent == [("saved scenes", 1, {1: {2: 102}, 4: {2: 102}, 6: {}})]
    complete_saved_scenes(project, project.device, plan, 1, 1, [6])
    ((name, data),) = project.saved
    assert name == NAME
    before, after = (ET.fromstring(d.decode("utf-16-le")) for d in (_blob(), data))
    for slot in before.findall("scenes/Scene"):
        slot.set("isDirty", "False")
    assert ET.tostring(before) == ET.tostring(after)  # nothing else changed
    assert prepare_saved_scenes(_Project(data).device, 1).emptied == []


def test_an_emptied_scene_that_is_not_deleted_stays_marked() -> None:
    project: Any = _Project(_blob())
    plan = prepare_saved_scenes(project.device, 1)
    gateway = Gateway()
    asyncio.run(plan.program(gateway.on(1)))
    assert gateway.sent == [("saved scenes", 1, {1: {2: 102}, 4: {2: 102}})]
    complete_saved_scenes(project, project.device, plan, 1, 1)
    ((_, data),) = project.saved
    assert prepare_saved_scenes(_Project(data).device, 1).emptied == [6]


class _Tables:
    """The scene tables of a gateway in use: every scene has values, a fade time and a KNX scene
    the project does not know."""

    profile = profile_for(APP)
    channel = 1

    def __init__(self, has_map: bool) -> None:
        self.has_map = has_map
        self.tables = {
            PropertyType.SCENE_ASSIGN: bytes([9] * 16),
            PropertyType.SCENE_KNX_MAP: bytes(range(40, 56)),
            PropertyType.SCENE_GROUP_VALUE: b"".join(
                SceneItemValue(scene, 5, 100 + scene).encode() for scene in range(16)
            )
            + b"\xff" * 8,
        }

    async def read_table(
        self, pid: PropertyType, _count: int, terminator: bytes | None = None
    ) -> bytes:
        return self.tables[pid]

    async def read_table_size(self, _pid: PropertyType) -> int:
        return 16 if self.has_map else 0

    async def write_table_size(self, _pid: PropertyType, size: int) -> None:
        self.has_map = size == 16

    async def write_table(self, pid: PropertyType, data: bytes, _count: int) -> None:
        self.tables[pid] = data

    async def run_command(self, *_: Any, **__: Any) -> None:
        pass


@pytest.mark.parametrize("has_map", [True, False])
@pytest.mark.parametrize("delete", [[], [6]])
def test_the_other_scenes_of_a_gateway_in_use_stay(
    monkeypatch: pytest.MonkeyPatch, delete: list[int], has_map: bool
) -> None:
    async def no_wait(_seconds: float) -> None:
        pass

    monkeypatch.setattr("xknxeditor.dali.commissioning.asyncio.sleep", no_wait)
    connection: Any = _Tables(has_map)
    plan = prepare_saved_scenes(_Project(_blob()).device, 1)
    # Reads back as well.
    asyncio.run(plan.program(MdtDaliCommissioner(connection), delete))
    data = connection.tables[PropertyType.SCENE_GROUP_VALUE]
    rows = [data[i : i + 8] for i in range(0, len(data), 8)]
    levels = {(r[0], r[1]): r[2] for r in rows if r[0] != 0xFF}
    others = {(s, 5): 100 + s for s in range(16) if s not in (1, 4, *delete)}
    assert levels == {**others, (1, 2): 102, (4, 2): 102}
    knx = list(range(40, 56)) if has_map else list(range(1, 17))
    for scene in plan.sent(delete):
        knx[scene.index] = scene.knx_scene
    assert list(connection.tables[PropertyType.SCENE_KNX_MAP]) == knx
    fades = [0 if s in (4, *delete) else 7 if s == 1 else 9 for s in range(16)]
    assert list(connection.tables[PropertyType.SCENE_ASSIGN]) == fades


def test_a_gateway_that_keeps_something_else_is_an_error() -> None:
    plan = prepare_saved_scenes(_Project(_blob()).device, 1)
    gateway: Any = Gateway().on(1)

    async def read_scenes() -> list[Any]:
        return [replace(s, fade_time=1) for s in plan.scenes]

    gateway.read_scenes = read_scenes
    with pytest.raises(DaliCommissioningError, match="readback does not match"):
        asyncio.run(plan.program(gateway))


def test_a_project_changed_meanwhile_is_not_marked() -> None:
    project: Any = _Project(_blob())
    plan = prepare_saved_scenes(project.device, 1)
    project.device.binary_data = [SimpleNamespace(name=NAME, data=_blob(planned=False))]
    with pytest.raises(ValueError, match="project data changed"):
        complete_saved_scenes(project, project.device, plan, 1, 1)
    assert not project.saved


@pytest.mark.parametrize(
    ("data", "channel", "reason"),
    [
        (None, 1, S.DALI_NO_SAVED_SCENES),
        (_blob(), 0, S.DALI_NO_SAVED_SCENES),
        (_blob(target="Dali.DcaApp.ECG"), 1, "belongs to a group"),
        ("<device".encode("utf-16-le"), 1, "invalid DALI configuration"),
    ],
)
def test_what_cannot_be_programmed_is_refused_first(data, channel, reason) -> None:
    with pytest.raises((ValueError, DaliCommissioningError), match=reason):
        prepare_saved_scenes(_Project(data).device, channel)


def test_a_new_name_alone_deletes_nothing() -> None:
    """The e64 Pro window marks a scene as changed for its name, also one without values."""
    from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import Edit, apply

    fixtures = next(
        p / "packages/dali/tests/fixtures"
        for p in Path(__file__).parents
        if (p / "packages/dali").exists()
    )
    data = (fixtures / "theben_e64pro_backup2.dat").read_bytes()
    named = apply(data, Edit("scenes", "4", "description", value="Evening"))
    project = _Project(None)
    project.device.app = SimpleNamespace(id=THEBEN)
    project.device.binary_data = [
        SimpleNamespace(name="Dalie64-Backup-Store", data=named)
    ]
    plan = prepare_saved_scenes(project.device, 0)
    assert plan.emptied == [4] and plan.sent() == []
