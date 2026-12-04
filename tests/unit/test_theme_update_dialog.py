# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Theme update checks are explicit and report every outcome."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QMessageBox

from app.theme_updater import ThemeEntry
from app.translation_manager import translation_manager
from utils.theme_update_dialog import check_theme_updates_interactive


def synchronous_runner(function, on_success, on_error):
    try:
        result = function()
    except Exception as error:  # noqa: BLE001 - mirrors the thread runner
        on_error(error)
    else:
        on_success(result)


@pytest.fixture
def theme_manager():
    manager = MagicMock()
    manager.get_theme_versions.return_value = {"dark": "1.0.0"}
    manager.current_theme_name = "dark"
    return manager


def test_no_updates_are_reported(qapp, mocker, theme_manager):
    settings = MagicMock()
    settings.get_setting.return_value = "stable"
    information = mocker.patch(
        "utils.theme_update_dialog.QMessageBox.information"
    )

    check_theme_updates_interactive(
        None,
        theme_manager,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [],
    )

    information.assert_called_once()
    assert information.call_args.args[1] == translation_manager.translate(
        "ThemeUpdater", "No theme updates"
    )


def test_a_confirmed_update_is_installed(qapp, mocker, theme_manager):
    settings = MagicMock()
    settings.get_setting.return_value = "stable"
    mocker.patch(
        "utils.theme_update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    information = mocker.patch(
        "utils.theme_update_dialog.QMessageBox.information"
    )
    installer = MagicMock(
        return_value=SimpleNamespace(theme_id="dark", version="1.1.0")
    )
    on_installed = MagicMock()

    check_theme_updates_interactive(
        None,
        theme_manager,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [
            ThemeEntry("dark", "1.1.0", "dark-1.1.0.zip", "0" * 64, 1)
        ],
        installer=installer,
        on_installed=on_installed,
    )

    installer.assert_called_once()
    assert installer.call_args.args[0].available == "1.1.0"
    theme_manager.refresh.assert_called_once()
    theme_manager.apply_theme.assert_called_once_with("dark")
    on_installed.assert_called_once()
    assert len(on_installed.call_args.args[0]) == 1
    information.assert_called_once()


def test_a_declined_update_downloads_nothing(qapp, mocker, theme_manager):
    settings = MagicMock()
    settings.get_setting.return_value = "stable"
    mocker.patch(
        "utils.theme_update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    )
    installer = MagicMock()

    check_theme_updates_interactive(
        None,
        theme_manager,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [
            ThemeEntry("dark", "1.1.0", "dark-1.1.0.zip", "0" * 64, 1)
        ],
        installer=installer,
    )

    installer.assert_not_called()
    theme_manager.refresh.assert_not_called()


def test_a_failed_installation_is_reported_and_others_continue(
    qapp, mocker, theme_manager
):
    settings = MagicMock()
    settings.get_setting.return_value = "stable"
    mocker.patch(
        "utils.theme_update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    warning = mocker.patch("utils.theme_update_dialog.QMessageBox.warning")

    def installer(update):
        if update.theme_id == "dark":
            raise RuntimeError("boom")
        return SimpleNamespace(theme_id=update.theme_id, version=update.available)

    check_theme_updates_interactive(
        None,
        theme_manager,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [
            ThemeEntry("dark", "1.1.0", "dark-1.1.0.zip", "0" * 64, 1),
            ThemeEntry("light", "1.1.0", "light-1.1.0.zip", "0" * 64, 1),
        ],
        installer=installer,
    )

    warning.assert_called_once()
    message = warning.call_args.args[2]
    assert "dark" in message
    assert "boom" in message
    theme_manager.refresh.assert_called_once()


def test_a_failed_check_is_reported(qapp, mocker, theme_manager):
    settings = MagicMock()
    settings.get_setting.return_value = "beta"
    warning = mocker.patch("utils.theme_update_dialog.QMessageBox.warning")

    def failing_reader(channel):
        raise RuntimeError("network down")

    check_theme_updates_interactive(
        None,
        theme_manager,
        settings,
        runner=synchronous_runner,
        release_reader=failing_reader,
    )

    warning.assert_called_once()
    assert warning.call_args.args[2] == "network down"
    settings.get_setting.assert_called_once_with("update_channel", "stable")
