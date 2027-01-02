# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The connection dialog saves addresses but returns keys separately.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import json

from PyQt6.QtWidgets import QDialog, QFileDialog, QMessageBox

from app.plugin_system.api import (
    Capability,
    RemoteAccountInfo,
    RemoteFileSystem,
    RemoteFileSystemError,
)
from app.remote.profiles import RemoteProfile, RemoteProfileStore, SETTINGS_KEY
from app.remote.session import RemoteSessionManager
from app.remote.vault import RemotePasswordVault
from app.translation_manager import translation_manager
from ui.remote_connection_dialog import RemoteConnectionDialog


class FakeSettingsManager:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


def make_dialog(qtbot, schemes=("ftp", "ftps"), **kwargs):
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    dialog = RemoteConnectionDialog(
        None, store, available_schemes=list(schemes), **kwargs
    )
    qtbot.addWidget(dialog)
    return dialog, settings, store


def _key_file(tmp_path):
    path = tmp_path / "id_ed25519"
    path.write_text("dummy key for dialog validation", encoding="utf-8")
    return path


def test_dialog_offers_only_the_loaded_protocols(qtbot):
    dialog, _settings, _store = make_dialog(qtbot)

    protocols = [
        dialog.protocol_combo.itemData(index)
        for index in range(dialog.protocol_combo.count())
    ]
    assert protocols == ["ftp", "ftps"]
    assert dialog.port_spin.value() == 21


def test_dialog_offers_sftp_and_switches_to_its_default_port(qtbot):
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    dialog = RemoteConnectionDialog(
        None,
        store,
        available_schemes=["ftp", "ftps", "sftp"],
    )
    qtbot.addWidget(dialog)

    protocols = [
        dialog.protocol_combo.itemData(index)
        for index in range(dialog.protocol_combo.count())
    ]
    assert protocols == ["ftp", "ftps", "sftp"]

    dialog.protocol_combo.setCurrentIndex(dialog.protocol_combo.findData("sftp"))
    assert dialog.port_spin.value() == 22

    dialog.name_edit.setText("Secure")
    dialog.host_edit.setText("sftp.example.com")
    dialog.username_edit.setText("alice")
    dialog._validate_and_accept()
    profile, _password = dialog.get_connection()
    assert profile.protocol == "sftp"
    assert profile.port == 22


def test_dialog_returns_a_profile_and_the_password_but_saves_no_secret(qtbot):
    dialog, settings, _store = make_dialog(qtbot)
    dialog.name_edit.setText("Work")
    dialog.host_edit.setText("ftp.example.com")
    dialog.username_edit.setText("alice")
    dialog.start_path_edit.setText("/pub")
    dialog.password_edit.setText("secret")

    dialog._validate_and_accept()

    profile, password = dialog.get_connection()
    assert profile.name == "Work"
    assert profile.protocol == "ftp"
    assert password == "secret"
    stored = json.dumps(settings.settings[SETTINGS_KEY]).lower()
    assert "password" not in stored
    assert "secret" not in stored


def test_dialog_refuses_an_incomplete_profile(qtbot, monkeypatch):
    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning", staticmethod(lambda *args, **kwargs: warnings.append(args))
    )
    dialog, _settings, _store = make_dialog(qtbot)
    dialog.name_edit.setText("Work")
    dialog.host_edit.setText("")

    dialog._validate_and_accept()

    assert dialog.get_connection() is None
    assert warnings


def test_dialog_loads_a_saved_profile_without_its_password(qtbot):
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    store.save(RemoteProfile("Work", "ftp", "ftp.example.com", 2121, "alice", "/pub"))
    dialog = RemoteConnectionDialog(None, store, available_schemes=["ftp"])
    qtbot.addWidget(dialog)

    dialog.profile_combo.setCurrentIndex(dialog.profile_combo.findData("Work"))

    assert dialog.name_edit.text() == "Work"
    assert dialog.host_edit.text() == "ftp.example.com"
    assert dialog.port_spin.value() == 2121
    assert dialog.username_edit.text() == "alice"
    assert dialog.start_path_edit.text() == "/pub"
    assert dialog.password_edit.text() == ""


def test_remembering_the_password_is_opt_in_and_resets_for_saved_profiles(qtbot):
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    store.save(RemoteProfile("Work", "ftp", "ftp.example.com", 21))
    dialog = RemoteConnectionDialog(None, store, available_schemes=["ftp"])
    qtbot.addWidget(dialog)

    assert dialog.remembers_password() is False

    dialog.remember_checkbox.setChecked(True)
    assert dialog.remembers_password() is True

    dialog.profile_combo.setCurrentIndex(dialog.profile_combo.findData("Work"))
    assert dialog.remembers_password() is False


def test_private_key_row_is_only_shown_for_sftp(qtbot):
    dialog, _settings, _store = make_dialog(
        qtbot, schemes=("ftp", "ftps", "sftp")
    )

    assert dialog._form.isRowVisible(dialog._private_key_row) is False
    assert dialog.password_label.text() == translation_manager.translate(
        "RemoteConnectionDialog", "Password:"
    )

    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("sftp")
    )
    assert dialog._form.isRowVisible(dialog._private_key_row) is True
    assert dialog.port_spin.value() == 22

    dialog.private_key_edit.setText("~/.ssh/id_ed25519")
    assert dialog.password_label.text() == translation_manager.translate(
        "RemoteConnectionDialog", "Key passphrase:"
    )
    assert dialog.remember_checkbox.text() == translation_manager.translate(
        "RemoteConnectionDialog",
        "Remember passphrase in the encrypted vault",
    )

    dialog.private_key_edit.clear()
    assert dialog.password_label.text() == translation_manager.translate(
        "RemoteConnectionDialog", "Password:"
    )
    assert dialog.remember_checkbox.text() == translation_manager.translate(
        "RemoteConnectionDialog",
        "Remember password in the encrypted vault",
    )

    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("ftp")
    )
    assert dialog._form.isRowVisible(dialog._private_key_row) is False


def test_sftp_key_profile_saves_only_the_key_path(qtbot, tmp_path):
    key_path = _key_file(tmp_path)
    dialog, settings, store = make_dialog(qtbot, schemes=("ftp", "sftp"))
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("sftp")
    )
    dialog.name_edit.setText("Secure")
    dialog.host_edit.setText("sftp.example.com")
    dialog.username_edit.setText("alice")
    dialog.private_key_edit.setText(str(key_path))
    dialog.password_edit.setText("key-passphrase")
    dialog.remember_checkbox.setChecked(True)

    dialog._validate_and_accept()

    profile, credential = dialog.get_connection()
    assert profile.protocol == "sftp"
    assert profile.private_key == str(key_path)
    assert credential == "key-passphrase"
    assert dialog.remembers_password() is True
    assert store.get("Secure").private_key == str(key_path)
    stored = json.dumps(settings.settings[SETTINGS_KEY]).lower()
    assert "key-passphrase" not in stored
    assert "password" not in stored


def test_dialog_loads_a_saved_sftp_key_profile_without_its_passphrase(
    qtbot, tmp_path
):
    key_path = _key_file(tmp_path)
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    store.save(
        RemoteProfile(
            "Secure",
            "sftp",
            "sftp.example.com",
            22,
            "alice",
            "/",
            str(key_path),
        )
    )
    dialog = RemoteConnectionDialog(None, store, available_schemes=["sftp"])
    qtbot.addWidget(dialog)

    dialog.profile_combo.setCurrentIndex(
        dialog.profile_combo.findData("Secure")
    )

    assert dialog.private_key_edit.text() == str(key_path)
    assert dialog.password_label.text() == translation_manager.translate(
        "RemoteConnectionDialog", "Key passphrase:"
    )
    assert dialog.password_edit.text() == ""
    assert dialog.remembers_password() is False


def test_browse_button_fills_the_private_key_path(
    qtbot, tmp_path, monkeypatch
):
    key_path = _key_file(tmp_path)
    dialog, _settings, _store = make_dialog(qtbot, schemes=("sftp",))
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        staticmethod(lambda *args, **kwargs: (str(key_path), "")),
    )

    dialog.browse_key_button.click()

    assert dialog.private_key_edit.text() == str(key_path)


def test_dialog_rejects_a_missing_private_key_file(
    qtbot, tmp_path, monkeypatch
):
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args)),
    )
    dialog, _settings, store = make_dialog(qtbot, schemes=("sftp",))
    dialog.name_edit.setText("Secure")
    dialog.host_edit.setText("sftp.example.com")
    dialog.private_key_edit.setText(str(tmp_path / "missing-key"))

    dialog._validate_and_accept()

    assert dialog.get_connection() is None
    assert warnings
    assert store.list_profiles() == []


def test_switching_a_key_sftp_profile_to_ftp_drops_the_private_key(qtbot):
    dialog, _settings, _store = make_dialog(qtbot, schemes=("ftp", "sftp"))
    dialog.name_edit.setText("Maybe")
    dialog.host_edit.setText("example.com")
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("sftp")
    )
    dialog.private_key_edit.setText("~/.ssh/id_ed25519")
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("ftp")
    )

    profile = dialog.build_profile()

    assert profile.protocol == "ftp"
    assert profile.private_key == ""
    assert profile.use_agent is False
    assert profile.use_ssh_config is False


def test_ssh_agent_and_config_rows_are_only_shown_for_sftp(qtbot):
    dialog, _settings, _store = make_dialog(
        qtbot, schemes=("ftp", "ftps", "sftp")
    )

    assert dialog._form.isRowVisible(dialog._ssh_config_row) is False
    assert dialog._form.isRowVisible(dialog._agent_row) is False

    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("sftp")
    )
    assert dialog._form.isRowVisible(dialog._ssh_config_row) is True
    assert dialog._form.isRowVisible(dialog._agent_row) is True


def test_agent_profile_hides_key_and_password_and_saves_the_flag(
    qtbot,
):
    dialog, settings, store = make_dialog(qtbot, schemes=("sftp",))
    dialog.name_edit.setText("Agent")
    dialog.host_edit.setText("sftp.example.com")
    dialog.username_edit.setText("alice")
    dialog.private_key_edit.setText("~/.ssh/id_ed25519")
    dialog.password_edit.setText("ignored-secret")
    dialog.remember_checkbox.setChecked(True)
    dialog.use_agent_checkbox.setChecked(True)

    assert dialog._form.isRowVisible(dialog._private_key_row) is False
    assert dialog._form.isRowVisible(dialog._password_row) is False
    assert dialog.remember_checkbox.isHidden() is True
    assert dialog.remember_checkbox.isChecked() is False
    assert dialog.remembers_password() is False

    dialog._validate_and_accept()

    profile, credential = dialog.get_connection()
    assert profile.use_agent is True
    assert profile.private_key == ""
    assert credential == ""
    stored = store.get("Agent")
    assert stored is not None
    assert stored.use_agent is True
    stored_json = json.dumps(settings.settings[SETTINGS_KEY]).lower()
    assert "ignored-secret" not in stored_json


def test_saved_sftp_profile_restores_agent_and_config_flags(qtbot):
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    store.save(
        RemoteProfile(
            "Configured",
            "sftp",
            "alias",
            22,
            "",
            "/",
            use_agent=True,
            use_ssh_config=True,
        )
    )
    dialog = RemoteConnectionDialog(None, store, available_schemes=["sftp"])
    qtbot.addWidget(dialog)

    dialog.profile_combo.setCurrentIndex(
        dialog.profile_combo.findData("Configured")
    )

    assert dialog.use_agent_checkbox.isChecked() is True
    assert dialog.ssh_config_checkbox.isChecked() is True
    assert dialog._form.isRowVisible(dialog._private_key_row) is False
    assert dialog._form.isRowVisible(dialog._password_row) is False
    assert dialog.password_edit.text() == ""


def test_ssh_config_identity_shows_the_passphrase_label(
    qtbot, monkeypatch, tmp_path
):
    monkeypatch.setenv("HOME", str(tmp_path))
    config_dir = tmp_path / ".ssh"
    config_dir.mkdir()
    key_path = _key_file(tmp_path)
    (config_dir / "config").write_text(
        f"Host alias\n    HostName sftp.example.com\n"
        f"    IdentityFile {key_path}\n",
        encoding="utf-8",
    )
    dialog, _settings, _store = make_dialog(qtbot, schemes=("sftp",))
    dialog.host_edit.setText("alias")

    assert dialog.password_label.text() == translation_manager.translate(
        "RemoteConnectionDialog", "Password:"
    )
    dialog.ssh_config_checkbox.setChecked(True)
    assert dialog.password_label.text() == translation_manager.translate(
        "RemoteConnectionDialog", "Key passphrase:"
    )

    dialog.private_key_edit.setText(str(key_path))
    dialog.ssh_config_checkbox.setChecked(False)
    assert dialog.password_label.text() == translation_manager.translate(
        "RemoteConnectionDialog", "Key passphrase:"
    )

    dialog.private_key_edit.clear()
    assert dialog.password_label.text() == translation_manager.translate(
        "RemoteConnectionDialog", "Password:"
    )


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


class AccountFileSystem(RemoteFileSystem):
    def __init__(self, plugin, profile, credential):
        super().__init__(profile, credential)
        self.plugin = plugin
        self.credential = credential
        self.closed = False

    def _listdir(self, path):
        return []

    def capabilities(self):
        return frozenset(
            {
                Capability.REMOTE_ACCOUNT_INFO,
                Capability.REMOTE_SHARED_DRIVES,
            }
        )

    def account_info(self):
        self.plugin.account_info_credentials.append(self.credential)
        if self.plugin.account_info_error is not None:
            raise self.plugin.account_info_error
        return self.plugin.account_info

    def close(self):
        self.closed = True
        self.plugin.closed_providers.append(self)


class OAuthPlugin:
    metadata = {
        "id": "org.example.drive",
        "settings": {"schema": OAUTH_SCHEMA},
    }

    def __init__(self):
        self.shared_drives = [{"id": "drive-team", "name": "Team Drive"}]
        self.shared_drive_credentials = []
        self.shared_drive_error = None
        self.account_info = RemoteAccountInfo(
            display_name="Alice Example",
            email="alice@example.com",
            permission_id="user-123",
            storage_limit=2 * 1024 ** 3,
            storage_usage=512 * 1024 ** 2,
            storage_usage_in_drive=400 * 1024 ** 2,
            storage_usage_in_drive_trash=112 * 1024 ** 2,
        )
        self.account_info_error = None
        self.account_info_credentials = []
        self.closed_providers = []

    def get_name(self):
        return "Google Drive"

    def get_auth_mode(self, scheme):
        return "oauth" if scheme == "gdrive" else "password"

    def create_filesystem(self, profile, credential):
        return AccountFileSystem(self, profile, credential)

    def list_shared_drives(self, credential):
        self.shared_drive_credentials.append(credential)
        if self.shared_drive_error is not None:
            raise self.shared_drive_error
        return list(self.shared_drives)


class PluginManager:
    def __init__(self, plugins):
        self.plugins = dict(plugins)

    def get_remote_filesystem_plugin(self, scheme):
        return self.plugins.get(scheme)


class PluginSettingsManager(FakeSettingsManager):
    def __init__(self, plugin_settings=None):
        super().__init__()
        self.plugin_settings = dict(plugin_settings or {})

    def get_plugin_settings(self, plugin_id):
        return dict(self.plugin_settings.get(plugin_id, {}))

    def set_plugin_settings(self, plugin_id, options):
        self.plugin_settings[plugin_id] = dict(options)


def _oauth_dialog(qtbot, tmp_path, plugin_settings=None):
    settings = PluginSettingsManager(plugin_settings)
    store = RemoteProfileStore(settings)
    plugin = OAuthPlugin()
    plugin_manager = PluginManager({"gdrive": plugin})
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    sessions = RemoteSessionManager(
        plugin_manager, store, vault, settings_manager=settings
    )
    dialog = RemoteConnectionDialog(
        None,
        store,
        available_schemes=["ftp", "gdrive"],
        settings_manager=settings,
        plugin_manager=plugin_manager,
        session_manager=sessions,
    )
    qtbot.addWidget(dialog)
    return dialog, settings, store, sessions, vault, plugin


def test_oauth_protocol_hides_server_fields_and_saves_no_credential(
    qtbot, tmp_path
):
    dialog, _settings, store, _sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )

    assert dialog._form.isRowVisible(dialog._host_row) is False
    assert dialog._form.isRowVisible(dialog._port_row) is False
    assert dialog._form.isRowVisible(dialog._username_row) is False
    assert dialog._form.isRowVisible(dialog._password_row) is False
    assert dialog.remember_checkbox.isHidden() is False
    assert dialog.plugin_settings_button.isHidden() is False
    assert dialog.remember_checkbox.text() == translation_manager.translate(
        "RemoteConnectionDialog",
        "Remember authorization in the encrypted vault",
    )

    dialog.name_edit.setText("Cloud")
    dialog.start_path_edit.setText("/Docs")
    dialog.remember_checkbox.setChecked(True)
    dialog._validate_and_accept()

    profile, credential = dialog.get_connection()
    assert profile.protocol == "gdrive"
    assert profile.host == ""
    assert profile.port == 0
    assert profile.username == ""
    assert profile.start_path == "/Docs"
    assert credential == ""
    assert dialog.remembers_password() is True
    assert store.get("Cloud").protocol == "gdrive"
    assert store.get("Cloud").host == ""


def test_switching_from_oauth_to_ftp_restores_the_default_port(qtbot, tmp_path):
    dialog, _settings, _store, _sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    assert dialog.port_spin.value() == 0

    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("ftp")
    )

    assert dialog.port_spin.value() == 21
    assert dialog._form.isRowVisible(dialog._host_row) is True
    assert dialog.plugin_settings_button.isHidden() is True


def test_plugin_settings_store_public_options_in_settings_and_secret_in_vault(
    qtbot, tmp_path, monkeypatch
):
    dialog, settings, _store, sessions, vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    captured = {}

    class FakeSettingsDialog:
        def __init__(self, parent, name, schema, options):
            captured["name"] = name
            captured["schema"] = schema
            captured["options"] = dict(options)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def get_options(self):
            return {
                "client_id": "public-id",
                "client_secret": "top-secret",
            }

    monkeypatch.setattr(
        "ui.remote_connection_dialog.PluginSettingsDialog",
        FakeSettingsDialog,
    )
    prompts = []

    def ask(parent, creating=False):
        prompts.append(creating)
        return "master-secret"

    monkeypatch.setattr(
        "ui.remote_connection_dialog.ask_master_password", ask
    )

    dialog._open_plugin_settings()

    plugin_id = "org.example.drive"
    assert captured["name"] == "Google Drive"
    assert captured["options"] == {"client_id": ""}
    assert settings.plugin_settings[plugin_id] == {
        "client_id": "public-id"
    }
    assert "top-secret" not in json.dumps(settings.plugin_settings)
    assert prompts == [True]
    assert vault.exists() is True
    assert sessions.vault_unlocked() is True
    assert sessions.saved_plugin_secret(
        plugin_id, "client_secret"
    ) == "top-secret"


def test_plugin_settings_loads_a_stored_secret_from_a_locked_vault(
    qtbot, tmp_path, monkeypatch
):
    dialog, settings, _store, sessions, vault, _plugin = _oauth_dialog(
        qtbot, tmp_path,
        plugin_settings={
            "org.example.drive": {"client_id": "public-id"}
        },
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    sessions.remember_plugin_secret(
        "org.example.drive",
        "client_secret",
        "saved-secret",
        "master-secret",
    )
    sessions.lock_vault()
    loaded = {}

    class FakeSettingsDialog:
        def __init__(self, parent, name, schema, options):
            loaded.update(options)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def get_options(self):
            return dict(loaded)

    monkeypatch.setattr(
        "ui.remote_connection_dialog.PluginSettingsDialog",
        FakeSettingsDialog,
    )
    monkeypatch.setattr(
        "ui.remote_connection_dialog.ask_master_password",
        lambda parent, creating=False: "master-secret",
    )

    dialog._open_plugin_settings()

    assert loaded == {
        "client_id": "public-id",
        "client_secret": "saved-secret",
    }
    assert settings.plugin_settings == {
        "org.example.drive": {"client_id": "public-id"}
    }


def test_cancelling_the_master_password_prompt_skips_plugin_settings(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, _store, sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    sessions.remember_plugin_secret(
        "org.example.drive",
        "client_secret",
        "saved-secret",
        "master-secret",
    )
    sessions.lock_vault()
    monkeypatch.setattr(
        "ui.remote_connection_dialog.ask_master_password",
        lambda parent, creating=False: None,
    )

    class UnexpectedDialog:
        def __init__(self, *args, **kwargs):
            raise AssertionError("plugin settings dialog should not open")

    monkeypatch.setattr(
        "ui.remote_connection_dialog.PluginSettingsDialog",
        UnexpectedDialog,
    )

    dialog._open_plugin_settings()


def test_clearing_a_plugin_secret_unlocks_a_locked_vault_first(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, _store, sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    sessions.remember_plugin_secret(
        "org.example.drive",
        "client_secret",
        "saved-secret",
        "master-secret",
    )
    sessions.lock_vault()
    monkeypatch.setattr(
        "ui.remote_connection_dialog.ask_master_password",
        lambda parent, creating=False: "master-secret",
    )

    assert (
        dialog._store_plugin_secrets(
            "org.example.drive", {"client_secret": ""}
        )
        is True
    )
    assert sessions.vault_unlocked() is True
    assert sessions.saved_plugin_secret(
        "org.example.drive", "client_secret"
    ) is None


def test_shared_drive_row_is_only_shown_for_gdrive_and_saved(
    qtbot, tmp_path
):
    dialog, _settings, store, _sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )

    assert dialog._form.isRowVisible(dialog._shared_drive_row) is False
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    assert dialog._form.isRowVisible(dialog._shared_drive_row) is True
    assert dialog.shared_drive_edit.placeholderText() == (
        translation_manager.translate(
            "RemoteConnectionDialog", "Leave empty for My Drive"
        )
    )

    dialog.name_edit.setText("Team")
    dialog.shared_drive_edit.setText(" drive-123 ")
    dialog._validate_and_accept()

    profile, _credential = dialog.get_connection()
    assert profile.protocol == "gdrive"
    assert profile.shared_drive_id == "drive-123"
    assert store.get("Team").shared_drive_id == "drive-123"


def test_switching_from_gdrive_to_ftp_drops_the_shared_drive_id(
    qtbot, tmp_path
):
    dialog, _settings, _store, _sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Cloud")
    dialog.shared_drive_edit.setText("drive-123")

    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("ftp")
    )
    assert dialog._form.isRowVisible(dialog._shared_drive_row) is False
    dialog.host_edit.setText("ftp.example.com")

    profile = dialog.build_profile()

    assert profile.protocol == "ftp"
    assert profile.shared_drive_id == ""


def test_saved_gdrive_profile_restores_the_shared_drive_id(
    qtbot, tmp_path
):
    settings = PluginSettingsManager()
    store = RemoteProfileStore(settings)
    store.save(
        RemoteProfile(
            "Team",
            "gdrive",
            "",
            0,
            shared_drive_id="drive-123",
        )
    )
    plugin = OAuthPlugin()
    plugin_manager = PluginManager({"gdrive": plugin})
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    sessions = RemoteSessionManager(
        plugin_manager, store, vault, settings_manager=settings
    )
    dialog = RemoteConnectionDialog(
        None,
        store,
        available_schemes=["ftp", "gdrive"],
        settings_manager=settings,
        plugin_manager=plugin_manager,
        session_manager=sessions,
    )
    qtbot.addWidget(dialog)

    dialog.profile_combo.setCurrentIndex(
        dialog.profile_combo.findData("Team")
    )

    assert dialog.shared_drive_edit.text() == "drive-123"
    assert dialog._form.isRowVisible(dialog._shared_drive_row) is True
    assert dialog.build_profile().shared_drive_id == "drive-123"


def test_load_shared_drives_button_is_only_shown_for_gdrive(
    qtbot, tmp_path
):
    dialog, _settings, _store, _sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )

    assert dialog.load_shared_drives_button.isHidden() is True
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    assert dialog.load_shared_drives_button.isHidden() is False
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("ftp")
    )
    assert dialog.load_shared_drives_button.isHidden() is True


def test_load_shared_drives_uses_saved_credential_and_applies_selection(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, store, sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    profile = store.save(RemoteProfile("Team", "gdrive", "", 0))
    sessions.remember_password(
        profile, "saved-credential", "master-secret"
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Team")
    monkeypatch.setattr(
        "ui.remote_connection_dialog.QInputDialog.getItem",
        lambda *args, **kwargs: ("Team Drive (drive-team)", True),
    )

    dialog._load_shared_drives()

    assert plugin.shared_drive_credentials == ["saved-credential"]
    assert dialog.shared_drive_edit.text() == "drive-team"

    dialog._validate_and_accept()
    saved_profile, credential = dialog.get_connection()
    assert saved_profile.shared_drive_id == "drive-team"
    assert credential == "saved-credential"


def test_load_shared_drives_authorizes_and_reuses_the_new_credential(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, _store, _sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Cloud")
    authorize_calls = []

    def fake_authorize(parent, sessions, profile):
        authorize_calls.append(
            (parent, sessions, profile.name, profile.protocol)
        )
        return "browser-credential"

    choices = [
        ("Team Drive (drive-team)", True),
        ("My Drive", True),
    ]
    monkeypatch.setattr(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        fake_authorize,
    )
    monkeypatch.setattr(
        "ui.remote_connection_dialog.QInputDialog.getItem",
        lambda *args, **kwargs: choices.pop(0),
    )

    dialog._load_shared_drives()
    assert dialog.shared_drive_edit.text() == "drive-team"
    assert len(authorize_calls) == 1
    assert authorize_calls[0][2:] == ("Cloud", "gdrive")
    assert plugin.shared_drive_credentials == ["browser-credential"]

    dialog._load_shared_drives()
    assert dialog.shared_drive_edit.text() == ""
    assert len(authorize_calls) == 1
    assert plugin.shared_drive_credentials == [
        "browser-credential",
        "browser-credential",
    ]

    dialog._validate_and_accept()
    profile, credential = dialog.get_connection()
    assert profile.shared_drive_id == ""
    assert credential == "browser-credential"


def test_load_shared_drives_cancelled_authorization_keeps_the_id(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, _store, _sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.shared_drive_edit.setText("manual-id")
    monkeypatch.setattr(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "ui.remote_connection_dialog.QInputDialog.getItem",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("selection dialog should not open")
        ),
    )

    dialog._load_shared_drives()

    assert plugin.shared_drive_credentials == []
    assert dialog.shared_drive_edit.text() == "manual-id"


def test_load_shared_drives_unlocks_the_vault_for_a_saved_credential(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, store, sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    profile = store.save(RemoteProfile("Team", "gdrive", "", 0))
    sessions.remember_password(
        profile, "saved-credential", "master-secret"
    )
    sessions.lock_vault()
    prompts = []

    def ask(parent, creating=False):
        prompts.append(creating)
        return "master-secret"

    monkeypatch.setattr(
        "ui.remote_connection_dialog.ask_master_password", ask
    )
    monkeypatch.setattr(
        "ui.remote_connection_dialog.QInputDialog.getItem",
        lambda *args, **kwargs: ("Team Drive (drive-team)", True),
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Team")

    dialog._load_shared_drives()

    assert prompts == [False]
    assert plugin.shared_drive_credentials == ["saved-credential"]
    assert dialog.shared_drive_edit.text() == "drive-team"


def test_load_shared_drives_cancelled_master_password_does_nothing(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, store, sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    profile = store.save(RemoteProfile("Team", "gdrive", "", 0))
    sessions.remember_password(
        profile, "saved-credential", "master-secret"
    )
    sessions.lock_vault()
    monkeypatch.setattr(
        "ui.remote_connection_dialog.ask_master_password",
        lambda parent, creating=False: None,
    )
    monkeypatch.setattr(
        "ui.remote_connection_dialog.QInputDialog.getItem",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("selection dialog should not open")
        ),
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Team")

    dialog._load_shared_drives()

    assert plugin.shared_drive_credentials == []
    assert dialog.shared_drive_edit.text() == ""


def test_load_shared_drives_reports_errors_and_keeps_the_id(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, store, sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    profile = store.save(RemoteProfile("Team", "gdrive", "", 0))
    sessions.remember_password(
        profile, "saved-credential", "master-secret"
    )
    plugin.shared_drive_error = RemoteFileSystemError("drives unavailable")
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args: warnings.append(args),
    )
    monkeypatch.setattr(
        "ui.remote_connection_dialog.QInputDialog.getItem",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("selection dialog should not open")
        ),
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Team")
    dialog.shared_drive_edit.setText("manual-id")

    dialog._load_shared_drives()

    assert len(warnings) == 1
    assert "drives unavailable" in warnings[0][2]
    assert dialog.shared_drive_edit.text() == "manual-id"


def test_account_info_button_is_only_shown_for_gdrive(qtbot, tmp_path):
    dialog, _settings, _store, _sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )

    assert dialog.account_info_button.isHidden() is True
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    assert dialog.account_info_button.isHidden() is False
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("ftp")
    )
    assert dialog.account_info_button.isHidden() is True


def test_account_info_uses_saved_credential_and_shows_quota(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, store, sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    profile = store.save(RemoteProfile("Cloud", "gdrive", "", 0))
    sessions.remember_password(profile, "saved-credential", "master-secret")
    infos = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *args: infos.append(args),
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Cloud")

    dialog._load_account_info()

    assert plugin.account_info_credentials == ["saved-credential"]
    assert len(plugin.closed_providers) == 1
    assert len(infos) == 1
    assert infos[0][1] == translation_manager.translate(
        "RemoteConnectionDialog", "Google Drive Account"
    )
    body = infos[0][2]
    assert "Alice Example" in body
    assert "alice@example.com" in body
    assert "512.0 MB" in body
    assert "2.0 GB" in body
    assert "400.0 MB" in body
    assert "112.0 MB" in body


def test_account_info_authorizes_and_reuses_the_new_credential(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, _store, _sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Cloud")
    authorize_calls = []
    infos = []

    def fake_authorize(parent, sessions, profile):
        authorize_calls.append((profile.name, profile.protocol))
        return "browser-credential"

    monkeypatch.setattr(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        fake_authorize,
    )
    monkeypatch.setattr(
        QMessageBox, "information", lambda *args: infos.append(args)
    )

    dialog._load_account_info()
    dialog._load_account_info()

    assert authorize_calls == [("Cloud", "gdrive")]
    assert plugin.account_info_credentials == [
        "browser-credential",
        "browser-credential",
    ]
    assert len(infos) == 2


def test_account_info_reports_errors_and_unlimited_storage(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, store, sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    profile = store.save(RemoteProfile("Cloud", "gdrive", "", 0))
    sessions.remember_password(profile, "saved-credential", "master-secret")
    plugin.account_info_error = RemoteFileSystemError("Drive offline")
    warnings = []
    infos = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args: warnings.append(args)
    )
    monkeypatch.setattr(
        QMessageBox, "information", lambda *args: infos.append(args)
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Cloud")

    dialog._load_account_info()

    assert len(warnings) == 1
    assert "Drive offline" in warnings[0][2]
    assert infos == []
    assert len(plugin.closed_providers) == 1

    plugin.account_info_error = None
    plugin.account_info = RemoteAccountInfo(
        email="unlimited@example.com", storage_limit=None, storage_usage=1024
    )
    dialog._load_account_info()
    assert len(infos) == 1
    assert "unlimited@example.com" in infos[0][2]
    assert "unlimited" in infos[0][2].lower()


def test_account_info_cancelled_authorization_shows_nothing(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, _store, _sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Cloud")
    monkeypatch.setattr(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *args: (_ for _ in ()).throw(
            AssertionError("account dialog should not open")
        ),
    )

    dialog._load_account_info()

    assert plugin.account_info_credentials == []


def test_manage_shared_drives_button_is_only_shown_for_gdrive(
    qtbot, tmp_path
):
    dialog, _settings, _store, _sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )

    assert dialog.manage_shared_drives_button.isHidden() is True
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    assert dialog.manage_shared_drives_button.isHidden() is False
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("ftp")
    )
    assert dialog.manage_shared_drives_button.isHidden() is True


def test_manage_shared_drives_uses_saved_credential_and_closes_provider(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, store, sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    profile = store.save(RemoteProfile("Team", "gdrive", "", 0))
    sessions.remember_password(
        profile, "saved-credential", "master-secret"
    )
    opened = []

    class FakeSharedDrivesDialog:
        def __init__(self, parent=None, filesystem=None):
            self.parent = parent
            self.filesystem = filesystem
            self.executed = False
            opened.append(self)

        def exec(self):
            self.executed = True
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(
        "ui.remote_connection_dialog.SharedDrivesDialog",
        FakeSharedDrivesDialog,
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Team")

    assert dialog._manage_shared_drives() is True

    assert len(opened) == 1
    filesystem = opened[0].filesystem
    assert opened[0].parent is dialog
    assert opened[0].executed is True
    assert filesystem.credential == "saved-credential"
    assert filesystem.plugin is plugin
    assert filesystem.closed is True
    assert plugin.closed_providers == [filesystem]


def test_manage_shared_drives_authorizes_once_and_reuses_credential(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, _store, _sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    authorize_calls = []

    def fake_authorize(parent, sessions, profile):
        authorize_calls.append(profile.name)
        return "browser-credential"

    monkeypatch.setattr(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        fake_authorize,
    )
    opened = []

    class FakeSharedDrivesDialog:
        def __init__(self, parent=None, filesystem=None):
            opened.append(filesystem)

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(
        "ui.remote_connection_dialog.SharedDrivesDialog",
        FakeSharedDrivesDialog,
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Cloud")

    assert dialog._manage_shared_drives() is True
    assert dialog._manage_shared_drives() is True
    assert authorize_calls == ["Cloud"]
    assert [fs.credential for fs in opened] == [
        "browser-credential",
        "browser-credential",
    ]
    assert all(fs.closed for fs in opened)


def test_manage_shared_drives_cancelled_authorization_does_nothing(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, _store, _sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    monkeypatch.setattr(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "ui.remote_connection_dialog.SharedDrivesDialog",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("management dialog should not open")
        ),
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )

    assert dialog._manage_shared_drives() is False


def test_manage_shared_drives_reports_provider_setup_error(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, store, sessions, _vault, plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    profile = store.save(RemoteProfile("Team", "gdrive", "", 0))
    sessions.remember_password(
        profile, "saved-credential", "master-secret"
    )
    monkeypatch.setattr(
        plugin,
        "create_filesystem",
        lambda profile, credential: (_ for _ in ()).throw(
            RemoteFileSystemError("provider unavailable")
        ),
    )
    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args: warnings.append(args)
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Team")

    assert dialog._manage_shared_drives() is False
    assert len(warnings) == 1
    assert "provider unavailable" in warnings[0][2]


def test_manage_shared_drives_reports_missing_capability(
    qtbot, tmp_path, monkeypatch
):
    dialog, _settings, store, sessions, _vault, _plugin = _oauth_dialog(
        qtbot, tmp_path
    )
    profile = store.save(RemoteProfile("Team", "gdrive", "", 0))
    sessions.remember_password(
        profile, "saved-credential", "master-secret"
    )
    monkeypatch.setattr(
        "ui.remote_connection_dialog.supports_capability",
        lambda filesystem, capability: False,
    )
    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args: warnings.append(args)
    )
    monkeypatch.setattr(
        "ui.remote_connection_dialog.SharedDrivesDialog",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("management dialog should not open")
        ),
    )
    dialog.protocol_combo.setCurrentIndex(
        dialog.protocol_combo.findData("gdrive")
    )
    dialog.name_edit.setText("Team")

    assert dialog._manage_shared_drives() is False
    assert len(warnings) == 1
    assert "does not support Shared Drives" in warnings[0][2]
