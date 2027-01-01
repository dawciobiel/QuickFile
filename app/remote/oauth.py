# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Small OAuth 2.0 helper for remote file system plugins.

The flow is Authorization Code with PKCE and a loopback redirect, which is the
recommended flow for native desktop applications: the browser redirects back to
an ephemeral ``http://127.0.0.1:<port>/`` listener owned by this process. No
client secret is required for the PKCE exchange itself, but providers such as
Google also accept the app's client secret in the token request.

Only the standard library is used so bundled plugins do not need an extra
dependency. The module is deliberately provider-agnostic; the Google Drive
plugin supplies its endpoints and scopes.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer

from app.translation_manager import translation_manager

DEFAULT_TIMEOUT = 300
TOKEN_TIMEOUT = 30
MAX_TOKEN_RESPONSE = 256 * 1024


class OAuthError(RuntimeError):
    """The authorization flow failed or was cancelled."""


@dataclass(frozen=True)
class OAuthEndpoints:
    """Provider endpoints and client registration for one OAuth app."""

    authorization_url: str
    token_url: str
    client_id: str
    client_secret: str = ""
    scope: str = ""
    extra_authorization_params: tuple[tuple[str, str], ...] = field(
        default_factory=tuple
    )


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = (
        base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    )
    return verifier, challenge


def build_authorization_url(
    endpoints: OAuthEndpoints,
    redirect_uri: str,
    state: str,
    code_challenge: str,
) -> str:
    """Builds the browser URL for the authorization request."""
    if not endpoints.client_id:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "The OAuth client ID is not configured."
            )
        )
    params = [
        ("response_type", "code"),
        ("client_id", endpoints.client_id),
        ("redirect_uri", redirect_uri),
        ("state", state),
        ("code_challenge", code_challenge),
        ("code_challenge_method", "S256"),
    ]
    if endpoints.scope:
        params.append(("scope", endpoints.scope))
    params.extend(endpoints.extra_authorization_params)
    query = urllib.parse.urlencode(params)
    separator = "&" if "?" in endpoints.authorization_url else "?"
    return f"{endpoints.authorization_url}{separator}{query}"


def _error_message(body: str, fallback: str) -> str:
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        description = payload.get("error_description") or payload.get(
            "error"
        )
        if isinstance(description, str) and description:
            return description
    return fallback


def _post_token_request(
    endpoints: OAuthEndpoints,
    data: dict,
    *,
    timeout: int = TOKEN_TIMEOUT,
    urlopen=None,
) -> dict:
    body = urllib.parse.urlencode(data).encode("utf-8")
    request = urllib.request.Request(
        endpoints.token_url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    opener = urlopen or urllib.request.urlopen
    try:
        response = opener(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        try:
            raw = error.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - report the HTTP error below
            raw = ""
        fallback = translation_manager.translate(
            "OAuth", "The OAuth server rejected the request ({code})."
        ).format(code=error.code)
        message = _error_message(raw, fallback)
        raise OAuthError(message) from error
    except urllib.error.URLError as error:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "Could not reach the OAuth server: {error}"
            ).format(error=error.reason)
        ) from error
    except OSError as error:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "Could not reach the OAuth server: {error}"
            ).format(error=error)
        ) from error

    try:
        with response:
            raw = response.read(MAX_TOKEN_RESPONSE + 1)
    except OSError as error:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "Could not read the OAuth response: {error}"
            ).format(error=error)
        ) from error
    if len(raw) > MAX_TOKEN_RESPONSE:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "The OAuth server returned an oversized response."
            )
        )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "The OAuth server returned an invalid response."
            )
        ) from error
    if not isinstance(payload, dict):
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "The OAuth server returned an invalid response."
            )
        )
    if not isinstance(payload.get("access_token"), str) or not payload["access_token"]:
        description = payload.get("error_description") or payload.get("error")
        if not isinstance(description, str) or not description:
            description = translation_manager.translate(
                "OAuth", "The OAuth server did not return an access token."
            )
        raise OAuthError(description)
    return payload


def exchange_code(
    endpoints: OAuthEndpoints,
    *,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    timeout: int = TOKEN_TIMEOUT,
    urlopen=None,
) -> dict:
    """Exchanges an authorization code for access and refresh tokens."""
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": endpoints.client_id,
        "code_verifier": code_verifier,
    }
    if endpoints.client_secret:
        data["client_secret"] = endpoints.client_secret
    return _post_token_request(
        endpoints, data, timeout=timeout, urlopen=urlopen
    )


def refresh_access_token(
    endpoints: OAuthEndpoints,
    refresh_token: str,
    *,
    timeout: int = TOKEN_TIMEOUT,
    urlopen=None,
) -> dict:
    """Uses a refresh token to obtain a fresh access token."""
    if not refresh_token:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "The OAuth refresh token is missing."
            )
        )
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": endpoints.client_id,
    }
    if endpoints.client_secret:
        data["client_secret"] = endpoints.client_secret
    return _post_token_request(
        endpoints, data, timeout=timeout, urlopen=urlopen
    )


def revoke_token(
    url: str,
    token: str,
    *,
    timeout: int = TOKEN_TIMEOUT,
    urlopen=None,
) -> None:
    """Revokes an access or refresh token through an RFC 7009 endpoint.

    Google and other providers accept a form-encoded ``token`` parameter and
    answer with an empty ``200 OK`` response. Failures are reported as
    :class:`OAuthError`; callers decide whether revocation is best-effort.
    """
    if not token:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "The OAuth token to revoke is missing."
            )
        )
    body = urllib.parse.urlencode({"token": token}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    opener = urlopen or urllib.request.urlopen
    try:
        response = opener(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        try:
            raw = error.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - report the HTTP error below
            raw = ""
        fallback = translation_manager.translate(
            "OAuth", "The OAuth server rejected the request ({code})."
        ).format(code=error.code)
        raise OAuthError(_error_message(raw, fallback)) from error
    except urllib.error.URLError as error:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "Could not reach the OAuth server: {error}"
            ).format(error=error.reason)
        ) from error
    except OSError as error:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "Could not reach the OAuth server: {error}"
            ).format(error=error)
        ) from error
    try:
        with response:
            response.read(MAX_TOKEN_RESPONSE + 1)
    except OSError as error:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "Could not read the OAuth response: {error}"
            ).format(error=error)
        ) from error


class _CallbackServer(HTTPServer):
    allow_reuse_address = True

    def __init__(self, address, handler):
        super().__init__(address, handler)
        self.result: dict[str, str] | None = None


class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path not in ("/", "/callback"):
            self.send_response(404)
            self.end_headers()
            return
        params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        result = {
            key: values[0] if values else ""
            for key, values in params.items()
        }
        if "code" not in result and "error" not in result:
            self.send_response(400)
            self.end_headers()
            return
        self.server.result = result
        body = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            "<title>QuickFile</title></head><body>"
            "<p>Authorization complete. You can close this window.</p>"
            "</body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        pass


def run_authorization_code_flow(
    endpoints: OAuthEndpoints,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    cancel_event: threading.Event | None = None,
    opener=None,
    urlopen=None,
) -> dict:
    """Runs the Authorization Code + PKCE flow and returns the token payload.

    The loopback listener is bound to an ephemeral port on ``127.0.0.1`` and
    handles one callback request. ``opener`` defaults to ``webbrowser.open``
    and ``urlopen`` defaults to ``urllib.request.urlopen``; tests inject both
    instead of touching the network or the browser.
    """
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(32)
    server = _CallbackServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/"
    url = build_authorization_url(
        endpoints, redirect_uri, state, challenge
    )
    open_browser = opener or webbrowser.open

    try:
        try:
            opened = open_browser(url)
        except Exception as error:  # noqa: BLE001 - report browser failure
            raise OAuthError(
                translation_manager.translate(
                    "OAuth", "Could not open the browser: {error}"
                ).format(error=error)
            ) from error
        if opened is False:
            raise OAuthError(
                translation_manager.translate(
                    "OAuth", "Could not open the browser."
                )
            )

        deadline = time.monotonic() + max(1, timeout)
        server.timeout = 0.25
        while server.result is None:
            if cancel_event is not None and cancel_event.is_set():
                raise OAuthError(
                    translation_manager.translate(
                        "OAuth", "Authorization was cancelled."
                    )
                )
            if time.monotonic() >= deadline:
                raise OAuthError(
                    translation_manager.translate(
                        "OAuth", "Authorization timed out."
                    )
                )
            server.handle_request()

        result = server.result
    finally:
        server.server_close()

    if "error" in result:
        raise OAuthError(
            result.get("error_description")
            or result.get("error")
            or translation_manager.translate(
                "OAuth", "Authorization was denied."
            )
        )
    if result.get("state") != state:
        raise OAuthError(
            translation_manager.translate(
                "OAuth", "The OAuth state does not match the request."
            )
        )
    code = result.get("code")
    if not code:
        raise OAuthError(
            translation_manager.translate(
                "OAuth",
                "The OAuth callback did not include an authorization code.",
            )
        )

    return exchange_code(
        endpoints,
        code=code,
        redirect_uri=redirect_uri,
        code_verifier=verifier,
        urlopen=urlopen,
    )
