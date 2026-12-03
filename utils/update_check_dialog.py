# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Show the application update check and download the verified package.

The check itself lives in ``app.update_checker`` and the download in
``app.release_download``. The runner, checker, downloader and file chooser are
injectable so tests can run synchronously and never touch the network.
"""

import os

from PyQt6.QtCore import QStandardPaths
from PyQt6.QtWidgets import QFileDialog, QMessageBox

from app.release_download import download_release_package
from app.translation_manager import translation_manager
from app.update_checker import (
    STATUS_UPDATE_AVAILABLE,
    check_for_updates,
    result_message,
)
from utils.plugin_management_page import run_in_thread_pool


def check_for_updates_interactive(
    parent,
    current_version,
    runner=run_in_thread_pool,
    checker=check_for_updates,
    downloader=download_release_package,
    choose_path=None,
):
    """Run ``checker`` in the background and report the outcome."""
    if choose_path is None:
        choose_path = _choose_download_path

    def on_success(result):
        title, message = result_message(result)
        if result.status != STATUS_UPDATE_AVAILABLE:
            QMessageBox.information(parent, title, message)
            return

        answer = QMessageBox.question(
            parent,
            title,
            message
            + "\n\n"
            + translation_manager.translate(
                "UpdateChecker", "Download the package now?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        destination = choose_path(parent, result)
        if not destination:
            return

        _download_package(
            parent,
            result,
            destination,
            runner=runner,
            downloader=downloader,
        )

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate("UpdateChecker", "Update check failed"),
            str(error),
        )

    runner(lambda: checker(current_version), on_success, on_error)


def _download_package(parent, result, destination, runner, downloader):
    def on_success(package):
        QMessageBox.information(
            parent,
            translation_manager.translate("UpdateChecker", "Package downloaded"),
            translation_manager.translate(
                "UpdateChecker",
                "Saved {name} to:\n{path}\n\nThe SHA-256 checksum matches the "
                "release manifest.",
            ).format(name=package.asset_name, path=package.path),
        )

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate("UpdateChecker", "Download failed"),
            str(error),
        )

    runner(
        lambda: downloader(
            result.tag, result.latest_version, destination
        ),
        on_success,
        on_error,
    )


def _choose_download_path(parent, result):
    location = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DownloadLocation
    )
    if not location:
        location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.HomeLocation
        )
    suggested = os.path.join(
        location,
        "QuickFile-{}-py3-none-any.whl".format(result.latest_version),
    )
    path, _ = QFileDialog.getSaveFileName(
        parent,
        translation_manager.translate("UpdateChecker", "Save release package"),
        suggested,
        translation_manager.translate("UpdateChecker", "Python wheel (*.whl)"),
    )
    return path
