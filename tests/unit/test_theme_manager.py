# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import json
from unittest.mock import MagicMock

import pytest

from app.theme_manager import ThemeManager


def write_theme(
    directory,
    palette,
    style="QWidget { color: @@foreground@@; }",
    file_styles=None,
):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "palette.json").write_text(json.dumps(palette))
    (directory / "style.qss").write_text(style)
    if file_styles is not None:
        (directory / "file_styles.json").write_text(json.dumps(file_styles))
    return directory


@pytest.fixture
def mock_themes_dir(tmp_path):
    """Create a temporary directory with bundled themes."""
    themes_dir = tmp_path / "themes"
    themes_dir.mkdir()

    write_theme(
        themes_dir / "dark",
        {"background": "#000", "foreground": "#FFF"},
        file_styles={"file_styles": {"txt": {"foreground_color": "#AAA"}}},
    )
    (themes_dir / "empty").mkdir()

    return themes_dir


@pytest.fixture
def theme_manager(mocker, mock_themes_dir, tmp_path):
    """Create a ThemeManager with mocked bundled and empty user directories."""
    mocker.patch(
        "app.theme_manager.get_resource_path", return_value=mock_themes_dir
    )
    return ThemeManager(
        MagicMock(), user_themes_dir=str(tmp_path / "user_themes")
    )


def test_discover_themes(theme_manager):
    """Themes are discovered from the bundled directory."""
    assert set(theme_manager.get_themes()) == {"dark", "empty"}


def test_apply_valid_theme(theme_manager, mocker):
    """Applying a valid theme loads all its data correctly."""
    mock_app = mocker.patch("app.theme_manager.QApplication.instance")
    mock_app.return_value.setStyleSheet = MagicMock()

    theme_manager.apply_theme("dark")

    assert theme_manager.current_theme_name == "dark"
    theme_data = theme_manager.get_current_theme_data()

    assert theme_data["background"] == "#000"
    assert theme_data["file_styles"]["txt"]["foreground_color"] == "#AAA"

    mock_app.return_value.setStyleSheet.assert_called_once_with(
        "QWidget { color: #FFF; }"
    )


def test_apply_non_existent_theme(theme_manager):
    """Applying a non-existent theme does nothing and logs a warning."""
    theme_manager.apply_theme("non_existent")
    assert theme_manager.current_theme_name is None


def test_apply_theme_with_missing_files(theme_manager, mocker):
    """A theme without palette or stylesheet keeps empty data."""
    mock_app = mocker.patch("app.theme_manager.QApplication.instance")
    mock_app.return_value.setStyleSheet = MagicMock()

    theme_manager.apply_theme("empty")

    assert theme_manager.current_theme_name == "empty"
    assert theme_manager.get_current_theme_data() == {
        "file_styles": {},
        "special_types": {},
    }
    mock_app.return_value.setStyleSheet.assert_not_called()


def test_a_user_theme_overrides_a_bundled_theme(tmp_path, mocker):
    bundled = tmp_path / "bundled"
    user = tmp_path / "user"
    write_theme(bundled / "dark", {"foreground": "#000"})
    write_theme(user / "dark", {"foreground": "#111"})
    mocker.patch("app.theme_manager.get_resource_path", return_value=str(bundled))
    mock_app = mocker.patch("app.theme_manager.QApplication.instance")

    manager = ThemeManager(MagicMock(), user_themes_dir=str(user))
    manager.apply_theme("dark")

    assert manager.get_themes() == ["dark"]
    assert manager.get_current_theme_data()["foreground"] == "#111"
    assert manager.get_theme_path() == str(user / "dark")
    mock_app.return_value.setStyleSheet.assert_called_once_with(
        "QWidget { color: #111; }"
    )


def test_user_themes_are_discovered_next_to_bundled_ones(tmp_path, mocker):
    bundled = tmp_path / "bundled"
    user = tmp_path / "user"
    write_theme(bundled / "dark", {"foreground": "#000"})
    write_theme(user / "nord", {"foreground": "#111"})
    mocker.patch("app.theme_manager.get_resource_path", return_value=str(bundled))

    manager = ThemeManager(MagicMock(), user_themes_dir=str(user))

    assert manager.get_themes() == ["dark", "nord"]


def test_theme_versions_prefer_the_user_copy(tmp_path, mocker):
    bundled = tmp_path / "bundled"
    user = tmp_path / "user"
    write_theme(bundled / "dark", {"foreground": "#000"})
    write_theme(user / "dark", {"foreground": "#111"})
    write_theme(user / "nord", {"foreground": "#222"})
    (bundled / "dark" / "metadata.json").write_text(
        '{"id": "dark", "version": "1.0.0"}'
    )
    (user / "dark" / "metadata.json").write_text(
        '{"id": "dark", "version": "1.1.0"}'
    )
    (user / "nord" / "metadata.json").write_text(
        '{"id": "nord", "version": "2.0.0"}'
    )
    mocker.patch("app.theme_manager.get_resource_path", return_value=str(bundled))

    manager = ThemeManager(MagicMock(), user_themes_dir=str(user))

    assert manager.get_theme_versions() == {"dark": "1.1.0", "nord": "2.0.0"}
