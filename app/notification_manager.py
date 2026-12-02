# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os
import logging
from PyQt6.QtCore import QObject
# from PyQt6.QtMultimedia import QSoundEffect # Temporarily disabled
from PyQt6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon
from ui.notification_popup import NotificationPopup
from utils.resource_path import get_resource_path

#: How long an operating-system notification stays on screen (milliseconds).
SYSTEM_NOTIFICATION_TIMEOUT_MS = 5000

class NotificationManager(QObject):
    def __init__(self, parent_window, settings_manager):
        super().__init__()
        self.parent_window = parent_window
        self.settings_manager = settings_manager
        self.notifications = []
        self.padding = 10
        self._system_tray_icon = None

        icon_base_path = os.path.join("resources", "icons", "fonts.google.com")
        self.icon_success = get_resource_path(os.path.join(icon_base_path, "library_add_check.svg"))
        self.icon_error = get_resource_path(os.path.join(icon_base_path, "close_tab.svg"))
        self.icon_info = get_resource_path(os.path.join(icon_base_path, "share.svg"))

        # Temporarily disable sound to avoid blocking issues
        self.sound_success = None
        self.sound_error = None
        self.sound_info = None
        logging.warning("Sound notifications are temporarily disabled due to initialization issues.")

    def _create_sound_effect(self, path):
        # sound_effect = QSoundEffect()
        # sound_effect.setSource(QUrl.fromLocalFile(get_resource_path(path)))
        # return sound_effect
        return None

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
        sound_effect,
        level_icon=QSystemTrayIcon.MessageIcon.Information,
        use_system=None,
    ):
        # if self.settings_manager.get_setting("sound_notifications_enabled", True) and sound_effect:
        #     sound_effect.play()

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
            self.sound_success,
            QSystemTrayIcon.MessageIcon.Information,
            use_system=use_system,
        )

    def show_error(self, message, use_system=None):
        self.show_notification(
            message,
            self.icon_error,
            self.sound_error,
            QSystemTrayIcon.MessageIcon.Critical,
            use_system=use_system,
        )

    def show_info(self, message, use_system=None):
        self.show_notification(
            message,
            self.icon_info,
            self.sound_info,
            QSystemTrayIcon.MessageIcon.Information,
            use_system=use_system,
        )

    def show_blocking_error(self, title, message):
        # if self.settings_manager.get_setting("sound_notifications_enabled", True) and self.sound_error:
        #     self.sound_error.play()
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
