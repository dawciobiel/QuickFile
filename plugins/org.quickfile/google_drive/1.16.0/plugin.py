# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Google Drive remote file system plugin.

The plugin authenticates through an installed-app OAuth 2.0 flow with PKCE and
a loopback redirect. The resulting credential (access and refresh token) is
returned to the host, which may keep it in memory or store it in the encrypted
vault; it is never written to ``settings.json``.
"""

from __future__ import annotations

import json
import time

from app.plugin_system.api import RemoteFileSystemError
from app.remote.oauth import (
    OAuthEndpoints,
    OAuthError,
    run_authorization_code_flow,
)
from gdrive_provider import (
    AUTHORIZATION_URL,
    SCOPE,
    TOKEN_URL,
    GoogleDriveFileSystem,
)
from plugins.base import RemoteFileSystemPlugin


class GoogleDrivePlugin(RemoteFileSystemPlugin):
    def get_name(self):
        return "Google Drive"

    def get_description(self):
        return (
            "Browses, downloads, exports, uploads and manages files on "
            "Google Drive in QuickFile panels, including Shared Drives, "
            "shortcuts, Shared Drive selection, sharing permissions, "
            "conversion of uploaded files into Google documents, "
            "configurable export formats for native documents, a "
            "recoverable trash with restore, permanent deletion and "
            "emptying, provider-side search and checksum metadata, "
            "account and storage quota information, OAuth token "
            "revocation, persistent resumable upload sessions, and "
            "file revision history with download and restore, virtual Starred, "
            "Recent and Shared with me views, Drive Changes API polling "
            "for panel refresh, permission expiration and inheritance, "
            "ownership transfer, and Shared Drive creation, renaming, "
            "deletion and member management."
        )

    def get_schemes(self):
        return ["gdrive"]

    def get_auth_mode(self, scheme):
        return "oauth" if str(scheme or "").lower() == "gdrive" else "password"

    def _client_options(self):
        options = getattr(self, "plugin_options", {}) or {}
        client_id = str(options.get("client_id") or "").strip()
        client_secret = str(options.get("client_secret") or "").strip()
        return client_id, client_secret

    def authorize(self, profile, cancel_event=None):
        client_id, client_secret = self._client_options()
        if not client_id:
            raise RemoteFileSystemError(
                "The Google OAuth client ID is not configured. Open Plugin "
                "settings for the Google Drive plugin."
            )
        endpoints = OAuthEndpoints(
            authorization_url=AUTHORIZATION_URL,
            token_url=TOKEN_URL,
            client_id=client_id,
            client_secret=client_secret,
            scope=SCOPE,
            extra_authorization_params=(
                ("access_type", "offline"),
                ("prompt", "consent"),
                ("include_granted_scopes", "true"),
            ),
        )
        try:
            tokens = run_authorization_code_flow(
                endpoints, cancel_event=cancel_event
            )
        except OAuthError as error:
            raise RemoteFileSystemError(str(error)) from error

        credential = {
            "access_token": str(tokens.get("access_token") or ""),
            "refresh_token": str(tokens.get("refresh_token") or ""),
            "token_type": str(tokens.get("token_type") or "Bearer"),
            "scope": str(tokens.get("scope") or ""),
            "obtained_at": int(time.time()),
        }
        expires_in = tokens.get("expires_in")
        if expires_in is not None:
            try:
                credential["expires_at"] = time.time() + max(
                    0, int(expires_in)
                )
            except (TypeError, ValueError):
                pass
        return json.dumps(credential, separators=(",", ":"))

    def create_filesystem(self, profile, password):
        client_id, client_secret = self._client_options()
        options = getattr(self, "plugin_options", {}) or {}
        return GoogleDriveFileSystem(
            profile,
            password,
            client_id=client_id,
            client_secret=client_secret,
            convert_uploads=bool(options.get("convert_uploads", False)),
            document_export_format=str(
                options.get("document_export_format") or "docx"
            ),
            spreadsheet_export_format=str(
                options.get("spreadsheet_export_format") or "xlsx"
            ),
            presentation_export_format=str(
                options.get("presentation_export_format") or "pptx"
            ),
            drawing_export_format=str(
                options.get("drawing_export_format") or "png"
            ),
        )

    def list_shared_drives(self, credential):
        """Lists Shared Drives for a credential without opening a session."""
        client_id, client_secret = self._client_options()
        filesystem = GoogleDriveFileSystem(
            {"name": "Google Drive", "protocol": "gdrive"},
            credential,
            client_id=client_id,
            client_secret=client_secret,
        )
        try:
            return filesystem.list_shared_drives()
        finally:
            filesystem.close()
