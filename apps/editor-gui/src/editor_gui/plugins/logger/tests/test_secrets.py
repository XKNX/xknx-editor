"""Users copy the log into public reports: no password, key or token may be in it, nor in the
console and the log file. Each place that could log one is driven with a secret."""

from __future__ import annotations

import io
import logging
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy
from editor_mcp import context as mcp_context
from starlette.testclient import TestClient
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import AuthorizeRequest, PropertyValueResponse

from editor_gui import web
from editor_gui.app import product_import
from editor_gui.classic import KnxGuiApp
from editor_gui.web import server as web_server
from editor_gui.web.server import WebHub
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.log_file import session_log, set_session_log
from xknxeditor.app.plugins.keyring.service import KeyringService
from xknxeditor.app.plugins.keyring.tests import rings
from xknxeditor.app.plugins.logger.service import LogService, log_text
from xknxeditor.datasecure import KeyringSignatureError
from xknxeditor.proj.db import make_engine, url_for

# pyright: reportPrivateUsage=false

KEY = bytes.fromhex("0123456789abcdef0123456789abcdef")
SECRET = "S3cret-Pa55"


class _Written:
    """The log with everything it wrote: the copied log, the console and the log file."""

    def __init__(self, console: io.StringIO, disk: io.StringIO) -> None:
        self.log = LogService()
        self._console, self._disk = console, disk

    def texts(self) -> list[str]:
        texts = [
            log_text(self.log.get_records()),
            self._console.getvalue(),
            self._disk.getvalue(),
        ]
        assert all(texts)
        return texts


@pytest.fixture
def written(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Written]:
    console, disk = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", console)
    previous = session_log()
    set_session_log(disk)
    try:
        yield _Written(console, disk)
    finally:
        set_session_log(previous)


def _late_answer() -> Telegram:
    return Telegram(
        IndividualAddress("1.1.1"),
        payload=PropertyValueResponse(object_index=5, property_id=56, data=KEY),
    )


def test_a_telegram_xknx_warns_about(written: _Written) -> None:
    """A device's answer to the write of its Tool Key that comes too late holds the key."""
    logger = logging.getLogger("xknx.management")
    logger.warning("Received unexpected point-to-point telegram: %s", _late_answer())
    logger.debug("Unhandled management telegram: %r", _late_answer())
    request = Telegram(
        IndividualAddress("1.1.1"), payload=AuthorizeRequest(key=0x01234567)
    )
    logger.warning("Could not send: %s", request)
    for text in written.texts():
        assert "PropertyValueResponse" in text and "AuthorizeRequest" in text
        assert KEY.hex() not in text
        assert repr(KEY)[2:-1] not in text
        assert str(0x01234567) not in text


def test_a_key_in_an_error_and_its_traceback(written: _Written) -> None:
    try:
        raise TimeoutError(f"timed out for {_late_answer()}")
    except TimeoutError as error:
        logging.getLogger("xknx.core").error("Error in task", exc_info=error)
        written.log.error("failed", "app", error=str(error))
    for text in written.texts():
        assert "timed out for" in text
        assert KEY.hex() not in text


class _Url:
    """The part of the app that loads a product from an address."""

    _start_url_import = KnxGuiApp._start_url_import
    _import_product_files = KnxGuiApp._import_product_files
    _import_product_file = KnxGuiApp._import_product_file
    _skip_product_file = KnxGuiApp._skip_product_file
    _end_product_import = KnxGuiApp._end_product_import
    _show_product_import = KnxGuiApp._show_product_import
    _after_product_import = KnxGuiApp._after_product_import
    _conversion_progress = None
    _parsed_share = 0.5

    def __init__(self, log: LogService) -> None:
        self._log = _Logger(log)
        self._knxprod_result = ""
        self._catalog_service = SimpleNamespace(
            import_knxprod_contents=lambda *_args, **_kwargs: SimpleNamespace(
                products=[], left_out=[], new=set()
            )
        )
        self._project_service = SimpleNamespace(
            refresh_catalog_resolution=lambda rebuild: None
        )

    def _run_bg(self, _text: str, work: Any, **_kwargs: Any) -> None:
        work()


class _Logger:
    def __init__(self, log: LogService) -> None:
        self._log = log

    def __getattr__(self, level: str) -> Any:
        return lambda event, **values: getattr(self._log, level)(event, "app", **values)


@pytest.mark.parametrize("fails", [False, True])
def test_an_address_with_a_password_or_a_token(
    written: _Written, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    def download(url: str, **_kwargs: Any) -> bytes:
        if fails:
            # As http.client does, which takes no user name in an address.
            raise ValueError(f"nonnumeric port: '{SECRET}@files.example'")
        return b"file"

    monkeypatch.setattr(product_import, "_download_bytes", download)
    monkeypatch.setattr(product_import, "_resolve_download_url", lambda url: url)
    app: Any = _Url(written.log)
    app._start_url_import(f"https://me:{SECRET}@files.example/a/p.zip?token={SECRET}")
    for text in written.texts():
        assert "https://files.example/a/p.zip?<redacted>" in text
        assert SECRET not in text


def test_the_address_of_a_public_file_is_logged_as_it_is() -> None:
    for url in ("https://example.com/a/b.zip", "http://example.com", "no address"):
        assert product_import._log_url(url) == url


def test_an_address_without_https_is_logged_without_its_secrets() -> None:
    url = f"user:{SECRET}@example.com/a.zip?token={SECRET}"
    assert product_import._log_url(url) == "example.com/a.zip?<redacted>"
    assert SECRET not in product_import._without_credentials(f"bad port {SECRET}", url)


def test_a_keyring_and_its_passwords(written: _Written, tmp_path: Path) -> None:
    service = KeyringService()
    service.set_logger(_Logger(written.log))  # type: ignore[arg-type]
    path = rings.write_keyring(tmp_path / "house.knxkeys")
    with pytest.raises(KeyringSignatureError) as refused:
        service.load(path, SECRET)
    written.log.error("keyring not loaded", "keyring", error=str(refused.value))
    service.load(path, rings.PASSWORD)
    service.export(tmp_path / "other.knxkeys", SECRET)
    for text in written.texts():
        assert "keyring loaded" in text and "keyring exported" in text
        assert rings.secrets_in(text, SECRET) == []


def test_secrets_within_the_arguments_of_a_tool() -> None:
    shown = mcp_context._redact_args(
        "project_batch",
        {
            "operations": [
                {"op": "rename", "name": "A"},
                {"op": "x", "password": SECRET, "more": {"auth_token": SECRET}},
            ]
        },
    )
    assert shown == {
        "operations": [
            {"op": "rename", "name": "A"},
            {"op": "x", "password": "***", "more": {"auth_token": "***"}},
        ]
    }


def test_an_edit_the_database_refuses(written: _Written, tmp_path: Path) -> None:
    """The text of a database error names the values that were to be stored otherwise."""
    engine = make_engine(url_for(tmp_path / "p.xknx"))
    executor = MainThreadExecutor()

    def store() -> None:
        with engine.begin() as connection:
            connection.execute(
                sqlalchemy.text("INSERT INTO missing VALUES (:key)"), {"key": SECRET}
            )

    executor.submit(store)
    executor.drain()
    engine.dispose()
    for logged in written.texts():
        assert "no such table: missing" in logged and "in store" in logged
        assert SECRET not in logged


def test_a_key_in_stdlib_extra_is_not_logged(written: _Written) -> None:
    logging.getLogger("xknxeditor.download.procedure").debug(
        "unexpected reply", extra={"telegram": _late_answer()}
    )
    for text in written.texts():
        assert "PropertyValueResponse" in text
        assert KEY.hex() not in text
        assert repr(KEY)[2:-1] not in text


def test_web_password_setup_and_sign_in_do_not_leak_the_password(
    written: _Written,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(web_server, "_LOGIN_DELAY", 0.0)
    secret_file = tmp_path / "web-password.txt"
    secret_file.write_text(f"{SECRET}\n", encoding="utf-8")
    assert (
        web.sign_in_password(
            web.WebOptions(host="0.0.0.0", password_file=str(secret_file))
        )
        == SECRET
    )
    monkeypatch.setenv("XKNX_WEB_PASSWORD", SECRET)
    assert web.sign_in_password(web.WebOptions(host="0.0.0.0")) == SECRET

    hub = WebHub(tmp_path / "files", password=SECRET, local_only=False)
    with TestClient(
        hub.app(), base_url="http://editor.lan", follow_redirects=False
    ) as client:
        wrong = client.post("/login", data={"password": f"wrong-{SECRET}"})
        assert wrong.status_code == 401
        assert SECRET not in wrong.text
        right = client.post("/login", data={"password": SECRET})
        assert right.status_code == 303
        assert SECRET not in right.text
        assert all(SECRET not in value for value in right.headers.values())

    written.log.info("web sign-in checked", "app")
    captured = capsys.readouterr()
    assert SECRET not in captured.out and SECRET not in captured.err
    for text in written.texts():
        assert SECRET not in text


def test_mcp_secret_markers_and_tool_specific_secrets_are_redacted() -> None:
    sensitive_fields = (
        "User_PASSWORD",
        "User_TOKEN",
        "User_SECRET",
        "User_CREDENTIAL",
        "User_PASSPHRASE",
        "User_AUTHENTICATION",
    )
    args = dict.fromkeys(sensitive_fields, SECRET)
    args["device_address"] = "1.1.1"
    assert mcp_context._redact_args("any_tool", args) == {
        **dict.fromkeys(sensitive_fields, "***"),
        "device_address": "1.1.1",
    }

    assert mcp_context._redact_args(
        "project_add_device_certificate",
        {"device_address": "1.1.1", "code": SECRET},
    ) == {"device_address": "1.1.1", "code": "***"}
    assert mcp_context._redact_args(
        "catalog_alternative_verify_registration",
        {"verification_code": SECRET},
    ) == {"verification_code": "***"}
    assert mcp_context._redact_args(
        "catalog_set_online_language",
        {"code": "de-DE"},
    ) == {"code": "de-DE"}
