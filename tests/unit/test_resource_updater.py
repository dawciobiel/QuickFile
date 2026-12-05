# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Resource updates are read from the release feed and verified before install."""

import hashlib
import io
import json
import zipfile

import pytest

from app.resource_installer import install, read_resource_versions
from app.resource_updater import (
    MAX_PACKAGE_BYTES,
    ResourceUpdate,
    ResourceUpdateError,
    download_and_install,
    find_updates,
    load_resource_index,
    resource_index_url,
)


def make_resource_zip(
    path,
    resource_id="icons",
    version="1.0.0",
    files=None,
):
    files = files if files is not None else {"cancel.svg": b"<svg/>"}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "metadata.json",
            json.dumps({"id": resource_id, "version": version}),
        )
        for name, content in files.items():
            archive.writestr(name, content)
    return path


def index_document(entries, schema_version=1):
    return json.dumps(
        {"schema_version": schema_version, "resources": entries}
    )


def entry(
    resource_id="icons",
    version="1.0.0",
    file=None,
    content=b"resource",
    sha256=None,
    size=None,
):
    return {
        "id": resource_id,
        "version": version,
        "file": file or f"{resource_id}-{version}.zip",
        "sha256": sha256 or hashlib.sha256(content).hexdigest(),
        "size": len(content) if size is None else size,
    }


class FakeResponse:
    def __init__(self, payload):
        self.stream = io.BytesIO(payload)
        self.closed = False

    def read(self, size=-1):
        return self.stream.read(size)

    def close(self):
        self.closed = True


def opener(payload):
    calls = []

    def open_url(request, timeout=None):
        calls.append((request, timeout))
        return FakeResponse(payload)

    return open_url, calls


def test_the_index_url_points_at_the_release_tag():
    assert resource_index_url("v0.22.0b1") == (
        "https://github.com/dawciobiel/QuickFile/releases/download/"
        "v0.22.0b1/resource-index.json"
    )


def test_a_valid_index_is_loaded():
    payload = index_document(
        [entry("icons", "1.1.0"), entry("images", "1.0.0")]
    ).encode()
    open_url, calls = opener(payload)

    entries = load_resource_index("v1", open_url=open_url)

    assert [(item.resource_id, item.version) for item in entries] == [
        ("icons", "1.1.0"),
        ("images", "1.0.0"),
    ]
    assert calls[0][0].full_url.endswith("/v1/resource-index.json")


def test_an_unsupported_schema_is_refused():
    open_url, _ = opener(index_document([], schema_version=2).encode())

    with pytest.raises(ResourceUpdateError, match="schema"):
        load_resource_index("v1", open_url=open_url)


def test_a_duplicate_resource_id_is_refused():
    open_url, _ = opener(
        index_document(
            [entry("icons", "1.0.0"), entry("icons", "1.1.0")]
        ).encode()
    )

    with pytest.raises(ResourceUpdateError, match="Duplicate resource"):
        load_resource_index("v1", open_url=open_url)


@pytest.mark.parametrize(
    "bad_entry, message",
    [
        (entry(file="nested/icons.zip"), "bare file name"),
        (entry(sha256="abc"), "sha256"),
        (entry(size=-1), "size"),
        (entry(version="1.0-beta"), "version"),
        (entry(resource_id="Icons!"), "id"),
    ],
)
def test_a_malformed_entry_invalidates_the_index(bad_entry, message):
    open_url, _ = opener(index_document([bad_entry]).encode())

    with pytest.raises(ResourceUpdateError, match=message):
        load_resource_index("v1", open_url=open_url)


def test_an_index_that_is_not_an_object_is_refused():
    open_url, _ = opener(b"[]")

    with pytest.raises(ResourceUpdateError, match="JSON object"):
        load_resource_index("v1", open_url=open_url)


def test_an_oversized_index_is_refused():
    open_url, _ = opener(b" " * (1024 * 1024))

    with pytest.raises(ResourceUpdateError, match="too large"):
        load_resource_index("v1", open_url=open_url)


def test_only_strictly_newer_installed_resources_are_updated():
    entries = load_resource_index(
        "v1",
        open_url=opener(
            index_document(
                [
                    entry("icons", "1.1.0"),
                    entry("images", "2.0.0"),
                    entry("sounds", "2.0.0"),
                ]
            ).encode()
        )[0],
    )

    updates = find_updates(
        entries, {"icons": "1.0.0", "images": "2.0.0"}, "v1"
    )

    assert [
        (item.resource_id, item.installed, item.available)
        for item in updates
    ] == [("icons", "1.0.0", "1.1.0")]


def test_updates_are_sorted_by_resource_id():
    entries = load_resource_index(
        "v1",
        open_url=opener(
            index_document(
                [entry("images", "2.0.0"), entry("icons", "2.0.0")]
            ).encode()
        )[0],
    )

    updates = find_updates(
        entries, {"icons": "1.0.0", "images": "1.0.0"}, "v1"
    )

    assert [item.resource_id for item in updates] == ["icons", "images"]


def test_installed_versions_come_from_metadata(tmp_path):
    install(
        make_resource_zip(
            tmp_path / "source.zip", "icons", "1.2.0"
        ),
        dest=tmp_path / "resources",
    )
    broken = tmp_path / "resources" / "broken"
    broken.mkdir()
    (broken / "metadata.json").write_text("{not json")

    assert read_resource_versions(tmp_path / "resources") == {
        "icons": "1.2.0"
    }


def test_a_verified_package_is_installed(tmp_path):
    content = make_resource_zip(tmp_path / "source.zip").read_bytes()
    document = entry(content=content)
    update = ResourceUpdate(
        resource_id=document["id"],
        installed="0.9.0",
        available=document["version"],
        file=document["file"],
        sha256=document["sha256"],
        size=document["size"],
        url="https://example.invalid/icons-1.0.0.zip",
    )
    open_url, _ = opener(content)

    result = download_and_install(
        update, dest=tmp_path / "resources", open_url=open_url
    )

    assert result.resource_id == "icons"
    assert result.version == "1.0.0"
    assert (
        tmp_path / "resources" / "icons" / "cancel.svg"
    ).is_file()


def test_a_checksum_mismatch_leaves_nothing_installed(tmp_path):
    content = make_resource_zip(tmp_path / "source.zip").read_bytes()
    update = ResourceUpdate(
        "icons",
        "0.9.0",
        "1.0.0",
        "icons-1.0.0.zip",
        "0" * 64,
        len(content),
        "https://example.invalid/icons-1.0.0.zip",
    )
    open_url, _ = opener(content)

    with pytest.raises(ResourceUpdateError, match="Checksum"):
        download_and_install(
            update, dest=tmp_path / "resources", open_url=open_url
        )

    assert not (tmp_path / "resources" / "icons").exists()


def test_a_package_larger_than_declared_is_refused(tmp_path):
    content = make_resource_zip(tmp_path / "source.zip").read_bytes()
    update = ResourceUpdate(
        "icons",
        "0.9.0",
        "1.0.0",
        "icons-1.0.0.zip",
        hashlib.sha256(content).hexdigest(),
        10,
        "https://example.invalid/icons-1.0.0.zip",
    )
    open_url, _ = opener(content)

    with pytest.raises(ResourceUpdateError, match="declared size"):
        download_and_install(
            update, dest=tmp_path / "resources", open_url=open_url
        )


def test_a_package_that_does_not_match_the_feed_entry_is_refused(tmp_path):
    content = make_resource_zip(
        tmp_path / "source.zip", resource_id="icons"
    ).read_bytes()
    update = ResourceUpdate(
        "images",
        "0.9.0",
        "1.0.0",
        "images-1.0.0.zip",
        hashlib.sha256(content).hexdigest(),
        len(content),
        "https://example.invalid/images-1.0.0.zip",
    )
    open_url, _ = opener(content)

    with pytest.raises(ResourceUpdateError, match="images"):
        download_and_install(
            update, dest=tmp_path / "resources", open_url=open_url
        )

    assert not (tmp_path / "resources" / "icons").exists()


def test_an_oversized_declared_package_is_refused_before_downloading(tmp_path):
    update = ResourceUpdate(
        "icons",
        "0.9.0",
        "1.0.0",
        "icons-1.0.0.zip",
        "0" * 64,
        MAX_PACKAGE_BYTES + 1,
        "https://example.invalid/icons-1.0.0.zip",
    )
    open_url, calls = opener(b"")

    with pytest.raises(ResourceUpdateError, match="limit"):
        download_and_install(
            update, dest=tmp_path / "resources", open_url=open_url
        )

    assert calls == []
