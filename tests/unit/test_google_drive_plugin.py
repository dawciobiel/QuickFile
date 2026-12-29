# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The bundled Google Drive plugin lists and downloads files over REST.

HTTP and OAuth calls are fully injected; no test touches the network.
"""

import importlib.util
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteFileSystemError,
    RemoteTransferCancelled,
)
from app.remote.oauth import OAuthEndpoints, OAuthError
from tests.plugin_helpers import get_latest_plugin_path


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def plugin_dir():
    return get_latest_plugin_path("org.quickfile", "google_drive")


@pytest.fixture(scope="module")
def provider_module(plugin_dir):
    return _load_module(
        "quickfile_gdrive_provider",
        os.path.join(plugin_dir, "gdrive_provider.py"),
    )


@pytest.fixture(scope="module")
def plugin_module(plugin_dir, provider_module):
    sys.path.insert(0, plugin_dir)
    try:
        module = _load_module(
            "quickfile_gdrive_plugin",
            os.path.join(plugin_dir, "plugin.py"),
        )
    finally:
        sys.path.remove(plugin_dir)
        sys.modules.pop("gdrive_provider", None)
    return module


class FakeResponse:
    def __init__(self, body=b"", status=200, read_error=None):
        self.body = body.encode("utf-8") if isinstance(body, str) else body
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
        if size is None or size < 0:
            chunk = self.body
            self.body = b""
            return chunk
        chunk = self.body[:size]
        self.body = self.body[size:]
        return chunk


def _json_response(payload, status=200):
    return FakeResponse(json.dumps(payload).encode("utf-8"), status=status)


class Transport:
    """Fake urllib opener that records requests and dispatches by URL."""

    def __init__(self, handler):
        self.handler = handler
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        result = self.handler(request)
        if isinstance(result, BaseException):
            raise result
        return result


def _credential(**overrides):
    data = {
        "access_token": "access-token",
        "refresh_token": "refresh-token",
        "expires_at": time.time() + 3600,
    }
    data.update(overrides)
    return json.dumps(data)


def _provider(provider_module, transport, password=None, **kwargs):
    return provider_module.GoogleDriveFileSystem(
        {"name": "Drive", "protocol": "gdrive"},
        _credential() if password is None else password,
        client_id=kwargs.pop("client_id", "client-id"),
        client_secret=kwargs.pop("client_secret", "client-secret"),
        urlopen=transport,
        **kwargs,
    )


def _query(request):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(request.full_url).query)


def _form(request):
    return urllib.parse.parse_qs(request.data.decode("utf-8"))


def _headers(request):
    return {key: value for key, value in request.header_items()}


def test_metadata_and_plugin_contract(plugin_dir, plugin_module):
    with open(os.path.join(plugin_dir, "metadata.json"), encoding="utf-8") as handle:
        metadata = json.load(handle)
    plugin = plugin_module.GoogleDrivePlugin()

    assert metadata["id"] == "org.quickfile.google_drive"
    assert metadata["type"] == "remote_filesystem"
    assert metadata["schemes"] == ["gdrive"]
    assert metadata["sandboxed"] is False
    assert set(metadata["settings"]["schema"]) == {"client_id", "client_secret"}
    assert metadata["settings"]["schema"]["client_secret"]["secret"] is True
    assert plugin.get_name() == "Google Drive"
    assert plugin.get_schemes() == ["gdrive"]
    assert plugin.get_auth_mode("gdrive") == "oauth"
    assert plugin.get_auth_mode("ftp") == "password"


def test_the_plugin_does_not_persist_its_client_secret(plugin_module):
    plugin = plugin_module.GoogleDrivePlugin()
    plugin.configure(
        {"client_id": "public-id", "client_secret": "top-secret"}
    )
    assert plugin._client_options() == ("public-id", "top-secret")

    plugin.configure({"client_id": "public-id"})
    assert plugin._client_options() == ("public-id", "")


def test_plugin_authorize_runs_pkce_flow_and_returns_credential(
    plugin_module, monkeypatch
):
    captured = {}
    plugin = plugin_module.GoogleDrivePlugin()
    plugin.configure(
        {"client_id": "public-id", "client_secret": "top-secret"}
    )
    cancel_event = object()

    def fake_flow(endpoints, cancel_event=None):
        captured["endpoints"] = endpoints
        captured["cancel_event"] = cancel_event
        return {
            "access_token": "access",
            "refresh_token": "refresh",
            "token_type": "Bearer",
            "scope": "scope-a",
            "expires_in": 120,
        }

    monkeypatch.setattr(
        plugin_module, "run_authorization_code_flow", fake_flow
    )
    before = time.time()
    raw = plugin.authorize(
        {"name": "Drive", "protocol": "gdrive"}, cancel_event=cancel_event
    )
    credential = json.loads(raw)

    endpoints = captured["endpoints"]
    assert isinstance(endpoints, OAuthEndpoints)
    assert endpoints.client_id == "public-id"
    assert endpoints.client_secret == "top-secret"
    assert endpoints.scope == "https://www.googleapis.com/auth/drive.readonly"
    assert endpoints.extra_authorization_params == (
        ("access_type", "offline"),
        ("prompt", "consent"),
        ("include_granted_scopes", "true"),
    )
    assert endpoints.authorization_url.startswith(
        "https://accounts.google.com/"
    )
    assert endpoints.token_url == "https://oauth2.googleapis.com/token"
    assert captured["cancel_event"] is cancel_event
    assert credential["access_token"] == "access"
    assert credential["refresh_token"] == "refresh"
    assert credential["token_type"] == "Bearer"
    assert credential["scope"] == "scope-a"
    assert credential["obtained_at"] >= int(before)
    assert credential["expires_at"] >= before + 120


def test_plugin_authorize_requires_a_client_id(plugin_module):
    plugin = plugin_module.GoogleDrivePlugin()
    plugin.configure({})

    with pytest.raises(RemoteFileSystemError, match="client ID"):
        plugin.authorize({"name": "Drive", "protocol": "gdrive"})


def test_plugin_authorize_wraps_oauth_errors(plugin_module, monkeypatch):
    plugin = plugin_module.GoogleDrivePlugin()
    plugin.configure({"client_id": "public-id"})

    def fake_flow(endpoints, cancel_event=None):
        raise OAuthError("denied")

    monkeypatch.setattr(
        plugin_module, "run_authorization_code_flow", fake_flow
    )
    with pytest.raises(RemoteFileSystemError, match="denied"):
        plugin.authorize({"name": "Drive", "protocol": "gdrive"})


def test_plugin_creates_filesystem_with_configured_client_options(plugin_module):
    plugin = plugin_module.GoogleDrivePlugin()
    plugin.configure(
        {"client_id": "public-id", "client_secret": "top-secret"}
    )

    filesystem = plugin.create_filesystem(
        {"name": "Drive", "protocol": "gdrive"}, _credential()
    )

    assert filesystem._client_id == "public-id"
    assert filesystem._client_secret == "top-secret"
    assert filesystem._credential["access_token"] == "access-token"


@pytest.mark.parametrize(
    "credential",
    [
        "",
        "not-json",
        "[]",
        json.dumps({}),
        json.dumps({"access_token": "", "refresh_token": ""}),
    ],
)
def test_invalid_stored_credentials_require_authorization(
    provider_module, credential
):
    transport = Transport(lambda request: pytest.fail("no request expected"))
    with pytest.raises(RemoteAuthenticationError):
        provider_module.GoogleDriveFileSystem(
            {"name": "Drive", "protocol": "gdrive"},
            credential,
            client_id="client-id",
            urlopen=transport,
        )


def test_listdir_paginates_sorts_and_maps_entries(provider_module):
    def handler(request):
        query = _query(request)
        assert _headers(request)["Authorization"] == "Bearer access-token"
        assert query["q"] == ["'root' in parents and trashed = false"]
        assert query["supportsAllDrives"] == ["true"]
        assert query["includeItemsFromAllDrives"] == ["true"]
        assert query["pageSize"] == ["1000"]
        if query.get("pageToken") == ["page-2"]:
            return _json_response(
                {
                    "files": [
                        {
                            "id": "file-2",
                            "name": "alpha.txt",
                            "mimeType": "text/plain",
                        }
                    ]
                }
            )
        return _json_response(
            {
                "files": [
                    {
                        "id": "folder",
                        "name": "Docs",
                        "mimeType": "application/vnd.google-apps.folder",
                    },
                    {
                        "id": "file-1",
                        "name": "readme.txt",
                        "mimeType": "text/plain",
                        "size": "12",
                        "modifiedTime": "2026-01-02T03:04:05Z",
                    },
                    {"id": "bad1", "name": "."},
                    {"id": "bad2", "name": ".."},
                    {"id": "bad3", "name": "a/b"},
                    {"id": "bad4", "name": "a\\b"},
                    {"id": "bad5", "name": ""},
                    "not-a-dict",
                ],
                "nextPageToken": "page-2",
            }
        )

    provider = _provider(provider_module, Transport(handler))
    entries = provider.listdir("/")

    assert [entry.name for entry in entries] == ["Docs", "alpha.txt", "readme.txt"]
    assert entries[0].is_dir is True
    assert entries[0].size == 0
    assert entries[1].is_dir is False
    assert entries[2].size == 12
    assert entries[2].path == "/readme.txt"
    assert entries[2].modified_epoch > 0
    assert entries[2].modified


def test_listdir_rejects_a_repeated_page_token(provider_module):
    def handler(request):
        return _json_response({"files": [], "nextPageToken": "again"})

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(RemoteFileSystemError, match="repeated page token"):
        provider.listdir("/")


def test_listdir_rejects_an_invalid_file_list(provider_module):
    provider = _provider(
        provider_module, Transport(lambda request: _json_response({"files": "bad"}))
    )
    with pytest.raises(RemoteFileSystemError, match="invalid file list"):
        provider.listdir("/")


def test_nested_path_resolution_queries_folders_and_caches(provider_module):
    calls = []

    def handler(request):
        query = _query(request)[ "q"][0] if "q" in _query(request) else ""
        calls.append(query)
        if "folder-docs" in query and "mimeType" in query and "name = 'Sub'" in query:
            return _json_response({"files": [{"id": "folder-sub"}]})
        if "name = 'Docs'" in query and "mimeType" in query:
            return _json_response({"files": [{"id": "folder-docs"}]})
        if "'folder-sub' in parents" in query:
            return _json_response({"files": []})
        raise AssertionError(query)

    provider = _provider(provider_module, Transport(handler))
    provider.listdir("/Docs/Sub")
    provider.listdir("/Docs/Sub")

    assert sum("name = 'Docs'" in query for query in calls) == 1
    assert sum("name = 'Sub'" in query for query in calls) == 1
    assert sum("'folder-sub' in parents" in query for query in calls) == 2

    provider.close()
    provider.listdir("/Docs/Sub")
    assert sum("name = 'Docs'" in query for query in calls) == 2


def test_missing_folder_and_file_are_reported(provider_module):
    def handler(request):
        return _json_response({"files": []})

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(RemoteFileSystemError, match="folder not found"):
        provider.listdir("/Missing")

    query_handler = Transport(
        lambda request: _json_response({"files": [{"id": "folder-id"}]})
        if "mimeType" in _query(request).get("q", [""])[0]
        else _json_response({"files": []})
    )
    provider = _provider(provider_module, query_handler)
    with pytest.raises(RemoteFileSystemError, match="file not found"):
        provider.download_stream("/folder/missing.txt", io.BytesIO())

    folder_file = Transport(
        lambda request: _json_response(
            {"files": [{"id": "folder-id", "mimeType": "application/vnd.google-apps.folder"}]}
        )
    )
    provider = _provider(provider_module, folder_file)
    with pytest.raises(RemoteFileSystemError, match="item is a folder"):
        provider.download_stream("/folder", io.BytesIO())

    provider = _provider(provider_module, Transport(lambda request: pytest.fail("no request")))
    with pytest.raises(RemoteFileSystemError, match="root folder"):
        provider.download_stream("/", io.BytesIO())


def test_query_values_escape_quotes_and_backslashes(provider_module):
    provider_module_time = provider_module
    assert provider_module_time._escape_query("a'b\\c") == "a\\'b\\\\c"


def test_existing_token_is_used_until_it_expires(provider_module):
    calls = []
    provider = _provider(
        provider_module,
        Transport(
            lambda request: calls.append(request)
            or _json_response({"files": []})
        ),
        password=_credential(expires_at=time.time() + 300),
    )
    provider.listdir("/")
    provider.listdir("/")

    assert len(calls) == 2
    assert all(
        _headers(request)["Authorization"] == "Bearer access-token"
        for request in calls
    )


def test_expired_token_is_refreshed_with_client_secret(provider_module):
    requests = []

    def handler(request):
        requests.append(request)
        if request.full_url.endswith("/token"):
            form = _form(request)
            assert form["grant_type"] == ["refresh_token"]
            assert form["refresh_token"] == ["refresh-token"]
            assert form["client_id"] == ["client-id"]
            assert form["client_secret"] == ["client-secret"]
            return _json_response(
                {
                    "access_token": "fresh-token",
                    "refresh_token": "rotated-token",
                    "expires_in": 3600,
                }
            )
        assert _headers(request)["Authorization"] == "Bearer fresh-token"
        return _json_response({"files": []})

    provider = _provider(
        provider_module,
        Transport(handler),
        password=_credential(expires_at=time.time() - 1),
    )
    before = time.time()
    provider.listdir("/")

    assert provider._credential["access_token"] == "fresh-token"
    assert provider._credential["refresh_token"] == "rotated-token"
    assert provider._credential["expires_at"] >= before + 3590
    assert len(requests) == 2


def test_a_401_triggers_one_token_refresh_and_retry(provider_module):
    api_calls = []

    def handler(request):
        if request.full_url.endswith("/token"):
            return _json_response({"access_token": "fresh-token", "expires_in": 60})
        api_calls.append(_headers(request)["Authorization"])
        if len(api_calls) == 1:
            return urllib.error.HTTPError(
                request.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}")
            )
        return _json_response({"files": []})

    provider = _provider(provider_module, Transport(handler))
    provider.listdir("/")

    assert api_calls == ["Bearer access-token", "Bearer fresh-token"]


def test_refresh_failures_become_authentication_errors(provider_module):
    def no_refresh_token(request):
        pytest.fail("no request expected")

    provider = _provider(
        provider_module,
        Transport(no_refresh_token),
        password=_credential(refresh_token="", expires_at=time.time() - 1),
    )
    with pytest.raises(RemoteAuthenticationError, match="expired"):
        provider.listdir("/")

    provider = _provider(
        provider_module,
        Transport(no_refresh_token),
        client_id="",
        password=_credential(expires_at=time.time() - 1),
    )
    with pytest.raises(RemoteAuthenticationError, match="client ID"):
        provider.listdir("/")

    def failing_refresh(request):
        raise urllib.error.HTTPError(
            request.full_url,
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"error":"invalid_grant","error_description":"Revoked"}'),
        )

    provider = _provider(
        provider_module,
        Transport(failing_refresh),
        password=_credential(expires_at=time.time() - 1),
    )
    with pytest.raises(RemoteAuthenticationError, match="Revoked"):
        provider.listdir("/")

    def empty_refresh(request):
        return _json_response({"expires_in": 10})

    provider = _provider(
        provider_module,
        Transport(empty_refresh),
        password=_credential(expires_at=time.time() - 1),
    )
    with pytest.raises(RemoteAuthenticationError, match="did not return an access token"):
        provider.listdir("/")


def test_api_errors_map_to_authentication_or_filesystem_errors(provider_module):
    def http_error(code, body):
        def handler(request):
            return urllib.error.HTTPError(
                request.full_url,
                code,
                "Error",
                {},
                io.BytesIO(json.dumps(body).encode("utf-8")),
            )

        return handler

    def always_unauthorized(request):
        if request.full_url.endswith("/token"):
            return _json_response({"access_token": "fresh", "expires_in": 60})
        return urllib.error.HTTPError(
            request.full_url,
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"error": {"message": "bad token"}}'),
        )

    provider = _provider(
        provider_module, Transport(always_unauthorized)
    )
    with pytest.raises(RemoteAuthenticationError, match="rejected the authorization"):
        provider.listdir("/")

    provider = _provider(
        provider_module,
        Transport(http_error(404, {"error": {"message": "File not found"}})),
    )
    with pytest.raises(RemoteFileSystemError, match="File not found"):
        provider.listdir("/")

    provider = _provider(
        provider_module,
        Transport(http_error(500, {"error": "backend down"})),
    )
    with pytest.raises(RemoteFileSystemError, match="HTTP 500"):
        provider.listdir("/")

    def url_error(request):
        raise urllib.error.URLError("offline")

    provider = _provider(provider_module, Transport(url_error))
    with pytest.raises(RemoteFileSystemError, match="Could not reach Google Drive: offline"):
        provider.listdir("/")

    def os_error(request):
        raise OSError("socket closed")

    provider = _provider(provider_module, Transport(os_error))
    with pytest.raises(RemoteFileSystemError, match="Could not reach Google Drive: socket closed"):
        provider.listdir("/")


def test_invalid_json_and_read_failures_are_reported(provider_module):
    provider = _provider(
        provider_module, Transport(lambda request: FakeResponse(b"not json"))
    )
    with pytest.raises(RemoteFileSystemError, match="invalid response"):
        provider.listdir("/")

    provider = _provider(
        provider_module,
        Transport(lambda request: FakeResponse(b"[]")),
    )
    with pytest.raises(RemoteFileSystemError, match="invalid response"):
        provider.listdir("/")

    provider = _provider(
        provider_module,
        Transport(lambda request: FakeResponse(b"{}", read_error=OSError("reset"))),
    )
    with pytest.raises(RemoteFileSystemError, match="Could not read the Google Drive response"):
        provider.listdir("/")


def _download_transport(provider_module, body, status=200, file_id="file-id"):
    calls = {}

    def handler(request):
        query = _query(request)
        if "alt" not in query:
            if "name = 'file.txt'" in query.get("q", [""])[0]:
                return _json_response(
                    {"files": [{"id": file_id, "mimeType": "text/plain"}]}
                )
            return _json_response({"files": [{"id": "folder-id"}]})
        calls["download"] = request
        return FakeResponse(body, status=status)

    return handler, calls


def test_download_stream_reports_progress_and_checkpoint(provider_module):
    handler, calls = _download_transport(provider_module, b"hello world")
    provider = _provider(provider_module, Transport(handler))
    output = io.BytesIO()
    progress = []
    checkpoints = []

    written = provider.download_stream(
        "/file.txt",
        output,
        progress=progress.append,
        checkpoint=lambda: checkpoints.append(1),
    )

    assert written == 11
    assert output.getvalue() == b"hello world"
    assert progress == [11]
    assert checkpoints == [1]
    request = calls["download"]
    query = _query(request)
    assert query["alt"] == ["media"]
    assert query["supportsAllDrives"] == ["true"]
    assert _headers(request)["Authorization"] == "Bearer access-token"
    assert "Range" not in _headers(request)
    assert "/files/file-id?" in request.full_url


def test_download_stream_resumes_with_range_and_quotes_file_id(provider_module):
    handler, calls = _download_transport(
        provider_module, b"world", status=206, file_id="a/b c"
    )
    provider = _provider(provider_module, Transport(handler))
    output = io.BytesIO()

    written = provider.download_stream("/file.txt", output, offset=5)

    assert written == 5
    assert output.getvalue() == b"world"
    assert _headers(calls["download"])["Range"] == "bytes=5-"
    assert "/files/a%2Fb%20c?" in calls["download"].full_url


def test_download_stream_skips_prefix_if_server_ignores_range(provider_module):
    handler, calls = _download_transport(provider_module, b"hello world")
    provider = _provider(provider_module, Transport(handler))
    output = io.BytesIO()

    written = provider.download_stream("/file.txt", output, offset=5)

    assert written == 6
    assert output.getvalue() == b" world"
    assert _headers(calls["download"])["Range"] == "bytes=5-"


def test_download_file_appends_for_resume_and_overwrites_without_offset(
    provider_module, tmp_path
):
    handler, _calls = _download_transport(provider_module, b" world", status=206)
    provider = _provider(provider_module, Transport(handler))
    target = tmp_path / "file.txt"
    target.write_bytes(b"hello")

    written = provider.download_file("/file.txt", str(target), offset=5)
    assert written == 6
    assert target.read_bytes() == b"hello world"

    handler, _calls = _download_transport(provider_module, b"fresh")
    provider = _provider(provider_module, Transport(handler))
    written = provider.download_file("/file.txt", str(target))
    assert written == 5
    assert target.read_bytes() == b"fresh"


def test_download_cancellation_and_read_errors(provider_module):
    handler, _calls = _download_transport(provider_module, b"hello")
    provider = _provider(provider_module, Transport(handler))

    def cancel():
        raise RemoteTransferCancelled("cancelled")

    with pytest.raises(RemoteTransferCancelled):
        provider.download_stream("/file.txt", io.BytesIO(), checkpoint=cancel)

    class BrokenResponse(FakeResponse):
        def read(self, size=-1):
            raise OSError("reset")

    def broken_handler(request):
        query = _query(request)
        if "alt" not in query:
            if "name = 'file.txt'" in query.get("q", [""])[0]:
                return _json_response(
                    {"files": [{"id": "file-id", "mimeType": "text/plain"}]}
                )
            return _json_response({"files": [{"id": "folder-id"}]})
        return BrokenResponse()

    provider = _provider(provider_module, Transport(broken_handler))
    with pytest.raises(RemoteFileSystemError, match="Could not download '/file.txt': reset"):
        provider.download_stream("/file.txt", io.BytesIO())
