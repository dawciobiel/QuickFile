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
    Capability,
    RemoteAccountInfo,
    RemoteAuthenticationError,
    RemoteFileSystemError,
    RemotePermission,
    RemoteRevision,
    RemoteTransferCancelled,
    RemoteTrashEntry,
    RemoteUploadSession,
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
    def __init__(
        self, body=b"", status=200, read_error=None, headers=None
    ):
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.status = status
        self.read_error = read_error
        self.headers = headers or {}
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed = True

    def close(self):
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


def _json_response(payload, status=200, headers=None):
    return FakeResponse(
        json.dumps(payload).encode("utf-8"),
        status=status,
        headers=headers,
    )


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
    profile = kwargs.pop(
        "profile", {"name": "Drive", "protocol": "gdrive"}
    )
    sleep = kwargs.pop("sleep", lambda seconds: None)
    return provider_module.GoogleDriveFileSystem(
        profile,
        _credential() if password is None else password,
        client_id=kwargs.pop("client_id", "client-id"),
        client_secret=kwargs.pop("client_secret", "client-secret"),
        urlopen=transport,
        sleep=sleep,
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
    assert metadata["version"] == "1.16.0"
    assert metadata["type"] == "remote_filesystem"
    assert metadata["schemes"] == ["gdrive"]
    assert metadata["sandboxed"] is False
    schema = metadata["settings"]["schema"]
    assert set(schema) == {
        "client_id",
        "client_secret",
        "convert_uploads",
        "document_export_format",
        "spreadsheet_export_format",
        "presentation_export_format",
        "drawing_export_format",
    }
    assert schema["client_secret"]["secret"] is True
    convert_field = schema["convert_uploads"]
    assert convert_field["type"] == "boolean"
    assert convert_field["default"] is False
    for name, default in (
        ("document_export_format", "docx"),
        ("spreadsheet_export_format", "xlsx"),
        ("presentation_export_format", "pptx"),
        ("drawing_export_format", "png"),
    ):
        field = schema[name]
        assert field["type"] == "enum"
        assert field["default"] == default
        values = [choice["value"] for choice in field["choices"]]
        assert default in values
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
    assert endpoints.scope == "https://www.googleapis.com/auth/drive"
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
    assert filesystem._convert_uploads is False
    assert filesystem._credential["access_token"] == "access-token"

    plugin.configure(
        {
            "client_id": "public-id",
            "client_secret": "top-secret",
            "convert_uploads": True,
        }
    )
    filesystem = plugin.create_filesystem(
        {"name": "Drive", "protocol": "gdrive"}, _credential()
    )
    assert filesystem._convert_uploads is True

    plugin.configure(
        {
            "client_id": "public-id",
            "client_secret": "top-secret",
            "document_export_format": "pdf",
            "spreadsheet_export_format": "csv",
            "presentation_export_format": "odp",
            "drawing_export_format": "svg",
        }
    )
    filesystem = plugin.create_filesystem(
        {"name": "Drive", "protocol": "gdrive"}, _credential()
    )
    assert filesystem._export_formats[
        "application/vnd.google-apps.document"
    ] == (".pdf", "application/pdf")
    assert filesystem._export_formats[
        "application/vnd.google-apps.spreadsheet"
    ] == (".csv", "text/csv")
    assert filesystem._export_formats[
        "application/vnd.google-apps.presentation"
    ] == (".odp", "application/vnd.oasis.opendocument.presentation")
    assert filesystem._export_formats[
        "application/vnd.google-apps.drawing"
    ] == (".svg", "image/svg+xml")


def test_plugin_lists_shared_drives_and_closes_the_filesystem(
    plugin_module, monkeypatch
):
    captured = {}

    class FakeFileSystem:
        def __init__(
            self, profile, credential, *, client_id, client_secret
        ):
            captured["profile"] = profile
            captured["credential"] = credential
            captured["client_id"] = client_id
            captured["client_secret"] = client_secret

        def list_shared_drives(self):
            return [{"id": "drive-1", "name": "Team"}]

        def close(self):
            captured["closed"] = True

    monkeypatch.setattr(plugin_module, "GoogleDriveFileSystem", FakeFileSystem)
    plugin = plugin_module.GoogleDrivePlugin()
    plugin.configure(
        {"client_id": "public-id", "client_secret": "top-secret"}
    )

    assert plugin.list_shared_drives("credential") == [
        {"id": "drive-1", "name": "Team"}
    ]
    assert captured["profile"] == {
        "name": "Google Drive",
        "protocol": "gdrive",
    }
    assert captured["credential"] == "credential"
    assert captured["client_id"] == "public-id"
    assert captured["client_secret"] == "top-secret"
    assert captured["closed"] is True


def test_plugin_closes_the_filesystem_when_listing_drives_fails(
    plugin_module, monkeypatch
):
    closed = []

    class FailingFileSystem:
        def __init__(self, *args, **kwargs):
            pass

        def list_shared_drives(self):
            raise RemoteFileSystemError("drive listing failed")

        def close(self):
            closed.append(True)

    monkeypatch.setattr(
        plugin_module, "GoogleDriveFileSystem", FailingFileSystem
    )
    plugin = plugin_module.GoogleDrivePlugin()

    with pytest.raises(RemoteFileSystemError, match="drive listing failed"):
        plugin.list_shared_drives("credential")
    assert closed == [True]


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


def test_listdir_marks_native_google_documents_with_export_extensions(
    provider_module,
):
    def handler(request):
        return _json_response(
            {
                "files": [
                    {
                        "id": "doc",
                        "name": "Notes",
                        "mimeType": "application/vnd.google-apps.document",
                    },
                    {
                        "id": "sheet",
                        "name": "Budget",
                        "mimeType": "application/vnd.google-apps.spreadsheet",
                    },
                    {
                        "id": "slides",
                        "name": "Slides",
                        "mimeType": "application/vnd.google-apps.presentation",
                    },
                    {
                        "id": "drawing",
                        "name": "Sketch",
                        "mimeType": "application/vnd.google-apps.drawing",
                    },
                    {
                        "id": "named",
                        "name": "Draft.docx",
                        "mimeType": "application/vnd.google-apps.document",
                    },
                    {
                        "id": "form",
                        "name": "Survey",
                        "mimeType": "application/vnd.google-apps.form",
                    },
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))
    entries = provider.listdir("/")

    assert [(entry.name, entry.path) for entry in entries] == [
        ("Budget.xlsx", "/Budget.xlsx"),
        ("Draft.docx.docx", "/Draft.docx.docx"),
        ("Notes.docx", "/Notes.docx"),
        ("Sketch.png", "/Sketch.png"),
        ("Slides.pptx", "/Slides.pptx"),
        ("Survey", "/Survey"),
    ]
    assert all(entry.is_dir is False and entry.size == 0 for entry in entries)


@pytest.mark.parametrize(
    ("mime_type", "display_name", "export_mime"),
    [
        (
            "application/vnd.google-apps.document",
            "Notes.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        (
            "application/vnd.google-apps.spreadsheet",
            "Notes.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        (
            "application/vnd.google-apps.presentation",
            "Notes.pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ),
        (
            "application/vnd.google-apps.drawing",
            "Notes.png",
            "image/png",
        ),
    ],
)
def test_download_native_google_document_exports_to_office_format(
    provider_module, mime_type, display_name, export_mime
):
    requests = []

    def handler(request):
        requests.append(request)
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files":
            if query["q"] == [
                f"'root' in parents and name = '{display_name}' and trashed = false"
            ]:
                return _json_response({"files": []})
            assert query["q"] == [
                "'root' in parents and name = 'Notes' and "
                f"mimeType = '{mime_type}' and trashed = false"
            ]
            assert query["fields"] == [
                "files(id, name, mimeType, size, modifiedTime, parents, "
                "trashed, shortcutDetails(targetId, targetMimeType))"
            ]
            return _json_response(
                {
                    "files": [
                        {
                            "id": "native-id",
                            "name": "Notes",
                            "mimeType": mime_type,
                        }
                    ]
                }
            )
        assert path == "/drive/v3/files/native-id/export"
        assert query == {"mimeType": [export_mime]}
        assert _headers(request)["Authorization"] == "Bearer access-token"
        return FakeResponse(b"exported")

    base = display_name.rsplit(".", 1)[1]
    source_name = display_name[: -len(base) - 1]
    # The loop uses the same Drive base name for every rendered extension.
    assert source_name == "Notes"
    provider = _provider(provider_module, Transport(handler))
    output = io.BytesIO()
    progress = []
    written = provider.download_stream(
        f"/{source_name}.{base}", output, progress=progress.append
    )

    assert written == 8
    assert output.getvalue() == b"exported"
    assert progress == [8]
    assert len(requests) == 3


def test_download_native_google_document_exports_to_a_local_file(
    provider_module, tmp_path
):
    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files":
            if query["q"] == [
                "'root' in parents and name = 'Notes.docx' and trashed = false"
            ]:
                return _json_response({"files": []})
            return _json_response(
                {
                    "files": [
                        {
                            "id": "native-id",
                            "name": "Notes",
                            "mimeType": "application/vnd.google-apps.document",
                        }
                    ]
                }
            )
        assert path == "/drive/v3/files/native-id/export"
        assert _query(request) == {
            "mimeType": [
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ]
        }
        return FakeResponse(b"docx-bytes")

    provider = _provider(provider_module, Transport(handler))
    target = tmp_path / "Notes.docx"

    written = provider.download_file("/Notes.docx", str(target))

    assert written == 10
    assert target.read_bytes() == b"docx-bytes"


def test_download_native_google_document_skips_prefix_when_resuming(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files":
            if query["q"] == [
                "'root' in parents and name = 'Notes.docx' and trashed = false"
            ]:
                return _json_response({"files": []})
            return _json_response(
                {
                    "files": [
                        {
                            "id": "native-id",
                            "name": "Notes",
                            "mimeType": "application/vnd.google-apps.document",
                        }
                    ]
                }
            )
        assert path == "/drive/v3/files/native-id/export"
        assert _headers(request)["Range"] == "bytes=4-"
        return FakeResponse(b"exported")

    provider = _provider(provider_module, Transport(handler))
    output = io.BytesIO()

    written = provider.download_stream("/Notes.docx", output, offset=4)

    assert written == 4
    assert output.getvalue() == b"rted"


def test_unsupported_native_google_document_cannot_be_downloaded(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        assert _request_path(request) == "/drive/v3/files"
        return _json_response(
            {
                "files": [
                    {
                        "id": "form-id",
                        "name": "Survey",
                        "mimeType": "application/vnd.google-apps.form",
                    }
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(
        RemoteFileSystemError,
        match="cannot download the native Google document '/Survey'",
    ):
        provider.download_stream("/Survey", io.BytesIO())
    assert len(requests) == 1


def test_native_google_document_rename_uses_display_extension(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        if method == "GET":
            query = _query(request)["q"][0]
            if "name = 'Doc.docx'" in query:
                return _json_response({"files": []})
            assert "name = 'Doc'" in query
            assert "mimeType = 'application/vnd.google-apps.document'" in query
            return _json_response(
                {
                    "files": [
                        {
                            "id": "doc-id",
                            "name": "Doc",
                            "mimeType": "application/vnd.google-apps.document",
                        }
                    ]
                }
            )
        assert method == "PATCH"
        assert _request_path(request) == "/drive/v3/files/doc-id"
        assert _json_body(request) == {"name": "New"}
        return _json_response({"id": "doc-id"})

    provider = _provider(provider_module, Transport(handler))
    provider.rename("/Doc.docx", "/New.docx")
    assert len(requests) == 3

    requests.clear()
    with pytest.raises(
        RemoteFileSystemError,
        match="document names must end with '.docx'",
    ):
        provider.rename("/Doc.docx", "/New")
    assert all(request.get_method() == "GET" for request in requests)


def test_copy_file_exports_native_google_document(provider_module):
    def handler(request):
        method = request.get_method()
        path = _request_path(request)
        query = _query(request)
        if method == "GET" and path == "/drive/v3/files":
            names = query["q"][0]
            if "name = 'Notes.docx'" in names:
                return _json_response({"files": []})
            if "name = 'Notes'" in names:
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "native-id",
                                "name": "Notes",
                                "mimeType": "application/vnd.google-apps.document",
                            }
                        ]
                    }
                )
            return _json_response({"files": []})
        if method == "GET":
            assert path == "/drive/v3/files/native-id/export"
            assert _query(request)["mimeType"] == [
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ]
            return FakeResponse(b"docx")
        if method == "POST":
            assert path == "/upload/drive/v3/files"
            assert _json_body(request) == {
                "name": "Copy.docx",
                "parents": ["root"],
                "mimeType": "application/octet-stream",
            }
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/session/doc"},
            )
        assert method == "PUT"
        assert request.data == b"docx"
        return _json_response({"id": "copy-id"})

    provider = _provider(provider_module, Transport(handler))
    progress = []

    written = provider.copy_file(
        "/Notes.docx", "/Copy.docx", progress=progress.append
    )

    assert written == 4
    assert progress == [4]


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


def _header(request, name):
    for key, value in request.header_items():
        if key.lower() == name.lower():
            return value
    return None


def _json_body(request):
    return json.loads(request.data.decode("utf-8"))


def test_upload_stream_creates_file_with_resumable_session(provider_module):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        if method == "GET":
            query = _query(request)
            assert query["q"] == [
                "'root' in parents and name = 'upload.txt' and trashed = false"
            ]
            return _json_response({"files": []})
        if method == "POST":
            assert _request_path(request) == "/upload/drive/v3/files"
            assert _query(request) == {
                "uploadType": ["resumable"],
                "supportsAllDrives": ["true"],
            }
            assert _header(request, "Authorization") == "Bearer access-token"
            assert _header(request, "X-Upload-Content-Type") == (
                "application/octet-stream"
            )
            assert _json_body(request) == {
                "name": "upload.txt",
                "parents": ["root"],
                "mimeType": "application/octet-stream",
            }
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/session/1"},
            )
        assert method == "PUT"
        assert _headers(request).get("Authorization") is None
        assert request.full_url == "https://upload.example/session/1"
        assert _header(request, "Content-Length") == "12"
        assert _header(request, "Content-Range") == "bytes 0-11/12"
        assert request.data == b"hello world!"
        return _json_response({"id": "new-file"})

    provider = _provider(provider_module, Transport(handler))
    progress = []
    checkpoints = []

    written = provider.upload_stream(
        io.BytesIO(b"hello world!"),
        "/upload.txt",
        progress=progress.append,
        checkpoint=lambda: checkpoints.append(1),
    )

    assert written == 12
    assert progress == [12]
    assert len(checkpoints) == 1
    assert [request.get_method() for request in requests] == [
        "GET",
        "POST",
        "PUT",
    ]


def _request_path(request):
    return urllib.parse.urlsplit(request.full_url).path


def test_upload_stream_uses_256k_chunks_and_308_resume_responses(
    provider_module,
):
    chunk_size = provider_module.UPLOAD_CHUNK_SIZE
    assert chunk_size == 256 * 1024
    content = b"a" * chunk_size + b"tail"
    calls = []

    def handler(request):
        method = request.get_method()
        if method == "GET":
            return _json_response({"files": []})
        if method == "POST":
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/session/2"},
            )
        calls.append(
            (_header(request, "Content-Range"), len(request.data))
        )
        if _header(request, "Content-Range").endswith("/*"):
            return FakeResponse(b"", status=308)
        return _json_response({"id": "new-file"})

    provider = _provider(provider_module, Transport(handler))
    progress = []

    written = provider.upload_stream(
        io.BytesIO(content),
        "/big.bin",
        progress=progress.append,
    )

    assert written == len(content)
    assert progress == [chunk_size, 4]
    assert calls == [
        (f"bytes 0-{chunk_size - 1}/*", chunk_size),
        (
            f"bytes {chunk_size}-{len(content) - 1}/{len(content)}",
            4,
        ),
    ]


def test_upload_stream_handles_empty_files(provider_module):
    def handler(request):
        method = request.get_method()
        if method == "GET":
            return _json_response({"files": []})
        if method == "POST":
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/session/3"},
            )
        assert method == "PUT"
        assert _header(request, "Content-Range") == "bytes */0"
        assert _header(request, "Content-Length") == "0"
        assert request.data == b""
        return _json_response({"id": "empty-file"})

    provider = _provider(provider_module, Transport(handler))
    progress = []

    written = provider.upload_stream(
        io.BytesIO(b""), "/empty.txt", progress=progress.append
    )

    assert written == 0
    assert progress == []


def test_upload_file_updates_existing_file_and_resumes_from_offset(
    provider_module, tmp_path
):
    source = tmp_path / "resume.txt"
    source.write_bytes(b"hello world")
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        query = _query(request)
        if method == "GET" and "alt" in query:
            assert query["alt"] == ["media"]
            assert _request_path(request) == "/drive/v3/files/a%2Fb%20c"
            assert "Range" not in _headers(request)
            return FakeResponse(b"hello")
        if method == "GET":
            assert query["q"] == [
                "'root' in parents and name = 'resume.txt' and trashed = false"
            ]
            return _json_response(
                {
                    "files": [
                        {
                            "id": "a/b c",
                            "mimeType": "text/plain",
                            "size": "5",
                        }
                    ]
                }
            )
        if method == "PATCH":
            assert _request_path(request) == (
                "/upload/drive/v3/files/a%2Fb%20c"
            )
            assert query == {
                "uploadType": ["resumable"],
                "supportsAllDrives": ["true"],
            }
            assert _json_body(request) == {"name": "resume.txt"}
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/session/4"},
            )
        assert method == "PUT"
        assert _header(request, "Content-Range") == "bytes 0-10/11"
        assert request.data == b"hello world"
        return _json_response({"id": "a/b c"})

    provider = _provider(provider_module, Transport(handler))
    progress = []

    written = provider.upload_file(
        str(source),
        "/resume.txt",
        progress=progress.append,
        offset=5,
    )

    assert written == 6
    assert progress == [6]
    assert all(
        request.data != b" world" for request in requests
    )


def test_upload_rejects_invalid_offsets_and_missing_files(provider_module):
    def empty_lookup(request):
        assert request.get_method() == "GET"
        return _json_response({"files": []})

    provider = _provider(provider_module, Transport(empty_lookup))
    with pytest.raises(RemoteFileSystemError, match="does not exist"):
        provider.upload_stream(
            io.BytesIO(b"data"), "/missing.txt", offset=4
        )

    def short_lookup(request):
        return _json_response(
            {
                "files": [
                    {
                        "id": "file-id",
                        "mimeType": "text/plain",
                        "size": "2",
                    }
                ]
            }
        )

    provider = _provider(provider_module, Transport(short_lookup))
    with pytest.raises(RemoteFileSystemError, match="shorter than the offset"):
        provider.upload_stream(io.BytesIO(b"data"), "/short.txt", offset=4)


def test_upload_rejects_folders_native_documents_and_missing_session(
    provider_module,
):
    def folder_lookup(request):
        return _json_response(
            {
                "files": [
                    {
                        "id": "folder-id",
                        "mimeType": "application/vnd.google-apps.folder",
                    }
                ]
            }
        )

    provider = _provider(provider_module, Transport(folder_lookup))
    with pytest.raises(RemoteFileSystemError, match="item is a folder"):
        provider.upload_stream(io.BytesIO(b"data"), "/Docs")

    def native_lookup(request):
        return _json_response(
            {
                "files": [
                    {
                        "id": "form-id",
                        "mimeType": "application/vnd.google-apps.form",
                    }
                ]
            }
        )

    provider = _provider(provider_module, Transport(native_lookup))
    with pytest.raises(
        RemoteFileSystemError, match="native Google document"
    ):
        provider.upload_stream(io.BytesIO(b"data"), "/Survey")

    def no_location(request):
        if request.get_method() == "GET":
            return _json_response({"files": []})
        return _json_response({"id": "new-file"})

    provider = _provider(provider_module, Transport(no_location))
    with pytest.raises(
        RemoteFileSystemError, match="did not return an upload session"
    ):
        provider.upload_stream(io.BytesIO(b"data"), "/new.txt")


def test_upload_cancellation_and_chunk_failures(provider_module):
    def session_handler(request):
        method = request.get_method()
        if method == "GET":
            return _json_response({"files": []})
        if method == "POST":
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/session/5"},
            )
        raise AssertionError("PUT must not run after cancellation")

    provider = _provider(provider_module, Transport(session_handler))

    def cancel():
        raise RemoteTransferCancelled("cancelled")

    with pytest.raises(RemoteTransferCancelled):
        provider.upload_stream(
            io.BytesIO(b"data"), "/cancel.txt", checkpoint=cancel
        )

    class BrokenReader:
        def read(self, size=-1):
            raise OSError("read failed")

    with pytest.raises(RemoteFileSystemError, match="Could not upload '/x.txt': read failed"):
        provider.upload_stream(BrokenReader(), "/x.txt")

    def incomplete_final(request):
        method = request.get_method()
        if method == "GET":
            return _json_response({"files": []})
        if method == "POST":
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/session/6"},
            )
        return FakeResponse(b"", status=308)

    provider = _provider(provider_module, Transport(incomplete_final))
    with pytest.raises(
        RemoteFileSystemError, match="did not finish the upload"
    ):
        provider.upload_stream(io.BytesIO(b"data"), "/final.txt")

    def early_final(request):
        method = request.get_method()
        if method == "GET":
            return _json_response({"files": []})
        if method == "POST":
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/session/7"},
            )
        return _json_response({"id": "unexpected"})

    provider = _provider(provider_module, Transport(early_final))
    content = b"a" * provider_module.UPLOAD_CHUNK_SIZE + b"tail"
    with pytest.raises(
        RemoteFileSystemError, match="finished the upload unexpectedly"
    ):
        provider.upload_stream(io.BytesIO(content), "/early.txt")


def test_copy_file_streams_remote_content_with_offset_and_prefix(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        path = _request_path(request)
        query = _query(request)
        if method == "GET" and "alt" in query:
            if path == "/drive/v3/files/src-id":
                assert _headers(request)["Range"] == "bytes=3-"
                return FakeResponse(b"source", status=200)
            assert path == "/drive/v3/files/dest-id"
            assert "Range" not in _headers(request)
            return FakeResponse(b"tar")
        if method == "GET":
            if "name = 'source.txt'" in query["q"][0]:
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "src-id",
                                "mimeType": "text/plain",
                                "size": "6",
                            }
                        ]
                    }
                )
            if "name = 'target.txt'" in query["q"][0]:
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "dest-id",
                                "mimeType": "text/plain",
                                "size": "3",
                            }
                        ]
                    }
                )
            raise AssertionError(query)
        if method == "PATCH":
            assert path == "/upload/drive/v3/files/dest-id"
            assert query["uploadType"] == ["resumable"]
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/session/8"},
            )
        assert method == "PUT"
        assert request.data == b"tarrce"
        assert _header(request, "Content-Range") == "bytes 0-5/6"
        return _json_response({"id": "dest-id"})

    provider = _provider(provider_module, Transport(handler))
    progress = []

    written = provider.copy_file(
        "/source.txt",
        "/target.txt",
        progress=progress.append,
        offset=3,
    )

    assert written == 3
    assert progress == [3]


def test_mkdir_creates_folder_and_reuses_cached_parent(provider_module):
    requests = []

    def handler(request):
        requests.append(request)
        assert request.get_method() == "POST"
        assert _request_path(request) == "/drive/v3/files"
        assert _query(request) == {"supportsAllDrives": ["true"]}
        body = _json_body(request)
        if body["name"] == "New":
            assert body == {
                "name": "New",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": ["root"],
            }
            return _json_response({"id": "folder-new"})
        assert body == {
            "name": "Sub",
            "mimeType": "application/vnd.google-apps.folder",
            "parents": ["folder-new"],
        }
        return _json_response({"id": "folder-sub"})

    provider = _provider(provider_module, Transport(handler))
    provider.mkdir("/New")
    provider.mkdir("/New/Sub")

    assert len(requests) == 2
    assert provider._folder_cache["/New"] == "folder-new"
    assert provider._folder_cache["/New/Sub"] == "folder-sub"
    provider.close()
    assert provider._folder_cache == {"/": "root"}

    with pytest.raises(RemoteFileSystemError, match="root folder"):
        provider.mkdir("/")


def test_create_file_posts_empty_binary_metadata(provider_module):
    def handler(request):
        assert request.get_method() == "POST"
        assert _request_path(request) == "/drive/v3/files"
        assert _query(request) == {"supportsAllDrives": ["true"]}
        assert _json_body(request) == {
            "name": "empty.txt",
            "parents": ["root"],
            "mimeType": "application/octet-stream",
        }
        return FakeResponse(b"", status=200)

    provider = _provider(provider_module, Transport(handler))
    provider.create_file("/empty.txt")

    with pytest.raises(RemoteFileSystemError, match="root folder"):
        provider.create_file("/")


def test_rename_updates_name_and_invalidates_folder_cache(provider_module):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        path = _request_path(request)
        query = _query(request)
        if method == "GET":
            if "name = 'old.txt'" in query["q"][0]:
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "file-1",
                                "mimeType": "text/plain",
                            }
                        ]
                    }
                )
            if "name = 'Old'" in query["q"][0]:
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "folder-old",
                                "mimeType": (
                                    "application/vnd.google-apps.folder"
                                ),
                            }
                        ]
                    }
                )
            return _json_response({"files": []})
        assert method == "PATCH"
        assert query == {"supportsAllDrives": ["true"]}
        if path == "/drive/v3/files/file-1":
            assert _json_body(request) == {"name": "new.txt"}
        else:
            assert path == "/drive/v3/files/folder-old"
            assert _json_body(request) == {"name": "New"}
        return _json_response({"id": path.rsplit("/", 1)[-1]})

    provider = _provider(provider_module, Transport(handler))
    provider.rename("/old.txt", "/new.txt")
    assert provider._folder_cache == {"/": "root"}

    provider._folder_cache["/Old"] = "folder-old"
    provider.rename("/Old", "/New")
    assert provider._folder_cache == {"/": "root"}
    assert len(requests) == 4

    requests.clear()
    provider.rename("/same", "/same")
    assert requests == []

    with pytest.raises(RemoteFileSystemError, match="root folder"):
        provider.rename("/", "/x")
    with pytest.raises(RemoteFileSystemError, match="file not found"):
        provider.rename("/missing", "/new")


def test_rename_moves_entry_between_folders(provider_module):
    def handler(request):
        method = request.get_method()
        query = _query(request)
        if method == "GET" and "mimeType" in query["q"][0]:
            if "name = 'A'" in query["q"][0]:
                return _json_response({"files": [{"id": "folder-a"}]})
            if "name = 'B'" in query["q"][0]:
                return _json_response({"files": [{"id": "folder-b"}]})
            raise AssertionError(query)
        if method == "GET":
            assert query["q"] == [
                "'folder-a' in parents and name = 'file.txt' and trashed = false"
            ]
            return _json_response({"files": [{"id": "file-id"}]})
        assert method == "PATCH"
        assert _request_path(request) == "/drive/v3/files/file-id"
        assert query == {
            "supportsAllDrives": ["true"],
            "addParents": ["folder-b"],
            "removeParents": ["folder-a"],
        }
        assert _json_body(request) == {"name": "file.txt"}
        return _json_response({"id": "file-id"})

    provider = _provider(provider_module, Transport(handler))
    provider.rename("/A/file.txt", "/B/file.txt")


def test_remove_deletes_entries_and_invalidates_folder_cache(provider_module):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        query = _query(request)
        if method == "GET":
            if "name = 'file.txt'" in query["q"][0]:
                assert query["q"] == [
                    "'root' in parents and name = 'file.txt' and trashed = false"
                ]
                return _json_response(
                    {"files": [{"id": "file-1", "mimeType": "text/plain"}]}
                )
            if "name = 'Docs'" in query["q"][0]:
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "folder-docs",
                                "mimeType": (
                                    "application/vnd.google-apps.folder"
                                ),
                            }
                        ]
                    }
                )
            return _json_response({"files": []})
        assert method == "DELETE"
        assert query == {"supportsAllDrives": ["true"]}
        if _request_path(request) == "/drive/v3/files/file-1":
            return FakeResponse(b"", status=204)
        assert _request_path(request) == "/drive/v3/files/folder-docs"
        return FakeResponse(b"", status=204)

    provider = _provider(provider_module, Transport(handler))
    provider.remove("/file.txt")
    provider._folder_cache["/Docs"] = "folder-docs"
    provider.remove("/Docs", is_dir=True)

    assert provider._folder_cache == {"/": "root"}
    assert len(requests) == 4

    with pytest.raises(RemoteFileSystemError, match="root folder"):
        provider.remove("/")
    with pytest.raises(RemoteFileSystemError, match="file not found"):
        provider.remove("/missing.txt")


def test_set_modified_time_patches_drive_metadata(provider_module):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        query = _query(request)
        if method == "GET":
            assert query["q"] == [
                "'root' in parents and name = 'file.txt' and trashed = false"
            ]
            return _json_response(
                {"files": [{"id": "file-1", "mimeType": "text/plain"}]}
            )
        assert method == "PATCH"
        assert _request_path(request) == "/drive/v3/files/file-1"
        assert query == {"supportsAllDrives": ["true"]}
        assert _json_body(request) == {
            "modifiedTime": "2023-11-14T22:13:20.000Z"
        }
        return FakeResponse(b"", status=200)

    provider = _provider(provider_module, Transport(handler))
    provider.set_modified_time("/file.txt", 1700000000)
    provider.set_modified_time("/file.txt", 0)
    provider.set_modified_time("/file.txt", "invalid")
    assert len(requests) == 2

    with pytest.raises(RemoteFileSystemError, match="root folder"):
        provider.set_modified_time("/", 1700000000)


def test_insufficient_scope_requires_reconnection(provider_module):
    def handler(request):
        return urllib.error.HTTPError(
            request.full_url,
            403,
            "Forbidden",
            {},
            io.BytesIO(
                b'{"error":{"message":"Request had insufficient authentication scopes."}}'
            ),
        )

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(
        RemoteAuthenticationError, match="grant the required permissions"
    ):
        provider.listdir("/")


def test_retries_transient_errors_with_retry_after_and_backoff(provider_module):
    sleeps = []

    def handler(request):
        if len(sleeps) == 0:
            return urllib.error.HTTPError(
                request.full_url,
                429,
                "Too Many Requests",
                {"Retry-After": "2"},
                io.BytesIO(b'{"error":{"message":"rate limited"}}'),
            )
        if len(sleeps) == 1:
            return urllib.error.HTTPError(
                request.full_url,
                503,
                "Service Unavailable",
                {},
                io.BytesIO(b'{"error":{"message":"busy"}}'),
            )
        return _json_response({"files": []})

    provider = _provider(
        provider_module, Transport(handler), sleep=sleeps.append
    )

    assert provider.listdir("/") == []
    assert sleeps == [2.0, 1.0]


def test_retry_after_is_clamped_and_invalid_values_fall_back(provider_module):
    sleeps = []

    def handler(request):
        if len(sleeps) == 0:
            header = {"Retry-After": "999"}
        elif len(sleeps) == 1:
            header = {"Retry-After": "not-a-date"}
        else:
            return _json_response({"files": []})
        return urllib.error.HTTPError(
            request.full_url,
            429,
            "Too Many Requests",
            header,
            io.BytesIO(b'{"error":{"message":"rate limited"}}'),
        )

    provider = _provider(
        provider_module, Transport(handler), sleep=sleeps.append
    )

    assert provider.listdir("/") == []
    assert sleeps == [30.0, 1.0]


def test_retry_after_accepts_an_http_date(provider_module):
    import datetime
    import email.utils

    sleeps = []
    retry_at = datetime.datetime.now(
        datetime.timezone.utc
    ) + datetime.timedelta(seconds=12)
    header_value = email.utils.format_datetime(retry_at, usegmt=True)

    def handler(request):
        if len(sleeps) == 0:
            return urllib.error.HTTPError(
                request.full_url,
                429,
                "Too Many Requests",
                {"Retry-After": header_value},
                io.BytesIO(b'{"error":{"message":"rate limited"}}'),
            )
        return _json_response({"files": []})

    provider = _provider(
        provider_module, Transport(handler), sleep=sleeps.append
    )

    assert provider.listdir("/") == []
    assert len(sleeps) == 1
    assert 9.0 <= sleeps[0] <= 12.0


def test_retries_are_bounded_and_report_the_last_http_error(provider_module):
    sleeps = []
    calls = []

    def handler(request):
        calls.append(request.full_url)
        return urllib.error.HTTPError(
            request.full_url,
            503,
            "Service Unavailable",
            {},
            io.BytesIO(b'{"error":{"message":"busy"}}'),
        )

    provider = _provider(
        provider_module, Transport(handler), sleep=sleeps.append
    )

    with pytest.raises(RemoteFileSystemError, match="HTTP 503.*busy"):
        provider.listdir("/")
    assert len(calls) == 4
    assert sleeps == [0.5, 1.0, 2.0]


def test_non_idempotent_create_requests_are_not_retried(provider_module):
    sleeps = []
    calls = []

    def handler(request):
        calls.append(request.get_method())
        return urllib.error.HTTPError(
            request.full_url,
            503,
            "Service Unavailable",
            {},
            io.BytesIO(b'{"error":{"message":"busy"}}'),
        )

    provider = _provider(
        provider_module, Transport(handler), sleep=sleeps.append
    )

    with pytest.raises(RemoteFileSystemError, match="HTTP 503"):
        provider.mkdir("/New")
    with pytest.raises(RemoteFileSystemError, match="HTTP 503"):
        provider.create_file("/empty.txt")
    assert calls == ["POST", "POST"]
    assert sleeps == []


def test_resumable_upload_chunks_retry_transient_errors(provider_module):
    sleeps = []
    chunk_calls = []

    def handler(request):
        method = request.get_method()
        path = _request_path(request)
        if method == "GET":
            assert _query(request)["q"] == [
                "'root' in parents and name = 'data.bin' and trashed = false"
            ]
            return _json_response({"files": []})
        if method == "POST":
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/session/1"},
            )
        assert method == "PUT"
        assert path == "/session/1"
        chunk_calls.append(request)
        if len(chunk_calls) == 1:
            return urllib.error.HTTPError(
                request.full_url,
                429,
                "Too Many Requests",
                {"Retry-After": "1"},
                io.BytesIO(b'{"error":{"message":"slow down"}}'),
            )
        assert "Authorization" not in _headers(request)
        return FakeResponse(b"{}", status=200)

    provider = _provider(
        provider_module, Transport(handler), sleep=sleeps.append
    )

    assert provider.upload_stream(io.BytesIO(b"hello"), "/data.bin") == 5
    assert len(chunk_calls) == 2
    assert sleeps == [1.0]


def test_shared_drive_profile_uses_drive_root_and_corpora(provider_module):
    profile = {
        "name": "Team",
        "protocol": "gdrive",
        "shared_drive_id": "drive-123",
    }

    def handler(request):
        path = _request_path(request)
        query = _query(request)
        assert path == "/drive/v3/files"
        assert query["q"] == ["'drive-123' in parents and trashed = false"]
        assert query["supportsAllDrives"] == ["true"]
        assert query["includeItemsFromAllDrives"] == ["true"]
        assert query["corpora"] == ["drive"]
        assert query["driveId"] == ["drive-123"]
        return _json_response({"files": []})

    provider = _provider(
        provider_module, Transport(handler), profile=profile
    )

    assert provider.listdir("/") == []
    assert provider._folder_cache == {"/": "drive-123"}


def test_list_shared_drives_paginates_deduplicates_and_sorts(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        assert request.get_method() == "GET"
        assert _request_path(request) == "/drive/v3/drives"
        assert _headers(request)["Authorization"] == "Bearer access-token"
        query = _query(request)
        assert query["pageSize"] == ["100"]
        assert query["fields"] == [
            "nextPageToken, drives(id, name)"
        ]
        if query.get("pageToken") == ["page-2"]:
            return _json_response(
                {"drives": [{"id": "drive-d", "name": "alpha"}]}
            )
        return _json_response(
            {
                "drives": [
                    {"id": "drive-b", "name": "Bravo"},
                    {"id": "drive-a", "name": "Alpha"},
                    {"id": "drive-a", "name": "Duplicate"},
                    {"id": "", "name": "No ID"},
                    {"id": "drive-c"},
                    "not-a-dict",
                ],
                "nextPageToken": "page-2",
            }
        )

    provider = _provider(provider_module, Transport(handler))

    assert provider.list_shared_drives() == [
        {"id": "drive-a", "name": "Alpha"},
        {"id": "drive-d", "name": "alpha"},
        {"id": "drive-b", "name": "Bravo"},
        {"id": "drive-c", "name": "drive-c"},
    ]
    assert len(requests) == 2


def test_list_shared_drives_rejects_invalid_responses_and_page_tokens(
    provider_module,
):
    def invalid_list(request):
        return _json_response({"drives": {"id": "not-a-list"}})

    provider = _provider(provider_module, Transport(invalid_list))
    with pytest.raises(
        RemoteFileSystemError, match="invalid shared drive list"
    ):
        provider.list_shared_drives()

    def repeated_token(request):
        return _json_response(
            {"drives": [], "nextPageToken": "again"}
        )

    provider = _provider(provider_module, Transport(repeated_token))
    with pytest.raises(
        RemoteFileSystemError, match="repeated page token"
    ):
        provider.list_shared_drives()


def test_list_shared_drives_requires_a_sufficient_scope(provider_module):
    def handler(request):
        return urllib.error.HTTPError(
            request.full_url,
            403,
            "Forbidden",
            {},
            io.BytesIO(
                b'{"error":{"message":"Insufficient Permission: insufficient authentication scopes"}}'
            ),
        )

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(
        RemoteAuthenticationError, match="grant the required permissions"
    ):
        provider.list_shared_drives()


def test_shared_drive_mutations_use_the_shared_drive_root(provider_module):
    profile = {
        "name": "Team",
        "protocol": "gdrive",
        "shared_drive_id": "drive-123",
    }
    payloads = []

    def handler(request):
        assert _request_path(request) == "/drive/v3/files"
        assert _query(request) == {"supportsAllDrives": ["true"]}
        payloads.append(_json_body(request))
        return _json_response({"id": "new-folder"})

    provider = _provider(
        provider_module, Transport(handler), profile=profile
    )
    provider.mkdir("/Reports")
    provider.create_file("/empty.txt")
    provider.close()

    assert payloads == [
        {
            "name": "Reports",
            "mimeType": provider_module.FOLDER_MIME,
            "parents": ["drive-123"],
        },
        {
            "name": "empty.txt",
            "mimeType": "application/octet-stream",
            "parents": ["drive-123"],
        },
    ]


def test_listdir_resolves_shortcuts_to_links_and_broken_entries(
    provider_module,
):
    root_id = "my-root"
    folder_mime = provider_module.FOLDER_MIME
    shortcut_mime = provider_module.SHORTCUT_MIME
    document_mime = "application/vnd.google-apps.document"
    metadata = {
        "docs-id": {
            "id": "docs-id",
            "name": "Docs",
            "mimeType": folder_mime,
            "parents": [root_id],
            "trashed": False,
        },
        "report-id": {
            "id": "report-id",
            "name": "Report",
            "mimeType": "application/pdf",
            "size": "42",
            "parents": ["docs-id"],
            "trashed": False,
        },
        "plan-id": {
            "id": "plan-id",
            "name": "Plan",
            "mimeType": document_mime,
            "parents": ["docs-id"],
            "trashed": False,
        },
    }
    root_files = [
        {
            "id": "folder-link",
            "name": "Docs Link",
            "mimeType": shortcut_mime,
            "modifiedTime": "2026-01-02T03:04:05Z",
            "shortcutDetails": {
                "targetId": "docs-id",
                "targetMimeType": folder_mime,
            },
        },
        {
            "id": "report-link",
            "name": "Report Link",
            "mimeType": shortcut_mime,
            "shortcutDetails": {
                "targetId": "report-id",
                "targetMimeType": "application/pdf",
            },
        },
        {
            "id": "plan-link",
            "name": "Plan Link",
            "mimeType": shortcut_mime,
            "shortcutDetails": {
                "targetId": "plan-id",
                "targetMimeType": document_mime,
            },
        },
        {
            "id": "gone-link",
            "name": "Gone Link",
            "mimeType": shortcut_mime,
            "shortcutDetails": {"targetId": "gone-id"},
        },
        {"id": "empty-link", "name": "Empty Link", "mimeType": shortcut_mime},
    ]

    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files/root":
            assert query == {
                "fields": ["id"],
                "supportsAllDrives": ["true"],
            }
            return _json_response({"id": root_id})
        if path == "/drive/v3/files":
            assert query["q"] == ["'root' in parents and trashed = false"]
            assert "shortcutDetails(targetId, targetMimeType)" in query[
                "fields"
            ][0]
            return _json_response({"files": root_files})
        if path == "/drive/v3/files/gone-id":
            return urllib.error.HTTPError(
                request.full_url,
                404,
                "Not Found",
                {},
                io.BytesIO(b'{"error":{"message":"File not found"}}'),
            )
        file_id = path.rsplit("/", 1)[1]
        assert query["fields"] == [provider_module.SHORTCUT_FIELDS]
        return _json_response(metadata[file_id])

    provider = _provider(provider_module, Transport(handler))
    entries = provider.listdir("/")

    assert [entry.name for entry in entries] == [
        "Docs Link",
        "Empty Link",
        "Gone Link",
        "Plan Link",
        "Report Link",
    ]
    by_name = {entry.name: entry for entry in entries}
    folder_link = by_name["Docs Link"]
    assert folder_link.is_dir is True
    assert folder_link.is_symlink is True
    assert folder_link.is_broken_symlink is False
    assert folder_link.link_target == "/Docs"
    assert folder_link.modified_epoch > 0

    report_link = by_name["Report Link"]
    assert report_link.is_dir is False
    assert report_link.is_symlink is True
    assert report_link.is_broken_symlink is False
    assert report_link.link_target == "/Docs/Report"
    assert report_link.size == 42

    plan_link = by_name["Plan Link"]
    assert plan_link.is_dir is False
    assert plan_link.is_symlink is True
    assert plan_link.is_broken_symlink is False
    assert plan_link.link_target == "/Docs/Plan.docx"

    for name in ("Empty Link", "Gone Link"):
        broken = by_name[name]
        assert broken.is_dir is False
        assert broken.is_symlink is True
        assert broken.is_broken_symlink is True
        assert broken.link_target == ""


def test_folder_shortcut_can_be_listed_and_downloaded_through(
    provider_module,
):
    folder_mime = provider_module.FOLDER_MIME
    shortcut_mime = provider_module.SHORTCUT_MIME

    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files/report-id":
            assert query["alt"] == ["media"]
            assert query["supportsAllDrives"] == ["true"]
            return FakeResponse(b"hello")
        assert path == "/drive/v3/files"
        q = query["q"][0]
        if q == (
            "'root' in parents and name = 'Docs Link' "
            f"and mimeType = '{folder_mime}' and trashed = false"
        ):
            return _json_response({"files": []})
        if q == (
            "'root' in parents and name = 'Docs Link' "
            f"and mimeType = '{shortcut_mime}' and trashed = false"
        ):
            return _json_response(
                {
                    "files": [
                        {
                            "id": "folder-link",
                            "mimeType": shortcut_mime,
                            "shortcutDetails": {
                                "targetId": "real-docs",
                                "targetMimeType": folder_mime,
                            },
                        }
                    ]
                }
            )
        if q == "'real-docs' in parents and trashed = false":
            return _json_response(
                {
                    "files": [
                        {
                            "id": "report-id",
                            "name": "Report.txt",
                            "mimeType": "text/plain",
                            "size": "5",
                        }
                    ]
                }
            )
        if q == (
            "'real-docs' in parents and name = 'Report.txt' "
            "and trashed = false"
        ):
            return _json_response(
                {
                    "files": [
                        {
                            "id": "report-id",
                            "name": "Report.txt",
                            "mimeType": "text/plain",
                        }
                    ]
                }
            )
        raise AssertionError(q)

    provider = _provider(provider_module, Transport(handler))
    entries = provider.listdir("/Docs Link")
    assert [entry.path for entry in entries] == ["/Docs Link/Report.txt"]

    output = io.BytesIO()
    provider.download_stream("/Docs Link/Report.txt", output)
    assert output.getvalue() == b"hello"


def test_create_symlink_creates_a_shortcut_to_a_native_document(
    provider_module,
):
    folder_mime = provider_module.FOLDER_MIME
    shortcut_mime = provider_module.SHORTCUT_MIME
    document_mime = "application/vnd.google-apps.document"
    posts = []

    def handler(request):
        method = request.get_method()
        path = _request_path(request)
        query = _query(request)
        if method == "POST":
            posts.append((path, query, _json_body(request)))
            return _json_response({"id": "link-id", "mimeType": shortcut_mime})
        assert method == "GET"
        assert path == "/drive/v3/files"
        q = query["q"][0]
        if q == (
            "'root' in parents and name = 'Docs' "
            f"and mimeType = '{folder_mime}' and trashed = false"
        ):
            return _json_response({"files": [{"id": "docs-id"}]})
        if q == "'root' in parents and name = 'Docs' and trashed = false":
            return _json_response(
                {"files": [{"id": "docs-id", "name": "Docs", "mimeType": folder_mime}]}
            )
        if q == (
            "'docs-id' in parents and name = 'Plan.docx' "
            "and trashed = false"
        ):
            return _json_response({"files": []})
        if q == (
            "'docs-id' in parents and name = 'Plan' "
            f"and mimeType = '{document_mime}' and trashed = false"
        ):
            return _json_response(
                {
                    "files": [
                        {
                            "id": "doc-id",
                            "name": "Plan",
                            "mimeType": document_mime,
                        }
                    ]
                }
            )
        raise AssertionError(q)

    provider = _provider(provider_module, Transport(handler))
    provider.create_symlink("/Plan Link", "Docs/Plan.docx")

    assert posts == [
        (
            "/drive/v3/files",
            {"supportsAllDrives": ["true"]},
            {
                "name": "Plan Link",
                "mimeType": shortcut_mime,
                "parents": ["root"],
                "shortcutDetails": {"targetId": "doc-id"},
            },
        )
    ]


def test_create_symlink_rejects_missing_targets_and_root(provider_module):
    calls = []

    def handler(request):
        calls.append(_request_path(request))
        return _json_response({"files": []})

    provider = _provider(provider_module, Transport(handler))

    with pytest.raises(RemoteFileSystemError, match="root folder"):
        provider.create_symlink("/", "Docs")
    with pytest.raises(RemoteFileSystemError, match="without a target"):
        provider.create_symlink("/link", "  ")
    with pytest.raises(RemoteFileSystemError, match="link target not found"):
        provider.create_symlink("/link", "Missing.txt")
    assert len(calls) == 1


def test_upload_rejects_overwriting_a_shortcut(provider_module):
    shortcuts = [
        {
            "id": "link-id",
            "name": "link",
            "mimeType": provider_module.SHORTCUT_MIME,
            "shortcutDetails": {"targetId": "target-id"},
        }
    ]

    def handler(request):
        assert request.get_method() == "GET"
        return _json_response({"files": shortcuts})

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(RemoteFileSystemError, match="cannot overwrite the shortcut"):
        provider.upload_stream(io.BytesIO(b"data"), "/link")


def _permission_file_handler(file_id="file-1", permissions_pages=None):
    """Fake handler that resolves ``/file.txt`` and serves permissions."""

    pages = list(permissions_pages or [])

    def handler(request):
        method = request.get_method()
        path = _request_path(request)
        query = _query(request)
        if method == "GET" and path == "/drive/v3/files":
            assert query["q"] == [
                "'root' in parents and name = 'file.txt' and trashed = false"
            ]
            return _json_response(
                {
                    "files": [
                        {
                            "id": file_id,
                            "name": "file.txt",
                            "mimeType": "text/plain",
                        }
                    ]
                }
            )
        assert method == "GET"
        assert path == f"/drive/v3/files/{file_id}/permissions"
        assert query["supportsAllDrives"] == ["true"]
        assert query["pageSize"] == ["100"]
        assert query["fields"] == [
            "nextPageToken, permissions(id, type, role, emailAddress, "
            "domain, displayName, deleted, pendingOwner, allowFileDiscovery, "
            "expirationTime, permissionDetails(permissionType, "
            "inheritedFrom, role, inherited))"
        ]
        return pages.pop(0)

    return handler


def test_list_permissions_paginates_and_maps_drive_fields(provider_module):
    pages = [
        _json_response(
            {
                "permissions": [
                    {
                        "id": "perm-user",
                        "type": "user",
                        "role": "owner",
                        "emailAddress": "owner@example.com",
                        "displayName": "Owner",
                    },
                    "not-a-dict",
                    {"type": "user", "role": "reader"},
                ],
                "nextPageToken": "page-2",
            }
        ),
        _json_response(
            {
                "permissions": [
                    {
                        "id": "perm-group",
                        "type": "group",
                        "role": "writer",
                        "emailAddress": "team@example.com",
                        "deleted": True,
                    },
                    {
                        "id": "perm-domain",
                        "type": "domain",
                        "role": "commenter",
                        "domain": "Example.COM",
                        "pendingOwner": True,
                        "allowFileDiscovery": True,
                    },
                    {
                        "id": "perm-link",
                        "type": "anyone",
                        "role": "reader",
                        "allowFileDiscovery": False,
                    },
                ]
            }
        ),
    ]
    transport = Transport(_permission_file_handler(permissions_pages=pages))
    provider = _provider(provider_module, transport)

    permissions = provider.list_permissions("/file.txt")

    assert [permission.id for permission in permissions] == [
        "perm-user",
        "perm-group",
        "perm-domain",
        "perm-link",
    ]
    assert all(isinstance(item, RemotePermission) for item in permissions)
    owner, group, domain, link = permissions
    assert (owner.type, owner.role, owner.email_address) == (
        "user",
        "owner",
        "owner@example.com",
    )
    assert owner.display_name == "Owner"
    assert group.deleted is True
    assert domain.domain == "example.com"
    assert domain.pending_owner is True
    assert domain.allow_file_discovery is True
    assert link.type == "anyone"
    assert link.allow_file_discovery is False
    assert transport.requests[2].full_url.endswith("pageToken=page-2")


def test_list_permissions_rejects_invalid_responses_and_page_tokens(
    provider_module,
):
    def invalid_list(request):
        return _permission_file_handler(
            permissions_pages=[_json_response({"permissions": "nope"})]
        )(request)

    provider = _provider(provider_module, Transport(invalid_list))
    with pytest.raises(
        RemoteFileSystemError, match="invalid permission list"
    ):
        provider.list_permissions("/file.txt")

    def repeated_token(request):
        return _permission_file_handler(
            permissions_pages=[
                _json_response(
                    {"permissions": [], "nextPageToken": "again"}
                )
            ]
        )(request)

    provider = _provider(provider_module, Transport(repeated_token))
    with pytest.raises(
        RemoteFileSystemError, match="repeated page token"
    ):
        provider.list_permissions("/file.txt")


def test_create_permission_posts_users_groups_domains_and_links(
    provider_module,
):
    requests = []

    def handler(request):
        method = request.get_method()
        path = _request_path(request)
        if method == "GET":
            return _permission_file_handler()(request)
        requests.append(request)
        assert method == "POST"
        assert path == "/drive/v3/files/file-1/permissions"
        payload = _json_body(request)
        return _json_response(
            {
                "id": f"perm-{payload['type']}",
                "type": payload["type"],
                "role": payload["role"],
                "emailAddress": payload.get("emailAddress", ""),
                "domain": payload.get("domain", ""),
                "allowFileDiscovery": payload.get(
                    "allowFileDiscovery", False
                ),
            }
        )

    provider = _provider(provider_module, Transport(handler))

    user = provider.create_permission(
        "/file.txt",
        "user",
        "writer",
        email_address="alice@example.com",
        send_notification_email=False,
    )
    group = provider.create_permission(
        "/file.txt",
        "group",
        "commenter",
        email_address="team@example.com",
    )
    domain = provider.create_permission(
        "/file.txt",
        "domain",
        "reader",
        domain="Example.COM",
        allow_file_discovery=True,
    )
    link = provider.create_permission(
        "/file.txt", "anyone", "reader", allow_file_discovery=True
    )
    owner = provider.create_permission(
        "/file.txt", "user", "owner", email_address="new@example.com"
    )

    assert [item.id for item in (user, group, domain, link, owner)] == [
        "perm-user",
        "perm-group",
        "perm-domain",
        "perm-anyone",
        "perm-user",
    ]
    assert domain.domain == "example.com"
    assert _json_body(requests[0]) == {
        "type": "user",
        "role": "writer",
        "emailAddress": "alice@example.com",
    }
    assert _query(requests[0])["sendNotificationEmail"] == ["false"]
    assert "transferOwnership" not in _query(requests[0])
    assert _query(requests[1]) == {
        "supportsAllDrives": ["true"],
        "fields": [
            "id, type, role, emailAddress, domain, displayName, deleted, "
            "pendingOwner, allowFileDiscovery, expirationTime, "
            "permissionDetails(permissionType, inheritedFrom, role, "
            "inherited)"
        ],
        "sendNotificationEmail": ["true"],
    }
    assert _json_body(requests[2]) == {
        "type": "domain",
        "role": "reader",
        "domain": "example.com",
        "allowFileDiscovery": True,
    }
    assert "sendNotificationEmail" not in _query(requests[2])
    assert _json_body(requests[3]) == {
        "type": "anyone",
        "role": "reader",
        "allowFileDiscovery": True,
    }
    assert _query(requests[4])["transferOwnership"] == ["true"]


def test_create_permission_is_not_retried(provider_module):
    calls = []

    def handler(request):
        calls.append(request)
        if request.get_method() == "GET":
            return _permission_file_handler()(request)
        return urllib.error.HTTPError(
            request.full_url,
            503,
            "Service Unavailable",
            {},
            io.BytesIO(b"{}"),
        )

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(RemoteFileSystemError, match="HTTP 503"):
        provider.create_permission(
            "/file.txt", "user", "reader", email_address="a@b.com"
        )
    assert len(calls) == 2


def test_update_and_delete_permission_use_permission_endpoints(
    provider_module,
):
    requests = []

    def handler(request):
        method = request.get_method()
        path = _request_path(request)
        if method == "GET" and path == "/drive/v3/files":
            return _permission_file_handler()(request)
        requests.append(request)
        if method == "PATCH":
            assert path == "/drive/v3/files/file-1/permissions/perm-1"
            assert _json_body(request) == {"role": "owner"}
            return _json_response(
                {
                    "id": "perm-1",
                    "type": "user",
                    "role": "owner",
                    "emailAddress": "alice@example.com",
                }
            )
        assert method == "DELETE"
        assert path == "/drive/v3/files/file-1/permissions/perm-1"
        return FakeResponse(b"", status=204)

    provider = _provider(provider_module, Transport(handler))

    updated = provider.update_permission("/file.txt", "perm-1", "owner")
    assert updated.id == "perm-1"
    assert updated.role == "owner"
    assert _query(requests[0])["transferOwnership"] == ["true"]
    assert _query(requests[0])["supportsAllDrives"] == ["true"]

    provider.delete_permission("/file.txt", "perm-1")
    assert requests[1].get_method() == "DELETE"
    assert _query(requests[1])["supportsAllDrives"] == ["true"]


def test_permission_operations_validate_input_before_network(provider_module):
    def handler(request):
        raise AssertionError("network must not be called")

    provider = _provider(provider_module, Transport(handler))

    with pytest.raises(RemoteFileSystemError, match="root folder"):
        provider.list_permissions("/")
    with pytest.raises(RemoteFileSystemError, match="permission type"):
        provider.create_permission("/file.txt", "person", "reader")
    with pytest.raises(RemoteFileSystemError, match="permission role"):
        provider.create_permission("/file.txt", "anyone", "admin")
    with pytest.raises(RemoteFileSystemError, match="email address"):
        provider.create_permission("/file.txt", "user", "reader")
    with pytest.raises(RemoteFileSystemError, match="requires a domain"):
        provider.create_permission("/file.txt", "domain", "reader")
    with pytest.raises(RemoteFileSystemError, match="permission ID"):
        provider.update_permission("/file.txt", "", "reader")
    with pytest.raises(RemoteFileSystemError, match="permission ID"):
        provider.delete_permission("/file.txt", "")


def test_permission_operations_follow_shortcut_targets(provider_module):
    requests = []

    def handler(request):
        method = request.get_method()
        path = _request_path(request)
        query = _query(request)
        requests.append(request)
        if method == "GET" and path == "/drive/v3/files":
            assert query["q"] == [
                "'root' in parents and name = 'link' and trashed = false"
            ]
            return _json_response(
                {
                    "files": [
                        {
                            "id": "shortcut-1",
                            "name": "link",
                            "mimeType": provider_module.SHORTCUT_MIME,
                            "shortcutDetails": {
                                "targetId": "target-1",
                                "targetMimeType": "text/plain",
                            },
                        }
                    ]
                }
            )
        if method == "GET" and path == "/drive/v3/files/target-1":
            return _json_response(
                {
                    "id": "target-1",
                    "name": "file.txt",
                    "mimeType": "text/plain",
                    "trashed": False,
                }
            )
        assert method == "GET"
        assert path == "/drive/v3/files/target-1/permissions"
        return _json_response({"permissions": []})

    provider = _provider(provider_module, Transport(handler))

    assert provider.list_permissions("/link") == []
    assert [ _request_path(request) for request in requests ] == [
        "/drive/v3/files",
        "/drive/v3/files/target-1",
        "/drive/v3/files/target-1/permissions",
    ]


@pytest.mark.parametrize(
    "filename, native_mime, source_mime",
    [
        (
            "Plan.docx",
            "application/vnd.google-apps.document",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        (
            "Budget.xlsx",
            "application/vnd.google-apps.spreadsheet",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        (
            "Slides.pptx",
            "application/vnd.google-apps.presentation",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ),
        (
            "Diagram.png",
            "application/vnd.google-apps.drawing",
            "image/png",
        ),
    ],
)
def test_upload_with_conversion_imports_native_google_formats(
    provider_module, filename, native_mime, source_mime
):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        if method == "GET":
            return _json_response({"files": []})
        if method == "POST":
            assert _request_path(request) == "/upload/drive/v3/files"
            assert _header(request, "X-Upload-Content-Type") == source_mime
            base_name = filename.rsplit(".", 1)[0]
            assert _json_body(request) == {
                "name": base_name,
                "parents": ["root"],
                "mimeType": native_mime,
            }
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/native"},
            )
        assert method == "PUT"
        assert request.data == b"payload"
        return _json_response({"id": "native-id"})

    provider = _provider(
        provider_module, Transport(handler), convert_uploads=True
    )

    written = provider.upload_stream(
        io.BytesIO(b"payload"), f"/{filename}"
    )

    assert written == 7
    assert [request.get_method() for request in requests] == [
        "GET",
        "GET",
        "POST",
        "PUT",
    ]


def test_upload_without_conversion_keeps_office_file_as_binary(
    provider_module,
):
    def handler(request):
        method = request.get_method()
        if method == "GET":
            return _json_response({"files": []})
        if method == "POST":
            assert _header(request, "X-Upload-Content-Type") == (
                "application/octet-stream"
            )
            assert _json_body(request) == {
                "name": "Plan.docx",
                "parents": ["root"],
                "mimeType": "application/octet-stream",
            }
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/binary"},
            )
        assert method == "PUT"
        return _json_response({"id": "binary-id"})

    provider = _provider(provider_module, Transport(handler))

    assert provider.upload_stream(io.BytesIO(b"data"), "/Plan.docx") == 4


def test_upload_overwrites_existing_native_document_by_import(provider_module):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        query = _query(request)
        if method == "GET":
            if query["q"] == [
                "'root' in parents and name = 'Report.docx' and trashed = false"
            ]:
                return _json_response({"files": []})
            assert query["q"] == [
                "'root' in parents and name = 'Report' "
                "and mimeType = 'application/vnd.google-apps.document' "
                "and trashed = false"
            ]
            return _json_response(
                {
                    "files": [
                        {
                            "id": "doc-id",
                            "name": "Report",
                            "mimeType": "application/vnd.google-apps.document",
                        }
                    ]
                }
            )
        if method == "PATCH":
            assert _request_path(request) == (
                "/upload/drive/v3/files/doc-id"
            )
            assert _query(request) == {
                "uploadType": ["resumable"],
                "supportsAllDrives": ["true"],
            }
            assert _header(request, "X-Upload-Content-Type") == (
                "application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document"
            )
            assert _json_body(request) == {
                "name": "Report",
                "mimeType": "application/vnd.google-apps.document",
            }
            return FakeResponse(
                b"",
                status=200,
                headers={"Location": "https://upload.example/update"},
            )
        assert method == "PUT"
        assert request.data == b"new docx"
        return _json_response({"id": "doc-id"})

    provider = _provider(provider_module, Transport(handler))

    written = provider.upload_stream(
        io.BytesIO(b"new docx"), "/Report.docx"
    )

    assert written == 8
    assert [request.get_method() for request in requests] == [
        "GET",
        "GET",
        "PATCH",
        "PUT",
    ]


def test_upload_rejects_resuming_into_native_document(provider_module):
    def handler(request):
        query = _query(request)
        if query["q"] == [
            "'root' in parents and name = 'Report.docx' and trashed = false"
        ]:
            return _json_response({"files": []})
        return _json_response(
            {
                "files": [
                    {
                        "id": "doc-id",
                        "name": "Report",
                        "mimeType": "application/vnd.google-apps.document",
                    }
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))

    with pytest.raises(
        RemoteFileSystemError, match="cannot resume an upload into the native"
    ):
        provider.upload_stream(
            io.BytesIO(b"data"), "/Report.docx", offset=2
        )


def test_lookup_chooses_most_recent_duplicate_across_pages(provider_module):
    seen_queries = []

    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files/newest":
            assert query["alt"] == ["media"]
            return FakeResponse(b"latest")
        assert path == "/drive/v3/files"
        seen_queries.append(query)
        assert query["q"] == [
            "'root' in parents and name = 'report.txt' and trashed = false"
        ]
        assert query["pageSize"] == ["1000"]
        if query.get("pageToken") == ["page-2"]:
            return _json_response(
                {
                    "files": [
                        {
                            "id": "newest",
                            "name": "report.txt",
                            "mimeType": "text/plain",
                            "modifiedTime": "2026-02-02T00:00:00Z",
                        },
                        {
                            "id": "middle",
                            "name": "report.txt",
                            "mimeType": "text/plain",
                            "modifiedTime": "2026-01-15T00:00:00Z",
                        },
                    ]
                }
            )
        return _json_response(
            {
                "files": [
                    {
                        "id": "oldest",
                        "name": "report.txt",
                        "mimeType": "text/plain",
                        "modifiedTime": "2026-01-01T00:00:00Z",
                    }
                ],
                "nextPageToken": "page-2",
            }
        )

    provider = _provider(provider_module, Transport(handler))
    output = io.BytesIO()

    written = provider.download_stream("/report.txt", output)

    assert written == 6
    assert output.getvalue() == b"latest"
    assert [query.get("pageToken") for query in seen_queries] == [
        None,
        ["page-2"],
    ]


def test_lookup_tie_breaks_duplicate_names_by_file_id(provider_module):
    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files/a-id":
            assert query["alt"] == ["media"]
            return FakeResponse(b"chosen")
        return _json_response(
            {
                "files": [
                    {
                        "id": "z-id",
                        "name": "same.txt",
                        "mimeType": "text/plain",
                        "modifiedTime": "2026-01-01T00:00:00Z",
                    },
                    {
                        "id": "a-id",
                        "name": "same.txt",
                        "mimeType": "text/plain",
                        "modifiedTime": "2026-01-01T00:00:00Z",
                    },
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))
    output = io.BytesIO()

    provider.download_stream("/same.txt", output)

    assert output.getvalue() == b"chosen"


def test_listdir_collapses_duplicate_display_names_to_canonical(
    provider_module,
):
    def handler(request):
        return _json_response(
            {
                "files": [
                    {
                        "id": "old-copy",
                        "name": "report.txt",
                        "mimeType": "text/plain",
                        "size": "1",
                        "modifiedTime": "2026-01-01T00:00:00Z",
                    },
                    {
                        "id": "new-copy",
                        "name": "report.txt",
                        "mimeType": "text/plain",
                        "size": "9",
                        "modifiedTime": "2026-01-05T00:00:00Z",
                    },
                    {
                        "id": "plain-docx",
                        "name": "Notes.docx",
                        "mimeType": (
                            "application/vnd.openxmlformats-officedocument."
                            "wordprocessingml.document"
                        ),
                        "size": "4",
                        "modifiedTime": "2026-01-01T00:00:00Z",
                    },
                    {
                        "id": "native-doc",
                        "name": "Notes",
                        "mimeType": "application/vnd.google-apps.document",
                        "modifiedTime": "2026-02-01T00:00:00Z",
                    },
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))
    entries = provider.listdir("/")

    assert [(entry.name, entry.path) for entry in entries] == [
        ("Notes.docx", "/Notes.docx"),
        ("report.txt", "/report.txt"),
    ]
    by_name = {entry.name: entry for entry in entries}
    assert by_name["report.txt"].size == 9
    assert by_name["report.txt"].modified.startswith("2026-01-05")
    assert by_name["Notes.docx"].modified.startswith("2026-01-01")


def test_duplicate_folder_names_choose_most_recent_for_navigation(
    provider_module,
):
    folder_mime = provider_module.FOLDER_MIME

    def handler(request):
        query = _query(request)
        q = query["q"][0]
        if q == (
            "'root' in parents and name = 'Docs' "
            f"and mimeType = '{folder_mime}' and trashed = false"
        ):
            return _json_response(
                {
                    "files": [
                        {
                            "id": "old-docs",
                            "name": "Docs",
                            "mimeType": folder_mime,
                            "modifiedTime": "2026-01-01T00:00:00Z",
                        },
                        {
                            "id": "new-docs",
                            "name": "Docs",
                            "mimeType": folder_mime,
                            "modifiedTime": "2026-03-01T00:00:00Z",
                        },
                    ]
                }
            )
        assert q == "'new-docs' in parents and trashed = false"
        return _json_response(
            {
                "files": [
                    {
                        "id": "inside",
                        "name": "inside.txt",
                        "mimeType": "text/plain",
                    }
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))
    entries = provider.listdir("/Docs")

    assert [entry.path for entry in entries] == ["/Docs/inside.txt"]


def test_duplicate_native_documents_export_the_most_recent_entry(
    provider_module,
):
    document_mime = "application/vnd.google-apps.document"

    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files/native-new/export":
            assert query["mimeType"] == [
                "application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document"
            ]
            return FakeResponse(b"docx-bytes")
        q = query["q"][0]
        if q == "'root' in parents and name = 'Report.docx' and trashed = false":
            return _json_response({"files": []})
        assert q == (
            "'root' in parents and name = 'Report' "
            f"and mimeType = '{document_mime}' and trashed = false"
        )
        return _json_response(
            {
                "files": [
                    {
                        "id": "native-old",
                        "name": "Report",
                        "mimeType": document_mime,
                        "modifiedTime": "2026-01-01T00:00:00Z",
                    },
                    {
                        "id": "native-new",
                        "name": "Report",
                        "mimeType": document_mime,
                        "modifiedTime": "2026-04-01T00:00:00Z",
                    },
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))
    output = io.BytesIO()

    written = provider.download_stream("/Report.docx", output)

    assert written == 10
    assert output.getvalue() == b"docx-bytes"


def test_duplicate_shortcuts_choose_most_recent_folder_target(
    provider_module,
):
    folder_mime = provider_module.FOLDER_MIME
    shortcut_mime = provider_module.SHORTCUT_MIME

    def handler(request):
        query = _query(request)
        q = query["q"][0]
        if q == (
            "'root' in parents and name = 'Docs Link' "
            f"and mimeType = '{folder_mime}' and trashed = false"
        ):
            return _json_response({"files": []})
        if q == (
            "'root' in parents and name = 'Docs Link' "
            f"and mimeType = '{shortcut_mime}' and trashed = false"
        ):
            return _json_response(
                {
                    "files": [
                        {
                            "id": "link-old",
                            "name": "Docs Link",
                            "mimeType": shortcut_mime,
                            "modifiedTime": "2026-01-01T00:00:00Z",
                            "shortcutDetails": {
                                "targetId": "target-old",
                                "targetMimeType": folder_mime,
                            },
                        },
                        {
                            "id": "link-new",
                            "name": "Docs Link",
                            "mimeType": shortcut_mime,
                            "modifiedTime": "2026-05-01T00:00:00Z",
                            "shortcutDetails": {
                                "targetId": "target-new",
                                "targetMimeType": folder_mime,
                            },
                        },
                    ]
                }
            )
        assert q == "'target-new' in parents and trashed = false"
        return _json_response(
            {
                "files": [
                    {
                        "id": "inside",
                        "name": "inside.txt",
                        "mimeType": "text/plain",
                    }
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))
    entries = provider.listdir("/Docs Link")

    assert [entry.path for entry in entries] == [
        "/Docs Link/inside.txt"
    ]


def test_remove_processes_duplicate_names_one_canonical_entry_at_a_time(
    provider_module,
):
    files = [
        {
            "id": "old-copy",
            "name": "report.txt",
            "mimeType": "text/plain",
            "modifiedTime": "2026-01-01T00:00:00Z",
        },
        {
            "id": "new-copy",
            "name": "report.txt",
            "mimeType": "text/plain",
            "modifiedTime": "2026-01-05T00:00:00Z",
        },
    ]
    deleted = []

    def handler(request):
        method = request.get_method()
        query = _query(request)
        if method == "DELETE":
            file_id = _request_path(request).rsplit("/", 1)[1]
            deleted.append(file_id)
            files[:] = [item for item in files if item["id"] != file_id]
            return FakeResponse(b"", status=204)
        assert query["q"] == [
            "'root' in parents and name = 'report.txt' and trashed = false"
        ]
        return _json_response({"files": list(files)})

    provider = _provider(provider_module, Transport(handler))

    provider.remove("/report.txt")
    provider.remove("/report.txt")

    assert deleted == ["new-copy", "old-copy"]
    assert files == []


def test_get_share_link_follows_shortcuts_and_returns_web_view_link(
    provider_module,
):
    link = "https://drive.google.com/file/d/target-id/view"
    requests = []

    def handler(request):
        requests.append(request)
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files":
            assert query["q"] == [
                "'root' in parents and name = 'link.txt' and trashed = false"
            ]
            return _json_response(
                {
                    "files": [
                        {
                            "id": "shortcut-id",
                            "name": "link.txt",
                            "mimeType": provider_module.SHORTCUT_MIME,
                            "shortcutDetails": {
                                "targetId": "target-id",
                                "targetMimeType": "text/plain",
                            },
                        }
                    ]
                }
            )
        assert path == "/drive/v3/files/target-id"
        if query.get("fields") == [provider_module.SHORTCUT_FIELDS]:
            return _json_response(
                {
                    "id": "target-id",
                    "name": "file.txt",
                    "mimeType": "text/plain",
                    "trashed": False,
                }
            )
        assert query["fields"] == ["id, webViewLink"]
        assert query["supportsAllDrives"] == ["true"]
        return _json_response({"id": "target-id", "webViewLink": link})

    provider = _provider(provider_module, Transport(handler))

    assert provider.get_share_link("/link.txt") == link
    assert len(requests) == 3


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"webViewLink": ""},
        {"webViewLink": "   "},
        {"webViewLink": "javascript:alert(1)"},
        {"webViewLink": "relative/path"},
        {"webViewLink": 42},
    ],
)
def test_get_share_link_rejects_invalid_provider_responses(
    provider_module, payload
):
    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files":
            return _json_response(
                {
                    "files": [
                        {
                            "id": "file-id",
                            "name": "file.txt",
                            "mimeType": "text/plain",
                        }
                    ]
                }
            )
        assert path == "/drive/v3/files/file-id"
        assert query["fields"] == ["id, webViewLink"]
        return _json_response(payload)

    provider = _provider(provider_module, Transport(handler))

    with pytest.raises(RemoteFileSystemError, match="sharing link"):
        provider.get_share_link("/file.txt")


def test_get_share_link_rejects_the_profile_root_without_network(
    provider_module,
):
    def handler(request):
        raise AssertionError("network must not be called")

    provider = _provider(provider_module, Transport(handler))

    with pytest.raises(RemoteFileSystemError, match="share the root folder"):
        provider.get_share_link("/")


def test_configured_export_formats_fall_back_to_defaults(provider_module):
    def handler(request):
        raise AssertionError("network must not be called")

    provider = _provider(
        provider_module,
        Transport(handler),
        document_export_format="invalid",
        spreadsheet_export_format="",
        presentation_export_format=None,
        drawing_export_format="DOCX",
    )

    assert provider._export_formats == provider_module.NATIVE_EXPORT_FORMATS


def test_listdir_uses_configured_export_extensions(provider_module):
    def handler(request):
        assert _request_path(request) == "/drive/v3/files"
        return _json_response(
            {
                "files": [
                    {
                        "id": "doc-id",
                        "name": "Report",
                        "mimeType": "application/vnd.google-apps.document",
                    },
                    {
                        "id": "sheet-id",
                        "name": "Budget",
                        "mimeType": "application/vnd.google-apps.spreadsheet",
                    },
                    {
                        "id": "slide-id",
                        "name": "Deck",
                        "mimeType": "application/vnd.google-apps.presentation",
                    },
                    {
                        "id": "draw-id",
                        "name": "Diagram",
                        "mimeType": "application/vnd.google-apps.drawing",
                    },
                ]
            }
        )

    provider = _provider(
        provider_module,
        Transport(handler),
        document_export_format="pdf",
        spreadsheet_export_format="csv",
        presentation_export_format="odp",
        drawing_export_format="svg",
    )

    entries = provider.listdir("/")

    assert {entry.name for entry in entries} == {
        "Report.pdf",
        "Budget.csv",
        "Deck.odp",
        "Diagram.svg",
    }


def test_download_native_document_uses_configured_export_format(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files":
            q = query["q"][0]
            if q == "'root' in parents and name = 'Report.pdf' and trashed = false":
                return _json_response({"files": []})
            assert q == (
                "'root' in parents and name = 'Report' and mimeType = "
                "'application/vnd.google-apps.document' and trashed = false"
            )
            return _json_response(
                {
                    "files": [
                        {
                            "id": "doc-id",
                            "name": "Report",
                            "mimeType": "application/vnd.google-apps.document",
                        }
                    ]
                }
            )
        assert path == "/drive/v3/files/doc-id/export"
        assert query == {"mimeType": ["application/pdf"]}
        return FakeResponse(b"%PDF-1.7")

    provider = _provider(
        provider_module,
        Transport(handler),
        document_export_format="pdf",
    )
    output = io.BytesIO()

    written = provider.download_stream("/Report.pdf", output)

    assert written == 8
    assert output.getvalue() == b"%PDF-1.7"
    assert len(requests) == 3


def test_configured_export_extension_controls_native_document_rename(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        if method == "GET":
            query = _query(request)["q"][0]
            if query == (
                "'root' in parents and name = 'Doc.pdf' and trashed = false"
            ):
                return _json_response({"files": []})
            assert "name = 'Doc'" in query
            assert "mimeType = 'application/vnd.google-apps.document'" in query
            return _json_response(
                {
                    "files": [
                        {
                            "id": "doc-id",
                            "name": "Doc",
                            "mimeType": "application/vnd.google-apps.document",
                        }
                    ]
                }
            )
        assert method == "PATCH"
        assert _request_path(request) == "/drive/v3/files/doc-id"
        assert _json_body(request) == {"name": "New"}
        return _json_response({"id": "doc-id"})

    provider = _provider(
        provider_module,
        Transport(handler),
        document_export_format="pdf",
    )

    provider.rename("/Doc.pdf", "/New.pdf")
    assert len(requests) == 3

    requests.clear()
    with pytest.raises(
        RemoteFileSystemError,
        match="document names must end with '.pdf'",
    ):
        provider.rename("/Doc.pdf", "/New")
    assert all(request.get_method() == "GET" for request in requests)


def test_lookup_shared_export_extension_chooses_newest_native_document(
    provider_module,
):
    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files":
            q = query["q"][0]
            if q == "'root' in parents and name = 'Report.pdf' and trashed = false":
                return _json_response({"files": []})
            if "mimeType = 'application/vnd.google-apps.document'" in q:
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "doc-old",
                                "name": "Report",
                                "mimeType": "application/vnd.google-apps.document",
                                "modifiedTime": "2026-01-01T00:00:00Z",
                            }
                        ]
                    }
                )
            if "mimeType = 'application/vnd.google-apps.spreadsheet'" in q:
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "sheet-new",
                                "name": "Report",
                                "mimeType": "application/vnd.google-apps.spreadsheet",
                                "modifiedTime": "2026-02-01T00:00:00Z",
                            }
                        ]
                    }
                )
            raise AssertionError(q)
        assert path == "/drive/v3/files/sheet-new/export"
        assert query == {"mimeType": ["application/pdf"]}
        return FakeResponse(b"%PDF")

    provider = _provider(
        provider_module,
        Transport(handler),
        document_export_format="pdf",
        spreadsheet_export_format="pdf",
    )
    output = io.BytesIO()

    assert provider.download_stream("/Report.pdf", output) == 4
    assert output.getvalue() == b"%PDF"


def test_upload_rejects_overwriting_native_document_with_export_only_format(
    provider_module,
):
    def handler(request):
        assert request.get_method() == "GET"
        q = _query(request)["q"][0]
        if q == "'root' in parents and name = 'Report.pdf' and trashed = false":
            return _json_response({"files": []})
        return _json_response(
            {
                "files": [
                    {
                        "id": "doc-id",
                        "name": "Report",
                        "mimeType": "application/vnd.google-apps.document",
                    }
                ]
            }
        )

    provider = _provider(
        provider_module,
        Transport(handler),
        document_export_format="pdf",
    )

    with pytest.raises(
        RemoteFileSystemError,
        match="cannot overwrite the native Google document",
    ):
        provider.upload_stream(io.BytesIO(b"%PDF"), "/Report.pdf")


def test_drive_supports_trash_and_lists_top_level_entries(provider_module):
    pages = [
        _json_response(
            {
                "files": [
                    {
                        "id": "folder-1",
                        "name": "Docs",
                        "mimeType": "application/vnd.google-apps.folder",
                        "modifiedTime": "2026-01-02T03:04:05Z",
                        "parents": ["root"],
                    },
                    {
                        "id": "child-1",
                        "name": "inside.txt",
                        "mimeType": "text/plain",
                        "size": "12",
                        "parents": ["folder-1"],
                    },
                    {
                        "id": "file-z",
                        "name": "zeta.txt",
                        "mimeType": "text/plain",
                        "size": "2048",
                        "modifiedTime": "2026-01-04T05:06:07Z",
                        "parents": ["root"],
                    },
                    {
                        "id": "bad-name",
                        "name": "../escape",
                        "mimeType": "text/plain",
                        "parents": ["root"],
                    },
                    "not-a-dict",
                    {"name": "missing-id", "mimeType": "text/plain"},
                ],
                "nextPageToken": "page-2",
            }
        ),
        _json_response(
            {
                "files": [
                    {
                        "id": "file-a",
                        "name": "alpha.txt",
                        "mimeType": "text/plain",
                        "size": "10",
                        "parents": ["root"],
                    },
                    {
                        "id": "doc-1",
                        "name": "Report",
                        "mimeType": (
                            "application/vnd.google-apps.document"
                        ),
                        "parents": ["root"],
                    },
                    {
                        "id": "shortcut-folder",
                        "name": "Shortcut",
                        "mimeType": (
                            "application/vnd.google-apps.shortcut"
                        ),
                        "parents": ["root"],
                        "shortcutDetails": {
                            "targetMimeType": (
                                "application/vnd.google-apps.folder"
                            )
                        },
                    },
                    {
                        "id": "nested-child",
                        "name": "nested.txt",
                        "mimeType": "text/plain",
                        "parents": ["folder-1"],
                    },
                ]
            }
        ),
    ]

    def handler(request):
        assert request.get_method() == "GET"
        assert _request_path(request) == "/drive/v3/files"
        query = _query(request)
        assert query["q"] == ["trashed = true"]
        assert query["supportsAllDrives"] == ["true"]
        assert query["includeItemsFromAllDrives"] == ["true"]
        assert "parents" in query["fields"][0]
        assert "shortcutDetails(targetMimeType)" in query["fields"][0]
        if query.get("pageToken") == ["page-2"]:
            return pages[1]
        return pages[0]

    transport = Transport(handler)
    provider = _provider(provider_module, transport)

    assert provider.supports_trash() is True
    entries = provider.list_trash()

    assert [(entry.id, entry.name, entry.is_dir) for entry in entries] == [
        ("folder-1", "Docs", True),
        ("shortcut-folder", "Shortcut", True),
        ("file-a", "alpha.txt", False),
        ("doc-1", "Report.docx", False),
        ("file-z", "zeta.txt", False),
    ]
    assert all(isinstance(entry, RemoteTrashEntry) for entry in entries)
    assert entries[0].size == 0
    assert entries[1].size == 0
    assert entries[3].size == 0
    assert entries[4].size == 2048
    assert entries[4].modified != ""
    assert entries[4].modified_epoch > 0
    assert entries[0].modified_epoch > 0
    assert len(transport.requests) == 2


def test_list_trash_uses_the_shared_drive_scope_and_rejects_bad_pages(
    provider_module,
):
    def handler(request):
        query = _query(request)
        assert query["q"] == ["trashed = true"]
        assert query["corpora"] == ["drive"]
        assert query["driveId"] == ["drive-123"]
        return _json_response({"files": []})

    provider = _provider(
        provider_module,
        Transport(handler),
        profile={
            "name": "Shared",
            "protocol": "gdrive",
            "shared_drive_id": "drive-123",
        },
    )
    assert provider.list_trash() == []

    repeated = iter(
        [
            _json_response(
                {"files": [], "nextPageToken": "same"}
            ),
            _json_response(
                {"files": [], "nextPageToken": "same"}
            ),
        ]
    )
    provider = _provider(
        provider_module, Transport(lambda request: next(repeated))
    )
    with pytest.raises(RemoteFileSystemError, match="repeated page token"):
        provider.list_trash()

    provider = _provider(
        provider_module,
        Transport(
            lambda request: _json_response({"files": "invalid"})
        ),
    )
    with pytest.raises(RemoteFileSystemError, match="invalid file list"):
        provider.list_trash()


def test_trash_patches_entries_without_recursing_and_clears_caches(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        query = _query(request)
        if method == "GET":
            if "name = 'file.txt'" in query["q"][0]:
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "file-1",
                                "mimeType": "text/plain",
                            }
                        ]
                    }
                )
            if "name = 'Docs'" in query["q"][0]:
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "folder-1",
                                "mimeType": (
                                    "application/vnd.google-apps.folder"
                                ),
                            }
                        ]
                    }
                )
            return _json_response({"files": []})
        assert method == "PATCH"
        assert query == {"supportsAllDrives": ["true"]}
        assert _json_body(request) == {"trashed": True}
        headers = {key.lower(): value for key, value in _headers(request).items()}
        assert headers.get("content-type") == "application/json; charset=UTF-8"
        return _json_response({})

    provider = _provider(provider_module, Transport(handler))
    provider._file_cache["stale"] = {"id": "stale"}
    provider.trash("/file.txt")

    assert "stale" not in provider._file_cache
    assert _request_path(requests[-1]) == "/drive/v3/files/file-1"
    # A file trash does not invalidate folder names.
    provider._folder_cache["/Docs"] = "folder-1"
    provider.trash("/Docs", is_dir=True)

    assert _request_path(requests[-1]) == "/drive/v3/files/folder-1"
    assert provider._folder_cache == {"/": "root"}
    assert len(requests) == 4

    with pytest.raises(RemoteFileSystemError, match="root folder"):
        provider.trash("/")
    with pytest.raises(RemoteFileSystemError, match="file not found"):
        provider.trash("/missing.txt")


def test_restore_and_delete_from_trash_use_file_ids_and_clear_caches(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        query = _query(request)
        assert query == {"supportsAllDrives": ["true"]}
        if method == "PATCH":
            assert _json_body(request) == {"trashed": False}
            return _json_response({})
        assert method == "DELETE"
        return FakeResponse(b"", status=204)

    provider = _provider(provider_module, Transport(handler))
    provider._folder_cache["/Old"] = "old-id"
    provider._file_cache["stale"] = {"id": "stale"}
    provider.restore_from_trash("trash id")

    assert _request_path(requests[0]) == "/drive/v3/files/trash%20id"
    assert provider._folder_cache == {"/": "root"}
    assert provider._file_cache == {}

    provider._folder_cache["/Old"] = "old-id"
    provider.delete_from_trash("trash/id")

    assert _request_path(requests[1]) == "/drive/v3/files/trash%2Fid"
    assert provider._folder_cache == {"/": "root"}
    assert provider._file_cache == {}

    with pytest.raises(RemoteFileSystemError, match="entry ID"):
        provider.restore_from_trash("")
    with pytest.raises(RemoteFileSystemError, match="entry ID"):
        provider.delete_from_trash("   ")
    assert len(requests) == 2


def test_empty_trash_deletes_my_drive_or_shared_drive_trash_and_clears_caches(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        assert request.get_method() == "DELETE"
        assert _request_path(request) == "/drive/v3/files/trash"
        return _json_response({})

    provider = _provider(provider_module, Transport(handler))
    provider._file_cache["stale"] = {"id": "stale"}
    provider._folder_cache["/Old"] = "old-id"

    provider.empty_trash()

    assert _query(requests[0]) == {}
    assert provider._file_cache == {}
    assert provider._folder_cache == {"/": "root"}

    shared = _provider(
        provider_module,
        Transport(handler),
        profile={
            "name": "Shared",
            "protocol": "gdrive",
            "shared_drive_id": "drive-123",
        },
    )
    shared.empty_trash()

    assert _query(requests[1]) == {"driveId": ["drive-123"]}
    assert len(requests) == 2


def test_drive_declares_remote_capabilities(provider_module):
    def handler(request):
        raise AssertionError("capabilities must not touch the network")

    provider = _provider(provider_module, Transport(handler))

    assert provider.capabilities() == frozenset(
        {
            Capability.REMOTE_TRASH,
            Capability.REMOTE_SEARCH,
            Capability.REMOTE_CHECKSUM,
            Capability.REMOTE_ACCOUNT_INFO,
            Capability.REMOTE_REVOKE,
            Capability.REMOTE_RESUMABLE_UPLOAD,
            Capability.REMOTE_VERSIONS,
            Capability.REMOTE_CHANGES,
            Capability.REMOTE_SHARED_DRIVES,
        }
    )
    assert provider.supports(Capability.REMOTE_SEARCH) is True
    assert provider.supports(Capability.REMOTE_CHECKSUM) is True
    assert provider.supports(Capability.REMOTE_TRASH) is True
    assert provider.supports(Capability.REMOTE_ACCOUNT_INFO) is True
    assert provider.supports(Capability.REMOTE_REVOKE) is True
    assert provider.supports(Capability.REMOTE_RESUMABLE_UPLOAD) is True
    assert provider.supports(Capability.REMOTE_VERSIONS) is True
    assert provider.supports_trash() is True


def test_account_info_reads_about_get_user_and_storage_quota(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        assert _request_path(request) == "/drive/v3/about"
        assert request.get_method() == "GET"
        assert _query(request) == {
            "fields": [provider_module.ABOUT_FIELDS],
        }
        return _json_response(
            {
                "user": {
                    "displayName": "Alice Example",
                    "emailAddress": "alice@example.com",
                    "permissionId": "user-123",
                },
                "storageQuota": {
                    "limit": str(15 * 1024 ** 3),
                    "usage": str(2 * 1024 ** 3),
                    "usageInDrive": str(1024 ** 3),
                    "usageInDriveTrash": "4096",
                },
            }
        )

    provider = _provider(provider_module, Transport(handler))

    info = provider.account_info()

    assert isinstance(info, RemoteAccountInfo)
    assert info.display_name == "Alice Example"
    assert info.email == "alice@example.com"
    assert info.permission_id == "user-123"
    assert info.storage_limit == 15 * 1024 ** 3
    assert info.storage_usage == 2 * 1024 ** 3
    assert info.storage_usage_in_drive == 1024 ** 3
    assert info.storage_usage_in_drive_trash == 4096
    assert info.to_dict() == {
        "display_name": "Alice Example",
        "email": "alice@example.com",
        "permission_id": "user-123",
        "storage_limit": 15 * 1024 ** 3,
        "storage_usage": 2 * 1024 ** 3,
        "storage_usage_in_drive": 1024 ** 3,
        "storage_usage_in_drive_trash": 4096,
    }
    assert _headers(requests[0])["Authorization"] == "Bearer access-token"


def test_account_info_handles_unlimited_storage_and_missing_values(
    provider_module,
):
    payloads = iter(
        [
            {
                "user": {"emailAddress": "user@example.com"},
                "storageQuota": {"usage": "invalid"},
            },
            {"storageQuota": {"usage": "42"}},
        ]
    )

    def handler(request):
        return _json_response(next(payloads))

    provider = _provider(provider_module, Transport(handler))

    first = provider.account_info()
    assert first.display_name == ""
    assert first.email == "user@example.com"
    assert first.storage_limit is None
    assert first.storage_usage == 0

    second = provider.account_info()
    assert second.email == ""
    assert second.storage_limit is None
    assert second.storage_usage == 42


def test_account_info_rejects_a_response_without_user_or_quota(
    provider_module,
):
    provider = _provider(
        provider_module, Transport(lambda request: _json_response({}))
    )

    with pytest.raises(RemoteFileSystemError, match="invalid account"):
        provider.account_info()


def test_revoke_authorization_posts_the_refresh_token_and_clears_it(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        assert request.full_url == "https://oauth2.googleapis.com/revoke"
        assert request.get_method() == "POST"
        assert "Authorization" not in _headers(request)
        assert _form(request) == {"token": ["refresh-token"]}
        return FakeResponse(b"")

    provider = _provider(provider_module, Transport(handler))

    provider.revoke_authorization()

    assert len(requests) == 1
    assert provider._credential["access_token"] == ""
    assert provider._credential["refresh_token"] == ""
    with pytest.raises(RemoteFileSystemError, match="no authorization"):
        provider.revoke_authorization()
    assert len(requests) == 1


def test_revoke_authorization_falls_back_to_the_access_token(
    provider_module,
):
    forms = []

    def handler(request):
        forms.append(_form(request))
        return FakeResponse(b"")

    provider = _provider(
        provider_module,
        Transport(handler),
        password=_credential(
            access_token="access-only", refresh_token=""
        ),
    )

    provider.revoke_authorization()

    assert forms == [{"token": ["access-only"]}]


def test_revoke_authorization_wraps_network_errors(provider_module):
    def handler(request):
        raise urllib.error.URLError("offline")

    provider = _provider(provider_module, Transport(handler))

    with pytest.raises(
        RemoteFileSystemError,
        match=(
            "Could not revoke Google Drive authorization: "
            "Could not reach the OAuth server: offline"
        ),
    ):
        provider.revoke_authorization()
    assert provider._credential["refresh_token"] == "refresh-token"


def test_search_uses_drive_query_pagination_and_filters_results(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files/root":
            assert query["fields"] == ["id"]
            return _json_response({"id": "root-id"})
        if path == "/drive/v3/files/folder-1":
            assert query["fields"] == [provider_module.SHORTCUT_FIELDS]
            return _json_response(
                {
                    "id": "folder-1",
                    "name": "Docs",
                    "mimeType": provider_module.FOLDER_MIME,
                    "parents": ["root"],
                    "trashed": False,
                }
            )
        assert path == "/drive/v3/files"
        assert query["q"] == [
            "trashed = false and "
            "mimeType != 'application/vnd.google-apps.folder' and "
            "(name contains '.txt' or "
            "mimeType contains 'application/vnd.google-apps.')"
        ]
        assert query["fields"] == [provider_module.SEARCH_FIELDS]
        assert query["pageSize"] == ["1000"]
        assert query["supportsAllDrives"] == ["true"]
        assert query["includeItemsFromAllDrives"] == ["true"]
        if query.get("pageToken") == ["page-2"]:
            return _json_response(
                {
                    "files": [
                        {
                            "id": "beta",
                            "name": "Beta.TXT",
                            "mimeType": "text/plain",
                            "size": "3",
                            "parents": ["root"],
                        }
                    ]
                }
            )
        return _json_response(
            {
                "files": [
                    {
                        "id": "alpha",
                        "name": "alpha.txt",
                        "mimeType": "text/plain",
                        "size": "5",
                        "modifiedTime": "2026-01-02T03:04:05Z",
                        "parents": ["root"],
                    },
                    {
                        "id": "hidden",
                        "name": ".hidden.txt",
                        "mimeType": "text/plain",
                        "parents": ["root"],
                    },
                    {
                        "id": "nested",
                        "name": "nested.txt",
                        "mimeType": "text/plain",
                        "size": "4",
                        "parents": ["folder-1"],
                    },
                    {
                        "id": "secret",
                        "name": "secret.txt",
                        "mimeType": "text/plain",
                        "parents": ["folder-1"],
                    },
                    {
                        "id": "other",
                        "name": "other.md",
                        "mimeType": "text/plain",
                        "parents": ["root"],
                    },
                    {
                        "id": "folder",
                        "name": "Docs",
                        "mimeType": provider_module.FOLDER_MIME,
                        "parents": ["root"],
                    },
                ],
                "nextPageToken": "page-2",
            }
        )

    provider = _provider(provider_module, Transport(handler))
    checks = []

    entries = provider.search(
        "/",
        {
            "file_name": "*.txt",
            "case_sensitive": False,
            "extensions": ["txt"],
            "extension_case_sensitive": False,
            "include_hidden": False,
            "exclude_paths": ["/Docs/secret.txt"],
        },
        checkpoint=lambda: checks.append(1),
    )

    assert [(entry.name, entry.path) for entry in entries] == [
        ("alpha.txt", "/alpha.txt"),
        ("Beta.TXT", "/Beta.TXT"),
        ("nested.txt", "/Docs/nested.txt"),
    ]
    assert entries[0].size == 5
    assert entries[0].modified_epoch > 0
    assert entries[2].size == 4
    assert checks
    assert not any(
        _query(request).get("alt") == ["media"] for request in requests
    )


def test_search_matches_native_documents_by_display_extension(
    provider_module,
):
    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files/root":
            return _json_response({"id": "root-id"})
        assert path == "/drive/v3/files"
        assert query["q"] == [
            "trashed = false and "
            "mimeType != 'application/vnd.google-apps.folder' and "
            "(name contains '.docx' or "
            "mimeType contains 'application/vnd.google-apps.')"
        ]
        return _json_response(
            {
                "files": [
                    {
                        "id": "doc-1",
                        "name": "Report",
                        "mimeType": (
                            "application/vnd.google-apps.document"
                        ),
                        "parents": ["root"],
                    }
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))

    entries = provider.search(
        "/",
        {"file_name": "*.docx", "case_sensitive": False},
    )

    assert [(entry.name, entry.path) for entry in entries] == [
        ("Report.docx", "/Report.docx")
    ]


def test_search_resolves_file_shortcuts_and_skips_folder_shortcuts(
    provider_module,
):
    metadata = {
        "target-file": {
            "id": "target-file",
            "name": "real.txt",
            "mimeType": "text/plain",
            "size": "7",
            "parents": ["root"],
            "trashed": False,
        },
        "target-folder": {
            "id": "target-folder",
            "name": "Docs",
            "mimeType": provider_module.FOLDER_MIME,
            "parents": ["root"],
            "trashed": False,
        },
    }

    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files/root":
            return _json_response({"id": "root-id"})
        if path.startswith("/drive/v3/files/"):
            file_id = path.rsplit("/", 1)[1]
            if file_id in metadata:
                assert query["fields"] == [
                    provider_module.SHORTCUT_FIELDS
                ]
                return _json_response(metadata[file_id])
        assert path == "/drive/v3/files"
        assert query["q"] == [
            "trashed = false and "
            "mimeType != 'application/vnd.google-apps.folder'"
        ]
        return _json_response(
            {
                "files": [
                    {
                        "id": "link-file",
                        "name": "Link.txt",
                        "mimeType": provider_module.SHORTCUT_MIME,
                        "parents": ["root"],
                        "shortcutDetails": {
                            "targetId": "target-file",
                            "targetMimeType": "text/plain",
                        },
                    },
                    {
                        "id": "link-folder",
                        "name": "Docs Link",
                        "mimeType": provider_module.SHORTCUT_MIME,
                        "parents": ["root"],
                        "shortcutDetails": {
                            "targetId": "target-folder",
                            "targetMimeType": (
                                provider_module.FOLDER_MIME
                            ),
                        },
                    },
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))

    entries = provider.search("/", {"file_name": "*"})

    assert len(entries) == 1
    entry = entries[0]
    assert entry.name == "Link.txt"
    assert entry.path == "/Link.txt"
    assert entry.is_symlink is True
    assert entry.link_target == "/real.txt"
    assert entry.is_broken_symlink is False
    assert entry.size == 7


def test_checksums_reads_drive_metadata_without_downloading_bytes(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files":
            assert query["q"] == [
                "'root' in parents and name = 'file.txt' and trashed = false"
            ]
            return _json_response(
                {
                    "files": [
                        {
                            "id": "file-1",
                            "name": "file.txt",
                            "mimeType": "text/plain",
                            "size": "5",
                            "parents": ["root"],
                        }
                    ]
                }
            )
        assert path == "/drive/v3/files/file-1"
        assert query == {
            "fields": [provider_module.CHECKSUM_FIELDS],
            "supportsAllDrives": ["true"],
        }
        return _json_response(
            {
                "id": "file-1",
                "mimeType": "text/plain",
                "md5Checksum": "AA" * 16,
                "sha1Checksum": "BB" * 20,
                "sha256Checksum": "CC" * 32,
            }
        )

    provider = _provider(provider_module, Transport(handler))

    assert provider.checksums(
        "/file.txt", ["md5", "sha1", "sha256", "crc32"]
    ) == {
        "md5": ("aa" * 16),
        "sha1": ("bb" * 20),
        "sha256": ("cc" * 32),
    }
    assert provider.checksums("/file.txt") == {
        "md5": ("aa" * 16),
        "sha1": ("bb" * 20),
        "sha256": ("cc" * 32),
    }
    assert not any(
        _query(request).get("alt") == ["media"] for request in requests
    )
    assert len(requests) == 4

    assert provider.checksums("/file.txt", ["crc32"]) == {}
    assert len(requests) == 4


def test_checksums_rejects_root_and_returns_empty_for_native_documents(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        path = _request_path(request)
        if path == "/drive/v3/files":
            query = _query(request)["q"][0]
            if "name = 'Report.docx'" in query:
                return _json_response({"files": []})
            assert "name = 'Report'" in query
            assert (
                "mimeType = 'application/vnd.google-apps.document'"
                in query
            )
            return _json_response(
                {
                    "files": [
                        {
                            "id": "doc-1",
                            "name": "Report",
                            "mimeType": (
                                "application/vnd.google-apps.document"
                            ),
                            "parents": ["root"],
                        }
                    ]
                }
            )
        raise AssertionError(f"unexpected request: {path}")

    provider = _provider(provider_module, Transport(handler))

    with pytest.raises(RemoteFileSystemError, match="root folder"):
        provider.checksums("/", ["md5"])
    assert requests == []

    assert provider.checksums("/Report.docx", ["md5", "sha256"]) == {}
    assert len(requests) == 2


def test_upload_stream_updates_a_resumable_session_after_each_chunk(
    provider_module,
):
    chunk_size = provider_module.UPLOAD_CHUNK_SIZE
    content = b"a" * chunk_size + b"tail"
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        if method == "GET":
            return _json_response({"files": []})
        if method == "POST":
            return FakeResponse(
                b"",
                status=200,
                headers={
                    "Location": "https://upload.example/session/session-1"
                },
            )
        assert method == "PUT"
        if _header(request, "Content-Range").endswith("/*"):
            return FakeResponse(
                b"",
                status=308,
                headers={"Range": f"bytes=0-{chunk_size - 1}"},
            )
        return _json_response({"id": "file-1"})

    provider = _provider(provider_module, Transport(handler))
    session = RemoteUploadSession()
    offsets_seen_by_progress = []

    def progress(count):
        offsets_seen_by_progress.append(session.offset)

    written = provider.upload_stream(
        io.BytesIO(content),
        "/session.bin",
        progress=progress,
        session=session,
    )

    assert written == len(content)
    assert session.uri == "https://upload.example/session/session-1"
    assert session.offset == len(content)
    assert session.metadata["total"] == len(content)
    assert session.metadata["remote_path"] == "/session.bin"
    assert offsets_seen_by_progress == [chunk_size, len(content)]
    assert [request.get_method() for request in requests] == [
        "GET",
        "POST",
        "PUT",
        "PUT",
    ]


def test_upload_file_resumes_a_saved_drive_session_from_server_offset(
    provider_module, tmp_path
):
    source = tmp_path / "resume.txt"
    source.write_bytes(b"hello world")
    requests = []

    def handler(request):
        requests.append(request)
        assert request.get_method() == "PUT"
        if not request.data:
            assert _header(request, "Content-Length") == "0"
            assert _header(request, "Content-Range") == "bytes */11"
            return FakeResponse(
                b"",
                status=308,
                headers={"Range": "bytes=0-4"},
            )
        assert _header(request, "Content-Range") == "bytes 5-10/11"
        assert request.data == b" world"
        return _json_response({"id": "file-id"})

    provider = _provider(provider_module, Transport(handler))
    session = RemoteUploadSession(
        uri="https://upload.example/session/resume",
        offset=2,
        metadata={"total": 11},
    )
    progress = []

    written = provider.upload_file(
        str(source),
        "/resume.txt",
        progress=progress.append,
        offset=2,
        session=session,
    )

    assert written == 6
    assert progress == [6]
    assert session.uri == "https://upload.example/session/resume"
    assert session.offset == 11
    assert len(requests) == 2


def test_upload_stream_skips_to_the_server_offset_for_non_seekable_input(
    provider_module,
):
    class NonSeekableReader:
        def __init__(self, data):
            self._data = bytes(data)

        def read(self, size=-1):
            if size is None or size < 0:
                chunk, self._data = self._data, b""
                return chunk
            chunk, self._data = self._data[:size], self._data[size:]
            return chunk

    uploaded = []

    def handler(request):
        assert request.get_method() == "PUT"
        if not request.data:
            return FakeResponse(
                b"",
                status=308,
                headers={"Range": "bytes=0-4"},
            )
        uploaded.append(request.data)
        assert _header(request, "Content-Range") == "bytes 5-10/11"
        return _json_response({"id": "file-id"})

    provider = _provider(provider_module, Transport(handler))
    session = RemoteUploadSession(
        uri="https://upload.example/session/skip",
        metadata={"total": 11},
    )

    written = provider.upload_stream(
        NonSeekableReader(b"hello world"),
        "/skip.txt",
        session=session,
    )

    assert written == 6
    assert uploaded == [b" world"]
    assert session.offset == 11


def test_upload_replaces_an_expired_session_and_completes_a_finished_one(
    provider_module,
):
    requests = []

    def expired_handler(request):
        requests.append(request)
        method = request.get_method()
        path = _request_path(request)
        if method == "PUT" and request.full_url.endswith("/expired"):
            assert _header(request, "Content-Range") == "bytes */4"
            return FakeResponse(b"", status=404)
        if method == "GET":
            assert path == "/drive/v3/files"
            return _json_response({"files": []})
        if method == "POST":
            return FakeResponse(
                b"",
                status=200,
                headers={
                    "Location": "https://upload.example/session/fresh"
                },
            )
        assert method == "PUT"
        assert request.full_url == "https://upload.example/session/fresh"
        assert _header(request, "Content-Range") == "bytes 0-3/4"
        assert request.data == b"data"
        return _json_response({"id": "file-id"})

    provider = _provider(provider_module, Transport(expired_handler))
    session = RemoteUploadSession(
        uri="https://upload.example/session/expired",
        offset=2,
        metadata={"total": 4},
    )

    written = provider.upload_stream(
        io.BytesIO(b"data"), "/fresh.txt", session=session
    )

    assert written == 4
    assert session.uri == "https://upload.example/session/fresh"
    assert session.offset == 4
    assert [request.get_method() for request in requests] == [
        "PUT",
        "GET",
        "POST",
        "PUT",
    ]

    def finished_handler(request):
        assert request.get_method() == "PUT"
        assert request.full_url.endswith("/complete")
        return _json_response({"id": "file-id"})

    provider = _provider(provider_module, Transport(finished_handler))
    complete = RemoteUploadSession(
        uri="https://upload.example/session/complete",
        offset=4,
        metadata={"total": 4},
    )
    assert (
        provider.upload_stream(
            io.BytesIO(b"data"), "/done.txt", session=complete
        )
        == 0
    )
    assert complete.offset == 4


def test_upload_rejects_a_server_offset_past_the_session_total(
    provider_module,
):
    def handler(request):
        assert request.get_method() == "PUT"
        return FakeResponse(
            b"", status=308, headers={"Range": "bytes=0-10"}
        )

    provider = _provider(provider_module, Transport(handler))
    session = RemoteUploadSession(
        uri="https://upload.example/session/invalid",
        metadata={"total": 5},
    )

    with pytest.raises(RemoteFileSystemError, match="invalid upload offset"):
        provider.upload_stream(
            io.BytesIO(b"data"), "/invalid.txt", session=session
        )


def test_list_and_download_revisions(provider_module):
    requests = []

    def handler(request):
        requests.append(request)
        path = _request_path(request)
        query = _query(request)
        if request.get_method() == "GET" and path == "/drive/v3/files":
            return _json_response(
                {
                    "files": [
                        {
                            "id": "file-id",
                            "name": "report.txt",
                            "mimeType": "text/plain",
                            "parents": ["root"],
                        }
                    ]
                }
            )
        if path == "/drive/v3/files/file-id/revisions":
            assert query["supportsAllDrives"] == ["true"]
            assert query["pageSize"] == ["1000"]
            if "pageToken" not in query:
                return _json_response(
                    {
                        "revisions": [
                            {
                                "id": "rev-old",
                                "modifiedTime": "2026-01-01T10:00:00Z",
                                "size": "5",
                                "mimeType": "text/plain",
                                "keepForever": True,
                                "lastModifyingUser": {
                                    "displayName": "Alice"
                                },
                            }
                        ],
                        "nextPageToken": "next-page",
                    }
                )
            assert query["pageToken"] == ["next-page"]
            return _json_response(
                {
                    "revisions": [
                        {
                            "id": "rev-new",
                            "modifiedTime": "2026-01-02T12:30:00Z",
                            "size": "12",
                            "lastModifyingUser": {
                                "emailAddress": "bob@example.com"
                            },
                        }
                    ]
                }
            )
        if path == "/drive/v3/files/file-id/revisions/rev-old":
            assert query == {
                "alt": ["media"],
                "supportsAllDrives": ["true"],
            }
            return FakeResponse(b"hello")
        raise AssertionError(f"unexpected request: {request.get_method()} {path}")

    provider = _provider(provider_module, Transport(handler))

    revisions = provider.list_revisions("/report.txt")

    assert [revision.id for revision in revisions] == [
        "rev-new",
        "rev-old",
    ]
    assert all(isinstance(revision, RemoteRevision) for revision in revisions)
    assert revisions[0].size == 12
    assert revisions[0].author == "bob@example.com"
    assert revisions[0].modified_epoch > 0
    assert revisions[1].size == 5
    assert revisions[1].author == "Alice"
    assert revisions[1].mime_type == "text/plain"
    assert revisions[1].keep_forever is True
    assert revisions[1].modified_epoch < revisions[0].modified_epoch

    output = io.BytesIO()
    progress = []
    checkpoints = []

    written = provider.download_revision(
        "/report.txt",
        "rev-old",
        output,
        progress=progress.append,
        checkpoint=lambda: checkpoints.append(1),
    )

    assert written == 5
    assert output.getvalue() == b"hello"
    assert progress == [5]
    assert len(checkpoints) == 1


def test_restore_revision_uploads_the_old_content_over_the_file(
    provider_module,
):
    requests = []

    def handler(request):
        requests.append(request)
        method = request.get_method()
        path = _request_path(request)
        query = _query(request)
        if method == "GET" and path == "/drive/v3/files":
            return _json_response(
                {
                    "files": [
                        {
                            "id": "file-id",
                            "name": "report.txt",
                            "mimeType": "text/plain",
                            "size": "5",
                            "parents": ["root"],
                        }
                    ]
                }
            )
        if (
            method == "GET"
            and path == "/drive/v3/files/file-id/revisions/rev-old"
        ):
            assert query["alt"] == ["media"]
            assert query["supportsAllDrives"] == ["true"]
            return FakeResponse(b"old")
        if method == "PATCH":
            assert path == "/upload/drive/v3/files/file-id"
            assert query == {
                "uploadType": ["resumable"],
                "supportsAllDrives": ["true"],
            }
            assert _json_body(request) == {"name": "report.txt"}
            return FakeResponse(
                b"",
                status=200,
                headers={
                    "Location": "https://upload.example/session/restore"
                },
            )
        if method == "PUT":
            assert request.full_url == (
                "https://upload.example/session/restore"
            )
            assert _header(request, "Content-Range") == "bytes 0-2/3"
            assert request.data == b"old"
            return _json_response({"id": "file-id"})
        raise AssertionError(f"unexpected request: {method} {path}")

    provider = _provider(provider_module, Transport(handler))
    progress = []

    provider.restore_revision(
        "/report.txt", "rev-old", progress=progress.append
    )

    assert progress == [3]
    methods = [request.get_method() for request in requests]
    assert methods.count("GET") == 4
    assert methods[-2:] == ["PATCH", "PUT"]


def test_revision_methods_reject_native_documents_and_shortcuts(
    provider_module,
):
    def native_handler(request):
        path = _request_path(request)
        if path == "/drive/v3/files":
            query = _query(request)["q"][0]
            if (
                "name = 'Report'" in query
                and "mimeType = 'application/vnd.google-apps.document'"
                in query
            ):
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "doc-id",
                                "name": "Report",
                                "mimeType": (
                                    "application/vnd.google-apps.document"
                                ),
                                "parents": ["root"],
                            }
                        ]
                    }
                )
            return _json_response({"files": []})
        raise AssertionError(f"unexpected request: {path}")

    provider = _provider(provider_module, Transport(native_handler))
    with pytest.raises(
        RemoteFileSystemError, match="cannot read revisions"
    ):
        provider.download_revision(
            "/Report.docx", "rev-1", io.BytesIO()
        )
    with pytest.raises(
        RemoteFileSystemError, match="cannot restore revisions"
    ):
        provider.restore_revision("/Report.docx", "rev-1")

    shortcut = {
        "id": "shortcut-id",
        "name": "shortcut.txt",
        "mimeType": "application/vnd.google-apps.shortcut",
        "shortcutDetails": {
            "targetId": "target-id",
            "targetMimeType": "text/plain",
        },
        "parents": ["root"],
    }
    target = {
        "id": "target-id",
        "name": "target.txt",
        "mimeType": "text/plain",
        "parents": ["root"],
    }

    def shortcut_handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files":
            name = query["q"][0]
            if "name = 'shortcut.txt'" in name:
                return _json_response({"files": [shortcut]})
            return _json_response({"files": []})
        if path == "/drive/v3/files/target-id":
            return _json_response(target)
        raise AssertionError(f"unexpected request: {path}")

    provider = _provider(provider_module, Transport(shortcut_handler))
    with pytest.raises(
        RemoteFileSystemError, match="through the shortcut"
    ):
        provider.restore_revision("/shortcut.txt", "rev-1")


def test_revision_ids_are_required_before_any_network_call(provider_module):
    def handler(request):
        raise AssertionError("no network request expected")

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(RemoteFileSystemError, match="revision ID"):
        provider.download_revision("/report.txt", " ", io.BytesIO())
    with pytest.raises(RemoteFileSystemError, match="revision ID"):
        provider.restore_revision("/report.txt", "")


def test_virtual_starred_and_shared_with_me_views_list_drive_queries(
    provider_module,
):
    folder_mime = provider_module.FOLDER_MIME

    def handler(request):
        path = _request_path(request)
        query = _query(request)
        assert path == "/drive/v3/files"
        drive_query = query["q"][0]
        if drive_query == "starred = true and trashed = false":
            assert "pageToken" not in query
            return _json_response(
                {
                    "files": [
                        {
                            "id": "doc-id",
                            "name": "Plan",
                            "mimeType": (
                                "application/vnd.google-apps.document"
                            ),
                            "modifiedTime": "2026-01-02T03:04:05Z",
                        },
                        {
                            "id": "folder-id",
                            "name": "Docs",
                            "mimeType": folder_mime,
                            "modifiedTime": "2026-01-01T00:00:00Z",
                        },
                        {"id": "bad", "name": "a/b"},
                    ]
                }
            )
        assert drive_query == "sharedWithMe = true and trashed = false"
        if query.get("pageToken") == ["shared-2"]:
            return _json_response(
                {
                    "files": [
                        {
                            "id": "shared-2",
                            "name": "shared.txt",
                            "mimeType": "text/plain",
                            "size": "7",
                        }
                    ]
                }
            )
        return _json_response(
            {
                "files": [
                    {
                        "id": "shared-1",
                        "name": "notes.txt",
                        "mimeType": "text/plain",
                        "size": "5",
                    }
                ],
                "nextPageToken": "shared-2",
            }
        )

    provider = _provider(provider_module, Transport(handler))

    starred = provider.listdir("/Starred")
    assert [(entry.name, entry.path, entry.is_dir) for entry in starred] == [
        ("Docs", "/Starred/Docs", True),
        ("Plan.docx", "/Starred/Plan.docx", False),
    ]
    shared = provider.listdir("/Shared with me")
    assert [entry.path for entry in shared] == [
        "/Shared with me/notes.txt",
        "/Shared with me/shared.txt",
    ]


def test_virtual_recent_view_is_limited_and_ordered(provider_module):
    def handler(request):
        query = _query(request)
        assert _query(request)["q"] == ["trashed = false"]
        assert query["orderBy"] == ["modifiedTime desc"]
        assert query["pageSize"] == [
            str(provider_module.RECENT_VIEW_LIMIT)
        ]
        files = [
            {
                "id": f"file-{index}",
                "name": f"file-{index}.txt",
                "mimeType": "text/plain",
            }
            for index in range(provider_module.RECENT_VIEW_LIMIT + 5)
        ]
        return _json_response({"files": files})

    provider = _provider(provider_module, Transport(handler))
    entries = provider.listdir("/Recent")
    assert len(entries) == provider_module.RECENT_VIEW_LIMIT
    assert all(entry.path.startswith("/Recent/") for entry in entries)


def test_virtual_view_supports_subfolders_download_and_rejects_mutations(
    provider_module, tmp_path
):
    folder_mime = provider_module.FOLDER_MIME

    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/files" and "q" in query:
            drive_query = query["q"][0]
            if drive_query == "starred = true and trashed = false":
                return _json_response(
                    {
                        "files": [
                            {
                                "id": "folder-id",
                                "name": "Docs",
                                "mimeType": folder_mime,
                            },
                            {
                                "id": "file-id",
                                "name": "report.txt",
                                "mimeType": "text/plain",
                                "size": "5",
                            },
                        ]
                    }
                )
            assert drive_query == "'folder-id' in parents and trashed = false"
            return _json_response(
                {
                    "files": [
                        {
                            "id": "nested-id",
                            "name": "nested.txt",
                            "mimeType": "text/plain",
                        }
                    ]
                }
            )
        if path == "/drive/v3/files/file-id":
            assert query["alt"] == ["media"]
            return FakeResponse(b"hello")
        raise AssertionError(f"unexpected request: {request.full_url}")

    provider = _provider(provider_module, Transport(handler))
    nested = provider.listdir("/Starred/Docs")
    assert [entry.path for entry in nested] == ["/Starred/Docs/nested.txt"]
    destination = tmp_path / "report.txt"
    provider.download_file("/Starred/report.txt", str(destination))
    assert destination.read_bytes() == b"hello"

    for action in (
        lambda: provider.mkdir("/Starred/new"),
        lambda: provider.create_file("/Starred/new.txt"),
        lambda: provider.remove("/Starred/report.txt"),
        lambda: provider.trash("/Starred/report.txt"),
        lambda: provider.rename("/Starred/report.txt", "/Renamed.txt"),
    ):
        with pytest.raises(RemoteFileSystemError, match="read-only"):
            action()


def test_drive_changes_token_and_poll_maps_affected_paths(provider_module):
    requests = []

    def handler(request):
        path = _request_path(request)
        query = _query(request)
        requests.append((path, query))
        if path == "/drive/v3/changes/startPageToken":
            assert query == {"supportsAllDrives": ["true"]}
            return _json_response({"startPageToken": "start-1"})
        if path == "/drive/v3/files/root":
            return _json_response({"id": "my-root"})
        if path == "/drive/v3/files/folder-id":
            return _json_response(
                {
                    "id": "folder-id",
                    "name": "Docs",
                    "mimeType": provider_module.FOLDER_MIME,
                    "parents": ["my-root"],
                    "trashed": False,
                }
            )
        if path == "/drive/v3/changes":
            assert query["supportsAllDrives"] == ["true"]
            assert query["includeItemsFromAllDrives"] == ["true"]
            assert "changes(" in query["fields"][0]
            if query["pageToken"] == ["start-1"]:
                return _json_response(
                    {
                        "changes": [
                            {
                                "changeType": "file",
                                "fileId": "entry-id",
                                "file": {
                                    "id": "entry-id",
                                    "name": "note.txt",
                                    "mimeType": "text/plain",
                                    "parents": ["folder-id"],
                                    "trashed": False,
                                },
                            }
                        ],
                        "nextPageToken": "page-2",
                    }
                )
            return _json_response(
                {
                    "changes": [
                        {
                            "changeType": "file",
                            "fileId": "gone-id",
                            "removed": True,
                        }
                    ],
                    "newStartPageToken": "start-2",
                }
            )
        raise AssertionError(f"unexpected request: {request.full_url}")

    provider = _provider(provider_module, Transport(handler))
    token = provider.changes_token()
    assert token == "start-1"

    checkpoints = []
    next_token, paths = provider.list_changes(
        token, checkpoint=lambda: checkpoints.append(1)
    )
    assert next_token == "start-2"
    assert "/Docs" in paths
    assert "/Docs/note.txt" in paths
    assert "/Starred" in paths
    assert "/Recent" in paths
    assert "/Shared with me" in paths
    assert "/" in paths
    assert checkpoints


def test_drive_changes_validate_parameters_and_response(provider_module):
    provider = _provider(provider_module, Transport(lambda request: None))
    with pytest.raises(RemoteFileSystemError, match="token is required"):
        provider.list_changes("")

    def bad_handler(request):
        path = _request_path(request)
        if path == "/drive/v3/changes/startPageToken":
            return _json_response({})
        return _json_response({"changes": "not-a-list"})

    bad = _provider(provider_module, Transport(bad_handler))
    with pytest.raises(RemoteFileSystemError, match="invalid changes token"):
        bad.changes_token()
    with pytest.raises(RemoteFileSystemError, match="invalid change list"):
        bad.list_changes("token")


def test_drive_changes_use_shared_drive_id(provider_module):
    profile = {
        "name": "Team",
        "protocol": "gdrive",
        "shared_drive_id": "drive-123",
    }

    def handler(request):
        path = _request_path(request)
        query = _query(request)
        if path == "/drive/v3/changes/startPageToken":
            assert query["driveId"] == ["drive-123"]
            return _json_response({"startPageToken": "drive-token"})
        assert path == "/drive/v3/changes"
        assert query["driveId"] == ["drive-123"]
        return _json_response(
            {
                "changes": [
                    {
                        "changeType": "drive",
                        "driveId": "drive-123",
                        "fileId": "unused",
                    }
                ],
                "newStartPageToken": "drive-token-2",
            }
        )

    provider = _provider(
        provider_module, Transport(handler), profile=profile
    )
    assert provider.changes_token() == "drive-token"
    assert provider.list_changes("drive-token") == (
        "drive-token-2",
        ["/"],
    )


def _future_expiration(seconds=86400):
    return time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + seconds)
    )


def test_list_permissions_maps_expiration_and_inheritance(provider_module):
    future = _future_expiration()

    def handler(request):
        assert request.get_method() == "GET"
        if _request_path(request) == "/drive/v3/files":
            return _permission_file_handler()(request)
        assert _request_path(request) == "/drive/v3/files/file-1/permissions"
        return _json_response(
            {
                "permissions": [
                    {
                        "id": "perm-temp",
                        "type": "user",
                        "role": "writer",
                        "emailAddress": "temp@example.com",
                        "expirationTime": future,
                        "permissionDetails": [
                            {
                                "permissionType": "member",
                                "role": "reader",
                                "inherited": True,
                                "inheritedFrom": "drive-1",
                            }
                        ],
                    },
                    {
                        "id": "perm-other",
                        "type": "user",
                        "role": "reader",
                        "emailAddress": "direct@example.com",
                        "permissionDetails": [
                            {
                                "permissionType": "file",
                                "role": "reader",
                                "inherited": False,
                            }
                        ],
                    },
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))
    temp, direct = provider.list_permissions("/file.txt")

    assert temp.expiration_time == future
    assert temp.role == "writer"
    assert temp.inherited is True
    assert temp.inherited_from == "drive-1"
    assert direct.inherited is False
    assert direct.inherited_from == ""
    assert direct.expiration_time == ""


def test_create_permission_supports_user_and_group_expiration(provider_module):
    future = _future_expiration()
    requests = []

    def handler(request):
        method = request.get_method()
        if method == "GET":
            return _permission_file_handler()(request)
        requests.append(request)
        payload = _json_body(request)
        return _json_response(
            {
                "id": "perm-temp",
                "type": payload["type"],
                "role": payload["role"],
                "emailAddress": payload["emailAddress"],
                "expirationTime": payload["expirationTime"],
            }
        )

    provider = _provider(provider_module, Transport(handler))
    created = provider.create_permission(
        "/file.txt",
        "user",
        "reader",
        email_address="alice@example.com",
        expiration_time=future,
    )

    assert created.expiration_time == future
    assert _query(requests[0])["fields"] == [
        provider_module.PERMISSION_FIELDS
    ]
    assert _json_body(requests[0])["expirationTime"] == future


def test_permission_expiration_is_validated_before_network(provider_module):
    def handler(request):
        raise AssertionError("network must not be called")

    provider = _provider(provider_module, Transport(handler))

    with pytest.raises(RemoteFileSystemError, match="only be set on user or group"):
        provider.create_permission(
            "/file.txt", "anyone", "reader", expiration_time=_future_expiration()
        )
    with pytest.raises(RemoteFileSystemError, match="requires a timezone"):
        provider.create_permission(
            "/file.txt",
            "user",
            "reader",
            email_address="a@example.com",
            expiration_time="2099-01-01T12:00:00",
        )
    with pytest.raises(RemoteFileSystemError, match="must be in the future"):
        provider.update_permission(
            "/file.txt",
            "perm-1",
            "reader",
            expiration_time="2000-01-01T00:00:00Z",
        )
    with pytest.raises(RemoteFileSystemError, match="more than one year"):
        provider.update_permission(
            "/file.txt",
            "perm-1",
            "reader",
            expiration_time=_future_expiration(seconds=400 * 86400),
        )
    with pytest.raises(RemoteFileSystemError, match="removed at the same time"):
        provider.update_permission(
            "/file.txt",
            "perm-1",
            "reader",
            expiration_time=_future_expiration(),
            remove_expiration=True,
        )


def test_update_permission_sets_and_removes_expiration(provider_module):
    future = _future_expiration()
    requests = []

    def handler(request):
        method = request.get_method()
        if method == "GET":
            return _permission_file_handler()(request)
        requests.append(request)
        assert method == "PATCH"
        payload = _json_body(request)
        response = {
            "id": "perm-1",
            "type": "user",
            "role": payload["role"],
            "emailAddress": "alice@example.com",
        }
        if "expirationTime" in payload:
            response["expirationTime"] = payload["expirationTime"]
        return _json_response(response)

    provider = _provider(provider_module, Transport(handler))

    expired = provider.update_permission(
        "/file.txt",
        "perm-1",
        "writer",
        expiration_time=future,
    )
    cleared = provider.update_permission(
        "/file.txt",
        "perm-1",
        "writer",
        remove_expiration=True,
    )

    assert expired.expiration_time == future
    assert _json_body(requests[0]) == {
        "role": "writer",
        "expirationTime": future,
    }
    assert "removeExpiration" not in _query(requests[0])
    assert _json_body(requests[1]) == {"role": "writer"}
    assert _query(requests[1])["removeExpiration"] == ["true"]
    assert cleared.expiration_time == ""


def test_transfer_ownership_adds_or_promotes_a_user(provider_module):
    requests = []

    def handler(request):
        method = request.get_method()
        path = _request_path(request)
        if method == "GET" and path == "/drive/v3/files":
            return _permission_file_handler()(request)
        if method == "GET" and path == "/drive/v3/files/file-1/permissions":
            return _json_response({"permissions": []})
        if method == "POST" and path == "/drive/v3/files/file-1/permissions":
            requests.append(request)
            payload = _json_body(request)
            return _json_response(
                {
                    "id": "perm-new-owner",
                    "type": "user",
                    "role": "owner",
                    "emailAddress": payload["emailAddress"],
                }
            )
        if method == "PATCH" and path == "/drive/v3/files/file-1/permissions/perm-owner":
            requests.append(request)
            return _json_response(
                {
                    "id": "perm-owner",
                    "type": "user",
                    "role": "owner",
                    "emailAddress": "new@example.com",
                }
            )
        raise AssertionError((method, path))

    provider = _provider(provider_module, Transport(handler))
    promoted = provider.transfer_ownership(
        "/file.txt",
        "new@example.com",
        move_to_new_owners_root=True,
    )

    assert promoted.role == "owner"
    post = requests[0]
    assert _query(post)["transferOwnership"] == ["true"]
    assert _query(post)["moveToNewOwnersRoot"] == ["true"]
    assert _query(post)["sendNotificationEmail"] == ["true"]
    assert _json_body(post) == {
        "type": "user",
        "role": "owner",
        "emailAddress": "new@example.com",
    }

    existing_transport = Transport(handler)
    existing_provider = _provider(provider_module, existing_transport)
    # Replace the permissions GET for this provider with an existing editor.
    def existing_handler(request):
        path = _request_path(request)
        if request.get_method() == "GET" and path == "/drive/v3/files":
            return _permission_file_handler()(request)
        if request.get_method() == "GET" and path == "/drive/v3/files/file-1/permissions":
            return _json_response(
                {
                    "permissions": [
                        {
                            "id": "perm-owner",
                            "type": "user",
                            "role": "writer",
                            "emailAddress": "new@example.com",
                        }
                    ]
                }
            )
        return handler(request)

    existing_transport.handler = existing_handler
    updated = existing_provider.transfer_ownership(
        "/file.txt", "new@example.com"
    )
    assert updated.email_address == "new@example.com"
    patch = existing_transport.requests[-1]
    assert patch.get_method() == "PATCH"
    assert _query(patch)["transferOwnership"] == ["true"]
    assert _json_body(patch) == {"role": "owner"}


def test_transfer_ownership_validates_before_network(provider_module):
    def handler(request):
        raise AssertionError("network must not be called")

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(RemoteFileSystemError, match="email address"):
        provider.transfer_ownership("/file.txt", "not-an-email")
    with pytest.raises(RemoteFileSystemError, match="email notification"):
        provider.transfer_ownership(
            "/file.txt", "alice@example.com", send_notification_email=False
        )


def test_transfer_ownership_rejects_a_current_owner(provider_module):
    def handler(request):
        if request.get_method() == "GET" and _request_path(request) == "/drive/v3/files":
            return _permission_file_handler()(request)
        return _json_response(
            {
                "permissions": [
                    {
                        "id": "perm-owner",
                        "type": "user",
                        "role": "owner",
                        "emailAddress": "owner@example.com",
                    }
                ]
            }
        )

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(RemoteFileSystemError, match="already held"):
        provider.transfer_ownership("/file.txt", "owner@example.com")


def test_shared_drive_create_rename_and_delete(provider_module):
    requests = []

    def handler(request):
        method = request.get_method()
        path = _request_path(request)
        requests.append(request)
        if method == "POST" and path == "/drive/v3/drives":
            body = _json_body(request)
            assert body == {"name": "Team Drive"}
            assert _query(request)["requestId"]
            assert _query(request)["fields"] == ["id, name"]
            return _json_response({"id": "drive-1", "name": body["name"]})
        if method == "PATCH" and path == "/drive/v3/drives/drive-1":
            body = _json_body(request)
            assert body == {"name": "Renamed"}
            assert _query(request)["fields"] == ["id, name"]
            return _json_response({"id": "drive-1", "name": "Renamed"})
        if method == "DELETE" and path == "/drive/v3/drives/drive-1":
            return FakeResponse(b"", status=204)
        raise AssertionError((method, path))

    provider = _provider(provider_module, Transport(handler))
    created = provider.create_shared_drive("  Team Drive  ")
    renamed = provider.rename_shared_drive("drive-1", "Renamed")
    deleted = provider.delete_shared_drive("drive-1")

    assert created == {"id": "drive-1", "name": "Team Drive"}
    assert renamed == {"id": "drive-1", "name": "Renamed"}
    assert deleted is None
    assert [request.get_method() for request in requests] == [
        "POST",
        "PATCH",
        "DELETE",
    ]


def test_shared_drive_create_is_not_retried(provider_module):
    calls = []

    def handler(request):
        calls.append(request)
        raise urllib.error.HTTPError(
            request.full_url,
            503,
            "Service Unavailable",
            {},
            io.BytesIO(b"{}"),
        )

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(RemoteFileSystemError, match="HTTP 503"):
        provider.create_shared_drive("Team Drive")
    assert len(calls) == 1


def test_shared_drive_mutations_validate_before_network(provider_module):
    def handler(request):
        raise AssertionError("network must not be called")

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(RemoteFileSystemError, match="Shared Drive name"):
        provider.create_shared_drive("   ")
    with pytest.raises(RemoteFileSystemError, match="Shared Drive name"):
        provider.rename_shared_drive("drive-1", "bad\x00name")
    with pytest.raises(RemoteFileSystemError, match="Shared Drive ID"):
        provider.rename_shared_drive("", "Name")
    with pytest.raises(RemoteFileSystemError, match="Shared Drive ID"):
        provider.delete_shared_drive("bad/id")


def test_shared_drive_permissions_support_member_roles(provider_module):
    requests = []
    future = _future_expiration()

    def handler(request):
        method = request.get_method()
        path = _request_path(request)
        requests.append(request)
        if method == "GET" and path == "/drive/v3/files/drive-1/permissions":
            return _json_response(
                {
                    "permissions": [
                        {
                            "id": "member-1",
                            "type": "user",
                            "role": "organizer",
                            "emailAddress": "lead@example.com",
                        }
                    ]
                }
            )
        if method == "POST" and path == "/drive/v3/files/drive-1/permissions":
            payload = _json_body(request)
            assert payload == {
                "type": "user",
                "role": "fileOrganizer",
                "emailAddress": "member@example.com",
                "expirationTime": future,
            }
            return _json_response(
                {
                    "id": "member-2",
                    "type": "user",
                    "role": "fileOrganizer",
                    "emailAddress": "member@example.com",
                    "expirationTime": future,
                }
            )
        if method == "PATCH" and path == "/drive/v3/files/drive-1/permissions/member-1":
            assert _query(request)["removeExpiration"] == ["true"]
            return _json_response(
                {
                    "id": "member-1",
                    "type": "user",
                    "role": "writer",
                    "emailAddress": "lead@example.com",
                }
            )
        if method == "DELETE" and path == "/drive/v3/files/drive-1/permissions/member-2":
            return FakeResponse(b"", status=204)
        raise AssertionError((method, path))

    provider = _provider(provider_module, Transport(handler))
    listed = provider.list_shared_drive_permissions("drive-1")
    created = provider.create_shared_drive_permission(
        "drive-1",
        "user",
        "fileorganizer",
        email_address="member@example.com",
        expiration_time=future,
    )
    updated = provider.update_shared_drive_permission(
        "drive-1", "member-1", "writer", remove_expiration=True
    )
    provider.delete_shared_drive_permission("drive-1", "member-2")

    assert listed[0].role == "organizer"
    assert created.role == "fileorganizer"
    assert updated.role == "writer"
    assert _request_path(requests[0]) == (
        "/drive/v3/files/drive-1/permissions"
    )
    assert _query(requests[0])["supportsAllDrives"] == ["true"]
    assert _query(requests[0])["fields"] == [
        provider_module.LIST_PERMISSIONS_FIELDS
    ]
    assert [request.get_method() for request in requests] == [
        "GET",
        "POST",
        "PATCH",
        "DELETE",
    ]


def test_shared_drive_permissions_reject_owner_role(provider_module):
    def handler(request):
        raise AssertionError("network must not be called")

    provider = _provider(provider_module, Transport(handler))
    with pytest.raises(RemoteFileSystemError, match="permission role"):
        provider.create_shared_drive_permission(
            "drive-1", "user", "owner", email_address="alice@example.com"
        )
    with pytest.raises(RemoteFileSystemError, match="Shared Drive ID"):
        provider.list_shared_drive_permissions("/bad")
