# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os

from PyQt6 import uic
from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QColor, QPixmap, QIcon, QStandardItemModel, QStandardItem
from PyQt6.QtWidgets import QDialog, QPushButton, QColorDialog, QDialogButtonBox, QCheckBox, QComboBox, QFileDialog, QFrame, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QSpinBox, QSystemTrayIcon, QVBoxLayout, QWidget

from app.application_icon import (
    DEFAULT_APP_ICON,
    bundled_app_icons,
    is_bundled_app_icon,
    is_valid_app_icon_file,
)
from app.remote.auto_lock import (
    MAX_AUTO_LOCK_MINUTES,
    MIN_AUTO_LOCK_MINUTES,
)
from app.resource_installer import (
    bundled_resource_versions,
    default_resources_dir,
    installed_resource_ids,
    read_resource_versions,
    remove_installed_resources,
)
from app.settings_manager import SettingsManager
from app.theme_manager import ThemeManager
from app.translation_manager import translation_manager
from app.task_queue_manager import TaskType
from app.ui_translation import translate_widgets
from utils.plugin_management_page import PluginManagementPage
from utils.resource_path import RESOURCE_FAMILIES, get_resource_path


class SettingsDialog(QDialog):
    def __init__(self, parent, settings_manager: SettingsManager, theme_manager: ThemeManager, notification_manager=None, keychain=None):
        super().__init__(parent)
        uic.loadUi(get_resource_path("ui/settings_dialog.ui"), self)
        translate_widgets(self)
        self.setWindowTitle(translation_manager.translate("SettingsDialog", "Application Settings"))
        self.settings_manager = settings_manager
        self.theme_manager = theme_manager
        self.notification_manager = notification_manager
        self.keychain = keychain
        if self.notification_manager is None and parent is not None:
            self.notification_manager = getattr(
                parent, "notification_manager", None
            )

        self.pages = {}
        self.items = {}
        self.notification_checkboxes = {}

        self._setup_tree_model()
        self._init_ui()
        self._load_current_settings()
        self._refresh_resource_status()
        self._connect_signals()

    def _setup_tree_model(self):
        self.tree_model = QStandardItemModel()
        self.category_tree.setModel(self.tree_model)
        self.category_tree.setHeaderHidden(True)

        general_item = QStandardItem(translation_manager.translate("SettingsDialog", "General"))
        self.items[general_item.text()] = general_item
        self.pages[general_item.text()] = self.general_page
        self.tree_model.appendRow(general_item)

        view_item = QStandardItem(translation_manager.translate("SettingsDialog", "View"))
        self.items[view_item.text()] = view_item
        self.pages[view_item.text()] = self.view_page
        self.tree_model.appendRow(view_item)

        appearance_item = QStandardItem(translation_manager.translate("SettingsDialog", "Appearance"))
        self.items[appearance_item.text()] = appearance_item
        self.pages[appearance_item.text()] = self.appearance_page
        self.tree_model.appendRow(appearance_item)
        
        editors_viewers_item = QStandardItem(translation_manager.translate("SettingsDialog", "Editors and Viewers"))
        self.items[editors_viewers_item.text()] = editors_viewers_item
        self.pages[editors_viewers_item.text()] = self.editors_viewers_page
        self.tree_model.appendRow(editors_viewers_item)
        
        remote_page = QWidget()
        remote_layout = QVBoxLayout(remote_page)
        remote_group = QGroupBox(
            translation_manager.translate("SettingsDialog", "Saved Passwords")
        )
        remote_group_layout = QVBoxLayout(remote_group)
        self.remote_auto_lock_checkbox = QCheckBox(
            translation_manager.translate(
                "SettingsDialog", "Lock saved passwords after inactivity"
            )
        )
        remote_group_layout.addWidget(self.remote_auto_lock_checkbox)
        timeout_row = QHBoxLayout()
        self.remote_auto_lock_timeout_label = QLabel(
            translation_manager.translate(
                "SettingsDialog", "Inactivity timeout:"
            )
        )
        timeout_row.addWidget(self.remote_auto_lock_timeout_label)
        self.remote_auto_lock_minutes_spinbox = QSpinBox()
        self.remote_auto_lock_minutes_spinbox.setRange(
            MIN_AUTO_LOCK_MINUTES, MAX_AUTO_LOCK_MINUTES
        )
        self.remote_auto_lock_minutes_spinbox.setSuffix(
            " " + translation_manager.translate("SettingsDialog", "min")
        )
        timeout_row.addWidget(self.remote_auto_lock_minutes_spinbox)
        timeout_row.addStretch()
        remote_group_layout.addLayout(timeout_row)
        remote_note = QLabel(
            translation_manager.translate(
                "SettingsDialog",
                "Already open remote connections keep their password in "
                "memory until they are closed.",
            )
        )
        remote_note.setWordWrap(True)
        remote_group_layout.addWidget(remote_note)
        self.remote_keychain_checkbox = QCheckBox(
            translation_manager.translate(
                "SettingsDialog",
                "Store the master password in the system keychain",
            )
        )
        remote_group_layout.addWidget(self.remote_keychain_checkbox)
        self.remote_keychain_status_label = QLabel()
        self.remote_keychain_status_label.setWordWrap(True)
        remote_group_layout.addWidget(self.remote_keychain_status_label)
        keychain_note = QLabel(
            translation_manager.translate(
                "SettingsDialog",
                "The master password is saved when the vault is unlocked. "
                "Locking the vault, including the inactivity lock, removes it. "
                "Without a keychain QuickFile asks for the master password.",
            )
        )
        keychain_note.setWordWrap(True)
        remote_group_layout.addWidget(keychain_note)
        remote_layout.addWidget(remote_group)
        remote_layout.addStretch()
        self.stackedWidget.addWidget(remote_page)
        remote_item = QStandardItem(
            translation_manager.translate(
                "SettingsDialog", "Remote Connections"
            )
        )
        self.items[remote_item.text()] = remote_item
        self.pages[remote_item.text()] = remote_page
        self.tree_model.appendRow(remote_item)

        terminal_item = QStandardItem(translation_manager.translate("SettingsDialog", "Terminal"))
        self.items[terminal_item.text()] = terminal_item
        self.pages[terminal_item.text()] = self.terminal_page
        self.tree_model.appendRow(terminal_item)
        
        notifications_item = QStandardItem(translation_manager.translate("SettingsDialog", "Notifications"))
        self.items[notifications_item.text()] = notifications_item
        self.pages[notifications_item.text()] = self.notifications_page
        self.tree_model.appendRow(notifications_item)

        updates_page = QWidget()
        updates_layout = QVBoxLayout(updates_page)
        updates_group = QGroupBox(
            translation_manager.translate("SettingsDialog", "Update Channel")
        )
        updates_group_layout = QVBoxLayout(updates_group)
        self.update_channel_combo = QComboBox()
        self.update_channel_combo.addItem(
            translation_manager.translate("SettingsDialog", "Stable"),
            "stable",
        )
        self.update_channel_combo.addItem(
            translation_manager.translate(
                "SettingsDialog", "Beta (includes pre-releases)"
            ),
            "beta",
        )
        updates_group_layout.addWidget(self.update_channel_combo)
        updates_note = QLabel(
            translation_manager.translate(
                "SettingsDialog",
                "Beta releases may be less stable than official releases.",
            )
        )
        updates_note.setWordWrap(True)
        updates_group_layout.addWidget(updates_note)
        updates_layout.addWidget(updates_group)
        updates_layout.addStretch()
        self.stackedWidget.addWidget(updates_page)
        updates_item = QStandardItem(
            translation_manager.translate("SettingsDialog", "Updates")
        )
        self.items[updates_item.text()] = updates_item
        self.pages[updates_item.text()] = updates_page
        self.tree_model.appendRow(updates_item)

        plugins_page = PluginManagementPage(self)
        self.stackedWidget.addWidget(plugins_page)
        plugins_item = QStandardItem(translation_manager.translate("SettingsDialog", "Plugins"))
        self.items[plugins_item.text()] = plugins_item
        self.pages[plugins_item.text()] = plugins_page
        self.tree_model.appendRow(plugins_item)

    def check_theme_updates(self):
        from utils.theme_update_dialog import check_theme_updates_interactive

        check_theme_updates_interactive(
            self,
            self.theme_manager,
            self.settings_manager,
            on_installed=self._theme_updates_installed,
        )

    def _theme_updates_installed(self, installed):
        self.refresh_themes()

    def check_translation_updates(self):
        from utils.translation_update_dialog import (
            check_translation_updates_interactive,
        )

        check_translation_updates_interactive(
            self,
            translation_manager,
            self.settings_manager,
            on_installed=self._translation_updates_installed,
        )

    def _translation_updates_installed(self, installed):
        """The dialog reloads the manager; a restart repaints every widget."""
        return None

    def check_resource_updates(self):
        from utils.resource_update_dialog import (
            check_resource_updates_interactive,
        )

        check_resource_updates_interactive(
            self,
            self.settings_manager,
            on_installed=self._resource_updates_installed,
        )

    def _resource_updates_installed(self, installed):
        """Refresh the versions label; a restart repaints the resources."""
        self._refresh_resource_status()

    def _refresh_resource_status(self):
        bundled = bundled_resource_versions()
        installed = read_resource_versions(default_resources_dir())
        bundled_label = translation_manager.translate(
            "SettingsDialog", "bundled"
        )
        installed_label = translation_manager.translate(
            "SettingsDialog", "installed"
        )

        lines = []
        for resource_id in RESOURCE_FAMILIES:
            if resource_id in installed:
                line = f"{resource_id} {installed[resource_id]} - {installed_label}"
                if resource_id in bundled:
                    line += f" ({bundled_label} {bundled[resource_id]})"
            elif resource_id in bundled:
                line = f"{resource_id} {bundled[resource_id]} - {bundled_label}"
            else:
                continue
            lines.append(line)

        if not lines:
            self.resource_status_label.setText("")
            return

        header = translation_manager.translate(
            "SettingsDialog", "Resource versions:"
        )
        self.resource_status_label.setText(header + "\n" + "\n".join(lines))

    def restore_bundled_resources(self):
        if not installed_resource_ids(default_resources_dir()):
            QMessageBox.information(
                self,
                translation_manager.translate(
                    "SettingsDialog", "Restore Bundled Resources"
                ),
                translation_manager.translate(
                    "SettingsDialog",
                    "No installed resource packages to remove.",
                ),
            )
            return

        answer = QMessageBox.question(
            self,
            translation_manager.translate(
                "SettingsDialog", "Restore bundled resources?"
            ),
            translation_manager.translate(
                "SettingsDialog",
                "This removes installed icon, image and sound packages and "
                "returns to the files shipped with QuickFile. Restart "
                "QuickFile to apply. Continue?",
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        removed = remove_installed_resources()
        self._refresh_resource_status()
        QMessageBox.information(
            self,
            translation_manager.translate(
                "SettingsDialog", "Resources restored"
            ),
            translation_manager.translate(
                "SettingsDialog",
                "Restored {count} resource package(s). Restart QuickFile to "
                "apply the bundled files.",
            ).format(count=len(removed)),
        )

    def refresh_themes(self):
        selected = self.theme_combo.currentData()
        self.theme_combo.clear()
        for theme_name in self.theme_manager.get_themes():
            self.theme_combo.addItem(theme_name.capitalize(), theme_name)
        index = self.theme_combo.findData(selected)
        if index >= 0:
            self.theme_combo.setCurrentIndex(index)

    def _load_current_settings(self):
        self.current_show_dot_files = self.settings_manager.get_setting("showDotFiles")
        self.current_file_permissions_display_mode = self.settings_manager.get_setting("file_permissions_display_mode")
        self.current_show_permissions_column = self.settings_manager.get_setting("show_permissions_column", True)
        self.current_show_uid_column = self.settings_manager.get_setting("show_uid_column")
        self.current_show_gid_column = self.settings_manager.get_setting("show_gid_column")
        self.current_language_mode = self.settings_manager.get_setting("language_mode")
        self.current_manual_language = self.settings_manager.get_setting("manual_language")
        self.current_theme = self.settings_manager.get_setting("theme", "dark")
        self.current_app_icon = self.settings_manager.get_setting(
            "app_icon", DEFAULT_APP_ICON
        )
        self.current_use_internal_viewer = self.settings_manager.get_setting("use_internal_viewer", True)
        self.current_use_internal_editor = self.settings_manager.get_setting("use_internal_editor", True)
        self.current_viewer_command = self.settings_manager.get_setting("viewer_command")
        self.current_editor_command = self.settings_manager.get_setting("editor_command")
        self.current_use_default_terminal = self.settings_manager.get_setting("use_default_terminal", True)
        self.current_custom_terminal_command = self.settings_manager.get_setting("custom_terminal_command")
        self.current_use_default_admin_terminal = self.settings_manager.get_setting("use_default_admin_terminal", True)
        self.current_custom_admin_terminal_command = self.settings_manager.get_setting("custom_admin_terminal_command")
        self.current_bring_to_front = self.settings_manager.get_setting("bringToFrontOnStartup")
        self.current_insert_selection_text_color = self.settings_manager.get_setting("insert_selection_text_color")
        self.current_insert_selection_font_bold = self.settings_manager.get_setting("insert_selection_font_bold")
        self.current_insert_selection_font_italic = self.settings_manager.get_setting("insert_selection_font_italic")
        self.current_dynamic_refresh_interval = self.settings_manager.get_setting("dynamic_refresh_interval", 2000)
        self.current_sound_notifications = self.settings_manager.get_setting("sound_notifications_enabled", True)
        self.current_system_notifications = self.settings_manager.get_setting("system_notifications_enabled", False)
        self.current_update_channel = self.settings_manager.get_setting("update_channel", "stable")
        try:
            self.current_remote_vault_auto_lock_minutes = int(
                self.settings_manager.get_setting(
                    "remote_vault_auto_lock_minutes", 15
                )
            )
        except (TypeError, ValueError):
            self.current_remote_vault_auto_lock_minutes = 15
        self.current_remote_vault_use_system_keychain = bool(
            self.settings_manager.get_setting(
                "remote_vault_use_system_keychain", False
            )
        )

        self.selected_insert_selection_text_color = self.current_insert_selection_text_color
        
        # Load settings into UI elements
        self.show_dot_files_checkbox.setChecked(self.current_show_dot_files)
        if self.current_file_permissions_display_mode == "symbolic":
            self.symbolic_permissions_radio.setChecked(True)
        else:
            self.numeric_permissions_radio.setChecked(True)
        self.show_permissions_checkbox.setChecked(self.current_show_permissions_column)
        self.show_uid_checkbox.setChecked(self.current_show_uid_column)
        self.show_gid_checkbox.setChecked(self.current_show_gid_column)
        
        index = self.language_combo.findData(self.current_manual_language)
        if index != -1:
            self.language_combo.setCurrentIndex(index)
        if self.current_language_mode == "auto":
            self.auto_language_radio.setChecked(True)
        else:
            self.manual_language_radio.setChecked(True)
            
        index = self.theme_combo.findData(self.current_theme)
        if index != -1:
            self.theme_combo.setCurrentIndex(index)

        self._select_app_icon(self.current_app_icon)
            
        self.use_internal_viewer_checkbox.setChecked(self.current_use_internal_viewer)
        self.use_internal_editor_checkbox.setChecked(self.current_use_internal_editor)
        self.viewer_command_edit.setText(self.current_viewer_command)
        self.editor_command_edit.setText(self.current_editor_command)
        self.viewer_command_edit.setEnabled(not self.current_use_internal_viewer)
        self.editor_command_edit.setEnabled(not self.current_use_internal_editor)
        
        self.use_default_terminal_checkbox.setChecked(self.current_use_default_terminal)
        self.custom_terminal_command_edit.setText(self.current_custom_terminal_command)
        self.custom_terminal_command_edit.setEnabled(not self.current_use_default_terminal)
        
        self.use_default_admin_terminal_checkbox.setChecked(self.current_use_default_admin_terminal)
        self.custom_admin_terminal_command_edit.setText(self.current_custom_admin_terminal_command)
        self.custom_admin_terminal_command_edit.setEnabled(not self.current_use_default_admin_terminal)
        
        self.bring_to_front_checkbox.setChecked(self.current_bring_to_front)
        
        self._update_color_button_icon(self.insert_text_color_button, self.selected_insert_selection_text_color)
        self.insert_font_bold_checkbox.setChecked(self.current_insert_selection_font_bold)
        self.insert_font_italic_checkbox.setChecked(self.current_insert_selection_font_italic)
        
        self.refresh_interval_spinbox.setValue(self.current_dynamic_refresh_interval)
        
        # Load notification settings
        self.sound_notifications_checkbox.setChecked(self.current_sound_notifications)
        self.system_notifications_checkbox.setChecked(self.current_system_notifications)
        update_channel_index = self.update_channel_combo.findData(
            self.current_update_channel
        )
        if update_channel_index != -1:
            self.update_channel_combo.setCurrentIndex(update_channel_index)

        self.remote_auto_lock_checkbox.setChecked(
            self.current_remote_vault_auto_lock_minutes > 0
        )
        self.remote_auto_lock_minutes_spinbox.setValue(
            max(1, self.current_remote_vault_auto_lock_minutes)
        )
        self.remote_auto_lock_minutes_spinbox.setEnabled(
            self.current_remote_vault_auto_lock_minutes > 0
        )
        self.remote_keychain_checkbox.setChecked(
            self.current_remote_vault_use_system_keychain
        )
        for task_type, checkbox in self.notification_checkboxes.items():
            setting_key = f"notify_on_{task_type.name.lower()}"
            checkbox.setChecked(self.settings_manager.get_setting(setting_key, True))

    def _init_ui(self):
        self.language_group.setTitle(translation_manager.translate("SettingsDialog", "Language Settings"))
        self.auto_language_radio.setText(translation_manager.translate("SettingsDialog", "Auto-detect language"))
        self.manual_language_radio.setText(translation_manager.translate("SettingsDialog", "Manual language selection"))
        self.language_combo.addItem("English (en_US)", "en_US")
        self.language_combo.addItem("Polski (pl_PL)", "pl_PL")

        self.check_translation_updates_button = QPushButton(
            translation_manager.translate(
                "SettingsDialog", "Check for Translation Updates"
            )
        )
        self.language_group.layout().addWidget(
            self.check_translation_updates_button
        )
        self.check_translation_updates_button.clicked.connect(
            self.check_translation_updates
        )
        
        self.theme_group.setTitle(translation_manager.translate("SettingsDialog", "Theme"))
        available_themes = self.theme_manager.get_themes()
        for theme_name in available_themes:
            self.theme_combo.addItem(theme_name.capitalize(), theme_name)

        self.check_theme_updates_button = QPushButton(
            translation_manager.translate(
                "SettingsDialog", "Check for Theme Updates"
            )
        )
        self.theme_group.layout().addWidget(self.check_theme_updates_button)
        self.check_theme_updates_button.clicked.connect(
            self.check_theme_updates
        )

        self.resource_group = QGroupBox(
            translation_manager.translate(
                "SettingsDialog", "Icons, Images and Sounds"
            )
        )
        self.resource_group.setLayout(QVBoxLayout(self.resource_group))
        self.resource_status_label = QLabel("")
        self.resource_status_label.setWordWrap(True)
        self.resource_group.layout().addWidget(self.resource_status_label)
        self.check_resource_updates_button = QPushButton(
            translation_manager.translate(
                "SettingsDialog", "Check for Resource Updates"
            )
        )
        self.resource_group.layout().addWidget(
            self.check_resource_updates_button
        )
        self.check_resource_updates_button.clicked.connect(
            self.check_resource_updates
        )
        self.restore_resources_button = QPushButton(
            translation_manager.translate(
                "SettingsDialog", "Restore Bundled Resources"
            )
        )
        self.resource_group.layout().addWidget(self.restore_resources_button)
        self.restore_resources_button.clicked.connect(
            self.restore_bundled_resources
        )
        self.appearance_page.layout().insertWidget(1, self.resource_group)

        self.app_icon_group = QGroupBox(
            translation_manager.translate("SettingsDialog", "Application Icon")
        )
        self.app_icon_group.setLayout(QVBoxLayout(self.app_icon_group))
        app_icon_note = QLabel(
            translation_manager.translate(
                "SettingsDialog",
                "Choose the icon used for the QuickFile window and application.",
            )
        )
        app_icon_note.setWordWrap(True)
        self.app_icon_group.layout().addWidget(app_icon_note)
        app_icon_row = QHBoxLayout()
        self.app_icon_combo = QComboBox()
        self.app_icon_combo.setIconSize(QSize(32, 32))
        for path in bundled_app_icons():
            if path == DEFAULT_APP_ICON:
                label = translation_manager.translate(
                    "SettingsDialog", "Default (app_icon.ico)"
                )
            else:
                label = os.path.basename(path)
            self.app_icon_combo.addItem(
                QIcon(get_resource_path(path)), label, path
            )
        app_icon_row.addWidget(self.app_icon_combo, 1)
        self.choose_custom_app_icon_button = QPushButton(
            translation_manager.translate(
                "SettingsDialog", "Choose Custom Icon..."
            )
        )
        self.choose_custom_app_icon_button.clicked.connect(
            self._choose_custom_app_icon
        )
        app_icon_row.addWidget(self.choose_custom_app_icon_button)
        self.app_icon_group.layout().addLayout(app_icon_row)
        self.appearance_page.layout().insertWidget(1, self.app_icon_group)

        self.external_editors_group.setTitle(translation_manager.translate("SettingsDialog", "External Editors"))
        self.use_internal_viewer_checkbox.setText(translation_manager.translate("SettingsDialog", "Use built-in viewer (F3)"))
        self.use_internal_editor_checkbox.setText(translation_manager.translate("SettingsDialog", "Use built-in editor (F4)"))
        self.viewer_label.setText(translation_manager.translate("SettingsDialog", "External Viewer (F3):"))
        self.editor_label.setText(translation_manager.translate("SettingsDialog", "Editor (F4):"))

        self.terminal_group.setTitle(translation_manager.translate("SettingsDialog", "Terminal"))
        self.use_default_terminal_checkbox.setText(translation_manager.translate("SettingsDialog", "Use system default terminal"))
        self.custom_terminal_label.setText(translation_manager.translate("SettingsDialog", "Custom command:"))

        self.admin_terminal_group.setTitle(translation_manager.translate("SettingsDialog", "Admin Terminal"))
        self.use_default_admin_terminal_checkbox.setText(translation_manager.translate("SettingsDialog", "Use system default admin terminal"))
        self.custom_admin_terminal_label.setText(translation_manager.translate("SettingsDialog", "Custom command:"))

        self.startup_group.setTitle(translation_manager.translate("SettingsDialog", "Startup"))
        self.bring_to_front_checkbox.setText(translation_manager.translate("SettingsDialog", "Bring window to front on startup"))

        self.dot_files_group.setTitle(translation_manager.translate("SettingsDialog", "Hidden Files (Dot Files)"))
        self.show_dot_files_checkbox.setText(translation_manager.translate("SettingsDialog", "Show files and folders starting with '.'"))
        
        self.permissions_group.setTitle(translation_manager.translate("SettingsDialog", "File Permissions Display"))
        self.symbolic_permissions_radio.setText(translation_manager.translate("SettingsDialog", "Symbolic (rwx)"))
        self.numeric_permissions_radio.setText(translation_manager.translate("SettingsDialog", "Numeric (755)"))

        self.columns_group.setTitle(translation_manager.translate("SettingsDialog", "Column Visibility"))
        self.show_permissions_checkbox.setText(translation_manager.translate("SettingsDialog", "Show Permissions Column"))
        self.show_uid_checkbox.setText(translation_manager.translate("SettingsDialog", "Show UID Column"))
        self.show_gid_checkbox.setText(translation_manager.translate("SettingsDialog", "Show GID Column"))

        self.dynamic_refresh_group.setTitle(translation_manager.translate("SettingsDialog", "Dynamic Refresh"))
        self.refresh_interval_label.setText(translation_manager.translate("SettingsDialog", "Refresh interval (ms):"))

        self.insert_selection_group.setTitle(translation_manager.translate("SettingsDialog", "Insert Selection Style"))
        self.label.setText(translation_manager.translate("SettingsDialog", "Text Color:"))
        self.insert_font_bold_checkbox.setText(translation_manager.translate("SettingsDialog", "Bold"))
        self.insert_font_italic_checkbox.setText(translation_manager.translate("SettingsDialog", "Italic"))
        self.insert_text_color_button.setFixedSize(QSize(30, 20))

        self.notifications_group.setTitle(translation_manager.translate("SettingsDialog", "Notifications"))
        
        # Create sound notification checkbox
        self.sound_notifications_checkbox = QCheckBox(translation_manager.translate("SettingsDialog", "Enable sound notifications"))
        self.notifications_group.layout().addWidget(self.sound_notifications_checkbox)

        # Create system notification checkbox
        self.system_notifications_checkbox = QCheckBox(translation_manager.translate("SettingsDialog", "Use system notifications"))
        self.notifications_group.layout().addWidget(self.system_notifications_checkbox)

        # Show whether the OS notification area is available at all.
        self.system_tray_status_label = QLabel("")
        self.system_tray_status_label.setWordWrap(True)
        self.notifications_group.layout().addWidget(self.system_tray_status_label)

        # The user can verify the selected channel without running a task.
        self.test_notification_button = QPushButton(
            translation_manager.translate(
                "SettingsDialog", "Send test notification"
            )
        )
        self.test_notification_button.setEnabled(
            self.notification_manager is not None
        )
        self.notifications_group.layout().addWidget(
            self.test_notification_button
        )
        self._update_system_tray_status()
        
        # Add separator
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        self.notifications_group.layout().addWidget(line)

        # Add description label
        description_label = QLabel(translation_manager.translate("SettingsDialog", "The following settings control both sound and popup notifications:"))
        description_label.setWordWrap(True)
        self.notifications_group.layout().addWidget(description_label)
        
        # Dynamically create checkboxes for each task type
        for task_type in TaskType:
            task_name = task_type.name.replace('_', ' ').title()
            translated_task = translation_manager.translate("TaskType", task_name)
            checkbox = QCheckBox(translation_manager.translate(
                "SettingsDialog", "Notify on '{task}' completion").format(task=translated_task))
            self.notifications_group.layout().addWidget(checkbox)
            self.notification_checkboxes[task_type] = checkbox

        self.buttonBox.button(QDialogButtonBox.StandardButton.Save).setText(translation_manager.translate("SettingsDialog", "Save"))
        self.buttonBox.button(QDialogButtonBox.StandardButton.Cancel).setText(translation_manager.translate("SettingsDialog", "Cancel"))

        self.category_tree.setCurrentIndex(self.tree_model.index(0, 0))
        self._refresh_keychain_status()

    def _refresh_keychain_status(self):
        """Shows whether the opt-in keychain can actually be used here."""
        if self.keychain is None:
            self.remote_keychain_status_label.hide()
            return
        if self.keychain.available():
            text = translation_manager.translate(
                "SettingsDialog", "System keychain: {backend}"
            ).format(backend=self.keychain.backend_label())
        else:
            text = translation_manager.translate(
                "SettingsDialog",
                "The system keychain is unavailable; QuickFile asks for the "
                "master password.",
            )
        self.remote_keychain_status_label.setText(text)
        self.remote_keychain_status_label.show()

    def _connect_signals(self):
        self.category_tree.selectionModel().currentRowChanged.connect(self.change_page)
        self.use_internal_viewer_checkbox.stateChanged.connect(
            lambda state: self.viewer_command_edit.setEnabled(state == Qt.CheckState.Unchecked.value))
        self.use_internal_editor_checkbox.stateChanged.connect(
            lambda state: self.editor_command_edit.setEnabled(state == Qt.CheckState.Unchecked.value))
        self.use_default_terminal_checkbox.stateChanged.connect(
            lambda state: self.custom_terminal_command_edit.setEnabled(state == Qt.CheckState.Unchecked.value))
        self.use_default_admin_terminal_checkbox.stateChanged.connect(
            lambda state: self.custom_admin_terminal_command_edit.setEnabled(state == Qt.CheckState.Unchecked.value))
        self.insert_text_color_button.clicked.connect(self._pick_insert_text_color)
        self.remote_auto_lock_checkbox.toggled.connect(
            self.remote_auto_lock_minutes_spinbox.setEnabled
        )
        self.test_notification_button.clicked.connect(
            self._send_test_notification
        )
        self.buttonBox.accepted.connect(self.accept)
        self.buttonBox.rejected.connect(self.reject)

    def change_page(self, current, previous):
        item = self.tree_model.itemFromIndex(current)
        if item.text() in self.pages:
            self.stackedWidget.setCurrentWidget(self.pages[item.text()])

    def _update_system_tray_status(self):
        if QSystemTrayIcon.isSystemTrayAvailable():
            text = translation_manager.translate(
                "SettingsDialog", "System tray is available."
            )
        else:
            text = translation_manager.translate(
                "SettingsDialog",
                "System tray is unavailable; in-app notifications will be used.",
            )
        self.system_tray_status_label.setText(text)

    def _send_test_notification(self):
        if self.notification_manager is None:
            return
        self.notification_manager.show_info(
            translation_manager.translate(
                "SettingsDialog",
                "This is a test notification from QuickFile.",
            ),
            use_system=self.system_notifications_checkbox.isChecked(),
        )

    def _update_color_button_icon(self, button: QPushButton, color_hex: str):
        pixmap = QPixmap(button.size())
        pixmap.fill(QColor(color_hex))
        button.setIcon(QIcon(pixmap))

    def _pick_insert_text_color(self):
        color = QColorDialog.getColor(QColor(self.selected_insert_selection_text_color), self)
        if color.isValid():
            self.selected_insert_selection_text_color = color.name()
            self._update_color_button_icon(self.insert_text_color_button, self.selected_insert_selection_text_color)

    def _remove_custom_app_icon_choices(self):
        for index in range(self.app_icon_combo.count() - 1, -1, -1):
            if not is_bundled_app_icon(self.app_icon_combo.itemData(index)):
                self.app_icon_combo.removeItem(index)

    def _add_custom_app_icon_choice(self, path):
        self._remove_custom_app_icon_choices()
        label = translation_manager.translate(
            "SettingsDialog", "Custom: {filename}"
        ).format(filename=os.path.basename(path))
        self.app_icon_combo.addItem(QIcon(path), label, path)
        return self.app_icon_combo.count() - 1

    def _select_app_icon(self, value):
        index = self.app_icon_combo.findData(value)
        if index < 0 and isinstance(value, str) and value:
            candidate = os.path.expanduser(value)
            if os.path.isabs(candidate) and is_valid_app_icon_file(candidate):
                index = self._add_custom_app_icon_choice(candidate)
        if index < 0:
            index = self.app_icon_combo.findData(DEFAULT_APP_ICON)
        if index >= 0:
            self.app_icon_combo.setCurrentIndex(index)

    def _choose_custom_app_icon(self):
        current = self.app_icon_combo.currentData()
        start_dir = ""
        if isinstance(current, str) and os.path.isabs(current):
            start_dir = os.path.dirname(current)
        path, _ = QFileDialog.getOpenFileName(
            self,
            translation_manager.translate(
                "SettingsDialog", "Choose Application Icon"
            ),
            start_dir,
            translation_manager.translate(
                "SettingsDialog",
                "Image files (*.png *.jpg *.jpeg *.ico *.bmp *.gif *.svg "
                "*.webp *.icns);;All files (*)",
            ),
        )
        if not path:
            return
        if not is_valid_app_icon_file(path):
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "SettingsDialog", "Choose Application Icon"
                ),
                translation_manager.translate(
                    "SettingsDialog",
                    "The selected file is not a valid icon image.",
                ),
            )
            return
        index = self._add_custom_app_icon_choice(path)
        self.app_icon_combo.setCurrentIndex(index)

    def get_settings(self):
        settings = {
            "showDotFiles": self.show_dot_files_checkbox.isChecked(),
            "file_permissions_display_mode": "symbolic" if self.symbolic_permissions_radio.isChecked() else "numeric",
            "show_permissions_column": self.show_permissions_checkbox.isChecked(),
            "show_uid_column": self.show_uid_checkbox.isChecked(),
            "show_gid_column": self.show_gid_checkbox.isChecked(),
            "language_mode": "auto" if self.auto_language_radio.isChecked() else "manual",
            "manual_language": self.language_combo.currentData(),
            "theme": self.theme_combo.currentData(),
            "app_icon": (
                self.app_icon_combo.currentData() or DEFAULT_APP_ICON
            ),
            "use_internal_viewer": self.use_internal_viewer_checkbox.isChecked(),
            "use_internal_editor": self.use_internal_editor_checkbox.isChecked(),
            "viewer_command": self.viewer_command_edit.text(),
            "editor_command": self.editor_command_edit.text(),
            "use_default_terminal": self.use_default_terminal_checkbox.isChecked(),
            "custom_terminal_command": self.custom_terminal_command_edit.text(),
            "use_default_admin_terminal": self.use_default_admin_terminal_checkbox.isChecked(),
            "custom_admin_terminal_command": self.custom_admin_terminal_command_edit.text(),
            "bringToFrontOnStartup": self.bring_to_front_checkbox.isChecked(),
            "insert_selection_text_color": self.selected_insert_selection_text_color,
            "insert_selection_font_bold": self.insert_font_bold_checkbox.isChecked(),
            "insert_selection_font_italic": self.insert_font_italic_checkbox.isChecked(),
            "dynamic_refresh_interval": self.refresh_interval_spinbox.value(),
            "sound_notifications_enabled": self.sound_notifications_checkbox.isChecked(),
            "system_notifications_enabled": self.system_notifications_checkbox.isChecked(),
            "update_channel": self.update_channel_combo.currentData(),
            "remote_vault_auto_lock_minutes": (
                self.remote_auto_lock_minutes_spinbox.value()
                if self.remote_auto_lock_checkbox.isChecked()
                else 0
            ),
            "remote_vault_use_system_keychain": (
                self.remote_keychain_checkbox.isChecked()
            ),
        }
        
        # Add dynamic notification settings
        for task_type, checkbox in self.notification_checkboxes.items():
            setting_key = f"notify_on_{task_type.name.lower()}"
            settings[setting_key] = checkbox.isChecked()
            
        return settings
