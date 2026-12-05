# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Theme updates from the release feed.

The feed (``theme-index.json``) names the available theme versions together
with their integrity data. Nothing is checked in the background: callers fetch
the index for one release tag, compare it with the effective theme versions and
then explicitly install the selected updates. A package is downloaded to a
temporary file, verified against the declared size and SHA-256, checked against
the feed identity and only then handed to ``app.theme_installer``.

Specification: ``docs/architecture/themes.md`` ("Theme feed").
"""

import hashlib
import json
import os
import re
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from packaging.version import InvalidVersion, Version

from app.theme_installer import (
    THEME_ID_PATTERN,
    VERSION_PATTERN,
    InstalledTheme,
    ThemeInstallationError,
    install as install_theme,
)
from app.translation_manager import translation_manager

DEFAULT_DOWNLOAD_BASE = (
    "https://github.com/dawciobiel/QuickFile/releases/download"
)
INDEX_NAME = "theme-index.json"
INDEX_SCHEMA_VERSION = 1
REQUEST_TIMEOUT_SECONDS = 30
MAX_INDEX_BYTES = 256 * 1024
MAX_PACKAGE_BYTES = 64 * 1024 * 1024
CHUNK_SIZE = 64 * 1024
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class ThemeUpdateError(Exception):
    """Raised when the theme feed or an update cannot be handled safely."""


@dataclass(frozen=True)
class ThemeEntry:
    theme_id: str
    version: str
    file: str
    sha256: str
    size: int


@dataclass(frozen=True)
class ThemeUpdate:
    theme_id: str
    installed: str
    available: str
    file: str
    sha256: str
    size: int
    url: str


def theme_index_url(
    tag: str, url_base: str = DEFAULT_DOWNLOAD_BASE
) -> str:
    """Return the index URL for one release tag."""
    return "{}/{}/{}".format(
        url_base.rstrip("/"),
        urllib.parse.quote(tag.strip(), safe=""),
        INDEX_NAME,
    )


def load_theme_index(
    tag: str,
    url_base: str = DEFAULT_DOWNLOAD_BASE,
    open_url: Callable = urllib.request.urlopen,
) -> Tuple[ThemeEntry, ...]:
    """Read and validate the whole theme index for ``tag``."""
    url = theme_index_url(tag, url_base)
    raw = _read_url(
        url,
        MAX_INDEX_BYTES,
        open_url,
        translation_manager.translate(
            "ThemeUpdater", "Cannot read the theme index: {error}"
        ),
        translation_manager.translate(
            "ThemeUpdater", "The theme index is too large."
        ),
    )

    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater", "Cannot parse the theme index: {error}"
            ).format(error=error)
        ) from error

    if not isinstance(document, dict):
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater", "The theme index {feed} must contain a JSON object."
            ).format(feed=url)
        )

    schema_version = document.get("schema_version")
    if (
        isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or schema_version < 1
    ):
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater", "Invalid schema_version in {feed}."
            ).format(feed=url)
        )
    if schema_version > INDEX_SCHEMA_VERSION:
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater",
                "Unsupported schema_version {version} in {feed}; this version supports {supported}.",
            ).format(
                version=schema_version,
                feed=url,
                supported=INDEX_SCHEMA_VERSION,
            )
        )

    themes = document.get("themes")
    if not isinstance(themes, list):
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater", "The theme index {feed} must contain a themes list."
            ).format(feed=url)
        )

    entries: List[ThemeEntry] = []
    seen = set()
    for index, item in enumerate(themes):
        entry = _parse_entry(item, index, url)
        if entry.theme_id in seen:
            raise ThemeUpdateError(
                translation_manager.translate(
                    "ThemeUpdater", "Duplicate theme {id} in {feed}."
                ).format(id=entry.theme_id, feed=url)
            )
        seen.add(entry.theme_id)
        entries.append(entry)

    return tuple(sorted(entries, key=lambda entry: entry.theme_id))


def _parse_entry(item, index: int, feed_url: str) -> ThemeEntry:
    where = translation_manager.translate(
        "ThemeUpdater", "theme #{index} in {feed}"
    ).format(index=index, feed=feed_url)
    if not isinstance(item, dict):
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater", "Invalid {where}: expected an object."
            ).format(where=where)
        )

    theme_id = item.get("id")
    version = item.get("version")
    file_name = item.get("file")
    sha256 = item.get("sha256")
    size = item.get("size")

    if not isinstance(theme_id, str) or not THEME_ID_PATTERN.match(theme_id):
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater", "Invalid {where}: id must be a lowercase theme id."
            ).format(where=where)
        )
    if not isinstance(version, str) or not VERSION_PATTERN.match(version):
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater", "Invalid {where}: version must be digits and dots."
            ).format(where=where)
        )
    if (
        not isinstance(file_name, str)
        or not file_name
        or os.path.basename(file_name) != file_name
        or "/" in file_name
        or "\\" in file_name
    ):
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater", "Invalid {where}: file must be a bare file name."
            ).format(where=where)
        )
    if not isinstance(sha256, str) or not SHA256_PATTERN.match(sha256):
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater",
                "Invalid {where}: sha256 must be 64 lowercase hex characters.",
            ).format(where=where)
        )
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater", "Invalid {where}: size must be a non-negative integer."
            ).format(where=where)
        )

    return ThemeEntry(theme_id, version, file_name, sha256, size)


def find_updates(
    entries: Sequence[ThemeEntry],
    installed: Dict[str, str],
    tag: str,
    url_base: str = DEFAULT_DOWNLOAD_BASE,
) -> List[ThemeUpdate]:
    """Return updates for installed themes whose feed version is newer."""
    updates: List[ThemeUpdate] = []
    for entry in entries:
        current = installed.get(entry.theme_id)
        if current is None:
            continue
        try:
            current_version = Version(current)
            available_version = Version(entry.version)
        except InvalidVersion:
            continue
        if available_version <= current_version:
            continue
        updates.append(
            ThemeUpdate(
                theme_id=entry.theme_id,
                installed=current,
                available=entry.version,
                file=entry.file,
                sha256=entry.sha256,
                size=entry.size,
                url="{}/{}/{}".format(
                    url_base.rstrip("/"),
                    urllib.parse.quote(tag.strip(), safe=""),
                    urllib.parse.quote(entry.file),
                ),
            )
        )
    return updates


def download_and_install(
    update: ThemeUpdate,
    dest: Optional[str] = None,
    open_url: Callable = urllib.request.urlopen,
) -> InstalledTheme:
    """Download, verify and install one theme update."""
    if update.size > MAX_PACKAGE_BYTES:
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater",
                "Theme package {file} is larger than the 64 MiB limit.",
            ).format(file=update.file)
        )

    with tempfile.TemporaryDirectory(prefix="quickfile-theme-") as scratch:
        path = os.path.join(scratch, update.file)
        size, sha256 = _download(update, path, open_url)

        if size != update.size:
            raise ThemeUpdateError(
                translation_manager.translate(
                    "ThemeUpdater",
                    "Theme package {file} has size {actual}, expected {expected}.",
                ).format(
                    file=update.file, actual=size, expected=update.size
                )
            )
        if sha256 != update.sha256:
            raise ThemeUpdateError(
                translation_manager.translate(
                    "ThemeUpdater",
                    "Checksum mismatch for {file}: expected {expected}, got {actual}.",
                ).format(
                    file=update.file, expected=update.sha256, actual=sha256
                )
            )

        try:
            return install_theme(
                path,
                dest=dest,
                expected=(update.theme_id, update.available),
            )
        except ThemeInstallationError as error:
            raise ThemeUpdateError(str(error)) from error


def _download(
    update: ThemeUpdate,
    path: str,
    open_url: Callable,
) -> Tuple[int, str]:
    hasher = hashlib.sha256()
    size = 0
    request = urllib.request.Request(
        update.url,
        headers={
            "Accept": "application/octet-stream",
            "User-Agent": "QuickFile/{}".format(_current_version()),
        },
    )
    try:
        response = open_url(request, timeout=REQUEST_TIMEOUT_SECONDS)
        try:
            with open(path, "wb") as handle:
                while True:
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > update.size:
                        raise ThemeUpdateError(
                            translation_manager.translate(
                                "ThemeUpdater",
                                "Theme package {file} exceeds the declared size of {size} bytes.",
                            ).format(file=update.file, size=update.size)
                        )
                    hasher.update(chunk)
                    handle.write(chunk)
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                close()
    except ThemeUpdateError:
        raise
    except Exception as error:  # noqa: BLE001 - any transport failure is reported
        raise ThemeUpdateError(
            translation_manager.translate(
                "ThemeUpdater", "Cannot download {file}: {error}"
            ).format(file=update.file, error=error)
        ) from error

    return size, hasher.hexdigest()


def _read_url(
    url: str,
    limit: int,
    open_url: Callable,
    error_message: str,
    too_large_message: str,
) -> bytes:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "QuickFile/{}".format(_current_version()),
        },
    )
    try:
        response = open_url(request, timeout=REQUEST_TIMEOUT_SECONDS)
        try:
            raw = response.read(limit + 1)
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                close()
    except Exception as error:  # noqa: BLE001 - any transport failure is reported
        raise ThemeUpdateError(error_message.format(error=error)) from error

    if len(raw) > limit:
        raise ThemeUpdateError(too_large_message)
    return raw


def _current_version() -> str:
    from __version__ import __version__

    return __version__
