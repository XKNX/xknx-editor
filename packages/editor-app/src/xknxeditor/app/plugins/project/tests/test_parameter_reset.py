"""Resetting all parameters of a device: it ends as a device added new from its product, as one
undo step, and only the links named before are gone."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.history_labels import _history_label
from xknxeditor.app.plugins.project.service_mixins.parameter_reset import (
    ParameterReset,
    ResetRefusal,
)
from xknxeditor.app.plugins.project.tests.parameter_reset_support import (
    CALCULATED,
    CHANNEL_MODE,
    COPIED,
    FIRST,
    FIRST_ON,
    FUNCTION,
    HIDDEN,
    LOWER,
    SECOND,
    SECOND_ON,
    SOURCE,
    TEXT,
    UPPER,
    add_device,
    device_of,
    link,
    modules_of,
    object_ref,
    objects_of,
    open_project,
    reset_application,
    rows_of,
    set_value,
    values_of,
)
from xknxeditor.prod import Application


@pytest.fixture
def app() -> Application:
    return reset_application()


@pytest.fixture
def project(tmp_path: Path) -> ProjectService:
    return open_project(tmp_path)


def _change_everything(project: ProjectService, node_id: int) -> None:
    set_value(project, node_id, FUNCTION, "1")
    set_value(project, node_id, HIDDEN, "66")
    set_value(project, node_id, SOURCE, "5")
    set_value(project, node_id, TEXT, "Kitchen")
    set_value(project, node_id, UPPER, "200")
    set_value(project, node_id, LOWER, "100")
    set_value(project, node_id, f"{FIRST}_{CHANNEL_MODE}", "4")
    set_value(project, node_id, SECOND_ON, "1")
    set_value(project, node_id, f"{SECOND}_{CHANNEL_MODE}", "4")


def _like_new(project: ProjectService, node_id: int, app: Application) -> None:
    """The device has the values, modules and group objects of one added new."""
    new = add_device(project, app, "New")
    assert values_of(project, node_id) == values_of(project, new)
    assert modules_of(project, node_id) == modules_of(project, new)
    assert objects_of(project, node_id) == objects_of(project, new)


def test_a_reset_device_is_as_a_new_one(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    _change_everything(project, node_id)
    assert values_of(project, node_id)[CALCULATED] == "11"
    assert values_of(project, node_id)[COPIED] == "5"

    reset = project.reset_parameters(node_id)

    assert reset is not None
    # The function, the hidden one, the source, what is calculated and copied from it, the text,
    # the two limits, both modes and the switch of the second channel.
    assert (reset.parameters, reset.texts, reset.links) == (11, 1, ())
    _like_new(project, node_id, app)


def test_it_stays_so_when_the_device_is_calculated_anew(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    _change_everything(project, node_id)
    assert project.reset_parameters(node_id) is not None
    reset = values_of(project, node_id)
    project._calculate_anew({node_id}, now=True)
    assert values_of(project, node_id) == reset
    project._refresh_device(node_id)
    assert values_of(project, node_id) == reset


@pytest.mark.parametrize("mode", ["4", "0"])
def test_values_of_a_module_switched_off_do_not_come_back(
    project: ProjectService, app: Application, mode: str
) -> None:
    node_id = add_device(project, app)
    set_value(project, node_id, SECOND_ON, "1")
    set_value(project, node_id, f"{SECOND}_{CHANNEL_MODE}", "4")
    set_value(project, node_id, SECOND_ON, "0")
    set_value(project, node_id, f"{FIRST}_{CHANNEL_MODE}", mode)

    # Alone it is enough for a reset: it would show again with the module.
    reset = project.parameter_reset(node_id)
    assert reset.refusal is None
    assert reset.parameters == (2 if mode == "4" else 1)
    assert project.reset_parameters(node_id) == reset
    assert project.parameter_reset(node_id).refusal is ResetRefusal.UNCHANGED

    set_value(project, node_id, SECOND_ON, "1")
    assert values_of(project, node_id)[f"{SECOND}_{CHANNEL_MODE}"] == "0"
    assert f"{SECOND}_O-1_R-1" in objects_of(project, node_id)


def test_a_module_the_defaults_need_comes_back(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    set_value(project, node_id, f"{FIRST}_{CHANNEL_MODE}", "4")
    set_value(project, node_id, FIRST_ON, "0")
    assert modules_of(project, node_id) == []

    assert project.reset_parameters(node_id) is not None

    _like_new(project, node_id, app)
    assert f"{FIRST}_O-1_R-1" in objects_of(project, node_id)


def _kept_rows(
    project: ProjectService, node_id: int, com_object_id: int
) -> list[dict[str, Any]]:
    """The group object as stored, and its links."""
    return [
        row
        for row in rows_of(project, node_id)
        if row.get("com_object_id") == com_object_id
        or (row["id"] == com_object_id and "read_flag" in row)
    ]


def test_only_the_links_named_go(project: ProjectService, app: Application) -> None:
    node_id = add_device(project, app)
    _change_everything(project, node_id)
    kept = link(project, node_id, object_ref(1), 1)
    link(project, node_id, object_ref(3), 2)
    link(project, node_id, f"{SECOND}_O-2_R-2", 3)
    device = device_of(project, node_id)
    project.set_flag(device, object_ref(1), "read", True)
    project.set_com_object_description(device, object_ref(1), "Kitchen lamp")
    before = _kept_rows(project, node_id, kept)
    assert len(before) == 2

    preview = project.parameter_reset(node_id)
    with project.collect_removed_links() as removed:
        assert project.reset_parameters(node_id) == preview

    assert [(link.group_object, link.group_address) for link in preview.links] == [
        (f"{device.individual_address} #3 Object 3", "0/0/2 Group 2"),
        (f"{device.individual_address} #12 Dim", "0/0/3 Group 3"),
    ]
    assert removed == list(preview.links)
    after = rows_of(project, node_id)
    assert [row["com_object_id"] for row in after if "is_sending" in row] == [kept]
    assert _kept_rows(project, node_id, kept) == before


def test_the_rest_of_the_device_stays(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    pid = project.pid
    assert pid is not None
    project._svc.set_fields(
        pid,
        [["device", node_id, {"description": "Hall", "comment": "Ask first"}]],
    )
    _change_everything(project, node_id)
    before = rows_of(project, node_id)[0]
    assert project.reset_parameters(node_id) is not None
    assert rows_of(project, node_id)[0] == before


def test_it_is_one_step_that_undo_takes_back(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    _change_everything(project, node_id)
    link(project, node_id, object_ref(3), 2)
    link(project, node_id, f"{SECOND}_O-2_R-2", 3)
    before, values = rows_of(project, node_id), values_of(project, node_id)
    cursor = project.cursor

    assert project.reset_parameters(node_id) is not None
    after = rows_of(project, node_id)
    assert project.cursor == cursor + 1
    assert project.pid is not None
    peek = project._svc.peek_undo(project.pid)
    assert peek is not None
    address = device_of(project, node_id).individual_address
    assert _history_label(*peek) == f"Reset all parameters of {address} Lamp"

    for _ in range(2):
        assert project.undo()
        assert rows_of(project, node_id) == before
        assert values_of(project, node_id) == values
        assert project.redo()
        assert rows_of(project, node_id) == after


def test_undo_takes_values_calculated_since_away(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    set_value(project, node_id, TEXT, "Kitchen")
    before = rows_of(project, node_id)
    assert project.reset_parameters(node_id) is not None
    assert project.pid is not None
    project._svc.store_calculated_parameters(
        project.pid, node_id, [(HIDDEN, None, "7"), (TEXT, None, "Other")]
    )
    assert project.undo()
    parameters = [row for row in rows_of(project, node_id) if "value" in row]
    assert parameters == [row for row in before if "value" in row]


def test_a_failure_leaves_the_device_as_it_was(
    project: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.proj.core.events import SyncDeviceComObjects

    node_id = add_device(project, app)
    _change_everything(project, node_id)
    link(project, node_id, object_ref(3), 2)
    before, values = rows_of(project, node_id), values_of(project, node_id)
    cursor = project.cursor

    def fail(*_args: object) -> None:
        raise RuntimeError("disk")

    monkeypatch.setattr(SyncDeviceComObjects, "apply", fail)
    with pytest.raises(RuntimeError, match="disk"):
        project.reset_parameters(node_id)
    assert project.cursor == cursor
    assert rows_of(project, node_id) == before
    assert values_of(project, node_id) == values


def test_the_device_is_to_be_downloaded_again(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    set_value(project, node_id, SOURCE, "5")
    project.record_download(node_id, "full")
    assert project.pending_downloads() == {}
    assert project.reset_parameters(node_id) is not None
    assert project.pending_downloads()[node_id] == ("parameters",)
    assert project.undo()
    assert project.pending_downloads() == {}
    assert project.redo()
    assert project.pending_downloads()[node_id] == ("parameters",)


def test_refused_while_the_device_is_programmed(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    other = add_device(project, app, "Other")
    for each in (node_id, other):
        set_value(project, each, SOURCE, "5")
    told: list[str] = []
    project.set_programming_guard(
        lambda node: "being programmed" if node in (None, node_id) else None,
        told.append,
    )
    before = rows_of(project, node_id)
    assert project.reset_parameters(node_id) is None
    set_value(project, node_id, SOURCE, "6")
    assert told == ["being programmed"] * 2
    assert rows_of(project, node_id) == before
    assert project.reset_parameters(other) is not None


def test_rejected_inputs_are_forgotten(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    set_value(project, node_id, SOURCE, "5")
    # Refused now, but not after the reset: it would be taken then.
    set_value(project, node_id, UPPER, "15")
    with pytest.raises(ValueError):
        set_value(project, node_id, LOWER, "18")
    assert project.refused_inputs()

    assert project.reset_parameters(node_id) is not None

    assert project.refused_inputs() == []
    assert project.param_error(node_id, LOWER) is None
    set_value(project, node_id, TEXT, "Hall")
    assert values_of(project, node_id)[LOWER] == "10"


def test_the_preview_changes_nothing(project: ProjectService, app: Application) -> None:
    node_id = add_device(project, app)
    _change_everything(project, node_id)
    link(project, node_id, object_ref(3), 2)
    before, cursor = rows_of(project, node_id), project.cursor
    preview = project.parameter_reset(node_id)
    assert (preview.parameters, len(preview.links)) == (11, 1)
    assert (rows_of(project, node_id), project.cursor) == (before, cursor)
    # It follows the project.
    set_value(project, node_id, TEXT, "Lamp")
    assert (project.parameter_reset(node_id).parameters) == 10
    assert project.parameter_reset(node_id).texts == 0


def test_a_label_of_its_own_stays_with_its_parameter(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    set_value(project, node_id, TEXT, "Kitchen")
    assert project.pid is not None
    session = project._svc._state(project.pid).session
    row = project._svc.device_row(project.pid, node_id)
    assert row is not None
    row.parameters[0].customized_text = "Name of the lamp"
    session.commit()

    assert project.reset_parameters(node_id) is not None

    row = project._svc.device_row(project.pid, node_id)
    assert row is not None
    labels = {p.ref_id: (p.value, p.customized_text) for p in row.parameters}
    assert labels[TEXT] == ("Lamp", "Name of the lamp")
    assert project.parameter_reset(node_id).refusal is ResetRefusal.UNCHANGED


def _with_binary_data(project: ProjectService, node_id: int) -> None:
    assert project.pid is not None
    project._svc.upsert_device_binary_data(project.pid, node_id, "Tool", b"data")


def _with_addin_data(project: ProjectService, node_id: int) -> None:
    assert project.pid is not None
    project._svc.set_device_addin_data(
        project.pid, node_id, "M00FA-A0007", {"a": b"data"}
    )


def _unchanged(project: ProjectService, node_id: int) -> None:
    while values_of(project, node_id)[SOURCE] != "1":
        assert project.undo()


@pytest.mark.parametrize(
    ("make", "refusal"),
    [
        (_with_binary_data, ResetRefusal.PLUGIN_DATA),
        (_with_addin_data, ResetRefusal.PLUGIN_DATA),
        (_unchanged, ResetRefusal.UNCHANGED),
    ],
)
def test_devices_that_cannot_be_reset(
    project: ProjectService,
    app: Application,
    make: Callable[[ProjectService, int], None],
    refusal: ResetRefusal,
) -> None:
    node_id = add_device(project, app)
    set_value(project, node_id, SOURCE, "5")
    make(project, node_id)
    project._bump()
    before = rows_of(project, node_id)
    assert project.parameter_reset(node_id).refusal is refusal
    with pytest.raises(ValueError, match=refusal.text):
        project.reset_parameters(node_id)
    assert rows_of(project, node_id) == before


def test_a_device_without_parameters_or_product_data(project: ProjectService) -> None:
    supply = project.add_device("P-2", None, "Supply", None)
    assert supply is not None
    assert project.parameter_reset(supply).refusal in (
        ResetRefusal.NO_PARAMETERS,
        ResetRefusal.NO_PRODUCT_DATA,
    )
    assert project.parameter_reset(999).refusal is ResetRefusal.NO_PRODUCT_DATA


def test_a_device_with_pages_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.tests.smarttouch_support import (
        project_with,
        synthetic_app,
    )

    project, node_id = project_with(tmp_path, monkeypatch, synthetic_app())
    assert project.parameter_reset(node_id).refusal is ResetRefusal.OWN_PAGES
    with pytest.raises(ValueError, match="pages of its own"):
        project.reset_parameters(node_id)
    project.close()


def test_a_device_whose_product_file_is_gone(
    project: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = add_device(project, app)
    set_value(project, node_id, SOURCE, "5")

    def gone(*_args: object) -> None:
        raise FileNotFoundError("product")

    monkeypatch.setattr(project, "_initial_device", gone)
    before = rows_of(project, node_id)
    assert project.parameter_reset(node_id).refusal is ResetRefusal.NO_PRODUCT_DATA
    with pytest.raises(ValueError, match="product data of this device is missing"):
        project.reset_parameters(node_id)
    assert rows_of(project, node_id) == before


def test_nothing_is_told_while_another_thread_holds_the_project(
    project: ProjectService, app: Application
) -> None:
    node_id = add_device(project, app)
    set_value(project, node_id, SOURCE, "5")
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with project.io_lock:
            held.set()
            done.wait(30)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(30)
        assert project.parameter_reset(node_id) == ParameterReset()
    finally:
        done.set()
        thread.join()
    assert project.parameter_reset(node_id).parameters == 3


@pytest.mark.parametrize("refusal", list(ResetRefusal))
def test_every_refusal_has_a_reason(refusal: ResetRefusal) -> None:
    assert refusal.text
