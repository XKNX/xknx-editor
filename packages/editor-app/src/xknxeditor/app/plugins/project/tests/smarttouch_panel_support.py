from __future__ import annotations

from typing import Any


class FileDialog:
    """A file dialog answered at once with ``result``; records how it was opened."""

    def __init__(self, result: Any, opened: list[tuple[Any, ...]]) -> None:
        self._result = result
        self._opened = opened

    def __call__(self, title: str, **kwargs: Any) -> FileDialog:
        self._opened.append((title, kwargs.get("default_path"), kwargs.get("filters")))
        return self

    def ready(self, timeout: int = 0) -> bool:
        return True

    def kill(self) -> bool:
        return True

    def result(self) -> Any:
        return self._result
