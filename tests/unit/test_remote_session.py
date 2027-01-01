# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The session manager keeps one provider per profile and drops dead links.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import pytest

from app.plugin_system.api import (
    Capability,
    RemoteAccountInfo,
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystem,
    RemoteFileSystemError,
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


class MemoryKeychain:
    """Records every interaction instead of touching the OS keychain."""

    def __init__(self, master_password=None):
        self.master_password = master_password
        self.remembered = []
        self.recall_calls = 0
        self.forget_calls = 0

    def remember(self, master_password):
        self.remembered.append(master_password)
        self.master_password = master_password
        return True

    def recall(self):
        self.recall_calls += 1
        return self.master_password

    def forget(self):
        self.forget_calls += 1
        self.master_password = None
        return True


def make_manager(fail=False, vault=None, keychain=None):
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    profile = store.save(
        RemoteProfile("Work", "ftp", "ftp.example.com", 21, "alice", "/pub")
    )
    plugin = FakePlugin(fail=fail)
    manager = RemoteSessionManager(
        FakePluginManager(plugin), store, vault, keychain=keychain
    )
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


def test_host_key_prompt_is_forwarded_to_new_and_open_sessions():
    manager, profile, _plugin = make_manager()

    def first_prompt(info):
        return True

    def second_prompt(info):
        return False

    manager.set_host_key_prompt(first_prompt)

    filesystem = manager.open(profile, "secret")
    assert filesystem._host_key_prompt is first_prompt

    manager.set_host_key_prompt(second_prompt)
    assert filesystem._host_key_prompt is second_prompt


def test_certificate_prompt_is_forwarded_to_new_and_open_sessions():
    manager, profile, _plugin = make_manager()

    def first_prompt(info):
        return True

    def second_prompt(info):
        return False

    manager.set_certificate_prompt(first_prompt)

    filesystem = manager.open(profile, "secret")
    assert filesystem._certificate_prompt is first_prompt

    manager.set_certificate_prompt(second_prompt)
    assert filesystem._certificate_prompt is second_prompt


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


def make_vault_manager(tmp_path, fail=False, keychain=None):
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    manager, profile, plugin = make_manager(
        fail=fail, vault=vault, keychain=keychain
    )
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


def test_creating_or_unlocking_the_vault_caches_the_master_password(tmp_path):
    keychain = MemoryKeychain()
    manager, _profile, _plugin, _vault = make_vault_manager(
        tmp_path, keychain=keychain
    )

    manager.create_vault("master-secret")
    assert keychain.master_password == "master-secret"

    manager.lock_vault()
    assert keychain.master_password is None

    manager.unlock_vault("master-secret")
    assert keychain.master_password == "master-secret"


def test_a_locked_vault_unlocks_from_the_keychain(tmp_path):
    keychain = MemoryKeychain("master-secret")
    manager, profile, _plugin, vault = make_vault_manager(
        tmp_path, keychain=keychain
    )
    manager.create_vault("master-secret")
    manager.remember_password(profile, "server-secret")
    vault.lock()

    assert manager.saved_password(profile) == "server-secret"
    assert keychain.recall_calls == 1
    assert vault.is_unlocked is True


def test_locking_the_vault_forgets_the_keychain_entry(tmp_path):
    keychain = MemoryKeychain()
    manager, profile, _plugin, _vault = make_vault_manager(
        tmp_path, keychain=keychain
    )
    manager.create_vault("master-secret")
    manager.remember_password(profile, "server-secret")

    manager.lock_vault()

    assert keychain.master_password is None
    with pytest.raises(RemoteVaultLocked):
        manager.saved_password(profile)


def test_locking_an_already_locked_vault_keeps_the_keychain_entry(
    tmp_path,
):
    keychain = MemoryKeychain("master-secret")
    manager, _profile, _plugin, vault = make_vault_manager(
        tmp_path, keychain=keychain
    )
    manager.create_vault("master-secret")
    vault.lock()

    manager.lock_vault()

    assert keychain.master_password == "master-secret"


def test_closing_every_session_keeps_the_keychain_for_the_next_launch(
    tmp_path,
):
    keychain = MemoryKeychain()
    manager, profile, _plugin, vault = make_vault_manager(
        tmp_path, keychain=keychain
    )
    manager.create_vault("master-secret")
    manager.remember_password(profile, "server-secret")
    manager.open(profile, "server-secret")

    manager.close_all()

    assert vault.is_unlocked is False
    assert keychain.master_password == "master-secret"


def test_a_stale_keychain_entry_is_removed_and_the_user_is_asked(
    tmp_path,
):
    keychain = MemoryKeychain()
    manager, profile, _plugin, vault = make_vault_manager(
        tmp_path, keychain=keychain
    )
    manager.create_vault("master-secret")
    manager.remember_password(profile, "server-secret")
    keychain.master_password = "wrong-master"
    vault.lock()

    with pytest.raises(RemoteVaultLocked):
        manager.saved_password(profile)

    assert keychain.master_password is None
    assert vault.is_unlocked is False


def test_an_explicit_master_password_is_cached_too(tmp_path):
    keychain = MemoryKeychain()
    manager, profile, _plugin, vault = make_vault_manager(
        tmp_path, keychain=keychain
    )
    manager.create_vault("master-secret")
    manager.remember_password(profile, "server-secret")
    keychain.master_password = None
    vault.lock()

    assert manager.saved_password(profile, "master-secret") == "server-secret"
    assert keychain.master_password == "master-secret"


def test_destroying_the_vault_forgets_the_keychain_entry(tmp_path):
    keychain = MemoryKeychain()
    manager, _profile, _plugin, _vault = make_vault_manager(
        tmp_path, keychain=keychain
    )
    manager.create_vault("master-secret")

    manager.destroy_vault()

    assert keychain.master_password is None
    assert keychain.forget_calls == 1


def test_changing_the_master_password_updates_the_keychain(tmp_path):
    keychain = MemoryKeychain()
    manager, _profile, _plugin, _vault = make_vault_manager(
        tmp_path, keychain=keychain
    )
    manager.create_vault("master-secret")

    manager.change_vault_master_password("new-master")

    assert keychain.master_password == "new-master"


class FakePluginSettingsManager(FakeSettingsManager):
    def __init__(self, plugin_settings=None):
        super().__init__()
        self.plugin_settings = dict(plugin_settings or {})

    def get_plugin_settings(self, plugin_id):
        return dict(self.plugin_settings.get(plugin_id, {}))

    def set_plugin_settings(self, plugin_id, options):
        self.plugin_settings[plugin_id] = dict(options)


class SchemePluginManager:
    def __init__(self, plugins):
        self.plugins = dict(plugins)

    def get_remote_filesystem_plugin(self, scheme):
        return self.plugins.get(scheme)


OAUTH_SCHEMA = {
    "client_id": {
        "type": "string",
        "title": "OAuth client ID",
        "default": "",
    },
    "client_secret": {
        "type": "string",
        "title": "OAuth client secret",
        "default": "",
        "secret": True,
    },
}


class OAuthFakePlugin:
    metadata = {
        "id": "org.example.oauth",
        "settings": {"schema": OAUTH_SCHEMA},
    }

    def __init__(self, auth_mode="oauth", credential="credential"):
        self.auth_mode = auth_mode
        self.credential = credential
        self.configured = []
        self.authorized = []
        self.created = []
        self.authorize_error = None

    def configure(self, options):
        self.configured.append(dict(options))

    def get_auth_mode(self, scheme):
        return self.auth_mode

    def authorize(self, profile, cancel_event=None):
        self.authorized.append((profile, cancel_event))
        if self.authorize_error is not None:
            raise self.authorize_error
        return self.credential

    def create_filesystem(self, profile, password):
        self.created.append((profile, password))
        return FakeFileSystem(profile, password)


def make_oauth_manager(tmp_path, plugin=None, plugin_settings=None):
    settings = FakePluginSettingsManager(plugin_settings)
    store = RemoteProfileStore(settings)
    profile = store.save(RemoteProfile("Drive", "gdrive", "", 0))
    plugin = plugin or OAuthFakePlugin()
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    manager = RemoteSessionManager(
        SchemePluginManager({"gdrive": plugin}),
        store,
        vault,
        settings_manager=settings,
    )
    return manager, profile, plugin, settings, vault


def test_plugin_configuration_reads_public_settings_and_vault_secret(tmp_path):
    manager, profile, plugin, _settings, _vault = make_oauth_manager(
        tmp_path,
        plugin_settings={
            "org.example.oauth": {
                "client_id": "public-id",
                "client_secret": "leaked-in-settings",
            }
        },
    )
    manager.remember_plugin_secret(
        "org.example.oauth", "client_secret", "vault-secret", "master-secret"
    )

    manager.open(profile, "credential")

    assert plugin.configured[-1] == {
        "client_id": "public-id",
        "client_secret": "vault-secret",
    }
    assert plugin.created[-1][1] == "credential"


def test_plugin_secrets_never_come_from_settings_or_a_locked_vault(tmp_path):
    settings_data = {
        "org.example.oauth": {
            "client_id": "public-id",
            "client_secret": "leaked-in-settings",
        }
    }
    manager, profile, plugin, _settings, vault = make_oauth_manager(
        tmp_path, plugin_settings=settings_data
    )

    manager.open(profile, "credential")
    assert plugin.configured[-1] == {"client_id": "public-id"}

    manager.remember_plugin_secret(
        "org.example.oauth", "client_secret", "vault-secret", "master-secret"
    )
    manager.lock_vault()
    manager.close("gdrive", profile.name)
    manager.open(profile, "credential")
    assert plugin.configured[-1] == {"client_id": "public-id"}
    assert vault.is_unlocked is False


def test_configured_plugin_applies_public_settings_and_vault_secret(
    tmp_path,
):
    manager, _profile, plugin, _settings, _vault = make_oauth_manager(
        tmp_path,
        plugin_settings={"org.example.oauth": {"client_id": "public-id"}},
    )
    manager.remember_plugin_secret(
        "org.example.oauth", "client_secret", "vault-secret", "master-secret"
    )

    configured = manager.configured_plugin("gdrive")

    assert configured is plugin
    assert plugin.configured[-1] == {
        "client_id": "public-id",
        "client_secret": "vault-secret",
    }


def test_configured_plugin_omits_vault_secret_when_locked(tmp_path):
    manager, _profile, plugin, _settings, _vault = make_oauth_manager(
        tmp_path,
        plugin_settings={"org.example.oauth": {"client_id": "public-id"}},
    )
    manager.remember_plugin_secret(
        "org.example.oauth", "client_secret", "vault-secret", "master-secret"
    )
    manager.lock_vault()

    manager.configured_plugin("gdrive")

    assert plugin.configured[-1] == {"client_id": "public-id"}


def test_plugin_configuration_tolerates_a_broken_settings_store(tmp_path):
    manager, profile, plugin, settings, _vault = make_oauth_manager(tmp_path)

    def broken(plugin_id):
        raise OSError("settings file unreadable")

    settings.get_plugin_settings = broken
    manager.open(profile, "credential")

    assert plugin.configured[-1] == {}


def test_scheme_capabilities_are_read_from_the_plugin(tmp_path):
    manager, _profile, _plugin, _settings, _vault = make_oauth_manager(tmp_path)

    assert manager.auth_mode("gdrive") == "oauth"
    assert manager.requires_oauth("gdrive") is True
    assert manager.plugin_secret_names("gdrive") == ["client_secret"]
    assert manager.auth_mode("ftp") == "password"
    assert manager.requires_oauth("ftp") is False
    assert manager.plugin_secret_names("ftp") == []


def test_a_password_plugin_reporting_bad_metadata_falls_back_gracefully(
    tmp_path,
):
    class BrokenPlugin:
        metadata = {"id": "broken", "settings": {"schema": {"bad": "field"}}}

        def configure(self, options):
            self.options = options

        def get_auth_mode(self, scheme):
            raise RuntimeError("boom")

        def create_filesystem(self, profile, password):
            return FakeFileSystem(profile, password)

    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    profile = store.save(RemoteProfile("Work", "ftp", "ftp.example.com", 21))
    manager = RemoteSessionManager(
        SchemePluginManager({"ftp": BrokenPlugin()}), store
    )

    assert manager.auth_mode("ftp") == "password"
    assert manager.plugin_secret_names("ftp") == []
    assert manager.open(profile, "secret")._password == "secret"


def test_authorize_returns_the_plugin_credential_and_forwards_cancel(
    tmp_path,
):
    manager, profile, plugin, _settings, _vault = make_oauth_manager(tmp_path)
    cancel_event = object()

    credential = manager.authorize(profile, cancel_event=cancel_event)

    assert credential == "credential"
    assert plugin.authorized[-1][0]["protocol"] == "gdrive"
    assert plugin.authorized[-1][1] is cancel_event


def test_authorize_errors_are_wrapped_in_a_remote_session_error(tmp_path):
    manager, profile, plugin, _settings, _vault = make_oauth_manager(tmp_path)
    plugin.authorize_error = RuntimeError("denied")

    with pytest.raises(RemoteSessionError, match="denied"):
        manager.authorize(profile)


def test_a_plugin_without_authorize_support_reports_it(tmp_path):
    class PasswordOnlyPlugin:
        def configure(self, options):
            pass

        def create_filesystem(self, profile, password):
            return FakeFileSystem(profile, password)

    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    profile = store.save(RemoteProfile("Drive", "gdrive", "", 0))
    manager = RemoteSessionManager(
        SchemePluginManager({"gdrive": PasswordOnlyPlugin()}), store
    )

    with pytest.raises(RemoteSessionError, match="does not support interactive"):
        manager.authorize(profile)


def test_plugin_secret_lifecycle_uses_the_encrypted_vault(tmp_path):
    manager, profile, _plugin, _settings, vault = make_oauth_manager(tmp_path)

    assert manager.vault_exists() is False
    assert manager.saved_plugin_secret("org.example.oauth", "client_secret") is None
    assert manager.forget_plugin_secret("org.example.oauth", "client_secret") is False

    manager.remember_plugin_secret(
        "org.example.oauth", "client_secret", "top-secret", "master-secret"
    )
    assert vault.is_unlocked is True
    assert manager.saved_plugin_secret(
        "org.example.oauth", "client_secret"
    ) == "top-secret"
    manager.open(profile, "credential")
    assert _plugin.configured[-1]["client_secret"] == "top-secret"

    manager.lock_vault()
    with pytest.raises(RemoteVaultLocked):
        manager.saved_plugin_secret("org.example.oauth", "client_secret")
    assert manager.forget_plugin_secret("org.example.oauth", "client_secret") is False

    assert manager.saved_plugin_secret(
        "org.example.oauth", "client_secret", "master-secret"
    ) == "top-secret"
    assert manager.forget_plugin_secret("org.example.oauth", "client_secret") is True
    assert manager.saved_plugin_secret("org.example.oauth", "client_secret") is None


class FakeOAuthFileSystem(RemoteFileSystem):
    def __init__(self, profile, password="", *, supported=True, plugin=None):
        super().__init__(profile, password)
        self.password = password
        self.supported = supported
        self.plugin = plugin
        self.closed = False
        self.revoked = False

    def _listdir(self, path):
        return []

    def capabilities(self):
        if not self.supported:
            return frozenset()
        return frozenset(
            {Capability.REMOTE_ACCOUNT_INFO, Capability.REMOTE_REVOKE}
        )

    def account_info(self):
        if self.plugin.account_error is not None:
            raise self.plugin.account_error
        return RemoteAccountInfo(
            display_name="Alice",
            email="alice@example.com",
            permission_id="user-1",
            storage_limit=1000,
            storage_usage=250,
            storage_usage_in_drive=200,
            storage_usage_in_drive_trash=10,
        )

    def revoke_authorization(self):
        if self.plugin.revoke_error is not None:
            raise self.plugin.revoke_error
        self.revoked = True

    def close(self):
        self.closed = True


class FakeOAuthPlugin:
    def __init__(self, supported=True):
        self.supported = supported
        self.providers = []
        self.account_error = None
        self.revoke_error = None

    def get_auth_mode(self, scheme):
        return "oauth" if scheme == "gdrive" else "password"

    def create_filesystem(self, profile, password):
        provider = FakeOAuthFileSystem(
            profile,
            password,
            supported=self.supported,
            plugin=self,
        )
        self.providers.append(provider)
        return provider


def make_account_manager(tmp_path, supported=True):
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    profile = store.save(
        RemoteProfile(
            "Drive", "gdrive", "", 0, shared_drive_id="drive-123"
        )
    )
    plugin = FakeOAuthPlugin(supported=supported)
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    manager = RemoteSessionManager(
        SchemePluginManager({"gdrive": plugin}), store, vault
    )
    return manager, profile, plugin, vault


def test_account_info_uses_a_temporary_provider_and_closes_it(tmp_path):
    manager, profile, plugin, _vault = make_account_manager(tmp_path)

    info = manager.account_info(profile, "credential-json")

    assert info.display_name == "Alice"
    assert info.email == "alice@example.com"
    assert info.storage_limit == 1000
    assert info.storage_usage == 250
    assert len(plugin.providers) == 1
    provider = plugin.providers[0]
    assert provider.password == "credential-json"
    assert provider.profile["shared_drive_id"] == "drive-123"
    assert provider.closed is True
    assert manager.has_session("gdrive", "Drive") is False


def test_account_info_closes_the_provider_after_an_error(tmp_path):
    manager, profile, plugin, _vault = make_account_manager(tmp_path)
    plugin.account_error = RemoteFileSystemError("quota unavailable")

    with pytest.raises(RemoteFileSystemError, match="quota unavailable"):
        manager.account_info(profile, "credential-json")

    assert plugin.providers[0].closed is True


def test_account_info_requires_a_credential(tmp_path):
    manager, profile, plugin, _vault = make_account_manager(tmp_path)

    with pytest.raises(RemoteSessionError, match="No saved authorization"):
        manager.account_info(profile, "")
    assert plugin.providers == []


def test_account_info_reports_unsupported_provider(tmp_path):
    manager, profile, plugin, _vault = make_account_manager(
        tmp_path, supported=False
    )

    with pytest.raises(RemoteSessionError, match="account information"):
        manager.account_info(profile, "credential-json")
    assert plugin.providers[0].closed is True


def test_removing_a_saved_credential_revokes_the_oauth_token(tmp_path):
    manager, profile, plugin, vault = make_account_manager(tmp_path)
    manager.remember_password(profile, "credential-json", "master-secret")

    result = manager.remove_saved_credential("gdrive", profile.name)

    assert result.removed is True
    assert result.revoked is True
    assert result.error == ""
    assert vault.get("gdrive", profile.name) is None
    assert len(plugin.providers) == 1
    assert plugin.providers[0].password == "credential-json"
    assert plugin.providers[0].revoked is True
    assert plugin.providers[0].closed is True


def test_removing_a_saved_credential_keeps_local_removal_when_revoke_fails(
    tmp_path,
):
    manager, profile, plugin, vault = make_account_manager(tmp_path)
    manager.remember_password(profile, "credential-json", "master-secret")
    plugin.revoke_error = RemoteFileSystemError("server unreachable")

    result = manager.remove_saved_credential("gdrive", profile.name)

    assert result.removed is True
    assert result.revoked is False
    assert result.error == "server unreachable"
    assert vault.get("gdrive", profile.name) is None
    assert plugin.providers[0].closed is True


def test_removing_an_unsupported_credential_does_not_report_revocation(
    tmp_path,
):
    manager, profile, plugin, vault = make_account_manager(
        tmp_path, supported=False
    )
    manager.remember_password(profile, "credential-json", "master-secret")

    result = manager.remove_saved_credential("gdrive", profile.name)

    assert result.removed is True
    assert result.revoked is False
    assert result.error == ""
    assert vault.get("gdrive", profile.name) is None
    assert plugin.providers[0].revoked is False


def test_destroying_an_unlocked_vault_revokes_stored_oauth_tokens(tmp_path):
    manager, profile, plugin, vault = make_account_manager(tmp_path)
    manager.remember_password(profile, "credential-json", "master-secret")

    manager.destroy_vault()

    assert vault.exists() is False
    assert len(plugin.providers) == 1
    assert plugin.providers[0].password == "credential-json"
    assert plugin.providers[0].revoked is True
    assert plugin.providers[0].closed is True


def test_session_listeners_are_notified_when_sessions_open_or_register():
    manager, profile, _plugin = make_manager()
    events = []
    manager.add_session_listener(
        lambda scheme, name: events.append((scheme, name))
    )

    filesystem = manager.open(profile, "secret")
    manager.open(profile, "secret")
    manager.register("gdrive", "Drive", filesystem)

    assert events == [("ftp", "Work"), ("gdrive", "Drive")]


def test_session_listener_is_registered_once_and_errors_are_isolated():
    manager, profile, _plugin = make_manager()
    events = []

    def broken_listener(scheme, name):
        raise RuntimeError("listener failed")

    def good_listener(scheme, name):
        events.append((scheme, name))

    manager.add_session_listener(broken_listener)
    manager.add_session_listener(good_listener)
    manager.add_session_listener(good_listener)

    filesystem = manager.open(profile, "secret")

    assert isinstance(filesystem, FakeFileSystem)
    assert events == [("ftp", "Work")]
