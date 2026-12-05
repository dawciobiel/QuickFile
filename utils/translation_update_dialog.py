# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Check for translation updates and install the ones the user confirms.

The feed reader and installer live in ``app.translation_updater``. They and the
thread runner are injectable so tests never touch the network or the disk. The
check is explicit: nothing runs in the background until the user asks for it.
"""

from PyQt6.QtWidgets import QMessageBox

from app.translation_manager import translation_manager
from app.translation_updater import (
    download_and_install,
    find_updates,
    load_translation_index,
)
from app.update_checker import UPDATE_CHANNEL_STABLE, latest_release
from utils.plugin_management_page import run_in_thread_pool


def check_translation_updates_interactive(
    parent,
    translation_manager_instance,
    settings_manager,
    runner=run_in_thread_pool,
    release_reader=latest_release,
    index_loader=load_translation_index,
    installer=download_and_install,
    on_installed=None,
):
    """Read the release feed, offer newer translations and install them."""
    channel = settings_manager.get_setting(
        "update_channel", UPDATE_CHANNEL_STABLE
    )

    def check():
        release = release_reader(channel=channel)
        entries = index_loader(release.tag)
        return (
            find_updates(
                entries,
                translation_manager_instance.get_translation_versions(),
                release.tag,
            ),
            release,
        )

    def on_success(outcome):
        updates, release = outcome
        if not updates:
            QMessageBox.information(
                parent,
                translation_manager.translate(
                    "TranslationUpdater", "No translation updates"
                ),
                translation_manager.translate(
                    "TranslationUpdater",
                    "All installed translations are up to date.",
                ),
            )
            return

        lines = "\n".join(
            "- {id}: {installed} → {available}".format(
                id=update.translation_id,
                installed=update.installed,
                available=update.available,
            )
            for update in updates
        )
        answer = QMessageBox.question(
            parent,
            translation_manager.translate(
                "TranslationUpdater", "Translation updates"
            ),
            translation_manager.translate(
                "TranslationUpdater",
                "The following translations can be updated:\n\n"
                "{translations}\n\nInstall them now?",
            ).format(translations=lines),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        _install_updates(
            parent,
            updates,
            translation_manager_instance,
            runner=runner,
            installer=installer,
            on_installed=on_installed,
        )

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate(
                "TranslationUpdater", "Translation update check failed"
            ),
            str(error),
        )

    runner(check, on_success, on_error)


def _install_updates(
    parent,
    updates,
    translation_manager_instance,
    runner,
    installer,
    on_installed,
):
    def install_them():
        installed = []
        failures = []
        for update in updates:
            try:
                installed.append(installer(update))
            except Exception as error:  # noqa: BLE001 - one failure must not stop the batch
                failures.append((update, error))
        return installed, failures

    def on_success(outcome):
        installed, failures = outcome
        if installed:
            translation_manager_instance.reload()
            if on_installed is not None:
                on_installed(installed)

        if failures:
            details = "\n".join(
                "- {id}: {error}".format(
                    id=update.translation_id, error=error
                )
                for update, error in failures
            )
            QMessageBox.warning(
                parent,
                translation_manager.translate(
                    "TranslationUpdater", "Translation updates failed"
                ),
                translation_manager.translate(
                    "TranslationUpdater",
                    "Some translations could not be updated:\n\n{details}",
                ).format(details=details),
            )
            return

        QMessageBox.information(
            parent,
            translation_manager.translate(
                "TranslationUpdater", "Translation updates installed"
            ),
            translation_manager.translate(
                "TranslationUpdater",
                "Installed {count} translation update(s). "
                "Restart QuickFile to apply them.",
            ).format(count=len(installed)),
        )

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate(
                "TranslationUpdater", "Translation update failed"
            ),
            str(error),
        )

    runner(install_them, on_success, on_error)
