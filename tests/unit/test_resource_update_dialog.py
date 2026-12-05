# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Resource update checks are explicit and report every outcome."""

from types import SimpleNamespace

from PyQt6.QtWidgets import QMessageBox

from app.resource_updater import ResourceEntry
from app.translation_manager import translation_manager
from utils.resource_update_dialog import check_resource_updates_interactive


def synchronous_runner(function, on_success, on_error):
    try:
        result = function()
    except Exception as error:  # noqa: BLE001 - mirrors the thread runner
        on_error(error)
    else:
        on_success(result)


def versions():
    return {"icons": "1.0.0", "images": "1.0.0"}


def test_no_updates_are_reported(qapp, mocker):
    settings = mocker.MagicMock()
    settings.get_setting.return_value = "stable"
    information = mocker.patch(
        "utils.resource_update_dialog.QMessageBox.information"
    )

    check_resource_updates_interactive(
        None,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [],
        versions_reader=versions,
    )

    information.assert_called_once()
    assert information.call_args.args[1] == translation_manager.translate(
        "ResourceUpdater", "No resource updates"
    )


def test_a_confirmed_update_is_installed(qapp, mocker):
    settings = mocker.MagicMock()
    settings.get_setting.return_value = "stable"
    mocker.patch(
        "utils.resource_update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    information = mocker.patch(
        "utils.resource_update_dialog.QMessageBox.information"
    )
    installer = mocker.MagicMock(
        return_value=SimpleNamespace(resource_id="icons", version="1.1.0")
    )
    on_installed = mocker.MagicMock()

    check_resource_updates_interactive(
        None,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [
            ResourceEntry("icons", "1.1.0", "icons-1.1.0.zip", "0" * 64, 1)
        ],
        installer=installer,
        versions_reader=versions,
        on_installed=on_installed,
    )

    installer.assert_called_once()
    assert installer.call_args.args[0].available == "1.1.0"
    on_installed.assert_called_once()
    assert len(on_installed.call_args.args[0]) == 1
    information.assert_called_once()


def test_a_declined_update_downloads_nothing(qapp, mocker):
    settings = mocker.MagicMock()
    settings.get_setting.return_value = "stable"
    mocker.patch(
        "utils.resource_update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    )
    installer = mocker.MagicMock()

    check_resource_updates_interactive(
        None,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [
            ResourceEntry("icons", "1.1.0", "icons-1.1.0.zip", "0" * 64, 1)
        ],
        installer=installer,
        versions_reader=versions,
    )

    installer.assert_not_called()


def test_a_failed_installation_is_reported_and_others_continue(qapp, mocker):
    settings = mocker.MagicMock()
    settings.get_setting.return_value = "stable"
    mocker.patch(
        "utils.resource_update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    warning = mocker.patch(
        "utils.resource_update_dialog.QMessageBox.warning"
    )

    def installer(update):
        if update.resource_id == "icons":
            raise RuntimeError("boom")
        return SimpleNamespace(
            resource_id=update.resource_id, version=update.available
        )

    on_installed = mocker.MagicMock()

    check_resource_updates_interactive(
        None,
        settings,
        runner=synchronous_runner,
        release_reader=lambda channel: SimpleNamespace(tag="v1"),
        index_loader=lambda tag: [
            ResourceEntry("icons", "1.1.0", "icons-1.1.0.zip", "0" * 64, 1),
            ResourceEntry("images", "1.1.0", "images-1.1.0.zip", "0" * 64, 1),
        ],
        installer=installer,
        versions_reader=versions,
        on_installed=on_installed,
    )

    warning.assert_called_once()
    message = warning.call_args.args[2]
    assert "icons" in message
    assert "boom" in message
    on_installed.assert_called_once()


def test_a_failed_check_is_reported(qapp, mocker):
    settings = mocker.MagicMock()
    settings.get_setting.return_value = "beta"
    warning = mocker.patch(
        "utils.resource_update_dialog.QMessageBox.warning"
    )

    def failing_reader(channel):
        raise RuntimeError("network down")

    check_resource_updates_interactive(
        None,
        settings,
        runner=synchronous_runner,
        release_reader=failing_reader,
        versions_reader=versions,
    )

    warning.assert_called_once()
    assert warning.call_args.args[2] == "network down"
    settings.get_setting.assert_called_once_with("update_channel", "stable")
