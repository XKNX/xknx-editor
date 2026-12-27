"""Compare the open project with a project file or backup on a worker thread."""

from __future__ import annotations

import secrets
import tempfile
import threading
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.local_copy import copy_to_read
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.project_diff import (
    DiffCanceled,
    DiffJob,
    DiffOutcome,
    DiffResult,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base import PluginAPI
    from xknxeditor.prod import Application


def start_project_diff(
    api: PluginAPI, other_path: str, password: str | None = None
) -> DiffJob:
    """Start comparing the open project with the project at ``other_path`` on a worker
    thread (see ``compare_project_file``). Called on the UI thread; the job tells how far it
    is, can be canceled and ends with the outcome."""
    job = DiffJob()
    current = (api.project.working_path, api.project.project_password)

    def run() -> None:
        try:
            outcome = compare_project_file(api, other_path, password, job, current)
        except BaseException as e:
            outcome = DiffOutcome(None, f"{type(e).__name__}: {e}")
        job.future.set_result(outcome)

    threading.Thread(target=run, name="project-diff", daemon=True).start()
    return job


def compare_project_file(
    api: PluginAPI,
    other_path: str,
    password: str | None = None,
    job: DiffJob | None = None,
    current: tuple[Path | None, str | None] | None = None,
) -> DiffOutcome:
    """Compare the open project against the project at ``other_path`` (.xknx or .knxproj),
    opened with ``password`` when it is protected; ``job`` follows its progress and can
    cancel it. ``current`` is the open project's file and password, read on the UI thread for
    a comparison on another one.

    On failure the outcome has no result but the message to show, and ``needs_password`` when
    the other project needs a (different) password. The other project is read from
    a copy and the open one on an engine of its own, so both stay as they are."""
    from xknxproject.exceptions import InvalidPasswordException

    from xknxeditor.proj import InvalidProjectPassword, ProjectPasswordRequired

    if current is None:
        current = (
            api.project.working_path,
            api.project.project_password,
        )
    try:
        result = _compare_with_file(api, other_path, password, job, current)
    except DiffCanceled:
        return DiffOutcome(None, canceled=True)
    except (
        InvalidPasswordException,
        InvalidProjectPassword,
        ProjectPasswordRequired,
    ):
        error = S.TOOLS_DIFF_WRONG_PASSWORD if password else ""
        return DiffOutcome(None, error, needs_password=True)
    except Exception as e:
        api.log.warning(
            "project diff failed",
            plugin="project",
            shown=True,  # in the window of the comparison
            error=f"{type(e).__name__}: {e}",
        )
        return DiffOutcome(None, str(e))
    return DiffOutcome(result)


def _compare_with_file(
    api: PluginAPI,
    path: str,
    password: str | None,
    job: DiffJob | None,
    current: tuple[Path | None, str | None],
) -> DiffResult:
    """Open a project file and compare the open project (its file ``current[0]``, opened
    with ``current[1]``) with it (a .xknx is copied first, a .knxproj converted, the project of
    a backup .zip read out). ``password`` opens a password-protected project or archive."""
    from xknxeditor.app.plugins.backups.store import extract_project
    from xknxeditor.proj import ProjectService as CoreProjectService
    from xknxeditor.proj import import_knxproj

    working, own_password = current
    if working is None:
        raise ValueError("no project is open")
    src = Path(path)

    def check_canceled() -> None:
        if job is not None and job.cancel_requested:
            raise DiffCanceled

    tmpdir = tempfile.TemporaryDirectory(prefix="xknx-diff-")
    try:
        xknx_path = Path(tmpdir.name) / "other.xknx"
        if src.suffix.lower() == ".xknx":
            # Named like the file, as messages about it name its path.
            xknx_path = Path(tmpdir.name) / src.name
            copy_to_read(
                src,
                xknx_path,
                network=api.project.is_on_network_drive(src),
                check=check_canceled,
            )
        elif src.suffix.lower() == ".zip":
            extract_project(src, xknx_path)
        else:
            # The temporary conversion is protected like any project: with the archive's
            # password, else (KNX Secure data in an unprotected archive) a throwaway one. Only
            # the given one is tried on the archive, so a missing one is told as missing.
            given, password = password, password or secrets.token_urlsafe(16)
            import_knxproj(src, xknx_path, password=given, project_password=password)
        svc = CoreProjectService()
        pid = svc.open(xknx_path, password)
        try:
            mine = CoreProjectService()
            mine_pid = mine.open(working, own_password)
            try:
                return api.project.compare_projects(
                    mine,
                    mine_pid,
                    svc,
                    pid,
                    src.stem,
                    resolve_app=partial(resolve_on_ui, api),
                    progress=job.progress if job is not None else None,
                    canceled=(lambda: job.cancel_requested)
                    if job is not None
                    else (lambda: False),
                )
            finally:
                mine.close(mine_pid)
        finally:
            svc.close(pid)
    finally:
        tmpdir.cleanup()


def resolve_on_ui(
    api: PluginAPI, program_ref: str | None, application_ref: str | None
) -> Application | None:
    """A device's application, looked up on the UI thread (the catalog serves another
    thread only while the UI does not use it) and waited for."""
    main_thread = api.main_thread

    def resolve() -> Application | None:
        return api.project.resolve_application(program_ref, application_ref)

    if main_thread is None:
        return resolve()
    return main_thread.request(resolve).result()
