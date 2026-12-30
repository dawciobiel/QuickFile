# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The connection dialog saves addresses but returns keys separately.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import json

from PyQt6.QtWidgets import QDialog, QFileDialog, QMessageBox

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


class OAuthPlugin:
    metadata = {
        "id": "org.example.drive",
        "settings": {"schema": OAUTH_SCHEMA},
    }

    def get_name(self):
        return "Google Drive"

    def get_auth_mode(self, scheme):
        return "oauth" if scheme == "gdrive" else "password"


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
