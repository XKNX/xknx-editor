"""Read-only live access to the Gira X1 web interface (POST /webservice, the same API the X1 web UI uses).

The X1 web UI has a "Logic" page that shows what the logic engine reports. It is fetched with the command
`getLogicEnginePage` and refreshed by the UI every 5 seconds. This module can read that page and a few other
read-only diagnostic commands.

Safety:
* Only commands on ALLOWED_COMMANDS are ever sent. Everything that changes state (restartLogicEngine,
  DiagnosticSetValue, set*, doFirmwareUpdate, factoryReset, ...) is refused in code, not just by convention.
* Credentials come from the environment or ~/.gira-x1.conf (see config.py) and are never logged or returned.
* The login follows the X1 web UI: getPasswordSalt -> doAuthenticateSession (salted SHA-256, no plain password sent).

The wire format was read from the X1's own web UI script. livepage.py turns the page into structured data.
"""
from __future__ import annotations

import base64
import hashlib
import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.request

from .config import CONFIG_FILE, config_for, load_config, opener

# Commands that only read. Keep this list short and explicit.
ALLOWED_COMMANDS = frozenset({
    "getPasswordSalt",          # login step 1
    "doAuthenticateSession",    # login step 2
    "doCloseSession",           # logout
    "getLogicEnginePage",       # the logic page of the web UI
    "getDeviceInfo",
    "GetAppStatusInformation",
    "GetDiagnosticDeviceList",
    "getDiagnosticPage",
    "GetDiagnosticHistoryData",
    "DiagnosticGetValue",
    "getLogfile",               # zip with log files (base64)
})

# Known to change state; listed so a mistake in ALLOWED_COMMANDS can never let them through.
FORBIDDEN_COMMANDS = frozenset({
    "restartLogicEngine", "DiagnosticSetValue", "factoryReset", "doFirmwareUpdate", "setAppValue",
    "setProgrammingMode", "setSyslogSeverity", "setIpConfig", "setNtpConfig", "setTimeZone",
    "setKeepAlive", "setKeepAliveDuration", "setPortSettings", "setDualNet", "setButtons",
    "gdsSetNewPasswordAsHash", "resetUploadSlot",
})


MIN_POLL_SECONDS = 5.0  # the web UI polls every 5 s; the X1 is not asked more often


class X1WebError(RuntimeError):
    pass


def password_token(password: str, salt: str, session_salt: str) -> str:
    """Same computation as the X1 web UI: base64(sha256(pw+salt))[:43], then upper-case hex sha256(s+'+'+sessionSalt)."""
    digest = hashlib.sha256((password + salt).encode("utf-8")).digest()
    s = base64.b64encode(digest).decode()[:43]
    return hashlib.sha256((s + "+" + session_salt).encode("utf-8")).hexdigest().upper()


def _flatten(node, out: list[str], depth: int = 0) -> None:
    """Collect all human-readable strings of the generic content tree (panels, texts, tables, ...)."""
    if isinstance(node, str):
        s = node.strip()
        if s:
            out.append(("  " * depth) + s)
    elif isinstance(node, list):
        for x in node:
            _flatten(x, out, depth)
    elif isinstance(node, dict):
        for k, v in node.items():
            if k in ("type", "id", "key", "class", "style"):
                continue
            if isinstance(v, (str, list, dict)):
                if isinstance(v, str):
                    s = v.strip()
                    if s:
                        out.append(("  " * depth) + (f"{k}: {s}" if k not in ("text", "title", "label", "value", "content") else s))
                else:
                    if k not in ("content", "children", "rows", "cells", "items"):
                        out.append(("  " * depth) + f"{k}:")
                    _flatten(v, out, depth + 1)
            elif v is not None and not isinstance(v, bool):
                out.append(("  " * depth) + f"{k}: {v}")


def flatten_page(content) -> str:
    out: list[str] = []
    _flatten(content, out)
    return "\n".join(out)


class X1Web:
    def __init__(self, host: str | None = None, user: str | None = None, password: str | None = None,
                 use_https: bool = True, port: int | None = None, timeout: float = 20.0,
                 cert_sha256: str | None = None):
        self.host, cfg = config_for(host)
        self.user = user or os.environ.get("X1_WEB_USER") or os.environ.get("X1_USER") or cfg.get("user") or "device"
        self.password = (password or os.environ.get("X1_WEB_PASS") or os.environ.get("X1_PASS")
                         or cfg.get("password"))
        pin = cert_sha256 or os.environ.get("X1_CERT_SHA256") or cfg.get("cert_sha256")
        if not (self.host and self.password):
            raise X1WebError(f"No X1 login: fill in {CONFIG_FILE} or set X1_HOST and X1_PASS (and X1_USER if user management is on).")
        scheme = "https" if use_https else "http"
        self.url = f"{scheme}://{self.host}{':' + str(port) if port else ''}/webservice"
        self.timeout = timeout
        self._opener = opener(pin, urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self._logged_in = False

    # -- low level
    def request(self, command: str, data=None):
        if command in FORBIDDEN_COMMANDS or command not in ALLOWED_COMMANDS:
            raise X1WebError(f"Command '{command}' is not allowed (read-only server).")
        # like the web UI: no "data" key at all when there is none (the X1 answers 234 "Could not parse request" to null)
        message = {"command": command, **({} if data is None else {"data": data}), "keepAlive": True}
        body = json.dumps(message).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=self.timeout) as r:
                raw = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raise X1WebError(f"X1 answered HTTP {e.code} for {command}") from None
        except OSError as e:
            raise X1WebError(f"X1 not reachable: {e}") from None
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            raise X1WebError(f"Answer to {command} is not JSON (first 120 chars: {raw[:120]!r})") from None
        if not isinstance(obj, dict):
            raise X1WebError(f"Unexpected answer to {command}")
        if obj.get("error"):
            raise X1WebError(f"{command} failed: id={obj.get('id')} {str(obj.get('error'))[:200]}")
        return obj["data"] if isinstance(obj.get("data"), dict) else obj

    # -- session
    def login(self) -> None:
        r = self.request("getPasswordSalt", {"username": self.user})
        salt, ssalt = r.get("salt"), r.get("sessionSalt")
        if salt is None or ssalt is None:
            raise X1WebError("getPasswordSalt returned no salt (check X1_USER; the X1 may use the user name 'device').")
        token = password_token(self.password, salt, ssalt)
        self.request("doAuthenticateSession", {"username": self.user, "token": token})
        self._logged_in = True

    def logout(self) -> None:
        if self._logged_in:
            try:
                self.request("doCloseSession")
            except X1WebError:
                pass
            self._logged_in = False

    def call(self, command: str, data=None):
        if not self._logged_in:
            self.login()
        return self.request(command, data)

    # -- high level
    def logic_page(self):
        """Raw content tree of the logic engine page."""
        r = self.call("getLogicEnginePage")
        return r.get("content", r)

    def watch_logic_page(self, seconds: float = 30.0, interval: float = 5.0):
        """Poll the logic page like the web UI does; yields (seconds since start, content tree), one per poll."""
        seconds = max(0.0, min(float(seconds), 300.0))
        interval = max(MIN_POLL_SECONDS, float(interval))
        t0 = time.time()
        while True:
            start = time.time()
            yield round(start - t0, 1), self.logic_page()
            if start - t0 + interval > seconds:
                return
            time.sleep(max(0.0, start + interval - time.time()))
