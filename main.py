# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import logging
import multiprocessing
import os
import sys

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from app.admin_relaunch import (
    RELAUNCH_ACK_LIFETIME_MS,
    extract_ack_path,
    remove_ack,
    write_ack,
)
from app.binary_update import (
    APPLY_UPDATE_ARGUMENT,
    binary_install_root,
    cleanup_staged_updates,
    run_apply_command,
)
from app.background_task_manager import BackgroundTaskManager
from app.plugin_manager import PluginManager
from app.task_queue_manager import TaskQueueManager
from app.notification_manager import NotificationManager
from app.file_association_manager import FileAssociationManager
from app.settings_manager import SettingsManager
from app.ui_translation import install_qt_translations
from file_operations.directory_synchronizer import DirectorySynchronizer
from file_operations.file_manager import FileManager
from ui.main_window import MainWindow


def setup_logging():
    log_dir = "logs"
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)

    # Configure root logger
    # force=True ensures that we overwrite any existing configuration
    logging.basicConfig(
        level=logging.DEBUG,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(os.path.join(log_dir, "main.log"), mode='w'),
            logging.StreamHandler()
        ],
        force=True
    )

    # Suppress overly verbose logs from PyQt6.uic
    logging.getLogger("PyQt6.uic.uiparser").setLevel(logging.WARNING)
    logging.getLogger("PyQt6.uic.properties").setLevel(logging.WARNING)

    logging.info("Logging configured successfully.")  # Test log


def _cleanup_staged_updates():
    """Remove staging left by an update applied before this start."""
    if not getattr(sys, "frozen", False):
        return
    try:
        cleanup_staged_updates(binary_install_root())
    except Exception:
        logging.debug("Could not clean up staged updates", exc_info=True)


def main():
    ack_path, sys.argv[:] = extract_ack_path(sys.argv)
    setup_logging()
    logging.info("Application started.")
    _cleanup_staged_updates()

    try:
        app = QApplication(sys.argv)
        install_qt_translations(app)

        # Initialize core components
        background_task_manager = BackgroundTaskManager()
        logging.info(f"Multithreading with maximum {background_task_manager.thread_pool.maxThreadCount()} threads.")

        file_manager = FileManager()
        directory_synchronizer = DirectorySynchronizer()
        plugin_manager = PluginManager()
        settings_manager = SettingsManager()
        
        # We need to create a dummy parent for NotificationManager first,
        # because MainWindow needs it, but it needs MainWindow as a parent.
        # We'll assign the real parent after MainWindow is created.
        notification_manager = NotificationManager(None, settings_manager)
        
        file_association_manager = FileAssociationManager()

        # Connect shutdown signals
        app.aboutToQuit.connect(plugin_manager.shutdown)

        task_queue_manager = TaskQueueManager(
            file_manager=file_manager,
            directory_synchronizer=directory_synchronizer,
            plugin_manager=plugin_manager,
            background_task_manager=background_task_manager
        )

        window = MainWindow(
            background_task_manager=background_task_manager,
            task_queue_manager=task_queue_manager,
            file_manager=file_manager,
            directory_synchronizer=directory_synchronizer,
            notification_manager=notification_manager,
            file_association_manager=file_association_manager
        )
        
        # Now set the real parent for the notification manager
        notification_manager.parent_window = window

        # Restore interrupted remote uploads; they start as soon as the
        # remote connection they target is opened in this run.
        window.task_queue_manager.restore_remote_transfers(
            window.folder_browser.remote_transfers.state_store
        )

        window.show()
        window.raise_()
        window.activateWindow()

        # Tell the instance that launched us with elevated rights that the
        # new window is actually up. Without this it has to close blindly.
        if ack_path and not write_ack(ack_path):
            logging.warning("Could not write relaunch acknowledgement: %s", ack_path)
        elif ack_path:
            QTimer.singleShot(
                RELAUNCH_ACK_LIFETIME_MS, lambda: remove_ack(ack_path)
            )
        
        # Apply theme after the window is shown and the event loop is running
        theme_name = window.settings_manager.get_setting("theme", "dark")
        window.theme_manager.apply_theme(theme_name)

        sys.exit(app.exec())

    except Exception as e:
        logging.critical("Unhandled exception:", exc_info=True)
        # Optionally, show a critical error dialog to the user
        # from PyQt6.QtWidgets import QMessageBox
        # QMessageBox.critical(None, "Critical Error", f"An unhandled exception occurred: {e}\n\nPlease check the logs for details.")
        sys.exit(1)


def run():
    """Start QuickFile, enabling multiprocessing in frozen builds.

    Without ``freeze_support`` a Windows or macOS PyInstaller build starts a
    new copy of the application for every sandboxed plugin process. That copy
    starts more plugin processes, so the binary appears to hang and fights
    with itself over the plugin directory.
    """
    multiprocessing.freeze_support()
    if APPLY_UPDATE_ARGUMENT in sys.argv:
        sys.exit(run_apply_command(sys.argv))
    main()


if __name__ == "__main__":
    run()
