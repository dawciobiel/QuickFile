# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Download a release package and verify it against ``SHA256SUMS``.

The checksum manifest is fetched first, one application asset is selected from
it (the universal wheel or the archive for the current platform), and the
download is written to a temporary file in the destination directory. The file
is renamed only after the SHA-256 matches, so an interrupted or corrupt
transfer never leaves a file that looks usable.

Specification: ``docs/architecture/update-check.md``.
"""

import hashlib
import os
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Mapping, Optional

from app.release_assets import archive_name as binary_archive_name
from app.release_manifest import (
    CHECKSUM_MANIFEST_NAME,
    parse_checksum_manifest,
)
from app.translation_manager import translation_manager

DEFAULT_DOWNLOAD_BASE = (
    "https://github.com/dawciobiel/QuickFile/releases/download"
)
REQUEST_TIMEOUT_SECONDS = 30
MAX_MANIFEST_BYTES = 256 * 1024
MAX_ASSET_BYTES = 512 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024


class ReleaseDownloadError(Exception):
    """Raised when a release package cannot be downloaded or verified."""


@dataclass(frozen=True)
class DownloadedPackage:
    path: str
    asset_name: str
    size: int
    sha256: str


def download_release_package(
    tag: str,
    version: str,
    destination: str,
    url_base: str = DEFAULT_DOWNLOAD_BASE,
    open_url: Callable = urllib.request.urlopen,
) -> DownloadedPackage:
    """Download the wheel for ``version`` and verify its SHA-256."""
    return _download_selected(
        tag,
        destination,
        url_base,
        open_url,
        lambda entries: application_asset_name(entries, version),
    )


def download_binary_package(
    tag: str,
    version: str,
    destination: str,
    url_base: str = DEFAULT_DOWNLOAD_BASE,
    open_url: Callable = urllib.request.urlopen,
    system: Optional[str] = None,
    machine: Optional[str] = None,
) -> DownloadedPackage:
    """Download the platform archive for ``version`` and verify its SHA-256."""
    return _download_selected(
        tag,
        destination,
        url_base,
        open_url,
        lambda entries: application_archive_name(
            entries, version, system=system, machine=machine
        ),
    )


def _download_selected(
    tag: str,
    destination: str,
    url_base: str,
    open_url: Callable,
    select_asset: Callable,
) -> DownloadedPackage:
    """Read the manifest, select one asset and save it after verification."""
    manifest_url = f"{url_base}/{tag}/{CHECKSUM_MANIFEST_NAME}"
    raw_manifest = _read_url(
        manifest_url,
        MAX_MANIFEST_BYTES,
        open_url,
        translation_manager.translate(
            "ReleaseDownload", "Cannot read the checksum manifest: {error}"
        ),
        translation_manager.translate(
            "ReleaseDownload", "The checksum manifest is too large."
        ),
    )

    try:
        entries = parse_checksum_manifest(raw_manifest.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise ReleaseDownloadError(
            translation_manager.translate(
                "ReleaseDownload", "Cannot parse the checksum manifest: {error}"
            ).format(error=error)
        ) from error

    asset_name = select_asset(entries)
    expected_digest = entries[asset_name]
    asset_url = f"{url_base}/{tag}/{urllib.parse.quote(asset_name)}"

    destination = os.path.abspath(destination)
    parent = os.path.dirname(destination)
    os.makedirs(parent, exist_ok=True)
    descriptor, temp_path = tempfile.mkstemp(
        prefix=".quickfile-download-", dir=parent
    )

    hasher = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(descriptor, "wb") as handle:
            response = _open(
                asset_url,
                open_url,
                translation_manager.translate(
                    "ReleaseDownload", "Cannot download {name}: {error}"
                ),
                name=asset_name,
            )
            try:
                while True:
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_ASSET_BYTES:
                        raise ReleaseDownloadError(
                            translation_manager.translate(
                                "ReleaseDownload",
                                "The release package {name} is too large.",
                            ).format(name=asset_name)
                        )
                    hasher.update(chunk)
                    handle.write(chunk)
            finally:
                close = getattr(response, "close", None)
                if close is not None:
                    close()

        actual_digest = hasher.hexdigest()
        if actual_digest != expected_digest:
            raise ReleaseDownloadError(
                translation_manager.translate(
                    "ReleaseDownload",
                    "Checksum mismatch for {name}: expected {expected}, got {actual}.",
                ).format(
                    name=asset_name,
                    expected=expected_digest,
                    actual=actual_digest,
                )
            )

        os.replace(temp_path, destination)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise

    return DownloadedPackage(
        path=destination,
        asset_name=asset_name,
        size=size,
        sha256=hasher.hexdigest(),
    )


def application_asset_name(entries: Mapping[str, str], version: str) -> str:
    """Find the single universal wheel for ``version`` in the manifest."""
    prefix = f"quickfile-{version}-".lower()
    matches = sorted(
        name
        for name in entries
        if name.lower().startswith(prefix) and name.lower().endswith(".whl")
    )

    if not matches:
        raise ReleaseDownloadError(
            translation_manager.translate(
                "ReleaseDownload",
                "No application package for version {version} in the checksum manifest.",
            ).format(version=version)
        )
    if len(matches) > 1:
        raise ReleaseDownloadError(
            translation_manager.translate(
                "ReleaseDownload",
                "More than one application package for version {version} in the checksum manifest.",
            ).format(version=version)
        )
    return matches[0]


def application_archive_name(
    entries: Mapping[str, str],
    version: str,
    system: Optional[str] = None,
    machine: Optional[str] = None,
) -> str:
    """Find the binary archive for ``version`` and the current platform."""
    expected = binary_archive_name(
        version, system=system, machine=machine
    )
    matches = sorted(
        name for name in entries if name.lower() == expected.lower()
    )

    if not matches:
        raise ReleaseDownloadError(
            translation_manager.translate(
                "ReleaseDownload",
                "No application archive for version {version} in the checksum manifest.",
            ).format(version=version)
        )
    if len(matches) > 1:
        raise ReleaseDownloadError(
            translation_manager.translate(
                "ReleaseDownload",
                "More than one application archive for version {version} in the checksum manifest.",
            ).format(version=version)
        )
    return matches[0]


def _read_url(
    url: str,
    limit: int,
    open_url: Callable,
    error_template: str,
    too_large_message: str,
) -> bytes:
    response = _open(url, open_url, error_template)
    try:
        raw = response.read(limit + 1)
    finally:
        close = getattr(response, "close", None)
        if close is not None:
            close()

    if len(raw) > limit:
        raise ReleaseDownloadError(too_large_message)
    return raw


def _open(url: str, open_url: Callable, error_template: str, **fields):
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/octet-stream",
            "User-Agent": "QuickFile/{}".format(_current_version()),
        },
    )
    try:
        return open_url(request, timeout=REQUEST_TIMEOUT_SECONDS)
    except Exception as error:  # noqa: BLE001 - any transport failure is reported
        raise ReleaseDownloadError(
            error_template.format(error=error, **fields)
        ) from error


def _current_version() -> str:
    from __version__ import __version__

    return __version__
