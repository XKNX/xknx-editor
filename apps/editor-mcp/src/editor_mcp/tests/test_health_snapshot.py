"""Health results use one UI read, even if the project changes before formatting."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from editor_mcp.tools import health
from xknxeditor.app.i18n import get_locale, set_locale
from xknxeditor.app.plugins.health.service import (
    CHECK_NO_DATAPOINT_TYPE,
    CHECK_NO_VALUE_SOURCE,
    Finding,
    HealthService,
    Severity,
    group_findings,
)


@pytest.mark.parametrize("tool", ["project_health", "project_health_export"])
async def test_health_formats_one_revision_after_leaving_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "health.xknx")
    ga_id = project.create_group_address("1/1/1", 'Light, "East"')
    assert ga_id is not None
    service = HealthService(project)
    service.set_checks_hidden([CHECK_NO_VALUE_SOURCE], True)
    visible = [
        Finding(
            Severity.WARNING,
            "group-address",
            message,
            ga_id=ga_id,
            check=CHECK_NO_DATAPOINT_TYPE,
        )
        for message in ("=1+2", 'Second, "quoted"\nline')
    ]
    findings = [
        *visible,
        Finding(
            Severity.WARNING, "group-address", "Hidden", check=CHECK_NO_VALUE_SOURCE
        ),
    ]
    snapshot = service.snapshot()
    monkeypatch.setattr(
        HealthService,
        "snapshot",
        lambda self: replace(snapshot, device_findings=tuple(findings), addresses=()),
    )
    expected_csv = service.export_labels(visible).to_csv(visible, ",")
    expected_group = group_findings(visible)[0]
    locale = get_locale()

    with (
        patch.object(csv, "writer", wraps=csv.writer) as writer,
        patch.object(health, "_finding_dict", wraps=health._finding_dict) as item,
    ):

        def run_on_ui[T](fn: Callable[[], T], *, timeout: float) -> T:
            result = fn()
            writer.assert_not_called()
            item.assert_not_called()
            project.rename_group_address(ga_id, "New name")
            service.show_all_checks()
            findings.clear()
            set_locale("de" if locale != "de" else "en")
            return result

        ctx.run_on_ui = run_on_ui
        try:
            async with Client(build_server(ctx)) as client:
                result = await _data(
                    client, tool, include_hidden=False, severities=["warning"]
                )
        finally:
            set_locale(locale)

    assert not findings
    assert result["count"] == 2
    if tool == "project_health_export":
        assert result["csv"] == expected_csv
        rows = list(csv.reader(io.StringIO(result["csv"])))
        assert [row[3] for row in rows[1:]] == ["'=1+2", visible[1].message]
        assert rows[1][5] == '1/1/1 Light, "East"'
    else:
        assert result["hidden_checks"] == [CHECK_NO_VALUE_SOURCE]
        assert [row["message"] for row in result["items"]] == [
            f.message for f in visible
        ]
        assert result["groups"][0]["name"] == expected_group.name


@pytest.mark.parametrize("tool", ["project_health", "project_health_export"])
async def test_group_checks_run_after_ui_read_even_if_project_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "original.xknx")
    ga_id = project.create_group_address("1/1/1", "Original")
    assert ga_id is not None
    service = HealthService(project)
    expected = service.findings()
    expected_csv = service.export_labels(expected).to_csv(expected, ",")
    locale = get_locale()
    original = health.HealthSnapshot.findings
    calls = 0

    def checked(snapshot: health.HealthSnapshot) -> list[Finding]:
        nonlocal calls
        assert not project.is_open
        calls += 1
        return original(snapshot)

    def run_on_ui[T](fn: Callable[[], T], *, timeout: float) -> T:
        result = fn()
        project.rename_group_address(ga_id, "New name")
        project.close()
        set_locale("de" if locale != "de" else "en")
        return result

    monkeypatch.setattr(health.HealthSnapshot, "findings", checked)
    ctx.run_on_ui = run_on_ui
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(client, tool)
    finally:
        set_locale(locale)
    assert calls == 1
    assert result["count"] == 1
    if tool == "project_health_export":
        assert result["csv"] == expected_csv
    else:
        assert result["items"][0]["message"] == expected[0].message
