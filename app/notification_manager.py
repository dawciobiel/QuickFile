# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os
import logging

from PyQt6.QtCore import QObject, QUrl
from PyQt6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

try:
    from PyQt6.QtMultimedia import QSoundEffect
except ImportError:  # pragma: no cover - depends on the Qt build
    QSoundEffect = None

from ui.notification_popup import NotificationPopup
from utils.resource_path import get_resource_path

#: How long an operating-system notification stays on screen (milliseconds).
SYSTEM_NOTIFICATION_TIMEOUT_MS = 5000


def create_sound_effect(path):
    """Build a ``QSoundEffect`` for a bundled ``.wav`` file.

    Returns ``None`` when QtMultimedia is unavailable. Sound creation stays
    lazy: the application must start even on a machine without an audio
    backend.
    """
    if QSoundEffect is None:
        logging.warning(
            "QtMultimedia is unavailable; sound notifications are disabled."
        )
        return None

    sound_effect = QSoundEffect()
    sound_effect.setSource(QUrl.fromLocalFile(get_resource_path(path)))
    return sound_effect


class NotificationManager(QObject):
    def __init__(self, parent_window, settings_manager, sound_factory=None):
        super().__init__()
        self.parent_window = parent_window
        self.settings_manager = settings_manager
        self.notifications = []
        self.padding = 10
        self._system_tray_icon = None
        self._sound_factory = sound_factory or create_sound_effect

        icon_base_path = os.path.join("resources", "icons", "fonts.google.com")
        self.icon_success = get_resource_path(os.path.join(icon_base_path, "library_add_check.svg"))
        self.icon_error = get_resource_path(os.path.join(icon_base_path, "close_tab.svg"))
        self.icon_info = get_resource_path(os.path.join(icon_base_path, "share.svg"))

        sound_base_path = os.path.join("resources", "sounds")
        self._sound_paths = {
            "success": os.path.join(sound_base_path, "success.wav"),
            "error": os.path.join(sound_base_path, "error.wav"),
            "info": os.path.join(sound_base_path, "info.wav"),
        }
        # Created on the first played notification, so a machine without an
        # audio backend never blocks application startup.
        self.sound_success = None
        self.sound_error = None
        self.sound_info = None
        self._sounds_created = False

    def _create_sound_effect(self, path):
        try:
            return self._sound_factory(path)
        except Exception as error:  # noqa: BLE001 - audio is optional
            logging.warning(f"Cannot prepare sound {path}: {error}")
            return None

    def _ensure_sounds(self):
        if self._sounds_created:
            return
        self._sounds_created = True
        self.sound_success = self._create_sound_effect(
            self._sound_paths["success"]
        )
        self.sound_error = self._create_sound_effect(
            self._sound_paths["error"]
        )
        self.sound_info = self._create_sound_effect(
            self._sound_paths["info"]
        )

    def sound_notifications_enabled(self):
        """Whether the user opted in to sound notifications."""
        if not self.settings_manager:
            return False
        return bool(
            self.settings_manager.get_setting(
                "sound_notifications_enabled", True
            )
        )

    def _play_sound(self, name):
        if name not in self._sound_paths:
            return
        if not self.sound_notifications_enabled():
            return

        self._ensure_sounds()
        sound_effect = getattr(self, f"sound_{name}")
        if sound_effect is None:
            return

        try:
            sound_effect.play()
        except Exception as error:  # noqa: BLE001 - audio is optional
            logging.warning(f"Cannot play the {name} sound: {error}")

    def system_notifications_enabled(self):
        """Whether the user opted in to operating-system notifications."""
        if not self.settings_manager:
            return False
        return bool(
            self.settings_manager.get_setting(
                "system_notifications_enabled", False
            )
        )

    def _show_system_notification(self, message, icon):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return False
        app_name = QApplication.applicationName() or "QuickFile"
        if self._system_tray_icon is None:
            self._system_tray_icon = QSystemTrayIcon(
                QApplication.windowIcon(), self
            )
            self._system_tray_icon.setToolTip(app_name)
            self._system_tray_icon.show()
        self._system_tray_icon.showMessage(
            app_name, message, icon, SYSTEM_NOTIFICATION_TIMEOUT_MS
        )
        return True

    def show_notification(
        self,
        message,
        icon_path,
        sound_name,
        level_icon=QSystemTrayIcon.MessageIcon.Information,
        use_system=None,
    ):
        self._play_sound(sound_name)

        if use_system is None:
            use_system = self.system_notifications_enabled()

        if use_system and self._show_system_notification(message, level_icon):
            return

        if not self.parent_window:
            logging.warning("NotificationManager: parent_window is None, cannot show notification.")
            return

        popup = NotificationPopup(message, icon_path, self.parent_window)
        popup.finished.connect(lambda p=popup: self._remove_notification(p))
        
        self.notifications.append(popup)
        self._reposition_notifications()
        
        popup.show_and_fade()

    def show_success(self, message, use_system=None):
        self.show_notification(
            message,
            self.icon_success,
            "success",
            QSystemTrayIcon.MessageIcon.Information,
            use_system=use_system,
        )

    def show_error(self, message, use_system=None):
        self.show_notification(
            message,
            self.icon_error,
            "error",
            QSystemTrayIcon.MessageIcon.Critical,
            use_system=use_system,
        )

    def show_info(self, message, use_system=None):
        self.show_notification(
            message,
            self.icon_info,
            "info",
            QSystemTrayIcon.MessageIcon.Information,
            use_system=use_system,
        )

    def show_blocking_error(self, title, message):
        self._play_sound("error")
        if self.parent_window:
            QMessageBox.critical(self.parent_window, title, message)
        else:
            logging.critical(f"{title}: {message}")

    def _remove_notification(self, popup):
        try:
            self.notifications.remove(popup)
        except ValueError:
            pass
        popup.deleteLater()
        self._reposition_notifications()

    def _reposition_notifications(self):
        if not self.parent_window:
            return

        parent_rect = self.parent_window.geometry()
        screen_rect = QApplication.primaryScreen().availableGeometry()

        base_x = min(parent_rect.right(), screen_rect.right()) - self.padding
        base_y = min(parent_rect.bottom(), screen_rect.bottom()) - self.padding

        y_pos = base_y
        for popup in reversed(self.notifications):
            popup_width = popup.sizeHint().width()
            popup_height = popup.sizeHint().height()
            
            x = base_x - popup_width
            y = y_pos - popup_height
            
            popup.move(x, y)
            
            y_pos -= (popup_height + self.padding)
