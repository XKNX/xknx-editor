"""Change Application Program, what it removes from the device and the question before it, and the
local Update target of a device."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.catalog.tests.test_delete_product import _fixture
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.application_update import (
    ApplicationChangeLoss,
    changed_parameters,
    named_channels,
)
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import configure
from editor_gui.plugins.project.ui.configure import ConfigurePanel, change_loss_lines
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
from xknxeditor.proj.models import Parameter

_HW = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A"
_APP = "M-0008_A-7072-21-5CC3-O000A"


def _program(
    db: Path, suffix: str, number: int, version: int, status: str = "Registered"
) -> str:
    """Add another program of the fixture's hardware with an application of its own."""
    program = f"{_HW}_HP-{suffix}"
    app = f"M-0008_A-{suffix}"
    with sqlite3.connect(db) as con:
        con.execute(
            "INSERT INTO applications (id, name, application_number, application_version)"
            " VALUES (?, ?, ?, ?)",
            (app, f"App {suffix}", number, version),
        )
        con.execute(
            "INSERT INTO hardware_programs"
            " (id, hardware_id, application_id, knxprod_path, registration_status)"
            " VALUES (?, ?, ?, '', ?)",
            (program, _HW, app, status),
        )
    return program


def _setup(tmp_path: Path) -> tuple[CatalogService, ProjectService, Path]:
    db = tmp_path / "c.xknxcatalog"
    cat = CatalogService(db)
    cat.import_knxprod(_fixture())
    (product,) = cat.get_products()
    app = cat.get_application(_APP)
    assert app is not None
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    assert proj.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Button", app
    )
    return cat, proj, db


def test_targets_and_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cat, proj, db = _setup(tmp_path)
    other = _program(db, "7099-10-AAAA", 0x7099, 0x10)
    newer = _program(db, "7072-22-BBBB", 0x7072, 0x22)
    newest = _program(db, "7072-23-CCCC", 0x7072, 0x23)
    _program(db, "7072-24-DDDD", 0x7072, 0x24, status="Unregistered")
    cat.refresh()
    replaces = {newer: [0x21], newest: [0x20]}
    monkeypatch.setattr(cat, "replaces_versions", lambda p: replaces.get(p, []))
    (device,) = proj.devices

    assert {p.id for p in proj.application_change_targets(device)} == {
        other,
        newer,
        newest,
    }
    target = proj.local_update_target(device)
    assert target is not None and target.id == newer
    assert proj.newer_application_version(device) == 0x22

    # Read again only after the catalog changed (a product imported or removed).
    replaces[newest] = [0x21]
    assert proj.newer_application_version(device) == 0x22
    cat.refresh()
    assert proj.newer_application_version(device) == 0x23
    proj.close()


def test_device_settings_reads_are_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The device settings ask every frame: the project and the catalog are read once per change.
    cat, proj, _db = _setup(tmp_path)
    (device,) = proj.devices
    reads: list[int] = []
    device_row = proj._svc.device

    def counted(project_id: str, node_id: int) -> object:
        reads.append(node_id)
        return device_row(project_id, node_id)

    monkeypatch.setattr(proj._svc, "device", counted)

    def frame() -> tuple[object, ...]:
        return (
            proj.security_proxy_coupler(device),
            [p.id for p in proj.application_change_targets(device)],
            proj.local_update_target(device),
        )

    first = frame()
    count = len(reads)
    assert count > 0
    assert frame() == first
    assert len(reads) == count
    # An edit or a catalog change reads again.
    proj._bump(structural=False)
    assert frame() == first
    assert len(reads) > count
    count = len(reads)
    cat.refresh()
    assert frame() == first
    assert len(reads) > count
    proj.close()


def test_change_resets_the_device(tmp_path: Path) -> None:
    cat, proj, db = _setup(tmp_path)
    (device,) = proj.devices
    defaults = sorted(co.id for co in device.com_objects)
    with sqlite3.connect(db) as con:
        con.execute(
            "INSERT INTO hardware_programs"
            " (id, hardware_id, application_id, knxprod_path, registration_status)"
            " VALUES (?, ?, ?, '', 'Registered')",
            (f"{_HW}_HP-copy", _HW, _APP),
        )
    cat.refresh()
    (program,) = proj.application_change_targets(device)

    assert proj.change_application(device, program)

    (changed,) = proj.devices
    info = proj.get_device_info(changed.node_id)
    assert info is not None and info.hardware2program_ref_id == program.id
    assert sorted(co.id for co in changed.com_objects) == defaults
    assert proj.undo()
    info = proj.get_device_info(changed.node_id)
    assert info is not None and info.hardware2program_ref_id != program.id
    proj.close()


def _with_other_program(tmp_path: Path) -> tuple[CatalogService, ProjectService]:
    """A project with a device whose hardware has another program (of the same application)."""
    cat, proj, db = _setup(tmp_path)
    with sqlite3.connect(db) as con:
        con.execute(
            "INSERT INTO hardware_programs"
            " (id, hardware_id, application_id, knxprod_path, registration_status)"
            " VALUES (?, ?, ?, '', 'Registered')",
            (f"{_HW}_HP-copy", _HW, _APP),
        )
    cat.refresh()
    return cat, proj


def _configure(proj: ProjectService) -> None:
    """Give the device two links, a flag of its own and a changed parameter."""
    (device,) = proj.devices
    first, second = [
        co for co in device.get_visible_com_objects() if co.db_id is not None
    ][:2]
    for obj, address in ((first, "1/1/1"), (second, "1/1/2")):
        ga = proj.create_group_address(address, "Light")
        assert ga is not None and obj.db_id is not None
        assert proj.link_com_object_to_ga(obj.db_id, ga)
    proj.set_flag(device, first.id, "read", not first.flags.read)
    ui = device.dynamic_ui
    assert ui is not None
    ref, value = next(
        (ref, value)
        for ref in ui.parameter_ref_ids()
        if (value := ui.indexer.default_value(ref)) in ("0", "1")
    )
    proj._svc.set_parameter(  # pyright: ignore[reportPrivateUsage]
        proj._pid,  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage, reportArgumentType]
        device.node_id,
        ref,
        "1" if value == "0" else "0",
    )
    proj._bump()  # pyright: ignore[reportPrivateUsage]


def test_the_loss_counts_what_the_device_holds_of_its_own(tmp_path: Path) -> None:
    _cat, proj = _with_other_program(tmp_path)
    assert not proj.application_change_loss(proj.devices[0])
    _configure(proj)
    loss = proj.application_change_loss(proj.devices[0])
    assert loss == ApplicationChangeLoss(parameters=1, links=2, group_objects=1)
    assert change_loss_lines(loss) == [
        S.EDITOR_TAB_PARAMETERS.format(count=1),
        f"{S.CONFIG_INCLUDE_LINKS} (2)",
        S.CHANGE_APP_LOSS_OBJECTS.format(count=1),
    ]
    device = proj.devices[0]
    proj.remove_device(device.node_id)
    assert not proj.application_change_loss(device)
    proj.close()
    assert not proj.application_change_loss(device)


def test_names_of_channels_and_parameters_are_lost_too(tmp_path: Path) -> None:
    # Both come in with an imported project, the editor does not show them.
    _cat, proj = _with_other_program(tmp_path)
    (device,) = proj.devices
    ui = device.dynamic_ui
    assert ui is not None
    ref = ui.parameter_ref_ids()[0]
    value = ui.indexer.default_value(ref)
    assert value is not None
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    svc = proj._svc  # pyright: ignore[reportPrivateUsage]
    svc.set_parameter(pid, device.node_id, ref, value)
    (row,) = svc.devices(pid)
    assert not proj.application_change_loss(device)
    row.parameters[0].customized_text = "Ceiling light"
    row.extra_subtrees = {
        "ChannelInstances": '<ChannelInstances><ChannelInstance RefId="CH-1" Name="Hall" />'
        '<ChannelInstance RefId="CH-2" IsActive="true" /></ChannelInstances>'
    }
    loss = proj.application_change_loss(device)
    assert loss == ApplicationChangeLoss(parameters=1, channels=1)
    assert change_loss_lines(loss)[-1] == S.CHANGE_APP_LOSS_CHANNELS.format(count=1)
    proj.close()


@pytest.mark.parametrize("xml", [None, "", "<ChannelInstances", "<ChannelInstances />"])
def test_no_named_channels(xml: str | None) -> None:
    assert named_channels(xml) == 0


def test_a_default_under_an_unpadded_id_is_no_change() -> None:
    # The application writes the id with leading zeros, the project without them.
    fixtures = Path(__file__).parents[7] / "packages/prod/tests/fixtures"
    xml = (fixtures / "padded_ids_application.xml").read_bytes()
    app = parse_application_xml(xml, "M-00FA")[0]
    indexer = ApplicationIndexer(app.program)
    ref = "M-00FA_A-0008-01-0000_UP-99823_R-9982301"
    assert changed_parameters([Parameter(ref_id=ref, value="1")], indexer) == 0
    assert changed_parameters([Parameter(ref_id=ref, value="0")], indexer) == 1


def test_a_plugin_configuration_is_lost_too(tmp_path: Path) -> None:
    _cat, proj = _with_other_program(tmp_path)
    (device,) = proj.devices
    proj._svc.upsert_device_binary_data(  # pyright: ignore[reportPrivateUsage]
        proj._pid,  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage, reportArgumentType]
        device.node_id,
        "BLOB_PARA",
        b"1",
    )
    loss = proj.application_change_loss(device)
    assert loss == ApplicationChangeLoss(plugin_config=True)
    assert change_loss_lines(loss) == [S.EDITOR_TAB_PLUGIN_PARAMS]
    proj.close()


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _Frames:
    """The application program part of the device settings, on a real project."""

    def __init__(
        self, proj: ProjectService, monkeypatch: pytest.MonkeyPatch | None
    ) -> None:
        """``monkeypatch`` picks the program and answers the question; without it the widgets are
        the real ones."""

        def unused(*_args: Any) -> None:
            raise AssertionError("not expected")

        self.changed: list[str] = []

        def change(device: Any, program: Any) -> None:
            self.changed.append(program.id)
            assert proj.change_application(device, program)

        self.panel = ConfigurePanel(
            get_devices=lambda: proj.devices,
            get_selected_device=lambda: proj.devices[0],
            set_selected_device=unused,
            on_param_change=unused,
            on_individual_address_change=unused,
            on_name_change=unused,
            on_description_change=unused,
            set_flag=unused,
            get_links_for_com_object=cast(Any, unused),
            get_all_group_addresses=cast(Any, unused),
            on_link_com_object=unused,
            on_unlink_com_object=unused,
            on_auto_create_gas=unused,
            get_device_info=proj.get_device_info,
            get_change_targets=proj.application_change_targets,
            on_change_application=change,
            get_change_loss=proj.application_change_loss,
        )
        self.proj = proj
        self.texts: list[str] = []
        self._pick = False
        self._answer: int | None = None
        if monkeypatch is None:
            return
        selectable, text_wrapped = imgui.selectable, imgui.text_wrapped

        def picked(text: str, *args: Any) -> tuple[bool, bool]:
            drawn = selectable(text, *args)
            return (True, True) if self._pick and "_HP-copy" in text else drawn

        def spy_text(text: str) -> None:
            self.texts.append(text)
            text_wrapped(text)

        monkeypatch.setattr(configure, "begin_combo", lambda *_a: True)
        monkeypatch.setattr(configure, "end_combo", lambda: None)
        monkeypatch.setattr(configure.imgui, "selectable", picked)
        monkeypatch.setattr(configure.imgui, "text_wrapped", spy_text)
        monkeypatch.setattr(configure, "dialog_buttons", lambda *_a: self._answer)

    def draw(self, *, pick: bool = False, answer: int | None = None) -> bool:
        """One frame; returns whether the question is open after it."""
        self._pick, self._answer = pick, answer
        self.texts.clear()
        imgui.new_frame()
        imgui.begin("Device")
        self.panel._render_application_program(self.proj.devices[0])  # pyright: ignore[reportPrivateUsage]
        is_open = imgui.is_popup_open(S.CHANGE_APPLICATION)
        imgui.end()
        imgui.end_frame()
        return is_open


@pytest.mark.usefixtures("context")
def test_a_device_with_nothing_to_lose_changes_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cat, proj = _with_other_program(tmp_path)
    frames = _Frames(proj, monkeypatch)
    assert not frames.draw(pick=True)
    assert frames.changed == [f"{_HW}_HP-copy"]
    proj.close()


@pytest.mark.usefixtures("context")
def test_the_change_says_what_is_lost_and_waits_for_the_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cat, proj = _with_other_program(tmp_path)
    _configure(proj)
    steps = len(proj.history())
    loss = proj.application_change_loss(proj.devices[0])
    frames = _Frames(proj, monkeypatch)

    frames.draw(pick=True)
    assert frames.draw()
    question, *lines = frames.texts
    assert "Button" in question and "V2.1" in question
    assert lines == change_loss_lines(loss)
    # Cancel keeps everything.
    assert not frames.draw(answer=1)
    assert not frames.draw()
    assert frames.changed == [] and len(proj.history()) == steps

    frames.draw(pick=True)
    assert frames.draw()
    assert not frames.draw(answer=0)
    assert frames.changed == [f"{_HW}_HP-copy"]
    assert not proj.application_change_loss(proj.devices[0])
    assert len(proj.history()) == steps + 1
    assert proj.undo()
    assert proj.application_change_loss(proj.devices[0]) == loss
    proj.close()


@pytest.mark.usefixtures("context")
def test_the_question_closes_when_the_program_is_no_choice_any_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An MCP client changed the device while the question was open.
    _cat, proj = _with_other_program(tmp_path)
    _configure(proj)
    frames = _Frames(proj, monkeypatch)
    frames.draw(pick=True)
    assert frames.draw()
    (device,) = proj.devices
    assert proj.change_application(device, proj.application_change_targets(device)[0])
    assert not frames.draw(answer=0)
    assert frames.changed == []
    proj.close()


@pytest.mark.usefixtures("context")
def test_the_enter_that_chose_the_program_does_not_answer_the_question(
    tmp_path: Path,
) -> None:
    _cat, proj = _with_other_program(tmp_path)
    _configure(proj)
    frames = _Frames(proj, None)
    io = imgui.get_io()
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard

    def press(key: imgui.Key) -> bool:
        io.add_key_event(key, True)
        frames.draw()
        io.add_key_event(key, False)
        return [frames.draw() for _ in range(3)][-1]

    frames.draw()
    imgui.set_window_focus("Device")
    for key in (imgui.Key.tab, imgui.Key.space, imgui.Key.down_arrow):
        assert not press(key)
    assert press(imgui.Key.enter)
    assert frames.changed == []
    # The next Enter does.
    assert not press(imgui.Key.enter)
    assert frames.changed == [f"{_HW}_HP-copy"]
    proj.close()
