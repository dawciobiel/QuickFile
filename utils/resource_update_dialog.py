# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Check for icon and image updates and install the ones the user confirms.

The feed reader and installer live in ``app.resource_updater``. They and the
thread runner are injectable so tests never touch the network or the disk. The
check is explicit: nothing runs in the background until the user asks for it.
"""

from PyQt6.QtWidgets import QMessageBox

from app.resource_installer import effective_resource_versions
from app.resource_updater import (
    download_and_install,
    find_updates,
    load_resource_index,
)
from app.translation_manager import translation_manager
from app.update_checker import UPDATE_CHANNEL_STABLE, latest_release
from utils.plugin_management_page import run_in_thread_pool


def check_resource_updates_interactive(
    parent,
    settings_manager,
    runner=run_in_thread_pool,
    release_reader=latest_release,
    index_loader=load_resource_index,
    installer=download_and_install,
    versions_reader=effective_resource_versions,
    on_installed=None,
):
    """Read the release feed, offer newer resources and install them."""
    channel = settings_manager.get_setting(
        "update_channel", UPDATE_CHANNEL_STABLE
    )

    def check():
        release = release_reader(channel=channel)
        entries = index_loader(release.tag)
        return (
            find_updates(entries, versions_reader(), release.tag),
            release,
        )

    def on_success(outcome):
        updates, release = outcome
        if not updates:
            QMessageBox.information(
                parent,
                translation_manager.translate(
                    "ResourceUpdater", "No resource updates"
                ),
                translation_manager.translate(
                    "ResourceUpdater",
                    "All installed resources are up to date.",
                ),
            )
            return

        lines = "\n".join(
            "- {id}: {installed} → {available}".format(
                id=update.resource_id,
                installed=update.installed,
                available=update.available,
            )
            for update in updates
        )
        answer = QMessageBox.question(
            parent,
            translation_manager.translate(
                "ResourceUpdater", "Resource updates"
            ),
            translation_manager.translate(
                "ResourceUpdater",
                "The following resources can be updated:\n\n"
                "{resources}\n\nInstall them now?",
            ).format(resources=lines),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        _install_updates(
            parent,
            updates,
            runner=runner,
            installer=installer,
            on_installed=on_installed,
        )

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate(
                "ResourceUpdater", "Resource update check failed"
            ),
            str(error),
        )

    runner(check, on_success, on_error)


def _install_updates(
    parent,
    updates,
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
        if installed and on_installed is not None:
            on_installed(installed)

        if failures:
            details = "\n".join(
                "- {id}: {error}".format(
                    id=update.resource_id, error=error
                )
                for update, error in failures
            )
            QMessageBox.warning(
                parent,
                translation_manager.translate(
                    "ResourceUpdater", "Resource updates failed"
                ),
                translation_manager.translate(
                    "ResourceUpdater",
                    "Some resources could not be updated:\n\n{details}",
                ).format(details=details),
            )
            return

        QMessageBox.information(
            parent,
            translation_manager.translate(
                "ResourceUpdater", "Resource updates installed"
            ),
            translation_manager.translate(
                "ResourceUpdater",
                "Installed {count} resource update(s). "
                "Restart QuickFile to apply them.",
            ).format(count=len(installed)),
        )

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate(
                "ResourceUpdater", "Resource update failed"
            ),
            str(error),
        )

    runner(install_them, on_success, on_error)
