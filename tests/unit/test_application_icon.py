# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Application icon selection, persistence and application."""

from pathlib import Path


def _make_icon(path, color="#123456"):
    from PyQt6.QtGui import QColor, QPixmap

    pixmap = QPixmap(32, 32)
    pixmap.fill(QColor(color))
    assert pixmap.save(str(path), "PNG")
    return path


def _icon_center_color(icon):
    image = icon.pixmap(32, 32).toImage()
    return image.pixelColor(16, 16).name()


def test_bundled_icon_catalog_covers_the_shipped_icons():
    from app.application_icon import (
        BUNDLED_APP_ICONS,
        DEFAULT_APP_ICON,
        bundled_app_icons,
    )

    icons_dir = (
        Path(__file__).resolve().parents[2] / "resources" / "icons"
    )
    expected = sorted(
        item.name
        for item in icons_dir.iterdir()
        if (
            item.name.startswith("app_icon")
            and item.suffix == ".ico"
        )
        or (
            item.name.startswith("app_icon_3d_")
            and item.suffix in {".png", ".jpg", ".jpeg"}
        )
    )

    assert bundled_app_icons() is BUNDLED_APP_ICONS
    assert BUNDLED_APP_ICONS[0] == DEFAULT_APP_ICON
    assert DEFAULT_APP_ICON == "resources/icons/app_icon.ico"
    assert sorted(Path(path).name for path in BUNDLED_APP_ICONS) == expected


def test_every_bundled_icon_loads(qapp):
    from app.application_icon import bundled_app_icons, load_app_icon

    for path in bundled_app_icons():
        icon = load_app_icon(path)
        assert not icon.isNull(), path


def test_resolving_an_icon_uses_the_bundled_override_or_custom_file(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.application_icon import DEFAULT_APP_ICON, resolve_app_icon_path

    default_path = resolve_app_icon_path(DEFAULT_APP_ICON)
    assert Path(default_path).is_file()
    assert Path(default_path).name == "app_icon.ico"

    custom = _make_icon(tmp_path / "own.png")
    assert resolve_app_icon_path(str(custom)) == str(custom)


def test_missing_or_unknown_icon_setting_falls_back_to_default(
    qapp, tmp_path
):
    from app.application_icon import DEFAULT_APP_ICON, resolve_app_icon_path

    default_path = resolve_app_icon_path(DEFAULT_APP_ICON)
    assert resolve_app_icon_path("") == default_path
    assert resolve_app_icon_path(None) == default_path
    assert resolve_app_icon_path(str(tmp_path / "missing.png")) == default_path
    assert resolve_app_icon_path("icons/unknown.ico") == default_path


def test_unreadable_custom_icon_image_falls_back_to_default(
    qapp, tmp_path
):
    from app.application_icon import load_app_icon

    bogus = tmp_path / "not-an-image.png"
    bogus.write_text("not an image", encoding="utf-8")

    icon = load_app_icon(str(bogus))

    assert not icon.isNull()
    assert icon.availableSizes()


def test_applying_an_icon_updates_the_application_and_window(
    qapp, tmp_path
):
    from PyQt6.QtWidgets import QApplication, QMainWindow

    from app.application_icon import apply_app_icon

    custom = _make_icon(tmp_path / "own.png", "#123456")
    previous = QApplication.windowIcon()
    window = QMainWindow()
    try:
        icon = apply_app_icon(str(custom), window)

        assert not icon.isNull()
        assert _icon_center_color(QApplication.windowIcon()) == "#123456"
        assert _icon_center_color(window.windowIcon()) == "#123456"
    finally:
        QApplication.setWindowIcon(previous)
        window.deleteLater()


def test_settings_dialog_lists_and_saves_bundled_icons(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.application_icon import BUNDLED_APP_ICONS, DEFAULT_APP_ICON
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.app_icon_combo.count() == len(BUNDLED_APP_ICONS)
        assert dialog.app_icon_combo.currentData() == DEFAULT_APP_ICON
        assert dialog.get_settings()["app_icon"] == DEFAULT_APP_ICON

        chosen = "resources/icons/app_icon_red.ico"
        index = dialog.app_icon_combo.findData(chosen)
        assert index >= 0
        assert not dialog.app_icon_combo.itemIcon(index).isNull()

        dialog.app_icon_combo.setCurrentIndex(index)

        assert dialog.get_settings()["app_icon"] == chosen
    finally:
        dialog.deleteLater()


def test_settings_dialog_picks_a_custom_icon(
    qapp, tmp_path, monkeypatch, mocker
):
    monkeypatch.setenv("HOME", str(tmp_path))
    custom = _make_icon(tmp_path / "own.png", "#abcdef")
    mocker.patch(
        "utils.settings_dialog.QFileDialog.getOpenFileName",
        return_value=(str(custom), ""),
    )
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        dialog.choose_custom_app_icon_button.click()

        assert dialog.app_icon_combo.currentData() == str(custom)
        assert "own.png" in dialog.app_icon_combo.currentText()
        assert dialog.get_settings()["app_icon"] == str(custom)
    finally:
        dialog.deleteLater()


def test_settings_dialog_rejects_an_invalid_custom_icon(
    qapp, tmp_path, monkeypatch, mocker
):
    monkeypatch.setenv("HOME", str(tmp_path))
    bogus = tmp_path / "not-an-image.png"
    bogus.write_text("not an image", encoding="utf-8")
    mocker.patch(
        "utils.settings_dialog.QFileDialog.getOpenFileName",
        return_value=(str(bogus), ""),
    )
    warning = mocker.patch("utils.settings_dialog.QMessageBox.warning")
    from app.application_icon import DEFAULT_APP_ICON
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        dialog.choose_custom_app_icon_button.click()

        warning.assert_called_once()
        assert dialog.app_icon_combo.currentData() == DEFAULT_APP_ICON
        assert dialog.get_settings()["app_icon"] == DEFAULT_APP_ICON
    finally:
        dialog.deleteLater()


def test_settings_dialog_loads_a_saved_custom_icon(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    custom = _make_icon(tmp_path / "saved.png", "#654321")
    from app.application_icon import BUNDLED_APP_ICONS
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    settings.set_setting("app_icon", str(custom))
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.app_icon_combo.count() == len(BUNDLED_APP_ICONS) + 1
        assert dialog.app_icon_combo.currentData() == str(custom)
        assert "saved.png" in dialog.app_icon_combo.currentText()
        icon = dialog.app_icon_combo.itemIcon(
            dialog.app_icon_combo.currentIndex()
        )
        assert _icon_center_color(icon) == "#654321"
    finally:
        dialog.deleteLater()


def test_settings_dialog_replaces_a_missing_saved_custom_icon(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    from app.application_icon import BUNDLED_APP_ICONS, DEFAULT_APP_ICON
    from app.settings_manager import SettingsManager
    from app.theme_manager import ThemeManager
    from utils.settings_dialog import SettingsDialog

    settings = SettingsManager()
    settings.set_setting("app_icon", str(tmp_path / "gone.png"))
    dialog = SettingsDialog(None, settings, ThemeManager(settings))
    try:
        assert dialog.app_icon_combo.count() == len(BUNDLED_APP_ICONS)
        assert dialog.app_icon_combo.currentData() == DEFAULT_APP_ICON
    finally:
        dialog.deleteLater()


def test_settings_handler_applies_an_icon_change_immediately(
    qapp, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    custom = _make_icon(tmp_path / "own.png", "#0f0f0f")
    from PyQt6.QtWidgets import QApplication, QMainWindow

    from app.application_icon import DEFAULT_APP_ICON
    from app.settings_handler import SettingsHandler
    from app.settings_manager import SettingsManager

    previous = QApplication.windowIcon()
    window = QMainWindow()
    try:
        settings = SettingsManager()
        handler = SettingsHandler(window, settings, None, None)

        handler.apply_general_settings({"app_icon": str(custom)})

        assert settings.get_setting("app_icon") == str(custom)
        assert _icon_center_color(window.windowIcon()) == "#0f0f0f"
        assert _icon_center_color(QApplication.windowIcon()) == "#0f0f0f"

        handler.apply_general_settings({"app_icon": DEFAULT_APP_ICON})

        assert settings.get_setting("app_icon") == DEFAULT_APP_ICON
        assert not window.windowIcon().isNull()
    finally:
        QApplication.setWindowIcon(previous)
        window.deleteLater()
