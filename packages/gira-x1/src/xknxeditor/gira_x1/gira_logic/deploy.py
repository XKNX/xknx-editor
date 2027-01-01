"""The steps of an upload, shared by x1_upload.py (terminal) and the MCP tool x1_upload.

Nothing here asks for consent: whoever calls ``send`` must have asked a person first.
"""
from __future__ import annotations

import http.client
import io
import time
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import upload
from .edit import base_fingerprint, fingerprint
from .project import Project
from .validate import validate_page

BACKUP_DIR = Path(__file__).resolve().parent.parent.parent / "backups"  # outside the public repository


def differences(a: bytes, b: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(a)) as za, zipfile.ZipFile(io.BytesIO(b)) as zb:
        na, nb = set(za.namelist()), set(zb.namelist())
        return sorted((na ^ nb) | {n for n in na & nb if za.read(n) != zb.read(n)})


def overview(names: list[str]) -> str:
    """Entry counts per area (no content): projects/$p/<area>/..."""
    areas = Counter(n.split("/")[2].split("$")[0] or "projekt" if n.count("/") >= 2 else "projekt" for n in names)
    return ", ".join(f"{k}: {v}" for k, v in areas.most_common()) or "keine"


@dataclass
class Prepared:
    current: bytes
    backup: Path
    payload: bytes
    url: str
    warnings: list[str]
    problems: list[str]  # reasons not to send
    changed: list[str]


def backup_current(data: bytes, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    for i in range(100):
        path = backup_dir / f"x1_backup_{stamp}{f'_{i}' if i else ''}.zip"
        try:
            with open(path, "xb") as f:
                f.write(data)
            return path
        except FileExistsError:
            continue
    raise OSError("no free backup file name")


def prepare(current: bytes, backup: Path, source: bytes | None, restore: bool, host: str) -> Prepared:
    """``source``: an edited export, a backup (restore) or None (the unchanged project of the device)."""
    warnings: list[str] = []
    problems: list[str] = []
    if restore:
        payload, url = source, upload.import_url(host)
        upload.self_check(payload)
        if upload.Archive(payload).project != upload.Archive(current).project:
            problems.append("Die Sicherung gehört zu einem anderen Projekt als dem auf dem X1.")
    elif source is None:
        upload.self_check(current)
        payload, url = current, upload.import_url(host)  # exactly what the device just delivered
    else:
        plan = upload.build_upload_plan(source, current, host)
        payload, url, warnings = plan.payload, plan.url, list(plan.warnings)
        base = base_fingerprint(source)
        if base is None:
            problems.append("Die Datei sagt nicht, von welchem Stand sie ausgeht (nicht mit save_project erzeugt).")
        elif base != fingerprint(current):
            problems.append("Die Datei wurde nicht vom aktuellen Stand des X1 aus bearbeitet. Neuere Änderungen "
                            "gingen verloren. Neu laden (load_project x1) und erneut bearbeiten.")
        new = _new_errors(current, source)
        if new:
            problems.append(f"{len(new)} neue Fehler, die auch die GPA-Prüfung melden würde: " + "; ".join(new[:10]))
        if plan.outside_logic:
            problems.append(f"{len(plan.outside_logic)} Einträge außerhalb der Logik würden mit hochgeladen.")
    return Prepared(current, backup, payload, url, warnings, problems, differences(current, payload))


def _new_errors(current: bytes, edited: bytes) -> list[str]:
    """Errors on assigned pages that the edited project has and the device's project does not."""
    def errors(data: bytes) -> list[str]:
        prj = Project(data)
        return [f"{i.page} | {i.node} | {i.code} {i.message}" for page in prj.pages.values() if page.assigned
                for i in validate_page(prj, page) if i.severity == "error"]

    return sorted((Counter(errors(edited)) - Counter(errors(current))).elements())


def send_and_verify(p: Prepared, send, fetch, login: tuple, confirmation: str, say, wait: float, attempts: int) -> bool:
    """One POST, then download again and report. True if the X1 accepted it and could be read back."""
    host, user, password = login
    say("3) Sende ...")
    try:
        status, text = send(p.url, p.payload, user, password, confirmation)
    except (OSError, http.client.HTTPException) as e:
        say(f"   Verbindungsfehler: {e}\n   Zustand des X1 UNBEKANNT. Nicht wiederholen, erst Gerät und GPA prüfen.")
        return False
    say(f"   HTTP {status}" + (f": {text[:1000]}" if text.strip() else ""))
    if not 200 <= status < 300:
        say("   Abgelehnt. Prüfe trotzdem, ob Logik und Anmeldung noch funktionieren.")
    elif status == 202:
        say("   Angenommen MIT WARNUNGEN.")

    say("4) Kontrolle: warte auf den X1 und lade das Projekt erneut ...")
    for _ in range(attempts):
        time.sleep(wait)
        try:
            after = fetch(host, user, password)
            break
        except RuntimeError as e:
            say(f"   noch nicht erreichbar: {e}")
    else:
        say(f"   Der X1 antwortet nicht. Sicherung: {p.backup}. Gerät prüfen und mit GPA in Betrieb nehmen.")
        return False
    say(f"   gegenüber dem Gesendeten abweichend: {overview(differences(p.payload, after))}")
    say(f"   gegenüber der Sicherung abweichend:  {overview(differences(p.current, after))}")
    say("Jetzt prüfen: Logik läuft, App-/Web-Anmeldung geht, GPA verbindet sich.")
    return 200 <= status < 300
