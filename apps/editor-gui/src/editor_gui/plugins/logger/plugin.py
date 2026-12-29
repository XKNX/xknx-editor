from editor_gui.plugins.logger.messages import S
from editor_gui.plugins.logger.ui import LogPanel
from xknxeditor.app.plugins.base import PanelDefinition
from xknxeditor.app.plugins.logger.service import LogRecord, LogService


class LoggerPlugin:
    name = "logger"

    def __init__(self, service: LogService) -> None:
        self._service = service
        self._panel = LogPanel(
            get_records=service.get_records,
            get_records_version=service.records_version,
            on_clear=service.clear,
        )
        self._focus = False
        self._panels = [
            PanelDefinition(
                name="logger",
                label=S.PANEL_LOGGER,
                dock="BottomSpace",
                render=self._panel.render,
            )
        ]

    @property
    def panels(self) -> list[PanelDefinition]:
        return self._panels

    def show_record(self, record: LogRecord) -> None:
        """Bring the panel to the front, at ``record``."""
        self._panel.show(record)
        self._focus = True

    def take_focus_request(self) -> bool:
        """Whether the panel was asked to the front since the last call."""
        asked, self._focus = self._focus, False
        return asked

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        pass
