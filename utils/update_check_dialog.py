# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Show the application update check without blocking the window.

The check itself lives in ``app.update_checker``. The runner and the checker
are injectable so tests can run synchronously and never touch the network.
"""

from PyQt6.QtWidgets import QMessageBox

from app.translation_manager import translation_manager
from app.update_checker import check_for_updates, result_message
from utils.plugin_management_page import run_in_thread_pool


def check_for_updates_interactive(
    parent,
    current_version,
    runner=run_in_thread_pool,
    checker=check_for_updates,
):
    """Run ``checker`` in the background and report the outcome."""

    def on_success(result):
        title, message = result_message(result)
        QMessageBox.information(parent, title, message)

    def on_error(error):
        QMessageBox.warning(
            parent,
            translation_manager.translate("UpdateChecker", "Update check failed"),
            str(error),
        )

    runner(lambda: checker(current_version), on_success, on_error)
