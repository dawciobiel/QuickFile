# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Applying column visibility settings refreshes both file panels."""

from unittest.mock import MagicMock

from app.settings_handler import SettingsHandler


def test_show_permissions_change_updates_both_panels():
    main_window = MagicMock()
    left_view = MagicMock()
    right_view = MagicMock()
    main_window.folder_browser.get_left_panel_widget.return_value.file_view = (
        left_view
    )
    main_window.folder_browser.get_right_panel_widget.return_value.file_view = (
        right_view
    )
    settings = MagicMock()
    settings.get_setting.return_value = False

    handler = SettingsHandler(main_window, settings, MagicMock(), MagicMock())
    handler.apply_general_settings({"show_permissions_column": False})

    settings.set_setting.assert_called_once_with(
        "show_permissions_column", False
    )
    left_view.update_view_settings.assert_called_once_with()
    right_view.update_view_settings.assert_called_once_with()
