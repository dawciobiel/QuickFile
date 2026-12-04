# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Show the application update check, download and install.

The check itself lives in ``app.update_checker``, the download in
``app.release_download`` and the installation in ``app.update_installer``.
The runner, checker, downloader, installer, installation detector and file
chooser are injectable so tests can run synchronously and never touch the
network or pip.
"""

import os

from PyQt6.QtCore import QStandardPaths
from PyQt6.QtWidgets import QFileDialog, QMessageBox

from app.release_download import download_release_package
from app.translation_manager import translation_manager
from app.update_checker import (
    STATUS_UPDATE_AVAILABLE,
    UPDATE_CHANNEL_STABLE,
    check_for_updates,
    result_message,
)
from app.update_installer import (
    can_install,
    install_wheel,
    installation_kind,
)
from utils.plugin_management_page import run_in_thread_pool


def check_for_updates_interactive(
    parent,
    current_version,
    channel=UPDATE_CHANNEL_STABLE,
    runner=run_in_thread_pool,
    checker=check_for_updates,
    downloader=download_release_package,
    installer=install_wheel,
    kind_detector=installation_kind,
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
            installer=installer,
            kind_detector=kind_detector,
        )

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate("UpdateChecker", "Update check failed"),
            str(error),
        )

    runner(
        lambda: checker(current_version, channel=channel),
        on_success,
        on_error,
    )


def _download_package(
    parent, result, destination, runner, downloader, installer, kind_detector
):
    def on_success(package):
        saved = translation_manager.translate(
            "UpdateChecker",
            "Saved {name} to:\n{path}\n\nThe SHA-256 checksum matches the "
            "release manifest.",
        ).format(name=package.asset_name, path=package.path)
        title = translation_manager.translate(
            "UpdateChecker", "Package downloaded"
        )

        kind = kind_detector()
        if not can_install(kind):
            QMessageBox.information(
                parent,
                title,
                saved
                + "\n\n"
                + translation_manager.translate(
                    "UpdateChecker",
                    "Automatic installation is not available for this copy. "
                    "Install the package manually.",
                ),
            )
            return

        answer = QMessageBox.question(
            parent,
            title,
            saved
            + "\n\n"
            + translation_manager.translate(
                "UpdateChecker",
                "Install the update now? QuickFile will use the new version "
                "after a restart.",
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        _install_package(parent, package, result, kind, runner, installer)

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


def _install_package(parent, package, result, kind, runner, installer):
    def on_success(installed):
        QMessageBox.information(
            parent,
            translation_manager.translate("UpdateChecker", "Update installed"),
            translation_manager.translate(
                "UpdateChecker",
                "QuickFile {version} was installed. Restart QuickFile to use "
                "the new version.",
            ).format(version=installed.version),
        )

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate(
                "UpdateChecker", "Installation failed"
            ),
            str(error),
        )

    runner(
        lambda: installer(
            package.path, result.latest_version, kind=kind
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
