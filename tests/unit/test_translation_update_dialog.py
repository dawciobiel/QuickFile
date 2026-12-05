# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Translation update checks are explicit and report every outcome."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QMessageBox

from app.translation_manager import translation_manager
from app.translation_updater import TranslationEntry
from utils.translation_update_dialog import (
    check_translation_updates_interactive,
)


def synchronous_runner(function, on_success, on_error):
    try:
        result = function()
    except Exception as error:  # noqa: BLE001 - mirrors the thread runner
        on_error(error)
    else:
        on_success(result)


@pytest.fixture
def manager():
    manager = MagicMock()
    manager.get_translation_versions.return_value = {
        "pl_PL": "1.0.0",
        "de_DE": "1.0.0",
    }
    return manager


def test_no_updates_are_reported(qapp, mocker, manager):
    settings = MagicMock()
    settings.get_setting.return_value = "stable"
    information = mocker.patch(
        "utils.translation_update_dialog.QMessageBox.information"
    )

    check_translation_updates_interactive(
        None,
        manager,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [],
    )

    information.assert_called_once()
    assert information.call_args.args[1] == translation_manager.translate(
        "TranslationUpdater", "No translation updates"
    )


def test_a_confirmed_update_is_installed(qapp, mocker, manager):
    settings = MagicMock()
    settings.get_setting.return_value = "stable"
    mocker.patch(
        "utils.translation_update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    information = mocker.patch(
        "utils.translation_update_dialog.QMessageBox.information"
    )
    installer = MagicMock(
        return_value=SimpleNamespace(
            translation_id="pl_PL", version="1.1.0"
        )
    )
    on_installed = MagicMock()

    check_translation_updates_interactive(
        None,
        manager,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [
            TranslationEntry("pl_PL", "1.1.0", "pl_PL-1.1.0.zip", "0" * 64, 1)
        ],
        installer=installer,
        on_installed=on_installed,
    )

    installer.assert_called_once()
    assert installer.call_args.args[0].available == "1.1.0"
    manager.reload.assert_called_once()
    on_installed.assert_called_once()
    assert len(on_installed.call_args.args[0]) == 1
    information.assert_called_once()


def test_a_declined_update_downloads_nothing(qapp, mocker, manager):
    settings = MagicMock()
    settings.get_setting.return_value = "stable"
    mocker.patch(
        "utils.translation_update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    )
    installer = MagicMock()

    check_translation_updates_interactive(
        None,
        manager,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [
            TranslationEntry("pl_PL", "1.1.0", "pl_PL-1.1.0.zip", "0" * 64, 1)
        ],
        installer=installer,
    )

    installer.assert_not_called()
    manager.reload.assert_not_called()


def test_a_failed_installation_is_reported_and_others_continue(
    qapp, mocker, manager
):
    settings = MagicMock()
    settings.get_setting.return_value = "stable"
    mocker.patch(
        "utils.translation_update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    warning = mocker.patch("utils.translation_update_dialog.QMessageBox.warning")

    def installer(update):
        if update.translation_id == "pl_PL":
            raise RuntimeError("boom")
        return SimpleNamespace(
            translation_id=update.translation_id, version=update.available
        )

    check_translation_updates_interactive(
        None,
        manager,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [
            TranslationEntry("pl_PL", "1.1.0", "pl_PL-1.1.0.zip", "0" * 64, 1),
            TranslationEntry("de_DE", "1.1.0", "de_DE-1.1.0.zip", "0" * 64, 1),
        ],
        installer=installer,
    )

    warning.assert_called_once()
    message = warning.call_args.args[2]
    assert "pl_PL" in message
    assert "boom" in message
    manager.reload.assert_called_once()


def test_a_failed_check_is_reported(qapp, mocker, manager):
    settings = MagicMock()
    settings.get_setting.return_value = "beta"
    warning = mocker.patch("utils.translation_update_dialog.QMessageBox.warning")

    def failing_reader(channel):
        raise RuntimeError("network down")

    check_translation_updates_interactive(
        None,
        manager,
        settings,
        runner=synchronous_runner,
        release_reader=failing_reader,
    )

    warning.assert_called_once()
    assert warning.call_args.args[2] == "network down"
    settings.get_setting.assert_called_once_with("update_channel", "stable")
