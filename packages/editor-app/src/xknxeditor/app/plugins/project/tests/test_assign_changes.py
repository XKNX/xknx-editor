"""The values Assigns write in an edit, and the defaults of the targets whose Assigns stop applying,
are stored with the edit as one undo step; an undo sets back the stored values without such
resets. A device's first evaluation after the project opened and the one after an undo or redo
of its parameters calculate it anew: every Assign that applies writes its target once, stored as
no undo step. The rebuilds after edits go on from the stored values."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.paste import PasteOptions, PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.history_labels import (
    _parameter_devices,
)
from xknxeditor.catalog.core.hardware import ProgramSummary
from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj.models import ComObject

APP = "M-00FA_A-0007-01-0000"
ENABLED = f"{APP}_P-1_R-1"
TYPE = f"{APP}_P-2_R-2"
MODE = f"{APP}_P-3_R-3"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = (
            parent
            / "packages"
            / "prod"
            / "tests"
            / "fixtures"
            / "fan_coil_application.xml"
        )
        if cand.exists():
            return cand
    raise FileNotFoundError("fan_coil_application.xml not found")


@pytest.fixture
def app() -> Application:
    return parse_application_xml(_fixture().read_bytes(), "M-00FA")[0]


@pytest.fixture
def proj(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    return service


def _stored(proj: ProjectService, node_id: int) -> dict[str, str]:
    proj._refresh_device(node_id)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return {p.ref_id: p.value for p in device.parameter_instance_refs}


def _value(proj: ProjectService, node_id: int, ref_id: str) -> str | None:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    device.get_ui()
    return device.get_param_value(ref_id)


def _objects(proj: ProjectService, node_id: int) -> list[str]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return sorted(co.id.rsplit("_", 2)[-2] for co in device.com_objects)


def test_an_edit_stores_what_its_assigns_did(
    proj: ProjectService, app: Application
) -> None:
    node_id = proj.add_device("P-1", "HP-1", "Fan Coil", app)
    assert node_id is not None
    assert _value(proj, node_id, TYPE) == "0"
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_param(device, ENABLED, "1")
    # Type's Assign stopped applying: its default; Type 1 assigns Mode 2.
    assert _stored(proj, node_id) == {ENABLED: "1", TYPE: "1", MODE: "2"}
    assert "O-3" in _objects(proj, node_id)

    assert proj.undo()
    assert _stored(proj, node_id) == {}
    assert _value(proj, node_id, TYPE) == "0"
    assert proj.redo()
    assert _stored(proj, node_id) == {ENABLED: "1", TYPE: "1", MODE: "2"}


def test_an_undo_keeps_the_stored_values(
    proj: ProjectService, app: Application
) -> None:
    node_id = proj.add_device("P-1", "HP-1", "Fan Coil", app)
    assert node_id is not None
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_param(device, ENABLED, "1")
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_param(device, TYPE, "2")
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_param(device, ENABLED, "0")
    assert _stored(proj, node_id) == {ENABLED: "0", TYPE: "0", MODE: "1"}
    # Back to Type 2 with the channel on: no reset of Type, although its Assign stops applying.
    assert proj.undo()
    assert _stored(proj, node_id) == {ENABLED: "1", TYPE: "2", MODE: "2"}
    assert _value(proj, node_id, TYPE) == "2"


def test_a_target_set_directly_keeps_its_value_after_the_rebuild(
    proj: ProjectService, app: Application
) -> None:
    # The device is built again from the stored values after each edit: the Assign of Type 1
    # writes Mode only when it starts applying again, not at each rebuild.
    node_id = proj.add_device("P-1", "HP-1", "Fan Coil", app)
    assert node_id is not None
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_param(device, ENABLED, "1")
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_param(device, MODE, "1")
    assert _stored(proj, node_id)[MODE] == "1"
    assert _value(proj, node_id, MODE) == "1"
    assert "O-3" not in _objects(proj, node_id)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_param(device, f"{APP}_P-4_R-4", "1")
    assert _value(proj, node_id, MODE) == "1"
    # Off and on again: the Assign starts applying and writes Mode.
    for enabled in ("0", "1"):
        device = proj.find_device_by_node_id(node_id)
        assert device is not None
        proj.set_param(device, ENABLED, enabled)
    assert _value(proj, node_id, MODE) == "2"
    assert "O-3" in _objects(proj, node_id)


def _row_values(proj: ProjectService, node_id: int) -> dict[str, str]:
    """The values the project stores for the device."""
    assert proj._pid is not None
    row = next(
        r for r in proj._svc.devices(proj._pid, with_contents=True) if r.id == node_id
    )
    return {p.ref_id: p.value for p in row.parameters}


def _set(proj: ProjectService, node_id: int, ref_id: str, value: str) -> None:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_param(device, ref_id, value)


def _mode_set_directly(proj: ProjectService, app: Application) -> int:
    """A device whose Mode, the target of the Assign of Type 1, was set directly."""
    node_id = proj.add_device("P-1", "HP-1", "Fan Coil", app)
    assert node_id is not None
    _set(proj, node_id, ENABLED, "1")
    _set(proj, node_id, MODE, "1")
    assert _value(proj, node_id, MODE) == "1"
    return node_id


def _reopened(proj: ProjectService, app: Application, path: Path) -> ProjectService:
    proj.close()
    service = ProjectService(proj._catalog)
    service.set_logger(Logger(LogService(), "project"))
    service._resolve_app = lambda program_ref, application_ref=None: app  # type: ignore[method-assign]
    service.open(path)
    return service


def test_a_device_first_used_after_opening_is_calculated_anew(
    proj: ProjectService, app: Application, tmp_path: Path
) -> None:
    # Every Assign that applies writes its target once: Mode gets the value of the Assign of
    # Type 1 again. It is stored, but as no undo step.
    node_id = _mode_set_directly(proj, app)
    proj = _reopened(proj, app, tmp_path / "p.xknx")
    history = len(proj.history())
    assert _row_values(proj, node_id)[MODE] == "1"
    assert _value(proj, node_id, MODE) == "2"
    proj.take_calculated_values()
    assert _row_values(proj, node_id)[MODE] == "2"
    assert len(proj.history()) == history
    assert proj.undo()
    assert _row_values(proj, node_id)[MODE] == "2"
    # Built again after an edit, the device goes on from its stored values.
    assert proj.redo()
    _set(proj, node_id, MODE, "1")
    _set(proj, node_id, f"{APP}_P-4_R-4", "1")
    assert _value(proj, node_id, MODE) == "1"


def _edit(proj: ProjectService, device: Device, ref_id: str, value: str) -> None:
    proj.edit_params(device, [(ref_id, value)])


def _commit(proj: ProjectService, device: Device, ref_id: str, value: str) -> None:
    active = proj.parameter_driven_com_objects(device)
    changes = device.change_param_values([(ref_id, value)], validate=True)
    proj.commit_param_changes(device, changes, active)


def _script(proj: ProjectService, device: Device, ref_id: str, value: str) -> None:
    active = proj.parameter_driven_com_objects(device)
    ui = device.begin_script()
    assert ui is not None
    changes = ui.edit_parameters([(ref_id, value)], validate=True)
    device.end_script()
    assert proj.persist_script_changes(device.node_id, changes, "Script")
    proj.finish_script_changes(device.node_id, active)


@pytest.mark.parametrize("store", [_edit, _commit, _script])
@pytest.mark.parametrize(
    ("ref_id", "value", "type_", "redone"),
    [
        # Mode itself, set to the value stored before the calculation.
        (MODE, "1", "1", "2"),
        # Type 0 ends the Assign, which resets Mode to its default: the same value again.
        (TYPE, "0", "0", "1"),
    ],
)
def test_the_first_edit_after_opening_is_kept(
    proj: ProjectService,
    app: Application,
    tmp_path: Path,
    store: Callable[[ProjectService, Device, str, str], None],
    ref_id: str,
    value: str,
    type_: str,
    redone: str,
) -> None:
    # Stored is Mode 1, calculated anew Mode 2, and the edit makes it 1 again before the
    # calculated value was stored.
    node_id = _mode_set_directly(proj, app)
    proj = _reopened(proj, app, tmp_path / "p.xknx")
    history = len(proj.history())
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    store(proj, device, ref_id, value)
    assert _row_values(proj, node_id) == {ENABLED: "1", TYPE: type_, MODE: "1"}
    assert _value(proj, node_id, MODE) == "1"
    assert "O-3" not in _objects(proj, node_id)
    # A script's values and group objects are two steps.
    steps = 2 if store is _script else 1
    assert len(proj.history()) == history + steps
    # The undo leads to the calculated value, not to the one before it.
    for _ in range(steps):
        assert proj.undo()
    assert _row_values(proj, node_id) == {ENABLED: "1", TYPE: "1", MODE: "2"}
    assert "O-3" in _objects(proj, node_id)
    # Calculated anew after the redo: Type 1 assigns Mode 2 again (see below).
    for _ in range(steps):
        assert proj.redo()
    assert _row_values(proj, node_id) == {ENABLED: "1", TYPE: type_, MODE: redone}
    if (
        store is not _script
    ):  # Its second step sets the group objects of the first time.
        assert ("O-3" in _objects(proj, node_id)) == (redone == "2")


def test_a_recalculation_after_opening_starts_from_the_calculated_values(
    proj: ProjectService, app: Application, tmp_path: Path
) -> None:
    node_id = _mode_set_directly(proj, app)
    proj = _reopened(proj, app, tmp_path / "p.xknx")
    assert proj.recalculate_params(node_id, [TYPE]) == {}
    assert _row_values(proj, node_id)[MODE] == "2"
    assert not proj.calculated_devices()


@pytest.mark.parametrize("mode", ["0", "1", "2", "refused"])
def test_the_first_edit_after_opening_starts_from_the_calculated_group_objects(
    proj: ProjectService, tmp_path: Path, mode: str
) -> None:
    # Mode 1 shows object 4, Mode 2 object 3, Mode 0 none of them.
    fourth_object = f'<ComObjectRefRef RefId="{APP}_O-4_R-4" />'
    third_object = f'<ComObjectRefRef RefId="{APP}_O-3_R-3" />'
    xml = _fixture().read_text(encoding="utf-8").replace(fourth_object, "")
    assert xml.count(third_object) == 1
    xml = xml.replace(
        third_object, f'{third_object}</when><when test="1">{fourth_object}'
    )
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    node_id = _mode_set_directly(proj, app)
    assert "O-4" in _objects(proj, node_id)
    proj = _reopened(proj, app, tmp_path / "p.xknx")
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    if mode == "refused":
        with pytest.raises(ValueError):
            proj.edit_params(device, [(MODE, "9")])
    else:
        proj.edit_params(device, [(MODE, mode)])
    # The caller goes on with the device it has.
    assert device.get_param_value(MODE) == (mode if mode != "refused" else "2")
    shown = {"0": [], "1": ["O-4"]}.get(mode, ["O-3"])
    current = proj.find_device_by_node_id(node_id)
    assert current is not None
    for objects in (current.com_objects, current.get_visible_com_objects()):
        names = {co.id.rsplit("_", 2)[-2] for co in objects}
        assert sorted(names & {"O-3", "O-4"}) == shown
    # What the project stores, which an export writes.
    assert proj._pid is not None
    row = proj._svc.device_row(proj._pid, node_id)
    assert row is not None
    stored = {co.ref_id.rsplit("_", 2)[-2] for co in row.com_objects}
    assert sorted(stored & {"O-3", "O-4"}) == shown


@pytest.mark.parametrize("evaluated", [False, True])
def test_a_changed_application_gets_nothing_calculated_for_the_old_one(
    proj: ProjectService,
    app: Application,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evaluated: bool,
) -> None:
    # As over MCP: what is lost is read and the application changed before the next frame
    # stores what the first evaluation after opening calculated.
    node_id = _mode_set_directly(proj, app)
    proj = _reopened(proj, app, tmp_path / "p.xknx")
    other_id = APP.replace("A-0007", "A-0008")
    xml = _fixture().read_text(encoding="utf-8").replace("A-0007", "A-0008")
    other = parse_application_xml(xml.encode(), "M-00FA")[0]
    monkeypatch.setattr(proj._catalog, "get_application", lambda _id: other)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    if evaluated:
        assert device.dynamic_ui is not None
    assert proj.application_change_loss(device).parameters
    # Reading the loss calculates nothing.
    assert device.evaluated == evaluated
    before = _row_values(proj, node_id)

    program = ProgramSummary("HP-2", "H-1", other_id, "Other", 8, 1, "Registered")
    proj._resolve_app = lambda program_ref, application_ref=None: (  # type: ignore[method-assign]
        other if program_ref == "HP-2" else app
    )
    assert proj.change_application(device, program)
    assert proj._pid is not None
    row = next(r for r in proj._svc.devices(proj._pid) if r.id == node_id)
    refs = [p.ref_id for p in row.parameters] + [co.ref_id for co in row.com_objects]
    assert refs and not [ref for ref in refs if ref.startswith(APP)]
    assert proj.undo()
    # As before the change, with what the first evaluation calculates.
    assert _row_values(proj, node_id) == {**before, MODE: "2"}


def _newer_version(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A newer version of ``app`` in the catalog, which the device can be updated to."""
    newer_id = APP.replace("A-0007-01", "A-0007-02")
    xml = (
        _fixture()
        .read_text(encoding="utf-8")
        .replace("A-0007-01", "A-0007-02")
        .replace('ApplicationVersion="1"', 'ApplicationVersion="2"')
    )
    newer = parse_application_xml(xml.encode(), "M-00FA")[0]
    target = ProgramSummary("HP-2", "H-1", newer_id, "Fan Coil", 7, 2, "Registered")
    monkeypatch.setattr(proj, "local_update_target", lambda _device: target)
    monkeypatch.setattr(
        proj._catalog,
        "get_application",
        lambda app_id: newer if app_id == newer_id else None,
    )
    proj._resolve_app = lambda program_ref, application_ref=None: (  # type: ignore[method-assign]
        newer if program_ref == "HP-2" else app
    )


@pytest.mark.parametrize("evaluated", [False, True])
def test_an_updated_application_gets_nothing_calculated_for_the_old_one(
    proj: ProjectService,
    app: Application,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evaluated: bool,
) -> None:
    node_id = _mode_set_directly(proj, app)
    proj = _reopened(proj, app, tmp_path / "p.xknx")
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    if evaluated:
        assert device.dynamic_ui is not None
    assert device.evaluated == evaluated
    before = _row_values(proj, node_id)

    _newer_version(proj, app, monkeypatch)
    assert proj.update_application(device) is not None
    assert proj._pid is not None
    row = next(r for r in proj._svc.devices(proj._pid) if r.id == node_id)
    refs = [p.ref_id for p in row.parameters] + [co.ref_id for co in row.com_objects]
    assert refs and not [ref for ref in refs if ref.startswith(APP)]
    updated_values = _row_values(proj, node_id)
    assert updated_values[MODE.replace("A-0007-01", "A-0007-02")] == "2"

    assert proj.undo()
    row = next(r for r in proj._svc.devices(proj._pid) if r.id == node_id)
    param_refs = [p.ref_id for p in row.parameters]
    assert len(param_refs) == len(set(param_refs))
    assert _row_values(proj, node_id) == {**before, MODE: "2"}

    assert proj.redo()
    row = next(r for r in proj._svc.devices(proj._pid) if r.id == node_id)
    refs = [p.ref_id for p in row.parameters] + [co.ref_id for co in row.com_objects]
    assert refs and not [ref for ref in refs if ref.startswith(APP)]
    assert _row_values(proj, node_id) == updated_values

    assert proj.undo()
    _set(proj, node_id, MODE, "1")
    assert _row_values(proj, node_id)[MODE] == "1"
    assert _value(proj, node_id, MODE) == "1"


def test_a_refused_update_stores_what_was_calculated_as_the_next_frame_does(
    proj: ProjectService,
    app: Application,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    node_id = _mode_set_directly(proj, app)
    proj = _reopened(proj, app, tmp_path / "p.xknx")
    _newer_version(proj, app, monkeypatch)
    proj.set_project_name("Before")
    proj.set_project_name("After")
    before = _row_values(proj, node_id)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None and not device.evaluated
    # The device can be edited, but a device it shares keys with is being programmed.
    monkeypatch.setattr(proj, "_step_conflict", lambda _step: "is programmed")
    refused: list[str] = []
    monkeypatch.setattr(proj, "_refused", refused.append)

    assert proj.update_application(device) is None
    assert refused == ["is programmed"]
    assert device.app is not None and device.app.id == APP
    stored = _row_values(proj, node_id)
    assert stored == {**before, MODE: "2"} != before
    # Nothing is left to store, and it is no undo step.
    proj.take_calculated_values()
    assert _row_values(proj, node_id) == stored
    monkeypatch.undo()
    assert proj.undo()
    info = proj.get_project_metadata()
    assert info is not None and info.name == "Before"
    assert _row_values(proj, node_id) == stored


def test_a_link_is_redone_after_the_calculation_showed_its_group_object(
    proj: ProjectService, app: Application
) -> None:
    node_id = _mode_set_directly(proj, app)
    # Type 1 assigns Mode 2 again, which shows Mode 1 (O-3).
    _set(proj, node_id, TYPE, "0")
    _set(proj, node_id, TYPE, "1")

    def objects() -> list[ComObject]:
        assert proj._pid is not None
        (row,) = proj._svc.devices(proj._pid)
        return row.com_objects

    def linked() -> list[str]:
        return [co.ref_id for co in objects() if co.links]

    (mode_1,) = (co.id for co in objects() if co.ref_id == f"{APP}_O-3_R-3")
    address = proj.create_group_address("1/0/1", "Mode 1")
    assert address is not None
    assert proj.link_com_object_to_ga(mode_1, address, is_sending=True) is not None
    assert linked() == [f"{APP}_O-3_R-3"]
    # Until Mode is no longer set directly. The calculation after the redo of that shows O-3
    # as no undo step, before the redo of the step that showed it.
    steps = 5
    for _ in range(steps):
        assert proj.undo()
    assert linked() == []
    for _ in range(steps):
        assert proj.redo()
    assert not proj.can_redo()
    assert linked() == [f"{APP}_O-3_R-3"]


def test_an_undo_or_redo_calculates_the_device_anew(
    proj: ProjectService, app: Application
) -> None:
    node_id = _mode_set_directly(proj, app)
    _set(proj, node_id, f"{APP}_P-4_R-4", "1")
    assert _value(proj, node_id, MODE) == "1"
    history = len(proj.history())
    # The undo of the other edit: Mode gets the Assign's value, stored as no undo step.
    assert proj.undo()
    assert _value(proj, node_id, MODE) == "2"
    assert _row_values(proj, node_id)[MODE] == "2"
    assert len(proj.history()) == history
    # The value set directly comes back with its redo, and is written over at once.
    assert proj.undo()
    assert proj.redo()
    assert _value(proj, node_id, MODE) == "2"
    assert _row_values(proj, node_id)[MODE] == "2"


def test_a_step_is_redone_when_a_calculated_value_took_its_row_id(
    proj: ProjectService,
) -> None:
    # Mode is assigned 2, and while Lock is 0 then 0. Calculated anew after the redo of Lock, it
    # gets a row, as no undo step, under the id that Enabled had before the undo.
    lock = f"{APP}_P-6_R-6"
    shown = f'<ParameterRefRef RefId="{lock}" />'
    assigns = (
        f'<Assign TargetParamRefRef="{MODE}" Value="2" />'
        f'<choose ParamRefId="{lock}"><when test="0">'
        f'<Assign TargetParamRefRef="{MODE}" Value="0" /></when></choose>'
    )
    xml = _fixture().read_text(encoding="utf-8")
    assert xml.count(shown) == 1
    xml = xml.replace(shown, shown + assigns)
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    node_id = proj.add_device("P-1", "HP-1", "Fan Coil", app)
    assert node_id is not None
    _set(proj, node_id, lock, "1")
    _set(proj, node_id, ENABLED, "1")
    assert _row_values(proj, node_id) == {lock: "1", ENABLED: "1"}
    assert proj.undo() and proj.undo()

    assert proj.redo()
    assert _row_values(proj, node_id) == {lock: "1", MODE: "2"}
    for _ in range(2):
        assert proj.redo()
        assert _row_values(proj, node_id) == {lock: "1", MODE: "2", ENABLED: "1"}
        assert not proj.can_redo()
        assert proj.undo()
        assert _row_values(proj, node_id) == {lock: "1", MODE: "2"}


def test_a_cached_export_follows_the_calculation_after_opening(
    proj: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A device's tree cached while its Mode is set directly (an in-session evaluation) is not
    the one after reopening: the first evaluation then calculates the device anew, Mode gets
    the Assign's value and its channel's object is in the tree. The export after reopening
    evaluates the device, and once the calculated values are stored and cached, an export after
    opening takes the tree from the cache."""
    import hashlib
    import zipfile

    from xknxeditor.app.languages import product_text_languages
    from xknxeditor.prod.application import ApplicationSource
    from xknxeditor.proj import export_knxproj
    from xknxeditor.proj.core import export_inputs

    fourth_object = f'<ComObjectRefRef RefId="{APP}_O-4_R-4" />'
    conditional_channel = (
        f'<choose ParamRefId="{MODE}"><when test="2">'
        f'<Channel Id="{APP}_CH-3" Name="Mode" Text="Mode" Number="3">'
        f'<ParameterBlock Id="{APP}_PB-5" Text="Mode">{fourth_object}</ParameterBlock>'
        "</Channel></when></choose>"
    )
    xml = (
        _fixture()
        .read_text()
        .replace(fourth_object, "")
        .replace("</Dynamic>", conditional_channel + "</Dynamic>")
        .encode()
    )
    app = parse_application_xml(xml, "M-00FA")[0]
    app.source = ApplicationSource(
        hashlib.sha256(xml).hexdigest(),
        product_text_languages(),
        tmp_path,
    )
    node_id = _mode_set_directly(proj, app)
    proj._refresh_device(node_id)
    cold = proj.export_inputs().group_object_trees
    assert "O-3_R-3" not in cold[node_id]
    assert node_id in proj._svc.device_export_input_snapshots(proj._pid)
    reopened = _reopened(proj, app, tmp_path / "p.xknx")
    cached = reopened.export_inputs().group_object_trees
    evaluated = reopened.group_object_trees()
    assert "O-3_R-3" in evaluated[node_id]
    installations = []
    for label, inputs in [("cached", cached), ("evaluated", evaluated)]:
        archive = tmp_path / f"{label}.knxproj"
        export_knxproj(tmp_path / "p.xknx", archive, group_object_trees=inputs)
        with zipfile.ZipFile(archive) as project:
            member = next(
                name for name in project.namelist() if name.endswith("/0.xml")
            )
            installations.append(project.read(member))
    assert installations[0] == installations[1]
    assert cached == evaluated
    # The calculation's values are stored; evaluated once more for them, the tree is cached
    # as one a calculation anew does not change.
    again = _reopened(reopened, app, tmp_path / "p.xknx")
    assert again.export_inputs().group_object_trees == evaluated
    again = _reopened(again, app, tmp_path / "p.xknx")
    built: list[object] = []
    original = export_inputs.group_object_tree_xml
    monkeypatch.setattr(
        export_inputs,
        "group_object_tree_xml",
        lambda *args: built.append(args) or original(*args),
    )
    assert again.export_inputs().group_object_trees == evaluated
    assert built == []
    again.close()


def test_a_project_model_has_the_links_left_by_calculated_values_not_stored_yet(
    proj: ProjectService, tmp_path: Path
) -> None:
    """Building the devices stores the values calculated after opening, which can end a linked
    group object: the model reads its rows after that."""
    from xknxeditor.app.plugins.project.project_model import build_project_model

    fourth_object = f'<ComObjectRefRef RefId="{APP}_O-4_R-4" />'
    xml = _fixture().read_text().replace(fourth_object, "")
    # Object 4 is there while Type is 1, which the Assign of Lock 1 sets to 0.
    xml = xml.replace('<when test="1 2">', f'<when test="1 2">{fourth_object}')
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    node_id = proj.add_device("P-1", "HP-1", "Fan Coil", app)
    assert node_id is not None
    for ref, value in ((ENABLED, "1"), (f"{APP}_P-6_R-6", "1"), (TYPE, "1")):
        _set(proj, node_id, ref, value)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    linked = next(co for co in device.com_objects if co.id == f"{APP}_O-4_R-4")
    assert linked.db_id is not None and proj._pid is not None
    address = proj._svc.create_group_address(proj._pid, 0, 0x0801, "Light")
    proj.link_com_object_to_ga(linked.db_id, address, is_sending=True)

    proj = _reopened(proj, app, tmp_path / "p.xknx")
    assert _value(proj, node_id, TYPE) == "0"
    # Any other edit: the devices are read again.
    proj._bump()
    model = build_project_model(proj, tool_version="test")
    assert model["communication_objects"] == {}
    assert "O-4" not in _objects(proj, node_id)


def test_an_undo_of_a_composite_step_calculates_the_device_anew(
    proj: ProjectService, app: Application
) -> None:
    # Switching the channel off stores the defaults of the targets with the group objects it
    # changes; its undo sets Mode back to the value set directly, which the Assign writes over.
    node_id = _mode_set_directly(proj, app)
    _set(proj, node_id, ENABLED, "0")
    assert proj._pid is not None
    peek = proj._svc.peek_undo(proj._pid)
    assert peek is not None and peek[0] == "Composite"
    assert proj.undo()
    assert _value(proj, node_id, MODE) == "2"
    assert _row_values(proj, node_id)[MODE] == "2"
    assert "O-3" in _objects(proj, node_id)


def test_a_jump_in_the_history_calculates_the_device_anew(
    proj: ProjectService, app: Application
) -> None:
    node_id = _mode_set_directly(proj, app)
    _set(proj, node_id, f"{APP}_P-4_R-4", "1")
    _set(proj, node_id, f"{APP}_P-4_R-4", "0")
    # Back to the step that set Mode directly (the history lists the newest first).
    proj.jump_to(proj.history()[2].id)
    assert _value(proj, node_id, MODE) == "2"
    proj.take_calculated_values()
    assert _row_values(proj, node_id)[MODE] == "2"


def test_an_undo_over_several_devices_calculates_those_in_use_at_once(
    proj: ProjectService, app: Application
) -> None:
    # Both devices were used: the undo of one step over both stores what their Assigns write
    # at once, without either being shown again.
    nodes = [_mode_set_directly(proj, app) for _ in range(2)]
    with proj.one_undo_step():
        for node_id in nodes:
            _set(proj, node_id, f"{APP}_P-4_R-4", "1")
    assert [_row_values(proj, n)[MODE] for n in nodes] == ["1", "1"]
    assert proj.undo()
    assert [_row_values(proj, n)[MODE] for n in nodes] == ["2", "2"]
    assert [_value(proj, n, MODE) for n in nodes] == ["2", "2"]


def test_an_undone_application_update_or_change_calculates_the_device_anew() -> None:
    # Both set the device's parameter values, also inside a composite step.
    for event_type in ("UpdateDeviceApplication", "ChangeDeviceApplication"):
        assert _parameter_devices(event_type, {"device_id": 7}) == {7}
        step = {"events": [{"type": event_type, "data": {"device_id": 8}}]}
        assert _parameter_devices("Composite", step) == {8}
    assert _parameter_devices("SetComment", {"device_id": 7}) == set()


def test_a_copy_is_pasted_again_after_its_source_was_calculated_anew(
    proj: ProjectService,
) -> None:
    # Mode is assigned 2, and while Lock is 0 then 0. Calculated anew after the redo of Lock, it
    # is stored as no undo step, when the paste that is redone next remembers its rows.
    lock = f"{APP}_P-6_R-6"
    shown = f'<ParameterRefRef RefId="{lock}" />'
    assigns = (
        f'<Assign TargetParamRefRef="{MODE}" Value="2" />'
        f'<choose ParamRefId="{lock}"><when test="0">'
        f'<Assign TargetParamRefRef="{MODE}" Value="0" /></when></choose>'
    )
    xml = _fixture().read_text(encoding="utf-8")
    assert xml.count(shown) == 1
    xml = xml.replace(shown, shown + assigns)
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    proj._resolve_app = lambda program_ref, application_ref=None: app  # type: ignore[method-assign]
    source = proj.add_device("P-1", "HP-1", "Fan Coil", app)
    assert source is not None
    _set(proj, source, lock, "1")
    segment = proj.device_segments()[source]
    (copy,) = proj.paste(
        "device", [source], PasteTarget("segment", segment), PasteOptions()
    )
    pasted = _row_values(proj, copy)
    assert pasted[lock] == "1"
    assert proj.undo() and proj.undo()

    assert proj.redo()
    calculated = {lock: "1", MODE: "2"}
    assert _row_values(proj, source) == calculated
    for _ in range(2):
        assert proj.redo()
        assert _row_values(proj, copy) == pasted
        assert _row_values(proj, source) == calculated
        assert proj.undo()
        assert _row_values(proj, source) == calculated
