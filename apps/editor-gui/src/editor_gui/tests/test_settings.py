"""Tests for the JSON settings store (used by recent files, connection, MCP)."""

from __future__ import annotations

import errno
import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from editor_mcp.settings import McpSettings

from editor_gui.app.lifecycle import LifecycleMixin
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S, in_locale
from xknxeditor.app import memory_cap_cache, settings, trace_key
from xknxeditor.app.plugins.backups import settings as backup_settings
from xknxeditor.app.plugins.catalog.filters import OnlineFilters
from xknxeditor.app.plugins.monitor.persistence import ProjectLog
from xknxeditor.app.settings import SettingsProblem

from .app_patch import patch_app_global


@pytest.fixture(autouse=True)
def _tmp_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(settings, "_problems", [])


def test_round_trip() -> None:
    settings.save_settings("app", {"recent_files": ["/a.xknx", "/b.xknx"]})
    assert settings.load_settings("app")["recent_files"] == ["/a.xknx", "/b.xknx"]


def test_missing_returns_empty() -> None:
    assert settings.load_settings("does-not-exist") == {}


def test_corrupt_file_returns_empty(tmp_path: Path) -> None:
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    assert settings.load_settings("broken") == {}


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_written_owner_only(tmp_path: Path) -> None:
    """mcp.json holds the MCP bearer token; the default umask would leave it world-readable."""
    settings.save_settings("mcp", {"token": "s3cret"})
    assert (tmp_path / "mcp.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_tightens_a_previously_world_readable_file(tmp_path: Path) -> None:
    """Upgrades must not leave an existing token readable by other local users."""
    stale = tmp_path / "mcp.json"
    stale.write_text("{}", encoding="utf-8")
    stale.chmod(0o644)
    settings.save_settings("mcp", {"token": "s3cret"})
    assert stale.stat().st_mode & 0o777 == 0o600
    assert settings.load_settings("mcp")["token"] == "s3cret"


def test_non_dict_json_returns_empty(tmp_path: Path) -> None:
    (tmp_path / "list.json").write_text("[1, 2, 3]", encoding="utf-8")
    assert settings.load_settings("list") == {}


@pytest.mark.parametrize(
    ("stored", "schema"),
    [(None, "23"), ("23", "23"), ("20", "20"), ("21", "23"), (20, "20")],
)
def test_export_schema(stored: object, schema: str) -> None:
    """The export format falls back to project/23 unless project/20 was chosen."""
    if stored is not None:
        settings.save_settings("app", {"export_schema": stored})
    assert settings.export_schema() == schema


_CUT_OFF = b'{"locale": "de", "recent_'


def _elsewhere(tmp_path: Path, name: str, **changes: Any) -> None:
    """Another editor changes settings."""
    path = tmp_path / f"{name}.json"
    data = json.loads(path.read_bytes()) if path.exists() else {}
    path.write_text(json.dumps({**data, **changes}), encoding="utf-8")


def _stored(tmp_path: Path, name: str) -> dict[str, Any]:
    return json.loads((tmp_path / f"{name}.json").read_bytes())


def test_a_damaged_file_is_kept_and_told_once(tmp_path: Path) -> None:
    path, kept = tmp_path / "app.json", tmp_path / "app.json.damaged"
    path.write_bytes(_CUT_OFF)
    for _ in range(3):
        assert settings.load_settings("app") == {}
        assert settings.settings_lost("app")
    assert settings.take_problems() == [SettingsProblem("damaged", path, kept)]
    assert settings.take_problems() == []
    settings.save_settings("app", {"locale": "fr"})
    assert not settings.settings_lost("app")
    assert settings.load_settings("app") == {"locale": "fr"}
    assert kept.read_bytes() == _CUT_OFF
    # The next damaged one does not replace it.
    path.write_bytes(b"[]")
    assert settings.load_settings("app") == {}
    assert kept.read_bytes() == _CUT_OFF
    assert (tmp_path / "app.json.damaged-2").read_bytes() == b"[]"
    assert [p.kind for p in settings.take_problems()] == ["damaged"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_a_kept_file_is_only_the_users(tmp_path: Path) -> None:
    (tmp_path / "mcp.json").write_bytes(b'{"token": "s3cret"')
    settings.load_settings("mcp")
    kept = tmp_path / "mcp.json.damaged"
    assert kept.stat().st_mode & 0o777 == 0o600


def test_a_damaged_file_that_cannot_be_kept_is_not_written_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "app.json"
    path.write_bytes(_CUT_OFF)
    monkeypatch.setattr(settings, "_keep_damaged", lambda *_: None)
    settings.load_settings("app")
    settings.save_settings("app", {"locale": "fr"})
    assert path.read_bytes() == _CUT_OFF
    assert [p.kind for p in settings.take_problems()] == ["damaged", "not_saved"]


def test_an_unreadable_file_is_not_written_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "app.json"
    path.write_text('{"locale": "de"}', encoding="utf-8")

    def refused(*_: Any, **__: Any) -> bytes:
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(settings, "_read", refused)
        assert settings.load_settings("app") == {}
        settings.save_settings("app", {"font_scale": 2.0})
    assert [p.kind for p in settings.take_problems()] == ["unreadable", "not_saved"]
    assert _stored(tmp_path, "app") == {"locale": "de"}
    # Readable again by the next change: that one is added to what the file holds.
    settings.save_settings("app", {"font_scale": 2.0})
    assert _stored(tmp_path, "app") == {"locale": "de", "font_scale": 2.0}


class _FullDisk:
    def __init__(self, fd: int, *_: Any, **__: Any) -> None:
        self._fd = fd

    def __enter__(self) -> _FullDisk:
        return self

    def __exit__(self, *_: object) -> None:
        os.close(self._fd)

    def write(self, content: bytes) -> int:
        os.write(self._fd, content[:3])
        raise OSError(errno.ENOSPC, "full")


def test_a_full_disk_keeps_the_settings_and_is_told_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.save_settings("app", {"locale": "de"})
    settings.save_settings("health", {"hidden_checks": {}})
    real = os.fdopen
    monkeypatch.setattr(settings.os, "fdopen", _FullDisk)
    for name in ("app", "health", "app"):
        settings.save_settings(name, {"locale": "fr"})
    monkeypatch.setattr(settings.os, "fdopen", real)
    assert [p.kind for p in settings.take_problems()] == ["not_saved"]
    assert _stored(tmp_path, "app") == {"locale": "de"}
    # Nothing half written is left behind.
    assert sorted(p.name for p in tmp_path.iterdir()) == ["app.json", "health.json"]


def _no_new_files(*_: Any, **__: Any) -> tuple[int, str]:
    raise PermissionError(errno.EACCES, "refused")


def test_a_folder_that_takes_no_files_is_told_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.tempfile, "mkstemp", _no_new_files)
    settings.save_settings("app", {"locale": "de"})
    settings.save_settings("health", {})
    problems = settings.take_problems()
    assert [(p.kind, p.path.parent) for p in problems] == [("not_saved", tmp_path)]
    assert list(tmp_path.iterdir()) == []


def test_a_file_in_such_a_folder_is_still_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.save_settings("app", {"locale": "de"})
    (tmp_path / "app.json").chmod(0o644)
    monkeypatch.setattr(settings.tempfile, "mkstemp", _no_new_files)
    settings.save_settings("app", {"locale": "fr"})
    assert _stored(tmp_path, "app") == {"locale": "fr"}
    assert settings.take_problems() == []
    if os.name != "nt":
        assert (tmp_path / "app.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="files mounted into a container")
def test_a_file_that_cannot_be_replaced_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.save_settings("app", {"locale": "de"})

    def busy(*_: Any) -> None:
        raise OSError(errno.EBUSY, "busy")

    monkeypatch.setattr(settings.os, "replace", busy)
    settings.save_settings("app", {"locale": "fr"})
    assert _stored(tmp_path, "app") == {"locale": "fr"}
    assert [p.name for p in tmp_path.iterdir()] == ["app.json"]


def test_a_write_protected_file_stays(tmp_path: Path) -> None:
    settings.save_settings("app", {"locale": "de"})
    path = tmp_path / "app.json"
    path.chmod(0o400)
    if os.access(path, os.W_OK):
        pytest.skip("permissions do not stop this user from writing")
    try:
        settings.save_settings("app", {"locale": "fr"})
    finally:
        path.chmod(0o600)
    assert _stored(tmp_path, "app") == {"locale": "de"}
    assert [p.kind for p in settings.take_problems()] == ["not_saved"]


@pytest.mark.skipif(os.name == "nt", reason="links need special rights on Windows")
def test_a_linked_file_stays_a_link(tmp_path: Path) -> None:
    real = tmp_path / "elsewhere" / "app.json"
    real.parent.mkdir()
    real.write_text("{}", encoding="utf-8")
    (tmp_path / "app.json").symlink_to(real)
    settings.save_settings("app", {"locale": "de"})
    assert (tmp_path / "app.json").is_symlink()
    assert json.loads(real.read_bytes()) == {"locale": "de"}


def test_another_editor_never_reads_half_a_file(tmp_path: Path) -> None:
    settings.save_settings("app", {"recent_files": []})
    ended = threading.Event()

    def save() -> None:
        for count in range(150):
            settings.save_settings("app", {"recent_files": ["x" * 2000] * count})
        ended.set()

    writer = threading.Thread(target=save)
    writer.start()
    # Without a pause Windows would hardly ever let the writer replace the file.
    while not ended.wait(0.001):
        raw = settings._read(tmp_path / "app.json")  # pyright: ignore[reportPrivateUsage]
        assert raw is not None and "recent_files" in json.loads(raw)
    writer.join()
    assert settings.take_problems() == []


def test_a_change_leaves_the_other_settings(tmp_path: Path) -> None:
    assert settings.change_settings("app", locale="de", font_scale=2.0)
    _elsewhere(tmp_path, "app", from_later=[1])
    # Any key can be set, and None is stored as well.
    assert settings.change_settings("app", name="x", locale=None)
    assert _stored(tmp_path, "app") == {
        "locale": None,
        "font_scale": 2.0,
        "from_later": [1],
        "name": "x",
    }


def test_a_change_that_cannot_be_saved_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.change_settings("app", locale="de")
    with monkeypatch.context() as patch:
        patch.setattr(settings.os, "fdopen", _FullDisk)
        assert not settings.change_settings("app", locale="fr")
    assert [p.kind for p in settings.take_problems()] == ["not_saved"]
    assert _stored(tmp_path, "app") == {"locale": "de"}


def test_two_threads_change_different_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second change waits until the first one is saved: with the file read before, it would
    take the first one back."""
    first_has_read, go_on = threading.Event(), threading.Event()
    real = settings.load_settings

    def load(name: str) -> dict[str, Any]:
        data = real(name)
        if threading.current_thread() is first:
            first_has_read.set()
            go_on.wait(10)
        return data

    first = threading.Thread(
        target=settings.change_settings, args=("app",), kwargs={"locale": "fr"}
    )
    second = threading.Thread(
        target=settings.change_settings, args=("app",), kwargs={"font_scale": 2.0}
    )
    monkeypatch.setattr(settings, "load_settings", load)
    first.start()
    assert first_has_read.wait(10)
    second.start()
    # Without one lock for the whole change, the second one would be through by now.
    second.join(0.2)
    assert second.is_alive()
    go_on.set()
    first.join(10)
    second.join(10)
    assert _stored(tmp_path, "app") == {"locale": "fr", "font_scale": 2.0}


def test_two_editors_change_different_settings(tmp_path: Path) -> None:
    backup_settings.save(backup_settings.BackupSettings())
    mine = backup_settings.load()
    _elsewhere(tmp_path, "backups", on_close=True, from_later=[1])
    backup_settings.save(backup_settings.replace(mine, expire_days=7))
    stored = _stored(tmp_path, "backups")
    assert (stored["on_close"], stored["expire_days"]) == (True, 7)
    # What a newer version stored stays too.
    assert stored["from_later"] == [1]
    # Of the same setting, the last change counts.
    _elsewhere(tmp_path, "backups", expire_days=20)
    backup_settings.save(backup_settings.replace(mine, expire_days=8))
    stored = _stored(tmp_path, "backups")
    # The other editor's earlier change stays at every later save as well.
    assert (stored["on_close"], stored["expire_days"]) == (True, 8)


def test_two_editors_without_settings_change_different_ones(tmp_path: Path) -> None:
    mine = backup_settings.load()
    mcp = McpSettings()
    _elsewhere(tmp_path, "backups", on_close=True)
    _elsewhere(tmp_path, "mcp", token="s3cret")
    backup_settings.save(backup_settings.replace(mine, expire_days=7))
    mcp.set_port("9000")
    stored = _stored(tmp_path, "backups")
    assert (stored["on_close"], stored["expire_days"]) == (True, 7)
    stored = _stored(tmp_path, "mcp")
    assert (stored["token"], stored["port"]) == ("s3cret", "9000")


def test_two_editors_change_the_monitor_and_the_catalog_filters(
    tmp_path: Path,
) -> None:
    filters = OnlineFilters(cast(Any, SimpleNamespace()))
    _elsewhere(tmp_path, "catalog", market="DE", vd_passwords=["pw"])
    filters.set_only_product_language(True)
    assert _stored(tmp_path, "catalog") == {
        "market": "DE",
        "vd_passwords": ["pw"],
        "only_product_language": True,
    }
    filters.set_market("FR")
    assert _stored(tmp_path, "catalog")["market"] == "FR"

    monitor = SimpleNamespace(_max_file_mb=10)
    _elsewhere(tmp_path, "monitor", persist=True)
    ProjectLog.set_max_file_mb(cast(Any, monitor), 5)
    assert _stored(tmp_path, "monitor") == {"persist": True, "max_file_mb": 5}


def test_two_editors_change_the_mcp_server(tmp_path: Path) -> None:
    # The server did not start here: the other editor's has the port.
    stored = {"host": "127.0.0.1", "port": "8765", "token": "", "running": True}
    settings.save_settings("mcp", stored)
    mcp = McpSettings()
    _elsewhere(tmp_path, "mcp", token="s3cret")
    with pytest.raises(ValueError, match="not a port: '65536'"):
        mcp.set_port("65536")
    assert mcp.port == "8765"
    mcp.set_port(" 9000 ")
    # The server of the other editor starts again at its next start, and asks for its token.
    assert _stored(tmp_path, "mcp") == {
        "host": "127.0.0.1",
        "port": "9000",
        "token": "s3cret",
        "running": True,
    }


@pytest.mark.parametrize(
    ("stored", "started", "warned"),
    [
        ({"running": True, "token": "s3cret"}, True, False),
        ({"running": True}, True, False),
        ({"running": True, "token": None}, False, True),
        ({"running": True, "token": ["s3cret"]}, False, True),
        ({"running": "x"}, False, False),
    ],
)
def test_the_mcp_server_does_not_start_without_its_token(
    monkeypatch: pytest.MonkeyPatch,
    stored: dict[str, Any],
    started: bool,
    warned: bool,
) -> None:
    patch_app_global(monkeypatch, "load_settings", lambda _name: stored)
    starts: list[bool] = []
    warnings: list[str] = []
    app = SimpleNamespace(
        no_connect=True,
        startup_file=None,
        _last_project_to_reopen=lambda: None,
        _connection_session=SimpleNamespace(autostart=lambda: None),
        _start_mcp=lambda save: starts.append(save),
        _log=SimpleNamespace(warning=warnings.append),
    )
    LifecycleMixin._start_session(cast(Any, app))  # pyright: ignore[reportPrivateUsage]
    assert (bool(starts), bool(warnings)) == (started, warned)


def test_the_user_reads_what_happened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[tuple[str, str]] = []
    logged: list[dict[str, Any]] = []
    app = SimpleNamespace(
        _mirror_notice=None,
        _read_only_notice=None,
        _catalog_service=SimpleNamespace(take_filled=lambda: None, filling=False),
        _project_service=SimpleNamespace(take_notices=list),
        _log_service=SimpleNamespace(take_new=list),
        _log=SimpleNamespace(warning=lambda _event, **data: logged.append(data)),
        _toasts=SimpleNamespace(
            add_records=lambda _records: None,
            add=lambda text, level, _seconds: shown.append((text, level)),
            render=lambda: None,
        ),
    )
    path = tmp_path / "connection.json"
    path.write_bytes(_CUT_OFF)
    settings.load_settings("connection")
    for kind in ("unreadable", "not_saved", "protection"):
        settings.report_problem(SettingsProblem(kind, path))
    for _ in range(2):
        KnxGuiApp._render_toasts(cast(Any, app))  # pyright: ignore[reportPrivateUsage]
    file = "connection.json"
    texts = [
        S.SETTINGS_PROTECTION_LOST,
        f"{S.SETTINGS_FILE_DAMAGED.format(file=file)} "
        f"{S.SETTINGS_FILE_KEPT.format(file=f'{file}.damaged')}",
        S.SETTINGS_FILE_UNREADABLE.format(file=file),
        S.SETTINGS_NOT_SAVED.format(folder=tmp_path),
    ]
    assert shown == [(text, "warning") for text in texts]
    # In the log as well, without a second toast.
    assert [entry["path"] for entry in logged] == [str(path)] * 4
    assert [entry["told"] for entry in logged] == texts


@pytest.mark.parametrize("value", [None, "x", True, 0, -5, [], 1.5])
def test_a_broken_memory_cap_is_no_cap(value: object) -> None:
    now = int(time.time())
    for stored in (
        value,
        {"path": value},
        {"path": {"cap": value, "since": now}},
        {"path": {"cap": 15, "since": value}},
        # An earlier version kept one cap for every path.
        15,
    ):
        settings.save_settings("memory_caps", {"app": stored})
        assert memory_cap_cache.learned_memory_cap("app", "path") is None


@pytest.mark.parametrize(
    "stored",
    [
        {"key": "00", "iv": "00", "marker": "x"},
        {"key": "00" * 32, "iv": "00" * 16, "marker": 5},
        {"key": 5, "iv": "00" * 16, "marker": "x"},
    ],
)
def test_a_broken_trace_key_is_not_applied(stored: dict[str, Any]) -> None:
    settings.save_settings("trace_key", stored)
    assert trace_key.apply_cached_key() is False


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (5, 5.0),
        (0.5, 1.0),
        (10**400, 60.0),
        (float("inf"), 60.0),
        (float("nan"), None),
        (True, None),
        ("5", None),
        (None, None),
    ],
)
def test_a_stored_number_is_kept_within_its_limits(
    value: object, expected: float | None
) -> None:
    assert settings.number(value, 1, 60) == expected


@pytest.mark.skipif(
    os.name != "nt", reason="only Windows refuses to replace an open file"
)
def test_a_file_another_program_holds_for_a_moment_is_saved(tmp_path: Path) -> None:
    settings.save_settings("app", {"recent_files": []})
    held = (tmp_path / "app.json").open("rb")
    release = threading.Timer(0.2, held.close)
    release.start()
    settings.save_settings("app", {"recent_files": ["x"]})
    release.join()
    assert _stored(tmp_path, "app") == {"recent_files": ["x"]}
    assert settings.take_problems() == []


def test_mcp_host_field_trims_pasted_whitespace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from editor_gui.app import settings_pages

    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(settings_pages, "begin_combo", lambda *_: False)
    monkeypatch.setattr(settings_pages.imgui, "set_next_item_width", lambda _: None)
    monkeypatch.setattr(
        settings_pages.imgui, "input_text", lambda *_: (True, " 192.0.2.1 ")
    )
    app: Any = settings_pages.SettingsPagesMixin()
    app._mcp_config = McpSettings()
    app._render_mcp_host_setting()
    assert app._mcp_config.host == "192.0.2.1"
    assert settings.load_settings("mcp")["host"] == "192.0.2.1"


def test_texts_name_a_page_of_the_settings_as_it_is_shown() -> None:
    """In every language. The page of the monitor is named as its panel."""
    from editor_gui.app import settings_pages
    from editor_gui.plugins.monitor.strings import S as monitor_strings
    from xknxeditor.app.languages import LANGUAGES
    from xknxeditor.app.plugins.recover.messages import S as recover_messages

    app: Any = settings_pages.SettingsPagesMixin()
    app._settings_page_list = None
    app._integrations = ()
    for name in ("connection", "backups", "catalog", "monitor"):
        setattr(app, f"_{name}_plugin", MagicMock())
    for name in ("general", "mcp", "folder"):
        setattr(app, f"_{name}_settings", list)
    pages = {page.key: page for page in app._settings_pages()}
    names: set[str] = set()
    for language in LANGUAGES:
        with in_locale(language.code):
            catalog = f"{S.SETTINGS_TITLE} > {pages['catalog'].title()}"
            assert catalog in recover_messages.CATALOG_LOGIN_REQUIRED
            title = pages["monitor"].title()
            assert title == monitor_strings.PANEL_MONITOR
            place = f"{S.SETTINGS_TITLE} > {title}"
            for count in (1, 2, 5):
                assert place in monitor_strings.IMPORT_LEFT_OUT(count)
                assert place in monitor_strings.ENTRIES_MISSING(count)
            names.add(title)
    assert {"Monitor", "Moniteur", "Overvågning"} <= names
