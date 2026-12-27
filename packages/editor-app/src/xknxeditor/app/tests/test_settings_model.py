"""Settings lookup without a window or ImGui context."""

from xknxeditor.app.settings_model import Setting, SettingsModel, SettingsPage


def test_search_tracks_visibility_between_queries() -> None:
    visible = True
    folder = Setting("folder", lambda: "Log Folder", "text", shown=lambda: visible)
    level = Setting("level", lambda: "Level", "choice")
    page = SettingsPage("logging", lambda: "Logging", [folder, level])
    model = SettingsModel(lambda: [page])

    assert model.search("") == [(page, [folder, level])]
    assert model.search("LOG fold") == [(page, [folder])]
    assert not model.search("unknown")
    visible = False
    assert not model.search("fold")
    assert model.setting("folder") is None
