"""Hatch build hook: compiles the translations, which Git has only as .po files, into the package, and
stores the commit being built in the wheel (``xknxeditor/app/_commit.txt``), so an installed editor
shows it in About next to the version (``xknxeditor.app.build_info``). Without git, or outside a
checkout, the wheel is built without the commit."""

from __future__ import annotations

import re
import runpy
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class AppHook(BuildHookInterface):  # type: ignore[type-arg]
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        # An editable install runs from the sources, where the editor compiles the translations when it
        # starts and asks git itself.
        if version == "editable":
            return
        package = Path(self.root)
        compiler = package / "src/xknxeditor/app/translation_files.py"
        runpy.run_path(str(compiler))["compile_outdated"](package)
        # Ignored by Git, so left out otherwise.
        build_data["artifacts"].append("*.mo")
        if self.target_name == "wheel":
            self._store_commit(build_data)

    def _store_commit(self, build_data: dict[str, Any]) -> None:
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return
        found = result.stdout.strip()
        if result.returncode != 0 or not re.fullmatch(r"[0-9a-f]{4,40}", found):
            return
        self._folder = Path(tempfile.mkdtemp(prefix="xknx-editor-commit-"))
        stamp = self._folder / "_commit.txt"
        stamp.write_text(found, encoding="ascii")
        build_data["force_include"][str(stamp)] = "xknxeditor/app/_commit.txt"

    def finalize(
        self, version: str, build_data: dict[str, Any], artifact_path: str
    ) -> None:
        folder: Path | None = getattr(self, "_folder", None)
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
