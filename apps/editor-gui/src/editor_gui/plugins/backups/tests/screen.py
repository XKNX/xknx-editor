"""A user at the Backups window, headless (see :mod:`editor_gui.widgets.tests.screen`)."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from editor_gui.plugins.backups import plugin as plugin_mod
from editor_gui.plugins.backups.plugin import BackupsPlugin, when
from editor_gui.widgets.tests import screen
from xknxeditor.app.plugins.backups.store import Backup


class Screen(screen.Screen):
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        render: Callable[[], None],
        plugin: BackupsPlugin,
    ) -> None:
        super().__init__(monkeypatch, render)
        self._plugin = plugin
        self.record_item(monkeypatch, plugin_mod, "row_selectable")

    @staticmethod
    def row(backup: Backup) -> str:
        """The label of the row of ``backup`` in the list."""
        return f"{when(backup.info.created)}##{backup.path.name}"

    def open_list(self) -> None:
        self._plugin.show_window()
        self.frames(2)
        # The list is read in the background.
        assert self._plugin.service.wait_idle(30)
        self.frames(4)

    def choose(self, backup: Backup) -> None:
        """Click the row of ``backup`` in the list, opened if need be."""
        self.open_list()
        self.click(self.row(backup))
