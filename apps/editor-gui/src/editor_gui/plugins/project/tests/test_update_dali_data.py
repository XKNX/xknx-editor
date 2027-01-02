"""An application update keeps the saved data of a DALI gateway that fits the new version; what is
not kept, or not taken over by Replace Device, is named in words."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client

from editor_gui.plugins.project.strings import S as GUI
from editor_gui.plugins.project.tests.gc16_support import (
    APP,
    NAME,
    SECOND,
    TWICE_NAMED_XML,
    XML,
)
from editor_gui.plugins.project.tests.replace_device_support import _plugin
from editor_gui.plugins.project.ui.update_loss import update_loss_sections
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins.app_change import (
    UpdateApplicationResult,
)
from xknxeditor.app.plugins.project.service_mixins.beg_dali import BLOB_NAME as BEG
from xknxeditor.app.plugins.project.tests.beg_dali_support import (
    gateway_project,
    synthetic,
)
from xknxeditor.catalog.core.hardware import ProgramSummary
from xknxeditor.dali.backup_store import BackupStore, dump_backup_store
from xknxeditor.dali.beg.blob import serialize_blob
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj.models import Device as DeviceRow

ROOT = next(p for p in Path(__file__).parents if (p / "packages/dali").exists())
E64PRO = "Dalie64-Backup-Store"
E64PRO_DATA = (
    ROOT / "packages/dali/tests/fixtures/ipas_e64pro_backup.dat"
).read_bytes()

MDT = ("M-0083_A-0154-10-AAAA", "M-0083_A-0154-40-BBBB")
# Read only in the editor before the update, with another profile after it.
SCHNEIDER = ("M-0064_A-7313-11-AAAA", "M-0064_A-7313-40-BBBB")
# Read only before and after it.
READ_ONLY = ("M-0064_A-7313-11-AAAA", "M-0064_A-7313-12-BBBB")
MDT_E64PRO = ("M-0083_A-0153-21-AAAA", "M-0083_A-0153-21-BBBB")
# The first version has no profile.
NEW_PROFILE = ("M-0083_A-0153-10-AAAA", "M-0083_A-0153-21-BBBB")
OTHER_KIND = ("M-0083_A-0154-10-AAAA", "M-0083_A-0153-21-BBBB")

BEG_7405 = ("M-00C8_A-7405-10-DD7F", "M-00C8_A-7405-12-10BC")
BEG_7401 = ("M-00C8_A-7401-10-DCDD", "M-00C8_A-7401-10-D0BF")
# Of a version the editor does not know the parameters of.
BEG_UNKNOWN = ("M-00C8_A-7405-12-10BC", "M-00C8_A-7405-20-FFFF")
BEG_OTHER = ("M-00C8_A-7401-10-DCDD", "M-00C8_A-7405-12-10BC")

LAMP = "MD-2_M-1_MI-1_P-{0}_R-{0}"
LAMP_NAME, LAMP_TYPE = LAMP.format(1), LAMP.format(3)
SECOND_LAMP_NAME = "MD-3_M-1_MI-1_P-1_R-1"
GROUP_NAME = "MD-1_M-1_MI-1_P-1_R-1"
FIRST_MODE, SECOND_MODE = "P-1_R-1", "P-2_R-2"


def saved(channel: int = 0) -> bytes:
    """The data of a channel, with a lamp found in a group, a scene and names of its own."""
    store = BackupStore.defaults(
        individual_address="1.1.1", project="Hall", version="3.9.2.0"
    )
    store.groups[0].description = f"Group {channel}"
    lamp, found = store.ecgs[0], store.devecgs[0]
    lamp.description, lamp.type = f"Lamp {channel}", 6
    lamp.groupindex, lamp.short_address = 3, 7
    found.type, found.short_address, found.long_address = 6, 7, 0xABCDEF
    store.scenes[2].description = "Evening"
    store.templates[0].mode = "Disabled"
    return dump_backup_store(store)


FIRST_DATA, SECOND_DATA = saved(0), saved(1)


class Gateways:
    """Gateways of the first of two versions of an application, which the second one replaces."""

    def __init__(self, ctx: McpContext, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ctx, self.project, self._patch = ctx, ctx.api.project, monkeypatch
        self.apps: dict[str, Any] = {}

    def versions(self, versions: tuple[str, str], old_xml: str = XML) -> None:
        self.apps = {
            app_id: parse_application_xml(
                xml.replace(APP, app_id)
                .replace('RefId="M-006C"', f'RefId="{app_id[:6]}"')
                .encode(),
                app_id[:6],
            )[0]
            for app_id, xml in zip(versions, (old_xml, XML), strict=True)
        }
        self._updates(versions)

    def beg_versions(self, versions: tuple[str, str]) -> None:
        self.apps = {app_id: synthetic(app_id) for app_id in versions}
        self._updates(versions)

    def _updates(self, versions: tuple[str, str]) -> None:
        self.old, self.new = versions
        target = ProgramSummary(
            id=self._program(self.new),
            hardware_id="M-0083_H-1-1",
            application_id=self.new,
            application_name="Gateway",
            application_number=1,
            application_version=2,
            registration_status="Registered",
        )
        self._patch.setattr(
            self.project,
            "local_update_target",
            lambda device: target if device.app.id == self.old else None,
        )
        self._patch.setattr(self.project._catalog, "get_application", self.apps.get)

    @staticmethod
    def _program(app_id: str) -> str:
        return f"M-0083_H-1-1_HP-{app_id.partition('_A-')[2]}"

    def add(self, **entries: bytes) -> int:
        """A gateway with the saved data ``entries``, by "first", "second" or "e64pro"."""
        node = self.project.add_device(
            "M-0083_H-1-1_P-1", self._program(self.old), "Gateway", self.apps[self.old]
        )
        assert node is not None
        names = {"first": NAME, "second": SECOND, "e64pro": E64PRO}
        for key, data in entries.items():
            self.store(node, names[key], data)
        return node

    def store(self, node: int, name: str, data: bytes, **options: Any) -> None:
        assert self.project._pid is not None
        self.project._svc.upsert_device_binary_data(
            self.project._pid, node, name, data, **options
        )
        self.project._bump()

    def set(self, node: int, values: dict[str, str]) -> None:
        """Values of parameters, stored without a change of the saved data."""
        assert self.project._pid is not None
        self.project._svc.set_parameters(
            self.project._pid,
            node,
            [(f"{self.old}_{ref}", value) for ref, value in values.items()],
        )
        self.project._bump()

    def rows(self, node: int) -> dict[str, tuple[bytes, str, bool]]:
        assert self.project._pid is not None
        row = self.project._svc.row(self.project._pid, DeviceRow, node)
        assert row is not None
        return {
            r.name: (bytes(r.data), r.ref_id, r.do_not_copy) for r in row.binary_data
        }

    def data(self, node: int) -> dict[str, bytes]:
        return {name: row[0] for name, row in self.rows(node).items()}

    def update(self, node: int) -> UpdateApplicationResult:
        """The update as one step, which undo takes back and redo makes again."""
        device = self.project.find_device_by_node_id(node)
        assert device is not None
        before, steps = self.rows(node), len(self.project.history())
        result = self.project.update_application(device)
        assert result is not None
        after = self.rows(node)
        assert len(self.project.history()) == steps + 1
        assert self.project.undo()
        assert self.rows(node) == before
        assert self.project.redo()
        assert self.rows(node) == after
        return result


@pytest.fixture
def gateways(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Gateways]:
    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    yield Gateways(ctx, monkeypatch)
    ctx.api.project.close()


def _named(*channels: int) -> tuple[str, ...]:
    return tuple(S.DALI_SAVED_DATA.format(channel=channel) for channel in channels)


@pytest.mark.parametrize("versions", [MDT, SCHNEIDER, READ_ONLY])
def test_the_saved_data_of_both_channels_stays_byte_for_byte(
    gateways: Gateways, versions: tuple[str, str]
) -> None:
    gateways.versions(versions)
    node = gateways.add(first=FIRST_DATA, second=SECOND_DATA)
    assert gateways.update(node).lost.plugin_data == ()
    assert gateways.data(node) == {NAME: FIRST_DATA, SECOND: SECOND_DATA}


def test_the_data_of_an_e64_pro_stays(gateways: Gateways) -> None:
    gateways.versions(MDT_E64PRO)
    node = gateways.add(e64pro=E64PRO_DATA)
    assert gateways.update(node).lost.plugin_data == ()
    assert gateways.data(node) == {E64PRO: E64PRO_DATA}


def test_an_entry_stays_marked_as_not_to_be_copied(gateways: Gateways) -> None:
    gateways.versions(MDT)
    node = gateways.add()
    gateways.store(node, NAME, FIRST_DATA, ref_id="BD-1", do_not_copy=True)
    gateways.update(node)
    # The reference is one into the old application.
    assert gateways.rows(node) == {NAME: (FIRST_DATA, "", True)}


def _field(data: bytes, path: str, attribute: str) -> str | None:
    row = ET.fromstring(data.decode("utf-16-le")).find(path)
    assert row is not None
    return row.get(attribute)


def test_what_was_set_while_the_data_was_read_only_goes_into_it(
    gateways: Gateways,
) -> None:
    gateways.versions(SCHNEIDER)
    node = gateways.add(first=FIRST_DATA, second=SECOND_DATA)
    gateways.set(
        node,
        {
            LAMP_NAME: "Desk",
            LAMP_TYPE: "8",
            GROUP_NAME: "Office",
            FIRST_MODE: "2",
            SECOND_LAMP_NAME: "Window",
            LAMP.format(2): "1",
        },
    )
    assert gateways.update(node).lost.plugin_data == ()
    first = (
        FIRST_DATA.decode("utf-16-le")
        .replace('type="6" description="Lamp 0"', 'type="8" description="Desk"')
        .replace('description="Group 0"', 'description="Office"')
        .replace('<Tpl index="0" mode="Disabled"', '<Tpl index="0" mode="Controlled"')
    )
    after = {k: v.decode("utf-16-le") for k, v in gateways.data(node).items()}
    canonical = {k: ET.canonicalize(v) for k, v in after.items()}
    assert canonical == {
        NAME: ET.canonicalize(first),
        SECOND: ET.canonicalize(
            SECOND_DATA.decode("utf-16-le").replace("Lamp 1", "Window")
        ),
    }
    data = gateways.data(node)[NAME]
    # Set as a parameter too, but the assigned group stays.
    assert _field(data, "ecgs/ECG[@index='0']", "groupindex") == "3"
    assert _field(data, "ecgs/ECG[@index='0']", "type") == "8"


@pytest.mark.parametrize("versions", [MDT, READ_ONLY])
def test_nothing_goes_into_data_that_was_in_step_or_stays_read_only(
    gateways: Gateways, versions: tuple[str, str]
) -> None:
    gateways.versions(versions)
    node = gateways.add(first=FIRST_DATA)
    gateways.set(node, {LAMP_NAME: "Desk", FIRST_MODE: "2"})
    gateways.update(node)
    assert gateways.data(node) == {NAME: FIRST_DATA}


def test_empty_and_default_parameters_erase_nothing(gateways: Gateways) -> None:
    gateways.versions(SCHNEIDER)
    node = gateways.add(first=FIRST_DATA)
    # The default of the type is 6 and that of the mode "Enabled".
    gateways.set(node, {LAMP_NAME: "", GROUP_NAME: "", LAMP_TYPE: "6", FIRST_MODE: "1"})
    gateways.update(node)
    assert gateways.data(node) == {NAME: FIRST_DATA}


def test_the_modes_of_a_version_that_names_both_channels_alike(
    gateways: Gateways,
) -> None:
    """Only the order tells the second channel in the old version, its name in the new one."""
    gateways.versions(SCHNEIDER, TWICE_NAMED_XML)
    node = gateways.add(first=FIRST_DATA, second=SECOND_DATA)
    gateways.set(node, {SECOND_MODE: "2"})
    gateways.update(node)
    data = gateways.data(node)
    assert data[NAME] == FIRST_DATA
    assert _field(data[SECOND], "templates/Tpl[@index='0']", "mode") == "Controlled"


def _without(kind: str) -> Callable[[], bytes]:
    def data() -> bytes:
        root = ET.fromstring(FIRST_DATA.decode("utf-16-le"))
        table = root.find(kind)
        assert table is not None
        table.remove(table[-1])
        return ET.tostring(root, encoding="unicode").encode("utf-16-le")

    return data


@pytest.mark.parametrize(
    "damaged",
    [
        lambda: b"",
        lambda: b"no XML",
        lambda: FIRST_DATA[:-20],
        lambda: E64PRO_DATA,
        *map(_without, ("groups", "ecgs", "scenes", "templates")),
        lambda: (
            FIRST_DATA.decode("utf-16-le")
            .replace('<Group index="1"', '<Group index="0"')
            .encode("utf-16-le")
        ),
    ],
)
def test_a_damaged_entry_is_dropped_and_named_with_its_channel(
    gateways: Gateways, damaged: Callable[[], bytes]
) -> None:
    gateways.versions(MDT)
    node = gateways.add(first=FIRST_DATA, second=damaged())
    assert gateways.update(node).lost.plugin_data == _named(2)
    assert gateways.data(node) == {NAME: FIRST_DATA}


@pytest.mark.parametrize(
    ("versions", "entry"),
    [(NEW_PROFILE, "e64pro"), (OTHER_KIND, "first"), (MDT, "e64pro")],
)
def test_data_that_does_not_fit_the_new_version_is_named(
    gateways: Gateways, versions: tuple[str, str], entry: str
) -> None:
    gateways.versions(versions)
    node = gateways.add(**{entry: E64PRO_DATA if entry == "e64pro" else FIRST_DATA})
    lost = gateways.update(node).lost
    assert lost.plugin_data == _named(1)
    assert gateways.data(node) == {}
    # As the window after the update shows it.
    assert update_loss_sections(lost) == [
        (GUI.EDITOR_TAB_PLUGIN_PARAMS, list(_named(1)))
    ]


def test_other_plug_in_data_is_dropped_by_its_name(gateways: Gateways) -> None:
    gateways.versions(MDT)
    node = gateways.add(first=FIRST_DATA)
    gateways.store(node, "BLOB_PARA", b"1")
    # Of a channel no gateway has.
    gateways.store(node, f"{NAME}.7", FIRST_DATA)
    assert gateways.update(node).lost.plugin_data == ("BLOB_PARA", f"{NAME}.7")
    assert gateways.data(node) == {NAME: FIRST_DATA}


def test_several_gateways_keep_their_data_in_one_step(gateways: Gateways) -> None:
    gateways.versions(SCHNEIDER)
    project = gateways.project
    whole = gateways.add(first=FIRST_DATA, second=SECOND_DATA)
    damaged = gateways.add(first=FIRST_DATA, second=b"?")
    gateways.set(damaged, {LAMP_NAME: "Desk"})
    before = [gateways.rows(node) for node in (whole, damaged)]
    steps = len(project.history())
    made = project.update_applications([whole, damaged])
    assert [d.result and d.result.lost.plugin_data for d in made.devices] == [
        (),
        _named(2),
    ]
    assert len(project.history()) == steps + 1
    assert gateways.data(whole) == {NAME: FIRST_DATA, SECOND: SECOND_DATA}
    after = gateways.data(damaged)
    assert list(after) == [NAME]
    assert _field(after[NAME], "ecgs/ECG[@index='0']", "description") == "Desk"
    assert project.undo()
    assert [gateways.rows(node) for node in (whole, damaged)] == before
    assert project.redo()
    assert gateways.data(damaged) == after


async def test_an_update_over_mcp_keeps_the_data_and_names_the_rest(
    gateways: Gateways,
) -> None:
    gateways.versions(MDT)
    node = gateways.add(first=FIRST_DATA, second=b"?")
    async with Client(build_server(gateways.ctx)) as client:
        result = await _data(client, "project_update_application", node_id=node)
    assert result["removed"]["plugin_data"] == list(_named(2))
    assert gateways.data(node) == {NAME: FIRST_DATA}


@pytest.mark.parametrize("planned", [False, True])
def test_a_replacement_names_the_data_of_the_old_gateway(
    gateways: Gateways, planned: bool
) -> None:
    gateways.versions(MDT)
    project = gateways.project
    old = gateways.add(first=FIRST_DATA, second=SECOND_DATA)
    # An entry without data is no loss.
    gateways.store(old, E64PRO, b"")
    template = gateways.add()
    if planned:
        gateways.store(template, NAME, dump_backup_store(_planned()))
    before, steps = gateways.rows(old), len(project.history())

    _, errors = _plugin(project).tools_replace_device(old, template)

    assert errors == list(_named(1, 2))
    assert len(project.history()) == steps + 1
    (new,) = (d.node_id for d in project.devices if d.node_id != template)
    assert list(gateways.data(new)) == ([NAME] if planned else [])
    if planned:
        scene = _field(gateways.data(new)[NAME], "scenes/Scene[@index='0']", "knxScene")
        assert scene == "9"
    after = gateways.rows(new)
    assert project.undo()
    assert gateways.rows(old) == before
    assert project.redo()
    assert gateways.rows(new) == after


def _planned() -> BackupStore:
    store = BackupStore.defaults(individual_address="1.1.2")
    store.scenes[0].knx_scene = 9
    return store


async def test_a_replacement_over_mcp_names_it_too(gateways: Gateways) -> None:
    gateways.versions(MDT)
    old, template = gateways.add(second=SECOND_DATA), gateways.add()
    async with Client(build_server(gateways.ctx)) as client:
        result = await _data(
            client, "project_replace_device", node_id=old, template_node_id=template
        )
    assert result["replaced"]
    assert result["errors"] == list(_named(2))


BEG_DATA = serialize_blob(gateway_project())


@pytest.mark.parametrize("versions", [BEG_7405, BEG_7401, BEG_UNKNOWN])
@pytest.mark.parametrize("name", [BEG, f"{BEG}_1.1.1"])
def test_the_configuration_of_a_beg_gateway_stays(
    gateways: Gateways, versions: tuple[str, str], name: str
) -> None:
    gateways.beg_versions(versions)
    node = gateways.add()
    gateways.store(node, name, BEG_DATA, ref_id="BD-1", do_not_copy=True)
    before = gateways.project.beg_dali(node)
    assert before.stored and len(before.devices) == 4
    assert gateways.update(node).lost.plugin_data == ()
    assert gateways.rows(node) == {name: (BEG_DATA, "", True)}
    # The lamps found stay as well.
    assert gateways.project.beg_dali(node).devices == before.devices


def test_the_binding_of_a_beg_gateway_still_matches(gateways: Gateways) -> None:
    gateways.beg_versions(BEG_7405)
    node = gateways.add()
    gateways.store(node, BEG, BEG_DATA)
    gateways.set(node, {"P-180_R-180": "1"})
    assert gateways.project.beg_dali(node).mismatches == ()
    gateways.update(node)
    summary = gateways.project.beg_dali(node)
    assert summary.binding_checked and summary.mismatches == ()


def test_the_other_beg_gateway_does_not_get_the_configuration(
    gateways: Gateways,
) -> None:
    gateways.beg_versions(BEG_OTHER)
    node = gateways.add()
    gateways.store(node, BEG, BEG_DATA)
    # Left by an older version of the app.
    gateways.store(node, f"{BEG}_1.1.9", BEG_DATA)
    assert gateways.update(node).lost.plugin_data == (S.BEG_SAVED_DATA,)
    assert gateways.data(node) == {}


def test_a_replacement_names_the_configuration_of_a_beg_gateway(
    gateways: Gateways,
) -> None:
    gateways.beg_versions(BEG_7405)
    old, template = gateways.add(), gateways.add()
    gateways.store(old, BEG, BEG_DATA)
    _, errors = _plugin(gateways.project).tools_replace_device(old, template)
    assert errors == [S.BEG_SAVED_DATA]


def test_a_name_xml_cannot_hold_does_not_stop_the_update(gateways: Gateways) -> None:
    gateways.versions(SCHNEIDER)
    node = gateways.add(first=FIRST_DATA)
    gateways.set(node, {LAMP_NAME: "Ha\x01ll"})
    gateways.update(node)
    assert _field(gateways.data(node)[NAME], "ecgs/ECG", "description") == "Ha ll"
