# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

from PyQt6 import uic
from PyQt6.QtWidgets import QDialog, QDialogButtonBox

from app.translation_manager import translation_manager
from app.ui_translation import translate_widgets
from utils.resource_path import get_resource_path

CONFLICT_POLICIES = ("newer", "left", "right", "skip")


class SyncDialog(QDialog):
    def __init__(self, parent, left_path, right_path):
        super().__init__(parent)
        uic.loadUi(get_resource_path("ui/sync_dialog.ui"), self)
        translate_widgets(self)
        self.setWindowTitle(
            translation_manager.translate("SyncDialog", "Synchronize Directories")
        )
        self.retranslate_ui()

        self.source_dir_label.setText(left_path)
        self.dest_dir_label.setText(right_path)

        self.two_way_sync_checkbox.toggled.connect(
            self._update_direction_enabled
        )
        self._update_direction_enabled()

        self.buttonBox.accepted.connect(self.accept)
        self.buttonBox.rejected.connect(self.reject)

    def _update_direction_enabled(self):
        self.direction_combobox.setEnabled(
            not self.two_way_sync_checkbox.isChecked()
        )

    def retranslate_ui(self):
        self.source_label_title.setText(
            translation_manager.translate("SyncDialog", "Source:")
        )
        self.dest_label_title.setText(
            translation_manager.translate("SyncDialog", "Destination:")
        )
        self.options_group.setTitle(
            translation_manager.translate(
                "SyncDialog", "Synchronization options"
            )
        )
        self.two_way_sync_checkbox.setText(
            translation_manager.translate(
                "SyncDialog",
                "Two-way synchronization (copy newer files both ways)",
            )
        )
        self.delete_files_checkbox.setText(
            translation_manager.translate(
                "SyncDialog",
                "Delete files in destination folder if they don't exist in source",
            )
        )
        self.include_subdirs_checkbox.setText(
            translation_manager.translate(
                "SyncDialog", "Include subdirectories"
            )
        )

        self.buttonBox.button(QDialogButtonBox.StandardButton.Ok).setText(
            translation_manager.translate("Buttons", "OK")
        )
        self.buttonBox.button(QDialogButtonBox.StandardButton.Cancel).setText(
            translation_manager.translate("Buttons", "Cancel")
        )

    def get_options(self):
        two_way = self.two_way_sync_checkbox.isChecked()
        direction_rtl = self.direction_combobox.currentIndex() == 1
        policy_index = self.conflict_policy_combobox.currentIndex()
        policy = (
            CONFLICT_POLICIES[policy_index]
            if 0 <= policy_index < len(CONFLICT_POLICIES)
            else "newer"
        )
        include_patterns = self.include_patterns_lineedit.text().strip()
        exclude_patterns = self.exclude_patterns_lineedit.text().strip()
        min_size = int(self.min_size_spinbox.value()) or None
        max_size = int(self.max_size_spinbox.value()) or None
        return {
            "two_way": two_way,
            "direction": "rtl" if direction_rtl else "ltr",
            "left_to_right": not two_way and not direction_rtl,
            "right_to_left": not two_way and direction_rtl,
            "include_subdirs": self.include_subdirs_checkbox.isChecked(),
            "delete": self.delete_files_checkbox.isChecked(),
            "by_content": self.by_content_checkbox.isChecked(),
            "exclude_hidden": self.exclude_hidden_checkbox.isChecked(),
            "include_patterns": include_patterns,
            "exclude_patterns": exclude_patterns,
            "min_size": min_size,
            "max_size": max_size,
            "conflict_policy": policy,
        }
