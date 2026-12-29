# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The encrypted vault protects saved remote passwords.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import base64
import json
import os
import stat

import pytest

from app.remote.vault import (
    RemotePasswordVault,
    RemoteVaultError,
    RemoteVaultLocked,
)


def _vault(tmp_path):
    return RemotePasswordVault(str(tmp_path / "config" / "secrets.vault"))


def test_create_stores_a_password_and_never_writes_plaintext(tmp_path):
    vault = _vault(tmp_path)
    vault.create("master-secret")
    vault.set("ftp", "Work", "server-secret")

    stored = open(vault.path, encoding="utf-8").read()

    assert "server-secret" not in stored
    assert "master-secret" not in stored
    assert '"kdf": "scrypt"' in stored
    assert vault.get("ftp", "work") == "server-secret"


def test_locking_drops_the_key_and_unlock_reads_the_saved_password(tmp_path):
    vault = _vault(tmp_path)
    vault.create("master-secret")
    vault.set("ftp", "Work", "server-secret")
    vault.lock()

    assert vault.is_unlocked is False
    with pytest.raises(RemoteVaultLocked):
        vault.get("ftp", "Work")

    vault.unlock("master-secret")
    assert vault.get("ftp", "Work") == "server-secret"


def test_a_wrong_master_password_does_not_unlock_the_vault(tmp_path):
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    vault.create("master-secret")
    vault.set("ftp", "Work", "server-secret")
    vault.lock()

    with pytest.raises(RemoteVaultError, match="incorrect"):
        vault.unlock("wrong-password")

    assert vault.is_unlocked is False


def test_tampering_with_the_header_or_ciphertext_is_detected(tmp_path):
    vault = _vault(tmp_path)
    vault.create("master-secret")
    vault.set("ftp", "Work", "server-secret")
    path = vault.path
    envelope = json.loads(open(path, encoding="utf-8").read())

    tampered_salt = dict(envelope)
    tampered_salt["salt"] = base64.b64encode(b"\x00" * 16).decode("ascii")
    open(path, "w", encoding="utf-8").write(json.dumps(tampered_salt))
    with pytest.raises(RemoteVaultError):
        _vault(tmp_path).unlock("master-secret")

    tampered_ciphertext = dict(envelope)
    ciphertext = bytearray(base64.b64decode(envelope["ciphertext"]))
    ciphertext[0] ^= 0xFF
    tampered_ciphertext["ciphertext"] = base64.b64encode(bytes(ciphertext)).decode("ascii")
    open(path, "w", encoding="utf-8").write(json.dumps(tampered_ciphertext))
    with pytest.raises(RemoteVaultError):
        _vault(tmp_path).unlock("master-secret")

    weakened_kdf = dict(envelope)
    weakened_kdf["n"] = 2**12
    open(path, "w", encoding="utf-8").write(json.dumps(weakened_kdf))
    with pytest.raises(RemoteVaultError):
        _vault(tmp_path).unlock("master-secret")


def test_corrupted_or_missing_files_are_reported(tmp_path):
    path = tmp_path / "broken.vault"
    path.write_text("{not json", encoding="utf-8")
    vault = RemotePasswordVault(str(path))

    with pytest.raises(RemoteVaultError, match="read"):
        vault.unlock("master-secret")

    missing = RemotePasswordVault(str(tmp_path / "missing.vault"))
    with pytest.raises(RemoteVaultError, match="No password vault"):
        missing.unlock("master-secret")


def test_the_file_is_atomic_and_readable_only_by_its_owner(tmp_path):
    vault = _vault(tmp_path)
    vault.create("master-secret")
    vault.set("ftp", "Work", "server-secret")

    mode = stat.S_IMODE(os.stat(vault.path).st_mode)
    assert mode == 0o600
    leftovers = [
        name
        for name in os.listdir(os.path.dirname(vault.path))
        if name.endswith(".tmp")
    ]
    assert leftovers == []


def test_every_write_uses_a_fresh_nonce(tmp_path):
    vault = _vault(tmp_path)
    vault.create("master-secret")
    vault.set("ftp", "One", "a")
    first = json.loads(open(vault.path, encoding="utf-8").read())["nonce"]
    vault.set("ftp", "Two", "b")
    second = json.loads(open(vault.path, encoding="utf-8").read())["nonce"]

    assert first != second


def test_changing_the_master_password_keeps_the_saved_secrets(tmp_path):
    vault = _vault(tmp_path)
    vault.create("old-master")
    vault.set("ftp", "Work", "server-secret")

    vault.change_master_password("new-master")
    vault.lock()

    with pytest.raises(RemoteVaultError):
        vault.unlock("old-master")
    vault.unlock("new-master")
    assert vault.get("ftp", "Work") == "server-secret"


def test_delete_clear_and_destroy_remove_stored_secrets(tmp_path):
    vault = _vault(tmp_path)
    vault.create("master-secret")
    vault.set("ftp", "One", "a")
    vault.set("ftp", "Two", "b")

    assert vault.delete("ftp", "One") is True
    assert vault.delete("ftp", "One") is False
    assert vault.get("ftp", "Two") == "b"

    vault.clear()
    assert vault.get("ftp", "Two") is None

    vault.destroy()
    assert vault.exists() is False
    assert vault.is_unlocked is False


def test_creating_over_an_existing_vault_is_refused(tmp_path):
    vault = _vault(tmp_path)
    vault.create("master-secret")

    with pytest.raises(RemoteVaultError, match="already exists"):
        vault.create("other")


def test_list_entries_returns_profile_keys_without_passwords(tmp_path):
    vault = _vault(tmp_path)
    vault.create("master-secret")
    vault.set("ftp", "Work", "server-secret")
    vault.set("ftps", "Backup", "other-secret")

    assert vault.list_entries() == [("ftp", "work"), ("ftps", "backup")]


def test_plugin_secrets_have_their_own_namespace(tmp_path):
    vault = _vault(tmp_path)
    vault.create("master-secret")

    vault.set("gdrive", "Drive", "profile-secret")
    vault.set_plugin_secret("org.quickfile.google_drive", "client_secret", "client-secret")

    assert vault.get_plugin_secret("org.quickfile.google_drive", "client_secret") == "client-secret"
    assert vault.get_plugin_secret("org.quickfile.google_drive", "missing") is None
    assert vault.list_entries() == [("gdrive", "drive")]
    assert vault.get("gdrive", "Drive") == "profile-secret"

    vault.lock()
    with pytest.raises(RemoteVaultLocked):
        vault.get_plugin_secret("org.quickfile.google_drive", "client_secret")

    vault.unlock("master-secret")
    assert vault.delete_plugin_secret("org.quickfile.google_drive", "client_secret") is True
    assert vault.delete_plugin_secret("org.quickfile.google_drive", "client_secret") is False
    assert vault.get_plugin_secret("org.quickfile.google_drive", "client_secret") is None


def test_clear_and_change_master_password_keep_plugin_secrets_consistent(tmp_path):
    vault = _vault(tmp_path)
    vault.create("old-master")
    vault.set_plugin_secret("plugin", "secret", "value")

    vault.change_master_password("new-master")
    vault.lock()
    with pytest.raises(RemoteVaultError):
        vault.unlock("old-master")
    vault.unlock("new-master")
    assert vault.get_plugin_secret("plugin", "secret") == "value"

    vault.clear()
    assert vault.get_plugin_secret("plugin", "secret") is None


def test_vaults_from_before_plugin_secrets_still_open_and_upgrade(tmp_path):
    vault = _vault(tmp_path)
    vault.create("master-secret")
    vault.set("ftp", "Work", "server-secret")
    vault._payload.pop("plugin_secrets")
    vault._save_payload()
    vault.lock()

    legacy = _vault(tmp_path)
    legacy.unlock("master-secret")

    assert legacy.get("ftp", "Work") == "server-secret"
    assert legacy.get_plugin_secret("plugin", "secret") is None
    legacy.set_plugin_secret("plugin", "secret", "new-secret")
    legacy.lock()
    legacy.unlock("master-secret")
    assert legacy.get_plugin_secret("plugin", "secret") == "new-secret"
