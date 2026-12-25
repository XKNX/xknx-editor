"""Work that must finish even when the corresponding dock tab isn't drawn."""

from concurrent.futures import Future
from dataclasses import fields
from unittest.mock import MagicMock

import pytest

from editor_gui.main import KnxGuiApp
from editor_gui.plugins.recover.service import RecoverService
from editor_gui.runtime import Runtime
from editor_gui.tests.app_patch import patch_app_global


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    for name in ("hello_imgui", "imgui", "render_section_menus", "set_window_title"):
        patch_app_global(monkeypatch, name, MagicMock())
    app = MagicMock()
    app._gl_logged = True

    # Use the real runtime with services that record their calls alongside the app's.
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
        "_home_assistant_plugin.poll",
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
        "_connection_plugin.tick",
        "_project_plugin.render_overlays",
        "services.monitor.project_log.autosave_tick",
        "services.backups.tick",
        "_backups_plugin.render_window",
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
    app.services.api.catalog.stop_filling.assert_called_once_with()
    app.services.monitor.project_log.close.assert_called_once_with()
    app.services.project.close.assert_called_once_with()
