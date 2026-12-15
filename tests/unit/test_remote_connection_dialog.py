# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The connection dialog saves addresses but returns keys separately.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import json

from PyQt6.QtWidgets import QMessageBox

from app.remote.profiles import RemoteProfile, RemoteProfileStore, SETTINGS_KEY
from ui.remote_connection_dialog import RemoteConnectionDialog


class FakeSettingsManager:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


def make_dialog(qtbot, **kwargs):
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    dialog = RemoteConnectionDialog(
        None, store, available_schemes=["ftp", "ftps"], **kwargs
    )
    qtbot.addWidget(dialog)
    return dialog, settings, store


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
