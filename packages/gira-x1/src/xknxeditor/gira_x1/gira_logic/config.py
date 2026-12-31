"""Connection settings and TLS for all X1 access.

Order of precedence: explicit argument, environment variable, the config file ~/.gira-x1.conf. The file is written by
the user (one "key=value" per line, lines starting with # are ignored) and holds the password in plain text:

    host=192.168.x.x
    user=device
    password=...
    cert_sha256=...            SHA-256 of the X1 certificate; if set, only this certificate is accepted
    export_user=...            optional, if export/upload need another login than the web interface
    export_password=...
"""
from __future__ import annotations

import hashlib
import http.client
import os
import ssl
import urllib.request
from pathlib import Path

CONFIG_FILE = Path.home() / ".gira-x1.conf"
PLACEHOLDER = "HIER-PASSWORT-EINTRAGEN"


def load_config() -> dict:
    try:
        text = CONFIG_FILE.read_text(encoding="utf-8-sig")  # Notepad may add a BOM
    except FileNotFoundError:
        return {}
    cfg = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and not line.lstrip().startswith("#") and value.strip() not in ("", PLACEHOLDER):
            cfg[key.strip().lower()] = value.strip()
    return cfg


def config_for(host: str | None) -> tuple[str | None, dict]:
    """(host, settings from the file that belong to this host). Stored logins are never sent to another device."""
    cfg = load_config()
    host = host or os.environ.get("X1_HOST") or cfg.get("host")
    return host, (cfg if cfg.get("host") == host else {})


def export_login(host: str | None = None, user: str | None = None, password: str | None = None):
    """(host, user, password, pinned certificate) for the configuration service (export and import)."""
    host, cfg = config_for(host)
    user = user or os.environ.get("X1_USER") or cfg.get("export_user") or cfg.get("user")
    password = password or os.environ.get("X1_PASS") or cfg.get("export_password") or cfg.get("password")
    return host, user, password, os.environ.get("X1_CERT_SHA256") or cfg.get("cert_sha256")


def normalise_fingerprint(value: str) -> str:
    return "".join(c for c in value if c.isalnum()).lower()


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """Accept exactly one certificate (by SHA-256), checked before any request data is sent."""

    def __init__(self, fingerprint: str, context: ssl.SSLContext):
        super().__init__(context=context)
        pin = normalise_fingerprint(fingerprint)

        class Connection(http.client.HTTPSConnection):
            def connect(self):
                super().connect()
                actual = hashlib.sha256(self.sock.getpeercert(binary_form=True)).hexdigest()
                if actual != pin:
                    self.close()
                    raise ssl.SSLError(f"certificate does not match the pinned one (got {actual})")

        self._connection, self._ctx = Connection, context

    def https_open(self, req):
        return self.do_open(self._connection, req, context=self._ctx)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the login to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


def opener(pin: str | None, *handlers) -> urllib.request.OpenerDirector:
    """URL opener for the X1: self-signed certificate, pinned if known, never through a proxy."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # the X1 certificate is self-signed; trust comes from the pin
    https = _PinnedHTTPSHandler(pin, ctx) if pin else urllib.request.HTTPSHandler(context=ctx)
    return urllib.request.build_opener(https, urllib.request.ProxyHandler({}), _NoRedirect(), *handlers)
