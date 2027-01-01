# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The OAuth helper implements Authorization Code with PKCE over loopback.

All HTTP calls are injected in tests; only the loopback callback listener
itself opens a local socket.
"""

import base64
import hashlib
import io
import json
import threading
import urllib.error
import urllib.parse
import urllib.request

import pytest

from app.remote import oauth
from app.remote.oauth import (
    OAuthEndpoints,
    OAuthError,
    build_authorization_url,
    exchange_code,
    refresh_access_token,
    run_authorization_code_flow,
)


def _endpoints(**overrides):
    values = {
        "authorization_url": "https://accounts.example.test/auth",
        "token_url": "https://oauth.example.test/token",
        "client_id": "client-id",
        "client_secret": "client-secret",
        "scope": "drive.readonly",
        "extra_authorization_params": (
            ("access_type", "offline"),
            ("prompt", "consent"),
        ),
    }
    values.update(overrides)
    return OAuthEndpoints(**values)


class FakeResponse:
    def __init__(self, body=b"", status=200, read_error=None):
        self.body = body
        self.status = status
        self.read_error = read_error
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed = True

    def read(self, size=-1):
        if self.read_error is not None:
            raise self.read_error
        if not isinstance(self.body, bytes):
            self.body = str(self.body).encode("utf-8")
        if size is None or size < 0:
            chunk = self.body
            self.body = b""
            return chunk
        chunk = self.body[:size]
        self.body = self.body[size:]
        return chunk


def test_pkce_challenge_is_the_sha256_of_the_verifier():
    verifier, challenge = oauth._pkce_pair()
    expected = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")

    assert len(verifier) >= 43
    assert challenge == expected
    assert "=" not in challenge


def test_authorization_url_contains_pkce_state_and_provider_parameters():
    url = build_authorization_url(
        _endpoints(),
        "http://127.0.0.1:1234/",
        "state-value",
        "challenge-value",
    )
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)

    assert url.startswith("https://accounts.example.test/auth?")
    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["client-id"]
    assert query["redirect_uri"] == ["http://127.0.0.1:1234/"]
    assert query["state"] == ["state-value"]
    assert query["code_challenge"] == ["challenge-value"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["drive.readonly"]
    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]


def test_authorization_url_appends_with_ampersand_to_existing_query():
    url = build_authorization_url(
        _endpoints(authorization_url="https://example.test/auth?login=1"),
        "http://127.0.0.1:1/",
        "state",
        "challenge",
    )
    assert "?login=1&" in url


def test_authorization_url_requires_a_client_id():
    with pytest.raises(OAuthError, match="client ID"):
        build_authorization_url(
            _endpoints(client_id=""), "http://127.0.0.1:1/", "s", "c"
        )


def test_authorization_url_omits_an_empty_scope():
    url = build_authorization_url(
        _endpoints(scope="", extra_authorization_params=()),
        "http://127.0.0.1:1/",
        "s",
        "c",
    )
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert "scope" not in query


def test_exchange_code_sends_verifier_and_client_secret():
    captured = {}

    def urlopen(request, timeout=None):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse(
            json.dumps({"access_token": "access", "refresh_token": "refresh"})
        )

    payload = exchange_code(
        _endpoints(),
        code="code-value",
        redirect_uri="http://127.0.0.1:1234/",
        code_verifier="verifier-value",
        timeout=5,
        urlopen=urlopen,
    )

    assert payload["access_token"] == "access"
    request = captured["request"]
    assert request.full_url == "https://oauth.example.test/token"
    assert request.get_method() == "POST"
    assert captured["timeout"] == 5
    form = urllib.parse.parse_qs(request.data.decode("utf-8"))
    assert form["grant_type"] == ["authorization_code"]
    assert form["code"] == ["code-value"]
    assert form["redirect_uri"] == ["http://127.0.0.1:1234/"]
    assert form["client_id"] == ["client-id"]
    assert form["code_verifier"] == ["verifier-value"]
    assert form["client_secret"] == ["client-secret"]


def test_exchange_code_omits_an_empty_client_secret():
    captured = {}

    def urlopen(request, timeout=None):
        captured["request"] = request
        return FakeResponse(json.dumps({"access_token": "access"}))

    exchange_code(
        _endpoints(client_secret=""),
        code="code",
        redirect_uri="http://127.0.0.1:1/",
        code_verifier="verifier",
        urlopen=urlopen,
    )

    form = urllib.parse.parse_qs(captured["request"].data.decode("utf-8"))
    assert "client_secret" not in form


def test_refresh_requires_a_refresh_token():
    with pytest.raises(OAuthError, match="refresh token"):
        refresh_access_token(_endpoints(), "", urlopen=lambda *a, **k: FakeResponse())


def test_refresh_sends_refresh_grant_and_optional_secret():
    captured = {}

    def urlopen(request, timeout=None):
        captured["request"] = request
        return FakeResponse(json.dumps({"access_token": "fresh"}))

    payload = refresh_access_token(
        _endpoints(), "stored-refresh", urlopen=urlopen
    )

    assert payload == {"access_token": "fresh"}
    form = urllib.parse.parse_qs(captured["request"].data.decode("utf-8"))
    assert form["grant_type"] == ["refresh_token"]
    assert form["refresh_token"] == ["stored-refresh"]
    assert form["client_id"] == ["client-id"]
    assert form["client_secret"] == ["client-secret"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (json.dumps({"error": "invalid_grant", "error_description": "Expired"}), "Expired"),
        (json.dumps({"error": "invalid_grant"}), "invalid_grant"),
        (b"not-json", "The OAuth server rejected the request (400)."),
    ],
)
def test_http_error_reports_the_server_message(body, message):
    def urlopen(request, timeout=None):
        raw = body if isinstance(body, bytes) else body.encode("utf-8")
        raise urllib.error.HTTPError(
            request.full_url, 400, "Bad Request", {}, io.BytesIO(raw)
        )

    with pytest.raises(OAuthError, match=message.replace("(", "\\(").replace(")", "\\)")):
        refresh_access_token(_endpoints(), "refresh", urlopen=urlopen)


def test_http_error_handles_unreadable_body():
    class BrokenBody(io.BytesIO):
        def read(self, *args, **kwargs):
            raise OSError("broken")

    def urlopen(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 500, "Server Error", {}, BrokenBody()
        )

    with pytest.raises(OAuthError, match="HTTP|OAuth server rejected|500"):
        refresh_access_token(_endpoints(), "refresh", urlopen=urlopen)


def test_network_errors_are_wrapped():
    def url_error(request, timeout=None):
        raise urllib.error.URLError("no route")

    with pytest.raises(OAuthError, match="Could not reach the OAuth server: no route"):
        refresh_access_token(_endpoints(), "refresh", urlopen=url_error)

    def os_error(request, timeout=None):
        raise OSError("offline")

    with pytest.raises(OAuthError, match="Could not reach the OAuth server: offline"):
        refresh_access_token(_endpoints(), "refresh", urlopen=os_error)


def test_response_read_errors_are_wrapped():
    def urlopen(request, timeout=None):
        return FakeResponse(read_error=OSError("connection reset"))

    with pytest.raises(OAuthError, match="Could not read the OAuth response: connection reset"):
        refresh_access_token(_endpoints(), "refresh", urlopen=urlopen)


def test_oversized_token_response_is_rejected():
    def urlopen(request, timeout=None):
        return FakeResponse(b"x" * (oauth.MAX_TOKEN_RESPONSE + 1))

    with pytest.raises(OAuthError, match="oversized"):
        refresh_access_token(_endpoints(), "refresh", urlopen=urlopen)


@pytest.mark.parametrize("body", [b"not json", b"[]", b'"text"'])
def test_invalid_token_payload_is_rejected(body):
    def urlopen(request, timeout=None):
        return FakeResponse(body)

    with pytest.raises(OAuthError, match="invalid response"):
        refresh_access_token(_endpoints(), "refresh", urlopen=urlopen)


def test_missing_access_token_uses_server_error_description():
    def urlopen(request, timeout=None):
        return FakeResponse(
            json.dumps({"error": "bad", "error_description": "Denied scope"})
        )

    with pytest.raises(OAuthError, match="Denied scope"):
        refresh_access_token(_endpoints(), "refresh", urlopen=urlopen)


def test_missing_access_token_without_description_has_a_fallback():
    def urlopen(request, timeout=None):
        return FakeResponse(b"{}")

    with pytest.raises(OAuthError, match="did not return an access token"):
        refresh_access_token(_endpoints(), "refresh", urlopen=urlopen)


def test_authorization_flow_exchanges_the_loopback_code(monkeypatch):
    callback_queries = []
    callback_threads = []
    opened_urls = []
    token_payload = {
        "access_token": "new-access",
        "refresh_token": "new-refresh",
        "expires_in": 3600,
    }

    def opener(url):
        opened_urls.append(url)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        redirect_uri = query["redirect_uri"][0]
        state = query["state"][0]

        def deliver():
            callback = f"{redirect_uri}?code=one-time-code&state={state}"
            try:
                with urllib.request.urlopen(callback, timeout=5) as response:
                    callback_queries.append(
                        (response.status, response.read().decode("utf-8"))
                    )
            except Exception as error:  # pragma: no cover - surfaced below
                callback_queries.append(("error", str(error)))

        thread = threading.Thread(target=deliver, daemon=True)
        thread.start()
        callback_threads.append(thread)
        return True

    def token_urlopen(request, timeout=None):
        form = urllib.parse.parse_qs(request.data.decode("utf-8"))
        assert form["code"] == ["one-time-code"]
        assert form["code_verifier"][0]
        assert form["redirect_uri"][0].startswith("http://127.0.0.1:")
        return FakeResponse(json.dumps(token_payload))

    result = run_authorization_code_flow(
        _endpoints(),
        timeout=5,
        opener=opener,
        urlopen=token_urlopen,
    )

    for thread in callback_threads:
        thread.join(timeout=5)
    assert result == token_payload
    assert len(opened_urls) == 1
    assert callback_queries and callback_queries[0][0] == 200
    assert "Authorization complete" in callback_queries[0][1]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(opened_urls[0]).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["access_type"] == ["offline"]


def test_authorization_flow_reports_rejected_callback_errors(monkeypatch):
    def opener(url):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        redirect_uri = query["redirect_uri"][0]

        def deliver():
            try:
                urllib.request.urlopen(
                    f"{redirect_uri}?error=access_denied&"
                    "error_description=User+denied",
                    timeout=5,
                )
            except Exception:
                pass

        threading.Thread(target=deliver, daemon=True).start()
        return True

    with pytest.raises(OAuthError, match="User denied"):
        run_authorization_code_flow(
            _endpoints(),
            timeout=5,
            opener=opener,
            urlopen=lambda *a, **k: pytest.fail("token request not expected"),
        )


def test_authorization_flow_rejects_a_mismatched_state(monkeypatch):
    def opener(url):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        redirect_uri = query["redirect_uri"][0]

        def deliver():
            try:
                urllib.request.urlopen(
                    f"{redirect_uri}?code=code&state=wrong", timeout=5
                )
            except Exception:
                pass

        threading.Thread(target=deliver, daemon=True).start()
        return True

    with pytest.raises(OAuthError, match="state does not match"):
        run_authorization_code_flow(
            _endpoints(),
            timeout=5,
            opener=opener,
            urlopen=lambda *a, **k: pytest.fail("token request not expected"),
        )


def test_authorization_flow_handles_browser_failures():
    def raising_opener(url):
        raise RuntimeError("no browser")

    with pytest.raises(OAuthError, match="Could not open the browser: no browser"):
        run_authorization_code_flow(_endpoints(), opener=raising_opener)

    with pytest.raises(OAuthError, match="Could not open the browser."):
        run_authorization_code_flow(_endpoints(), opener=lambda url: False)


def test_authorization_flow_honours_pre_set_cancel_event():
    event = threading.Event()
    event.set()
    with pytest.raises(OAuthError, match="cancelled"):
        run_authorization_code_flow(
            _endpoints(), opener=lambda url: True, cancel_event=event
        )


def test_authorization_flow_times_out(monkeypatch):
    times = iter([0.0, 10.0])
    monkeypatch.setattr(oauth.time, "monotonic", lambda: next(times))
    with pytest.raises(OAuthError, match="timed out"):
        run_authorization_code_flow(
            _endpoints(), timeout=1, opener=lambda url: True
        )


def test_revoke_token_posts_the_token_as_a_form_field():
    captured = {}

    def urlopen(request, timeout=None):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse(b"")

    oauth.revoke_token(
        "https://oauth.example.test/revoke",
        "token-to-revoke",
        timeout=12,
        urlopen=urlopen,
    )

    request = captured["request"]
    assert request.full_url == "https://oauth.example.test/revoke"
    assert request.get_method() == "POST"
    assert captured["timeout"] == 12
    form = urllib.parse.parse_qs(request.data.decode("utf-8"))
    assert form == {"token": ["token-to-revoke"]}


def test_revoke_token_requires_a_token():
    with pytest.raises(OAuthError, match="token to revoke is missing"):
        oauth.revoke_token(
            "https://oauth.example.test/revoke", ""
        )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            json.dumps(
                {"error": "invalid_token", "error_description": "Bad token"}
            ),
            "Bad token",
        ),
        (b"not-json", "The OAuth server rejected the request (400)."),
    ],
)
def test_revoke_token_http_errors_report_the_server_message(body, message):
    def urlopen(request, timeout=None):
        raw = body if isinstance(body, bytes) else body.encode("utf-8")
        raise urllib.error.HTTPError(
            request.full_url, 400, "Bad Request", {}, io.BytesIO(raw)
        )

    with pytest.raises(OAuthError) as error_info:
        oauth.revoke_token(
            "https://oauth.example.test/revoke",
            "token",
            urlopen=urlopen,
        )
    assert str(error_info.value) == message


def test_revoke_token_wraps_network_and_read_errors():
    def url_error(request, timeout=None):
        raise urllib.error.URLError("no route")

    with pytest.raises(OAuthError, match="Could not reach the OAuth server: no route"):
        oauth.revoke_token(
            "https://oauth.example.test/revoke",
            "token",
            urlopen=url_error,
        )

    def read_error(request, timeout=None):
        return FakeResponse(read_error=OSError("reset"))

    with pytest.raises(OAuthError, match="Could not read the OAuth response: reset"):
        oauth.revoke_token(
            "https://oauth.example.test/revoke",
            "token",
            urlopen=read_error,
        )
