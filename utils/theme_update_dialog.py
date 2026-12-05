# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Check for theme updates and install the ones the user confirms.

The feed reader and installer live in ``app.theme_updater``. They and the
thread runner are injectable so tests never touch the network or the disk. The
check is explicit: nothing runs in the background until the user asks for it.
"""

from PyQt6.QtWidgets import QMessageBox

from app.theme_updater import (
    download_and_install,
    find_updates,
    load_theme_index,
)
from app.translation_manager import translation_manager
from app.update_checker import UPDATE_CHANNEL_STABLE, latest_release
from utils.plugin_management_page import run_in_thread_pool


def check_theme_updates_interactive(
    parent,
    theme_manager,
    settings_manager,
    runner=run_in_thread_pool,
    release_reader=latest_release,
    index_loader=load_theme_index,
    installer=download_and_install,
    on_installed=None,
):
    """Read the release feed, offer newer themes and install them."""
    channel = settings_manager.get_setting(
        "update_channel", UPDATE_CHANNEL_STABLE
    )

    def check():
        release = release_reader(channel=channel)
        entries = index_loader(release.tag)
        return (
            find_updates(entries, theme_manager.get_theme_versions(), release.tag),
            release,
        )

    def on_success(outcome):
        updates, release = outcome
        if not updates:
            QMessageBox.information(
                parent,
                translation_manager.translate("ThemeUpdater", "No theme updates"),
                translation_manager.translate(
                    "ThemeUpdater", "All installed themes are up to date."
                ),
            )
            return

        lines = "\n".join(
            "- {id}: {installed} → {available}".format(
                id=update.theme_id,
                installed=update.installed,
                available=update.available,
            )
            for update in updates
        )
        answer = QMessageBox.question(
            parent,
            translation_manager.translate("ThemeUpdater", "Theme updates"),
            translation_manager.translate(
                "ThemeUpdater",
                "The following themes can be updated:\n\n{themes}\n\n"
                "Install them now?",
            ).format(themes=lines),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        _install_updates(
            parent,
            updates,
            theme_manager,
            runner=runner,
            installer=installer,
            on_installed=on_installed,
        )

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate(
                "ThemeUpdater", "Theme update check failed"
            ),
            str(error),
        )

    runner(check, on_success, on_error)


def _install_updates(
    parent, updates, theme_manager, runner, installer, on_installed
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
        theme_manager.refresh()

        if installed:
            updated_ids = {update.theme_id for update in installed}
            current = theme_manager.current_theme_name
            if current in updated_ids:
                theme_manager.apply_theme(current)
            if on_installed is not None:
                on_installed(installed)

        if failures:
            details = "\n".join(
                "- {id}: {error}".format(id=update.theme_id, error=error)
                for update, error in failures
            )
            QMessageBox.warning(
                parent,
                translation_manager.translate(
                    "ThemeUpdater", "Theme updates failed"
                ),
                translation_manager.translate(
                    "ThemeUpdater",
                    "Some themes could not be updated:\n\n{details}",
                ).format(details=details),
            )
            return

        QMessageBox.information(
            parent,
            translation_manager.translate(
                "ThemeUpdater", "Theme updates installed"
            ),
            translation_manager.translate(
                "ThemeUpdater", "Installed {count} theme update(s)."
            ).format(count=len(installed)),
        )

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate(
                "ThemeUpdater", "Theme update failed"
            ),
            str(error),
        )

    runner(install_them, on_success, on_error)
