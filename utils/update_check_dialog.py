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
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from app.binary_update import launch_apply_helper, stage_binary_update
from app.release_assets import archive_name as binary_archive_name
from app.release_download import (
    download_binary_package,
    download_release_package,
)
from app.translation_manager import translation_manager
from app.update_checker import (
    STATUS_UPDATE_AVAILABLE,
    UPDATE_CHANNEL_STABLE,
    check_for_updates,
    result_message,
)
from app.update_installer import (
    INSTALL_FROZEN,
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
    binary_downloader=download_binary_package,
    installer=install_wheel,
    kind_detector=installation_kind,
    choose_path=None,
    binary_asset=binary_archive_name,
    stager=stage_binary_update,
    apply_update=launch_apply_helper,
    close_application=None,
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

        kind = kind_detector()
        is_binary = kind == INSTALL_FROZEN
        if is_binary:
            asset_name = binary_asset(result.latest_version)
        else:
            asset_name = "QuickFile-{}-py3-none-any.whl".format(
                result.latest_version
            )
        file_filter = _download_file_filter(asset_name)

        destination = choose_path(parent, result, asset_name, file_filter)
        if not destination:
            return

        _download_package(
            parent,
            result,
            destination,
            kind=kind,
            is_binary=is_binary,
            runner=runner,
            downloader=downloader,
            binary_downloader=binary_downloader,
            installer=installer,
            stager=stager,
            apply_update=apply_update,
            close_application=close_application,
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
    parent,
    result,
    destination,
    kind,
    is_binary,
    runner,
    downloader,
    binary_downloader,
    installer,
    stager,
    apply_update,
    close_application,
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

        if is_binary:
            _stage_binary_package(
                parent,
                package,
                result,
                runner,
                stager,
                saved,
                apply_update,
                close_application,
            )
            return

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

    def download():
        if is_binary:
            return binary_downloader(
                result.tag, result.latest_version, destination
            )
        return downloader(result.tag, result.latest_version, destination)

    runner(download, on_success, on_error)


def _stage_binary_package(
    parent,
    package,
    result,
    runner,
    stager,
    saved,
    apply_update,
    close_application,
):
    def manual_instructions(staged):
        return translation_manager.translate(
            "UpdateChecker",
            "The update was unpacked and verified. Close QuickFile, "
            "replace {install} with {payload} and start QuickFile again. "
            "A backup of the current installation is at {backup}.",
        ).format(
            install=staged.install_root,
            payload=staged.payload_root,
            backup=staged.backup_root,
        )

    def on_success(staged):
        answer = QMessageBox.question(
            parent,
            translation_manager.translate("UpdateChecker", "Update prepared"),
            manual_instructions(staged)
            + "\n\n"
            + translation_manager.translate(
                "UpdateChecker",
                "Restart QuickFile now to install the update? QuickFile will "
                "close, replace its files and start again.",
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            QMessageBox.information(
                parent,
                translation_manager.translate(
                    "UpdateChecker", "Update prepared"
                ),
                manual_instructions(staged),
            )
            return

        try:
            apply_update(staged)
        except Exception as error:
            QMessageBox.warning(
                parent,
                translation_manager.translate(
                    "UpdateChecker", "Update restart failed"
                ),
                translation_manager.translate(
                    "UpdateChecker",
                    "The update is prepared, but QuickFile could not arrange "
                    "the restart: {error}\n\n{instructions}",
                ).format(
                    error=error, instructions=manual_instructions(staged)
                ),
            )
            return

        if close_application is None:
            _close_for_update(parent)
        else:
            close_application(parent)

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate(
                "UpdateChecker", "Update preparation failed"
            ),
            saved
            + "\n\n"
            + str(error)
            + "\n\n"
            + translation_manager.translate(
                "UpdateChecker",
                "This QuickFile copy is a standalone build. Close QuickFile, "
                "unpack the downloaded archive and replace the current "
                "QuickFile installation with the unpacked files. Start "
                "QuickFile again.",
            ),
        )

    runner(
        lambda: stager(package.path, result.latest_version),
        on_success,
        on_error,
    )


def _close_for_update(parent):
    """Persist the session and close QuickFile so the helper can swap files."""
    persist_state = getattr(parent, "persist_session_state", None)
    if callable(persist_state):
        persist_state()
    close = getattr(parent, "close", None)
    if callable(close):
        close()
        return
    app = QApplication.instance()
    if app is not None:
        app.quit()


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


def _download_file_filter(asset_name):
    """Return the save-dialog filter for the selected release asset."""
    lowered = asset_name.lower()
    if lowered.endswith(".zip"):
        return translation_manager.translate(
            "UpdateChecker", "QuickFile archive (*.zip)"
        )
    if lowered.endswith(".whl"):
        return translation_manager.translate(
            "UpdateChecker", "Python wheel (*.whl)"
        )
    return translation_manager.translate(
        "UpdateChecker", "QuickFile archive (*.tar.gz)"
    )


def _choose_download_path(parent, result, asset_name, file_filter):
    location = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DownloadLocation
    )
    if not location:
        location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.HomeLocation
        )
    suggested = os.path.join(location, asset_name)
    path, _ = QFileDialog.getSaveFileName(
        parent,
        translation_manager.translate("UpdateChecker", "Save release package"),
        suggested,
        file_filter,
    )
    return path
