"""The Project Diff tab lists the parameters and group objects of a changed device under it,
collapsed, with their values in the open and in the other project."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools
from editor_gui.plugins.project.ui.tools import ToolsPanel
from editor_gui.widgets.tab_request import TabRequest
from xknxeditor.app.plugins.project.element_status import usage_label
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.project_diff import (
    DetailRow,
    DiffEntry,
    DiffJob,
    DiffOutcome,
    DiffResult,
    FieldChange,
)


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _panel() -> ToolsPanel:
    panel = object.__new__(ToolsPanel)
    panel._get_project_generation = lambda: 0  # pyright: ignore[reportPrivateUsage]
    panel._project_generation = 0  # pyright: ignore[reportPrivateUsage]
    panel._diff_other_name = "old.xknx"  # pyright: ignore[reportPrivateUsage]
    panel.show_backups = None
    return panel


def _job_panel(job: DiffJob) -> ToolsPanel:
    panel = _panel()
    panel._diff_result = None  # pyright: ignore[reportPrivateUsage]
    panel._diff_error = ""  # pyright: ignore[reportPrivateUsage]
    panel._diff_password_path = None  # pyright: ignore[reportPrivateUsage]
    panel._diff_password_focus = False  # pyright: ignore[reportPrivateUsage]
    panel._diff_job = None  # pyright: ignore[reportPrivateUsage]
    panel._diff_job_path = ""  # pyright: ignore[reportPrivateUsage]
    panel._on_diff_projects = lambda _path, _password: job  # pyright: ignore[reportPrivateUsage]
    return panel


@pytest.mark.usefixtures("context")
def test_a_running_comparison_shows_its_progress_and_can_be_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = DiffJob()
    panel = _job_panel(job)
    panel._run_diff("old.xknx", None)  # pyright: ignore[reportPrivateUsage]
    bars: list[str] = []
    monkeypatch.setattr(
        tools.imgui, "progress_bar", lambda _fraction, _size, text: bars.append(text)
    )
    pressed = [False]
    monkeypatch.setattr(tools.imgui, "button", lambda _label: pressed[0])

    def frame() -> None:
        imgui.new_frame()
        imgui.begin("Tools")
        panel._poll_diff_job()  # pyright: ignore[reportPrivateUsage]
        if panel._diff_job is not None:  # pyright: ignore[reportPrivateUsage]
            panel._render_diff_progress(panel._diff_job)  # pyright: ignore[reportPrivateUsage]
        imgui.end()
        imgui.end_frame()

    frame()
    job.progress(1, 3)
    frame()
    assert bars == [
        S.TOOLS_DIFF_READING,
        S.TOOLS_DIFF_PROGRESS.format(done=1, total=3),
    ]
    pressed[0] = True
    frame()
    assert job.cancel_requested
    # The worker ends it as stopped: nothing is shown.
    job.future.set_result(DiffOutcome(None, canceled=True))
    frame()
    assert panel._diff_job is None  # pyright: ignore[reportPrivateUsage]
    assert panel._diff_result is None  # pyright: ignore[reportPrivateUsage]
    assert panel._diff_other_name == ""  # pyright: ignore[reportPrivateUsage]


def test_the_outcome_of_a_comparison_is_shown_once_it_ended() -> None:
    job = DiffJob()
    panel = _job_panel(job)
    panel._run_diff("old.xknx", None)  # pyright: ignore[reportPrivateUsage]
    panel._poll_diff_job()  # pyright: ignore[reportPrivateUsage]
    assert panel._diff_job is job  # pyright: ignore[reportPrivateUsage]
    result = DiffResult(devices=[], group_addresses=[])
    job.future.set_result(DiffOutcome(result))
    panel._poll_diff_job()  # pyright: ignore[reportPrivateUsage]
    assert panel._diff_job is None  # pyright: ignore[reportPrivateUsage]
    assert panel._diff_result is result  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("needs_password", [False, True])
def test_a_password_is_asked_for_only_when_one_is_needed(needs_password: bool) -> None:
    job = DiffJob()
    panel = _job_panel(job)
    panel._run_diff("old.knxproj", None)  # pyright: ignore[reportPrivateUsage]
    job.future.set_result(DiffOutcome(None, "told", needs_password=needs_password))
    panel._poll_diff_job()  # pyright: ignore[reportPrivateUsage]
    assert panel._diff_error == "told"  # pyright: ignore[reportPrivateUsage]
    asked = panel._diff_password_path  # pyright: ignore[reportPrivateUsage]
    assert asked == ("old.knxproj" if needs_password else None)


def test_a_comparison_asked_from_elsewhere_shows_the_tab() -> None:
    job = DiffJob()
    panel = _job_panel(job)
    started: list[tuple[str, str | None]] = []

    def start(path: str, password: str | None) -> DiffJob:
        started.append((path, password))
        return job

    panel._on_diff_projects = start  # pyright: ignore[reportPrivateUsage]
    request = TabRequest()
    panel._tab_request = request  # pyright: ignore[reportPrivateUsage]
    panel.open_diff("backup.zip", "Backup of 2026-10-27 12:00", "secret")
    assert request.flags("diff") & imgui.TabItemFlags_.set_selected
    assert panel._diff_other_name == "Backup of 2026-10-27 12:00"  # pyright: ignore[reportPrivateUsage]
    assert started == [("backup.zip", "secret")]

    # One still running goes on.
    panel.open_diff("other.zip", "Other", None)
    assert request.flags("diff") & imgui.TabItemFlags_.set_selected
    assert started == [("backup.zip", "secret")]
    assert panel._diff_other_name == "Backup of 2026-10-27 12:00"  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures("context")
def test_the_backups_are_shown_from_the_tab(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _job_panel(DiffJob())
    panel._diff_dialog = None  # pyright: ignore[reportPrivateUsage]
    panel._diff_other_name = ""  # pyright: ignore[reportPrivateUsage]
    shown: list[bool] = []
    panel.show_backups = lambda: shown.append(True)
    monkeypatch.setattr(
        tools.imgui, "button", lambda label: label == S.TOOLS_DIFF_BACKUPS
    )
    imgui.new_frame()
    imgui.begin("Tools")
    panel._render_diff_tab()  # pyright: ignore[reportPrivateUsage]
    imgui.end()
    imgui.end_frame()
    assert shown == [True]


@pytest.mark.usefixtures("context")
def test_what_it_was_compared_with_is_a_line_with_the_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    panel = _job_panel(DiffJob())
    panel._diff_dialog = None  # pyright: ignore[reportPrivateUsage]
    panel._diff_other_name = "Backup of 2026-10-27 12:00"  # pyright: ignore[reportPrivateUsage]
    panel._diff_result = DiffResult(devices=[], group_addresses=[])  # pyright: ignore[reportPrivateUsage]
    lines: list[str] = []
    beside: list[bool] = []
    monkeypatch.setattr(tools.imgui, "text", lines.append)
    monkeypatch.setattr(
        tools.imgui, "text_colored", lambda _color, text: lines.append(text)
    )
    monkeypatch.setattr(
        tools, "same_line_if_fits", lambda _width, spacing=None: beside.append(True)
    )
    imgui.new_frame()
    imgui.begin("Tools")
    panel._render_diff_tab()  # pyright: ignore[reportPrivateUsage]
    imgui.end()
    imgui.end_frame()
    assert lines[-2:] == [
        S.TOOLS_DIFF_COMPARED_WITH.format(name="Backup of 2026-10-27 12:00"),
        S.TOOLS_DIFF_IDENTICAL,
    ]
    # The outcome goes beside it (where it fits).
    assert beside == [True]


def _values(field: str, current: str, other: str) -> str:
    """How a field that differs is shown: each value with the project it is in."""
    return f"{field}: '{current}' in the open project, '{other}' in old.xknx"


def _frame(panel: ToolsPanel, result: DiffResult) -> None:
    imgui.new_frame()
    imgui.begin("Tools")
    panel._render_diff_section(S.TOOLS_DIFF_DEVICES, result.devices)  # pyright: ignore[reportPrivateUsage]
    imgui.end()
    imgui.end_frame()


@pytest.mark.usefixtures("context")
def test_a_changed_device_lists_its_parameters_and_group_objects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = (
        DetailRow("parameter", "Channel A > Mode", "changed", "On", "Off"),
        DetailRow("group_object", "Switch", "changed", "1.001 -> 1/0/1", ""),
    )
    result = DiffResult(
        devices=[DiffEntry("1.1.5", "changed", "name 'A' -> 'B'", rows)],
        group_addresses=[],
    )
    panel = _panel()
    shown: list[str] = []
    real_text_wrapped = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        shown.append(text)
        real_text_wrapped(text)

    monkeypatch.setattr(tools.imgui, "text_wrapped", text_wrapped)
    _frame(panel, result)
    # Collapsed at first: only the device line.
    assert shown == ["1.1.5  name 'A' -> 'B'"]
    monkeypatch.setattr(tools, "tree_node", lambda *_a: True)
    monkeypatch.setattr(tools.imgui, "tree_pop", lambda: None)
    shown.clear()
    _frame(panel, result)
    assert shown == [
        "1.1.5  name 'A' -> 'B'",
        "Channel A > Mode",
        "On",
        "Off",
        "Switch",
        "1.001 -> 1/0/1",
        "-",
    ]


@pytest.mark.usefixtures("context")
def test_changed_fields_are_shown_in_the_language_of_the_editor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.app.plugins.project.project_diff import FIELD_NAMES

    # Every field has a text.
    assert {*S.TOOLS_DIFF_FIELD, *S.TOOLS_DIFF_DIFFERS} == set(FIELD_NAMES)
    entry = DiffEntry(
        "1/1/1",
        "changed",
        "the detail in English",
        changes=(
            FieldChange("description", "Auto", ""),
            FieldChange("security", "Auto", "On"),
            FieldChange("central", True, False),
            FieldChange("key"),
        ),
    )
    shown: list[str] = []
    monkeypatch.setattr(tools.imgui, "text_wrapped", shown.append)
    _frame(_panel(), DiffResult(devices=[entry], group_addresses=[]))
    fields = S.TOOLS_DIFF_FIELD
    assert shown == [
        f"1/1/1  {_values(fields['description'], 'Auto', '')}; "
        f"{_values(fields['security'], S.GA_SECURITY_AUTO, S.SECURITY_FORCED_ON)}; "
        f"{_values(fields['central'], S.BTN_YES, S.BTN_NO)}; "
        f"{S.TOOLS_DIFF_DIFFERS['key']}"
    ]


@pytest.mark.usefixtures("context")
def test_every_section_is_shown_with_what_differs_in_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status = FieldChange("status", "Undefined", "Locked")
    row = DetailRow("group_address", "Light", "added", "", "1/1/1 (SwitchOnOff)")
    member = DetailRow("device", "Switch", "removed", "1.1.1", "")
    result = DiffResult(
        devices=[],
        group_addresses=[],
        project=[
            DiffEntry(
                "House",
                "changed",
                "",
                changes=(FieldChange("style", "ThreeLevel", "Free"),),
            )
        ],
        group_ranges=[DiffEntry("1/2", "added", "Lights")],
        spaces=[
            DiffEntry(
                "House > Hall",
                "changed",
                "",
                changes=(
                    FieldChange("type", "Room", "Floor"),
                    FieldChange("usage", "SU-4", ""),
                ),
                type="Room",
            )
        ],
        functions=[
            DiffEntry(
                "House > Lamp",
                "changed",
                "",
                (row,),
                (FieldChange("type", "FT-1", "FT-6"),),
                "FT-1",
            )
        ],
        topology=[
            DiffEntry(
                "0",
                "changed",
                "",
                changes=(FieldChange("latency", "400", "2000"),),
                type="backbone",
            ),
            DiffEntry("1.1", "changed", "", changes=(status,), type="line"),
        ],
        trades=[DiffEntry("Electrics", "changed", "", (member,))],
    )
    panel = _job_panel(DiffJob())
    panel._diff_dialog = None  # pyright: ignore[reportPrivateUsage]
    panel._diff_result = result  # pyright: ignore[reportPrivateUsage]
    titles: list[str] = []
    shown: list[str] = []
    monkeypatch.setattr(tools.imgui, "separator_text", titles.append)
    monkeypatch.setattr(tools.imgui, "text_wrapped", shown.append)
    monkeypatch.setattr(tools, "tree_node", lambda *_a: True)
    monkeypatch.setattr(tools.imgui, "tree_pop", lambda: None)
    imgui.new_frame()
    imgui.begin("Tools")
    panel._render_diff_tab()  # pyright: ignore[reportPrivateUsage]
    imgui.end()
    imgui.end_frame()
    # Nothing differs in the devices and group addresses: they are not shown.
    assert titles[1:] == [
        f"{title} ({count})"
        for title, count in (
            (S.TOOLS_DIFF_PROJECT, 1),
            (S.TOOLS_DIFF_GROUPS, 1),
            (S.TOOLS_DIFF_SPACES, 1),
            (S.TOOLS_DIFF_FUNCTIONS, 1),
            (S.TOOLS_DIFF_TOPOLOGY, 2),
            (S.TOOLS_DIFF_TRADES, 1),
        )
    ]
    fields = S.TOOLS_DIFF_FIELD
    assert shown == [
        f"House  {_values(fields['style'], S.GA_STYLE_THREE_LEVEL, S.GA_STYLE_FREE)}",
        "1/2  Lights",
        f"{M.SPACES_TYPE_ROOM} House > Hall  "
        f"{_values(fields['type'], M.SPACES_TYPE_ROOM, M.SPACES_TYPE_FLOOR)}; "
        f"{_values(fields['usage'], usage_label('SU-4'), '')}",
        "House > Lamp  "
        f"{_values(fields['type'], M.SPACES_FN_TYPE_SWITCH, M.SPACES_FN_TYPE_DIM)}",
        "Light",
        "-",
        "1/1/1 (SwitchOnOff)",
        f"{S.PANEL_BACKBONE} 0  "
        f"{_values(fields['latency'], S.LATENCY_LAN, S.LATENCY_WAN)}",
        f"{S.TOOLS_DIFF_TOPOLOGY_TYPE['line']} 1.1  "
        f"{_values(fields['status'], M.STATUS_UNDEFINED, M.STATUS_LOCKED)}",
        "Electrics",
        "Switch",
        "1.1.1",
        "-",
    ]


def test_the_ip_routing_of_the_backbone_is_shown_as_its_fields_show_it() -> None:
    fields = S.TOOLS_DIFF_FIELD
    for change, text in (
        (
            FieldChange("multicast_address", "239.0.0.9", "224.0.23.12"),
            _values(fields["multicast_address"], "239.0.0.9", "224.0.23.12"),
        ),
        (
            FieldChange("latency", "400", "2000"),
            _values(fields["latency"], S.LATENCY_LAN, S.LATENCY_WAN),
        ),
        # Not one of the choices, but a project file can have it.
        (
            FieldChange("latency", "1500", "2000"),
            _values(fields["latency"], "1500 ms", S.LATENCY_WAN),
        ),
        (
            FieldChange("security", "On", "Auto"),
            _values(fields["security"], S.SECURITY_FORCED_ON, S.GA_SECURITY_AUTO),
        ),
        (FieldChange("key"), S.TOOLS_DIFF_DIFFERS["key"]),
    ):
        assert tools._change_text(change, "old.xknx") == text  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures("context")
def test_the_tab_names_what_is_not_compared(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _job_panel(DiffJob())
    panel._diff_dialog = None  # pyright: ignore[reportPrivateUsage]
    dimmed: list[str] = []
    monkeypatch.setattr(tools.imgui, "text_disabled", dimmed.append)
    for result, times in (
        (None, 1),
        # Again beside "No differences".
        (DiffResult(devices=[], group_addresses=[]), 2),
    ):
        dimmed.clear()
        panel._diff_result = result  # pyright: ignore[reportPrivateUsage]
        imgui.new_frame()
        imgui.begin("Tools")
        panel._render_diff_tab()  # pyright: ignore[reportPrivateUsage]
        imgui.end()
        imgui.end_frame()
        assert "".join(dimmed).count(S.TOOLS_DIFF_NOT_COMPARED) == times
