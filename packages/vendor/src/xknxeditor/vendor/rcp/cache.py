"""Content-addressed product files in a caller-selected user directory."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, cast
from uuid import uuid4
from xml.etree import ElementTree

from .blob import RcpError
from .importer import MAX_INPUT, import_files
from .pdb import Database, extract_database
from .pdb.metadata import Assembly
from .pdb.model import CONTRACTS
from .profiles import PROFILES, Profile

_LOG = logging.getLogger(__name__)
_LOCK = threading.RLock()
_DATABASES: OrderedDict[tuple[str, tuple[str, ...]], Database] = OrderedDict()
_ACCEPTED: dict[str, bool] = {}


def _unsupported(dependencies: dict[str, str]) -> dict[str, str | None]:
    return {
        name: dependencies.get(name)
        for name in ("ProductData", "PDBEnums")
        if dependencies.get(name) not in CONTRACTS
    }


@dataclass(frozen=True)
class ProductStatus:
    code: int
    order_number: str
    assembly: str
    version: str
    sha256: str
    satellites: tuple[str, ...]
    cultures: tuple[str, ...]
    diagnostics: int
    extractor_version: int
    supported: bool = True
    reason: str = ""


class ProductCache:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _index(self) -> dict[str, Any]:
        path = self.directory / "index.json"
        if not path.exists():
            return {"version": 1, "products": {}, "resources": {}}
        try:
            if path.stat().st_size > 1 << 20:
                raise RcpError("RCP product cache index is too large")
            data: Any = json.loads(path.read_text(encoding="utf-8"))
            if (
                not isinstance(data, dict)
                or cast(dict[str, Any], data).get("version") != 1
            ):
                raise RcpError("Unsupported RCP product cache index")
            return cast(dict[str, Any], data)
        except (OSError, ValueError) as exc:
            raise RcpError(f"Cannot read RCP product cache: {exc}") from exc

    def _accepted(self, sha256: str) -> bool:
        """Whether this version accepts the contracts of a database an earlier one refused."""
        accepted = _ACCEPTED.get(sha256)
        if accepted is None:
            try:
                assembly = Assembly(self._file(sha256))
            except RcpError:
                return False
            try:
                accepted = not _unsupported(dict(assembly.dependencies))
            finally:
                assembly.close()
            _ACCEPTED[sha256] = accepted
        return accepted

    def status(self) -> tuple[ProductStatus, ...]:
        with _LOCK:
            try:
                return tuple(
                    replace(status, supported=True, reason="")
                    if not status.supported and self._accepted(status.sha256)
                    else status
                    for status in (
                        ProductStatus(
                            code=entry["code"],
                            order_number=entry["order_number"],
                            assembly=entry["assembly"],
                            version=entry["version"],
                            sha256=entry["sha256"],
                            satellites=tuple(entry["satellites"]),
                            cultures=tuple(entry["cultures"]),
                            diagnostics=entry["diagnostics"],
                            extractor_version=entry["extractor_version"],
                            supported=entry.get("supported", True),
                            reason=entry.get("reason", ""),
                        )
                        for entry in self._index()["products"].values()
                    )
                )
            except (TypeError, KeyError, AttributeError) as exc:
                raise RcpError("Invalid RCP product cache index") from exc

    def _file(self, sha256: str) -> bytes:
        if re.fullmatch(r"[0-9a-f]{64}", sha256) is None:
            raise RcpError("Invalid RCP product file hash")
        try:
            path = self.directory / sha256
            if path.stat().st_size > MAX_INPUT:
                raise RcpError("RCP product cache file is too large")
            data = path.read_bytes()
        except OSError as exc:
            raise RcpError(f"Missing RCP product cache file: {exc}") from exc
        if hashlib.sha256(data).hexdigest() != sha256:
            raise RcpError("RCP product cache file hash mismatch")
        return data

    def database(self, profile: Profile) -> Database:
        with _LOCK:
            entry = next(
                (entry for entry in self.status() if entry.code == profile.code), None
            )
            if entry is None:
                raise RcpError(f"Import the RCP tool files for {profile.order_number}")
            if not entry.supported:
                raise RcpError(entry.reason)
            data = self._file(entry.sha256)
            satellites = tuple(self._file(h) for h in entry.satellites)
            key = (entry.sha256, entry.satellites)
            database = _DATABASES.get(key)
            if database is None:
                database = extract_database(data, satellites=satellites)
                _DATABASES[key] = database
                while len(_DATABASES) > 2:
                    _DATABASES.popitem(last=False)
            else:
                _DATABASES.move_to_end(key)
            if database.assembly_name != profile.assembly:
                raise RcpError("RCP cached product identity does not match the panel")
            return database

    def language_resource(self, culture: str) -> bytes:
        """Return the exact imported culture resource after verifying its content hash."""
        with _LOCK:
            resources = self._index().get("resources", {})
            matches = [
                digest
                for name, digest in resources.items()
                if name.casefold() == culture.casefold()
            ]
            if len(matches) != 1:
                raise RcpError(f"Import the RCP system language resource for {culture}")
            return self._file(matches[0])

    def import_sources(
        self,
        paths: tuple[Path, ...],
        progress: Callable[[int, int], None] | None = None,
    ) -> tuple[ProductStatus, ...]:
        """Validate a complete input set before atomically publishing its cache index.

        ``progress`` gets (products read, products) before and after each product database is
        read, which takes most of the time."""
        _LOG.info("Importing RCP product data from %s", ", ".join(map(str, paths)))
        files = import_files(paths)
        identities: dict[str, tuple[str, str, str]] = {}
        contracts: dict[str, dict[str, str]] = {}
        resources: dict[str, str] = {}
        for digest, data in files.items():
            if data.startswith(b"MZ"):
                assembly = Assembly(data)
                try:
                    identities[digest] = (
                        assembly.name,
                        assembly.version,
                        assembly.culture,
                    )
                    contracts[digest] = dict(assembly.dependencies)
                finally:
                    assembly.close()
            else:
                try:
                    root = ElementTree.fromstring(data)
                    culture = root.findtext("Header/CultureName")
                    if (
                        root.tag not in ("SystemRessource", "SystemResource")
                        or not culture
                    ):
                        raise RcpError("Invalid RCP system text document")
                    resources[culture] = digest
                except ElementTree.ParseError as exc:
                    raise RcpError(f"Invalid RCP system text document: {exc}") from exc
        by_name: dict[str, tuple[str, str]] = {}
        for digest, (name, version, culture) in identities.items():
            if name.endswith(".resources"):
                continue
            if name in by_name:
                raise RcpError(f"Conflicting RCP product files for {name}")
            if culture:
                raise RcpError("Main RCP product assembly has a satellite culture")
            by_name[name] = digest, version
        if not by_name:
            raise RcpError("Import at least one main RCP product database")
        entries: dict[str, dict[str, Any]] = {}
        for done, (name, (digest, version)) in enumerate(by_name.items()):
            if progress is not None:
                progress(done, len(by_name))
            started = time.monotonic()
            profile = next((p for p in PROFILES if p.assembly == name), None)
            if profile is None:
                raise RcpError(f"Unknown RCP product assembly {name}")
            satellites = tuple(
                sorted(
                    h
                    for h, (n, v, _) in identities.items()
                    if n == name + ".resources" and v == version
                )
            )
            unsupported = _unsupported(contracts[digest])
            database = (
                None
                if unsupported
                else extract_database(
                    files[digest], satellites=tuple(files[h] for h in satellites)
                )
            )
            entry = ProductStatus(
                profile.code,
                profile.order_number,
                name,
                version,
                digest,
                satellites,
                tuple(sorted(database.texts)) if database else (),
                len(database.diagnostics) if database else 0,
                database.extractor_version if database else 1,
                not unsupported,
                f"Unsupported RCP product contracts: {unsupported}"
                if unsupported
                else "",
            )
            entries[name] = asdict(entry)
            _LOG.debug(
                "Read RCP product database %s %s in %.1f s%s",
                name,
                version,
                time.monotonic() - started,
                f" ({entry.reason})" if entry.reason else "",
            )
        if progress is not None:
            progress(len(by_name), len(by_name))
        with _LOCK:
            index = self._index()
            index["products"].update(entries)
            index["resources"].update(resources)
            self.directory.mkdir(parents=True, exist_ok=True)
            for digest, payload in files.items():
                self._atomic(self.directory / digest, payload)
            self._atomic(
                self.directory / "index.json",
                json.dumps(index, sort_keys=True).encode(),
            )
        supported = sum(1 for entry in entries.values() if entry["supported"])
        _LOG.info(
            "Imported RCP product data: %d supported, %d unsupported",
            supported,
            len(entries) - supported,
        )
        return self.status()

    @staticmethod
    def _atomic(path: Path, payload: bytes) -> None:
        temporary = path.with_name(path.name + "." + uuid4().hex)
        try:
            with temporary.open("xb") as target:
                target.write(payload)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
