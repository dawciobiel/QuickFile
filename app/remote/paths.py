# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote location syntax used by the browser panels.

A remote location is ``<scheme>://<profile>/<path>``. The profile name comes
from ``remote_profiles`` in ``settings.json``; the password is deliberately not
part of the URL, so it cannot leak into tab settings, logs or history.

The vocabulary of schemes is closed in :data:`REMOTE_SCHEMES`. Adding a new
protocol means adding the constant here and shipping a ``remote_filesystem``
plugin that declares the same scheme.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

from app.translation_manager import translation_manager

FTP = "ftp"
FTPS = "ftps"
SFTP = "sftp"
GDRIVE = "gdrive"

REMOTE_SCHEMES = (FTP, FTPS, SFTP, GDRIVE)

#: Schemes whose profiles do not have a server host or port; they authenticate
#: through an OAuth flow supplied by the remote file system plugin.
OAUTH_SCHEMES = frozenset({GDRIVE})

#: Profile names end up in settings and in a URL, so keep them boring.
PROFILE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class RemotePathError(ValueError):
    """A string cannot be used as a remote location."""


@dataclass(frozen=True)
class RemotePath:
    """A parsed ``scheme://profile/path`` location."""

    scheme: str
    profile: str
    path: str

    def __str__(self) -> str:
        return build_remote_path(self.scheme, self.profile, self.path)


def normalize_remote_path(path: str) -> str:
    """Returns an absolute POSIX path, resolving ``.`` and ``..`` lexically.

    The result never escapes the remote root: ``/../../etc`` becomes ``/etc``.
    Remote servers still apply their own rules; this only keeps URLs stable and
    keeps a panel from walking above the root it can display.
    """
    if not path:
        return "/"

    parts = []
    for part in path.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/" + "/".join(parts)


def is_remote_path(text: str | None) -> bool:
    """True when ``text`` starts with one of :data:`REMOTE_SCHEMES`."""
    if not isinstance(text, str) or not text:
        return False
    try:
        scheme = urlsplit(text).scheme.lower()
    except ValueError:
        return False
    return scheme in REMOTE_SCHEMES


def parse_remote_path(text: str | None) -> RemotePath | None:
    """Parses a remote location, or returns ``None`` for a local path."""
    if not text or not is_remote_path(text):
        return None

    try:
        parts = urlsplit(text)
    except ValueError as error:
        raise RemotePathError(str(error)) from error

    scheme = parts.scheme.lower()
    profile = unquote(parts.netloc)
    if not profile:
        raise RemotePathError(
            translation_manager.translate(
                "RemotePaths", "Remote location has no connection profile."
            )
        )
    if ":" in profile or "@" in profile:
        raise RemotePathError(
            translation_manager.translate(
                "RemotePaths", "Remote location has an invalid connection profile."
            )
        )

    return RemotePath(
        scheme=scheme,
        profile=profile,
        path=normalize_remote_path(parts.path),
    )


def build_remote_path(scheme: str, profile: str, path: str = "/") -> str:
    """Builds a remote location from its parts."""
    scheme = (scheme or "").lower()
    if scheme not in REMOTE_SCHEMES:
        raise RemotePathError(
            translation_manager.translate(
                "RemotePaths", "Unsupported remote scheme: {scheme}"
            ).format(scheme=scheme or "(empty)")
        )

    profile = (profile or "").strip()
    if not profile:
        raise RemotePathError(
            translation_manager.translate(
                "RemotePaths", "Remote location has no connection profile."
            )
        )

    normalized = normalize_remote_path(path)
    return f"{scheme}://{quote(profile, safe='')}{normalized}"


def remote_parent(path: str, levels: int = 1) -> str:
    """Returns a parent remote location, stopping at the remote root."""
    current = normalize_remote_path(path)
    for _ in range(max(0, levels)):
        if current == "/":
            break
        current = posixpath.dirname(current) or "/"
    return current
