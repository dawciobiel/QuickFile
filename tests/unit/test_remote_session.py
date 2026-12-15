# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The session manager keeps one provider per profile and drops dead links.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import pytest

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystem,
)
from app.remote.profiles import RemoteProfile, RemoteProfileStore
from app.remote.session import RemoteSessionError, RemoteSessionManager
from app.remote.vault import (
    RemotePasswordVault,
    RemoteVaultError,
    RemoteVaultLocked,
)


class FakeSettingsManager:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


class FakeFileSystem(RemoteFileSystem):
    def __init__(self, profile, password="", fail=False):
        super().__init__(profile, password)
        self.password = password
        self.fail = fail
        self.closed = False

    def _listdir(self, path):
        if self.fail:
            raise RemoteAuthenticationError("bad password")
        return [RemoteEntry("file.txt", f"{path.rstrip('/')}/file.txt", False, 2)]

    def close(self):
        self.closed = True


class FakePlugin:
    def __init__(self, fail=False):
        self.fail = fail
        self.passwords = []

    def create_filesystem(self, profile, password):
        self.passwords.append(password)
        return FakeFileSystem(profile, password, fail=self.fail)


class FakePluginManager:
    def __init__(self, plugin):
        self.plugin = plugin

    def get_remote_filesystem_plugin(self, scheme):
        return self.plugin if scheme == "ftp" else None


def make_manager(fail=False, vault=None):
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    profile = store.save(
        RemoteProfile("Work", "ftp", "ftp.example.com", 21, "alice", "/pub")
    )
    plugin = FakePlugin(fail=fail)
    manager = RemoteSessionManager(FakePluginManager(plugin), store, vault)
    return manager, profile, plugin


def test_opening_a_profile_creates_one_provider_and_reuses_it():
    manager, profile, plugin = make_manager()

    first = manager.open(profile, "secret")
    second = manager.open(profile, "other")

    assert first is second
    assert manager.has_session("ftp", "work") is True
    assert plugin.passwords == ["secret"]


def test_listing_uses_the_open_provider():
    manager, profile, _plugin = make_manager()
    manager.open(profile, "secret")

    entries = manager.listdir("ftp", "Work", "/pub")

    assert [entry.name for entry in entries] == ["file.txt"]


def test_home_path_uses_the_profile_start_path():
    manager, profile, _plugin = make_manager()
    assert manager.home_path("ftp", profile.name) == "/pub"


def test_missing_plugin_is_reported():
    manager, profile, _plugin = make_manager()
    profile = RemoteProfile("Other", "sftp", "sftp.example.com", 22)

    with pytest.raises(RemoteSessionError):
        manager.open(profile, "secret")


def test_authentication_failure_closes_the_session_to_ask_again():
    manager, profile, _plugin = make_manager(fail=True)
    filesystem = manager.open(profile, "secret")

    with pytest.raises(RemoteAuthenticationError):
        manager.listdir("ftp", profile.name, "/")

    assert filesystem.closed is True
    assert manager.has_session("ftp", profile.name) is False


def test_close_all_closes_every_provider():
    manager, profile, _plugin = make_manager()
    filesystem = manager.open(profile, "secret")

    manager.close_all()

    assert filesystem.closed is True
    assert manager.has_session("ftp", profile.name) is False


def make_vault_manager(tmp_path, fail=False):
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    manager, profile, plugin = make_manager(fail=fail, vault=vault)
    return manager, profile, plugin, vault


def test_saved_password_is_none_without_a_vault(tmp_path):
    manager, profile, _plugin, _vault = make_vault_manager(tmp_path)

    assert manager.vault_exists() is False
    assert manager.saved_password(profile) is None


def test_remember_password_creates_the_vault_and_survives_a_lock(tmp_path):
    manager, profile, _plugin, vault = make_vault_manager(tmp_path)

    manager.remember_password(profile, "secret", "master-secret")
    assert vault.is_unlocked is True
    manager.lock_vault()

    with pytest.raises(RemoteVaultLocked):
        manager.saved_password(profile)

    assert manager.saved_password(profile, "master-secret") == "secret"


def test_remember_password_unlocks_an_existing_vault(tmp_path):
    manager, profile, _plugin, _vault = make_vault_manager(tmp_path)
    manager.remember_password(profile, "secret", "master-secret")
    manager.lock_vault()

    manager.remember_password(profile, "new-secret", "master-secret")

    assert manager.saved_password(profile) == "new-secret"


def test_creating_a_vault_requires_a_master_password(tmp_path):
    manager, profile, _plugin, _vault = make_vault_manager(tmp_path)

    with pytest.raises(RemoteVaultError, match="master password"):
        manager.remember_password(profile, "secret")


def test_wrong_master_password_keeps_the_vault_locked(tmp_path):
    manager, profile, _plugin, vault = make_vault_manager(tmp_path)
    manager.remember_password(profile, "secret", "master-secret")
    manager.lock_vault()

    with pytest.raises(RemoteVaultError):
        manager.saved_password(profile, "wrong")

    assert vault.is_unlocked is False


def test_forget_password_removes_the_stored_secret(tmp_path):
    manager, profile, _plugin, _vault = make_vault_manager(tmp_path)
    manager.remember_password(profile, "secret", "master-secret")

    assert manager.forget_password(profile) is True
    assert manager.saved_password(profile) is None
    assert manager.forget_password(profile) is False


def test_closing_every_session_locks_the_vault(tmp_path):
    manager, profile, _plugin, vault = make_vault_manager(tmp_path)
    manager.remember_password(profile, "secret", "master-secret")
    manager.open(profile, "secret")

    manager.close_all()

    assert vault.is_unlocked is False


def test_managing_the_vault_lists_changes_and_deletes_entries(tmp_path):
    manager, profile, _plugin, vault = make_vault_manager(tmp_path)

    manager.create_vault("master-secret")
    manager.remember_password(profile, "secret")
    assert manager.saved_password_entries() == [("ftp", "work")]

    manager.change_vault_master_password("new-master")
    manager.lock_vault()
    with pytest.raises(RemoteVaultError):
        manager.unlock_vault("master-secret")
    manager.unlock_vault("new-master")
    assert manager.remove_saved_password("ftp", "work") is True
    assert manager.saved_password_entries() == []

    manager.destroy_vault()
    assert vault.exists() is False
