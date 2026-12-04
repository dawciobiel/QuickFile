# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Theme updates are read from the release feed and verified before install."""

import hashlib
import io
import json
import zipfile

import pytest

from app.theme_installer import install, read_theme_versions
from app.theme_updater import (
    MAX_PACKAGE_BYTES,
    ThemeUpdate,
    ThemeUpdateError,
    download_and_install,
    find_updates,
    load_theme_index,
    theme_index_url,
)


def make_theme_zip(
    path,
    theme_id="dark",
    version="1.0.0",
    palette=None,
    style="QWidget { color: @@foreground@@; }",
):
    palette = palette or {"foreground": "#fff"}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "metadata.json",
            json.dumps({"id": theme_id, "version": version}),
        )
        archive.writestr("palette.json", json.dumps(palette))
        archive.writestr("style.qss", style)
    return path


def index_document(entries, schema_version=1):
    return json.dumps({"schema_version": schema_version, "themes": entries})


def entry(
    theme_id="dark",
    version="1.0.0",
    file=None,
    content=b"theme",
    sha256=None,
    size=None,
):
    return {
        "id": theme_id,
        "version": version,
        "file": file or f"{theme_id}-{version}.zip",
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
    assert theme_index_url("v0.22.0b1") == (
        "https://github.com/dawciobiel/QuickFile/releases/download/"
        "v0.22.0b1/theme-index.json"
    )


def test_a_valid_index_is_loaded():
    payload = index_document(
        [entry("dark", "1.1.0"), entry("light", "1.0.0")]
    ).encode()
    open_url, calls = opener(payload)

    entries = load_theme_index("v1", open_url=open_url)

    assert [(item.theme_id, item.version) for item in entries] == [
        ("dark", "1.1.0"),
        ("light", "1.0.0"),
    ]
    assert calls[0][0].full_url.endswith("/v1/theme-index.json")


def test_an_unsupported_schema_is_refused():
    open_url, _ = opener(index_document([], schema_version=2).encode())

    with pytest.raises(ThemeUpdateError, match="schema"):
        load_theme_index("v1", open_url=open_url)


def test_a_duplicate_theme_id_is_refused():
    open_url, _ = opener(
        index_document([entry("dark", "1.0.0"), entry("dark", "1.1.0")]).encode()
    )

    with pytest.raises(ThemeUpdateError, match="Duplicate theme"):
        load_theme_index("v1", open_url=open_url)


@pytest.mark.parametrize(
    "bad_entry, message",
    [
        (entry(file="nested/dark.zip"), "bare file name"),
        (entry(sha256="abc"), "sha256"),
        (entry(size=-1), "size"),
        (entry(version="1.0-beta"), "version"),
        (entry(theme_id="Dark"), "id"),
    ],
)
def test_a_malformed_entry_invalidates_the_index(bad_entry, message):
    open_url, _ = opener(index_document([bad_entry]).encode())

    with pytest.raises(ThemeUpdateError, match=message):
        load_theme_index("v1", open_url=open_url)


def test_an_index_that_is_not_an_object_is_refused():
    open_url, _ = opener(b"[]")

    with pytest.raises(ThemeUpdateError, match="JSON object"):
        load_theme_index("v1", open_url=open_url)


def test_an_oversized_index_is_refused():
    open_url, _ = opener(b" " * (1024 * 1024))

    with pytest.raises(ThemeUpdateError, match="too large"):
        load_theme_index("v1", open_url=open_url)


def test_only_strictly_newer_installed_themes_are_updated():
    entries = load_theme_index(
        "v1",
        open_url=opener(
            index_document(
                [
                    entry("light", "1.0.0"),
                    entry("dark", "1.1.0"),
                    entry("nord", "2.0.0"),
                ]
            ).encode()
        )[0],
    )

    updates = find_updates(entries, {"dark": "1.0.0", "light": "1.0.0"}, "v1")

    assert [(item.theme_id, item.installed, item.available) for item in updates] == [
        ("dark", "1.0.0", "1.1.0")
    ]


def test_updates_are_sorted_by_theme_id():
    entries = load_theme_index(
        "v1",
        open_url=opener(
            index_document(
                [entry("zeta", "2.0.0"), entry("alpha", "2.0.0")]
            ).encode()
        )[0],
    )

    updates = find_updates(entries, {"zeta": "1.0.0", "alpha": "1.0.0"}, "v1")

    assert [item.theme_id for item in updates] == ["alpha", "zeta"]


def test_installed_versions_come_from_metadata(tmp_path):
    install(make_theme_zip(tmp_path / "nord.zip", "nord", "1.2.0"), dest=tmp_path / "themes")
    broken = tmp_path / "themes" / "broken"
    broken.mkdir()
    (broken / "metadata.json").write_text("{not json")

    assert read_theme_versions(tmp_path / "themes") == {"nord": "1.2.0"}


def test_a_verified_package_is_installed(tmp_path):
    content = make_theme_zip(tmp_path / "source.zip").read_bytes()
    document = entry(content=content)
    update = ThemeUpdate(
        theme_id=document["id"],
        installed="0.9.0",
        available=document["version"],
        file=document["file"],
        sha256=document["sha256"],
        size=document["size"],
        url="https://example.invalid/dark-1.0.0.zip",
    )
    open_url, _ = opener(content)

    result = download_and_install(
        update, dest=tmp_path / "themes", open_url=open_url
    )

    assert result.theme_id == "dark"
    assert result.version == "1.0.0"
    assert (tmp_path / "themes" / "dark" / "palette.json").is_file()


def test_a_checksum_mismatch_leaves_nothing_installed(tmp_path):
    content = make_theme_zip(tmp_path / "source.zip").read_bytes()
    update = ThemeUpdate(
        "dark", "0.9.0", "1.0.0", "dark-1.0.0.zip", "0" * 64, len(content),
        "https://example.invalid/dark-1.0.0.zip",
    )
    open_url, _ = opener(content)

    with pytest.raises(ThemeUpdateError, match="Checksum"):
        download_and_install(update, dest=tmp_path / "themes", open_url=open_url)

    assert not (tmp_path / "themes" / "dark").exists()


def test_a_package_larger_than_declared_is_refused(tmp_path):
    content = make_theme_zip(tmp_path / "source.zip").read_bytes()
    update = ThemeUpdate(
        "dark", "0.9.0", "1.0.0", "dark-1.0.0.zip",
        hashlib.sha256(content).hexdigest(), 10,
        "https://example.invalid/dark-1.0.0.zip",
    )
    open_url, _ = opener(content)

    with pytest.raises(ThemeUpdateError, match="declared size"):
        download_and_install(update, dest=tmp_path / "themes", open_url=open_url)


def test_a_package_that_does_not_match_the_feed_entry_is_refused(tmp_path):
    content = make_theme_zip(tmp_path / "source.zip", theme_id="dark").read_bytes()
    update = ThemeUpdate(
        "nord", "0.9.0", "1.0.0", "nord-1.0.0.zip",
        hashlib.sha256(content).hexdigest(), len(content),
        "https://example.invalid/nord-1.0.0.zip",
    )
    open_url, _ = opener(content)

    with pytest.raises(ThemeUpdateError, match="nord"):
        download_and_install(update, dest=tmp_path / "themes", open_url=open_url)

    assert not (tmp_path / "themes" / "dark").exists()


def test_an_oversized_declared_package_is_refused_before_downloading(tmp_path):
    update = ThemeUpdate(
        "dark", "0.9.0", "1.0.0", "dark-1.0.0.zip", "0" * 64,
        MAX_PACKAGE_BYTES + 1,
        "https://example.invalid/dark-1.0.0.zip",
    )
    open_url, calls = opener(b"")

    with pytest.raises(ThemeUpdateError, match="limit"):
        download_and_install(update, dest=tmp_path / "themes", open_url=open_url)

    assert calls == []
