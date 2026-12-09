# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Render a documentation screenshot of the main window.

The window is built with the same components as ``main.py`` so the capture
reflects a real application start, including plugins and the saved theme.
Screenshots belong in ``docs/screenshots`` and are never shipped with the
application.
"""

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

from PyQt6.QtCore import QTimer  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from app.background_task_manager import BackgroundTaskManager  # noqa: E402
from app.file_association_manager import FileAssociationManager  # noqa: E402
from app.notification_manager import NotificationManager  # noqa: E402
from app.plugin_manager import PluginManager  # noqa: E402
from app.settings_manager import SettingsManager  # noqa: E402
from app.task_queue_manager import TaskQueueManager  # noqa: E402
from app.ui_translation import install_qt_translations  # noqa: E402
from file_operations.directory_synchronizer import DirectorySynchronizer  # noqa: E402
from file_operations.file_manager import FileManager  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402


def generate_screenshot(
    output_path: Path,
    theme: str | None = None,
    width: int = 1280,
    height: int = 800,
    delay_ms: int = 800,
) -> None:
    """Show the main window, save a PNG and exit the Qt event loop."""
    app = QApplication(sys.argv)
    install_qt_translations(app)

    background_task_manager = BackgroundTaskManager()
    file_manager = FileManager()
    directory_synchronizer = DirectorySynchronizer()
    plugin_manager = PluginManager()
    settings_manager = SettingsManager()
    notification_manager = NotificationManager(None, settings_manager)
    file_association_manager = FileAssociationManager()

    app.aboutToQuit.connect(plugin_manager.shutdown)

    task_queue_manager = TaskQueueManager(
        file_manager=file_manager,
        directory_synchronizer=directory_synchronizer,
        plugin_manager=plugin_manager,
        background_task_manager=background_task_manager,
    )

    window = MainWindow(
        background_task_manager=background_task_manager,
        task_queue_manager=task_queue_manager,
        file_manager=file_manager,
        directory_synchronizer=directory_synchronizer,
        notification_manager=notification_manager,
        file_association_manager=file_association_manager,
    )
    notification_manager.parent_window = window

    # A fixed size keeps documentation screenshots consistent across runs.
    window.resize(width, height)
    window.show()
    window.raise_()
    window.activateWindow()

    selected_theme = theme or settings_manager.get_setting("theme", "dark")
    window.theme_manager.apply_theme(selected_theme)

    def capture_and_exit() -> None:
        app.processEvents()
        output_path.parent.mkdir(parents=True, exist_ok=True)

        pixmap = window.grab()
        if pixmap.save(str(output_path), "PNG"):
            print(f"[OK] Screenshot saved: {output_path}")
        else:
            print(
                f"[ERROR] Could not save file: {output_path}",
                file=sys.stderr,
            )

        app.quit()

    QTimer.singleShot(delay_ms, capture_and_exit)
    sys.exit(app.exec())


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a documentation screenshot of the main window."
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=PROJECT_ROOT / "docs" / "screenshots" / "application-main-window.png",
        help="PNG output path (default: docs/screenshots/application-main-window.png)",
    )
    parser.add_argument(
        "-t",
        "--theme",
        type=str,
        default=None,
        help="Theme to force (for example dark or light); defaults to the saved theme.",
    )
    parser.add_argument(
        "--width", type=int, default=1280, help="Window width in pixels"
    )
    parser.add_argument(
        "--height", type=int, default=800, help="Window height in pixels"
    )
    parser.add_argument(
        "--delay",
        type=int,
        default=800,
        help="Delay in milliseconds before the capture (UI and theme loading)",
    )

    args = parser.parse_args()
    generate_screenshot(
        output_path=args.output,
        theme=args.theme,
        width=args.width,
        height=args.height,
        delay_ms=args.delay,
    )


if __name__ == "__main__":
    main()
