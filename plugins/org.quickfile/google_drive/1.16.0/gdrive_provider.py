# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Google Drive provider for the remote file system plugin API.

The provider uses the Google Drive REST API v3 with an OAuth 2.0 access token.
Paths in QuickFile panels are name-based (``/folder/file.txt``) and are resolved
to Drive file IDs with ``files.list`` queries. Listing follows ``nextPageToken``
and downloads stream bytes through ``files.get?alt=media``; an interrupted
download is resumed with an HTTP ``Range`` request. Uploads use resumable
sessions with bounded chunks, progress, checkpoint callbacks and the same
offset-resume contract as the FTP/SFTP providers.
"""

from __future__ import annotations

import datetime
import email.utils
import fnmatch
import json
import math
import posixpath
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from app.plugin_system.api import (
    Capability,
    RemoteAccountInfo,
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystem,
    RemoteFileSystemError,
    RemotePermission,
    RemoteRevision,
    RemoteTransferCancelled,
    RemoteTrashEntry,
)
from app.remote.oauth import (
    OAuthEndpoints,
    OAuthError,
    refresh_access_token,
    revoke_token,
)

API_BASE = "https://www.googleapis.com/drive/v3"
UPLOAD_API_BASE = "https://www.googleapis.com/upload/drive/v3"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
SCOPE = "https://www.googleapis.com/auth/drive"
FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
FILES_FIELDS = (
    "nextPageToken, files(id, name, mimeType, size, modifiedTime, "
    "shortcutDetails(targetId, targetMimeType))"
)
SHORTCUT_FIELDS = (
    "id, name, mimeType, size, modifiedTime, parents, trashed, "
    "shortcutDetails(targetId, targetMimeType)"
)
TRASH_FIELDS = (
    "nextPageToken, files(id, name, mimeType, size, modifiedTime, "
    "parents, shortcutDetails(targetMimeType))"
)
SEARCH_FIELDS = (
    "nextPageToken, files(id, name, mimeType, size, modifiedTime, "
    "parents, trashed, shortcutDetails(targetId, targetMimeType))"
)
CHECKSUM_FIELDS = (
    "id, mimeType, md5Checksum, sha1Checksum, sha256Checksum"
)
CHECKSUM_FIELDS_BY_ALGORITHM = {
    "md5": "md5Checksum",
    "sha1": "sha1Checksum",
    "sha256": "sha256Checksum",
}
DRIVES_FIELDS = "nextPageToken, drives(id, name)"
DRIVE_FIELDS = "id, name"
CHANGES_FIELDS = (
    "nextPageToken, newStartPageToken, changes("
    "changeType, fileId, removed, driveId, "
    "file(id, name, mimeType, size, modifiedTime, parents, trashed, "
    "shortcutDetails(targetId, targetMimeType)))"
)
VIRTUAL_VIEW_STARRED = "Starred"
VIRTUAL_VIEW_RECENT = "Recent"
VIRTUAL_VIEW_SHARED_WITH_ME = "Shared with me"
VIRTUAL_VIEWS = (
    VIRTUAL_VIEW_STARRED,
    VIRTUAL_VIEW_RECENT,
    VIRTUAL_VIEW_SHARED_WITH_ME,
)
RECENT_VIEW_LIMIT = 100
ABOUT_FIELDS = (
    "user(emailAddress, displayName, permissionId), "
    "storageQuota(limit, usage, usageInDrive, usageInDriveTrash)"
)
PERMISSION_FIELDS = (
    "id, type, role, emailAddress, domain, displayName, deleted, "
    "pendingOwner, allowFileDiscovery, expirationTime, "
    "permissionDetails(permissionType, inheritedFrom, role, inherited)"
)
LIST_PERMISSIONS_FIELDS = (
    f"nextPageToken, permissions({PERMISSION_FIELDS})"
)
PERMISSION_TYPES = frozenset({"user", "group", "domain", "anyone"})
PERMISSION_ROLES = frozenset({"reader", "commenter", "writer", "owner"})
SHARED_DRIVE_ROLES = frozenset(
    {"reader", "commenter", "writer", "organizer", "fileorganizer"}
)
CHUNK_SIZE = 64 * 1024
UPLOAD_CHUNK_SIZE = 256 * 1024
EXPIRY_SKEW = 60
REQUEST_TIMEOUT = 30
MAX_ATTEMPTS = 4
RETRY_BASE_DELAY = 0.5
RETRY_MAX_DELAY = 30.0
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
GOOGLE_NATIVE_PREFIX = "application/vnd.google-apps."
NATIVE_EXPORT_FORMATS = {
    "application/vnd.google-apps.document": (
        ".docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
    "application/vnd.google-apps.spreadsheet": (
        ".xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ),
    "application/vnd.google-apps.presentation": (
        ".pptx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ),
    "application/vnd.google-apps.drawing": (
        ".png",
        "image/png",
    ),
}
NATIVE_IMPORT_FORMATS = {
    extension: (mime_type, export_mime)
    for mime_type, (extension, export_mime) in NATIVE_EXPORT_FORMATS.items()
}
EXPORT_FORMAT_OPTIONS = {
    "document_export_format": (
        "application/vnd.google-apps.document",
        "docx",
        {
            "docx": NATIVE_EXPORT_FORMATS[
                "application/vnd.google-apps.document"
            ],
            "pdf": (".pdf", "application/pdf"),
            "odt": (".odt", "application/vnd.oasis.opendocument.text"),
            "rtf": (".rtf", "application/rtf"),
            "txt": (".txt", "text/plain"),
        },
    ),
    "spreadsheet_export_format": (
        "application/vnd.google-apps.spreadsheet",
        "xlsx",
        {
            "xlsx": NATIVE_EXPORT_FORMATS[
                "application/vnd.google-apps.spreadsheet"
            ],
            "pdf": (".pdf", "application/pdf"),
            "ods": (".ods", "application/vnd.oasis.opendocument.spreadsheet"),
            "csv": (".csv", "text/csv"),
            "tsv": (".tsv", "text/tab-separated-values"),
        },
    ),
    "presentation_export_format": (
        "application/vnd.google-apps.presentation",
        "pptx",
        {
            "pptx": NATIVE_EXPORT_FORMATS[
                "application/vnd.google-apps.presentation"
            ],
            "pdf": (".pdf", "application/pdf"),
            "odp": (
                ".odp",
                "application/vnd.oasis.opendocument.presentation",
            ),
            "txt": (".txt", "text/plain"),
            "png": (".png", "image/png"),
        },
    ),
    "drawing_export_format": (
        "application/vnd.google-apps.drawing",
        "png",
        {
            "png": NATIVE_EXPORT_FORMATS[
                "application/vnd.google-apps.drawing"
            ],
            "jpg": (".jpg", "image/jpeg"),
            "pdf": (".pdf", "application/pdf"),
            "svg": (".svg", "image/svg+xml"),
        },
    ),
}


def _escape_query(value):
    """Escapes a value embedded in a single-quoted Drive query literal."""
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


def _parse_time(value):
    if not isinstance(value, str) or not value.strip():
        return "", 0.0
    try:
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        epoch = parsed.timestamp()
        display = datetime.datetime.fromtimestamp(epoch).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        return display, epoch
    except (ValueError, OSError, OverflowError):
        return "", 0.0


def _safe_size(value):
    if value is None or isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _safe_limit(value):
    """Parses an optional quota limit; absent means unlimited."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _response_status(response):
    status = getattr(response, "status", None)
    if status is None:
        status = getattr(response, "code", None)
    try:
        return int(status) if status is not None else 200
    except (TypeError, ValueError):
        return 200


def _response_header(response, name):
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    getter = getattr(headers, "get", None)
    if callable(getter):
        value = getter(name)
        if value is not None:
            return value
    getter = getattr(response, "getheader", None)
    if callable(getter):
        return getter(name)
    return None


def _parse_range_offset(range_header, default=0):
    """Returns the next upload byte from a Drive ``Range`` header.

    Google sends ``Range: bytes=0-524287`` for the confirmed prefix, so the
    next byte is the inclusive end offset plus one. A missing or malformed
    header falls back to the caller's default (the chunk end just sent).
    """
    try:
        fallback = max(0, int(default))
    except (TypeError, ValueError):
        fallback = 0
    if not isinstance(range_header, str):
        return fallback
    match = re.fullmatch(
        r"\s*bytes=(\d+)-(\d+)\s*", range_header, flags=re.IGNORECASE
    )
    if match is None:
        return fallback
    start = int(match.group(1))
    end = int(match.group(2))
    if end < start:
        return fallback
    return end + 1


def _response_close(response):
    close = getattr(response, "close", None)
    if callable(close):
        close()
        return
    try:
        with response:
            pass
    except Exception:  # noqa: BLE001 - closing a response must not fail
        pass


def _error_detail(error):
    try:
        raw = error.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - best-effort error detail
        return ""
    try:
        payload = json.loads(raw)
    except ValueError:
        return raw.strip()[:300]
    if isinstance(payload, dict):
        inner = payload.get("error")
        if isinstance(inner, dict):
            message = inner.get("message")
            if isinstance(message, str) and message:
                return message
        if isinstance(inner, str) and inner:
            description = payload.get("error_description")
            if isinstance(description, str) and description:
                return f"{inner}: {description}"
            return inner
    return ""


def _read_chunk(reader, size):
    """Reads up to ``size`` bytes, tolerating short file-like reads."""
    parts = []
    remaining = size
    while remaining > 0:
        chunk = reader.read(remaining)
        if not chunk:
            break
        parts.append(bytes(chunk))
        remaining -= len(chunk)
    return b"".join(parts)


class _DriveDownloadReader:
    """Streams one Drive file as a readable object for copy/upload resume."""

    def __init__(
        self,
        provider,
        remote_path,
        *,
        file_id=None,
        mime_type="",
        offset=0,
        limit=None,
    ):
        self._provider = provider
        self._remote_path = remote_path
        self._file_id = file_id
        self._mime_type = str(mime_type or "")
        self._offset = max(0, int(offset or 0))
        self._limit = None if limit is None else max(0, int(limit))
        self._remaining = self._limit
        self._skip = self._offset
        self._response = None
        self._status = 200
        self._closed = False

    def _open(self):
        file_id = self._file_id
        if not file_id:
            _path, file_id, mime_type = (
                self._provider._resolve_download_target(self._remote_path)
            )
            self._file_id = file_id
            self._mime_type = mime_type
        self._response = self._provider._open_media_response(
            self._remote_path,
            file_id,
            self._mime_type,
            self._offset,
        )
        self._status = _response_status(self._response)

    def _read_raw(self, size):
        try:
            return self._response.read(size)
        except OSError as error:
            raise RemoteFileSystemError(
                f"Could not download '{self._remote_path}': {error}"
            ) from error

    def read(self, size=-1):
        if self._closed:
            return b""
        if self._limit is not None and self._remaining <= 0:
            self.close()
            return b""
        if size is None or size < 0:
            chunks = []
            while True:
                chunk = self.read(CHUNK_SIZE)
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)
        if size == 0:
            return b""
        if self._response is None:
            self._open()
        wanted = size
        if self._limit is not None:
            wanted = min(wanted, self._remaining)
        while True:
            chunk = self._read_raw(wanted)
            if not chunk:
                self.close()
                return b""
            if self._skip and self._status != 206:
                if len(chunk) <= self._skip:
                    self._skip -= len(chunk)
                    continue
                chunk = chunk[self._skip:]
                self._skip = 0
            if self._limit is not None:
                if len(chunk) > self._remaining:
                    chunk = chunk[: self._remaining]
                self._remaining -= len(chunk)
                if self._remaining <= 0:
                    self.close()
            return chunk

    def close(self):
        if self._closed:
            return
        self._closed = True
        response = self._response
        self._response = None
        if response is not None:
            _response_close(response)


class _PrefixReader:
    """Yields the existing remote prefix first, then the new content."""

    def __init__(self, prefix, limit, tail):
        self._prefix = prefix
        self._remaining = max(0, int(limit))
        self._tail = tail
        self._prefix_closed = False

    def read(self, size=-1):
        if size is None or size < 0:
            chunks = []
            while True:
                chunk = self.read(CHUNK_SIZE)
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)
        if size == 0:
            return b""
        if self._remaining > 0:
            chunk = self._prefix.read(min(size, self._remaining))
            if not chunk:
                raise RemoteFileSystemError(
                    "Google Drive could not resume the upload: the existing "
                    "file is shorter than the recorded offset."
                )
            self._remaining -= len(chunk)
            if self._remaining == 0:
                self._close_prefix()
            return chunk
        return self._tail.read(size)

    def _close_prefix(self):
        if not self._prefix_closed:
            self._prefix_closed = True
            self._prefix.close()

    def close(self):
        self._close_prefix()


class GoogleDriveFileSystem(RemoteFileSystem):
    """A Google Drive connection backed by the REST API."""

    def __init__(
        self,
        profile,
        password="",
        *,
        client_id="",
        client_secret="",
        convert_uploads=False,
        document_export_format="docx",
        spreadsheet_export_format="xlsx",
        presentation_export_format="pptx",
        drawing_export_format="png",
        urlopen=None,
        sleep=None,
    ):
        super().__init__(profile, password)
        self._client_id = str(client_id or "").strip()
        self._client_secret = str(client_secret or "").strip()
        self._convert_uploads = bool(convert_uploads)
        self._export_formats = self._build_export_formats(
            {
                "document_export_format": document_export_format,
                "spreadsheet_export_format": spreadsheet_export_format,
                "presentation_export_format": presentation_export_format,
                "drawing_export_format": drawing_export_format,
            }
        )
        self._native_mimes_by_extension = {}
        for mime_type, (extension, _export_mime) in (
            self._export_formats.items()
        ):
            self._native_mimes_by_extension.setdefault(
                extension.casefold(), []
            ).append(mime_type)
        self._urlopen = urlopen or urllib.request.urlopen
        self._sleep = sleep if sleep is not None else time.sleep
        self._credential = self._load_credential(password)
        self._shared_drive_id = str(
            self.profile.get("shared_drive_id") or ""
        ).strip()
        self._root_folder_id_cache = None
        self._file_cache = {}
        root_id = self._shared_drive_id or "root"
        self._folder_cache = {"/": root_id}

    @staticmethod
    def _load_credential(password):
        if not password:
            raise RemoteAuthenticationError(
                "Google Drive authorization is missing. Connect the profile "
                "to sign in."
            )
        try:
            data = json.loads(password)
        except (TypeError, ValueError) as error:
            raise RemoteAuthenticationError(
                "The stored Google Drive authorization is invalid. Connect "
                "the profile again."
            ) from error
        if not isinstance(data, dict):
            raise RemoteAuthenticationError(
                "The stored Google Drive authorization is invalid. Connect "
                "the profile again."
            )
        access_token = str(data.get("access_token") or "")
        refresh_token = str(data.get("refresh_token") or "")
        if not access_token and not refresh_token:
            raise RemoteAuthenticationError(
                "The stored Google Drive authorization is invalid. Connect "
                "the profile again."
            )
        credential = dict(data)
        credential["access_token"] = access_token
        credential["refresh_token"] = refresh_token
        try:
            credential["expires_at"] = float(data.get("expires_at") or 0)
        except (TypeError, ValueError):
            credential["expires_at"] = 0.0
        return credential

    def _access_token(self, force_refresh=False):
        token = str(self._credential.get("access_token") or "")
        try:
            expires_at = float(self._credential.get("expires_at") or 0)
        except (TypeError, ValueError):
            expires_at = 0.0
        expired = not token or (
            expires_at > 0 and time.time() >= expires_at - EXPIRY_SKEW
        )
        if not force_refresh and not expired:
            return token

        refresh_token = str(self._credential.get("refresh_token") or "")
        if not refresh_token:
            raise RemoteAuthenticationError(
                "Google Drive authorization has expired. Connect the profile "
                "again."
            )
        if not self._client_id:
            raise RemoteAuthenticationError(
                "The Google OAuth client ID is not configured. Open Plugin "
                "settings for the Google Drive plugin."
            )
        endpoints = OAuthEndpoints(
            authorization_url=AUTHORIZATION_URL,
            token_url=TOKEN_URL,
            client_id=self._client_id,
            client_secret=self._client_secret,
        )
        try:
            payload = refresh_access_token(
                endpoints, refresh_token, urlopen=self._urlopen
            )
        except OAuthError as error:
            raise RemoteAuthenticationError(
                f"Google Drive authorization could not be refreshed: {error}"
            ) from error
        new_access = payload.get("access_token")
        if not isinstance(new_access, str) or not new_access:
            raise RemoteAuthenticationError(
                "Google Drive did not return a new access token. Connect the "
                "profile again."
            )
        self._credential["access_token"] = new_access
        if isinstance(payload.get("refresh_token"), str) and payload.get(
            "refresh_token"
        ):
            self._credential["refresh_token"] = payload["refresh_token"]
        expires_in = payload.get("expires_in")
        if expires_in is not None:
            try:
                self._credential["expires_at"] = time.time() + max(
                    0, int(expires_in)
                )
            except (TypeError, ValueError):
                self._credential["expires_at"] = 0.0
        return new_access

    def _retry_delay(self, error, attempt):
        headers = getattr(error, "headers", None)
        value = None
        if headers is not None:
            getter = getattr(headers, "get", None)
            if callable(getter):
                value = getter("Retry-After")
        if value:
            text = str(value).strip()
            delay = None
            try:
                delay = float(text)
            except ValueError:
                try:
                    parsed = email.utils.parsedate_to_datetime(text)
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
                    delay = (
                        parsed - datetime.datetime.now(datetime.timezone.utc)
                    ).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    delay = None
            if delay is not None and math.isfinite(delay):
                return max(0.0, min(delay, RETRY_MAX_DELAY))
        return min(
            RETRY_MAX_DELAY, RETRY_BASE_DELAY * (2 ** max(0, attempt))
        )

    def _authorized_status(self, callback, token, retry=True):
        attempts = MAX_ATTEMPTS if retry else 1
        for attempt in range(attempts):
            request = callback(token)
            try:
                return self._urlopen(request, timeout=REQUEST_TIMEOUT)
            except urllib.error.HTTPError as error:
                if (
                    error.code not in RETRY_STATUSES
                    or attempt + 1 >= attempts
                ):
                    raise
                delay = self._retry_delay(error, attempt)
                error.close()
                self._sleep(delay)

    @staticmethod
    def _http_error(error):
        detail = _error_detail(error)
        if error.code == 401:
            return RemoteAuthenticationError(
                "Google Drive rejected the authorization. Connect the "
                "profile again."
            )
        if error.code == 403 and "scope" in detail.casefold():
            return RemoteAuthenticationError(
                "Google Drive authorization does not allow this operation. "
                "Connect the profile again to grant the required permissions."
            )
        message = (
            f"Google Drive request failed (HTTP {error.code})"
            + (f": {detail}" if detail else ".")
        )
        return RemoteFileSystemError(message)

    def _open_api(
        self,
        url,
        *,
        method="GET",
        params=None,
        headers=None,
        data=None,
        json_response=True,
        accept_statuses=(),
        authorized=True,
        retry=True,
    ):
        if params:
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}{urllib.parse.urlencode(params)}"

        def send(token=None):
            request_headers = {
                "Accept": "application/json" if json_response else "*/*",
            }
            if token:
                request_headers["Authorization"] = f"Bearer {token}"
            if headers:
                request_headers.update(headers)
            return urllib.request.Request(
                url, data=data, headers=request_headers, method=method
            )

        try:
            if not authorized:
                try:
                    response = self._authorized_status(
                        send, None, retry=retry
                    )
                except urllib.error.HTTPError as error:
                    if error.code in accept_statuses:
                        return error
                    raise
            else:
                token = self._access_token()
                try:
                    response = self._authorized_status(
                        send, token, retry=retry
                    )
                except urllib.error.HTTPError as error:
                    if error.code != 401:
                        raise
                    error.close()
                    token = self._access_token(force_refresh=True)
                    response = self._authorized_status(
                        send, token, retry=retry
                    )
        except urllib.error.HTTPError as error:
            if error.code in accept_statuses:
                return error
            raise self._http_error(error) from error
        except urllib.error.URLError as error:
            raise RemoteFileSystemError(
                f"Could not reach Google Drive: {error.reason}"
            ) from error
        except OSError as error:
            raise RemoteFileSystemError(
                f"Could not reach Google Drive: {error}"
            ) from error
        return response

    def _read_json_response(self, response):
        try:
            with response:
                raw = response.read()
        except OSError as error:
            raise RemoteFileSystemError(
                f"Could not read the Google Drive response: {error}"
            ) from error
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise RemoteFileSystemError(
                "Google Drive returned an invalid response."
            ) from error
        if not isinstance(payload, dict):
            raise RemoteFileSystemError(
                "Google Drive returned an invalid response."
            )
        return payload

    @staticmethod
    def _consume_response(response):
        try:
            with response:
                response.read()
        except OSError as error:
            raise RemoteFileSystemError(
                f"Could not read the Google Drive response: {error}"
            ) from error

    def _get_json(self, url, params=None):
        response = self._open_api(url, params=params, json_response=True)
        return self._read_json_response(response)

    @staticmethod
    def _normalize_path(path):
        parts = []
        for part in str(path or "/").replace("\\", "/").split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(part)
        return "/" + "/".join(parts)

    @staticmethod
    def _split_virtual_path(path):
        parts = [part for part in str(path or "").split("/") if part]
        if parts and parts[0] in VIRTUAL_VIEWS:
            return parts[0], parts[1:]
        return None, []

    @classmethod
    def _reject_virtual_path(cls, path, action="modify"):
        normalized = cls._normalize_path(path)
        view, _rest = cls._split_virtual_path(normalized)
        if view is not None:
            raise RemoteFileSystemError(
                f"Google Drive virtual view '/{view}' is read-only; cannot "
                f"{action} '{normalized}'."
            )
        return normalized

    @staticmethod
    def _write_target(path):
        normalized = GoogleDriveFileSystem._reject_virtual_path(path)
        if normalized == "/":
            raise RemoteFileSystemError(
                "Google Drive cannot modify the root folder."
            )
        name = posixpath.basename(normalized)
        if not name or name in (".", "..") or "/" in name or "\\" in name:
            raise RemoteFileSystemError(
                f"Invalid Google Drive name: '{name}'."
            )
        parent = posixpath.dirname(normalized) or "/"
        return normalized, parent, name

    @staticmethod
    def _build_export_formats(options):
        formats = {}
        for option, (native_mime, default, choices) in (
            EXPORT_FORMAT_OPTIONS.items()
        ):
            value = str(options.get(option) or "").strip().lower()
            if value not in choices:
                value = default
            formats[native_mime] = choices[value]
        return formats

    @staticmethod
    def _is_native_document(entry):
        mime = str(entry.get("mimeType") or "")
        return mime.startswith(GOOGLE_NATIVE_PREFIX) and mime != FOLDER_MIME

    def _display_name(self, name, mime_type):
        export = self._export_formats.get(str(mime_type or ""))
        return f"{name}{export[0]}" if export else name

    def _list_params(self):
        params = {
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if self._shared_drive_id:
            params["corpora"] = "drive"
            params["driveId"] = self._shared_drive_id
        return params

    def _root_folder_id(self):
        if self._root_folder_id_cache is not None:
            return self._root_folder_id_cache
        if self._shared_drive_id:
            self._root_folder_id_cache = self._shared_drive_id
            return self._root_folder_id_cache
        data = self._get_json(
            f"{API_BASE}/files/root",
            {"fields": "id", "supportsAllDrives": "true"},
        )
        root_id = str(data.get("id") or "")
        if not root_id:
            raise RemoteFileSystemError(
                "Google Drive returned an invalid root folder."
            )
        self._root_folder_id_cache = root_id
        return root_id

    def _get_file_metadata(self, file_id):
        file_id = str(file_id or "")
        if not file_id:
            return None
        if file_id in self._file_cache:
            return self._file_cache[file_id]
        try:
            data = self._get_json(
                f"{API_BASE}/files/{urllib.parse.quote(file_id, safe='')}",
                {
                    "fields": SHORTCUT_FIELDS,
                    "supportsAllDrives": "true",
                },
            )
        except RemoteAuthenticationError:
            raise
        except RemoteFileSystemError:
            self._file_cache[file_id] = None
            return None
        self._file_cache[file_id] = data
        return data

    @staticmethod
    def _shortcut_target(entry):
        details = entry.get("shortcutDetails")
        if not isinstance(details, dict):
            return "", ""
        return (
            str(details.get("targetId") or ""),
            str(details.get("targetMimeType") or ""),
        )

    def _build_path_for_id(self, target_id):
        root_id = self._root_folder_id()
        parts = []
        seen = set()
        current_id = str(target_id or "")
        target_meta = None
        while current_id:
            if current_id == root_id or (
                not self._shared_drive_id and current_id == "root"
            ):
                break
            if current_id in seen:
                return None, None
            seen.add(current_id)
            meta = self._get_file_metadata(current_id)
            if meta is None or meta.get("trashed"):
                return None, None
            mime_type = str(meta.get("mimeType") or "")
            if mime_type == SHORTCUT_MIME:
                next_id, _hint = self._shortcut_target(meta)
                if not next_id:
                    return None, None
                current_id = next_id
                continue
            if target_meta is None:
                target_meta = meta
            raw_name = str(meta.get("name") or "")
            if (
                not raw_name
                or raw_name in (".", "..")
                or "/" in raw_name
                or "\\" in raw_name
            ):
                return None, None
            parts.append(self._display_name(raw_name, mime_type))
            parents = meta.get("parents")
            if not isinstance(parents, list) or not parents:
                return None, None
            parent_id = str(parents[0] or "")
            if not parent_id:
                return None, None
            current_id = parent_id
        if target_meta is None or not parts:
            return None, None
        return "/" + "/".join(reversed(parts)), target_meta

    def _shortcut_link(self, entry):
        target_id, _hint = self._shortcut_target(entry)
        if not target_id:
            return "", None, True
        try:
            path, target_meta = self._build_path_for_id(target_id)
        except RemoteAuthenticationError:
            raise
        except RemoteFileSystemError:
            return "", None, True
        if (
            not path
            or target_meta is None
            or target_meta.get("trashed")
        ):
            return "", None, True
        return path, target_meta, False

    def _query_all_files(self, query, fields, page_size=100):
        """Fetches every page of a ``files.list`` query."""
        files = []
        page_token = None
        seen_tokens = set()
        while True:
            params = {
                "q": query,
                "fields": fields,
                "pageSize": page_size,
                **self._list_params(),
            }
            if page_token:
                params["pageToken"] = page_token
            data = self._get_json(f"{API_BASE}/files", params)
            page_files = data.get("files", [])
            if not isinstance(page_files, list):
                raise RemoteFileSystemError(
                    "Google Drive returned an invalid file list."
                )
            files.extend(page_files)
            next_token = data.get("nextPageToken")
            if not next_token:
                break
            next_token = str(next_token)
            if next_token in seen_tokens:
                raise RemoteFileSystemError(
                    "Google Drive returned a repeated page token."
                )
            seen_tokens.add(next_token)
            page_token = next_token
        return files

    @staticmethod
    def _selection_rank(item, display_name=""):
        """Deterministic ranking for duplicate names in the same folder.

        Entries whose raw Drive name matches the displayed name win over
        generated native-document export names, then the most recently
        modified entry wins, and the file ID is the final stable tie-breaker.
        """
        raw_name = str(item.get("name") or "")
        _modified, epoch = _parse_time(item.get("modifiedTime"))
        exact = 1 if display_name and raw_name == display_name else 0
        return (-exact, -epoch, str(item.get("id") or ""))

    def _ranked_entries(self, items, requested_name=None, fallback_name=""):
        ranked = []
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_name = str(
                item.get("name") or fallback_name or requested_name or ""
            )
            mime_type = str(item.get("mimeType") or "")
            if (
                requested_name is not None
                and self._display_name(raw_name, mime_type)
                != requested_name
            ):
                continue
            _modified, epoch = _parse_time(item.get("modifiedTime"))
            exact = (
                1
                if requested_name is not None and raw_name == requested_name
                else 0
            )
            rank = (-exact, -epoch, str(item.get("id") or ""))
            ranked.append((rank, item))
        ranked.sort(key=lambda pair: pair[0])
        return [item for _rank, item in ranked]

    def _canonical_entry(self, items, requested_name=None, fallback_name=""):
        ranked = self._ranked_entries(items, requested_name, fallback_name)
        return ranked[0] if ranked else None

    def _find_folder_shortcut(self, parent_id, name):
        query = (
            f"'{_escape_query(parent_id)}' in parents "
            f"and name = '{_escape_query(name)}' "
            f"and mimeType = '{SHORTCUT_MIME}' and trashed = false"
        )
        files = self._query_all_files(
            query,
            (
                "files(id, name, mimeType, modifiedTime, "
                "shortcutDetails(targetId, targetMimeType))"
            ),
            page_size=1000,
        )
        for item in self._ranked_entries(files, name, fallback_name=name):
            target_id, target_mime = self._shortcut_target(item)
            if not target_id:
                continue
            if target_mime == FOLDER_MIME:
                return target_id
            if not target_mime:
                meta = self._get_file_metadata(target_id)
                if (
                    meta is not None
                    and not meta.get("trashed")
                    and meta.get("mimeType") == FOLDER_MIME
                ):
                    return target_id
        return None

    def _query_virtual_files(self, view):
        """Returns Drive items shown by one virtual view at the root."""
        if view == VIRTUAL_VIEW_STARRED:
            query = "starred = true and trashed = false"
            order_by = None
            limit = None
            page_size = 1000
        elif view == VIRTUAL_VIEW_RECENT:
            query = "trashed = false"
            order_by = "modifiedTime desc"
            limit = RECENT_VIEW_LIMIT
            page_size = RECENT_VIEW_LIMIT
        elif view == VIRTUAL_VIEW_SHARED_WITH_ME:
            query = "sharedWithMe = true and trashed = false"
            order_by = None
            limit = None
            page_size = 1000
        else:
            raise RemoteFileSystemError(
                f"Unknown Google Drive virtual view: '{view}'."
            )
        files = []
        page_token = None
        seen_tokens = set()
        while True:
            params = {
                "q": query,
                "fields": FILES_FIELDS,
                "pageSize": page_size,
                **self._list_params(),
            }
            if order_by:
                params["orderBy"] = order_by
            if page_token:
                params["pageToken"] = page_token
            data = self._get_json(f"{API_BASE}/files", params)
            page_files = data.get("files", [])
            if not isinstance(page_files, list):
                raise RemoteFileSystemError(
                    "Google Drive returned an invalid file list."
                )
            files.extend(page_files)
            if limit is not None and len(files) >= limit:
                return files[:limit]
            next_token = data.get("nextPageToken")
            if not next_token:
                break
            next_token = str(next_token)
            if next_token in seen_tokens:
                raise RemoteFileSystemError(
                    "Google Drive returned a repeated page token."
                )
            seen_tokens.add(next_token)
            page_token = next_token
        return files

    def _virtual_entries(self, view):
        base_path = "/" + view
        selected = {}
        for item in self._query_virtual_files(view):
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("name") or "")
            if (
                not raw_name
                or raw_name in (".", "..")
                or "/" in raw_name
                or "\\" in raw_name
            ):
                continue
            mime_type = str(item.get("mimeType") or "")
            name = self._display_name(raw_name, mime_type)
            rank = self._selection_rank(item, name)
            previous = selected.get(name)
            if previous is None or rank < previous[0]:
                selected[name] = (rank, item)
        entries = []
        for name, (_rank, item) in selected.items():
            mime_type = str(item.get("mimeType") or "")
            modified, epoch = _parse_time(item.get("modifiedTime"))
            entry_path = posixpath.join(base_path, name)
            if mime_type == SHORTCUT_MIME:
                link_target, target_meta, broken = self._shortcut_link(item)
                target_mime = (
                    str(target_meta.get("mimeType") or "")
                    if target_meta is not None
                    else ""
                )
                is_dir = not broken and target_mime == FOLDER_MIME
                size = (
                    0
                    if is_dir or broken or target_meta is None
                    else _safe_size(target_meta.get("size"))
                )
                entries.append(
                    RemoteEntry(
                        name=name,
                        path=entry_path,
                        is_dir=is_dir,
                        size=size,
                        modified=modified,
                        modified_epoch=epoch,
                        is_symlink=True,
                        link_target=link_target,
                        is_broken_symlink=broken,
                    )
                )
                continue
            is_dir = mime_type == FOLDER_MIME
            entries.append(
                RemoteEntry(
                    name=name,
                    path=entry_path,
                    is_dir=is_dir,
                    size=0 if is_dir else _safe_size(item.get("size")),
                    modified=modified,
                    modified_epoch=epoch,
                )
            )
        entries.sort(key=lambda entry: (not entry.is_dir, entry.name.casefold()))
        return entries

    def _virtual_item(self, view, requested_name):
        items = []
        for item in self._query_virtual_files(view):
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("name") or "")
            mime_type = str(item.get("mimeType") or "")
            if self._display_name(raw_name, mime_type) == requested_name:
                items.append(item)
        return self._canonical_entry(
            items, requested_name=requested_name, fallback_name=requested_name
        )

    def _folder_id_from_item(self, item, label):
        file_id = str(item.get("id") or "")
        mime_type = str(item.get("mimeType") or "")
        if mime_type == FOLDER_MIME:
            if not file_id:
                raise RemoteFileSystemError(
                    f"Google Drive returned an invalid folder entry for "
                    f"'{label}'."
                )
            return file_id
        if mime_type == SHORTCUT_MIME:
            target_id, _hint = self._shortcut_target(item)
            if not target_id:
                raise RemoteFileSystemError(
                    f"Google Drive folder not found: '{label}'"
                )
            meta = self._get_file_metadata(target_id)
            if (
                meta is None
                or meta.get("trashed")
                or str(meta.get("mimeType") or "") != FOLDER_MIME
            ):
                raise RemoteFileSystemError(
                    f"Google Drive folder not found: '{label}'"
                )
            return str(meta.get("id") or target_id)
        raise RemoteFileSystemError(
            f"Google Drive folder not found: '{label}'"
        )

    def _resolve_folder_id(self, path):
        normalized = self._normalize_path(path)
        if normalized in self._folder_cache:
            return self._folder_cache[normalized]
        view, rest = self._split_virtual_path(normalized)
        if view is not None:
            if not rest:
                raise RemoteFileSystemError(
                    f"Google Drive virtual view '/{view}' is read-only."
                )
            first = rest[0]
            first_path = f"/{view}/{first}"
            item = self._virtual_item(view, first)
            if item is None:
                raise RemoteFileSystemError(
                    f"Google Drive folder not found: '{first_path}'"
                )
            parent_id = self._folder_id_from_item(item, first_path)
            self._folder_cache[first_path] = parent_id
            current = first_path
            parts = rest[1:]
        else:
            parent_id = self._shared_drive_id or "root"
            current = ""
            parts = [item for item in normalized.split("/") if item]
        for part in parts:
            current = f"{current}/{part}"
            cached = self._folder_cache.get(current)
            if cached is not None:
                parent_id = cached
                continue
            query = (
                f"'{_escape_query(parent_id)}' in parents "
                f"and name = '{_escape_query(part)}' "
                f"and mimeType = '{FOLDER_MIME}' and trashed = false"
            )
            files = self._query_all_files(
                query,
                "files(id, name, mimeType, modifiedTime)",
                page_size=1000,
            )
            if not files:
                file_id = self._find_folder_shortcut(parent_id, part)
                if file_id is None:
                    raise RemoteFileSystemError(
                        f"Google Drive folder not found: '{current}'"
                    )
                self._folder_cache[current] = file_id
                parent_id = file_id
                continue
            item = self._canonical_entry(
                files, requested_name=part, fallback_name=part
            )
            file_id = str((item or {}).get("id") or "")
            if not file_id:
                raise RemoteFileSystemError(
                    f"Google Drive returned an invalid folder entry for "
                    f"'{current}'."
                )
            self._folder_cache[current] = file_id
            parent_id = file_id
        return parent_id

    def _query_entries(self, parent_id, query_name, mime_type=None):
        query = (
            f"'{_escape_query(parent_id)}' in parents "
            f"and name = '{_escape_query(query_name)}'"
        )
        if mime_type:
            query += f" and mimeType = '{_escape_query(mime_type)}'"
        query += " and trashed = false"
        return self._query_all_files(
            query,
            f"files({SHORTCUT_FIELDS})",
            page_size=1000,
        )

    def _select_entry(self, files, requested_name, fallback_name):
        item = self._canonical_entry(
            files, requested_name=requested_name, fallback_name=fallback_name
        )
        if item is None:
            return None
        file_id = str(item.get("id") or "")
        if not file_id:
            raise RemoteFileSystemError(
                f"Google Drive returned an invalid file entry for "
                f"'{requested_name}'."
            )
        return item

    def _find_entry(self, parent_id, query_name, requested_name, mime_type=None):
        files = self._query_entries(parent_id, query_name, mime_type)
        return self._select_entry(files, requested_name, query_name)

    def _find_named_entry(self, parent_id, name):
        entry = self._find_entry(parent_id, name, name)
        if entry is not None:
            return entry
        extension = posixpath.splitext(name)[1].casefold()
        native_mimes = self._native_mimes_by_extension.get(extension)
        if not native_mimes:
            return None
        base_name = name[: -len(extension)]
        if not base_name:
            return None
        files = []
        for native_mime in native_mimes:
            files.extend(
                self._query_entries(parent_id, base_name, native_mime)
            )
        return self._select_entry(files, name, base_name)

    def _lookup_entry(self, remote_path):
        normalized = self._normalize_path(remote_path)
        view, rest = self._split_virtual_path(normalized)
        if view is not None:
            if not rest:
                return None
            if len(rest) == 1:
                return self._virtual_item(view, rest[0])
            parent = "/" + "/".join([view] + rest[:-1])
            parent_id = self._resolve_folder_id(parent)
            return self._find_named_entry(parent_id, rest[-1])
        parent = posixpath.dirname(normalized) or "/"
        name = posixpath.basename(normalized)
        parent_id = self._resolve_folder_id(parent)
        return self._find_named_entry(parent_id, name)

    def _require_entry(self, remote_path):
        normalized = self._reject_virtual_path(remote_path)
        entry = self._lookup_entry(normalized)
        if entry is None:
            raise RemoteFileSystemError(
                f"Google Drive file not found: '{normalized}'"
            )
        return normalized, entry

    def _resolve_download_target(self, remote_path):
        normalized = self._normalize_path(remote_path)
        if normalized == "/":
            raise RemoteFileSystemError(
                "Google Drive cannot download the root folder as a file."
            )
        entry = self._lookup_entry(normalized)
        if entry is None:
            raise RemoteFileSystemError(
                f"Google Drive file not found: '{normalized}'"
            )
        mime_type = str(entry.get("mimeType") or "")
        if mime_type == FOLDER_MIME:
            raise RemoteFileSystemError(
                f"Google Drive item is a folder: '{normalized}'"
            )
        file_id = str(entry.get("id") or "")
        if not file_id:
            raise RemoteFileSystemError(
                f"Google Drive returned an invalid file entry for "
                f"'{normalized}'."
            )
        seen = set()
        while mime_type == SHORTCUT_MIME:
            if file_id in seen:
                raise RemoteFileSystemError(
                    f"Google Drive shortcut is broken: '{normalized}'."
                )
            seen.add(file_id)
            target_id, _hint = self._shortcut_target(entry)
            if not target_id:
                raise RemoteFileSystemError(
                    f"Google Drive shortcut target not found: '{normalized}'"
                )
            target_meta = self._get_file_metadata(target_id)
            if target_meta is None or target_meta.get("trashed"):
                raise RemoteFileSystemError(
                    f"Google Drive shortcut target not found: '{normalized}'"
                )
            entry = target_meta
            file_id = str(entry.get("id") or target_id)
            mime_type = str(entry.get("mimeType") or "")
            if mime_type == FOLDER_MIME:
                raise RemoteFileSystemError(
                    f"Google Drive item is a folder: '{normalized}'"
                )
        if (
            self._is_native_document(entry)
            and mime_type not in self._export_formats
        ):
            raise RemoteFileSystemError(
                "Google Drive cannot download the native Google document "
                f"'{normalized}'."
            )
        return normalized, file_id, mime_type

    def _resolve_file_id(self, remote_path):
        _normalized, file_id, _mime_type = self._resolve_download_target(
            remote_path
        )
        return file_id

    def _open_media_response(self, remote_path, file_id, mime_type, offset):
        quoted_id = urllib.parse.quote(file_id, safe="")
        headers = {"Range": f"bytes={offset}-"} if offset else None
        export = self._export_formats.get(str(mime_type or ""))
        if export is not None:
            return self._open_api(
                f"{API_BASE}/files/{quoted_id}/export",
                params={"mimeType": export[1]},
                headers=headers,
                json_response=False,
            )
        return self._open_api(
            f"{API_BASE}/files/{quoted_id}",
            params={"alt": "media", "supportsAllDrives": "true"},
            headers=headers,
            json_response=False,
        )

    @staticmethod
    def _validated_drive_id(drive_id):
        value = str(drive_id or "").strip()
        if (
            not value
            or any(character.isspace() for character in value)
            or "/" in value
            or "\\" in value
        ):
            raise RemoteFileSystemError(
                "A valid Google Drive Shared Drive ID is required."
            )
        return value

    @staticmethod
    def _validated_drive_name(name):
        value = str(name or "").strip()
        if (
            not value
            or any(ord(character) < 32 for character in value)
            or "\x7f" in value
        ):
            raise RemoteFileSystemError(
                "A valid Google Drive Shared Drive name is required."
            )
        return value

    @classmethod
    def _shared_drive_from_payload(cls, payload, fallback_name=""):
        if not isinstance(payload, dict):
            raise RemoteFileSystemError(
                "Google Drive returned an invalid Shared Drive entry."
            )
        drive_id = str(payload.get("id") or "").strip()
        name = str(payload.get("name") or fallback_name or drive_id).strip()
        if not drive_id or not name:
            raise RemoteFileSystemError(
                "Google Drive returned an invalid Shared Drive entry."
            )
        return {"id": drive_id, "name": name}

    def list_shared_drives(self):
        """Lists Shared Drives available to the authenticated account."""
        with self._lock:
            drives = []
            seen_ids = set()
            page_token = None
            seen_tokens = set()
            while True:
                params = {
                    "pageSize": 100,
                    "fields": DRIVES_FIELDS,
                }
                if page_token:
                    params["pageToken"] = page_token
                data = self._get_json(f"{API_BASE}/drives", params)
                items = data.get("drives", [])
                if not isinstance(items, list):
                    raise RemoteFileSystemError(
                        "Google Drive returned an invalid shared drive list."
                    )
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    drive_id = str(item.get("id") or "").strip()
                    if not drive_id or drive_id in seen_ids:
                        continue
                    seen_ids.add(drive_id)
                    name = str(item.get("name") or drive_id)
                    drives.append({"id": drive_id, "name": name})
                next_token = data.get("nextPageToken")
                if not next_token:
                    break
                next_token = str(next_token)
                if next_token in seen_tokens:
                    raise RemoteFileSystemError(
                        "Google Drive returned a repeated page token."
                    )
                seen_tokens.add(next_token)
                page_token = next_token
            drives.sort(
                key=lambda drive: (
                    drive["name"].casefold(),
                    drive["id"],
                )
            )
            return drives

    def create_shared_drive(self, name):
        """Creates a Shared Drive through ``drives.create``."""
        drive_name = self._validated_drive_name(name)
        with self._lock:
            response = self._open_api(
                f"{API_BASE}/drives",
                method="POST",
                params={
                    "requestId": uuid.uuid4().hex,
                    "fields": DRIVE_FIELDS,
                },
                headers={"Content-Type": "application/json; charset=UTF-8"},
                data=json.dumps({"name": drive_name}).encode("utf-8"),
                json_response=True,
                retry=False,
            )
            data = self._read_json_response(response)
            return self._shared_drive_from_payload(data, drive_name)

    def rename_shared_drive(self, drive_id, name):
        """Renames a Shared Drive through ``drives.update``."""
        drive_name = self._validated_drive_name(name)
        drive_id = self._validated_drive_id(drive_id)
        quoted = urllib.parse.quote(drive_id, safe="")
        with self._lock:
            response = self._open_api(
                f"{API_BASE}/drives/{quoted}",
                method="PATCH",
                params={"fields": DRIVE_FIELDS},
                headers={"Content-Type": "application/json; charset=UTF-8"},
                data=json.dumps({"name": drive_name}).encode("utf-8"),
                json_response=True,
            )
            data = self._read_json_response(response)
            return self._shared_drive_from_payload(data, drive_name)

    def delete_shared_drive(self, drive_id):
        """Deletes a Shared Drive through ``drives.delete``."""
        drive_id = self._validated_drive_id(drive_id)
        quoted = urllib.parse.quote(drive_id, safe="")
        with self._lock:
            response = self._open_api(
                f"{API_BASE}/drives/{quoted}",
                method="DELETE",
                json_response=True,
            )
            self._consume_response(response)

    def _listdir(self, path):
        normalized = self._normalize_path(path)
        view, rest = self._split_virtual_path(normalized)
        if view is not None and not rest:
            return self._virtual_entries(view)
        folder_id = self._resolve_folder_id(normalized)
        query = f"'{_escape_query(folder_id)}' in parents and trashed = false"
        files = self._query_all_files(query, FILES_FIELDS, page_size=1000)
        selected = {}
        for item in files:
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("name") or "")
            if (
                not raw_name
                or raw_name in (".", "..")
                or "/" in raw_name
                or "\\" in raw_name
            ):
                continue
            mime_type = str(item.get("mimeType") or "")
            name = self._display_name(raw_name, mime_type)
            rank = self._selection_rank(item, name)
            previous = selected.get(name)
            if previous is None or rank < previous[0]:
                selected[name] = (rank, item)
        entries = []
        for name, (_rank, item) in selected.items():
            mime_type = str(item.get("mimeType") or "")
            modified, epoch = _parse_time(item.get("modifiedTime"))
            if mime_type == SHORTCUT_MIME:
                link_target, target_meta, broken = self._shortcut_link(item)
                target_mime = (
                    str(target_meta.get("mimeType") or "")
                    if target_meta is not None
                    else ""
                )
                is_dir = not broken and target_mime == FOLDER_MIME
                size = (
                    0
                    if is_dir or broken or target_meta is None
                    else _safe_size(target_meta.get("size"))
                )
                entries.append(
                    RemoteEntry(
                        name=name,
                        path=posixpath.join(normalized, name),
                        is_dir=is_dir,
                        size=size,
                        modified=modified,
                        modified_epoch=epoch,
                        is_symlink=True,
                        link_target=link_target,
                        is_broken_symlink=broken,
                    )
                )
                continue
            is_dir = mime_type == FOLDER_MIME
            entries.append(
                RemoteEntry(
                    name=name,
                    path=posixpath.join(normalized, name),
                    is_dir=is_dir,
                    size=0 if is_dir else _safe_size(item.get("size")),
                    modified=modified,
                    modified_epoch=epoch,
                )
            )
        entries.sort(key=lambda entry: (not entry.is_dir, entry.name.casefold()))
        return entries

    @staticmethod
    def _search_pattern_literal(pattern):
        parts = re.split(r"[*?\[\]]+", str(pattern or ""))
        literal = ""
        for part in parts:
            if len(part) > len(literal):
                literal = part
        return literal.strip()

    @staticmethod
    def _search_option_extensions(options):
        raw = options.get("extensions")
        if isinstance(raw, str):
            raw = raw.replace(";", ",").replace(",", " ").split()
        if not isinstance(raw, (list, tuple)):
            return ()
        extensions = []
        for item in raw:
            text = str(item or "").strip().lstrip("*").lstrip(".")
            if text and text not in extensions:
                extensions.append(text)
        return tuple(extensions)

    @staticmethod
    def _search_exclusions(raw_paths):
        if raw_paths is None:
            return set()
        if isinstance(raw_paths, str):
            lines = raw_paths.splitlines()
        elif isinstance(raw_paths, (list, tuple)):
            lines = raw_paths
        else:
            lines = [raw_paths]
        excluded = set()
        for item in lines:
            if not isinstance(item, str):
                continue
            text = item.strip()
            if not text:
                continue
            excluded.add(
                GoogleDriveFileSystem._normalize_path(text)
            )
        return excluded

    @staticmethod
    def _search_path_excluded(path, excluded):
        if not excluded:
            return False
        if path in excluded or "/" in excluded:
            return True
        for item in excluded:
            if item != "/" and path.startswith(item + "/"):
                return True
        return False

    @staticmethod
    def _search_name_matches(name, pattern, case_sensitive):
        candidate = name if case_sensitive else name.casefold()
        return fnmatch.fnmatchcase(candidate, pattern)

    @staticmethod
    def _search_extension_matches(name, extensions, case_sensitive):
        if not extensions:
            return True
        candidate = name if case_sensitive else name.casefold()
        for extension in extensions:
            suffix = extension if case_sensitive else extension.casefold()
            if candidate.endswith("." + suffix):
                return True
        return False

    def _path_from_folder_id(self, folder_id, root_id):
        parts = []
        seen = set()
        current = str(folder_id or "")
        while current:
            if current == root_id or (
                not self._shared_drive_id and current == "root"
            ):
                return "/" + "/".join(reversed(parts))
            if current in seen:
                return None
            seen.add(current)
            meta = self._get_file_metadata(current)
            if meta is None or meta.get("trashed"):
                return None
            mime_type = str(meta.get("mimeType") or "")
            if mime_type != FOLDER_MIME:
                return None
            raw_name = str(meta.get("name") or "")
            if (
                not raw_name
                or raw_name in (".", "..")
                or "/" in raw_name
                or "\\" in raw_name
            ):
                return None
            parts.append(raw_name)
            parents = meta.get("parents")
            if not isinstance(parents, list) or not parents:
                return None
            current = str(parents[0] or "")
        return None

    def _search_entry_path(self, item, root_id):
        raw_name = str(item.get("name") or "")
        if (
            not raw_name
            or raw_name in (".", "..")
            or "/" in raw_name
            or "\\" in raw_name
        ):
            return None
        parents = item.get("parents")
        if not isinstance(parents, list) or not parents:
            return None
        parent_id = str(parents[0] or "")
        if not parent_id:
            return None
        parent_path = self._path_from_folder_id(parent_id, root_id)
        if parent_path is None:
            return None
        mime_type = str(item.get("mimeType") or "")
        name = self._display_name(raw_name, mime_type)
        return posixpath.join(parent_path, name)

    def search(self, path, options=None, checkpoint=None):
        """Searches Drive with a ``files.list`` query instead of walking."""
        options = options if isinstance(options, dict) else {}
        normalized = self._normalize_path(path)
        pattern = str(options.get("file_name") or "*").strip() or "*"
        case_sensitive = bool(options.get("case_sensitive", False))
        match_pattern = pattern if case_sensitive else pattern.casefold()
        extensions = self._search_option_extensions(options)
        extension_case_sensitive = bool(
            options.get("extension_case_sensitive", False)
        )
        include_hidden = bool(options.get("include_hidden", True))
        excluded = self._search_exclusions(options.get("exclude_paths"))
        literal = self._search_pattern_literal(pattern)

        with self._lock:
            self._resolve_folder_id(normalized)
            root_id = self._root_folder_id()
            query = (
                "trashed = false and "
                "mimeType != 'application/vnd.google-apps.folder'"
            )
            if literal:
                escaped = _escape_query(literal)
                if literal.startswith("."):
                    query += (
                        f" and (name contains '{escaped}' "
                        "or mimeType contains "
                        f"'{GOOGLE_NATIVE_PREFIX}')"
                    )
                else:
                    query += f" and name contains '{escaped}'"
            if checkpoint is not None:
                checkpoint()
            files = self._query_all_files(
                query, SEARCH_FIELDS, page_size=1000
            )
            selected = {}
            prefix = (
                "/"
                if normalized == "/"
                else normalized.rstrip("/") + "/"
            )
            for item in files:
                if checkpoint is not None:
                    checkpoint()
                if not isinstance(item, dict) or item.get("trashed"):
                    continue
                raw_name = str(item.get("name") or "")
                if (
                    not raw_name
                    or raw_name in (".", "..")
                    or "/" in raw_name
                    or "\\" in raw_name
                ):
                    continue
                mime_type = str(item.get("mimeType") or "")
                display_name = self._display_name(raw_name, mime_type)
                entry_path = self._search_entry_path(item, root_id)
                if not entry_path or not entry_path.startswith(prefix):
                    continue
                if not include_hidden and display_name.startswith("."):
                    continue
                if self._search_path_excluded(entry_path, excluded):
                    continue
                if not self._search_name_matches(
                    display_name, match_pattern, case_sensitive
                ):
                    continue
                if not self._search_extension_matches(
                    display_name, extensions, extension_case_sensitive
                ):
                    continue
                is_shortcut = mime_type == SHORTCUT_MIME
                link_target = ""
                broken = False
                target_meta = item
                is_dir = mime_type == FOLDER_MIME
                if is_shortcut:
                    link_target, target_meta, broken = self._shortcut_link(
                        item
                    )
                    target_mime = (
                        str(target_meta.get("mimeType") or "")
                        if target_meta is not None
                        else ""
                    )
                    is_dir = not broken and target_mime == FOLDER_MIME
                if is_dir:
                    continue
                modified, epoch = _parse_time(item.get("modifiedTime"))
                if is_shortcut:
                    size = (
                        0
                        if broken or target_meta is None
                        else _safe_size(target_meta.get("size"))
                    )
                else:
                    size = _safe_size(item.get("size"))
                entry = RemoteEntry(
                    name=display_name,
                    path=entry_path,
                    is_dir=False,
                    size=size,
                    modified=modified,
                    modified_epoch=epoch,
                    is_symlink=is_shortcut,
                    link_target=link_target,
                    is_broken_symlink=broken,
                )
                rank = self._selection_rank(item, display_name)
                previous = selected.get(entry_path)
                if previous is None or rank < previous[0]:
                    selected[entry_path] = (rank, entry)
            entries = [
                entry for _rank, entry in selected.values()
            ]
            entries.sort(
                key=lambda entry: (entry.path.casefold(), entry.path)
            )
            return entries

    def checksums(self, path, algorithms=None):
        """Returns Drive checksum metadata without downloading file bytes."""
        normalized = self._normalize_path(path)
        if normalized == "/":
            raise RemoteFileSystemError(
                "Google Drive cannot read checksum metadata for the root "
                "folder."
            )
        if algorithms is None:
            requested = list(CHECKSUM_FIELDS_BY_ALGORITHM)
        else:
            if isinstance(algorithms, str):
                values = [algorithms]
            elif isinstance(algorithms, (list, tuple, set, frozenset)):
                values = list(algorithms)
            else:
                return {}
            requested = []
            for value in values:
                if not isinstance(value, str):
                    continue
                name = value.strip().lower().replace("-", "")
                if (
                    name in CHECKSUM_FIELDS_BY_ALGORITHM
                    and name not in requested
                ):
                    requested.append(name)
            if not requested:
                return {}
        with self._lock:
            _normalized, file_id, mime_type = self._resolve_download_target(
                normalized
            )
            if self._is_native_document({"mimeType": mime_type}):
                return {}
            data = self._get_json(
                f"{API_BASE}/files/{urllib.parse.quote(file_id, safe='')}",
                {
                    "fields": CHECKSUM_FIELDS,
                    "supportsAllDrives": "true",
                },
            )
            if not isinstance(data, dict):
                raise RemoteFileSystemError(
                    "Google Drive returned invalid checksum metadata."
                )
            results = {}
            for algorithm in requested:
                field = CHECKSUM_FIELDS_BY_ALGORITHM[algorithm]
                value = data.get(field)
                if not isinstance(value, str):
                    continue
                text = value.strip().lower()
                if text:
                    results[algorithm] = text
            return results

    def download_stream(
        self,
        remote_path,
        writable,
        progress=None,
        checkpoint=None,
        offset=0,
    ):
        offset = max(0, int(offset or 0))
        with self._lock:
            normalized, file_id, mime_type = self._resolve_download_target(
                remote_path
            )
            response = self._open_media_response(
                normalized, file_id, mime_type, offset
            )
            written = 0
            skip = offset
            try:
                with response:
                    status = _response_status(response)
                    while True:
                        try:
                            chunk = response.read(CHUNK_SIZE)
                        except OSError as error:
                            raise RemoteFileSystemError(
                                f"Could not download '{remote_path}': {error}"
                            ) from error
                        if not chunk:
                            break
                        if checkpoint is not None:
                            checkpoint()
                        if skip and status != 206:
                            if len(chunk) <= skip:
                                skip -= len(chunk)
                                continue
                            chunk = chunk[skip:]
                            skip = 0
                        writable.write(chunk)
                        written += len(chunk)
                        if progress is not None:
                            progress(len(chunk))
            except RemoteTransferCancelled:
                raise
            except RemoteFileSystemError:
                raise
            except Exception as error:
                raise RemoteFileSystemError(
                    f"Could not download '{remote_path}': {error}"
                ) from error
            return written

    def download_file(
        self,
        remote_path,
        local_path,
        progress=None,
        checkpoint=None,
        offset=0,
    ):
        offset = max(0, int(offset or 0))
        try:
            with open(local_path, "ab" if offset else "wb") as handle:
                return self.download_stream(
                    remote_path,
                    handle,
                    progress=progress,
                    checkpoint=checkpoint,
                    offset=offset,
                )
        except OSError as error:
            raise RemoteFileSystemError(
                f"Could not write '{local_path}': {error}"
            ) from error

    def _upload_read(self, source, remote_path):
        try:
            return _read_chunk(source, UPLOAD_CHUNK_SIZE)
        except (
            RemoteTransferCancelled,
            RemoteAuthenticationError,
            RemoteFileSystemError,
        ):
            raise
        except Exception as error:
            raise RemoteFileSystemError(
                f"Could not upload '{remote_path}': {error}"
            ) from error

    def _send_upload_chunk(
        self, session_url, position, chunk, total=None, session=None
    ):
        headers = {"Content-Length": str(len(chunk))}
        if total is None:
            last = position + len(chunk) - 1
            headers["Content-Range"] = f"bytes {position}-{last}/*"
        elif not chunk:
            headers["Content-Range"] = f"bytes */{total}"
        else:
            last = position + len(chunk) - 1
            headers["Content-Range"] = (
                f"bytes {position}-{last}/{total}"
            )
        response = self._open_api(
            session_url,
            method="PUT",
            headers=headers,
            data=bytes(chunk),
            json_response=False,
            accept_statuses=(308,),
            authorized=False,
        )
        status = _response_status(response)
        if status == 308:
            range_header = _response_header(response, "Range")
            _response_close(response)
            if session is not None:
                session.uri = session_url
                session.offset = _parse_range_offset(
                    range_header, position + len(chunk)
                )
            if total is not None:
                raise RemoteFileSystemError(
                    "Google Drive did not finish the upload."
                )
            return
        if total is None:
            _response_close(response)
            raise RemoteFileSystemError(
                "Google Drive finished the upload unexpectedly."
            )
        if not (200 <= status < 300):
            _response_close(response)
            raise RemoteFileSystemError(
                f"Google Drive upload failed (HTTP {status})."
            )
        self._consume_response(response)
        if session is not None:
            session.uri = session_url
            session.offset = max(0, int(total))

    @staticmethod
    def _session_total(session):
        if session is None:
            return None
        metadata = getattr(session, "metadata", None)
        if not isinstance(metadata, dict):
            return None
        value = metadata.get("total")
        if value is None or isinstance(value, bool):
            return None
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return None

    def _probe_upload_session(self, session_url, total):
        """Returns ``(outcome, offset)`` for an existing Drive session."""
        headers = {"Content-Length": "0"}
        if total is None:
            headers["Content-Range"] = "bytes */*"
        else:
            headers["Content-Range"] = f"bytes */{int(total)}"
        response = self._open_api(
            session_url,
            method="PUT",
            headers=headers,
            data=b"",
            json_response=False,
            accept_statuses=(308, 404, 410),
            authorized=False,
        )
        status = _response_status(response)
        if status == 308:
            range_header = _response_header(response, "Range")
            _response_close(response)
            return "resume", _parse_range_offset(range_header, 0)
        if 200 <= status < 300:
            self._consume_response(response)
            return "complete", total or 0
        _response_close(response)
        if status in (404, 410):
            return "expired", 0
        raise RemoteFileSystemError(
            f"Google Drive upload session failed (HTTP {status})."
        )

    def _position_reader(self, source, offset, remote_path):
        """Skips ``offset`` bytes already stored in a resumable session."""
        offset = max(0, int(offset or 0))
        if offset <= 0:
            return
        seek = getattr(source, "seek", None)
        seekable = getattr(source, "seekable", None)
        try:
            can_seek = callable(seek) and (
                not callable(seekable) or bool(seekable())
            )
        except Exception:  # noqa: BLE001 - fall back to skipping bytes
            can_seek = False
        if can_seek:
            try:
                seek(offset)
                tell = getattr(source, "tell", None)
                if not callable(tell) or int(tell()) == offset:
                    return
            except Exception:  # noqa: BLE001 - fall back to skipping bytes
                pass
        skipped = 0
        while skipped < offset:
            wanted = min(UPLOAD_CHUNK_SIZE, offset - skipped)
            try:
                chunk = _read_chunk(source, wanted)
            except (
                RemoteTransferCancelled,
                RemoteAuthenticationError,
                RemoteFileSystemError,
            ):
                raise
            except Exception as error:
                raise RemoteFileSystemError(
                    f"Could not upload '{remote_path}': {error}"
                ) from error
            if not chunk:
                raise RemoteFileSystemError(
                    f"Could not resume the Google Drive upload of "
                    f"'{remote_path}': the source is shorter than the "
                    f"upload session offset."
                )
            skipped += len(chunk)

    def _send_upload_chunks(
        self,
        session_url,
        source,
        *,
        start_position,
        offset,
        remote_path,
        progress,
        checkpoint,
        session,
    ):
        """Reads source chunks and sends them as one resumable upload."""
        current = self._upload_read(source, remote_path)
        if not current:
            if checkpoint is not None:
                checkpoint()
            final_total = start_position if start_position else 0
            if session is not None and isinstance(session.metadata, dict):
                session.metadata["total"] = final_total
            self._send_upload_chunk(
                session_url,
                start_position,
                b"",
                total=final_total,
                session=session,
            )
            return 0
        position = start_position
        written = 0
        while current:
            following = self._upload_read(source, remote_path)
            final = not following
            if checkpoint is not None:
                checkpoint()
            total = position + len(current) if final else None
            if (
                final
                and session is not None
                and isinstance(session.metadata, dict)
            ):
                session.metadata["total"] = total
            self._send_upload_chunk(
                session_url,
                position,
                current,
                total=total,
                session=session,
            )
            end = position + len(current)
            new_bytes = max(0, end - max(position, offset))
            if new_bytes:
                written += new_bytes
                if progress is not None:
                    progress(new_bytes)
            position = end
            current = following
        return written

    def _upload_from_reader(
        self,
        remote_path,
        readable,
        progress=None,
        checkpoint=None,
        offset=0,
        session=None,
    ):
        normalized, parent, name = self._write_target(remote_path)
        offset = max(0, int(offset or 0))
        session_total = self._session_total(session)
        if session is not None and str(getattr(session, "uri", "") or "").strip():
            session_url = str(session.uri).strip()
            outcome, server_offset = self._probe_upload_session(
                session_url, session_total
            )
            if outcome == "complete":
                session.uri = session_url
                session.offset = (
                    session_total if session_total is not None else server_offset
                )
                return 0
            if outcome == "resume":
                if session_total is not None and server_offset > session_total:
                    raise RemoteFileSystemError(
                        "Google Drive reported an invalid upload offset."
                    )
                session.uri = session_url
                session.offset = server_offset
                self._position_reader(readable, server_offset, normalized)
                return self._send_upload_chunks(
                    session_url,
                    readable,
                    start_position=server_offset,
                    offset=server_offset,
                    remote_path=normalized,
                    progress=progress,
                    checkpoint=checkpoint,
                    session=session,
                )
            # The server no longer knows this session; start a fresh one.
            session.uri = ""
            session.offset = 0
            offset = 0

        parent_id = self._resolve_folder_id(parent)
        existing = self._lookup_entry(normalized)
        existing_id = ""
        target_name = name
        upload_content_type = "application/octet-stream"
        native_mime = ""
        if existing is not None:
            existing_mime = str(existing.get("mimeType") or "")
            if existing_mime == FOLDER_MIME:
                raise RemoteFileSystemError(
                    f"Google Drive item is a folder: '{normalized}'"
                )
            if existing_mime == SHORTCUT_MIME:
                raise RemoteFileSystemError(
                    "Google Drive cannot overwrite the shortcut "
                    f"'{normalized}'."
                )
            if self._is_native_document(existing):
                if offset > 0:
                    raise RemoteFileSystemError(
                        "Google Drive cannot resume an upload into the "
                        f"native Google document '{normalized}'."
                    )
                export = self._export_formats.get(existing_mime)
                if export is None:
                    raise RemoteFileSystemError(
                        "Google Drive cannot overwrite the native Google "
                        f"document '{normalized}'."
                    )
                extension = export[0].casefold()
                if (
                    not name.casefold().endswith(extension)
                    or len(name) <= len(extension)
                ):
                    raise RemoteFileSystemError(
                        "Google Drive cannot overwrite the native Google "
                        f"document '{normalized}'."
                    )
                import_format = NATIVE_IMPORT_FORMATS.get(extension)
                if import_format is None or import_format[0] != existing_mime:
                    raise RemoteFileSystemError(
                        "Google Drive cannot overwrite the native Google "
                        f"document '{normalized}'."
                    )
                native_mime = existing_mime
                upload_content_type = import_format[1]
                target_name = name[: -len(extension)]
            existing_id = str(existing.get("id") or "")
            if not existing_id:
                raise RemoteFileSystemError(
                    f"Google Drive returned an invalid file entry for "
                    f"'{normalized}'."
                )
            if offset > 0 and not native_mime:
                size = _safe_size(existing.get("size"))
                if size < offset:
                    raise RemoteFileSystemError(
                        f"Google Drive cannot resume '{normalized}' from "
                        f"byte {offset}: the file is shorter than the offset."
                    )
        elif offset > 0:
            raise RemoteFileSystemError(
                f"Google Drive cannot resume '{normalized}' from byte "
                f"{offset}: the file does not exist."
            )

        if existing is None and self._convert_uploads:
            extension = posixpath.splitext(name)[1].casefold()
            import_format = NATIVE_IMPORT_FORMATS.get(extension)
            if import_format is not None:
                base_name = name[: -len(extension)]
                if base_name:
                    native_mime, upload_content_type = import_format
                    target_name = base_name

        prefix_reader = None
        source = readable
        if offset > 0:
            prefix_reader = _DriveDownloadReader(
                self,
                normalized,
                file_id=existing_id,
                mime_type=existing.get("mimeType"),
                limit=offset,
            )
            source = _PrefixReader(prefix_reader, offset, readable)

        try:
            params = {
                "uploadType": "resumable",
                "supportsAllDrives": "true",
            }
            if existing_id:
                upload_url = (
                    f"{UPLOAD_API_BASE}/files/"
                    f"{urllib.parse.quote(existing_id, safe='')}"
                )
                method = "PATCH"
                metadata = {"name": target_name}
                if native_mime:
                    metadata["mimeType"] = native_mime
            else:
                upload_url = f"{UPLOAD_API_BASE}/files"
                method = "POST"
                metadata = {
                    "name": target_name,
                    "parents": [parent_id],
                    "mimeType": native_mime or "application/octet-stream",
                }
            response = self._open_api(
                upload_url,
                method=method,
                params=params,
                headers={
                    "Content-Type": "application/json; charset=UTF-8",
                    "X-Upload-Content-Type": upload_content_type,
                },
                data=json.dumps(metadata).encode("utf-8"),
                json_response=True,
            )
            try:
                with response:
                    session_url = _response_header(response, "Location")
                    response.read()
            except OSError as error:
                raise RemoteFileSystemError(
                    f"Could not read the Google Drive response: {error}"
                ) from error
            if not session_url:
                raise RemoteFileSystemError(
                    "Google Drive did not return an upload session."
                )
            session_url = str(session_url)
            if session is not None:
                session.uri = session_url
                session.offset = 0
                if isinstance(session.metadata, dict):
                    session.metadata.setdefault("remote_path", normalized)
                    if session_total is not None:
                        session.metadata["total"] = session_total
                if checkpoint is not None:
                    checkpoint()
            return self._send_upload_chunks(
                session_url,
                source,
                start_position=0,
                offset=offset,
                remote_path=normalized,
                progress=progress,
                checkpoint=checkpoint,
                session=session,
            )
        finally:
            if prefix_reader is not None:
                prefix_reader.close()

    def upload_stream(
        self,
        readable,
        remote_path,
        progress=None,
        checkpoint=None,
        offset=0,
        session=None,
    ):
        offset = max(0, int(offset or 0))
        with self._lock:
            result = self._upload_from_reader(
                remote_path,
                readable,
                progress=progress,
                checkpoint=checkpoint,
                offset=offset,
                session=session,
            )
            self._file_cache.clear()
            return result

    def upload_file(
        self,
        local_path,
        remote_path,
        progress=None,
        checkpoint=None,
        offset=0,
        session=None,
    ):
        offset = max(0, int(offset or 0))
        try:
            handle = open(local_path, "rb")
        except OSError as error:
            raise RemoteFileSystemError(
                f"Could not read '{local_path}': {error}"
            ) from error
        with handle:
            if offset and session is None:
                try:
                    handle.seek(offset)
                except OSError as error:
                    raise RemoteFileSystemError(
                        f"Could not read '{local_path}': {error}"
                    ) from error
            return self.upload_stream(
                handle,
                remote_path,
                progress=progress,
                checkpoint=checkpoint,
                offset=offset,
                session=session,
            )

    def copy_file(
        self,
        source_path,
        destination_path,
        progress=None,
        checkpoint=None,
        offset=0,
    ):
        offset = max(0, int(offset or 0))
        with self._lock:
            source_normalized = self._normalize_path(source_path)
            if source_normalized == "/":
                raise RemoteFileSystemError(
                    "Google Drive cannot copy the root folder as a file."
                )
            _, file_id, mime_type = self._resolve_download_target(
                source_normalized
            )
            reader = _DriveDownloadReader(
                self,
                source_normalized,
                file_id=file_id,
                mime_type=mime_type,
                offset=offset,
            )
            try:
                return self._upload_from_reader(
                    destination_path,
                    reader,
                    progress=progress,
                    checkpoint=checkpoint,
                    offset=offset,
                )
            except (
                RemoteAuthenticationError,
                RemoteFileSystemError,
                RemoteTransferCancelled,
            ):
                raise
            except Exception as error:
                raise RemoteFileSystemError(
                    f"Could not copy '{source_normalized}' to "
                    f"'{self._normalize_path(destination_path)}': {error}"
                ) from error
            finally:
                reader.close()
                self._file_cache.clear()

    def mkdir(self, path):
        normalized, parent, name = self._write_target(path)
        with self._lock:
            parent_id = self._resolve_folder_id(parent)
            payload = {
                "name": name,
                "mimeType": FOLDER_MIME,
                "parents": [parent_id],
            }
            response = self._open_api(
                f"{API_BASE}/files",
                method="POST",
                params={"supportsAllDrives": "true"},
                headers={"Content-Type": "application/json; charset=UTF-8"},
                data=json.dumps(payload).encode("utf-8"),
                json_response=True,
                retry=False,
            )
            data = self._read_json_response(response)
            folder_id = str(data.get("id") or "")
            if not folder_id:
                raise RemoteFileSystemError(
                    f"Google Drive returned an invalid folder entry for "
                    f"'{normalized}'."
                )
            self._folder_cache[normalized] = folder_id
            self._file_cache.clear()

    def create_file(self, path):
        _normalized, parent, name = self._write_target(path)
        with self._lock:
            parent_id = self._resolve_folder_id(parent)
            payload = {
                "name": name,
                "parents": [parent_id],
                "mimeType": "application/octet-stream",
            }
            response = self._open_api(
                f"{API_BASE}/files",
                method="POST",
                params={"supportsAllDrives": "true"},
                headers={"Content-Type": "application/json; charset=UTF-8"},
                data=json.dumps(payload).encode("utf-8"),
                json_response=True,
                retry=False,
            )
            self._consume_response(response)
            self._file_cache.clear()

    def create_symlink(self, link_path, target_path):
        link_normalized, parent, name = self._write_target(link_path)
        raw_target = str(target_path or "").strip()
        if not raw_target:
            raise RemoteFileSystemError(
                "Google Drive cannot create a symbolic link without a target."
            )
        if raw_target.startswith("/"):
            target_normalized = self._normalize_path(raw_target)
        else:
            target_normalized = self._normalize_path(
                posixpath.join(parent, raw_target)
            )
        with self._lock:
            parent_id = self._resolve_folder_id(parent)
            if target_normalized == "/":
                target_id = self._root_folder_id()
            else:
                target_entry = self._lookup_entry(target_normalized)
                if target_entry is None:
                    raise RemoteFileSystemError(
                        "Google Drive link target not found: "
                        f"'{target_normalized}'"
                    )
                target_id = str(target_entry.get("id") or "")
                if target_entry.get("mimeType") == SHORTCUT_MIME:
                    shortcut_target_id, _hint = self._shortcut_target(
                        target_entry
                    )
                    if shortcut_target_id:
                        target_id = shortcut_target_id
                    else:
                        target_id = ""
                if not target_id:
                    raise RemoteFileSystemError(
                        "Google Drive link target not found: "
                        f"'{target_normalized}'"
                    )
            payload = {
                "name": name,
                "mimeType": SHORTCUT_MIME,
                "parents": [parent_id],
                "shortcutDetails": {"targetId": target_id},
            }
            response = self._open_api(
                f"{API_BASE}/files",
                method="POST",
                params={"supportsAllDrives": "true"},
                headers={"Content-Type": "application/json; charset=UTF-8"},
                data=json.dumps(payload).encode("utf-8"),
                json_response=True,
                retry=False,
            )
            self._consume_response(response)
            self._file_cache.clear()

    def rename(self, old_path, new_path):
        old_normalized = self._normalize_path(old_path)
        new_normalized = self._normalize_path(new_path)
        if old_normalized == "/" or new_normalized == "/":
            raise RemoteFileSystemError(
                "Google Drive cannot rename the root folder."
            )
        if old_normalized == new_normalized:
            return
        old_normalized, old_parent, _old_name = self._write_target(
            old_normalized
        )
        new_normalized, new_parent, new_name = self._write_target(
            new_normalized
        )
        with self._lock:
            entry = self._lookup_entry(old_normalized)
            if entry is None:
                raise RemoteFileSystemError(
                    f"Google Drive file not found: '{old_normalized}'"
                )
            file_id = str(entry.get("id") or "")
            if not file_id:
                raise RemoteFileSystemError(
                    f"Google Drive returned an invalid file entry for "
                    f"'{old_normalized}'."
                )
            mime_type = str(entry.get("mimeType") or "")
            exported = self._export_formats.get(mime_type)
            if exported is not None:
                extension = exported[0]
                if (
                    not new_name.casefold().endswith(extension.casefold())
                    or len(new_name) <= len(extension)
                ):
                    raise RemoteFileSystemError(
                        "Google Drive document names must end with "
                        f"'{extension}'."
                    )
                new_name = new_name[: -len(extension)]
            params = {"supportsAllDrives": "true"}
            if old_parent != new_parent:
                old_parent_id = self._resolve_folder_id(old_parent)
                new_parent_id = self._resolve_folder_id(new_parent)
                params["addParents"] = new_parent_id
                params["removeParents"] = old_parent_id
            response = self._open_api(
                f"{API_BASE}/files/{urllib.parse.quote(file_id, safe='')}",
                method="PATCH",
                params=params,
                headers={"Content-Type": "application/json; charset=UTF-8"},
                data=json.dumps({"name": new_name}).encode("utf-8"),
                json_response=True,
            )
            self._consume_response(response)
            self._file_cache.clear()
            if (
                old_parent != new_parent
                or entry.get("mimeType")
                in (FOLDER_MIME, SHORTCUT_MIME)
            ):
                self._folder_cache = {
                    "/": self._shared_drive_id or "root"
                }

    @staticmethod
    def _valid_trash_name(item):
        raw_name = str(item.get("name") or "")
        if (
            not raw_name
            or raw_name in (".", "..")
            or "/" in raw_name
            or "\\" in raw_name
        ):
            return ""
        return raw_name

    @staticmethod
    def _trash_parent_ids(item):
        parents = item.get("parents")
        if not isinstance(parents, list):
            return set()
        return {str(parent or "") for parent in parents if parent}

    @staticmethod
    def _trash_entry_id(entry_id):
        value = str(entry_id or "").strip()
        if not value:
            raise RemoteFileSystemError(
                "A Google Drive trash entry ID is required."
            )
        return value

    @staticmethod
    def _trash_shortcut_is_dir(item):
        details = item.get("shortcutDetails")
        if not isinstance(details, dict):
            return False
        return str(details.get("targetMimeType") or "") == FOLDER_MIME

    def capabilities(self):
        return frozenset(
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

    def _revision_target(self, path, *, restore=False):
        """Resolves a revision path to ``(normalized, file_id, mime_type)``."""
        if restore:
            self._reject_virtual_path(path, "restore revisions of")
        normalized, file_id, mime_type = self._resolve_download_target(path)
        entry = self._lookup_entry(normalized)
        if self._is_native_document({"mimeType": mime_type}):
            action = "restore" if restore else "read"
            raise RemoteFileSystemError(
                f"Google Drive cannot {action} revisions of the native "
                f"Google document '{normalized}'."
            )
        if restore and entry is not None and (
            str(entry.get("mimeType") or "") == SHORTCUT_MIME
        ):
            raise RemoteFileSystemError(
                "Google Drive cannot restore a revision through the "
                f"shortcut '{normalized}'."
            )
        return normalized, file_id, mime_type

    @staticmethod
    def _revision_id(value):
        revision_id = str(value or "").strip()
        if not revision_id:
            raise RemoteFileSystemError(
                "A Google Drive revision ID is required."
            )
        return revision_id

    def _query_all_revisions(self, file_id):
        revisions = []
        page_token = None
        seen_tokens = set()
        quoted = urllib.parse.quote(file_id, safe="")
        while True:
            params = {
                "fields": (
                    "nextPageToken, revisions(id, modifiedTime, size, "
                    "mimeType, keepForever, "
                    "lastModifyingUser(displayName, emailAddress))"
                ),
                "pageSize": 1000,
                "supportsAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            data = self._get_json(
                f"{API_BASE}/files/{quoted}/revisions", params
            )
            page_revisions = data.get("revisions", [])
            if not isinstance(page_revisions, list):
                raise RemoteFileSystemError(
                    "Google Drive returned an invalid revision list."
                )
            revisions.extend(page_revisions)
            next_token = data.get("nextPageToken")
            if not next_token:
                break
            next_token = str(next_token)
            if next_token in seen_tokens:
                raise RemoteFileSystemError(
                    "Google Drive returned a repeated page token."
                )
            seen_tokens.add(next_token)
            page_token = next_token
        return revisions

    def list_revisions(self, path):
        with self._lock:
            normalized, file_id, _mime_type = self._resolve_download_target(
                path
            )
            items = []
            for item in self._query_all_revisions(file_id):
                if not isinstance(item, dict):
                    continue
                revision_id = str(item.get("id") or "").strip()
                if not revision_id:
                    continue
                modified, epoch = _parse_time(item.get("modifiedTime"))
                user = item.get("lastModifyingUser")
                author = ""
                if isinstance(user, dict):
                    author = str(
                        user.get("displayName")
                        or user.get("emailAddress")
                        or ""
                    )
                items.append(
                    RemoteRevision(
                        id=revision_id,
                        modified=modified,
                        modified_epoch=epoch,
                        size=_safe_size(item.get("size")),
                        author=author,
                        mime_type=str(item.get("mimeType") or ""),
                        keep_forever=bool(item.get("keepForever", False)),
                    )
                )
            items.sort(
                key=lambda revision: (
                    -revision.modified_epoch,
                    revision.id,
                )
            )
            return items

    def _open_revision_media(self, normalized, file_id, revision_id):
        quoted_file = urllib.parse.quote(file_id, safe="")
        quoted_revision = urllib.parse.quote(revision_id, safe="")
        return self._open_api(
            f"{API_BASE}/files/{quoted_file}/revisions/{quoted_revision}",
            params={"alt": "media", "supportsAllDrives": "true"},
            json_response=False,
        )

    def download_revision(
        self,
        path,
        revision_id,
        writable,
        progress=None,
        checkpoint=None,
    ):
        revision_id = self._revision_id(revision_id)
        with self._lock:
            normalized, file_id, _mime_type = self._revision_target(path)
            response = self._open_revision_media(
                normalized, file_id, revision_id
            )
            written = 0
            try:
                with response:
                    while True:
                        try:
                            chunk = response.read(CHUNK_SIZE)
                        except OSError as error:
                            raise RemoteFileSystemError(
                                f"Could not download revision "
                                f"'{revision_id}' of '{normalized}': {error}"
                            ) from error
                        if not chunk:
                            break
                        if checkpoint is not None:
                            checkpoint()
                        writable.write(chunk)
                        written += len(chunk)
                        if progress is not None:
                            progress(len(chunk))
            except RemoteTransferCancelled:
                raise
            except RemoteFileSystemError:
                raise
            except Exception as error:
                raise RemoteFileSystemError(
                    f"Could not download revision '{revision_id}' of "
                    f"'{normalized}': {error}"
                ) from error
            return written

    def restore_revision(
        self,
        path,
        revision_id,
        progress=None,
        checkpoint=None,
    ):
        revision_id = self._revision_id(revision_id)
        with self._lock:
            normalized, file_id, _mime_type = self._revision_target(
                path, restore=True
            )
            response = self._open_revision_media(
                normalized, file_id, revision_id
            )
            try:
                with response:
                    self._upload_from_reader(
                        normalized,
                        response,
                        progress=progress,
                        checkpoint=checkpoint,
                        offset=0,
                    )
            except RemoteTransferCancelled:
                raise
            except RemoteFileSystemError:
                raise
            except Exception as error:
                raise RemoteFileSystemError(
                    f"Could not restore revision '{revision_id}' of "
                    f"'{normalized}': {error}"
                ) from error
            finally:
                self._file_cache.clear()

    def account_info(self):
        """Returns the signed-in account and storage quota from ``about.get``."""
        with self._lock:
            data = self._get_json(
                f"{API_BASE}/about", {"fields": ABOUT_FIELDS}
            )
            user = data.get("user")
            quota = data.get("storageQuota")
            if not isinstance(user, dict) and not isinstance(quota, dict):
                raise RemoteFileSystemError(
                    "Google Drive returned invalid account information."
                )
            user = user if isinstance(user, dict) else {}
            quota = quota if isinstance(quota, dict) else {}
            return RemoteAccountInfo(
                display_name=str(user.get("displayName") or ""),
                email=str(user.get("emailAddress") or ""),
                permission_id=str(user.get("permissionId") or ""),
                storage_limit=_safe_limit(quota.get("limit")),
                storage_usage=_safe_size(quota.get("usage")),
                storage_usage_in_drive=_safe_size(
                    quota.get("usageInDrive")
                ),
                storage_usage_in_drive_trash=_safe_size(
                    quota.get("usageInDriveTrash")
                ),
            )

    def revoke_authorization(self):
        """Revokes the stored refresh (or access) token at Google."""
        with self._lock:
            token = str(
                self._credential.get("refresh_token")
                or self._credential.get("access_token")
                or ""
            )
            if not token:
                raise RemoteFileSystemError(
                    "Google Drive has no authorization to revoke."
                )
            try:
                revoke_token(
                    REVOKE_URL, token, urlopen=self._urlopen
                )
            except OAuthError as error:
                raise RemoteFileSystemError(
                    "Could not revoke Google Drive authorization: "
                    f"{error}"
                ) from error
            self._credential["access_token"] = ""
            self._credential["refresh_token"] = ""
            self._credential["expires_at"] = 0.0

    def changes_token(self):
        """Returns the Drive start page token for the current change state."""
        params = {"supportsAllDrives": "true"}
        if self._shared_drive_id:
            params["driveId"] = self._shared_drive_id
        with self._lock:
            data = self._get_json(
                f"{API_BASE}/changes/startPageToken", params
            )
            token = data.get("startPageToken")
            if not isinstance(token, str) or not token:
                raise RemoteFileSystemError(
                    "Google Drive returned an invalid changes token."
                )
            return token

    def _change_paths(self, change):
        """Returns affected QuickFile paths for one Drive change item."""
        file = change.get("file")
        removed = bool(change.get("removed", False))
        if not isinstance(file, dict) or not file or removed:
            return ["/"]
        if file.get("trashed"):
            return ["/"]
        raw_name = str(file.get("name") or "")
        mime_type = str(file.get("mimeType") or "")
        if (
            not raw_name
            or raw_name in (".", "..")
            or "/" in raw_name
            or "\\" in raw_name
        ):
            return ["/"]
        display_name = self._display_name(raw_name, mime_type)
        parents = file.get("parents")
        parent_id = ""
        if isinstance(parents, list) and parents:
            parent_id = str(parents[0] or "")
        if not parent_id:
            return ["/"]
        if not self._shared_drive_id and parent_id == "root":
            parent_path = "/"
        else:
            parent_path = self._path_from_folder_id(
                parent_id, self._root_folder_id()
            )
        if parent_path is None:
            return ["/"]
        entry_path = posixpath.join(parent_path, display_name)
        paths = [parent_path]
        if entry_path not in paths:
            paths.append(entry_path)
        return paths

    def list_changes(self, token, checkpoint=None):
        """Polls Drive changes after ``token`` and returns next token/paths."""
        token = str(token or "").strip()
        if not token:
            raise RemoteFileSystemError(
                "A Google Drive changes token is required."
            )
        with self._lock:
            paths = []
            seen_paths = set()
            page_token = token
            seen_tokens = set()
            next_token = ""
            while True:
                if checkpoint is not None:
                    checkpoint()
                params = {
                    "pageToken": page_token,
                    "pageSize": 1000,
                    "fields": CHANGES_FIELDS,
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                }
                if self._shared_drive_id:
                    params["driveId"] = self._shared_drive_id
                data = self._get_json(f"{API_BASE}/changes", params)
                changes = data.get("changes", [])
                if not isinstance(changes, list):
                    raise RemoteFileSystemError(
                        "Google Drive returned an invalid change list."
                    )
                for change in changes:
                    if checkpoint is not None:
                        checkpoint()
                    if not isinstance(change, dict):
                        continue
                    if change.get("changeType") == "drive":
                        affected = ["/"]
                    else:
                        affected = self._change_paths(change)
                        if affected != ["/"]:
                            affected = affected + [
                                "/" + view for view in VIRTUAL_VIEWS
                            ]
                    for path in affected:
                        normalized = self._normalize_path(path)
                        if normalized not in seen_paths:
                            seen_paths.add(normalized)
                            paths.append(normalized)
                new_start = data.get("newStartPageToken")
                next_page = data.get("nextPageToken")
                if new_start:
                    next_token = str(new_start)
                    break
                if next_page:
                    next_page = str(next_page)
                    if next_page in seen_tokens:
                        raise RemoteFileSystemError(
                            "Google Drive returned a repeated page token."
                        )
                    seen_tokens.add(next_page)
                    page_token = next_page
                    continue
                break
            if not next_token:
                raise RemoteFileSystemError(
                    "Google Drive returned an invalid changes response."
                )
            return next_token, paths

    def supports_trash(self):
        return True

    def list_trash(self):
        """Lists top-level trashed Drive entries with stable display order.

        Drive reports descendants of a trashed folder as trashed too, and
        returns them with the parent IDs in ``parents``. Those implicit entries
        are hidden here so the trash lists only entries the user explicitly
        moved there; restoring or deleting the folder applies to the whole
        tree.
        """
        with self._lock:
            files = self._query_all_files(
                "trashed = true", TRASH_FIELDS, page_size=100
            )
            items = []
            trashed_ids = set()
            for item in files:
                if not isinstance(item, dict):
                    continue
                file_id = str(item.get("id") or "")
                if not file_id:
                    continue
                items.append(item)
                trashed_ids.add(file_id)

            entries = []
            for item in items:
                if self._trash_parent_ids(item) & trashed_ids:
                    continue
                raw_name = self._valid_trash_name(item)
                if not raw_name:
                    continue
                mime_type = str(item.get("mimeType") or "")
                name = self._display_name(raw_name, mime_type)
                if mime_type == SHORTCUT_MIME:
                    is_dir = self._trash_shortcut_is_dir(item)
                    size = 0
                else:
                    is_dir = mime_type == FOLDER_MIME
                    size = (
                        0
                        if is_dir
                        else _safe_size(item.get("size"))
                    )
                modified, epoch = _parse_time(item.get("modifiedTime"))
                entries.append(
                    RemoteTrashEntry(
                        id=str(item.get("id") or ""),
                        name=name,
                        is_dir=is_dir,
                        size=size,
                        modified=modified,
                        modified_epoch=epoch,
                    )
                )
            entries.sort(
                key=lambda entry: (
                    not entry.is_dir,
                    entry.name.casefold(),
                    entry.id,
                )
            )
            return entries

    def trash(self, path, is_dir=False):
        normalized = self._normalize_path(path)
        if normalized == "/":
            raise RemoteFileSystemError(
                "Google Drive cannot trash the root folder."
            )
        with self._lock:
            normalized, entry = self._require_entry(normalized)
            file_id = str(entry.get("id") or "")
            if not file_id:
                raise RemoteFileSystemError(
                    f"Google Drive returned an invalid file entry for "
                    f"'{normalized}'."
                )
            response = self._open_api(
                f"{API_BASE}/files/{urllib.parse.quote(file_id, safe='')}",
                method="PATCH",
                params={"supportsAllDrives": "true"},
                headers={"Content-Type": "application/json; charset=UTF-8"},
                data=json.dumps({"trashed": True}).encode("utf-8"),
                json_response=True,
            )
            self._consume_response(response)
            self._file_cache.clear()
            if is_dir or entry.get("mimeType") in (
                FOLDER_MIME,
                SHORTCUT_MIME,
            ):
                self._folder_cache = {
                    "/": self._shared_drive_id or "root"
                }

    def restore_from_trash(self, entry_id):
        file_id = self._trash_entry_id(entry_id)
        with self._lock:
            response = self._open_api(
                f"{API_BASE}/files/{urllib.parse.quote(file_id, safe='')}",
                method="PATCH",
                params={"supportsAllDrives": "true"},
                headers={"Content-Type": "application/json; charset=UTF-8"},
                data=json.dumps({"trashed": False}).encode("utf-8"),
                json_response=True,
            )
            self._consume_response(response)
            self._file_cache.clear()
            self._folder_cache = {"/": self._shared_drive_id or "root"}

    def delete_from_trash(self, entry_id):
        file_id = self._trash_entry_id(entry_id)
        with self._lock:
            response = self._open_api(
                f"{API_BASE}/files/{urllib.parse.quote(file_id, safe='')}",
                method="DELETE",
                params={"supportsAllDrives": "true"},
                json_response=True,
            )
            self._consume_response(response)
            self._file_cache.clear()
            self._folder_cache = {"/": self._shared_drive_id or "root"}

    def empty_trash(self):
        params = {}
        if self._shared_drive_id:
            params["driveId"] = self._shared_drive_id
        with self._lock:
            response = self._open_api(
                f"{API_BASE}/files/trash",
                method="DELETE",
                params=params or None,
                json_response=True,
            )
            self._consume_response(response)
            self._file_cache.clear()
            self._folder_cache = {"/": self._shared_drive_id or "root"}

    def remove(self, path, is_dir=False):
        normalized = self._normalize_path(path)
        if normalized == "/":
            raise RemoteFileSystemError(
                "Google Drive cannot remove the root folder."
            )
        with self._lock:
            normalized, entry = self._require_entry(normalized)
            file_id = str(entry.get("id") or "")
            if not file_id:
                raise RemoteFileSystemError(
                    f"Google Drive returned an invalid file entry for "
                    f"'{normalized}'."
                )
            response = self._open_api(
                f"{API_BASE}/files/{urllib.parse.quote(file_id, safe='')}",
                method="DELETE",
                params={"supportsAllDrives": "true"},
                json_response=True,
            )
            self._consume_response(response)
            self._file_cache.clear()
            if is_dir or entry.get("mimeType") == FOLDER_MIME:
                self._folder_cache = {
                    "/": self._shared_drive_id or "root"
                }

    def set_modified_time(self, path, timestamp):
        try:
            epoch = float(timestamp)
        except (TypeError, ValueError):
            return
        if epoch <= 0:
            return
        normalized = self._normalize_path(path)
        if normalized == "/":
            raise RemoteFileSystemError(
                "Google Drive cannot modify the root folder."
            )
        try:
            moment = datetime.datetime.fromtimestamp(
                epoch, datetime.timezone.utc
            )
        except (OverflowError, OSError, ValueError):
            return
        modified = (
            moment.strftime("%Y-%m-%dT%H:%M:%S")
            + f".{moment.microsecond // 1000:03d}Z"
        )
        with self._lock:
            normalized, entry = self._require_entry(normalized)
            file_id = str(entry.get("id") or "")
            if not file_id:
                raise RemoteFileSystemError(
                    f"Google Drive returned an invalid file entry for "
                    f"'{normalized}'."
                )
            response = self._open_api(
                f"{API_BASE}/files/{urllib.parse.quote(file_id, safe='')}",
                method="PATCH",
                params={"supportsAllDrives": "true"},
                headers={"Content-Type": "application/json; charset=UTF-8"},
                data=json.dumps({"modifiedTime": modified}).encode("utf-8"),
                json_response=True,
            )
            self._consume_response(response)
            self._file_cache.pop(file_id, None)

    @staticmethod
    def _permission_from_payload(payload, require_id=True):
        if not isinstance(payload, dict):
            raise RemoteFileSystemError(
                "Google Drive returned an invalid permission entry."
            )
        permission_id = str(payload.get("id") or "").strip()
        if require_id and not permission_id:
            raise RemoteFileSystemError(
                "Google Drive returned an invalid permission entry."
            )
        permission_type = str(payload.get("type") or "").strip().lower()
        role = str(payload.get("role") or "").strip().lower()
        if not permission_id and not permission_type:
            return None
        inherited = False
        inherited_from = ""
        details = payload.get("permissionDetails")
        if isinstance(details, list):
            for detail in details:
                if not isinstance(detail, dict):
                    continue
                if not role:
                    role = str(detail.get("role") or "").strip().lower()
                if detail.get("inherited"):
                    inherited = True
                    inherited_from = str(
                        detail.get("inheritedFrom")
                        or inherited_from
                        or ""
                    ).strip()
        return RemotePermission(
            id=permission_id,
            permission_type=permission_type,
            role=role,
            email_address=str(payload.get("emailAddress") or "").strip(),
            display_name=str(payload.get("displayName") or "").strip(),
            domain=str(payload.get("domain") or "").strip().lower(),
            deleted=bool(payload.get("deleted", False)),
            pending_owner=bool(payload.get("pendingOwner", False)),
            allow_file_discovery=bool(
                payload.get("allowFileDiscovery", False)
            ),
            expiration_time=str(payload.get("expirationTime") or "").strip(),
            inherited=inherited,
            inherited_from=inherited_from,
        )

    def _resolve_permission_target(self, remote_path):
        normalized = self._normalize_path(remote_path)
        if normalized == "/":
            raise RemoteFileSystemError(
                "Google Drive cannot share the root folder."
            )
        entry = self._lookup_entry(normalized)
        if entry is None:
            raise RemoteFileSystemError(
                f"Google Drive file not found: '{normalized}'"
            )
        file_id = str(entry.get("id") or "")
        if not file_id:
            raise RemoteFileSystemError(
                f"Google Drive returned an invalid file entry for "
                f"'{normalized}'."
            )
        seen = set()
        while str(entry.get("mimeType") or "") == SHORTCUT_MIME:
            if file_id in seen:
                raise RemoteFileSystemError(
                    f"Google Drive shortcut is broken: '{normalized}'."
                )
            seen.add(file_id)
            target_id, _hint = self._shortcut_target(entry)
            if not target_id:
                raise RemoteFileSystemError(
                    "Google Drive shortcut target not found: "
                    f"'{normalized}'"
                )
            target_meta = self._get_file_metadata(target_id)
            if target_meta is None or target_meta.get("trashed"):
                raise RemoteFileSystemError(
                    "Google Drive shortcut target not found: "
                    f"'{normalized}'"
                )
            entry = target_meta
            file_id = str(entry.get("id") or target_id)
            if not file_id:
                raise RemoteFileSystemError(
                    f"Google Drive returned an invalid file entry for "
                    f"'{normalized}'."
                )
        return normalized, file_id

    @staticmethod
    def _validate_permission_role(role, allowed_roles=PERMISSION_ROLES):
        normalized = str(role or "").strip().lower()
        if normalized not in allowed_roles:
            raise RemoteFileSystemError(
                f"Invalid Google Drive permission role: '{role}'."
            )
        return normalized

    @staticmethod
    def _api_permission_role(role):
        return "fileOrganizer" if role == "fileorganizer" else role

    @staticmethod
    def _validate_expiration_time(expiration_time):
        value = str(expiration_time or "").strip()
        candidate = (
            value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
        )
        try:
            parsed = datetime.datetime.fromisoformat(candidate)
        except ValueError as error:
            raise RemoteFileSystemError(
                f"Invalid Google Drive permission expiration: '{expiration_time}'."
            ) from error
        if parsed.tzinfo is None:
            raise RemoteFileSystemError(
                "Google Drive permission expiration requires a timezone."
            )
        current = datetime.datetime.now(datetime.timezone.utc)
        if parsed <= current:
            raise RemoteFileSystemError(
                "Google Drive permission expiration must be in the future."
            )
        if parsed > current + datetime.timedelta(days=365):
            raise RemoteFileSystemError(
                "Google Drive permission expiration cannot be more than one "
                "year in the future."
            )
        return value

    @staticmethod
    def _validate_permission_email(email):
        normalized = str(email or "").strip()
        if (
            not normalized
            or "@" not in normalized
            or any(character.isspace() for character in normalized)
        ):
            raise RemoteFileSystemError(
                "A Google Drive user or group permission requires an "
                "email address."
            )
        return normalized

    @staticmethod
    def _permission_file_url(file_id, suffix=""):
        quoted = urllib.parse.quote(str(file_id), safe="")
        return f"{API_BASE}/files/{quoted}/permissions{suffix}"

    def _list_permissions_for_id(self, file_id):
        permissions = []
        page_token = None
        seen_tokens = set()
        while True:
            params = {
                "supportsAllDrives": "true",
                "fields": LIST_PERMISSIONS_FIELDS,
                "pageSize": 100,
            }
            if page_token:
                params["pageToken"] = page_token
            data = self._get_json(
                self._permission_file_url(file_id), params
            )
            items = data.get("permissions", [])
            if not isinstance(items, list):
                raise RemoteFileSystemError(
                    "Google Drive returned an invalid permission list."
                )
            for item in items:
                if not isinstance(item, dict):
                    continue
                permission = self._permission_from_payload(
                    item, require_id=False
                )
                if permission is not None and permission.id:
                    permissions.append(permission)
            next_token = data.get("nextPageToken")
            if not next_token:
                break
            next_token = str(next_token)
            if next_token in seen_tokens:
                raise RemoteFileSystemError(
                    "Google Drive returned a repeated page token."
                )
            seen_tokens.add(next_token)
            page_token = next_token
        return permissions

    def list_permissions(self, path):
        with self._lock:
            _normalized, file_id = self._resolve_permission_target(path)
            return self._list_permissions_for_id(file_id)

    def _build_permission_payload(
        self,
        permission_type,
        role,
        email_address="",
        domain="",
        allow_file_discovery=False,
        expiration_time="",
        allowed_roles=PERMISSION_ROLES,
    ):
        normalized_type = str(permission_type or "").strip().lower()
        if normalized_type not in PERMISSION_TYPES:
            raise RemoteFileSystemError(
                "Invalid Google Drive permission type: "
                f"'{permission_type}'."
            )
        normalized_role = self._validate_permission_role(
            role, allowed_roles
        )
        payload = {
            "type": normalized_type,
            "role": self._api_permission_role(normalized_role),
        }
        if normalized_type in ("user", "group"):
            payload["emailAddress"] = self._validate_permission_email(
                email_address
            )
        elif normalized_type == "domain":
            normalized_domain = str(domain or "").strip().lower()
            if (
                not normalized_domain
                or any(
                    character.isspace() for character in normalized_domain
                )
                or "/" in normalized_domain
                or "@" in normalized_domain
            ):
                raise RemoteFileSystemError(
                    "A Google Drive domain permission requires a domain."
                )
            payload["domain"] = normalized_domain
            payload["allowFileDiscovery"] = bool(allow_file_discovery)
        else:
            payload["allowFileDiscovery"] = bool(allow_file_discovery)
        expiration = str(expiration_time or "").strip()
        if expiration:
            if normalized_type not in ("user", "group"):
                raise RemoteFileSystemError(
                    "Google Drive permission expiration can only be set on "
                    "user or group permissions."
                )
            payload["expirationTime"] = self._validate_expiration_time(
                expiration
            )
        return normalized_type, normalized_role, payload

    def _post_permission_for_id(
        self,
        file_id,
        normalized_type,
        normalized_role,
        payload,
        send_notification_email=True,
    ):
        params = {
            "supportsAllDrives": "true",
            "fields": PERMISSION_FIELDS,
        }
        if normalized_role == "owner":
            params["transferOwnership"] = "true"
        if normalized_type in ("user", "group"):
            params["sendNotificationEmail"] = (
                "true" if send_notification_email else "false"
            )
        response = self._open_api(
            self._permission_file_url(file_id),
            method="POST",
            params=params,
            headers={"Content-Type": "application/json; charset=UTF-8"},
            data=json.dumps(payload).encode("utf-8"),
            json_response=True,
            retry=False,
        )
        data = self._read_json_response(response)
        return self._permission_from_payload(data, require_id=True)

    def _create_permission_for_id(
        self,
        file_id,
        permission_type,
        role,
        email_address="",
        domain="",
        allow_file_discovery=False,
        send_notification_email=True,
        expiration_time="",
        allowed_roles=PERMISSION_ROLES,
    ):
        normalized_type, normalized_role, payload = (
            self._build_permission_payload(
                permission_type,
                role,
                email_address=email_address,
                domain=domain,
                allow_file_discovery=allow_file_discovery,
                expiration_time=expiration_time,
                allowed_roles=allowed_roles,
            )
        )
        return self._post_permission_for_id(
            file_id,
            normalized_type,
            normalized_role,
            payload,
            send_notification_email=send_notification_email,
        )

    def create_permission(
        self,
        path,
        permission_type,
        role,
        email_address="",
        domain="",
        allow_file_discovery=False,
        send_notification_email=True,
        expiration_time="",
    ):
        self._reject_virtual_path(path, "modify sharing for")
        normalized_type, normalized_role, payload = (
            self._build_permission_payload(
                permission_type,
                role,
                email_address=email_address,
                domain=domain,
                allow_file_discovery=allow_file_discovery,
                expiration_time=expiration_time,
            )
        )
        with self._lock:
            _normalized, file_id = self._resolve_permission_target(path)
            return self._post_permission_for_id(
                file_id,
                normalized_type,
                normalized_role,
                payload,
                send_notification_email=send_notification_email,
            )

    def _build_permission_update(
        self,
        permission_id,
        role,
        expiration_time=None,
        remove_expiration=False,
        allowed_roles=PERMISSION_ROLES,
    ):
        permission_id = str(permission_id or "").strip()
        if not permission_id:
            raise RemoteFileSystemError(
                "A Google Drive permission ID is required."
            )
        normalized_role = self._validate_permission_role(
            role, allowed_roles
        )
        if expiration_time is not None and remove_expiration:
            raise RemoteFileSystemError(
                "Google Drive permission expiration cannot be set and "
                "removed at the same time."
            )
        params = {
            "supportsAllDrives": "true",
            "fields": PERMISSION_FIELDS,
        }
        if normalized_role == "owner":
            params["transferOwnership"] = "true"
        payload = {"role": self._api_permission_role(normalized_role)}
        if remove_expiration:
            params["removeExpiration"] = "true"
        elif expiration_time is not None and str(expiration_time).strip():
            payload["expirationTime"] = self._validate_expiration_time(
                expiration_time
            )
        return permission_id, params, payload

    def _patch_permission_for_id(
        self, file_id, permission_id, params, payload
    ):
        suffix = "/" + urllib.parse.quote(permission_id, safe="")
        response = self._open_api(
            self._permission_file_url(file_id, suffix),
            method="PATCH",
            params=params,
            headers={"Content-Type": "application/json; charset=UTF-8"},
            data=json.dumps(payload).encode("utf-8"),
            json_response=True,
        )
        data = self._read_json_response(response)
        return self._permission_from_payload(data, require_id=True)

    def _update_permission_for_id(
        self,
        file_id,
        permission_id,
        role,
        expiration_time=None,
        remove_expiration=False,
        allowed_roles=PERMISSION_ROLES,
    ):
        permission_id, params, payload = self._build_permission_update(
            permission_id,
            role,
            expiration_time=expiration_time,
            remove_expiration=remove_expiration,
            allowed_roles=allowed_roles,
        )
        return self._patch_permission_for_id(
            file_id, permission_id, params, payload
        )

    def update_permission(
        self,
        path,
        permission_id,
        role,
        expiration_time=None,
        remove_expiration=False,
    ):
        self._reject_virtual_path(path, "modify sharing for")
        permission_id, params, payload = self._build_permission_update(
            permission_id,
            role,
            expiration_time=expiration_time,
            remove_expiration=remove_expiration,
        )
        with self._lock:
            _normalized, file_id = self._resolve_permission_target(path)
            return self._patch_permission_for_id(
                file_id, permission_id, params, payload
            )

    @staticmethod
    def _validate_permission_id(permission_id):
        value = str(permission_id or "").strip()
        if not value:
            raise RemoteFileSystemError(
                "A Google Drive permission ID is required."
            )
        return value

    def _delete_permission_for_id(self, file_id, permission_id):
        permission_id = self._validate_permission_id(permission_id)
        suffix = "/" + urllib.parse.quote(permission_id, safe="")
        response = self._open_api(
            self._permission_file_url(file_id, suffix),
            method="DELETE",
            params={"supportsAllDrives": "true"},
            json_response=True,
        )
        self._consume_response(response)

    def delete_permission(self, path, permission_id):
        self._reject_virtual_path(path, "modify sharing for")
        permission_id = self._validate_permission_id(permission_id)
        with self._lock:
            _normalized, file_id = self._resolve_permission_target(path)
            self._delete_permission_for_id(file_id, permission_id)

    def transfer_ownership(
        self,
        path,
        email_address,
        move_to_new_owners_root=False,
        send_notification_email=True,
    ):
        email = self._validate_permission_email(email_address)
        if not send_notification_email:
            raise RemoteFileSystemError(
                "Google Drive ownership transfer requires an email notification."
            )
        self._reject_virtual_path(path, "transfer ownership of")
        with self._lock:
            _normalized, file_id = self._resolve_permission_target(path)
            existing = None
            for permission in self._list_permissions_for_id(file_id):
                if (
                    permission.type == "user"
                    and permission.email_address.casefold() == email.casefold()
                ):
                    existing = permission
                    break
            if existing is not None:
                if existing.role == "owner":
                    raise RemoteFileSystemError(
                        "Google Drive ownership is already held by "
                        f"'{email}'."
                    )
                suffix = "/" + urllib.parse.quote(existing.id, safe="")
                response = self._open_api(
                    self._permission_file_url(file_id, suffix),
                    method="PATCH",
                    params={
                        "supportsAllDrives": "true",
                        "transferOwnership": "true",
                        "fields": PERMISSION_FIELDS,
                    },
                    headers={
                        "Content-Type": "application/json; charset=UTF-8"
                    },
                    data=json.dumps({"role": "owner"}).encode("utf-8"),
                    json_response=True,
                )
                data = self._read_json_response(response)
                return self._permission_from_payload(data, require_id=True)
            params = {
                "supportsAllDrives": "true",
                "transferOwnership": "true",
                "sendNotificationEmail": "true",
                "fields": PERMISSION_FIELDS,
            }
            if move_to_new_owners_root:
                params["moveToNewOwnersRoot"] = "true"
            response = self._open_api(
                self._permission_file_url(file_id),
                method="POST",
                params=params,
                headers={"Content-Type": "application/json; charset=UTF-8"},
                data=json.dumps(
                    {
                        "type": "user",
                        "role": "owner",
                        "emailAddress": email,
                    }
                ).encode("utf-8"),
                json_response=True,
                retry=False,
            )
            data = self._read_json_response(response)
            return self._permission_from_payload(data, require_id=True)

    def list_shared_drive_permissions(self, drive_id):
        drive_id = self._validated_drive_id(drive_id)
        with self._lock:
            return self._list_permissions_for_id(drive_id)

    def create_shared_drive_permission(
        self,
        drive_id,
        permission_type,
        role,
        email_address="",
        domain="",
        allow_file_discovery=False,
        send_notification_email=True,
        expiration_time="",
    ):
        drive_id = self._validated_drive_id(drive_id)
        with self._lock:
            return self._create_permission_for_id(
                drive_id,
                permission_type,
                role,
                email_address=email_address,
                domain=domain,
                allow_file_discovery=allow_file_discovery,
                send_notification_email=send_notification_email,
                expiration_time=expiration_time,
                allowed_roles=SHARED_DRIVE_ROLES,
            )

    def update_shared_drive_permission(
        self,
        drive_id,
        permission_id,
        role,
        expiration_time=None,
        remove_expiration=False,
    ):
        drive_id = self._validated_drive_id(drive_id)
        with self._lock:
            return self._update_permission_for_id(
                drive_id,
                permission_id,
                role,
                expiration_time=expiration_time,
                remove_expiration=remove_expiration,
                allowed_roles=SHARED_DRIVE_ROLES,
            )

    def delete_shared_drive_permission(self, drive_id, permission_id):
        drive_id = self._validated_drive_id(drive_id)
        with self._lock:
            self._delete_permission_for_id(drive_id, permission_id)

    def get_share_link(self, path):
        with self._lock:
            normalized, file_id = self._resolve_permission_target(path)
            quoted = urllib.parse.quote(file_id, safe="")
            data = self._get_json(
                f"{API_BASE}/files/{quoted}",
                {
                    "fields": "id, webViewLink",
                    "supportsAllDrives": "true",
                },
            )
            link = data.get("webViewLink")
            if not isinstance(link, str) or not link.strip():
                raise RemoteFileSystemError(
                    "Google Drive did not return a sharing link for "
                    f"'{normalized}'."
                )
            link = link.strip()
            parsed = urllib.parse.urlsplit(link)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise RemoteFileSystemError(
                    "Google Drive returned an invalid sharing link for "
                    f"'{normalized}'."
                )
            return link

    def close(self):
        self._folder_cache = {"/": self._shared_drive_id or "root"}
        self._file_cache.clear()
        self._root_folder_id_cache = None
