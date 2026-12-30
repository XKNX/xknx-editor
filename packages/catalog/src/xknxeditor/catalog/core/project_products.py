"""What a product file has different from the products the catalog keeps from a project.

The first file with a product stays the catalog's (see ``_ingest_program`` in ``upload``), also
when it is the product data of a project. A product file the user loads later is compared with it,
so that the user can be told when the catalog goes on with other product data than the file has."""

from __future__ import annotations

import dataclasses
import io
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING
from xml.etree import ElementTree as ET

from sqlalchemy import select
from sqlalchemy.orm import Session

from xknxeditor.catalog.core.applications import application_program
from xknxeditor.catalog.core.stored_files import (
    project_files,
    resolve_stored,
    stored_name,
)
from xknxeditor.catalog.models import HardwareProgram
from xknxeditor.prod.archive import Archive

if TYPE_CHECKING:
    from xknxeditor.namespaces.intermediate.application_program_t import (
        ApplicationProgram,
    )
    from xknxeditor.namespaces.intermediate.download_behavior_t import DownloadBehavior

logger = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True, slots=True)
class DifferingProgram:
    """A hardware program the catalog has from a project, with other data than a product file."""

    program_id: str
    # Whether the data from the project stays in use until the products of the program are
    # deleted and the file is loaded again. Otherwise the program only shares an application
    # program with the file, or its application program is read through another hardware program
    # that is not in the file or no longer from a project: devices use one version or the other.
    kept: bool


def programs_differing_from(
    session: Session, content: bytes, path: Path, cache_dir: Path | None
) -> list[DifferingProgram]:
    """The hardware programs the catalog has from a project that differ in ``content``, the product
    file of the name ``path``: that name other application programs or have another factory image
    there, or that name an application program (also one of another hardware program of the file)
    whose content is another one there. A stored file that cannot be read any more tells nothing."""
    from_projects = project_files(path.parent) - {path.name}
    stored_paths = [
        stored
        for stored in session.scalars(select(HardwareProgram.knxprod_path).distinct())
        if stored_name(stored) in from_projects
    ]
    differing: list[DifferingProgram] = []
    if not stored_paths:
        return []
    with Archive(content, require_catalog=False) as loaded:
        theirs = _declarations(loaded)

        def from_project(application_id: str) -> bool:
            """Whether the application program is read through a hardware program that is from a
            project and that the file has."""
            program = application_program(session, application_id)
            return (
                program is not None
                and program.id in theirs
                and stored_name(program.knxprod_path) in from_projects
            )

        for stored in sorted(stored_paths):
            programs = {
                program_id: application_id
                for program_id, application_id in session.execute(
                    select(HardwareProgram.id, HardwareProgram.application_id).where(
                        HardwareProgram.knxprod_path == stored
                    )
                )
            }
            try:
                with Archive(
                    resolve_stored(stored, path.parent), require_catalog=False
                ) as kept:
                    comparison = _Comparison(kept, loaded, cache_dir)
                    if not comparison.shares_applications and theirs.keys().isdisjoint(
                        programs
                    ):
                        continue
                    ours = _declarations(kept)
                    differing.extend(
                        DifferingProgram(
                            program_id,
                            kept=program_id in theirs
                            and (
                                application_id is None
                                or not comparison.application_differs(application_id)
                                or from_project(application_id)
                            ),
                        )
                        for program_id, application_id in programs.items()
                        if comparison.differs(
                            ours.get(program_id, ()), theirs.get(program_id, ())
                        )
                    )
            except Exception as exc:  # broken in whatever way: nothing to compare with
                logger.warning(
                    "stored archive not compared: %s: %s", stored_name(stored), exc
                )
    return sorted(differing, key=lambda program: program.program_id)


@dataclasses.dataclass(frozen=True, slots=True)
class _Declaration:
    """What a ``Hardware.xml`` tells of a hardware program: the application programs it names, in
    their order, and its factory image (``LoadedImage``) with the stamp of it (``CheckSums``)."""

    manufacturer_id: str
    applications: tuple[str, ...]
    image: str
    stamp: str

    def same_as(self, theirs: _Declaration) -> bool:
        """Whether a product file that declares the program as ``theirs`` has nothing else."""
        # A project may lack the image the product file has.
        return self.applications == theirs.applications and (
            not self.image or (self.image, self.stamp) == (theirs.image, theirs.stamp)
        )


def _declarations(archive: Archive) -> dict[str, list[_Declaration]]:
    """Every declaration of each hardware program in ``archive``, by the program's id."""
    found: dict[str, list[_Declaration]] = {}
    for manufacturer_id in sorted(archive.manufacturer_ids):
        if not archive.has_hardware(manufacturer_id):
            continue
        xml = archive.get_hardware_xml(manufacturer_id)
        for _event, element in ET.iterparse(io.BytesIO(xml)):
            if element.tag.rpartition("}")[2] != "Hardware2Program":
                continue
            if program_id := element.get("Id"):
                found.setdefault(program_id, []).append(
                    _Declaration(
                        manufacturer_id,
                        tuple(
                            ref
                            for child in element
                            if child.tag.rpartition("}")[2] == "ApplicationProgramRef"
                            and (ref := child.get("RefId"))
                        ),
                        "".join((element.get("LoadedImage") or "").split()),
                        "".join((element.get("CheckSums") or "").split()),
                    )
                )
            element.clear()
    return found


class _Comparison:
    """Compares hardware programs of ``kept``, product data from a project, with those of the
    product file ``loaded``. What ``kept`` has in the folders of several manufacturers is compared
    in each of them, with the same folder of ``loaded``, else with all folders there."""

    def __init__(self, kept: Archive, loaded: Archive, cache_dir: Path | None) -> None:
        self._kept = kept
        self._loaded = loaded
        self._cache_dir = cache_dir
        self._kept_folders = _application_folders(kept)
        self._loaded_folders = _application_folders(loaded)
        # Whether an application program both have differs, by its id.
        self._applications: dict[str, bool] = {}

    @property
    def shares_applications(self) -> bool:
        """Whether both have an application program of the same id."""
        return not self._kept_folders.keys().isdisjoint(self._loaded_folders)

    def differs(
        self, ours: Sequence[_Declaration], theirs: Sequence[_Declaration]
    ) -> bool:
        """Whether a hardware program the catalog has by the declarations ``ours`` is another one
        in the file, which declares it as ``theirs`` (not at all when empty)."""
        for our in ours:
            same_folder = [
                their
                for their in theirs
                if their.manufacturer_id == our.manufacturer_id
            ]
            if theirs and not any(
                our.same_as(their) for their in same_folder or theirs
            ):
                return True
            for application_id in our.applications:
                if application_id not in self._loaded_folders:
                    continue  # the file only names it
                if theirs and application_id not in self._kept_folders:
                    return True
                if self.application_differs(application_id):
                    return True
        return False

    def application_differs(self, application_id: str) -> bool:
        """Whether both have the application program and it is another one in the file. Compared
        as it is read, so another schema version or other translations make no difference."""
        if (
            application_id not in self._kept_folders
            or application_id not in self._loaded_folders
        ):
            return False
        if (known := self._applications.get(application_id)) is None:
            loaded = self._loaded_folders[application_id]
            known = self._applications[application_id] = any(
                all(
                    self._content_differs(application_id, folder, other)
                    for other in ([folder] if folder in loaded else loaded)
                )
                for folder in self._kept_folders[application_id]
            )
        return known

    def _content_differs(self, application_id: str, ours: str, theirs: str) -> bool:
        before = self._kept.read_application_xml(ours, application_id)
        after = self._loaded.read_application_xml(theirs, application_id)
        if before == after:
            return False
        try:
            return _programs(before, self._cache_dir) != _programs(
                after, self._cache_dir
            )
        except Exception as exc:  # broken in whatever way: another content all the same
            logger.warning(
                "application program %s not compared: %s", application_id, exc
            )
            return True


def _application_folders(archive: Archive) -> dict[str, list[str]]:
    """The manufacturers in whose folders ``archive`` has each application program, by its id."""
    found: dict[str, list[str]] = {}
    for manufacturer_id in sorted(archive.manufacturer_ids):
        for application_id in archive.application_ids(manufacturer_id):
            found.setdefault(application_id, []).append(manufacturer_id)
    return found


def _programs(
    xml: bytes, cache_dir: Path | None
) -> list[tuple[ApplicationProgram, DownloadBehavior]]:
    """The application programs in ``xml`` without what only tells how the file was made and
    without its help and icon files (older schemas name them by path, newer ones by id, and an
    export leaves out what does not come with the product data), each with how a download treats its inactive parameters (``MinEtsVersion`` matters for that)."""
    from xknxeditor.prod.application import parse_application_ir
    from xknxeditor.prod.parser_v2.encode import download_behavior

    data = parse_application_ir(xml, cache_dir).knx.manufacturer_data
    return [
        (
            dataclasses.replace(
                program,
                hash=None,
                created_from_legacy_schema_version=False,
                min_ets_version=None,
                help_file=None,
                context_help_file=None,
                icon_file=None,
            ),
            download_behavior(program),
        )
        for manufacturer in (data.manufacturer if data is not None else ())
        if manufacturer.application_programs is not None
        for program in manufacturer.application_programs.application_program
    ]
