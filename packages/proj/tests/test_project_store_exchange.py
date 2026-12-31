"""An export over a project in the ETS project store leaves it completely new or as it was before."""

from __future__ import annotations

import datetime
import errno
import os
import re
import shutil
import stat
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from packages.proj.tests.project_store_serialize_support import (
    INSTALLER_GUID,
    PID,
    _project,
    _session,
)
from xknxeditor.proj.core import project_store_exchange as exchange_module
from xknxeditor.proj.core import project_store_serialize
from xknxeditor.proj.core.project_store import StoreFormat, write_store_stream
from xknxeditor.proj.core.project_store_exchange import (
    ProjectFolderInUse,
    ProjectInTwoPlaces,
    ProjectNotPutBack,
    restore_interrupted_exports,
)
from xknxeditor.proj.core.project_store_serialize import (
    StoreStreams,
    write_project_store,
)
from xknxeditor.proj.models import (
    DeviceBinaryData,
    Installation,
    Project,
    ProjectTrace,
)

WORK = f".{PID}.xknxtmp"
OTHER = "P-0002"
_MEMBERS = {"M-0083/Hardware.xml": b"<new/>", "M-0083/M-0083_A-1.xml": b"<app/>"}

needs_links = pytest.mark.skipif(
    os.name == "nt", reason="links need special rights on Windows"
)

type Tree = dict[str, bytes | None]


def _tree(folder: Path) -> Tree:
    """Every file with its content, and every folder."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        if path.is_file()
        else None
        for path in folder.rglob("*")
    }


class _Clock(datetime.datetime):
    @classmethod
    def now(cls, tz: datetime.tzinfo | None = None) -> _Clock:
        return cls(2026, 1, 2, 3, 4, 5, tzinfo=tz)


@pytest.fixture(autouse=True)
def _same_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each export writes its time into the project: with the same one, the files are the same."""
    clock = SimpleNamespace(datetime=_Clock, UTC=datetime.UTC)
    monkeypatch.setattr(project_store_serialize, "datetime", clock)


@pytest.fixture
def project() -> Iterator[tuple[Project, Installation]]:
    with _session() as session:
        yield _with_attachment(session)


def _with_attachment(session: Session) -> tuple[Project, Installation]:
    project, installation = _project(session)
    device = installation.areas[1].lines[0].segments[0].devices[0]
    device.binary_data = [DeviceBinaryData(name="Plugin", data=b"new attachment")]
    session.flush()
    return project, installation


def _existing(folder: Path) -> Tree:
    """A made-up project of ETS, with everything an export does not own."""
    files = {
        "P": b"old project",
        "P.ets5hash": b"old hash",
        "I": b"old installation",
        "G": b"old addresses",
        "U": b"devices on no line",
        "U.ets5hash": b"its hash",
        "PT": b"old traces",
        "PT.ets5hash": b"its hash",
        "HE": b"history ETS wrote",
        "HE.ets5hash": b"its hash",
        "unknown": b"a stream of a later ETS",
        "storeVersion": b"old",
        f"{PID}.store": b"old",
        f"{PID}-0_A-1": b"old area",
        f"{PID}-0_A-9": b"deleted area",
        f"{PID}-0_A-9.ets5hash": b"its hash",
        "M-0083/Hardware.xml": b"<old/>",
        "M-0083/Stale.xml": b"<old/>",
        "M-00FF/Hardware.xml": b"<other/>",
        "M-00FF/Baggages/deep/file.bin": b"baggage",
        "BinaryData/note.pdf": b"attachment",
        f"BinaryData/{PID}-0_DI-1_Plugin.dat": b"old attachment",
        "UserFiles/plan/floor.pdf": b"plan",
        "AddinData/addin.dat": b"addin",
    }
    for name, data in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (folder / "UserFiles" / "empty").mkdir()
    return _tree(folder)


def _export(
    folder: Path,
    project: tuple[Project, Installation],
    *,
    overwrite: bool = True,
    store_format: StoreFormat = StoreFormat.ETS6,
) -> StoreStreams:
    return write_project_store(
        folder,
        *project,
        INSTALLER_GUID,
        pid=folder.name,
        product_members=_MEMBERS,
        overwrite=overwrite,
        store_format=store_format,
    )


def _merged_in_place(new: Path, project_dir: Path) -> None:
    """How the export brought a new state into the project before it exchanged whole folders."""
    for existing in project_dir.iterdir():
        if (
            re.match(rf"^{PID}-0_A-\d+(\.ets5hash)?$", existing.name)
            and not (new / existing.name).exists()
        ):
            existing.unlink()
    # The one difference: it left these beside the hash of an empty section.
    for section in ("U", "PT"):
        if not (new / section).exists():
            (project_dir / section).unlink()
    shutil.rmtree(project_dir / "M-0083")
    shutil.copytree(new, project_dir, dirs_exist_ok=True)


@pytest.fixture
def expected(tmp_path: Path, project: tuple[Project, Installation]) -> Tree:
    """What the project holds after an export."""
    fresh, merged = tmp_path / "fresh" / PID, tmp_path / "merged" / PID
    _export(fresh, project)
    _existing(merged)
    _merged_in_place(fresh, merged)
    return _tree(merged)


class _Ended(BaseException):
    """The editor ended: nothing runs any more, no cleaning up either."""


class _Steps:
    """Counts every change of the disk, and lets the one numbered ``stop_at`` go wrong."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, ends: bool) -> None:
        self.stop_at = 0
        self.count = 0
        self.names: list[str] = []
        self._ends = ends
        for owner, name in (
            (os, "mkdir"),
            (os, "rename"),
            (os, "unlink"),
            (os, "rmdir"),
            (Path, "write_bytes"),
            (Path, "write_text"),
            (shutil, "copy2"),
        ):
            monkeypatch.setattr(owner, name, self._step(name, getattr(owner, name)))
        monkeypatch.setattr(exchange_module, "_PAUSE", 0)

    def begin(self, stop_at: int) -> None:
        self.stop_at, self.count, self.names = stop_at, 0, []

    def _step(self, name: str, original: Callable[..., Any]) -> Callable[..., Any]:
        def step(*args: Any, **kwargs: Any) -> Any:
            if self.stop_at:
                self.count += 1
                self.names.append(name)
                if self.count == self.stop_at:
                    # As on a full disk: the file is there, but cut off.
                    if name in ("write_bytes", "copy2"):
                        target = Path(args[0 if name == "write_bytes" else 1])
                        with target.open("wb") as file:
                            file.write(b"cut")
                    if not self._ends:
                        raise OSError(errno.ENOSPC, "made-up failure")
                if self._ends and self.count >= self.stop_at:
                    raise _Ended
            return original(*args, **kwargs)

        return step


def test_the_same_files_as_before_when_exported_in_place(
    tmp_path: Path, project: tuple[Project, Installation], expected: Tree
) -> None:
    folder = tmp_path / "store" / PID
    _existing(folder)
    _export(folder, project)
    assert _tree(folder) == expected
    assert os.listdir(folder.parent) == [PID]
    # The parts the comparison is about.
    assert expected["unknown"] == b"a stream of a later ETS"
    assert expected["M-00FF/Baggages/deep/file.bin"] == b"baggage"
    assert expected["BinaryData/note.pdf"] == b"attachment"
    assert expected[f"BinaryData/{PID}-0_DI-1_Plugin.dat"] == b"new attachment"
    assert expected["M-0083/Hardware.xml"] == b"<new/>"
    assert "UserFiles/empty" in expected
    assert "M-0083/Stale.xml" not in expected
    assert f"{PID}-0_A-9" not in expected
    assert "U" not in expected
    assert "PT" not in expected


def _with_traces(project: Project, *, present: bool) -> None:
    project.traces = (
        [ProjectTrace(date="2026-01-01T00:00:00", user_name="Me", comment="Built")]
        if present
        else []
    )


@pytest.mark.parametrize("store_format", list(StoreFormat))
@pytest.mark.parametrize(
    ("before", "now"),
    [(True, False), (False, True), (True, True), (False, False)],
    ids=["emptied", "filled", "changed", "still empty"],
)
def test_each_section_is_as_in_an_empty_store(
    tmp_path: Path,
    project: tuple[Project, Installation],
    store_format: StoreFormat,
    before: bool,
    now: bool,
) -> None:
    folder, fresh = tmp_path / "store" / PID, tmp_path / "fresh" / PID
    _with_traces(project[0], present=before)
    _export(folder, project, store_format=store_format)
    assert (folder / "PT").exists() == before
    if before:
        # The export never writes devices on no line, but ETS does.
        write_store_stream(folder, "U", b"devices on no line", 1)
        (folder / "PT").write_bytes(b"other traces")

    _with_traces(project[0], present=now)
    streams = _export(folder, project, store_format=store_format).streams
    _export(fresh, project, store_format=store_format)

    assert {"P", "I", "U", "B", "G", "PT", f"{PID}-0_A-1"} <= streams.keys()
    written, wanted = _tree(folder), _tree(fresh)
    for section in streams:
        for name in (section, f"{section}.ets5hash"):
            assert (name in written) == (name in wanted), name
            assert written.get(name) == wanted.get(name), name
    assert (folder / "PT").exists() == now
    assert not (folder / "U").exists()
    assert (folder / "U.ets5hash").exists()


@pytest.mark.parametrize("store_format", list(StoreFormat))
def test_sections_the_editor_has_no_content_for_keep_their_file(
    tmp_path: Path, project: tuple[Project, Installation], store_format: StoreFormat
) -> None:
    """The file can hold data of ETS that the editor does not have, such as the history."""
    folder, fresh = tmp_path / "store" / PID, tmp_path / "fresh" / PID
    folder.mkdir(parents=True)
    legacy = ("AI", "BA", "D", "HE", "IPSD", "S", "T", "UF")
    for name in (*legacy, "later"):
        (folder / name).write_bytes(b"of ETS")
        (folder / f"{name}.ets5hash").write_bytes(b"its hash")
    _export(folder, project, store_format=store_format)
    _export(fresh, project, store_format=store_format)
    for name in legacy:
        assert (folder / name).read_bytes() == b"of ETS"
        # Only ETS 5 has these sections: the export writes their hash there, and nothing for ETS 6.
        assert (folder / f"{name}.ets5hash").read_bytes() == (
            (fresh / f"{name}.ets5hash").read_bytes()
            if store_format is StoreFormat.ETS5
            else b"its hash"
        )
    # A section the export does not know keeps both.
    assert (folder / "later").read_bytes() == b"of ETS"
    assert (folder / "later.ets5hash").read_bytes() == b"its hash"


def test_any_failing_step_leaves_the_project_as_it_was(
    tmp_path: Path,
    project: tuple[Project, Installation],
    expected: Tree,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _Steps(monkeypatch, ends=False)
    failures = 0
    for number in range(1, 1000):
        steps.begin(0)
        folder = tmp_path / str(number) / PID
        before = _existing(folder)
        steps.begin(number)
        try:
            _export(folder, project)
        except OSError:
            failures += 1
            assert _tree(folder) == before, steps.names
        else:
            assert _tree(folder) == expected, steps.names
        assert os.listdir(folder.parent) == [PID], steps.names
        if steps.count < number:
            break
        steps.begin(0)
        shutil.rmtree(folder.parent)
    else:
        pytest.fail("the export never ran to its end")
    steps.begin(0)
    # Everything up to the second rename.
    assert failures > 40


def test_an_editor_that_ends_at_any_step_loses_nothing(
    tmp_path: Path,
    project: tuple[Project, Installation],
    expected: Tree,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _Steps(monkeypatch, ends=True)
    put_back = 0
    for number in range(1, 1000):
        steps.begin(0)
        folder = tmp_path / str(number) / PID
        before = _existing(folder)
        steps.begin(number)
        try:
            _export(folder, project)
        except _Ended:
            pass
        else:
            break
        steps.begin(0)
        put_back += not folder.exists()
        # The next export into this store, of another project.
        _export(folder.with_name(OTHER), project)
        assert _tree(folder) in (before, expected)
        # And the next one of this project.
        _export(folder, project)
        assert _tree(folder) == expected
        assert sorted(os.listdir(folder.parent)) == [OTHER, PID]
        shutil.rmtree(folder.parent)
    else:
        pytest.fail("the export never ran to its end")
    steps.begin(0)
    assert put_back == 1


def test_a_failed_new_copy_leaves_no_folder(
    tmp_path: Path,
    project: tuple[Project, Installation],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = tmp_path / "store"
    before = _existing(store / PID)
    steps = _Steps(monkeypatch, ends=False)
    for number in range(1, 1000):
        steps.begin(number)
        try:
            _export(store / OTHER, project, overwrite=False)
        except OSError:
            assert os.listdir(store) == [PID], steps.names
        else:
            if steps.count < number:
                break
            # Only deleting the work folder failed once.
            assert sorted(os.listdir(store)) == [OTHER, PID]
            steps.begin(0)
            shutil.rmtree(store / OTHER)
    else:
        pytest.fail("the export never ran to its end")
    steps.begin(0)
    assert _tree(store / PID) == before
    assert (store / OTHER / "P").is_file()


def test_a_taken_slot_leaves_no_folder(
    tmp_path: Path, project: tuple[Project, Installation]
) -> None:
    before = _existing(tmp_path / PID)
    with pytest.raises(FileExistsError):
        _export(tmp_path / PID, project, overwrite=False)
    assert _tree(tmp_path / PID) == before
    assert os.listdir(tmp_path) == [PID]


@pytest.mark.parametrize(
    ("moment", "content"),
    [
        ("before the look", None),
        ("before the look", b"of ETS"),
        # An empty folder at this moment holds nothing to lose.
        ("before the rename", b"of ETS"),
    ],
)
def test_a_slot_taken_at_the_last_moment_stays(
    tmp_path: Path,
    project: tuple[Project, Installation],
    monkeypatch: pytest.MonkeyPatch,
    moment: str,
    content: bytes | None,
) -> None:
    """ETS creates the folder after the export has seen that the place is free."""
    folder = tmp_path / PID

    def taken() -> None:
        folder.mkdir()
        if content is not None:
            (folder / "P").write_bytes(content)

    if moment == "before the look":
        exchange = project_store_serialize.exchange

        def late(*args: Any, **kwargs: Any) -> None:
            taken()
            exchange(*args, **kwargs)

        monkeypatch.setattr(project_store_serialize, "exchange", late)
    else:
        rename = os.rename

        def late_rename(source: Path, target: Path) -> None:
            taken()
            rename(source, target)

        monkeypatch.setattr(os, "rename", late_rename)
    with pytest.raises(FileExistsError):
        _export(folder, project, overwrite=False)
    assert _tree(folder) == ({} if content is None else {"P": content})
    assert os.listdir(tmp_path) == [PID]


def _refuse_renames(
    monkeypatch: pytest.MonkeyPatch, refused: Callable[[Path, Path], bool]
) -> None:
    rename = os.rename

    def refuse(source: Path, target: Path) -> None:
        if refused(Path(source), Path(target)):
            raise PermissionError(errno.EACCES, "in use")
        rename(source, target)

    monkeypatch.setattr(os, "rename", refuse)
    monkeypatch.setattr(exchange_module, "_PAUSE", 0)


@pytest.mark.parametrize("step", ["old", "new"])
def test_a_folder_in_use_is_named_and_stays(
    tmp_path: Path,
    project: tuple[Project, Installation],
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    folder = tmp_path / PID
    before = _existing(folder)
    _refuse_renames(
        monkeypatch,
        lambda source, target: (target if step == "old" else source).name == step,
    )
    with pytest.raises(ProjectFolderInUse) as error:
        _export(folder, project)
    assert error.value.folder == Path(os.path.realpath(folder))
    assert _tree(folder) == before
    assert os.listdir(tmp_path) == [PID]


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses it")
def test_an_open_file_keeps_the_project_on_windows(
    tmp_path: Path,
    project: tuple[Project, Installation],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(exchange_module, "_PAUSE", 0)
    folder = tmp_path / PID
    before = _existing(folder)
    with (folder / "P").open("rb"), pytest.raises(ProjectFolderInUse):
        _export(folder, project)
    assert _tree(folder) == before
    assert os.listdir(tmp_path) == [PID]


def test_a_file_that_cannot_be_read_is_told_as_in_use(
    tmp_path: Path,
    project: tuple[Project, Installation],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / PID
    before = _existing(folder)

    def locked(*_: object) -> None:
        raise PermissionError(errno.EACCES, "locked")

    monkeypatch.setattr(shutil, "copy2", locked)
    with pytest.raises(ProjectFolderInUse):
        _export(folder, project)
    assert _tree(folder) == before
    assert os.listdir(tmp_path) == [PID]


def test_a_project_that_cannot_go_back_at_once_does_with_the_next_export(
    tmp_path: Path, project: tuple[Project, Installation]
) -> None:
    folder = tmp_path / PID
    before = _existing(folder)
    with pytest.MonkeyPatch.context() as patch:
        # Neither the new folder nor the old one can go to the place of the project.
        _refuse_renames(patch, lambda _, target: target.name == PID)
        with pytest.raises(ProjectNotPutBack) as error:
            _export(folder, project)
        # The next export cannot either: it says so, and does not go on without the project.
        with pytest.raises(ProjectNotPutBack):
            _export(folder.with_name(OTHER), project)
    assert _tree(error.value.folder) == before
    assert os.listdir(tmp_path) == [WORK]
    restore_interrupted_exports(tmp_path)
    assert _tree(folder) == before


def _interrupted(folder: Path) -> Tree:
    """What an editor leaves that ended between the two renames."""
    work = folder.with_name(f".{folder.name}.xknxtmp")
    before = _existing(work / "old")
    (work / "new").mkdir()
    return before


def test_a_place_that_is_taken_again_keeps_both_projects(
    tmp_path: Path, project: tuple[Project, Installation]
) -> None:
    folder = tmp_path / PID
    before = _interrupted(folder)
    folder.mkdir()
    (folder / "P").write_bytes(b"imported again")
    with pytest.raises(ProjectInTwoPlaces) as error:
        _export(folder, project)
    assert _tree(error.value.folder) == before
    assert _tree(folder) == {"P": b"imported again"}
    # It does not keep another project from being exported.
    _export(folder.with_name(OTHER), project)
    # Moved away as the message says, the export goes on.
    error.value.folder.rename(tmp_path / "kept")
    _export(folder, project)
    assert sorted(os.listdir(tmp_path)) == [OTHER, PID, "kept"]


def test_what_a_finished_exchange_left_is_not_put_back(tmp_path: Path) -> None:
    # The project was deleted in ETS since then.
    _existing(tmp_path / WORK / "old")
    restore_interrupted_exports(tmp_path)
    assert not (tmp_path / PID).exists()


@pytest.mark.parametrize("name", ["P-9001.xknxtmp", ".note.xknxtmp", ".P-9001.tmp"])
def test_only_the_editor_s_own_folders_are_put_back(tmp_path: Path, name: str) -> None:
    (tmp_path / name / "old").mkdir(parents=True)
    (tmp_path / name / "new").mkdir()
    restore_interrupted_exports(tmp_path)
    assert os.listdir(tmp_path) == [name]


def test_a_store_that_does_not_exist_has_nothing_to_put_back(tmp_path: Path) -> None:
    restore_interrupted_exports(tmp_path / "missing")
    assert os.listdir(tmp_path) == []


def test_the_folder_of_an_earlier_version_is_deleted(
    tmp_path: Path, project: tuple[Project, Installation]
) -> None:
    # Up to 2026 the new files were directly in the work folder.
    (tmp_path / WORK).mkdir()
    (tmp_path / WORK / "P").write_bytes(b"half")
    _export(tmp_path / PID, project)
    assert os.listdir(tmp_path) == [PID]


def test_write_protected_files_stay_so_and_leave_nothing_behind(
    tmp_path: Path, project: tuple[Project, Installation]
) -> None:
    folder = tmp_path / PID
    _existing(folder)
    note = folder / "BinaryData" / "note.pdf"
    note.chmod(stat.S_IREAD)
    plan = folder / "UserFiles" / "plan"
    if os.name != "nt":
        plan.chmod(0o500)
    try:
        _export(folder, project)
        assert not note.stat().st_mode & stat.S_IWUSR
        assert os.name == "nt" or stat.S_IMODE(plan.stat().st_mode) == 0o500
        assert os.listdir(tmp_path) == [PID]
    finally:
        plan.chmod(0o700)
        note.chmod(0o600)


@needs_links
def test_a_linked_store_and_a_linked_project_stay_links(
    tmp_path: Path, project: tuple[Project, Installation], expected: Tree
) -> None:
    real_store, real_project = tmp_path / "drive", tmp_path / "elsewhere" / "mine"
    real_store.mkdir()
    before = _existing(real_project)
    store = tmp_path / "store"
    store.symlink_to(real_store)
    (store / PID).symlink_to(real_project)
    _export(store / PID, project)
    assert (real_store / PID).is_symlink()
    assert _tree(real_project) == expected
    assert os.listdir(real_project.parent) == ["mine"]
    # Interrupted, it is found over the link too.
    shutil.rmtree(real_project)
    _interrupted(real_project)
    _export(store / OTHER, project)
    assert _tree(store / PID) == before


@needs_links
def test_links_in_a_project_stay_links(
    tmp_path: Path, project: tuple[Project, Installation]
) -> None:
    folder, outside = tmp_path / PID, tmp_path / "outside"
    _existing(folder)
    outside.mkdir()
    (outside / "plan.pdf").write_bytes(b"plan")
    (folder / "UserFiles" / "linked").symlink_to(outside)
    (folder / "UserFiles" / "gone").symlink_to("nowhere")
    _export(folder, project)
    assert (folder / "UserFiles" / "linked").readlink() == outside
    assert os.readlink(folder / "UserFiles" / "gone") == "nowhere"
    assert (outside / "plan.pdf").read_bytes() == b"plan"


def test_a_file_in_the_place_of_a_folder_is_not_lost(
    tmp_path: Path, project: tuple[Project, Installation]
) -> None:
    folder = tmp_path / PID
    folder.mkdir()
    (folder / "UserFiles").write_bytes(b"not a folder")
    with pytest.raises(IsADirectoryError):
        _export(folder, project)
    assert _tree(folder) == {"UserFiles": b"not a folder"}
