# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Translation updates are read from the release feed and verified before install."""

import hashlib
import io
import json
import zipfile

import pytest

from app.translation_installer import install, read_translation_versions
from app.translation_updater import (
    MAX_PACKAGE_BYTES,
    TranslationUpdate,
    TranslationUpdateError,
    download_and_install,
    find_updates,
    load_translation_index,
    translation_index_url,
)


def make_translation_zip(
    path,
    translation_id="pl_PL",
    version="1.0.0",
    translations=None,
):
    translations = translations or {"Buttons.OK": "OK"}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "metadata.json",
            json.dumps({"id": translation_id, "version": version}),
        )
        archive.writestr(
            "translations.json", json.dumps(translations)
        )
    return path


def index_document(entries, schema_version=1):
    return json.dumps(
        {"schema_version": schema_version, "translations": entries}
    )


def entry(
    translation_id="pl_PL",
    version="1.0.0",
    file=None,
    content=b"translation",
    sha256=None,
    size=None,
):
    return {
        "id": translation_id,
        "version": version,
        "file": file or f"{translation_id}-{version}.zip",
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
    assert translation_index_url("v0.22.0b1") == (
        "https://github.com/dawciobiel/QuickFile/releases/download/"
        "v0.22.0b1/translation-index.json"
    )


def test_a_valid_index_is_loaded():
    payload = index_document(
        [entry("pl_PL", "1.1.0"), entry("de_DE", "1.0.0")]
    ).encode()
    open_url, calls = opener(payload)

    entries = load_translation_index("v1", open_url=open_url)

    assert [(item.translation_id, item.version) for item in entries] == [
        ("de_DE", "1.0.0"),
        ("pl_PL", "1.1.0"),
    ]
    assert calls[0][0].full_url.endswith("/v1/translation-index.json")


def test_an_unsupported_schema_is_refused():
    open_url, _ = opener(index_document([], schema_version=2).encode())

    with pytest.raises(TranslationUpdateError, match="schema"):
        load_translation_index("v1", open_url=open_url)


def test_a_duplicate_translation_id_is_refused():
    open_url, _ = opener(
        index_document(
            [entry("pl_PL", "1.0.0"), entry("pl_PL", "1.1.0")]
        ).encode()
    )

    with pytest.raises(TranslationUpdateError, match="Duplicate translation"):
        load_translation_index("v1", open_url=open_url)


@pytest.mark.parametrize(
    "bad_entry, message",
    [
        (entry(file="nested/pl_PL.zip"), "bare file name"),
        (entry(sha256="abc"), "sha256"),
        (entry(size=-1), "size"),
        (entry(version="1.0-beta"), "version"),
        (entry(translation_id="Polish"), "id"),
    ],
)
def test_a_malformed_entry_invalidates_the_index(bad_entry, message):
    open_url, _ = opener(index_document([bad_entry]).encode())

    with pytest.raises(TranslationUpdateError, match=message):
        load_translation_index("v1", open_url=open_url)


def test_an_index_that_is_not_an_object_is_refused():
    open_url, _ = opener(b"[]")

    with pytest.raises(TranslationUpdateError, match="JSON object"):
        load_translation_index("v1", open_url=open_url)


def test_an_oversized_index_is_refused():
    open_url, _ = opener(b" " * (1024 * 1024))

    with pytest.raises(TranslationUpdateError, match="too large"):
        load_translation_index("v1", open_url=open_url)


def test_only_strictly_newer_installed_translations_are_updated():
    entries = load_translation_index(
        "v1",
        open_url=opener(
            index_document(
                [
                    entry("de_DE", "1.0.0"),
                    entry("pl_PL", "1.1.0"),
                    entry("fr_FR", "2.0.0"),
                ]
            ).encode()
        )[0],
    )

    updates = find_updates(
        entries, {"pl_PL": "1.0.0", "de_DE": "1.0.0"}, "v1"
    )

    assert [
        (item.translation_id, item.installed, item.available)
        for item in updates
    ] == [("pl_PL", "1.0.0", "1.1.0")]


def test_updates_are_sorted_by_translation_id():
    entries = load_translation_index(
        "v1",
        open_url=opener(
            index_document(
                [entry("pl_PL", "2.0.0"), entry("de_DE", "2.0.0")]
            ).encode()
        )[0],
    )

    updates = find_updates(
        entries, {"pl_PL": "1.0.0", "de_DE": "1.0.0"}, "v1"
    )

    assert [item.translation_id for item in updates] == ["de_DE", "pl_PL"]


def test_installed_versions_come_from_metadata(tmp_path):
    install(
        make_translation_zip(
            tmp_path / "source.zip", "de_DE", "1.2.0"
        ),
        dest=tmp_path / "translations",
    )
    broken = tmp_path / "translations" / "broken"
    broken.mkdir()
    (broken / "metadata.json").write_text("{not json")

    assert read_translation_versions(tmp_path / "translations") == {
        "de_DE": "1.2.0"
    }


def test_a_verified_package_is_installed(tmp_path):
    content = make_translation_zip(tmp_path / "source.zip").read_bytes()
    document = entry(content=content)
    update = TranslationUpdate(
        translation_id=document["id"],
        installed="0.9.0",
        available=document["version"],
        file=document["file"],
        sha256=document["sha256"],
        size=document["size"],
        url="https://example.invalid/pl_PL-1.0.0.zip",
    )
    open_url, _ = opener(content)

    result = download_and_install(
        update, dest=tmp_path / "translations", open_url=open_url
    )

    assert result.translation_id == "pl_PL"
    assert result.version == "1.0.0"
    assert (
        tmp_path / "translations" / "pl_PL" / "translations.json"
    ).is_file()


def test_a_checksum_mismatch_leaves_nothing_installed(tmp_path):
    content = make_translation_zip(tmp_path / "source.zip").read_bytes()
    update = TranslationUpdate(
        "pl_PL",
        "0.9.0",
        "1.0.0",
        "pl_PL-1.0.0.zip",
        "0" * 64,
        len(content),
        "https://example.invalid/pl_PL-1.0.0.zip",
    )
    open_url, _ = opener(content)

    with pytest.raises(TranslationUpdateError, match="Checksum"):
        download_and_install(
            update, dest=tmp_path / "translations", open_url=open_url
        )

    assert not (tmp_path / "translations" / "pl_PL").exists()


def test_a_package_larger_than_declared_is_refused(tmp_path):
    content = make_translation_zip(tmp_path / "source.zip").read_bytes()
    update = TranslationUpdate(
        "pl_PL",
        "0.9.0",
        "1.0.0",
        "pl_PL-1.0.0.zip",
        hashlib.sha256(content).hexdigest(),
        10,
        "https://example.invalid/pl_PL-1.0.0.zip",
    )
    open_url, _ = opener(content)

    with pytest.raises(TranslationUpdateError, match="declared size"):
        download_and_install(
            update, dest=tmp_path / "translations", open_url=open_url
        )


def test_a_package_that_does_not_match_the_feed_entry_is_refused(tmp_path):
    content = make_translation_zip(
        tmp_path / "source.zip", translation_id="pl_PL"
    ).read_bytes()
    update = TranslationUpdate(
        "de_DE",
        "0.9.0",
        "1.0.0",
        "de_DE-1.0.0.zip",
        hashlib.sha256(content).hexdigest(),
        len(content),
        "https://example.invalid/de_DE-1.0.0.zip",
    )
    open_url, _ = opener(content)

    with pytest.raises(TranslationUpdateError, match="de_DE"):
        download_and_install(
            update, dest=tmp_path / "translations", open_url=open_url
        )

    assert not (tmp_path / "translations" / "pl_PL").exists()


def test_an_oversized_declared_package_is_refused_before_downloading(tmp_path):
    update = TranslationUpdate(
        "pl_PL",
        "0.9.0",
        "1.0.0",
        "pl_PL-1.0.0.zip",
        "0" * 64,
        MAX_PACKAGE_BYTES + 1,
        "https://example.invalid/pl_PL-1.0.0.zip",
    )
    open_url, calls = opener(b"")

    with pytest.raises(TranslationUpdateError, match="limit"):
        download_and_install(
            update, dest=tmp_path / "translations", open_url=open_url
        )

    assert calls == []
