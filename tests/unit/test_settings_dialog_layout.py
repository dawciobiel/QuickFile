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
        assert dialog.width() >= 850
        assert dialog.category_tree.maximumWidth() == 200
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
