# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Installed resource packages overlay the bundled icons and images."""

from pathlib import Path

import utils.resource_path as resource_path
from utils.resource_path import default_resources_dir, get_resource_path


def bundled(*parts):
    root = Path(resource_path.__file__).resolve().parent.parent
    return root / "resources" / Path(*parts)


def install_file(home, relative, content=b"<svg/>"):
    path = Path(home) / ".config" / "QuickFile" / "resources" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_without_an_override_the_bundled_file_is_used(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("HOME", str(tmp_path))

    assert get_resource_path("icons/cancel.svg") == str(
        bundled("icons", "cancel.svg")
    )
    assert get_resource_path("resources/icons/cancel.svg") == str(
        bundled("icons", "cancel.svg")
    )


def test_an_installed_file_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    installed = install_file(tmp_path, "icons/cancel.svg")

    assert get_resource_path("icons/cancel.svg") == str(installed)
    assert get_resource_path("resources/icons/cancel.svg") == str(installed)


def test_nested_icon_paths_are_overlaid(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    installed = install_file(
        tmp_path, "icons/fonts.google.com/copy.svg"
    )

    assert (
        get_resource_path("icons/fonts.google.com/copy.svg")
        == str(installed)
    )
    assert get_resource_path("icons/fonts.google.com/settings.svg") == str(
        bundled("icons", "fonts.google.com", "settings.svg")
    )


def test_images_are_overlaid(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    installed = install_file(
        tmp_path, "images/logo.png", content=b"png"
    )

    assert get_resource_path("images/logo.png") == str(installed)


def test_ui_files_are_shipped_with_the_application(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    install_file(
        tmp_path, "ui/settings_dialog.ui", content=b"<ui/>"
    )
    root = Path(resource_path.__file__).resolve().parent.parent

    assert get_resource_path("ui/settings_dialog.ui") == str(
        root / "ui" / "settings_dialog.ui"
    )


def test_ui_and_config_are_not_updatable_families():
    assert "ui" not in resource_path.RESOURCE_FAMILIES
    assert "config" not in resource_path.RESOURCE_FAMILIES


def test_sounds_are_overlaid(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    installed = install_file(
        tmp_path, "sounds/success.wav", content=b"wav"
    )

    assert get_resource_path("sounds/success.wav") == str(installed)
    assert get_resource_path("resources/sounds/success.wav") == str(installed)


def test_other_resource_families_are_not_overlaid(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    install_file(tmp_path, "themes/dark/style.qss", content=b"body {}")

    assert get_resource_path("themes/dark/style.qss") == str(
        bundled("themes", "dark", "style.qss")
    )


def test_a_directory_request_is_not_overlaid(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    install_file(tmp_path, "icons/cancel.svg")
    # The user directory exists, but the family directory must stay merged.
    (Path(tmp_path) / ".config" / "QuickFile" / "resources" / "icons").mkdir(
        parents=True, exist_ok=True
    )

    assert get_resource_path("icons") == str(bundled("icons"))


def test_a_path_outside_the_family_is_not_overlaid(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    install_file(tmp_path, "themes/secret.svg")

    result = get_resource_path("icons/../themes/secret.svg")

    assert result != str(
        Path(tmp_path)
        / ".config"
        / "QuickFile"
        / "resources"
        / "themes"
        / "secret.svg"
    )
    assert ".." in result


def test_absolute_paths_are_not_overlaid(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    absolute = Path(tmp_path) / "elsewhere" / "icons" / "cancel.svg"

    assert get_resource_path(str(absolute)) == str(absolute)


def test_the_default_directory_is_in_the_user_config(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))

    assert default_resources_dir() == str(
        Path(tmp_path)
        / ".config"
        / "QuickFile"
        / "resources"
    )
