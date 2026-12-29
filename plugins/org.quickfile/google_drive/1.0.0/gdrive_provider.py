# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Read-only Google Drive provider for the remote file system plugin API.

The provider uses the Google Drive REST API v3 with an OAuth 2.0 access token.
Paths in QuickFile panels are name-based (``/folder/file.txt``) and are resolved
to Drive file IDs with ``files.list`` queries. Listing follows ``nextPageToken``
and downloads stream bytes through ``files.get?alt=media``; an interrupted
download is resumed with an HTTP ``Range`` request.
"""

from __future__ import annotations

import datetime
import json
import posixpath
import time
import urllib.error
import urllib.parse
import urllib.request

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystem,
    RemoteFileSystemError,
    RemoteTransferCancelled,
)
from app.remote.oauth import OAuthEndpoints, OAuthError, refresh_access_token

API_BASE = "https://www.googleapis.com/drive/v3"
TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
SCOPE = "https://www.googleapis.com/auth/drive.readonly"
FOLDER_MIME = "application/vnd.google-apps.folder"
FILES_FIELDS = "nextPageToken, files(id, name, mimeType, size, modifiedTime)"
CHUNK_SIZE = 64 * 1024
EXPIRY_SKEW = 60
REQUEST_TIMEOUT = 30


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


def _response_status(response):
    status = getattr(response, "status", None)
    if status is None:
        status = getattr(response, "code", None)
    try:
        return int(status) if status is not None else 200
    except (TypeError, ValueError):
        return 200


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


class GoogleDriveFileSystem(RemoteFileSystem):
    """A read-only Google Drive connection backed by the REST API."""

    def __init__(
        self,
        profile,
        password="",
        *,
        client_id="",
        client_secret="",
        urlopen=None,
    ):
        super().__init__(profile, password)
        self._client_id = str(client_id or "").strip()
        self._client_secret = str(client_secret or "").strip()
        self._urlopen = urlopen or urllib.request.urlopen
        self._credential = self._load_credential(password)
        self._folder_cache = {"/": "root"}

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

    def _authorized_status(self, callback, token):
        request = callback(token)
        return self._urlopen(request, timeout=REQUEST_TIMEOUT)

    def _open_api(self, url, *, params=None, headers=None, json_response=True):
        if params:
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}{urllib.parse.urlencode(params)}"

        def send(token):
            request_headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json" if json_response else "*/*",
            }
            if headers:
                request_headers.update(headers)
            return urllib.request.Request(
                url, headers=request_headers, method="GET"
            )

        try:
            token = self._access_token()
            try:
                response = self._authorized_status(send, token)
            except urllib.error.HTTPError as error:
                if error.code != 401:
                    raise
                error.close()
                token = self._access_token(force_refresh=True)
                response = self._authorized_status(send, token)
        except urllib.error.HTTPError as error:
            detail = _error_detail(error)
            if error.code in (401, 403) and error.code == 401:
                raise RemoteAuthenticationError(
                    "Google Drive rejected the authorization. Connect the "
                    "profile again."
                ) from error
            message = (
                f"Google Drive request failed (HTTP {error.code})"
                + (f": {detail}" if detail else ".")
            )
            raise RemoteFileSystemError(message) from error
        except urllib.error.URLError as error:
            raise RemoteFileSystemError(
                f"Could not reach Google Drive: {error.reason}"
            ) from error
        except OSError as error:
            raise RemoteFileSystemError(
                f"Could not reach Google Drive: {error}"
            ) from error
        return response

    def _get_json(self, url, params=None):
        response = self._open_api(url, params=params, json_response=True)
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
    def _normalize_path(path):
        parts = [
            part
            for part in str(path or "/").replace("\\", "/").split("/")
            if part and part != "."
        ]
        return "/" + "/".join(parts)

    def _resolve_folder_id(self, path):
        normalized = self._normalize_path(path)
        if normalized in self._folder_cache:
            return self._folder_cache[normalized]
        parent_id = "root"
        current = ""
        for part in [item for item in normalized.split("/") if item]:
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
            data = self._get_json(
                f"{API_BASE}/files",
                {
                    "q": query,
                    "fields": "files(id)",
                    "pageSize": 1,
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                },
            )
            files = data.get("files")
            if not isinstance(files, list) or not files:
                raise RemoteFileSystemError(
                    f"Google Drive folder not found: '{current}'"
                )
            item = files[0] if isinstance(files[0], dict) else {}
            file_id = str(item.get("id") or "")
            if not file_id:
                raise RemoteFileSystemError(
                    f"Google Drive returned an invalid folder entry for "
                    f"'{current}'."
                )
            self._folder_cache[current] = file_id
            parent_id = file_id
        return parent_id

    def _resolve_file_id(self, remote_path):
        normalized = self._normalize_path(remote_path)
        if normalized == "/":
            raise RemoteFileSystemError(
                "Google Drive cannot download the root folder as a file."
            )
        name = posixpath.basename(normalized)
        parent = posixpath.dirname(normalized) or "/"
        folder_id = self._resolve_folder_id(parent)
        query = (
            f"'{_escape_query(folder_id)}' in parents "
            f"and name = '{_escape_query(name)}' and trashed = false"
        )
        data = self._get_json(
            f"{API_BASE}/files",
            {
                "q": query,
                "fields": "files(id, mimeType, size)",
                "pageSize": 1,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
        )
        files = data.get("files")
        if not isinstance(files, list) or not files:
            raise RemoteFileSystemError(
                f"Google Drive file not found: '{normalized}'"
            )
        item = files[0] if isinstance(files[0], dict) else {}
        if item.get("mimeType") == FOLDER_MIME:
            raise RemoteFileSystemError(
                f"Google Drive item is a folder: '{normalized}'"
            )
        file_id = str(item.get("id") or "")
        if not file_id:
            raise RemoteFileSystemError(
                f"Google Drive returned an invalid file entry for "
                f"'{normalized}'."
            )
        return file_id

    def _listdir(self, path):
        normalized = self._normalize_path(path)
        folder_id = self._resolve_folder_id(normalized)
        query = f"'{_escape_query(folder_id)}' in parents and trashed = false"
        entries = []
        page_token = None
        seen_tokens = set()
        while True:
            params = {
                "q": query,
                "fields": FILES_FIELDS,
                "pageSize": 1000,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            data = self._get_json(f"{API_BASE}/files", params)
            files = data.get("files", [])
            if not isinstance(files, list):
                raise RemoteFileSystemError(
                    "Google Drive returned an invalid file list."
                )
            for item in files:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "")
                if (
                    not name
                    or name in (".", "..")
                    or "/" in name
                    or "\\" in name
                ):
                    continue
                is_dir = item.get("mimeType") == FOLDER_MIME
                modified, epoch = _parse_time(item.get("modifiedTime"))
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
        entries.sort(key=lambda entry: (not entry.is_dir, entry.name.casefold()))
        return entries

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
            file_id = self._resolve_file_id(remote_path)
            headers = {"Range": f"bytes={offset}-"} if offset else None
            response = self._open_api(
                f"{API_BASE}/files/{urllib.parse.quote(file_id, safe='')}",
                params={"alt": "media", "supportsAllDrives": "true"},
                headers=headers,
                json_response=False,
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

    def close(self):
        self._folder_cache = {"/": "root"}
