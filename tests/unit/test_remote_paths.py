# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote paths never contain credentials and stay stable in tab settings.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import pytest

from app.remote.paths import (
    RemotePathError,
    build_remote_path,
    is_remote_path,
    normalize_remote_path,
    parse_remote_path,
    remote_parent,
)


@pytest.mark.parametrize(
    ("scheme", "path", "expected"),
    [
        ("ftp", "/", "ftp://server/"),
        ("ftp", "/pub/docs", "ftp://server/pub/docs"),
        ("ftps", "/", "ftps://server/"),
        ("sftp", "/home/user", "sftp://server/home/user"),
        ("gdrive", "/My Drive/report", "gdrive://server/My Drive/report"),
    ],
)
def test_remote_locations_round_trip(scheme, path, expected):
    built = build_remote_path(scheme, "server", path)
    assert built == expected
    assert str(parse_remote_path(built)) == expected


def test_remote_paths_do_not_contain_a_password():
    built = build_remote_path("ftp", "server", "/pub")
    parsed = parse_remote_path(built)
    assert parsed.profile == "server"
    assert "@" not in built
    assert parsed.path == "/pub"


@pytest.mark.parametrize("path", ["/tmp", "C:\\Users", "relative/path", "", None])
def test_local_paths_are_not_remote(path):
    assert is_remote_path(path) is False
    assert parse_remote_path(path) is None


def test_non_text_value_is_not_a_remote_path():
    assert is_remote_path(None) is False
    assert is_remote_path(123) is False
    assert is_remote_path(object()) is False


def test_unknown_scheme_is_rejected():
    assert is_remote_path("gopher://server/file") is False
    with pytest.raises(RemotePathError):
        build_remote_path("gopher", "server")


def test_remote_path_without_profile_is_rejected():
    with pytest.raises(RemotePathError):
        parse_remote_path("ftp:///pub")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/", "/"),
        ("", "/"),
        ("/pub/../etc", "/etc"),
        ("/../../etc", "/etc"),
        ("//pub///docs/./", "/pub/docs"),
    ],
)
def test_paths_are_normalized_without_escaping_the_root(raw, expected):
    assert normalize_remote_path(raw) == expected


def test_parent_stops_at_the_remote_root():
    assert remote_parent("/pub/docs") == "/pub"
    assert remote_parent("/pub") == "/"
    assert remote_parent("/") == "/"


def test_profile_names_are_encoded_in_the_url():
    built = build_remote_path("ftp", "my server", "/pub")
    assert built == "ftp://my%20server/pub"
    assert parse_remote_path(built).profile == "my server"
