"""Check that the editor writes project data for the xknxproject Home Assistant pins.

Reads the ``xknxproject==`` pin of the KNX integration's manifest on Home Assistant's ``dev``,
``rc`` and ``master`` branches and fails when its major.minor is not in ``SUPPORTED_VERSIONS``
(``editor_gui/plugins/home_assistant/xknxproject_formats.py``), so the editor supports a new
version before Home Assistant releases it. Run daily by ``.github/workflows/ha-xknxproject.yml``;
needs nothing but Python (``SUPPORTED_VERSIONS`` is read with ``ast``, not imported):

    python scripts/check_ha_xknxproject.py
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

FORMATS = (
    Path(__file__).resolve().parents[1]
    / "apps/editor-gui/src/editor_gui/plugins/home_assistant/xknxproject_formats.py"
)
BRANCHES = ("dev", "rc", "master")
MANIFEST = (
    "https://raw.githubusercontent.com/home-assistant/core/{branch}/"
    "homeassistant/components/knx/manifest.json"
)
_PIN = re.compile(r"xknxproject\s*==\s*(\S+)")
_VERSION = re.compile(r"\s*(\d+)\.(\d+)")


def supported_versions(path: Path = FORMATS) -> tuple[str, ...]:
    """``SUPPORTED_VERSIONS`` of the formats module, read without importing it."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.AnnAssign):
            targets = [node.target]
        elif isinstance(node, ast.Assign):
            targets = node.targets
        else:
            continue
        if node.value is not None and any(
            isinstance(t, ast.Name) and t.id == "SUPPORTED_VERSIONS" for t in targets
        ):
            return tuple(str(v) for v in ast.literal_eval(node.value))
    raise LookupError(f"no SUPPORTED_VERSIONS in {path}")


def pinned_version(manifest: dict[str, Any]) -> str | None:
    """The version of the manifest's ``xknxproject==`` requirement, None without one."""
    for requirement in manifest.get("requirements", []):
        if match := _PIN.fullmatch(str(requirement).strip()):
            return match.group(1)
    return None


def major_minor(version: str) -> str | None:
    match = _VERSION.match(version)
    if match is None:
        return None
    return f"{int(match.group(1))}.{int(match.group(2))}"


def fetch_manifest(branch: str) -> dict[str, Any] | None:
    """The KNX integration's manifest on ``branch``; None when the branch has none."""
    request = urllib.request.Request(
        MANIFEST.format(branch=branch), headers={"User-Agent": "xknx-editor-check"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def check(
    supported: tuple[str, ...],
    fetch: Callable[[str], dict[str, Any] | None] | None = None,
    branches: tuple[str, ...] = BRANCHES,
) -> tuple[list[str], list[str]]:
    """(what was found, the failures) for Home Assistant's ``branches``; ``fetch`` reads a
    branch's manifest (default: :func:`fetch_manifest`)."""
    found: list[str] = []
    failures: list[str] = []
    for branch in branches:
        manifest = (fetch or fetch_manifest)(branch)
        if manifest is None:
            found.append(f"{branch}: no KNX manifest (branch missing), skipped")
            continue
        version = pinned_version(manifest)
        if version is None:
            failures.append(
                f"{branch}: the KNX manifest has no xknxproject== pin; check the "
                "requirements of homeassistant/components/knx/manifest.json"
            )
            continue
        found.append(f"{branch}: xknxproject {version}")
        if major_minor(version) not in supported:
            failures.append(
                f"Home Assistant {branch} pins xknxproject {version}, which the editor "
                f"cannot write project data for (supported: {', '.join(supported)}). Add "
                "its format to xknxproject_formats.py (SUPPORTED_VERSIONS, the adapter, a "
                "shape in plugins/home_assistant/xknxproject_shapes) before Home Assistant releases it."
            )
    return found, failures


def main() -> int:
    supported = supported_versions()
    found, failures = check(supported)
    print(f"Supported by the editor: {', '.join(supported)}")
    for line in found:
        print(line)
    in_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    for failure in failures:
        print(f"::error::{failure}" if in_actions else f"error: {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
