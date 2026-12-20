# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Settings written by an older QuickFile keep working after an update.

``settings.json`` is user data, so an application update never replaces it.
Instead, defaults are loaded first and the saved values are merged on top:
new keys appear automatically and existing choices survive.

Specification: ``docs/architecture/configuration.md``.
"""

import json
from pathlib import Path

from app.settings_manager import SettingsManager


def write_settings(home, values):
    config_dir = Path(home) / ".config" / "QuickFile"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "settings.json").write_text(json.dumps(values))
    return config_dir / "settings.json"


def test_new_default_keys_appear_in_an_old_settings_file(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("HOME", str(tmp_path))
    write_settings(tmp_path, {"theme": "light"})

    settings = SettingsManager()

    assert settings.get_setting("theme") == "light"
    assert settings.get_setting("app_icon") == "resources/icons/app_icon.ico"
    assert settings.get_setting("file_list_column_widths") == {}
    assert settings.get_setting("show_permissions_column") is True
    assert settings.get_setting("show_uid_column") is True
    assert settings.get_setting("show_gid_column") is True
    assert settings.get_setting("sound_notifications_enabled") is True
    assert settings.get_setting("system_notifications_enabled") is False
    assert settings.get_setting("update_channel") == "stable"
    assert settings.get_setting("remote_vault_auto_lock_minutes") == 15
    assert settings.get_setting("remote_vault_use_system_keychain") is False
    assert settings.get_setting("notify_on_copy") is True


def test_saved_values_win_over_defaults(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    write_settings(
        tmp_path,
        {
            "theme": "monokai",
            "sound_notifications_enabled": False,
            "update_channel": "beta",
            "notify_on_copy": False,
        },
    )

    settings = SettingsManager()

    assert settings.get_setting("theme") == "monokai"
    assert settings.get_setting("sound_notifications_enabled") is False
    assert settings.get_setting("update_channel") == "beta"
    assert settings.get_setting("notify_on_copy") is False


def test_corrupt_settings_fall_back_to_defaults(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    config_dir = Path(tmp_path) / ".config" / "QuickFile"
    config_dir.mkdir(parents=True)
    (config_dir / "settings.json").write_text("{not json")

    settings = SettingsManager()

    assert settings.get_setting("theme") == "dark"
    assert settings.get_setting("update_channel") == "stable"


def test_plugin_settings_survive_the_merge(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    write_settings(
        tmp_path,
        {"plugin_settings": {"org.quickfile.example": {"enabled": False}}},
    )

    settings = SettingsManager()

    assert settings.get_plugin_settings("org.quickfile.example") == {
        "enabled": False
    }
