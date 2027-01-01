"""What every manufacturer's tool the editor reproduces has to do with the data it keeps in the
project, on a small device for each kind of data.

- A copy of a device has the data, or the user is told what it does not have. It holds nothing
  that names the other device.
- An update of the application keeps the data, or names it among what is lost.
- What the editor does not know in the data survives a copy, an update and a change.

A new tool needs an entry in ``DATA`` (or in ``NO_DATA``): the last tests here ask for it.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest

import xknxeditor.app.settings as app_settings
from editor_gui.plugins.project.tests import gc16_support as gc16
from editor_gui.plugins.project.tests import siemens_generic_support as siemens
from editor_gui.plugins.project.tests.replace_device_support import _plugin
from packages.vendor.tests import carel_fixtures, griesser_jax_support
from packages.vendor.tests.carel_support import PLANT_2CF, PLANT_2CT
from packages.vendor.tests.rcp_fixtures import panel_blob
from packages.vendor.tests.siemens_generic_download_support import (
    DESCRIPTION_ID,
    description_xml,
)
from xknxeditor.app import plugin_params
from xknxeditor.app.device import Device
from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
from xknxeditor.app.plugin_providers import busch_jaeger_rcp, gira_lkext, providers
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.dali_data import plugin_data_name
from xknxeditor.app.plugins.project.extended_copy import ExtendedCopyOptions
from xknxeditor.app.plugins.project.manufacturer_tool import ToolTab
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.beg_dali import BLOB_NAME as BEG
from xknxeditor.app.plugins.project.tests import (
    beg_dali_support,
    gira_smartsensor_support,
    powertool_support,
    smarttouch_support,
)
from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import APP as RCP_APP
from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import (
    application_xml as rcp_xml,
)
from xknxeditor.app.plugins.project.tests.griesser_jax_support import config_data
from xknxeditor.app.plugins.project.tests.siemens_dali2_support import cached_blob
from xknxeditor.catalog.core.hardware import ProgramSummary
from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.proj.core.paste import PasteOptions
from xknxeditor.proj.models import Device as DeviceRow
from xknxeditor.vendor.carel.blob import BLOB_NAME as CAREL
from xknxeditor.vendor.griesser import jax
from xknxeditor.vendor.lkext.blob import Section, read_blob, write_blob
from xknxeditor.vendor.lkext.smartsensor.model import Kind
from xknxeditor.vendor.powertool.model import BLOB_NAME as POWERTOOL
from xknxeditor.vendor.powertool.project_blob import PLUGIN_BLOB_NAME as POWERTOOL_ETS
from xknxeditor.vendor.siemens_generic import parse_settings
from xknxeditor.vendor.siemens_generic.configuration import downloaded_config
from xknxeditor.vendor.smarttouch.blob import BLOB_NAME as SMARTTOUCH
from xknxeditor.vendor.triton import DeviceType, default_device, to_json_bytes

ROOT = next(p for p in Path(__file__).parents if (p / "packages/dali").exists())
E64PRO = "Dalie64-Backup-Store"
TRITON = "TritonLcd-Config"
SIEMENS_CLASSIC, SIEMENS_DALI2 = "BLOB_PARA", "Dali2DcaBinaryData"

SIEMENS_APP, POWERTOOL_APP = "M-0001_A-9821-01-0000", "M-0007_A-6108-21-0000"

# The individual address of the source, which its data holds where the tool stores it.
ADDRESS = "1.1.77"
# A name and a value no tool knows.
STRANGE, STRANGE_VALUE = "FutureField", "kept as it is"

type Entries = dict[str, bytes]


class Project:
    """A project whose devices have the application ``old``, which ``new`` replaces."""

    def __init__(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch, data: Data
    ) -> None:
        self.data = data
        self.old, self.new = data.app_id, _next_version(data.app_id)
        manufacturer = data.app_id[:6]
        self.apps: dict[str, Application] = {
            app_id: parse_application_xml(data.xml(app_id), manufacturer)[0]
            for app_id in (self.old, self.new)
        }
        self.service = ProjectService(CatalogService(folder / "catalog.xknxcatalog"))
        self.service.set_logger(Logger(LogService(), "project"))
        self.service.new(folder / "project.xknx")
        target = ProgramSummary(
            id=f"HP-{self.new}",
            hardware_id="H-1",
            application_id=self.new,
            application_name="New",
            application_number=1,
            application_version=2,
            registration_status="Registered",
        )
        second = None
        if data.second is not None:
            application = parse_application_xml(data.second, manufacturer)[0]
            second = lambda: application  # noqa: E731
        patched: dict[str, Callable[..., Any]] = {
            "_resolve_app": lambda program, _app=None: self.apps.get(
                str(program).removeprefix("HP-")
            ),
            "_application_source": lambda *_args: None,
            "_second_application_source": lambda _program: second,
            "local_update_target": lambda device: (
                target if device.app.id == self.old else None
            ),
            "plugin_baggage_source": lambda _ref: (
                lambda ref: description_xml() if ref == DESCRIPTION_ID else None
            ),
        }
        for name, replacement in patched.items():
            monkeypatch.setattr(self.service, name, replacement)
        monkeypatch.setattr(
            self.service._catalog, "get_application", lambda app_id: self.apps[app_id]
        )

    def add(self, name: str) -> int:
        node = self.service.add_device(
            "P-1", f"HP-{self.old}", name, self.apps[self.old]
        )
        assert node is not None
        return node

    def device(self, node: int) -> Device:
        device = self.service.find_device_by_node_id(node)
        assert device is not None
        return device

    def store(self, node: int, name: str, data: bytes) -> None:
        assert self.service._pid is not None
        self.service._svc.upsert_device_binary_data(self.service._pid, node, name, data)
        self.service._bump()

    def entries(self, node: int) -> Entries:
        assert self.service._pid is not None
        row = self.service._svc.row(self.service._pid, DeviceRow, node)
        assert row is not None
        return {entry.name: bytes(entry.data) for entry in row.binary_data}

    def source(self, strange: bool = False) -> int:
        """A device that was set up with the tool, with something in its data that the editor
        does not know when ``strange``."""
        node = self.add("Source")
        address = self.device(node).individual_address
        assert address is not None
        assert self.service.set_device_individual_address(node, address, ADDRESS)
        self.data.set_up(self, node)
        assert set(self.entries(node)) == set(self.data.names)
        if strange:
            assert self.data.unknown is not None
            for name, stored in self.entries(node).items():
                self.store(node, name, self.data.unknown.add(stored))
        return node


def _next_version(app_id: str) -> str:
    """Another version of an application: only the end of its id, the fingerprint, differs."""
    return f"{app_id[:-4]}{'1111' if app_id[-4:] != '1111' else '2222'}"


# --- The devices ---


@dataclass(frozen=True)
class Unknown:
    """``add`` puts something into the data the editor does not know, ``held`` tells whether it
    is in there. ``change`` changes the data as the user does."""

    add: Callable[[bytes], bytes]
    held: Callable[[bytes], bool]
    change: Callable[[Project, int], object]


@dataclass(frozen=True)
class Data:
    """The data ``names`` of a tool, shown in ``tab`` and, in the Plugin Config tab, by the
    mapping file ``mapping``. ``set_up`` gives a device of the application ``app_id`` (whose
    product data ``xml`` returns) its data. ``kept``: an update of the application keeps it.
    ``has_address``: the data holds the individual address of the device. ``second`` is the
    product data of its second application program. ``unknown`` is None for data without room for something unknown, for the reason ``closed``."""

    names: tuple[str, ...]
    tab: ToolTab
    app_id: str
    xml: Callable[[str], bytes]
    set_up: Callable[[Project, int], object]
    mapping: str = ""
    kept: bool = False
    has_address: bool = False
    second: bytes | None = None
    unknown: Unknown | None = None
    closed: str = ""


def _with_id(xml: bytes, app_id: str) -> Callable[[str], bytes]:
    return lambda other: xml.replace(app_id.encode(), other.encode())


def _plain(app_id: str) -> bytes:
    """An application without anything of the tool, which finds its data by the name."""
    return beg_dali_support.synthetic_xml(app_id).replace(
        b'RefId="M-00C8"', f'RefId="{app_id[:6]}"'.encode()
    )


def _stores(**data: bytes) -> Callable[[Project, int], object]:
    def set_up(project: Project, node: int) -> None:
        for name, content in data.items():
            project.store(node, name, content)

    return set_up


def _xml_parts(data: bytes) -> tuple[str, ET.Element]:
    """The declaration, if any, and the main element."""
    text = data.decode("utf-16-le")
    end = text.index("?>") + 2 if text.startswith("<?xml") else 0
    return text[:end], ET.fromstring(text[end:])


def _xml_add(data: bytes) -> bytes:
    """An attribute of every element, and an element in the main one."""
    declaration, root = _xml_parts(data)
    for element in root.iter():
        element.set(STRANGE, STRANGE_VALUE)
    ET.SubElement(root, STRANGE).text = STRANGE_VALUE
    return (declaration + ET.tostring(root, encoding="unicode")).encode("utf-16-le")


def _xml_held(data: bytes) -> bool:
    root = _xml_parts(data)[1]
    # What was last downloaded (Siemens) belongs to one device: a copy has an empty one.
    for record in root.findall("DownloadedSettings"):
        root.remove(record)
    return root.findtext(STRANGE) == STRANGE_VALUE and all(
        element.get(STRANGE) == STRANGE_VALUE
        for element in root.iter()
        if element.tag != STRANGE
    )


def _objects(value: Any) -> Iterator[dict[str, Any]]:
    """Every object in a JSON value."""
    if isinstance(value, dict):
        yield value
    for part in value.values() if isinstance(value, dict) else value:
        if isinstance(part, dict | list):
            yield from _objects(part)


def _json_add(data: bytes) -> bytes:
    """A field of every object."""
    root = json.loads(data)
    for item in list(_objects(root)):
        item[STRANGE] = STRANGE_VALUE
    return json.dumps(root).encode()


def _json_held(data: bytes) -> bool:
    return all(
        item.get(STRANGE) == STRANGE_VALUE for item in _objects(json.loads(data))
    )


def _section_add(data: bytes) -> bytes:
    blob = read_blob(data)
    assert blob.stream is not None
    section = Section.raw(STRANGE, STRANGE_VALUE.encode())
    stream = replace(blob.stream, sections=(*blob.stream.sections, section))
    return write_blob(replace(blob, stream=stream))


def _section_held(data: bytes) -> bool:
    stream = read_blob(data).stream
    section = stream.section(STRANGE) if stream is not None else None
    return section is not None and section.content == STRANGE_VALUE.encode()


def _rename_group(project: Project, node: int) -> None:
    ref = f"{project.old}_MD-1_M-1_MI-1_P-1_R-1"
    project.service.edit_params(project.device(node), [(ref, "Kitchen")], mode="raw")


def _set_up_plugin(project: Project, node: int) -> None:
    project.service.setup_plugin(project.device(node))


def _set_up_smarttouch(project: Project, node: int) -> None:
    project.service.smarttouch_add_main_homepage(node)


def _gc16_xml(app_id: str) -> bytes:
    return (
        gc16.XML.replace(gc16.APP, app_id)
        .replace('RefId="M-006C"', f'RefId="{app_id[:6]}"')
        .encode()
    )


def _edit_siemens(project: Project, node: int) -> None:
    project.service.edit_plugin_parameter(
        project.device(node), "siemens-generic:r_level", "9"
    )


def _at_address(backup: bytes) -> bytes:
    """A DALI backup of the gateway at ``ADDRESS``."""
    root = ET.fromstring(backup.decode("utf-16-le"))
    root.set("IndividualAddress", ADDRESS)
    return ET.tostring(root, encoding="unicode").encode("utf-16-le")


def _beg_configuration() -> bytes:
    project = beg_dali_support.gateway_project()
    return beg_dali_support.serialize_blob(
        beg_dali_support.editing.update_gateway(project, address=ADDRESS)
    )


def _edit_e64pro(project: Project, node: int) -> None:
    stored = project.entries(node)[E64PRO]
    edit = e64pro.Edit("scenes", "0", "colour", 0, "2", "2850")
    project.service.edit_e64pro(project.device(node), stored, edit)


def _edit_smartsensor(project: Project, node: int) -> None:
    model = gira_smartsensor_support.model(project.service, node)
    sections = gira_lkext.PROVIDER.sections(project.device(node))
    handle, field = next(
        (element, row.key)
        for element in (int(s.key.removeprefix("element:")) for s in sections)
        for row in model.fields(element)
        if row.editable and row.kind == Kind.TEXT and row.max_length > 4
    )
    edit = {"action": "set", "element": handle, "field": field, "value": "New"}
    project.service.edit_plugin_actions(project.device(node), [edit])


BINARY = "a binary format of the manufacturer without a place for more"

DATA = {
    "MDT DALI": Data(
        (gc16.NAME, gc16.SECOND),
        ToolTab.DALI,
        gc16.APP,
        _gc16_xml,
        _stores(**dict.fromkeys((gc16.NAME, gc16.SECOND), _at_address(gc16.BLOB))),
        mapping="mdt_theben_p64",
        kept=True,
        has_address=True,
        unknown=Unknown(_xml_add, _xml_held, _rename_group),
    ),
    "e64 Pro": Data(
        (E64PRO,),
        ToolTab.DALI,
        "M-0083_A-0153-21-AAAA",
        _gc16_xml,
        _stores(
            **{
                E64PRO: _at_address(
                    (
                        ROOT / "packages/dali/tests/fixtures/ipas_e64pro_backup.dat"
                    ).read_bytes()
                )
            }
        ),
        mapping="mdt_theben_p64",
        kept=True,
        has_address=True,
        unknown=Unknown(_xml_add, _xml_held, _edit_e64pro),
    ),
    "B.E.G. DALI": Data(
        (BEG,),
        ToolTab.BEG_DALI,
        beg_dali_support.APPLICATION_ID,
        beg_dali_support.synthetic_xml,
        _stores(**{BEG: _beg_configuration()}),
        kept=True,
        has_address=True,
        unknown=Unknown(
            _json_add,
            _json_held,
            lambda project, node: project.service.beg_dali_set_location(
                node, 1, "Kitchen"
            ),
        ),
    ),
    "Siemens DALI": Data(
        (SIEMENS_CLASSIC,),
        ToolTab.SIEMENS_DALI,
        "M-0001_A-9837-10-0000",
        _plain,
        _stores(**{SIEMENS_CLASSIC: b"found"}),
        mapping="siemens_classic_dali",
        kept=True,
        closed="mostly the devices found, and not copied",
    ),
    "Siemens DALI-2": Data(
        (SIEMENS_DALI2,),
        ToolTab.SIEMENS_DALI,
        "M-0001_A-9A1C-30-0000",
        _plain,
        _stores(**{SIEMENS_DALI2: cached_blob()}),
        mapping="siemens_dali2_protobuf",
        kept=True,
        closed="the devices found, and not copied",
    ),
    "Carel": Data(
        (CAREL,),
        ToolTab.CAREL,
        carel_fixtures.S,
        _with_id(carel_fixtures.synthetic_xml(), carel_fixtures.S),
        lambda project, node: project.service.carel_import(
            node, PLANT_2CF, PLANT_2CT, 1
        ),
        kept=True,
        closed=BINARY,
    ),
    "Griesser JAX": Data(
        (jax.CONFIG_STORE,),
        ToolTab.GRIESSER_JAX,
        griesser_jax_support.SYNTHETIC_ID,
        _with_id(
            griesser_jax_support.synthetic_xml(), griesser_jax_support.SYNTHETIC_ID
        ),
        _stores(**{jax.CONFIG_STORE: config_data()}),
        kept=True,
        closed="never changed by the editor",
    ),
    "SMARTtouch (RCP)": Data(
        (busch_jaeger_rcp.STORED_BLOB_NAME,),
        ToolTab.PLUGIN_CONFIG,
        RCP_APP,
        _with_id(rcp_xml(), RCP_APP),
        _stores(**{busch_jaeger_rcp.STORED_BLOB_NAME: panel_blob()}),
        mapping="busch_jaeger_rcp",
        closed=BINARY,
    ),
    "Gira SmartSensor": Data(
        (gira_lkext.BLOB_NAME,),
        ToolTab.PLUGIN_CONFIG,
        gira_smartsensor_support.APP,
        _with_id(
            gira_smartsensor_support.application_xml(), gira_smartsensor_support.APP
        ),
        _set_up_plugin,
        mapping="gira_lkext",
        unknown=Unknown(_section_add, _section_held, _edit_smartsensor),
    ),
    "SmartTouch": Data(
        (SMARTTOUCH,),
        ToolTab.PLUGIN_CONFIG,
        smarttouch_support.APP_ID,
        lambda app_id: (
            smarttouch_support.synthetic_xml()
            .replace(smarttouch_support.SYNTHETIC.encode(), app_id.encode())
            .replace(b'RefId="M-00FA"', f'RefId="{app_id[:6]}"'.encode())
        ),
        _set_up_smarttouch,
        kept=True,
        closed=BINARY,
    ),
    "Siemens Generic Plug-in": Data(
        ("BLOB_STRING",),
        ToolTab.PLUGIN_CONFIG,
        SIEMENS_APP,
        _with_id(siemens.application_xml(SIEMENS_APP), SIEMENS_APP),
        _set_up_plugin,
        mapping="siemens_generic",
        kept=True,
        unknown=Unknown(_xml_add, _xml_held, _edit_siemens),
    ),
    "PowerTool": Data(
        (POWERTOOL, POWERTOOL_ETS),
        ToolTab.PLUGIN_CONFIG,
        POWERTOOL_APP,
        _with_id((powertool_support.ROOT / "21.xml").read_bytes(), POWERTOOL_APP),
        _set_up_plugin,
        mapping="powertool",
        second=(powertool_support.ROOT / "31.xml").read_bytes(),
        closed=BINARY,
    ),
    "triton": Data(
        (TRITON,),
        ToolTab.PLUGIN_CONFIG,
        "M-0007_A-6323-10-0000",
        _plain,
        _stores(
            **{
                TRITON: to_json_bytes(
                    default_device(next(iter(DeviceType)), "Hall", ADDRESS)
                )
            }
        ),
        mapping="busch_jaeger_triton",
        kept=True,
        has_address=True,
        closed="the editor's own format",
    ),
}

# Tabs without data of their own in the project, and why.
NO_DATA = {
    ToolTab.GIRA_DALI: "the parameters of the application",
    ToolTab.GRIESSER: "the parameters of the application",
    ToolTab.ABB_IBUS: "read from and written to the device",
}


# --- The rules ---


@pytest.fixture(params=DATA)
def project(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Project]:
    folder = tmp_path / "config"
    folder.mkdir()
    monkeypatch.setattr(app_settings, "config_dir", lambda: folder)
    made = Project(tmp_path, monkeypatch, DATA[request.param])
    yield made
    made.service.close()


type Told = list[str]


def _duplicate(project: Project, source: int, told: Told) -> int:
    (copy,) = project.service.clone_device(
        source, on_lost=lambda _device, what: told.append(what)
    )
    return copy


def _paste(project: Project, source: int, told: Told) -> int:
    target = PasteTarget("segment", project.service.device_segments()[source])
    (copy,) = project.service.paste(
        "device",
        [source],
        target,
        PasteOptions(),
        on_lost=lambda _device, what: told.append(what),
    )
    return copy


def _extended(project: Project, source: int, told: Told) -> int:
    (copy,) = project.service.extended_copy(
        [source],
        ExtendedCopyOptions(),
        on_lost=lambda _device, what: told.append(what),
    )
    return copy


def _configuration(project: Project, source: int, told: Told) -> int:
    target = project.add("Target")
    clip = project.service.copy_device_config(source)
    assert clip is not None
    assert project.service.paste_device_config(
        target, clip, on_lost=lambda _device, what: told.append(what)
    )[0]
    return target


def _replacement(project: Project, source: int, told: Told) -> int:
    old = project.add("Old")
    _count, errors = _plugin(project.service).tools_replace_device(old, source)
    told += [part for error in errors for part in error.split(", ")]
    (new,) = (d.node_id for d in project.service.devices if d.node_id != source)
    return new


WAYS = pytest.mark.parametrize(
    "copy_device", [_duplicate, _paste, _extended, _configuration, _replacement]
)


def _names_address(data: bytes) -> bool:
    return any(ADDRESS.encode(code) in data for code in ("ascii", "utf-16-le"))


@WAYS
def test_a_copy_has_the_data_or_the_user_is_told(
    project: Project, copy_device: Callable[[Project, int, Told], int]
) -> None:
    source = project.source()
    before = project.entries(source)
    holds_address = [_names_address(data) for data in before.values()]
    assert holds_address == [project.data.has_address] * len(before)
    told: Told = []

    copy = copy_device(project, source, told)

    copied = project.entries(copy)
    for name in before.keys() - copied.keys():
        assert S.COPY_LOST_PLUGIN_DATA.format(name=name) in told
    assert all(copied.values())
    assert not any(map(_names_address, copied.values()))
    assert project.entries(source) == before


def test_an_update_keeps_the_data_or_names_it(project: Project) -> None:
    node = project.source()
    before = project.entries(node)
    steps = len(project.service.history())

    result = project.service.update_application(project.device(node))

    assert result is not None
    after = project.entries(node)
    kept = set(project.data.names) if project.data.kept else set()
    assert after == {name: before[name] for name in kept}
    assert set(result.lost.plugin_data) == {
        plugin_data_name(name) for name in before.keys() - kept
    }
    app = project.device(node).app
    assert app is not None and app.id == project.new
    assert len(project.service.history()) == steps + 1
    assert project.service.undo()
    assert project.entries(node) == before
    assert project.service.redo()
    assert project.entries(node) == after


GENERIC = pytest.mark.parametrize("project", ["Siemens Generic Plug-in"], indirect=True)


def _update_generic(
    project: Project, monkeypatch: pytest.MonkeyPatch, description: bytes | None
) -> tuple[int, tuple[str, ...]]:
    """A changed and downloaded configuration, updated to a version with ``description``: the
    device and what the update names as lost."""
    node = project.source()
    _edit_siemens(project, node)
    memory = bytes(65535)
    settings = project.entries(node)["BLOB_STRING"]
    downloaded = downloaded_config(settings, memory, memory, bytes(8))
    project.store(node, "BLOB_STRING", downloaded)
    monkeypatch.setattr(
        project.service,
        "plugin_baggage_source",
        lambda program: (
            lambda ref: (
                None
                if ref != DESCRIPTION_ID
                else description
                if program == f"HP-{project.new}"
                else description_xml()
            )
        ),
    )
    result = project.service.update_application(project.device(node))
    assert result is not None
    return node, result.lost.plugin_data


@GENERIC
def test_generic_settings_that_fit_can_be_programmed_after_the_update(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    node, lost = _update_generic(project, monkeypatch, description_xml())
    assert lost == ()
    settings = parse_settings(project.entries(node)["BLOB_STRING"])
    assert settings is not None and settings.values["r_level"] == "9"
    # The memory of the old version is not taken for that of the new one.
    assert (settings.memory_image, settings.last_download) == (None, "")
    assert project.service.prepared_download(project.device(node)) is not None


@GENERIC
@pytest.mark.parametrize(
    "description",
    [
        pytest.param(None, id="no description"),
        pytest.param(
            description_xml().replace(b"r_level", b"r_other"), id="other parameter"
        ),
        pytest.param(
            description_xml().replace(b'Number="0"', b'Number="5"'), id="other object"
        ),
    ],
)
def test_generic_settings_that_do_not_fit_are_named_as_lost(
    project: Project, monkeypatch: pytest.MonkeyPatch, description: bytes | None
) -> None:
    assert description != description_xml()
    node, lost = _update_generic(project, monkeypatch, description)
    assert lost == ("BLOB_STRING",)
    assert project.entries(node) == {}


def test_data_of_another_tool_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under the name of a tool the device does not have."""
    project = Project(tmp_path, monkeypatch, DATA["MDT DALI"])
    node = project.source()
    names = {CAREL, jax.CONFIG_STORE, TRITON, SIEMENS_CLASSIC, SIEMENS_DALI2}
    for name in names:
        project.store(node, name, b"1")
    result = project.service.update_application(project.device(node))
    assert result is not None
    assert set(result.lost.plugin_data) == names
    assert set(project.entries(node)) == set(project.data.names)
    project.service.close()


def _held(project: Project, node: int) -> list[bool]:
    unknown = project.data.unknown
    assert unknown is not None
    return [unknown.held(data) for data in project.entries(node).values()]


OPEN = pytest.mark.parametrize(
    "project", [n for n, d in DATA.items() if d.unknown is not None], indirect=True
)


@OPEN
@WAYS
def test_a_copy_has_what_the_editor_does_not_know(
    project: Project, copy_device: Callable[[Project, int, Told], int]
) -> None:
    copy = copy_device(project, project.source(strange=True), [])
    held = _held(project, copy)
    assert held and all(held)


@OPEN
def test_a_change_keeps_what_the_editor_does_not_know(project: Project) -> None:
    node = project.source(strange=True)
    assert all(_held(project, node))
    before = project.entries(node)
    assert project.data.unknown is not None
    project.data.unknown.change(project, node)
    assert project.entries(node) != before
    assert all(_held(project, node))
    if project.data.kept:
        assert project.service.update_application(project.device(node)) is not None
        held = _held(project, node)
        assert held and all(held)


# --- No tool is left out ---


def test_every_tab_is_in_the_tables() -> None:
    assert {data.tab for data in DATA.values()} | set(NO_DATA) == set(ToolTab)
    assert not {data.tab for data in DATA.values()} & set(NO_DATA)


def test_every_plug_in_mapping_with_data_is_in_the_table() -> None:
    folder = plugin_params._MAPPINGS_DIR
    with_data = {
        path.stem
        for path in plugin_params._mapping_files(folder)
        if (mapping := plugin_params._load_mapping(str(path))).provider
        or mapping.blob_reader
    }
    # The Schneider and Merten gateways have the data of the MDT one.
    same = {"schneider_merten_dali"}
    assert {data.mapping for data in DATA.values()} - {""} == with_data - same


def test_every_native_provider_has_its_data_in_the_table() -> None:
    names = {name for data in DATA.values() for name in data.names}
    assert {provider.blob_name for provider in providers()} <= names


def test_data_without_room_for_something_unknown_says_why() -> None:
    for data in DATA.values():
        assert (data.unknown is None) == bool(data.closed)
