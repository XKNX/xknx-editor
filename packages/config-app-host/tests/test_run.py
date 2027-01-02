import json
import os
import re
import subprocess
import sys
import threading
import zipfile
from pathlib import Path
from typing import Any

import psutil
import pytest

from xknxeditor.config_app_host import run

FAKE = """
import json,sys,os,time,zipfile
from pathlib import Path
assert sys.argv[1]=="--job"
job=json.loads(Path(sys.argv[2]).read_bytes())
assert not sys.stdin.isatty()
assert not any(k.startswith("XKNX_") for k in os.environ)
assert "UNRELATED_ENV" not in os.environ
assert os.environ["XDG_CURRENT_DESKTOP"] == "Example"
mode=job["language"]
sys.stderr.write(json.dumps(dict(source="Host",level="INFO",text="started "+mode))+"\\n")
sys.stderr.flush()
if mode=="crash":
    sys.stderr.write("Unhandled exception. System.Exception: broken\\n")
    sys.exit(3)
if mode=="timeout": time.sleep(30)
Path("pid").write_text(str(os.getpid()))
print(json.dumps(dict(ready=True),separators=(",",":")),flush=True)
if mode in ("wait", "stall"): time.sleep(30)
result=dict(status="saved",changes=1,run_id=job["run_id"],app_id="TEST-1",device=job["device"])
if mode in ("unchanged","canceled","error"): result["status"]=mode
if mode=="error": result["error"]="The app requires the type X, which is missing."
if mode in ("app_id","device","run_id"): result[mode]="wrong"
if mode=="partial": Path(job["out"]).write_bytes(b"partial")
else:
    with zipfile.ZipFile(job["out"],"w") as z:
        z.writestr("P-0001/0.xml","<KNX/>")
        z.writestr("P-0001/project.xml","<KNX/>")
        if mode=="nested": z.writestr("P-0001.zip",b"")
Path(job["result"]).write_text(json.dumps(result))
sys.exit(1 if mode=="nonzero" else 0)
"""


def execute(
    folder: Path,
    mode: str,
    monkeypatch: pytest.MonkeyPatch,
    control=None,
    opened=lambda: None,
) -> str:
    script = folder / "fake.py"
    script.write_text(FAKE)
    popen = subprocess.Popen

    def launch(args: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
        return popen([sys.executable, *args], **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "Example")
    monkeypatch.setenv("XKNX_SENTINEL", "test")
    monkeypatch.setenv("UNRELATED_ENV", "test")
    cancel = threading.Event()
    status, archive = run.execute(
        script,
        folder,
        "run",
        "DI-1",
        "TEST-1",
        b"package",
        mode,
        {},
        cancel,
        cancel.set if mode == "wait" else opened,
        control,
        timeout=0.1 if mode == "timeout" else 10,
    )
    assert (archive is not None) == (status == "saved")
    assert set(json.loads((folder / "job.json").read_text())) == {
        "run_id",
        "project",
        "device",
        "app",
        "out",
        "result",
        "data",
        "language",
        "labels",
        "controlled",
    }
    return status


@pytest.mark.parametrize("mode", ["saved", "unchanged", "canceled", "wait"])
def test_status_and_reaping(
    tmp_path: Path, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert execute(tmp_path, mode, monkeypatch) == {"wait": "canceled"}.get(mode, mode)
    assert not psutil.pid_exists(int((tmp_path / "pid").read_text()))


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("error", "The app requires the type X, which is missing."),
        ("nonzero", "exit code 1"),
        ("crash", "without a result (exit code 3)"),
    ],
)
def test_errors_say_why_and_reach_the_log(
    tmp_path: Path,
    mode: str,
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    caplog.set_level(logging.DEBUG, logger="xknxeditor.config_app_host")
    with pytest.raises(run.HostError, match=re.escape(message)):
        execute(tmp_path, mode, monkeypatch)
    logged = {
        (r.levelno, r.getMessage(), getattr(r, "source", "")) for r in caplog.records
    }
    assert (logging.INFO, f"started {mode}", "Host") in logged
    if mode == "crash":
        assert (
            logging.WARNING,
            "Unhandled exception. System.Exception: broken",
            "runtime",
        ) in logged
    ended = [r for r in caplog.records if r.getMessage() == "The app host ended"]
    assert [getattr(r, "exit_code", None) for r in ended] == [
        {"error": 0, "nonzero": 1, "crash": 3}[mode]
    ]


@pytest.mark.parametrize(
    "mode", ["partial", "run_id", "device", "app_id", "nested", "timeout"]
)
def test_invalid_results(
    tmp_path: Path, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(
        (ValueError, zipfile.BadZipFile, FileNotFoundError, TimeoutError)
    ):
        execute(tmp_path, mode, monkeypatch)


def test_only_stale_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with run.run_dir(tmp_path) as current:
        if os.name != "nt":
            assert not Path(current).stat().st_mode & 0o077
        stale = tmp_path / "run-123456-old"
        stale.mkdir()
        (stale / "xknx_export_old").mkdir()
        (stale / "xknx_export_old/project.xknx").touch()
        other = tmp_path / "data"
        other.mkdir()
        monkeypatch.setattr(psutil, "pid_exists", lambda pid: pid == os.getpid())
        run.cleanup(tmp_path)
        assert not stale.exists() and Path(current).exists() and other.exists()
    assert not Path(current).exists()


def test_inherited_pipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    monkeypatch.setattr(
        sys.modules[__name__],
        "FAKE",
        FAKE.replace(
            "print(json.dumps(",
            'import subprocess\nsubprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])\nprint(json.dumps(',
        ),
    )
    start = time.monotonic()
    assert execute(tmp_path, "wait", monkeypatch) == "canceled"
    assert time.monotonic() - start < 3


def test_stalled_command_stops_host(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(run, "_PANEL_TIMEOUT", 0.15)
    control = run.Control(True)
    opened = threading.Event()
    with ThreadPoolExecutor() as pool:
        worker = pool.submit(
            execute, tmp_path, "stall", monkeypatch, control, opened.set
        )
        assert opened.wait(10)
        with pytest.raises(TimeoutError):
            control.use(["press 1"], "all")
        assert not psutil.pid_exists(int((tmp_path / "pid").read_text()))
        with pytest.raises(run.HostError, match="stopped responding"):
            worker.result(timeout=5)
    with pytest.raises(ValueError, match="closed"):
        control.use([], "none")
    assert not control._send and control._pending is None


def test_fragmented_picture_and_control_messages():
    import struct

    from xknxeditor.config_app_host.stream import Stage

    def packet(**fields):
        data = json.dumps(fields).encode()
        return struct.pack("<I", len(data)) + data

    wakes = []
    stream = Stage(lambda: wakes.append(True))
    rect = [4, 3, 1, 1, 2, 1]
    rgba = bytes(range(8))
    data = packet(rect=rect) + rgba + packet(caret=[2, 3])
    for byte in data:
        stream.feed(bytes([byte]))
    assert len(wakes) == 2
    assert stream.events.get_nowait() == {"rect": rect, "pixels": rgba}
    assert stream.events.get_nowait() == {"caret": [2, 3]}
    with pytest.raises(ValueError, match="rectangle"):
        stream.feed(packet(rect=[4, 3, 1, 1, 4, 2]))
