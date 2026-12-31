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
        [dotnet, "--list-sdks"], capture_output=True, text=True, check=True, timeout=60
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
    # The store copy and the fingerprint close the file, before the namespace's brace.
    store = source.split("  internal static class ProjectStoreCopy\n", 1)[1].rstrip()
    assert store.endswith("}")
    store = store[:-1]
    arguments = ""
    for name, helper in (("Ets6", "_ets_export.cs"), ("Ets5", "_ets5_export.cs")):
        program = (
            Path(__file__).parents[1] / "src/xknxeditor/proj/core" / helper
        ).read_text(encoding="utf-8")
        start = program.index("    private static bool ParseArgs(")
        end = program.index("    private static bool VersionAllowed(")
        arguments += f"internal static class {name}Arguments {{\n" + program[
            start:end
        ].replace("private static bool ParseArgs", "internal static bool ParseArgs")
        arguments += "}\n"
    (directory / "Reflect.cs").write_text(
        "using System;\nusing System.Collections.Generic;\nusing System.IO;\n"
        "using System.Globalization;\nusing System.Linq;\n"
        "using System.Linq.Expressions;\nusing System.Reflection;\n"
        "using System.Runtime.ExceptionServices;\nusing System.Text;\n"
        "using System.Text.RegularExpressions;\nusing System.Threading;\nusing System.Xml;\n"
        "namespace EtsSignExport {\n"
        + "internal sealed class FailureException : Exception\n"
        + failure
        + "internal static class Reflect\n"
        + reflection
        + "internal static class Text\n"
        + text
        + "internal sealed class SecretScanner\n"
        + scanner
        + "internal static class ProjectStoreCopy\n"
        + store
        + arguments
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
        [dotnet, str(checks), case], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == f"PASS {case}"


def test_a_project_is_added_to_the_ets_store_but_never_over_one(
    reflection_checks: tuple[str, Path],
) -> None:
    dotnet, checks = reflection_checks
    result = subprocess.run(
        [dotnet, str(checks), "store"], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "PASS store"


def test_only_the_same_project_is_replaced_in_the_ets_store(
    reflection_checks: tuple[str, Path],
) -> None:
    dotnet, checks = reflection_checks
    result = subprocess.run(
        [dotnet, str(checks), "store_replace"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "PASS store_replace"


def test_text_from_ets_loses_secrets(reflection_checks: tuple[str, Path]) -> None:
    dotnet, checks = reflection_checks
    result = subprocess.run(
        [dotnet, str(checks), "scrub"], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "PASS scrub"


@pytest.mark.parametrize("helper", ["ets6", "ets5"])
@pytest.mark.parametrize(
    ("given", "options", "result"),
    [
        ("Pässwort-€\n", ["--password-stdin"], "Pässwort-€"),
        ("Pässwort-€\r\n", ["--password-stdin", "--accept-untested"], "Pässwort-€"),
        ("", ["--password-stdin"], "ERROR"),
        ("unread\n", [], "NONE"),
        ("unread\n", ["--password", "word"], "ERROR"),
    ],
)
def test_helper_reads_the_password_from_the_standard_input(
    reflection_checks: tuple[str, Path],
    helper: str,
    given: str,
    options: list[str],
    result: str,
) -> None:
    dotnet, checks = reflection_checks
    run = subprocess.run(
        [dotnet, str(checks), "arguments", helper, "ets", "in", "out", *options],
        input=given.encode(),
        capture_output=True,
        timeout=60,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.decode().strip() == result


@pytest.mark.parametrize("option", ["--keep-in-ets", "--replace-in-ets"])
@pytest.mark.parametrize(
    ("helper", "positional", "result"),
    [
        ("ets6", ["ets", "in"], "NONE"),
        ("ets6", ["ets", "in", "out"], "ERROR"),
        ("ets5", ["ets", "in"], "ERROR"),
    ],
)
def test_only_the_ets6_helper_keeps_the_project_in_ets_without_an_output(
    reflection_checks: tuple[str, Path],
    helper: str,
    positional: list[str],
    result: str,
    option: str,
) -> None:
    dotnet, checks = reflection_checks
    run = subprocess.run(
        [dotnet, str(checks), "arguments", helper, *positional, option],
        capture_output=True,
        timeout=60,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.decode().strip() == result
