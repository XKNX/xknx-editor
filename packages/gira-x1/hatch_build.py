"""Hatch build hook: compiles the translations, which Git has only as .po files, into the package.

The same file in every package with translations but editor-app, as a source distribution needs its
own."""

from __future__ import annotations

import runpy
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

_COMPILER = "packages/editor-app/src/xknxeditor/app/translation_files.py"


class TranslationsHook(BuildHookInterface):  # type: ignore[type-arg]
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        # An editable install runs from the sources, where the editor compiles them when it starts.
        if version == "editable":
            return
        package = Path(self.root)
        # A source distribution is not in the repository, and brings the compiled files.
        compiler = package.parents[1] / _COMPILER
        if compiler.is_file():
            runpy.run_path(str(compiler))["compile_outdated"](package)
        # Ignored by Git, so left out otherwise.
        build_data["artifacts"].append("*.mo")
