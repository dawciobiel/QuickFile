# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""QuickFile-owned FTPS certificate trust store.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import base64
import hashlib
import os
import stat

import pytest

from app.remote.known_certificates import (
    KnownCertificatesError,
    certificate_fingerprint,
    certificate_host_name,
    list_trusted_certificates,
    quickfile_known_certificates_path,
    remove_trusted_certificate,
    save_trusted_certificate,
    trusted_certificate,
)


def _fingerprint(text):
    digest = base64.b64encode(hashlib.sha256(text).digest()).decode("ascii")
    return "SHA256:" + digest.rstrip("=")


def test_default_path_follows_the_home_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    assert quickfile_known_certificates_path() == str(
        tmp_path / ".config" / "QuickFile" / "known_certificates"
    )


def test_host_name_and_fingerprint_helpers():
    assert certificate_host_name("example.com", 21) == "example.com"
    assert certificate_host_name("example.com", "21") == "example.com"
    assert certificate_host_name("example.com", 2121) == (
        "example.com:2121"
    )
    assert certificate_host_name("::1", 990) == "[::1]:990"
    assert certificate_host_name("[::1]", 990) == "[::1]:990"
    assert certificate_fingerprint(b"certificate der") == _fingerprint(
        b"certificate der"
    )
    assert certificate_fingerprint(b"") == ""


def test_listing_parses_entries_and_skips_comments_and_malformed_lines(
    tmp_path,
):
    path = tmp_path / "known_certificates"
    first = _fingerprint(b"first")
    second = _fingerprint(b"second")
    path.write_text(
        "# a comment\n"
        "\n"
        "not a certificate line\n"
        f"first.example:2121 {first}\n"
        f"[second.example]:990 {second}\n"
        "invalid.example not-a-fingerprint\n",
        encoding="utf-8",
    )

    entries = list_trusted_certificates(str(path))

    assert len(entries) == 2
    assert entries[0].host == "first.example:2121"
    assert entries[0].fingerprint == first
    assert entries[1].host == "[second.example]:990"
    assert entries[1].fingerprint == second


def test_missing_file_lists_no_entries(tmp_path):
    assert list_trusted_certificates(str(tmp_path / "missing")) == []
    assert trusted_certificate("example.com", str(tmp_path / "missing")) is (
        None
    )


def test_unreadable_certificates_file_raises_known_certificates_error(
    tmp_path, monkeypatch
):
    path = tmp_path / "known_certificates"
    path.write_text("content", encoding="utf-8")
    original_open = open

    def failing_open(file, *args, **kwargs):
        if os.fspath(file) == str(path):
            raise PermissionError("denied")
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", failing_open)
    with pytest.raises(KnownCertificatesError):
        list_trusted_certificates(str(path))


def test_saving_replaces_the_host_entry_and_writes_owner_only(tmp_path):
    path = tmp_path / "nested" / "known_certificates"
    old_first = _fingerprint(b"old first")
    new_first = _fingerprint(b"new first")
    second = _fingerprint(b"second")
    save_trusted_certificate("first.example", old_first, str(path))
    save_trusted_certificate("second.example", second, str(path))

    save_trusted_certificate("first.example", new_first, str(path))

    entries = list_trusted_certificates(str(path))
    assert [(entry.host, entry.fingerprint) for entry in entries] == [
        ("first.example", new_first),
        ("second.example", second),
    ]
    assert trusted_certificate("first.example", str(path)) == new_first
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_removing_an_entry_updates_the_file(tmp_path):
    path = tmp_path / "known_certificates"
    first = _fingerprint(b"first")
    second = _fingerprint(b"second")
    save_trusted_certificate("first.example", first, str(path))
    save_trusted_certificate("second.example", second, str(path))
    entry = list_trusted_certificates(str(path))[0]

    assert remove_trusted_certificate(entry, str(path)) is True

    entries = list_trusted_certificates(str(path))
    assert [(entry.host, entry.fingerprint) for entry in entries] == [
        ("second.example", second)
    ]
    assert trusted_certificate("first.example", str(path)) is None
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert remove_trusted_certificate(entry, str(path)) is False
    assert remove_trusted_certificate(entry, str(tmp_path / "missing")) is (
        False
    )


def test_removing_the_last_entry_leaves_a_secure_empty_file(tmp_path):
    path = tmp_path / "known_certificates"
    save_trusted_certificate(
        "only.example", _fingerprint(b"only"), str(path)
    )
    entry = list_trusted_certificates(str(path))[0]

    assert remove_trusted_certificate(entry, str(path)) is True
    assert path.read_text(encoding="utf-8") == ""
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_failed_certificates_rewrite_keeps_the_original_file(
    tmp_path, monkeypatch
):
    path = tmp_path / "known_certificates"
    fingerprint = _fingerprint(b"original")
    save_trusted_certificate("host.example", fingerprint, str(path))
    content = path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        "app.remote.known_certificates.os.replace",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("disk full")),
    )

    with pytest.raises(KnownCertificatesError):
        save_trusted_certificate(
            "host.example", _fingerprint(b"changed"), str(path)
        )

    assert path.read_text(encoding="utf-8") == content
    assert [
        name
        for name in os.listdir(tmp_path)
        if name.startswith(".known_certificates.")
    ] == []


def test_non_utf8_certificates_file_raises_known_certificates_error(tmp_path):
    path = tmp_path / "known_certificates"
    path.write_bytes(b"\xff\xfe not utf-8\n")

    with pytest.raises(KnownCertificatesError):
        list_trusted_certificates(str(path))
    with pytest.raises(KnownCertificatesError):
        save_trusted_certificate(
            "host.example", _fingerprint(b"key"), str(path)
        )
