"""Error surfacing for the MyKnx certificate flow.

The workset flow fails with HTTP 422 when the picked license is not cloud-enabled. That must raise a typed :class:`MyKnxError` carrying the raw server ``detail`` (for logs) and a
concise, actionable ``user_message`` (for the UI), not an opaque ``bytes`` repr.
"""

from __future__ import annotations

import io
import json
import logging
import urllib.error
import urllib.request
import zipfile
from email.message import Message
from functools import partial
from pathlib import Path
from typing import Any, ClassVar
from urllib.response import addinfourl

import pytest

from xknxeditor.proj.core import myknx_cert
from xknxeditor.proj.core.knxproj_export import validation_record
from xknxeditor.proj.core.myknx_cert import (
    MyKnxError,
    MyKnxSession,
    _redact_url,
    _server_detail,
    _type_is_cloud_capable,
)

_CLOUD_422 = (
    b'"Cannot add product to workset:\\nEncryption \\"cloud\\" is not enabled for '
    b'product_type KNX Specifications"'
)


def test_server_detail_unwraps_json_string() -> None:
    assert _server_detail(b'"boom"') == "boom"
    assert _server_detail(b'{"message": "nope"}') == "nope"
    assert _server_detail(b"not json") == "not json"


def test_type_is_cloud_capable_keys_on_the_encryptions_list() -> None:
    """Only product types whose ``encryptions`` contains ``"cloud"`` can sign online (ETS6 and
    cloud-enabled apps); ETS5/older or dongle-only types cannot -- this is the discriminator the
    certificate endpoint enforces (others fail add-product with HTTP 422)."""
    assert (
        _type_is_cloud_capable({"encryptions": ["ets_dongle", "cloud"]}) is True
    )  # ETS6
    assert _type_is_cloud_capable({"encryptions": ["cloud"]}) is True  # ETS app
    assert _type_is_cloud_capable({"encryptions": ["ets_dongle"]}) is False  # ETS5
    assert _type_is_cloud_capable({"encryptions": []}) is False  # account's licenses
    assert _type_is_cloud_capable({}) is False  # missing field
    assert _type_is_cloud_capable(None) is False  # unknown product type


def _fake_post(url: str, body: bytes, headers: dict[str, str], timeout: float):
    if url.endswith("/workset"):
        return 200, {}, b'{"id": "WS1"}'
    if url.endswith("/claim"):
        return 200, {}, b""
    if url.endswith("/product/PROD"):
        return 422, {}, _CLOUD_422
    if url.endswith("/release"):
        return 200, {}, b""
    raise AssertionError(f"unexpected POST {url}")


def test_cloud_disabled_license_raises_actionable_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(myknx_cert, "_post", _fake_post)
    monkeypatch.setattr(myknx_cert, "_get", _fake_get_licenses([{"id": "PROD"}]))
    session = MyKnxSession(access_token="", session_id="S1", next_ot_token="T1")
    with pytest.raises(MyKnxError) as excinfo:
        session.project_certificate("PROD", "deadbeef", "Demo")
    err = excinfo.value
    assert err.status == 422
    assert "KNX Specifications" in err.detail  # raw server text kept for logs
    assert "dongle" in err.user_message.lower()  # points the user at the workaround
    assert "\\n" not in err.user_message  # newlines flattened for a one-line toast


def _fake_get_licenses(licenses: list[dict[str, str]]) -> Any:
    def fake_get(
        url: str, headers: dict[str, str], timeout: float
    ) -> tuple[int, dict[str, str], bytes]:
        assert url.endswith("/product/getAll"), url
        return 200, {}, json.dumps(licenses).encode()

    return fake_get


def _recording_req(
    session: MyKnxSession,
    monkeypatch: pytest.MonkeyPatch,
    licenses: bytes,
    add: tuple[int, bytes] = (200, b""),
) -> list[str]:
    """Answer the session's requests like MyKnx with the license list ``licenses``; record them."""
    calls: list[str] = []

    def fake_req(
        method: str, path: str, body_bytes: bytes | None = None
    ) -> tuple[int, bytes]:
        calls.append(f"{method} {path}")
        if path == "/product/getAll":
            return 200, licenses
        if path == "/workset":
            return 200, b'{"id": "NEW"}'
        if path.endswith("/certificate"):
            return 200, b'"CERT KNX:\\"P-9.certificate\\"\\n"'
        if path == "/workset/NEW/product/PROD":
            return add
        return 200, b""

    monkeypatch.setattr(session, "_req", fake_req)
    return calls


def test_license_in_a_workset_signs_in_that_workset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A license stays in its workset (another installation's, claimed by its session): adding
    it to a new one fails with "Product belongs to another workset which is still active" and a
    claim of its workset with 404, but the certificate is issued in its workset as it is. That
    workset is neither claimed nor released, so the session using it keeps it."""
    session = MyKnxSession(access_token="", session_id="s", next_ot_token="t")
    calls = _recording_req(
        session, monkeypatch, b'[{"id": "OTHER"}, {"id": "PROD", "worksetId": "WS9"}]'
    )

    cert = session.project_certificate("PROD", "hash", "P-9.certificate")

    assert cert.startswith(b'CERT KNX:"P-9.certificate"')
    assert calls == [
        "GET /product/getAll",
        "POST /workset/WS9/product/PROD/certificate",
    ]


def test_license_in_no_workset_gets_a_new_one(monkeypatch: pytest.MonkeyPatch) -> None:
    session = MyKnxSession(access_token="", session_id="s", next_ot_token="t")
    calls = _recording_req(session, monkeypatch, b'[{"id": "PROD", "worksetId": null}]')

    session.project_certificate("PROD", "hash", "P-9.certificate")

    assert calls == [
        "GET /product/getAll",
        "POST /workset",
        "POST /workset/NEW/claim",
        "POST /workset/NEW/product/PROD",
        "POST /workset/NEW/product/PROD/certificate",
        "POST /workset/NEW/release",
    ]


def test_license_in_an_unnamed_other_workset_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = MyKnxSession(access_token="", session_id="s", next_ot_token="t")
    _recording_req(
        session,
        monkeypatch,
        b"{}",
        add=(
            422,
            b'"Cannot add product to workset: session error\\n'
            b'Product belongs to another workset which is still active."',
        ),
    )

    with pytest.raises(MyKnxError) as excinfo:
        session.project_certificate("PROD", "hash", "P-9.certificate")

    message = excinfo.value.user_message
    assert message.startswith("The license is in another workset")
    assert "still active" in message


# --- credentials must never reach the log ---------------------------------------------------


def test_redact_url_drops_the_query() -> None:
    assert (
        _redact_url("https://openapi.knx.org/v1/user/login?username=u&password=p")
        == "https://openapi.knx.org/v1/user/login?<redacted>"
    )
    # No query string -> unchanged, so ordinary endpoints stay readable in the log.
    assert (
        _redact_url("https://openapi.knx.org/v1/product/getAll")
        == "https://openapi.knx.org/v1/product/getAll"
    )


class _FakeResponse:
    status = 200
    headers: ClassVar[dict[str, str]] = {
        "x-session-id": "S1",
        "x-next-ot-token": "T1",
    }

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return b"Login successful"


def test_login_does_not_log_the_password(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The editor captures this logger at DEBUG and can copy the whole log to the clipboard, so a
    logged password would travel straight into a pasted bug report."""

    def _fake_urlopen(req: Any, timeout: float = 0.0) -> _FakeResponse:
        assert (
            "password=hunter2" in req.full_url
        )  # still sent on the wire, as the API requires
        return _FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    with caplog.at_level(logging.DEBUG, logger="xknxeditor.proj.core.myknx_cert"):
        MyKnxSession(access_token="").login("user@example.com", "hunter2")

    captured = "\n".join(r.getMessage() for r in caplog.records)
    assert captured, "expected the request to be logged at DEBUG"
    assert "hunter2" not in captured
    assert "user@example.com" not in captured
    assert "?<redacted>" in captured


def test_the_sign_in_in_the_browser_does_not_log_a_token(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The answers to the OAuth requests hold the tokens of the account."""
    answers = {
        "devicecode": {
            "device_code": "device-secret",
            "user_code": "ABCD",
            "verification_uri": "https://id.example/device",
        },
        "accesstoken": {
            "access_token": 'access-\\"secret',
            "refresh_token": "refresh-secret",
            "id_token": "id-secret",
            "expires_in": 3600,
        },
    }
    sent: list[str] = []

    def _fake_urlopen(req: Any, timeout: float = 0.0) -> _FakeResponse:
        sent.append(req.full_url + (req.data or b"").decode())
        response = _FakeResponse()
        for name, answer in answers.items():
            if req.full_url.endswith(name):
                read = partial(bytes, json.dumps(answer), "utf-8")
                monkeypatch.setattr(response, "read", read)
        return response

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    with caplog.at_level(logging.DEBUG, logger="xknxeditor.proj.core.myknx_cert"):
        MyKnxSession(access_token="").oauth_login(
            "id", "client-secret", lambda _url, _code: None
        )
    # The tokens were used, and the rest of the answers is still in the log.
    assert "device-secret" in sent[1] and "access-" in sent[2]
    assert '"expires_in": 3600' in caplog.text
    assert "secret" not in caplog.text


def test_a_token_cut_off_at_the_end_of_an_answer_is_not_logged() -> None:
    assert (
        myknx_cert._body_preview(b'{"access_token": "abc')
        == '{"access_token": "<redacted>"'
    )
    long = b'{"access_token":"' + b"a" * 5000 + b'"}'
    assert myknx_cert._body_preview(long) == '{"access_token":"<redacted>"}'


def test_the_license_number_and_e_mail_addresses_are_not_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    answer = [
        {
            "id": "product-1",
            "worksetId": "workset-1",
            "licenseNumber": "4711-0815",
            "contact": "jane.o'doe+knx@mail.example.org",
        },
        {"id": "product-2", "licenseNumber": 47110816, "worksetId": None},
    ]

    def _answer(_req: Any, timeout: float = 0.0) -> _FakeResponse:
        response = _FakeResponse()
        monkeypatch.setattr(
            response, "read", partial(bytes, json.dumps(answer), "utf-8")
        )
        return response

    monkeypatch.setattr(urllib.request, "urlopen", _answer)
    session = MyKnxSession(access_token="", session_id="s", next_ot_token="t")
    with caplog.at_level(logging.DEBUG, logger="xknxeditor.proj.core.myknx_cert"):
        # The caller still gets them.
        assert session.products() == answer
    for hidden in ("4711", "jane", "doe", "example.org"):
        assert hidden not in caplog.text
    # The rest is still there to find a problem with.
    for shown in ("product-1", "workset-1", "product-2", '"worksetId": null'):
        assert shown in caplog.text


@pytest.mark.parametrize(
    "answer",
    [
        '"The license of jane.doe@example.org is not cloud enabled"',
        '{"message": "Not cloud enabled (jane.doe@example.org)"}',
        '{"reason": "not cloud enabled", "licenseNumber": "4711-0815"}',
    ],
)
def test_a_refused_license_is_logged_without_its_owner(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, answer: str
) -> None:
    def _refuse(req: Any, timeout: float = 0.0) -> _FakeResponse:
        raise urllib.error.HTTPError(
            req.full_url, 422, "Unprocessable", Message(), io.BytesIO(answer.encode())
        )

    monkeypatch.setattr(urllib.request, "urlopen", _refuse)
    session = MyKnxSession(access_token="", session_id="s", next_ot_token="t")
    with (
        caplog.at_level(logging.DEBUG, logger="xknxeditor.proj.core.myknx_cert"),
        pytest.raises(MyKnxError) as error,
    ):
        session._add_product("workset-1", "product-1")
    with pytest.raises(RuntimeError) as unread:
        session.products()
    for text in (caplog.text, str(error.value), str(unread.value)):
        assert "jane" not in text and "4711" not in text
        assert "cloud enabled" in text
    # Still told apart from other refusals.
    assert "cannot sign projects online" in (error.value.user_message or "")


def test_a_certificate_is_logged_as_it_is() -> None:
    certificate = b'CERT KNX:"P-1.certificate"\n\tID="CloudLicense"\n\tSIGN=AB+/=='
    assert myknx_cert._body_preview(certificate) == certificate.decode()


def test_certificate_name_is_the_certificate_filename() -> None:
    """projectName is `{pid}.certificate`; the server echoes it into the CERT header."""
    assert myknx_cert.certificate_name("P-0532") == "P-0532.certificate"


def test_project_hash_is_the_folder_signature_verbatim() -> None:
    """projectHash is the base64 folder signature sent unchanged (server hashes it), not sha256."""
    sig = "I0PYKDTsrx1/P+3BbLnQScy5DmGulsdXzB23mVKjYcdq"
    assert myknx_cert.project_hash(sig.encode("utf-8")) == sig
    # a UTF-8 BOM (as written into the .signature file) is stripped.
    assert myknx_cert.project_hash(b"\xef\xbb\xbf" + sig.encode("utf-8")) == sig


def test_normalize_certificate_produces_crlf_form() -> None:
    """The API returns LF text; archives store CRLF with exactly one trailing CRLF."""
    out = myknx_cert.normalize_certificate(
        'CERT KNX:"P-1.certificate"\n\tID="CloudLicense"\n\tSIGN=AB\n'
    )
    assert out == b'CERT KNX:"P-1.certificate"\r\n\tID="CloudLicense"\r\n\tSIGN=AB\r\n'
    # idempotent: already-CRLF input must not gain \r\r\n
    assert myknx_cert.normalize_certificate(out.decode("utf-8")) == out


def test_normalize_certificate_collapses_trailing_blank_lines() -> None:
    assert myknx_cert.normalize_certificate("CERT\n\n\n") == b"CERT\r\n"


def test_certificate_response_bare_json_string_is_unescaped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The endpoint returns a bare JSON *string*; returning it verbatim wrote the escaping into
    {pid}.certificate (file starting with a quote, literal \\n), which is rejected."""
    body = (
        b'"CERT KNX:\\"P-9.certificate\\"\\n\\tID=\\"CloudLicense\\"\\n\\tSIGN=FF\\n"'
    )

    session = MyKnxSession(access_token="", session_id="s", next_ot_token="t")
    calls: list[str] = []

    def fake_req(
        method: str, path: str, body_bytes: bytes | None = None
    ) -> tuple[int, bytes]:
        calls.append(path)
        if path.endswith("/certificate"):
            return 200, body
        if path == "/workset":
            return 200, b'{"id": "WS1"}'
        return 200, b"{}"

    monkeypatch.setattr(session, "_req", fake_req)
    cert = session.project_certificate("PROD", "hash", "P-9.certificate")

    assert cert == (
        b'CERT KNX:"P-9.certificate"\r\n\tID="CloudLicense"\r\n\tSIGN=FF\r\n'
    )
    assert not cert.startswith(b'"')
    assert b"\\n" not in cert


def _http(
    monkeypatch: pytest.MonkeyPatch,
    *steps: tuple[str, int, bytes],
) -> list[urllib.request.Request]:
    """Script the wire responses and check the token even on requests after an HTTP error."""
    requests: list[urllib.request.Request] = []

    def urlopen(req: urllib.request.Request, timeout: float) -> addinfourl:
        index = len(requests)
        expected, status, body = steps[index]
        requests.append(req)
        path = req.full_url.removeprefix(myknx_cert.API_BASE).partition("?")[0]
        assert f"{req.get_method()} {path}" == expected
        if index:
            assert req.get_header("X-session-id") == "session"
            assert req.get_header("X-ot-token") == f"token-{index}"
        headers = Message()
        if path == "/user/login":
            headers["X-Session-ID"] = "session"
        headers["X-Next-OT-Token"] = f"token-{index + 1}"
        if status >= 400:
            raise urllib.error.HTTPError(
                req.full_url,
                status,
                "Unauthorized" if status == 401 else "Error",
                headers,
                io.BytesIO(body),
            )
        return addinfourl(io.BytesIO(body), headers, req.full_url, status)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return requests


_LOGIN = ("POST /user/login", 200, b"")
_PRODUCTS = ("GET /product/getAll", 200, b"[]")
_CREATE = ("POST /workset", 201, b'{"id":"new"}')
_CLAIM = ("POST /workset/new/claim", 204, b"")
_ADD = ("POST /workset/new/product/7", 204, b"")
_CERT = "POST /workset/new/product/7/certificate"
_ISSUE = (_CERT, 200, b"CERT KNX:")
_RELEASE = ("POST /workset/new/release", 204, b"")


def _obtain() -> bytes:
    return myknx_cert.obtain_certificate(
        "test@example.invalid", "dummy", "7", b"\xef\xbb\xbfYWJj", "P-7.certificate"
    )


def test_new_workset_rotates_tokens_through_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = _http(
        monkeypatch,
        _LOGIN,
        _PRODUCTS,
        _CREATE,
        _CLAIM,
        _ADD,
        (_CERT, 200, b'{"certificate":"CERT KNX:\\nline"}'),
        _RELEASE,
    )
    assert _obtain() == b"CERT KNX:\r\nline\r\n"
    assert len(requests) == 7
    assert requests[5].get_header("Content-type") == "application/json"
    assert json.loads(requests[5].data or b"") == {
        "projectHash": "YWJj",
        "projectName": "P-7.certificate",
    }


def test_existing_workset_needs_only_certificate_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _http(
        monkeypatch,
        _LOGIN,
        (
            "GET /product/getAll",
            200,
            b'[{"id":6,"worksetId":"other"},{"id":7,"worksetId":"held"}]',
        ),
        ("POST /workset/held/product/7/certificate", 200, b'"CERT KNX:"'),
    )
    assert _obtain() == b"CERT KNX:\r\n"


@pytest.mark.parametrize(
    ("body", "detail"),
    [(b"", "Unauthorized"), (b'{"message":"Invalid login"}', "Invalid login")],
)
def test_login_unauthorized(
    monkeypatch: pytest.MonkeyPatch, body: bytes, detail: str
) -> None:
    _http(monkeypatch, ("POST /user/login", 401, body))
    with pytest.raises(MyKnxError) as caught:
        _obtain()
    assert caught.value.status == 401
    assert caught.value.detail == detail
    assert "check your username" in caught.value.user_message


def test_login_without_session_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *args, **kwargs: addinfourl(io.BytesIO(), Message(), "", 200),
    )
    with pytest.raises(MyKnxError, match="login returned no x-session-id"):
        _obtain()


@pytest.mark.parametrize(
    ("stage", "status", "body", "message"),
    [
        (_CREATE, 503, b"Unavailable", "create workset failed: HTTP 503: Unavailable"),
        (
            _CLAIM,
            409,
            b'{"detail":"Busy"}',
            "did not hand over the new workset (HTTP 409) (MyKnx: Busy)",
        ),
        (_ADD, 422, _CLOUD_422, "Pick a cloud-enabled ETS license"),
        (_ADD, 403, b'{"error":"Expired"}', "rejected the license (HTTP 403): Expired"),
        (
            _ISSUE,
            500,
            b'"Try\\nagain"',
            "did not issue the certificate (HTTP 500) (MyKnx: Try again)",
        ),
    ],
)
def test_workset_error_and_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    stage: tuple[str, int, bytes],
    status: int,
    body: bytes,
    message: str,
) -> None:
    steps = [_CREATE, _CLAIM, _ADD, _ISSUE]
    failed = (stage[0], status, body)
    cleanup = [_RELEASE] if stage != _CREATE else []
    expected = [_LOGIN, _PRODUCTS, *steps[: steps.index(stage)], failed, *cleanup]
    requests = _http(monkeypatch, *expected)
    with pytest.raises(MyKnxError) as caught:
        _obtain()
    assert caught.value.status == status
    assert message in caught.value.user_message
    assert len(requests) == len(expected)


@pytest.mark.parametrize("status", [200, 503])
def test_unreadable_products_falls_back_to_new_workset(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    _http(
        monkeypatch,
        _LOGIN,
        ("GET /product/getAll", status, b"not JSON"),
        _CREATE,
        _CLAIM,
        _ADD,
        _ISSUE,
        _RELEASE,
    )
    assert _obtain() == b"CERT KNX:\r\n"


@pytest.mark.parametrize("wrapped", [False, True])
def test_certificate_with_leading_bom_and_whitespace(
    monkeypatch: pytest.MonkeyPatch, wrapped: bool
) -> None:
    text = '\ufeff \t\r\nCERT KNX:"P-7.certificate"'
    body = json.dumps({"file": text} if wrapped else text).encode()
    _http(
        monkeypatch,
        _LOGIN,
        _PRODUCTS,
        _CREATE,
        _CLAIM,
        _ADD,
        (_CERT, 200, body),
        _RELEASE,
    )
    assert _obtain() == b'CERT KNX:"P-7.certificate"\r\n'


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        (b"<html>Error</html>", "<html>Error</html>"),
        (b"CERT KNX:\xff", "CERT KNX:\ufffd"),
        (b"", ""),
        (b'"unfinished', '"unfinished'),
        (b'{"certificate":', '{"certificate":'),
        (b'{"error":"missing"}', "missing"),
        (b'{"file":42}', '{"file":42}'),
        (b'"  "', "  "),
        pytest.param(b"x" * 2100, "x" * 2000, id="truncated"),
    ],
)
def test_malformed_certificate_is_rejected_before_export(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    body: bytes,
    detail: str,
) -> None:
    requests = _http(
        monkeypatch,
        _LOGIN,
        _PRODUCTS,
        _CREATE,
        _CLAIM,
        _ADD,
        (_CERT, 200, body),
        _RELEASE,
    )
    with pytest.raises(MyKnxError, match="invalid certificate response") as caught:
        _obtain()
    assert requests[-1].full_url.endswith("/release")
    assert caught.value.status == 200
    assert caught.value.detail == detail
    assert caught.value.user_message == (
        "MyKnx did not return a project certificate. Try again, or export without a certificate."
    )
    assert (
        myknx_cert.__name__,
        logging.ERROR,
        f"invalid certificate response: HTTP 200: {detail}",
    ) in caplog.record_tuples


def _archive(path: Path, members: dict[str, tuple[bytes, int]]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, (data, compression) in members.items():
            archive.writestr(name, data, compress_type=compression)
    return path


@pytest.mark.parametrize("pid", ["P-02DF", "P-CERT"])
def test_the_project_signature_is_read_after_manufacturer_ones(
    tmp_path: Path, pid: str
) -> None:
    """Archives often list the manufacturer folders' signatures before the project's."""
    export = _archive(
        tmp_path / "house.knxproj",
        {
            "M-0006.signature": (b"manufacturer", zipfile.ZIP_DEFLATED),
            "M-0083.signature": (b"other manufacturer", zipfile.ZIP_DEFLATED),
            f"{pid}.signature": (b"project", zipfile.ZIP_DEFLATED),
        },
    )
    assert myknx_cert.read_folder_signature(export) == (pid, b"project")


@pytest.mark.parametrize(
    "signatures",
    [["M-0006.signature"], ["P-0001.signature", "P-0002.signature"]],
    ids=["none", "two"],
)
def test_a_signature_needs_exactly_one_project_folder(
    tmp_path: Path, signatures: list[str]
) -> None:
    export = _archive(
        tmp_path / "house.knxproj",
        {name: (b"signature", zipfile.ZIP_DEFLATED) for name in signatures},
    )
    with pytest.raises(RuntimeError, match="exactly one is needed"):
        myknx_cert.read_folder_signature(export)


def test_an_exported_archive_is_certified_for_its_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export = _archive(
        tmp_path / "house.knxproj",
        {
            "M-0006.signature": (b"manufacturer", zipfile.ZIP_DEFLATED),
            "M-0006/M-0006_A-0001.xml": (b"<KNX />", zipfile.ZIP_DEFLATED),
            "P-02DF.zip": (b"encrypted project", zipfile.ZIP_STORED),
            "P-02DF.signature": (b"project", zipfile.ZIP_DEFLATED),
        },
    )
    requests: list[tuple[bytes, str]] = []

    def certificate(
        username: str,
        password: str,
        product_id: str,
        folder_signature: bytes,
        project_name: str,
    ) -> bytes:
        requests.append((folder_signature, project_name))
        return b"certificate"

    monkeypatch.setattr(myknx_cert, "obtain_certificate", certificate)
    myknx_cert.sign_exported_knxproj(export, "user", "secret", "product")

    assert requests == [(b"project", "P-02DF.certificate")]
    with zipfile.ZipFile(export) as archive:
        names = archive.namelist()
        assert archive.read("P-02DF.certificate") == b"certificate"
        assert not any(
            name.startswith("M-") and name.endswith(".certificate") for name in names
        )
        assert archive.read(".validation") == validation_record(
            b"certificate", b"project"
        )
        assert archive.getinfo("P-02DF.zip").compress_type == zipfile.ZIP_STORED
        assert (
            archive.getinfo("M-0006/M-0006_A-0001.xml").compress_type
            == zipfile.ZIP_DEFLATED
        )
        assert archive.read("P-02DF.zip") == b"encrypted project"
