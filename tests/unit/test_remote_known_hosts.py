# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""QuickFile-owned known_hosts parsing, removal and atomic writing.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import base64
import hashlib
import os
import stat

import pytest

from app.remote.known_hosts import (
    KnownHostEntry,
    KnownHostsError,
    key_fingerprint,
    known_host_name,
    list_known_host_entries,
    quickfile_known_hosts_path,
    remove_known_host_entry,
    save_host_keys,
    system_known_hosts_path,
)


def _blob(text):
    return base64.b64encode(text).decode("ascii")


def _fingerprint(text):
    digest = base64.b64encode(hashlib.sha256(text).digest()).decode("ascii")
    return "SHA256:" + digest.rstrip("=")


def test_default_paths_follow_the_home_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    assert quickfile_known_hosts_path() == str(
        tmp_path / ".config" / "QuickFile" / "known_hosts"
    )
    assert system_known_hosts_path() == str(
        tmp_path / ".ssh" / "known_hosts"
    )


def test_known_host_name_and_fingerprint_helpers():
    assert known_host_name("example.com", 22) == "example.com"
    assert known_host_name("example.com", "22") == "example.com"
    assert known_host_name("example.com", 2222) == "[example.com]:2222"
    blob = _blob(b"key bytes")
    assert key_fingerprint(blob) == _fingerprint(b"key bytes")
    assert key_fingerprint("not base64!!!") == ""


def test_listing_parses_entries_and_skips_comments_and_malformed_lines(
    tmp_path,
):
    path = tmp_path / "known_hosts"
    first_blob = _blob(b"first-key")
    second_blob = _blob(b"second-key")
    third_blob = _blob(b"revoked-key")
    path.write_text(
        "# a comment\n"
        "\n"
        "not a known_hosts line\n"
        f"[server.example]:2222 ssh-ed25519 {first_blob} work laptop\n"
        f"|1|hashed= ssh-rsa {second_blob}\n"
        f"@revoked [bad.example]:22 ssh-ed25519 {third_blob}\n",
        encoding="utf-8",
    )

    entries = list_known_host_entries(str(path))

    assert len(entries) == 3
    assert entries[0].host == "[server.example]:2222"
    assert entries[0].key_type == "ssh-ed25519"
    assert entries[0].key_data == first_blob
    assert entries[0].fingerprint == _fingerprint(b"first-key")
    assert entries[0].comment == "work laptop"
    assert entries[0].marker == ""
    assert entries[1].host == "|1|hashed="
    assert entries[1].comment == ""
    assert entries[2].marker == "@revoked"
    assert entries[2].fingerprint == _fingerprint(b"revoked-key")


def test_missing_file_lists_no_entries(tmp_path):
    assert list_known_host_entries(str(tmp_path / "missing")) == []


def test_unreadable_known_hosts_file_raises_known_hosts_error(
    tmp_path, monkeypatch
):
    path = tmp_path / "known_hosts"
    path.write_text("content", encoding="utf-8")
    original_open = open

    def failing_open(file, *args, **kwargs):
        if os.fspath(file) == str(path):
            raise PermissionError("denied")
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", failing_open)
    with pytest.raises(KnownHostsError):
        list_known_host_entries(str(path))


def test_removing_one_entry_keeps_comments_and_other_keys(tmp_path):
    path = tmp_path / "known_hosts"
    old_blob = _blob(b"old-key")
    other_blob = _blob(b"other-key")
    content = (
        "# keep this comment\n"
        f"[host]:22 ssh-ed25519 {old_blob} old\n"
        f"[host]:22 ssh-rsa {other_blob} other\n"
    )
    path.write_text(content, encoding="utf-8")
    entry = list_known_host_entries(str(path))[0]

    assert remove_known_host_entry(entry, str(path)) is True

    expected = (
        "# keep this comment\n"
        f"[host]:22 ssh-rsa {other_blob} other\n"
    )
    assert path.read_text(encoding="utf-8") == expected
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert remove_known_host_entry(entry, str(path)) is False
    assert path.read_text(encoding="utf-8") == expected
    assert remove_known_host_entry(entry, str(tmp_path / "missing")) is False


def test_removing_the_last_entry_leaves_a_secure_empty_file(tmp_path):
    path = tmp_path / "known_hosts"
    path.write_text(
        f"[host]:22 ssh-ed25519 {_blob(b'only-key')}\n", encoding="utf-8"
    )
    entry = list_known_host_entries(str(path))[0]

    assert remove_known_host_entry(entry, str(path)) is True
    assert path.read_text(encoding="utf-8") == ""
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_failed_known_hosts_rewrite_keeps_the_original_file(tmp_path, monkeypatch):
    path = tmp_path / "known_hosts"
    content = f"[host]:22 ssh-ed25519 {_blob(b'key')}\n"
    path.write_text(content, encoding="utf-8")
    entry = list_known_host_entries(str(path))[0]
    monkeypatch.setattr(
        "app.remote.known_hosts.os.replace",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("disk full")),
    )

    with pytest.raises(KnownHostsError):
        remove_known_host_entry(entry, str(path))

    assert path.read_text(encoding="utf-8") == content
    assert [
        name for name in os.listdir(tmp_path) if name.startswith(".known_hosts.")
    ] == []


def test_save_host_keys_writes_with_owner_only_permissions(tmp_path):
    path = tmp_path / "nested" / "known_hosts"

    class FakeHostKeys:
        def save(self, target):
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("[host]:22 ssh-ed25519 AAAA\n")

    save_host_keys(FakeHostKeys(), str(path))

    assert path.read_text(encoding="utf-8") == "[host]:22 ssh-ed25519 AAAA\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_failed_save_host_keys_cleans_up_the_temporary_file(tmp_path):
    path = tmp_path / "nested" / "known_hosts"

    class BrokenHostKeys:
        def save(self, target):
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("partial")
            raise OSError("cannot write")

    with pytest.raises(KnownHostsError):
        save_host_keys(BrokenHostKeys(), str(path))

    assert not path.exists()
    assert [
        name
        for name in os.listdir(path.parent)
        if name.startswith(".known_hosts.")
    ] == []


def test_non_utf8_known_hosts_file_raises_known_hosts_error(tmp_path):
    path = tmp_path / "known_hosts"
    path.write_bytes(b"\xff\xfe not utf-8\n")
    entry = KnownHostEntry("host", "ssh-ed25519", _blob(b"key"))

    with pytest.raises(KnownHostsError):
        list_known_host_entries(str(path))
    with pytest.raises(KnownHostsError):
        remove_known_host_entry(entry, str(path))
