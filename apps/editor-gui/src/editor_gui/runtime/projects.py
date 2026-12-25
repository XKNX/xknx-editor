"""Project files shared by the editor and MCP."""

from typing import cast

from editor_gui.settings import load_settings, save_settings


def recent_files(raw: object) -> list[str]:
    return (
        [p for p in cast(list[object], raw) if isinstance(p, str)]
        if isinstance(raw, list)
        else []
    )


def add_recent(path: str) -> None:
    data = load_settings("app")
    recent = [p for p in recent_files(data.get("recent_files")) if p != path]
    data["recent_files"] = [path, *recent[:9]]
    save_settings("app", data)
