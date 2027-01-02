"""Desktop app packages, indexed in memory and checked again for each launch."""

from __future__ import annotations

import hashlib
import io
import logging
import re
import tempfile
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Lock
from xml.etree import ElementTree as ET

from xknxeditor.app.device_plugins import ConfigurationApp, configuration_apps

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Entry:
    app: ConfigurationApp
    sha256: str
    added: int

    @property
    def order(self) -> tuple[tuple[int, ...], int, str]:
        version = tuple(
            int(n) for n in re.findall(r"[0-9]+", self.app.version) if len(n) < 20
        )
        return version, self.added, self.sha256


_REFUSALS = {
    "unreadable": "Not a valid app file (.etsapp)",
    "project": "An app for the whole project, not for configuring a device",
    "no_application": "The app names no application program that it configures",
}


class Refused(ValueError):
    """A file that is no device app: ``reason`` is a key of ``_REFUSALS``, ``name`` the app's."""

    def __init__(self, reason: str, name: str = "") -> None:
        super().__init__(f"{name}: {_REFUSALS[reason]}" if name else _REFUSALS[reason])
        self.reason, self.name = reason, name


def _refusal(data: bytes) -> Refused:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            (manifest,) = (
                n for n in package.namelist() if n.casefold() == "addinmanifest.xml"
            )
            root = ET.fromstring(package.read(manifest))
    except (ValueError, zipfile.BadZipFile, KeyError, RuntimeError, ET.ParseError):
        return Refused("unreadable")
    if not (app_id := root.get("AppId", "")):
        return Refused("unreadable")
    display = root.find("{*}DisplayNames/{*}DisplayName")
    name = display.get("Name", app_id) if display is not None else app_id
    if root.find("{*}DeviceConfiguration") is None:
        return Refused("project", name)
    return Refused("no_application", name)


def _parse(path: Path) -> ConfigurationApp:
    if path.suffix.lower() != ".etsapp" or not path.is_file():
        raise Refused("unreadable")
    data = path.read_bytes()
    apps = configuration_apps({path.name: data})
    if len(apps) == 1 and apps[0].app_id:
        return apps[0]
    raise _refusal(data)


class Cache:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.entries: dict[str, Entry] = {}
        self._write = Lock()

    def _index(self, app: ConfigurationApp, path: Path) -> Entry:
        entry = Entry(replace(app, data=b""), app.sha256, path.stat().st_mtime_ns)
        self.entries = {**self.entries, app.sha256: entry}
        return entry

    def load(self) -> None:
        with self._write:
            for path in self.folder.glob("*.etsapp"):
                try:
                    app = _parse(path)
                    if app.sha256 == path.stem:
                        self._index(app, path)
                    else:
                        logger.warning("Package digest mismatch in %s", path)
                except (ValueError, OSError):
                    logger.exception("Could not index the cached app %s", path)

    def add(self, path: Path) -> Entry:
        return self.store(_parse(path))

    def store(self, app: ConfigurationApp) -> Entry:
        with self._write:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = self.folder / f"{app.sha256}.etsapp"
            with tempfile.NamedTemporaryFile(
                dir=self.folder, delete_on_close=False
            ) as stream:
                stream.write(app.data)
                stream.close()
                Path(stream.name).replace(path)
            return self._index(app, path)

    def remove(self, sha256: str) -> None:
        with self._write:
            if sha256 not in self.entries:
                raise ValueError("Unknown app")
            (self.folder / f"{sha256}.etsapp").unlink(missing_ok=True)
            self.entries = {k: v for k, v in self.entries.items() if k != sha256}

    def verified(self, sha256: str) -> bytes:
        if sha256 not in self.entries:
            raise ValueError("Unknown app")
        data = (self.folder / f"{sha256}.etsapp").read_bytes()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise ValueError("Package changed")
        return data
