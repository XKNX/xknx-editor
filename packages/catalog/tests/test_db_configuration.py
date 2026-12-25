"""Catalog configuration must stay local to the catalog."""

import os
import subprocess
import sys
from pathlib import Path


def test_db_url_ignores_dotenv(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "DATABASE_URL=sqlite:///file.db\nCATALOG_TEST_SENTINEL=yes\n"
    )
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    env.pop("CATALOG_TEST_SENTINEL", None)
    env.pop("PYTHON_DOTENV_DISABLED", None)
    script = """
import os
from pathlib import Path

before = dict(os.environ)
from sqlalchemy.engine import make_url
from xknxeditor.catalog import default_db_url

url = default_db_url()
assert url.startswith("sqlite:///")
assert Path(make_url(url).database).parts[-2:] == ("data", "catalog.db")
assert dict(os.environ) == before

os.environ["DATABASE_URL"] = "sqlite:///env.db"
assert default_db_url() == "sqlite:///env.db"
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
