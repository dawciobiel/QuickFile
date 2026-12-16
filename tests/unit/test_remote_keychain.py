# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The system keychain only caches the vault master password.

Losing the entry must never lose data: the vault file stays the source of
truth and the user can always type the master password again.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import sys
import types

import pytest

from app.remote import keychain as keychain_module
from app.remote.keychain import (
    DEFAULT_USE_SYSTEM_KEYCHAIN,
    MASTER_PASSWORD_ACCOUNT,
    SERVICE_NAME,
    SETTINGS_KEY,
    SystemKeychain,
    SystemKeychainError,
    VaultKeychain,
)


class FakeBackend:
    viable = True
    name = "Fake Keychain"

    def __init__(self, passwords=None):
        self.passwords = dict(passwords or {})
        self.get_error = None
        self.set_error = None
        self.delete_error = None

    def get_password(self, service, username):
        if self.get_error is not None:
            raise self.get_error
        return self.passwords.get((service, username))

    def set_password(self, service, username, password):
        if self.set_error is not None:
            raise self.set_error
        self.passwords[(service, username)] = password

    def delete_password(self, service, username):
        if self.delete_error is not None:
            raise self.delete_error
        try:
            del self.passwords[(service, username)]
        except KeyError as error:
            raise KeyError("no such entry") from error


class FakeSettingsManager:
    def __init__(self, enabled=DEFAULT_USE_SYSTEM_KEYCHAIN):
        self.settings = {SETTINGS_KEY: enabled}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


def test_the_keychain_round_trips_the_master_password():
    backend = FakeBackend()
    keychain = SystemKeychain(backend)

    assert keychain.available() is True
    assert keychain.backend_label() == "Fake Keychain"
    keychain.set_master_password("master-secret")

    assert backend.passwords == {
        (SERVICE_NAME, MASTER_PASSWORD_ACCOUNT): "master-secret"
    }
    assert keychain.get_master_password() == "master-secret"
    assert keychain.delete_master_password() is True
    assert keychain.get_master_password() is None


def test_a_missing_entry_is_not_an_error():
    keychain = SystemKeychain(FakeBackend())

    assert keychain.get_master_password() is None
    assert keychain.delete_master_password() is False


def test_an_unavailable_backend_is_reported():
    backend = FakeBackend()
    backend.viable = False
    keychain = SystemKeychain(backend)

    assert keychain.available() is False
    with pytest.raises(SystemKeychainError, match="not available"):
        keychain.get_master_password()


def test_a_failing_backend_probe_is_reported():
    class BrokenBackend(FakeBackend):
        @property
        def viable(self):
            raise RuntimeError("D-Bus is not running")

    keychain = SystemKeychain(BrokenBackend())

    assert keychain.available() is False
    with pytest.raises(SystemKeychainError, match="D-Bus is not running"):
        keychain.set_master_password("master-secret")


def test_read_and_write_errors_are_wrapped_and_never_leak_the_password():
    backend = FakeBackend()
    keychain = SystemKeychain(backend)

    backend.set_error = RuntimeError("locked collection")
    with pytest.raises(SystemKeychainError, match="locked collection"):
        keychain.set_master_password("master-secret")

    backend.get_error = RuntimeError("locked collection")
    with pytest.raises(SystemKeychainError) as error:
        keychain.get_master_password()
    assert "master-secret" not in str(error.value)


@pytest.mark.parametrize(
    "platform,module_name,class_name",
    [
        ("win32", "keyring.backends.Windows", "WinVaultKeyring"),
        ("darwin", "keyring.backends.macOS", "Keyring"),
        ("linux", "keyring.backends.SecretService", "Keyring"),
    ],
)
def test_the_backend_matches_the_platform(
    monkeypatch, platform, module_name, class_name
):
    fake_module = types.ModuleType(module_name)
    setattr(fake_module, class_name, FakeBackend)
    monkeypatch.setitem(sys.modules, module_name, fake_module)
    monkeypatch.setattr(keychain_module.sys, "platform", platform)

    backend = SystemKeychain()._get_backend()

    assert isinstance(backend, FakeBackend)


def test_the_policy_ignores_the_keychain_when_the_setting_is_off():
    backend = FakeBackend()
    policy = VaultKeychain(FakeSettingsManager(enabled=False), SystemKeychain(backend))

    assert policy.enabled is False
    assert policy.remember("master-secret") is False
    assert policy.recall() is None
    assert backend.passwords == {}


def test_the_policy_remembers_and_recalls_when_enabled():
    backend = FakeBackend()
    policy = VaultKeychain(FakeSettingsManager(enabled=True), SystemKeychain(backend))

    assert policy.enabled is True
    assert policy.remember("master-secret") is True
    assert policy.recall() == "master-secret"
    assert policy.forget() is True
    assert policy.recall() is None


def test_forgetting_works_even_after_the_setting_was_disabled():
    backend = FakeBackend(
        {(SERVICE_NAME, MASTER_PASSWORD_ACCOUNT): "master-secret"}
    )
    policy = VaultKeychain(FakeSettingsManager(enabled=False), SystemKeychain(backend))

    assert policy.recall() is None
    assert policy.forget() is True
    assert backend.passwords == {}


def test_backend_failures_are_swallowed_by_the_policy():
    backend = FakeBackend()
    backend.set_error = RuntimeError("no session")
    backend.get_error = RuntimeError("no session")
    policy = VaultKeychain(FakeSettingsManager(enabled=True), SystemKeychain(backend))

    assert policy.remember("master-secret") is False
    assert policy.recall() is None


def test_the_settings_handler_forgets_the_keychain_when_it_is_disabled():
    from app.settings_handler import SettingsHandler

    class FakeBrowser:
        def __init__(self):
            self.remote_keychain = VaultKeychain(
                FakeSettingsManager(enabled=True), SystemKeychain(FakeBackend())
            )
            self.remote_keychain.remember("master-secret")

    class FakeWindow:
        def __init__(self):
            self.folder_browser = FakeBrowser()
            self.vault_auto_lock = None

    window = FakeWindow()
    settings = FakeSettingsManager(enabled=True)
    handler = SettingsHandler(window, settings, None, None)

    handler.apply_general_settings(
        {"remote_vault_use_system_keychain": False}
    )

    assert window.folder_browser.remote_keychain.recall() is None
