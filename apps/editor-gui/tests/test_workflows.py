"""The GitHub workflows and the container image use fixed versions of what they fetch, so a release
can be built again from the same parts, and only the job that attaches files may write to it."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[3]
_WORKFLOWS = sorted((_ROOT / ".github" / "workflows").glob("*.yml"))
_DESKTOP = _ROOT / ".github" / "workflows" / "desktop-build.yml"
_BUILD_JOBS = ("build", "build-windows-softwaregl", "build-windows-arm64")


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _steps(path: Path) -> list[dict[str, Any]]:
    return [step for job in _load(path)["jobs"].values() for step in job["steps"]]


def test_the_workflows_are_found() -> None:
    assert _DESKTOP in _WORKFLOWS


@pytest.mark.parametrize("path", _WORKFLOWS, ids=lambda path: path.name)
def test_every_action_is_pinned_to_a_commit(path: Path) -> None:
    used = [step["uses"] for step in _steps(path) if "uses" in step]
    assert [u for u in used if not re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", u)] == []


@pytest.mark.parametrize("path", _WORKFLOWS, ids=lambda path: path.name)
def test_event_values_reach_scripts_as_variables(path: Path) -> None:
    """A ``${{ }}`` in a script is put into its text, so a name with a quote would break it."""
    scripts = [step["run"] for step in _steps(path) if "run" in step]
    assert [s for s in scripts if re.search(r"\$\{\{\s*(github|inputs)\.", s)] == []


def test_the_desktop_build_fetches_fixed_versions() -> None:
    text = _DESKTOP.read_text(encoding="utf-8")
    assert "releases/latest" not in text
    assert "/continuous/" not in text
    # Packages come from uv.lock, not from whatever is newest.
    assert "--with " not in text
    setup = [s for s in _steps(_DESKTOP) if "setup-uv@" in s.get("uses", "")]
    assert setup
    assert all(re.fullmatch(r"[\d.]+", s["with"]["version"]) for s in setup)


def test_every_download_of_the_desktop_build_is_checked_before_it_is_used() -> None:
    scripts = [step["run"] for step in _steps(_DESKTOP) if "run" in step]
    fetching = [s for s in scripts if re.search(r"\bcurl(\.exe)? ", s)]
    assert fetching
    for script in fetching:
        checksums = re.findall(r"\b[0-9a-f]{64}\b", script)
        assert len(checksums) >= len(re.findall(r"\bcurl(?:\.exe)? ", script))
        check = re.search(
            r"sha256sum -c|Get-FileHash -Algorithm SHA256[^\n]*\n\s*if \(\$hash -ne \$sha256\) \{ throw",
            script,
        )
        assert check
        used = re.search(r"Expand-Archive|7z x|chmod \+x appimagetool", script)
        assert used and check.start() < used.start()


def test_the_desktop_builds_use_one_full_python_version() -> None:
    """The checksums of python.org's archives belong to this version."""
    versions = {
        step["with"]["python-version"]
        for step in _steps(_DESKTOP)
        if "setup-python@" in step.get("uses", "")
    }
    assert len(versions) == 1
    version = versions.pop()
    assert re.fullmatch(r"3\.\d+\.\d+", version)
    scripts = [step.get("run", "") for step in _steps(_DESKTOP)]
    overlays = [s for s in scripts if "www.python.org/ftp" in s]
    assert overlays
    assert all(f"Of Python {version}," in s for s in overlays)


def test_every_build_of_the_desktop_app_has_a_time_limit() -> None:
    """The files of all builds are attached once the last build has ended."""
    jobs = _load(_DESKTOP)["jobs"]
    assert all(0 < jobs[name]["timeout-minutes"] <= 60 for name in _BUILD_JOBS)


def test_only_the_attach_job_writes_to_the_release() -> None:
    workflow = _load(_DESKTOP)
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    writing = [
        name for name, job in jobs.items() if "write" in str(job.get("permissions"))
    ]
    assert writing == ["attach"]
    uploading = [
        name for name, job in jobs.items() if "gh release upload" in str(job["steps"])
    ]
    assert uploading == ["attach"]
    # It runs no code of the build, it only gets the finished files.
    assert "checkout" not in str(jobs["attach"]["steps"])


def test_the_attach_job_gets_the_files_of_every_build() -> None:
    jobs = _load(_DESKTOP)["jobs"]
    assert set(jobs["attach"]["needs"]) == set(_BUILD_JOBS)
    download = next(s for s in jobs["attach"]["steps"] if "uses" in s)
    prefix = download["with"]["pattern"].removesuffix("*")
    for name in _BUILD_JOBS:
        kept = [
            step["with"]["name"]
            for step in jobs[name]["steps"]
            if "upload-artifact" in step.get("uses", "")
        ]
        assert kept
        # The name of the portable archives comes from the matrix.
        assert all(n.startswith((prefix, "${{ matrix.asset }}")) for n in kept)
    # The WinGet manifests name the attached installers, so they come after them.
    assert "attach" in jobs["winget"]["needs"]


@pytest.mark.parametrize("name", ["desktop-build.yml", "docker-image.yml"])
def test_release_builds_do_not_keep_the_checkout_token(name: str) -> None:
    steps = _steps(_ROOT / ".github" / "workflows" / name)
    checkouts = [s for s in steps if s.get("uses", "").startswith("actions/checkout@")]
    assert checkouts
    assert all(s["with"]["persist-credentials"] is False for s in checkouts)


def test_the_container_image_fetches_fixed_versions() -> None:
    text = (_ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert re.findall(r"pip install .*\buv\b(?!==)", text) == []
    # One version for building the environment and for running it.
    assert len(set(re.findall(r"\buv==([\d.]+)", text))) == 1
    assert re.search(r"curl \S+ https://dot\.net/", text) is None
    assert "sha256sum -c" in text


def test_the_images_that_build_the_container_are_pinned_to_a_digest() -> None:
    steps = _steps(_ROOT / ".github" / "workflows" / "docker-image.yml")
    options = {
        "docker/setup-qemu-action": "image",
        "docker/setup-buildx-action": "driver-opts",
    }
    images = [
        step["with"][options[action]]
        for step in steps
        if (action := step.get("uses", "").split("@")[0]) in options
    ]
    assert len(images) == len(options)
    assert all(re.search(r":[\w.-]+@sha256:[0-9a-f]{64}$", image) for image in images)
