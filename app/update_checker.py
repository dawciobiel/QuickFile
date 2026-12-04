# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Read-only check for a newer QuickFile release.

The GitHub Releases API is the only source. Nothing is downloaded, installed or
written: the check returns the latest version and the release page, and the UI
shows that information. The network call happens off the UI thread through
``utils.update_check_dialog``.

The stable channel reads the ``latest`` endpoint, which excludes pre-releases.
The beta channel reads the release list and may select a pre-release. Tags are
normalised with ``packaging.version.Version`` so ``v0.22.0-beta.1`` and
``v0.22.0b1`` both become the PEP 440 version ``0.22.0b1``.

Specification: ``docs/architecture/update-check.md``.
"""

import json
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from packaging.version import InvalidVersion, Version

from app.translation_manager import translation_manager

DEFAULT_RELEASE_URL = (
    "https://api.github.com/repos/dawciobiel/QuickFile/releases/latest"
)
DEFAULT_RELEASES_URL = (
    "https://api.github.com/repos/dawciobiel/QuickFile/releases?per_page=30"
)
FALLBACK_RELEASE_PAGE = "https://github.com/dawciobiel/QuickFile/releases/latest"
REQUEST_TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 1024 * 1024

UPDATE_CHANNEL_STABLE = "stable"
UPDATE_CHANNEL_BETA = "beta"

STATUS_UPDATE_AVAILABLE = "update-available"
STATUS_UP_TO_DATE = "up-to-date"


class UpdateCheckError(Exception):
    """Raised when the latest release cannot be read or understood."""


@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    version: str
    page_url: str


@dataclass(frozen=True)
class UpdateCheckResult:
    status: str
    current_version: str
    latest_version: str
    page_url: str
    tag: str


def latest_release(
    url: str = DEFAULT_RELEASE_URL,
    open_url: Callable = urllib.request.urlopen,
    channel: str = UPDATE_CHANNEL_STABLE,
    releases_url: str = DEFAULT_RELEASES_URL,
) -> ReleaseInfo:
    """Fetch and validate the newest release for ``channel`` from GitHub."""
    if channel == UPDATE_CHANNEL_BETA:
        return _latest_beta_release(releases_url, open_url)

    document = _read_release_json(url, open_url)
    if not isinstance(document, dict):
        raise UpdateCheckError(
            translation_manager.translate(
                "UpdateChecker", "The release information must be a JSON object."
            )
        )
    return _release_from_document(document)


def check_for_updates(
    current_version: str,
    url: str = DEFAULT_RELEASE_URL,
    open_url: Callable = urllib.request.urlopen,
    channel: str = UPDATE_CHANNEL_STABLE,
    releases_url: str = DEFAULT_RELEASES_URL,
) -> UpdateCheckResult:
    """Compare ``current_version`` with the newest release for ``channel``."""
    release = latest_release(
        url=url,
        open_url=open_url,
        channel=channel,
        releases_url=releases_url,
    )
    newer = _version_key(release.version) > _version_key(current_version)
    status = STATUS_UPDATE_AVAILABLE if newer else STATUS_UP_TO_DATE
    return UpdateCheckResult(
        status=status,
        current_version=current_version,
        latest_version=release.version,
        page_url=release.page_url,
        tag=release.tag,
    )


def result_message(result: UpdateCheckResult) -> Tuple[str, str]:
    """Return the translated title and body for a finished check."""
    if result.status == STATUS_UPDATE_AVAILABLE:
        return (
            translation_manager.translate("UpdateChecker", "Update available"),
            translation_manager.translate(
                "UpdateChecker",
                "QuickFile {latest} is available. You are running {current}.\n\n"
                "Download it from the release page:\n{url}",
            ).format(
                latest=result.latest_version,
                current=result.current_version,
                url=result.page_url,
            ),
        )

    return (
        translation_manager.translate("UpdateChecker", "No updates"),
        translation_manager.translate(
            "UpdateChecker",
            "You are running the latest version of QuickFile ({version}).",
        ).format(version=result.current_version),
    )


def _latest_beta_release(
    releases_url: str, open_url: Callable
) -> ReleaseInfo:
    document = _read_release_json(releases_url, open_url)
    if not isinstance(document, list):
        raise UpdateCheckError(
            translation_manager.translate(
                "UpdateChecker", "The release information must be a JSON array."
            )
        )

    best: Optional[ReleaseInfo] = None
    for item in document:
        if not isinstance(item, dict) or item.get("draft"):
            continue

        tag = item.get("tag_name")
        if not isinstance(tag, str) or not tag.strip():
            continue

        try:
            version = _normalise_version(tag)
        except UpdateCheckError:
            continue

        if best is None or _version_key(version) > _version_key(best.version):
            page_url = item.get("html_url")
            if not isinstance(page_url, str) or not page_url.strip():
                page_url = FALLBACK_RELEASE_PAGE
            best = ReleaseInfo(
                tag=tag.strip(), version=version, page_url=page_url
            )

    if best is None:
        raise UpdateCheckError(
            translation_manager.translate(
                "UpdateChecker", "No valid release was found."
            )
        )
    return best


def _release_from_document(document: dict) -> ReleaseInfo:
    tag = document.get("tag_name")
    if not isinstance(tag, str) or not tag.strip():
        raise UpdateCheckError(
            translation_manager.translate(
                "UpdateChecker", "The release information does not contain a tag_name."
            )
        )

    version = _normalise_version(tag)
    page_url = document.get("html_url")
    if not isinstance(page_url, str) or not page_url.strip():
        page_url = FALLBACK_RELEASE_PAGE

    return ReleaseInfo(tag=tag.strip(), version=version, page_url=page_url)


def _read_release_json(url: str, open_url: Callable):
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "QuickFile/{}".format(_current_version()),
        },
    )
    try:
        response = open_url(request, timeout=REQUEST_TIMEOUT_SECONDS)
        try:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                close()
    except Exception as error:  # noqa: BLE001 - any transport failure is reported
        raise UpdateCheckError(
            translation_manager.translate(
                "UpdateChecker", "Cannot check for updates: {error}"
            ).format(error=error)
        ) from error

    if len(raw) > MAX_RESPONSE_BYTES:
        raise UpdateCheckError(
            translation_manager.translate(
                "UpdateChecker", "The release information is too large."
            )
        )

    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise UpdateCheckError(
            translation_manager.translate(
                "UpdateChecker", "Cannot parse the release information: {error}"
            ).format(error=error)
        ) from error


def _current_version() -> str:
    from __version__ import __version__

    return __version__


def _normalise_version(tag: str) -> str:
    try:
        version = Version(tag.strip().lstrip("vV"))
    except InvalidVersion:
        raise UpdateCheckError(
            translation_manager.translate(
                "UpdateChecker", "The release tag {tag} is not a valid version."
            ).format(tag=tag)
        ) from None
    return str(version)


def _version_key(version: str) -> Version:
    try:
        return Version(version.strip())
    except InvalidVersion:
        raise UpdateCheckError(
            translation_manager.translate(
                "UpdateChecker", "The release tag {tag} is not a valid version."
            ).format(tag=version)
        ) from None
