# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The connection dialog saves addresses but returns keys separately.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import json

from PyQt6.QtWidgets import QFileDialog, QMessageBox

from app.remote.profiles import RemoteProfile, RemoteProfileStore, SETTINGS_KEY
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
