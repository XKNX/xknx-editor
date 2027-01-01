"""Read-only retrieval of the active project from a Gira X1 (HTTP GET only, nothing is written)."""
from __future__ import annotations

import base64
import urllib.error
import urllib.request

from .config import CONFIG_FILE, export_login, opener


def fetch_export(host: str | None = None, user: str | None = None, password: str | None = None) -> bytes:
    host, user, password, pin = export_login(host, user, password)
    if not (host and user and password):
        raise RuntimeError(f"No X1 login: fill in {CONFIG_FILE} or set X1_HOST, X1_USER and X1_PASS.")
    url = f"https://{host}:4433/service/configuration/operations/export"
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode()
    req = urllib.request.Request(url, headers={"Authorization": "Basic " + token}, method="GET")
    try:
        with opener(pin).open(req, timeout=180) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"X1 answered HTTP {e.code} {e.reason}") from None
    except OSError as e:
        raise RuntimeError(f"X1 not reachable: {e}") from None
