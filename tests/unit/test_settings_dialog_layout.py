# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The settings dialog layout leaves room for the category tree and pages.

The geometry and the tree width live in ``ui/settings_dialog.ui``. This test
guards the widened layout so a later edit cannot silently shrink it again.
"""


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
