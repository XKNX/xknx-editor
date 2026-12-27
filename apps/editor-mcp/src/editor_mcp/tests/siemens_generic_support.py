from pathlib import Path

import pytest

ROOT = next(p for p in Path(__file__).parents if (p / "packages/vendor").is_dir())
ARCHIVE = ROOT / ".references/siemens-generic/~siemens2.knxproj"
needs_archive = pytest.mark.skipif(
    not ARCHIVE.exists(), reason="Optional Siemens project absent"
)
