# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Release packages are downloaded only after their SHA-256 is verified.

The manifest is ``SHA256SUMS`` from the release, in the usual
``<sha256>  <file name>`` format. The download goes to a temporary file and is
renamed only after the hash matches, so a corrupt transfer never leaves a file
that looks complete.
"""

import hashlib
import urllib.error

import pytest

from app import release_download
from app.release_download import (
    ReleaseDownloadError,
    application_archive_name,
    application_asset_name,
    download_binary_package,
    download_release_package,
    parse_checksum_manifest,
)

BASE = "https://example.test/releases/download"
TAG = "v0.21.75"
VERSION = "0.21.75"
WHEEL = "QuickFile-0.21.75-py3-none-any.whl"
WHEEL_BYTES = b"wheel content"
WHEEL_DIGEST = hashlib.sha256(WHEEL_BYTES).hexdigest()


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.offset = 0
        self.closed = False

    def read(self, size=-1):
        if size is None or size < 0:
            chunk = self.payload[self.offset :]
        else:
            chunk = self.payload[self.offset : self.offset + size]
        self.offset += len(chunk)
        return chunk

    def close(self):
        self.closed = True


class FakeOpener:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, request, timeout=None):
        self.calls.append(request.full_url)
        try:
            payload = self.routes[request.full_url]
        except KeyError:
            raise urllib.error.HTTPError(
                request.full_url, 404, "Not Found", hdrs=None, fp=None
            ) from None
        return FakeResponse(payload)


def manifest(*lines):
    return ("\n".join(lines) + "\n").encode("utf-8")


def wheel_line(digest=WHEEL_DIGEST, name=WHEEL):
    return f"{digest}  {name}"


def routes(digest=WHEEL_DIGEST, payload=WHEEL_BYTES, name=WHEEL):
    return {
        f"{BASE}/{TAG}/SHA256SUMS": manifest(wheel_line(digest, name)),
        f"{BASE}/{TAG}/{name}": payload,
    }


def test_a_matching_package_is_saved(tmp_path):
    destination = tmp_path / "QuickFile.whl"
    opener = FakeOpener(routes())

    result = download_release_package(
        TAG, VERSION, str(destination), url_base=BASE, open_url=opener
    )

    assert destination.read_bytes() == WHEEL_BYTES
    assert result.path == str(destination)
    assert result.asset_name == WHEEL
    assert result.size == len(WHEEL_BYTES)
    assert result.sha256 == WHEEL_DIGEST
    assert opener.calls == [
        f"{BASE}/{TAG}/SHA256SUMS",
        f"{BASE}/{TAG}/{WHEEL}",
    ]


def test_the_request_identifies_quickfile(tmp_path):
    seen = {}

    def opener(request, timeout=None):
        seen["agent"] = request.get_header("User-agent")
        seen["timeout"] = timeout
        return FakeResponse(routes()[request.full_url])

    download_release_package(
        TAG,
        VERSION,
        str(tmp_path / "QuickFile.whl"),
        url_base=BASE,
        open_url=opener,
    )

    assert seen["agent"].startswith("QuickFile/")
    assert seen["timeout"] == 30


def test_a_checksum_mismatch_removes_the_partial_file(tmp_path):
    destination = tmp_path / "QuickFile.whl"
    opener = FakeOpener(routes(digest="0" * 64))

    with pytest.raises(ReleaseDownloadError, match="Checksum mismatch"):
        download_release_package(
            TAG, VERSION, str(destination), url_base=BASE, open_url=opener
        )

    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []


def test_a_missing_wheel_in_the_manifest_is_an_error(tmp_path):
    routes_without_wheel = {
        f"{BASE}/{TAG}/SHA256SUMS": manifest("a" * 64 + "  plugin.zip")
    }

    with pytest.raises(ReleaseDownloadError, match="No application package"):
        download_release_package(
            TAG,
            VERSION,
            str(tmp_path / "QuickFile.whl"),
            url_base=BASE,
            open_url=FakeOpener(routes_without_wheel),
        )


def test_more_than_one_wheel_for_the_version_is_an_error(tmp_path):
    other = "QuickFile-0.21.75-cp312-cp312-manylinux.whl"
    routes_with_two = {
        f"{BASE}/{TAG}/SHA256SUMS": manifest(
            wheel_line(),
            wheel_line(name=other),
        ),
    }

    with pytest.raises(ReleaseDownloadError, match="More than one"):
        download_release_package(
            TAG,
            VERSION,
            str(tmp_path / "QuickFile.whl"),
            url_base=BASE,
            open_url=FakeOpener(routes_with_two),
        )


def test_an_oversized_package_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(release_download, "MAX_ASSET_BYTES", 4)

    with pytest.raises(ReleaseDownloadError, match="too large"):
        download_release_package(
            TAG,
            VERSION,
            str(tmp_path / "QuickFile.whl"),
            url_base=BASE,
            open_url=FakeOpener(routes()),
        )

    assert list(tmp_path.iterdir()) == []


def test_a_manifest_error_is_reported(tmp_path):
    def opener(request, timeout=None):
        raise urllib.error.URLError("offline")

    with pytest.raises(ReleaseDownloadError, match="Cannot read the checksum manifest"):
        download_release_package(
            TAG,
            VERSION,
            str(tmp_path / "QuickFile.whl"),
            url_base=BASE,
            open_url=opener,
        )


def test_a_missing_asset_download_is_reported(tmp_path):
    routes_without_asset = {f"{BASE}/{TAG}/SHA256SUMS": manifest(wheel_line())}

    with pytest.raises(ReleaseDownloadError, match="Cannot download"):
        download_release_package(
            TAG,
            VERSION,
            str(tmp_path / "QuickFile.whl"),
            url_base=BASE,
            open_url=FakeOpener(routes_without_asset),
        )


def test_the_checksum_manifest_is_parsed():
    entries = parse_checksum_manifest(
        f"{'a' * 64}  one.zip\n{'b' * 64} *two.whl\n"
    )

    assert entries == {"one.zip": "a" * 64, "two.whl": "b" * 64}


@pytest.mark.parametrize(
    "content",
    [
        "not-a-hash  file.zip\n",
        f"{'a' * 64}  \n",
        f"{'a' * 64}  ../file.zip\n",
        f"{'a' * 64}  dir/file.zip\n",
        f"{'a' * 64}  file.zip\n{'b' * 64}  file.zip\n",
        f"{'a' * 64} file.zip extra\n",
    ],
)
def test_a_broken_checksum_manifest_is_rejected(content):
    with pytest.raises(ValueError):
        parse_checksum_manifest(content)


def test_the_application_asset_is_the_universal_wheel():
    entries = {
        "plugin-1.0.0.zip": "a" * 64,
        WHEEL: WHEEL_DIGEST,
    }

    assert application_asset_name(entries, VERSION) == WHEEL


def test_the_wheel_version_must_match_exactly():
    entries = {"QuickFile-0.21.74-py3-none-any.whl": "a" * 64}

    with pytest.raises(ReleaseDownloadError, match="No application package"):
        application_asset_name(entries, VERSION)


ARCHIVE_LINUX = "QuickFile-0.21.75-linux-x86_64.tar.gz"
ARCHIVE_WINDOWS = "QuickFile-0.21.75-windows-x86_64.zip"
ARCHIVE_MACOS = "QuickFile-0.21.75-macos-aarch64.tar.gz"


def test_the_binary_archive_is_selected_for_each_platform():
    entries = {
        ARCHIVE_LINUX: "a" * 64,
        ARCHIVE_WINDOWS: "b" * 64,
        ARCHIVE_MACOS: "c" * 64,
    }

    assert (
        application_archive_name(
            entries, VERSION, system="Linux", machine="x86_64"
        )
        == ARCHIVE_LINUX
    )
    assert (
        application_archive_name(
            entries, VERSION, system="Windows", machine="AMD64"
        )
        == ARCHIVE_WINDOWS
    )
    assert (
        application_archive_name(
            entries, VERSION, system="Darwin", machine="arm64"
        )
        == ARCHIVE_MACOS
    )


def test_a_missing_binary_archive_for_the_platform_is_an_error():
    entries = {ARCHIVE_LINUX: "a" * 64}

    with pytest.raises(ReleaseDownloadError, match="No application archive"):
        application_archive_name(
            entries, VERSION, system="Windows", machine="AMD64"
        )


def test_a_binary_archive_is_downloaded_and_verified(tmp_path):
    payload = b"archive content"
    digest = hashlib.sha256(payload).hexdigest()
    destination = tmp_path / ARCHIVE_LINUX
    opener = FakeOpener(
        {
            f"{BASE}/{TAG}/SHA256SUMS": manifest(
                f"{digest}  {ARCHIVE_LINUX}"
            ),
            f"{BASE}/{TAG}/{ARCHIVE_LINUX}": payload,
        }
    )

    result = download_binary_package(
        TAG,
        VERSION,
        str(destination),
        system="Linux",
        machine="x86_64",
        url_base=BASE,
        open_url=opener,
    )

    assert destination.read_bytes() == payload
    assert result.path == str(destination)
    assert result.asset_name == ARCHIVE_LINUX
    assert result.size == len(payload)
    assert result.sha256 == digest


def test_a_binary_archive_checksum_mismatch_removes_the_partial_file(
    tmp_path,
):
    destination = tmp_path / ARCHIVE_LINUX
    opener = FakeOpener(
        {
            f"{BASE}/{TAG}/SHA256SUMS": manifest(
                f"{'0' * 64}  {ARCHIVE_LINUX}"
            ),
            f"{BASE}/{TAG}/{ARCHIVE_LINUX}": b"archive content",
        }
    )

    with pytest.raises(ReleaseDownloadError, match="Checksum mismatch"):
        download_binary_package(
            TAG,
            VERSION,
            str(destination),
            system="Linux",
            machine="x86_64",
            url_base=BASE,
            open_url=opener,
        )

    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []

