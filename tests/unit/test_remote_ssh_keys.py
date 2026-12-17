# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Loading unencrypted and passphrase-protected SSH private keys.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import os

import paramiko
import pytest

from app.remote.ssh_keys import (
    PrivateKeyError,
    PrivateKeyPassphraseError,
    PrivateKeyPassphraseRequired,
    load_private_key,
    private_key_needs_passphrase,
)


@pytest.fixture(scope="module")
def key():
    return paramiko.RSAKey.generate(2048)


@pytest.fixture
def plain_key_path(tmp_path, key):
    path = tmp_path / "id_rsa"
    key.write_private_key_file(str(path))
    return path


@pytest.fixture
def encrypted_key_path(tmp_path, key):
    path = tmp_path / "id_rsa_encrypted"
    key.write_private_key_file(str(path), password="key-secret")
    return path


def test_unencrypted_key_loads_without_a_passphrase(plain_key_path, key):
    loaded = load_private_key(str(plain_key_path))

    assert loaded.get_base64() == key.get_base64()
    assert private_key_needs_passphrase(str(plain_key_path)) is False


def test_encrypted_key_requires_the_correct_passphrase(
    encrypted_key_path, key
):
    assert private_key_needs_passphrase(str(encrypted_key_path)) is True
    with pytest.raises(PrivateKeyPassphraseRequired):
        load_private_key(str(encrypted_key_path))
    with pytest.raises(PrivateKeyPassphraseError):
        load_private_key(str(encrypted_key_path), "wrong-secret")

    loaded = load_private_key(str(encrypted_key_path), "key-secret")
    assert loaded.get_base64() == key.get_base64()


def test_missing_or_invalid_key_is_reported_as_a_key_error(tmp_path):
    missing = tmp_path / "missing"
    with pytest.raises(PrivateKeyError):
        load_private_key(str(missing))
    with pytest.raises(PrivateKeyError):
        load_private_key("")

    invalid = tmp_path / "invalid"
    invalid.write_text("not a key", encoding="utf-8")
    with pytest.raises(PrivateKeyError):
        load_private_key(str(invalid))


def test_missing_or_invalid_key_does_not_require_a_passphrase(tmp_path):
    missing = tmp_path / "missing"
    invalid = tmp_path / "invalid"
    invalid.write_text("not a key", encoding="utf-8")

    assert private_key_needs_passphrase(str(missing)) is False
    assert private_key_needs_passphrase(str(invalid)) is False


def test_key_path_expands_the_home_directory(
    tmp_path, monkeypatch, plain_key_path, key
):
    monkeypatch.setenv("HOME", str(tmp_path))
    relative = os.path.relpath(str(plain_key_path), str(tmp_path))

    loaded = load_private_key(os.path.join("~", relative))

    assert loaded.get_base64() == key.get_base64()
