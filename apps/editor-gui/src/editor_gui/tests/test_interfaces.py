"""Starting an installed interface needs no window."""

import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from editor_gui import classic, host, main
from xknxeditor.app import interfaces, settings
from xknxeditor.app.interfaces import Interface, Start


def test_installed_interfaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "example_ui.py").write_text(
        "from xknxeditor.app.interfaces import Interface\n"
        "UI = Interface('example', lambda: 'Example', print)\n"
        "OTHER = Interface('example', lambda: 'Other', print)\n"
    )
    metadata = tmp_path / "example_ui-1.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: example-ui\nVersion: 1\n")
    (metadata / "entry_points.txt").write_text(
        "[xknx_editor.interfaces]\n"
        "broken = example_ui:missing\n"
        "wrong = example_ui:Interface\n"
        "classic = example_ui:UI\n"
        "example = example_ui:UI\n"
        "example = example_ui:OTHER\n"
    )
    interfaces.installed.cache_clear()
    try:
        assert interfaces.choices()[-1] == ("example", "Example")
        assert list(interfaces.installed()) == ["example"]
        for name in ("broken", "wrong", "classic", "example"):
            assert f"Ignoring interface {name}" in caplog.text
    finally:
        interfaces.installed.cache_clear()
        sys.modules.pop("example_ui", None)


@pytest.fixture
def launcher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(main, "_detect_locale", lambda: "en")
    monkeypatch.setattr(main, "set_locale", Mock())
    monkeypatch.setattr(main, "set_product_language", Mock())
    monkeypatch.setattr(host, "set_current", Mock())


@pytest.mark.parametrize(
    ("saved", "option", "expected"),
    [
        ("classic", [], "classic"),
        ("example", [], "example"),
        ("example", ["--interface=classic"], "classic"),
        ("classic", ["--interface=example"], "example"),
        ("missing", [], "fallback"),
        ("example", ["--interface=missing"], "fallback"),
    ],
)
def test_start(
    launcher: None,
    monkeypatch: pytest.MonkeyPatch,
    saved: str,
    option: list[str],
    expected: str,
) -> None:
    settings.save_settings("app", {"interface": saved})
    other = Mock()
    window = Mock()
    monkeypatch.setattr(
        interfaces,
        "installed",
        lambda: {"example": Interface("example", lambda: "Example", other)},
    )
    monkeypatch.setattr(classic, "start", window)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "editor",
            *option,
            "--no-conect",
            "--no-bus-write",
            "ignored",
            "--unknown=secret",
        ],
    )
    main.main()
    chosen, unused = (other, window) if expected == "example" else (window, other)
    unused.assert_not_called()
    chosen.assert_called_once()
    (start,) = chosen.call_args.args
    assert isinstance(start, Start)
    assert start.argv == ["editor", *option, "--no-connect", "--no-bus-writes"]
    assert start.left_out == ["ignored"]
    messages = " ".join(start.messages)
    assert "--no-conect" in messages and "--no-bus-write" in messages
    assert ("Starting classic" in messages) == (expected == "fallback")
    assert "secret" not in messages
    assert settings.load_settings("app") == {"interface": saved}


def test_unreadable_metadata_keeps_classic(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        interfaces, "entry_points", Mock(side_effect=ValueError("invalid metadata"))
    )
    interfaces.installed.cache_clear()
    try:
        assert interfaces.installed() == {}
        assert "Cannot read user interface entry points" in caplog.text
    finally:
        interfaces.installed.cache_clear()


@pytest.mark.parametrize(
    ("saved", "running"),
    [
        ("classic", "classic"),
        ("example", "example"),
        ("classic", "example"),
        ("example", "classic"),
    ],
)
def test_notify_only_for_a_change_from_the_running_interface(
    launcher: None, monkeypatch: pytest.MonkeyPatch, saved: str, running: str
) -> None:
    settings.save_settings("app", {"interface": saved})
    override = [f"--interface={running}"] if saved != running else []
    monkeypatch.setattr(sys, "argv", ["editor", *override])

    def choose(_start: Start) -> None:
        messages: list[str] = []
        interfaces.choose(running, messages.append)
        assert interfaces.preference() == running
        assert messages == []
        other = "example" if running == "classic" else "classic"
        interfaces.choose(other, messages.append)
        assert interfaces.preference() == other
        assert len(messages) == 1
        interfaces.choose(running, messages.append)
        assert interfaces.preference() == running
        assert len(messages) == 1

    monkeypatch.setattr(classic, "start", choose)
    monkeypatch.setattr(
        interfaces,
        "installed",
        lambda: {"example": Interface("example", lambda: "Example", choose)},
    )
    main.main()
