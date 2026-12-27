from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


class Panel(Protocol):
    def render(self) -> None: ...


class Service(Protocol):
    def refresh(self) -> None: ...


@dataclass
class PanelDefinition:
    name: str
    label: str
    dock: str
    render: Callable[[], None]


class Plugin(Protocol):
    name: str

    @property
    def panels(self) -> list[PanelDefinition]: ...
    def on_load(self) -> None: ...
    def on_unload(self) -> None: ...
