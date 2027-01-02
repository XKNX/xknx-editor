"""Work that must finish even when the corresponding dock tab isn't drawn."""

from concurrent.futures import Future
from dataclasses import fields
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from editor_gui.classic import KnxGuiApp
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app import settings
from xknxeditor.app.integrations import Integration, find_integration
from xknxeditor.app.integrations.discovery import installed
from xknxeditor.app.plugins.recover.service import RecoverService
from xknxeditor.app.runtime import Runtime, RuntimeHooks, RuntimeOptions, build_runtime
from xknxeditor.app.runtime.projects import ProjectFiles
from xknxeditor.home_assistant.service import HomeAssistantService
from xknxeditor.home_assistant.wiring import HomeAssistantHost, build_home_assistant
from xknxeditor.prod import MasterData
from xknxeditor.proj.core.addressing import GroupAddressStyle


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    for name in ("hello_imgui", "imgui", "render_section_menus", "set_window_title"):
        patch_app_global(monkeypatch, name, MagicMock())
    app = MagicMock()
    app._gl_logged = True

    # Use the real runtime with services that record their calls alongside the app's.
    app.services.integrations = (app.services.home_assistant,)
    app._runtime = Runtime(
        **{f.name: getattr(app.services, f.name) for f in fields(Runtime)}
    )
    app._frame_work = app._runtime.frame_work()
    app._poll_background.side_effect = lambda: KnxGuiApp._poll_background(app)
    app._short_tasks = []
    return app


def _frame(app: MagicMock) -> None:
    KnxGuiApp.begin_frame(app)
    KnxGuiApp.gui_menu(app)
    KnxGuiApp.render_overlays(app)


def test_one_tick_per_frame_in_service_order(app: MagicMock) -> None:
    order = [
        "services.project.release_unused_dynamic_ui",
        "_render_menus",
        "services.executor.drain",
        "services.master_loader.poll",
        "services.home_assistant.poll",
        "_poll_dialogs",
        "_count_idle_frames",
        "_catalog_plugin.poll",
        "_handle_shortcuts",
        "_handle_editor_requests",
        "_drop_unchanged_untitled",
        "services.project.take_rechecked_devices",
        "services.project.take_calculated_values",
        "services.project.take_product_data",
        "services.project.load_applications_ahead",
        "_keep_selected_tab",
        "services.connection_session.tick",
        "_render_status_bar",
        "_project_plugin.render_overlays",
        "services.monitor.refresh_group_keys",
        "services.monitor_log.autosave_tick",
        "services.backups.tick",
        "_backups_plugin.render_window",
        "services.recover.match_changed_catalog",
        "services.recover.poll",
        "services.operations.tick",
        "services.api.catalog.tend",
        "_keep_awake.hold",
    ]
    for _ in range(2):
        _frame(app)
    assert [call[0] for call in app.mock_calls if call[0] in order] == order * 2

    app.reset_mock()
    app._runtime.tick()
    assert [call[0] for call in app.mock_calls] == [
        name for name in order if name.startswith("services.")
    ]


def test_search_again_finishes_with_recover_hidden(app: MagicMock) -> None:
    service = RecoverService(MagicMock())
    app._runtime.recover = service
    service.phase = "searching"
    service._search = Future()
    service._search.set_result([])

    _frame(app)

    assert service.phase == "recovered"


@pytest.mark.parametrize("pending", [True, False])
def test_every_frame_tells_whether_the_mac_stays_awake(
    app: MagicMock, pending: bool
) -> None:
    app._operations_pending.return_value = pending
    _frame(app)
    app._keep_awake.hold.assert_called_once_with(pending)
    # Before it looks: a recovery that ended while its panel was hidden, and the queue.
    order = [call[0] for call in app.mock_calls]
    awake = order.index("_keep_awake.hold")
    assert order.index("services.recover.poll") < awake
    assert order.index("services.operations.tick") < awake


def test_closing_the_runtime_stops_filling_the_catalog(app: MagicMock) -> None:
    app._runtime.close()
    order = [call[0] for call in app.services.mock_calls]
    assert (
        order.index("stop_clients")
        < order.index("connection_session.shutdown")
        < order.index("project.close")
    )
    app.services.connection_session.shutdown.assert_called_once_with()
    app.services.api.catalog.stop_filling.assert_called_once_with()
    app.services.monitor_log.close.assert_called_once_with()
    app.services.project.close.assert_called_once_with()


@pytest.mark.parametrize(
    "options",
    [
        RuntimeOptions(connect_unasked=True),
        RuntimeOptions(integrations=(build_home_assistant,)),
    ],
)
def test_startup_connection_is_independent_of_home_assistant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, options: RuntimeOptions
) -> None:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    rt = build_runtime(
        tmp_path / "c.xknxcatalog",
        RuntimeHooks(),
        options=options,
        master=MasterData(None),
    )
    try:
        session = rt.connection_session
        session.load_settings()
        with (
            patch.object(session, "scan") as scan,
            patch.object(HomeAssistantService, "poll") as poll,
        ):
            session.autostart()
            rt.tick()
        if options.connect_unasked:
            assert not session.startup_question_open
            scan.assert_called_once_with(auto_connect=True)
            poll.assert_not_called()
        else:
            assert session.startup_question_open
            scan.assert_not_called()
            poll.assert_called_once_with()
    finally:
        rt.close()


@pytest.mark.parametrize("enabled", [False, True])
def test_home_assistant_without_panels(tmp_path: Path, enabled: bool) -> None:
    link = MagicMock()
    link.generation = 1
    link.connected = True
    telegram = {
        "source": "1.1.1",
        "destination": "1/2/3",
        "timestamp": "2025-01-01T10:00:00",
        "telegramtype": "GroupValueWrite",
        "payload": 1,
    }
    link.receive.return_value = [
        {"type": "knx", "loaded": True, "project": None},
        {"type": "usage", "group_addresses": {"2563": {"users": [], "sends": True}}},
        {"type": "telegram", "telegram": telegram},
    ]
    current = None
    host = HomeAssistantHost(lambda: current) if enabled else None
    chosen = tuple(i for i in installed(host) if i.name == "home_assistant")
    rt = build_runtime(
        tmp_path / "c.xknxcatalog",
        RuntimeHooks(),
        options=RuntimeOptions(integrations=chosen),
        master=MasterData(None),
    )
    rt.tick()
    current = link
    rt.tick()
    if not enabled:
        assert rt.integrations == rt.project.integrations == ()
        link.receive.assert_not_called()
        assert not rt.monitor.can_send()
        return
    link.receive.assert_called_once_with(1)
    service = find_integration(rt.integrations, HomeAssistantService)
    assert service is not None
    assert rt.project.integrations == (service,)
    assert service.uses() == rt.health.external_senders() == {2563}
    assert rt.monitor.latest("1/2/3") is not None
    assert rt.monitor.can_send()
    rt.monitor.send_read("1/2/3")
    link.send.assert_called_with(
        {"type": "group_send", "address": "1/2/3", "read": True}
    )

    assert service.request_history()
    request = link.send.call_args.args[0]
    link.receive.return_value = [
        {
            "type": "result",
            "id": request["id"],
            "telegrams": [dict(telegram, source="1.1.2")],
        }
    ]
    rt.tick()
    assert rt.health.bus_writers()[1] == {2563: {0x1102}}


def test_runtime_polls_integrations_and_joins_uses_and_senders(tmp_path: Path) -> None:
    polled: list[str] = []

    class Timer(Integration):
        name = "timer"
        label = "Timer"

        def poll(self) -> None:
            polled.append(self.name)

        def uses(self) -> frozenset[int]:
            return frozenset({2})

        def senders(self) -> frozenset[int]:
            return frozenset({1, 2})

    class Clock(Timer):
        name = "clock"
        label = "Clock"

        def senders(self) -> frozenset[int]:
            return frozenset({2, 3})

    rt = build_runtime(
        tmp_path / "c.xknxcatalog",
        RuntimeHooks(),
        options=RuntimeOptions(integrations=(lambda *_: Timer(), lambda *_: Clock())),
        master=MasterData(None),
    )
    try:
        ProjectFiles(rt.project).new(
            tmp_path / "home.xknx", GroupAddressStyle.THREE_LEVEL
        )
        ga = rt.project.create_group_address("0/0/2", "Light")
        assert ga is not None
        rt.tick()
        assert polled == ["timer", "clock"]
        assert [use.kind for use in rt.project.group_address_uses()[ga]] == [
            "timer",
            "clock",
        ]
        assert rt.health.external_senders() == {1, 2, 3}
    finally:
        rt.close()
