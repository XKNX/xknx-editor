"""Record what .NET's ``Regex.IsMatch`` says for the text pattern probes.

Windows only: runs Windows PowerShell 5.1, which runs on .NET Framework 4.8. Writes the golden
file ``packages/prod/tests/text_pattern/golden/is_match.json``; the tests compare
``xknxeditor.prod.text_pattern`` with it on every OS.

    uv run python tools/dotnet_regex_oracle/record.py
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PROBES = ROOT / "packages" / "prod" / "tests" / "text_pattern"

# Reads [[pattern, value], …] and writes one result per pair: "1" (match), "0" or "E" (error).
_SCRIPT = r"""
param([string]$In, [string]$Out)
$cases = Get-Content -Raw -Encoding UTF8 $In | ConvertFrom-Json
$results = foreach ($case in $cases) {
  try { if ([regex]::IsMatch($case[1], $case[0])) { "1" } else { "0" } } catch { "E" }
}
($results -join "") | Set-Content -Encoding ascii $Out
[Environment]::Version.ToString() | Add-Content -Encoding ascii $Out
"""


def _load_corpus() -> Any:
    spec = importlib.util.spec_from_file_location("corpus", PROBES / "corpus.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> None:
    if sys.platform != "win32":
        raise SystemExit("Windows only")
    corpus = _load_corpus()
    cases = [[p, v] for p in corpus.PATTERNS for v in corpus.VALUES]
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        (folder / "cases.json").write_text(json.dumps(cases), encoding="utf-8")
        (folder / "run.ps1").write_text(_SCRIPT, encoding="utf-8")
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(folder / "run.ps1"),
                str(folder / "cases.json"),
                str(folder / "out.txt"),
            ],
            check=True,
        )
        results, runtime = (folder / "out.txt").read_text(encoding="ascii").split()[:2]
    if len(results) != len(cases):
        raise SystemExit(f"{len(results)} results for {len(cases)} cases")
    out = PROBES / "golden" / "is_match.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = ",\n".join(
        json.dumps([p, v, r]) for (p, v), r in zip(cases, results, strict=True)
    )
    runtime_text = json.dumps(f".NET Framework (CLR {runtime})")
    out.write_text(
        f'{{"runtime": {runtime_text},\n"results": [\n{rows}\n]}}\n', encoding="utf-8"
    )
    print(f"{len(cases)} cases -> {out}")


if __name__ == "__main__":
    main()
