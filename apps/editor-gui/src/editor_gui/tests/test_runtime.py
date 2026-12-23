"""Work that must finish even when the corresponding dock tab isn't drawn."""

from concurrent.futures import Future
from unittest.mock import MagicMock

import pytest

from editor_gui.main import KnxGuiApp
from editor_gui.plugins.recover.service import RecoverService
from editor_gui.tests.app_patch import patch_app_global


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    for name in ("hello_imgui", "imgui", "render_section_menus", "set_window_title"):
        patch_app_global(monkeypatch, name, MagicMock())
    app = MagicMock()
    app._gl_logged = True
    app._tick_runtime = lambda: KnxGuiApp._tick_runtime(app)
    return app


def test_search_again_finishes_with_recover_hidden(app: MagicMock) -> None:
    service = RecoverService(MagicMock())
    app._recover_plugin.service = service
    service.phase = "searching"
    service._search = Future()
    service._search.set_result([])

    KnxGuiApp.render_overlays(app)

    assert service.phase == "recovered"


@pytest.mark.parametrize("pending", [True, False])
def test_every_frame_tells_whether_the_mac_stays_awake(
    app: MagicMock, pending: bool
) -> None:
    app._operations_pending.return_value = pending
    KnxGuiApp.render_overlays(app)
    app._keep_awake.hold.assert_called_once_with(pending)
    # Before it looks: a recovery that ended while its panel was hidden, and the queue.
    order = [call[0] for call in app.mock_calls]
    awake = order.index("_keep_awake.hold")
    assert order.index("_recover_plugin.service.poll") < awake
    assert order.index("_operations.tick") < awake
