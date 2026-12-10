"""Run the helper's platform-independent reflection code against synthetic APIs."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def reflection_checks(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, Path]:
    dotnet = shutil.which("dotnet")
    if dotnet is None:
        pytest.skip("The .NET SDK is needed for the reflection checks")
    sdks = subprocess.run(
        [dotnet, "--list-sdks"], capture_output=True, text=True, check=True, timeout=30
    )
    majors = [int(line.split(".", 1)[0]) for line in sdks.stdout.splitlines()]
    if not majors or max(majors) < 8:
        pytest.skip("The reflection checks need .NET SDK 8 or newer")
    framework = f"net{max(majors)}.0"
    directory = tmp_path_factory.mktemp("ets_reflection")
    source = (
        Path(__file__).parents[1] / "src/xknxeditor/proj/core/_ets_export.cs"
    ).read_text(encoding="utf-8")
    reflection = source.split("  internal static class Reflect\n", 1)[1].split(
        "  internal sealed class ContainerBridge\n", 1
    )[0]
    failure = source.split("  internal sealed class FailureException : Exception\n", 1)[
        1
    ].split("  internal sealed class EtsInvocationException", 1)[0]
    text = source.split("  internal static class Text\n", 1)[1].split(
        "  internal sealed class Progress", 1
    )[0]
    scanner = source.split("  internal sealed class SecretScanner\n", 1)[1].split(
        "  internal static class Digest\n", 1
    )[0]
    (directory / "Reflect.cs").write_text(
        "using System;\nusing System.Collections.Generic;\nusing System.Linq;\n"
        "using System.Linq.Expressions;\nusing System.Reflection;\n"
        "using System.Runtime.ExceptionServices;\nusing System.Text;\n"
        "using System.Text.RegularExpressions;\nnamespace EtsSignExport {\n"
        + "internal sealed class FailureException : Exception\n"
        + failure
        + "internal static class Reflect\n"
        + reflection
        + "internal static class Text\n"
        + text
        + "internal sealed class SecretScanner\n"
        + scanner
        + "}\n",
        encoding="utf-8",
    )
    shutil.copyfile(
        Path(__file__).with_name("ets_export_reflection.cs"), directory / "Checks.cs"
    )
    project = directory / "Checks.csproj"
    project.write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        f"<TargetFramework>{framework}</TargetFramework><OutputType>Exe</OutputType>"
        "<EnableNETAnalyzers>false</EnableNETAnalyzers>"
        "</PropertyGroup></Project>",
        encoding="utf-8",
    )
    build = subprocess.run(
        [dotnet, "build", str(project), "--nologo", "-v:q"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    return dotnet, directory / "bin" / "Debug" / framework / "Checks.dll"


@pytest.mark.parametrize(
    "case",
    [
        "cache",
        "cache_missing",
        "cache_ambiguous",
        "cache_open",
        "cache_class",
        "cache_constraints",
        "selector",
        "selector_missing",
        "selector_ambiguous",
        "constructor",
        "constructor_missing",
        "constructor_ambiguous",
        "licence_status",
    ],
)
def test_reflection_discovery(reflection_checks: tuple[str, Path], case: str) -> None:
    dotnet, checks = reflection_checks
    result = subprocess.run(
        [dotnet, str(checks), case], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == f"PASS {case}"


def test_text_from_ets_loses_secrets(reflection_checks: tuple[str, Path]) -> None:
    dotnet, checks = reflection_checks
    result = subprocess.run(
        [dotnet, str(checks), "scrub"], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "PASS scrub"
