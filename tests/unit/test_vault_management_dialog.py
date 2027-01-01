# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The vault management dialog creates, unlocks, edits and deletes the vault.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QMessageBox

from app.plugin_system.api import (
    Capability,
    RemoteFileSystem,
    RemoteFileSystemError,
)
from app.remote.profiles import RemoteProfile, RemoteProfileStore
from app.remote.session import RemoteSessionManager
from app.remote.vault import RemotePasswordVault, RemoteVaultError
from ui import vault_management_dialog
from ui.vault_management_dialog import VaultManagementDialog


@pytest.fixture
def manager(tmp_path):
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    return RemoteSessionManager(MagicMock(), MagicMock(), vault)


def _profile():
    return RemoteProfile("Work", "ftp", "ftp.example.com", 21)


def test_missing_vault_only_allows_creation(qtbot, manager):
    dialog = VaultManagementDialog(None, manager)
    qtbot.addWidget(dialog)

    assert dialog.create_button.isEnabled()
    assert not dialog.unlock_button.isEnabled()
    assert not dialog.change_button.isEnabled()
    assert not dialog.remove_button.isEnabled()
    assert not dialog.delete_button.isEnabled()
    assert dialog.entries_list.count() == 0


def test_creating_the_vault_unlocks_it_and_lists_saved_profiles(
    qtbot, manager, monkeypatch
):
    prompt = []
    monkeypatch.setattr(
        vault_management_dialog,
        "ask_master_password",
        lambda parent, creating=False, changing=False: (
            prompt.append((creating, changing)) or "master-secret"
        ),
    )
    dialog = VaultManagementDialog(None, manager)
    qtbot.addWidget(dialog)

    dialog.create_button.click()
    assert manager.vault_exists() is True
    assert manager.vault_unlocked() is True
    assert prompt == [(True, False)]
    assert not dialog.create_button.isEnabled()
    assert dialog.change_button.isEnabled()
    assert dialog.delete_button.isEnabled()

    manager.remember_password(_profile(), "server-secret")
    dialog._refresh()
    assert dialog.entries_list.count() == 1
    text = dialog.entries_list.item(0).text()
    assert text == "ftp://work"
    assert "server-secret" not in text


def test_unlocking_a_locked_vault_reports_a_wrong_master_password(
    qtbot, manager, monkeypatch
):
    manager.create_vault("master-secret")
    manager.remember_password(_profile(), "server-secret")
    manager.lock_vault()
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args)),
    )
    answers = iter(["wrong", "master-secret"])
    monkeypatch.setattr(
        vault_management_dialog,
        "ask_master_password",
        lambda parent, creating=False, changing=False: next(answers),
    )
    dialog = VaultManagementDialog(None, manager)
    qtbot.addWidget(dialog)

    assert dialog.unlock_button.isEnabled()
    dialog.unlock_button.click()
    assert warnings
    assert manager.vault_unlocked() is False
    assert dialog.entries_list.count() == 0

    dialog.unlock_button.click()
    assert manager.vault_unlocked() is True
    assert dialog.entries_list.count() == 1


def test_removing_a_selected_password_asks_and_deletes_it(
    qtbot, manager, monkeypatch
):
    manager.create_vault("master-secret")
    manager.remember_password(_profile(), "server-secret")
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes),
    )
    dialog = VaultManagementDialog(None, manager)
    qtbot.addWidget(dialog)
    dialog.entries_list.setCurrentRow(0)

    assert dialog.remove_button.isEnabled()
    dialog.remove_button.click()

    assert dialog.entries_list.count() == 0
    assert manager.saved_password(_profile()) is None

    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.No),
    )
    manager.remember_password(_profile(), "again")
    dialog._refresh()
    dialog.entries_list.setCurrentRow(0)
    dialog.remove_button.click()
    assert dialog.entries_list.count() == 1


def test_changing_the_master_password_rewraps_the_existing_secrets(
    qtbot, manager, monkeypatch
):
    manager.create_vault("old-master")
    manager.remember_password(_profile(), "server-secret")
    prompts = []
    monkeypatch.setattr(
        vault_management_dialog,
        "ask_master_password",
        lambda parent, creating=False, changing=False: (
            prompts.append((creating, changing)) or "new-master"
        ),
    )
    dialog = VaultManagementDialog(None, manager)
    qtbot.addWidget(dialog)

    dialog.change_button.click()

    assert prompts == [(False, True)]
    manager.lock_vault()
    with pytest.raises(RemoteVaultError):
        manager.unlock_vault("old-master")
    manager.unlock_vault("new-master")
    assert manager.saved_password(_profile()) == "server-secret"


def test_deleting_a_locked_vault_needs_confirmation_and_allows_a_fresh_start(
    qtbot, manager, monkeypatch
):
    manager.create_vault("master-secret")
    manager.lock_vault()
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.No),
    )
    dialog = VaultManagementDialog(None, manager)
    qtbot.addWidget(dialog)

    dialog.delete_button.click()
    assert manager.vault_exists() is True

    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes),
    )
    dialog.delete_button.click()
    assert manager.vault_exists() is False
    assert dialog.create_button.isEnabled()


class MemoryKeychain:
    def __init__(self, master_password):
        self.master_password = master_password

    def recall(self):
        return self.master_password

    def remember(self, master_password):
        self.master_password = master_password
        return True

    def forget(self):
        self.master_password = None
        return True


def test_the_unlock_button_uses_the_system_keychain(
    qtbot, tmp_path, monkeypatch
):
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    manager = RemoteSessionManager(
        MagicMock(),
        MagicMock(),
        vault,
        keychain=MemoryKeychain("master-secret"),
    )
    manager.create_vault("master-secret")
    manager.remember_password(_profile(), "server-secret")
    vault.lock()
    monkeypatch.setattr(
        vault_management_dialog,
        "ask_master_password",
        lambda *args, **kwargs: pytest.fail(
            "the keychain should unlock without a prompt"
        ),
    )
    dialog = VaultManagementDialog(None, manager)
    qtbot.addWidget(dialog)

    dialog.unlock_button.click()

    assert manager.vault_unlocked() is True
    assert dialog.entries_list.count() == 1


class FakeOAuthSettingsManager:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


class FakeOAuthProvider(RemoteFileSystem):
    def __init__(self, profile, password, plugin):
        super().__init__(profile, password)
        self.password = password
        self.plugin = plugin
        self.closed = False

    def _listdir(self, path):
        return []

    def capabilities(self):
        return frozenset({Capability.REMOTE_REVOKE})

    def revoke_authorization(self):
        if self.plugin.error is not None:
            raise self.plugin.error
        self.plugin.revoked.append(self.password)

    def close(self):
        self.closed = True


class FakeOAuthPlugin:
    def __init__(self):
        self.revoked = []
        self.providers = []
        self.error = None


class FakeOAuthPluginManager:
    def __init__(self, plugin):
        self.plugin = plugin

    def get_remote_filesystem_plugin(self, scheme):
        return self.plugin if scheme == "gdrive" else None


def _oauth_manager(tmp_path):
    settings = FakeOAuthSettingsManager()
    store = RemoteProfileStore(settings)
    profile = store.save(RemoteProfile("Drive", "gdrive", "", 0))
    plugin = FakeOAuthPlugin()
    plugin.create_filesystem = lambda profile, password: _record_provider(
        plugin, profile, password
    )
    # Google Drive is OAuth; the fake plugin advertises the same auth mode.
    plugin.get_auth_mode = lambda scheme: (
        "oauth" if scheme == "gdrive" else "password"
    )
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    manager = RemoteSessionManager(
        FakeOAuthPluginManager(plugin), store, vault
    )
    return manager, profile, plugin


def _record_provider(plugin, profile, password):
    provider = FakeOAuthProvider(profile, password, plugin)
    plugin.providers.append(provider)
    return provider


def test_removing_an_oauth_credential_revokes_its_token(
    qtbot, tmp_path, monkeypatch
):
    manager, profile, plugin = _oauth_manager(tmp_path)
    manager.create_vault("master-secret")
    manager.remember_password(profile, "credential-json")
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes),
    )
    dialog = VaultManagementDialog(None, manager)
    qtbot.addWidget(dialog)
    dialog.entries_list.setCurrentRow(0)

    dialog.remove_button.click()

    assert plugin.revoked == ["credential-json"]
    assert plugin.providers[0].closed is True
    assert manager.saved_password_entries() == []
    assert dialog.entries_list.count() == 0


def test_revocation_failure_still_removes_the_local_credential(
    qtbot, tmp_path, monkeypatch
):
    manager, profile, plugin = _oauth_manager(tmp_path)
    manager.create_vault("master-secret")
    manager.remember_password(profile, "credential-json")
    plugin.error = RemoteFileSystemError("revocation unavailable")
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes),
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args)),
    )
    dialog = VaultManagementDialog(None, manager)
    qtbot.addWidget(dialog)
    dialog.entries_list.setCurrentRow(0)

    dialog.remove_button.click()

    assert manager.saved_password_entries() == []
    assert dialog.entries_list.count() == 0
    assert len(warnings) == 1
    assert "revocation unavailable" in warnings[0][2]
    assert plugin.providers[0].closed is True
