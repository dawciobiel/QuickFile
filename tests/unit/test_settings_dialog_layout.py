# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The settings dialog layout leaves room for the category tree and pages.

The geometry and the tree width live in ``ui/settings_dialog.ui``. This test
guards the widened layout so a later edit cannot silently shrink it again.
"""

import pytest


def test_the_settings_dialog_opens_wide_enough(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.width() >= 1000
        assert dialog.category_tree.minimumWidth() == 220
        assert dialog.category_tree.maximumWidth() == 220
    finally:
        dialog.deleteLater()


def test_settings_dialog_exposes_the_update_channel(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    assert settings.get_setting("update_channel") == "stable"

    settings.set_setting("update_channel", "beta")
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.update_channel_combo.currentData() == "beta"

        stable = dialog.update_channel_combo.findData("stable")
        dialog.update_channel_combo.setCurrentIndex(stable)

        assert dialog.get_settings()["update_channel"] == "stable"
    finally:
        dialog.deleteLater()


def test_settings_dialog_exposes_column_visibility_options(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.show_permissions_checkbox.isChecked() is True
        assert dialog.show_uid_checkbox.isChecked() is True
        assert dialog.show_gid_checkbox.isChecked() is True

        dialog.show_permissions_checkbox.setChecked(False)

        assert dialog.get_settings()["show_permissions_column"] is False
    finally:
        dialog.deleteLater()

    settings.set_setting("show_permissions_column", False)
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.show_permissions_checkbox.isChecked() is False
    finally:
        dialog.deleteLater()


def test_settings_dialog_exposes_system_notifications(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    settings.set_setting("system_notifications_enabled", True)
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.system_notifications_checkbox.isChecked() is True

        dialog.system_notifications_checkbox.setChecked(False)

        assert dialog.get_settings()["system_notifications_enabled"] is False
    finally:
        dialog.deleteLater()


def test_settings_dialog_sends_a_test_notification(
    qapp, tmp_path, monkeypatch, mocker
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from app.translation_manager import translation_manager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    manager = mocker.Mock()
    dialog = SettingsDialog(
        None,
        settings,
        ThemeManager(settings),
        notification_manager=manager,
    )
    try:
        expected = translation_manager.translate(
            "SettingsDialog", "This is a test notification from QuickFile."
        )

        dialog.system_notifications_checkbox.setChecked(True)
        dialog.test_notification_button.click()
        manager.show_info.assert_called_once_with(expected, use_system=True)

        manager.show_info.reset_mock()
        dialog.system_notifications_checkbox.setChecked(False)
        dialog.test_notification_button.click()
        manager.show_info.assert_called_once_with(expected, use_system=False)
    finally:
        dialog.deleteLater()


@pytest.mark.parametrize(
    "available,key",
    [
        (True, "System tray is available."),
        (
            False,
            "System tray is unavailable; in-app notifications will be used.",
        ),
    ],
)
def test_settings_dialog_reports_system_tray_availability(
    qapp, tmp_path, monkeypatch, mocker, available, key
):
    monkeypatch.setenv("HOME", str(tmp_path))
    mocker.patch(
        "utils.settings_dialog.QSystemTrayIcon.isSystemTrayAvailable",
        return_value=available,
    )
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from app.translation_manager import translation_manager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.system_tray_status_label.text() == (
            translation_manager.translate("SettingsDialog", key)
        )
    finally:
        dialog.deleteLater()


def test_settings_dialog_starts_a_theme_update_check(
    qapp, tmp_path, monkeypatch, mocker
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    calls = []
    mocker.patch(
        "utils.theme_update_dialog.check_theme_updates_interactive",
        side_effect=lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        dialog.check_theme_updates_button.click()

        assert len(calls) == 1
        assert calls[0][0][0] is dialog
        assert calls[0][1]["on_installed"] == dialog._theme_updates_installed
    finally:
        dialog.deleteLater()


def test_settings_dialog_refreshes_the_theme_list(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    user_themes = tmp_path / "user_themes"
    settings = SettingsManager()
    manager = ThemeManager(settings, user_themes_dir=str(user_themes))
    dialog = SettingsDialog(None, settings, manager)
    try:
        assert dialog.theme_combo.findData("nord") == -1

        nord = user_themes / "nord"
        nord.mkdir(parents=True)
        (nord / "metadata.json").write_text(
            '{"id": "nord", "version": "1.0.0"}'
        )
        (nord / "palette.json").write_text('{"foreground": "#fff"}')
        (nord / "style.qss").write_text("QWidget { color: @@foreground@@; }")
        manager.refresh()
        dialog.refresh_themes()

        assert dialog.theme_combo.findData("nord") >= 0
    finally:
        dialog.deleteLater()


def test_settings_dialog_starts_a_translation_update_check(
    qapp, tmp_path, monkeypatch, mocker
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    calls = []
    mocker.patch(
        "utils.translation_update_dialog.check_translation_updates_interactive",
        side_effect=lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        dialog.check_translation_updates_button.click()

        assert len(calls) == 1
        assert calls[0][0][0] is dialog
        assert calls[0][1]["on_installed"] == dialog._translation_updates_installed
    finally:
        dialog.deleteLater()


def test_settings_dialog_starts_a_resource_update_check(
    qapp, tmp_path, monkeypatch, mocker
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    calls = []
    mocker.patch(
        "utils.resource_update_dialog.check_resource_updates_interactive",
        side_effect=lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        dialog.check_resource_updates_button.click()

        assert len(calls) == 1
        assert calls[0][0][0] is dialog
        assert calls[0][1]["on_installed"] == dialog._resource_updates_installed
    finally:
        dialog.deleteLater()


def test_settings_dialog_shows_resource_versions(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        text = dialog.resource_status_label.text()
        assert "icons 1.0.1" in text
        assert "images 1.0.0" in text
        assert "sounds 1.0.0" in text
    finally:
        dialog.deleteLater()


def test_settings_dialog_restores_bundled_resources(
    qapp, tmp_path, monkeypatch, mocker
):
    monkeypatch.setenv("HOME", str(tmp_path))
    import json
    from pathlib import Path

    from PyQt6.QtWidgets import QMessageBox

    from app.resource_installer import default_resources_dir, install
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    source = tmp_path / "package"
    source.mkdir()
    (source / "metadata.json").write_text(
        json.dumps({"id": "sounds", "version": "2.0.0"})
    )
    (source / "success.wav").write_bytes(b"wav")
    install(source, dest=default_resources_dir())

    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    question = mocker.patch(
        "utils.settings_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    information = mocker.patch(
        "utils.settings_dialog.QMessageBox.information"
    )
    try:
        assert "sounds 2.0.0" in dialog.resource_status_label.text()

        dialog.restore_resources_button.click()

        question.assert_called_once()
        information.assert_called_once()
        assert not Path(default_resources_dir(), "sounds").exists()
        assert "sounds 2.0.0" not in dialog.resource_status_label.text()
    finally:
        dialog.deleteLater()


def test_restoring_without_installed_resources_only_informs(
    qapp, tmp_path, monkeypatch, mocker
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    question = mocker.patch("utils.settings_dialog.QMessageBox.question")
    information = mocker.patch(
        "utils.settings_dialog.QMessageBox.information"
    )
    try:
        dialog.restore_resources_button.click()

        question.assert_not_called()
        information.assert_called_once()
    finally:
        dialog.deleteLater()


def test_settings_dialog_exposes_the_vault_auto_lock(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    assert settings.get_setting("remote_vault_auto_lock_minutes") == 15

    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.remote_auto_lock_checkbox.isChecked() is True
        assert dialog.remote_auto_lock_minutes_spinbox.value() == 15

        dialog.remote_auto_lock_minutes_spinbox.setValue(30)
        assert (
            dialog.get_settings()["remote_vault_auto_lock_minutes"] == 30
        )

        dialog.remote_auto_lock_checkbox.setChecked(False)
        assert (
            dialog.get_settings()["remote_vault_auto_lock_minutes"] == 0
        )
        assert dialog.remote_auto_lock_minutes_spinbox.isEnabled() is False
    finally:
        dialog.deleteLater()


def test_settings_dialog_exposes_the_system_keychain_opt_in(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.remote_keychain_checkbox.isChecked() is False

        dialog.remote_keychain_checkbox.setChecked(True)
        assert (
            dialog.get_settings()["remote_vault_use_system_keychain"] is True
        )
    finally:
        dialog.deleteLater()

    settings.set_setting("remote_vault_use_system_keychain", True)
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.remote_keychain_checkbox.isChecked() is True
    finally:
        dialog.deleteLater()


class FakeKeychain:
    def __init__(self, available, label="Fake Keychain"):
        self._available = available
        self._label = label

    def available(self):
        return self._available

    def backend_label(self):
        return self._label


def test_settings_dialog_reports_the_system_keychain_backend(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from app.translation_manager import translation_manager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(
        None,
        settings,
        ThemeManager(settings),
        keychain=FakeKeychain(True, "SecretService Keyring"),
    )
    try:
        expected = translation_manager.translate(
            "SettingsDialog", "System keychain: {backend}"
        ).format(backend="SecretService Keyring")
        assert dialog.remote_keychain_status_label.text() == expected
        assert dialog.remote_keychain_status_label.isHidden() is False
    finally:
        dialog.deleteLater()


def test_settings_dialog_reports_an_unavailable_system_keychain(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from app.translation_manager import translation_manager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(
        None,
        settings,
        ThemeManager(settings),
        keychain=FakeKeychain(False),
    )
    try:
        expected = translation_manager.translate(
            "SettingsDialog",
            "The system keychain is unavailable; QuickFile asks for the "
            "master password.",
        )
        assert dialog.remote_keychain_status_label.text() == expected
    finally:
        dialog.deleteLater()
