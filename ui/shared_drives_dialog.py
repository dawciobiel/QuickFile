# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog for listing and managing Shared Drives and their members."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.translation_manager import translation_manager
from ui.remote_share_dialog import RemoteShareDialog


class SharedDrivesDialog(QDialog):
    """Lists Shared Drives and lets the user create, rename, delete or share them."""

    def __init__(self, parent=None, filesystem=None):
        super().__init__(parent)
        self._filesystem = filesystem
        self._drives = []
        self.last_error = ""
        self.setWindowTitle(
            translation_manager.translate(
                "SharedDrivesDialog", "Manage Shared Drives"
            )
        )
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                translation_manager.translate(
                    "SharedDrivesDialog", "Shared Drives:"
                )
            )
        )
        self.drives_table = QTableWidget(0, 2)
        self.drives_table.setHorizontalHeaderLabels(
            [
                translation_manager.translate("SharedDrivesDialog", "Name"),
                translation_manager.translate("SharedDrivesDialog", "ID"),
            ]
        )
        self.drives_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.drives_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.drives_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.drives_table.horizontalHeader().setStretchLastSection(True)
        self.drives_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.drives_table.itemSelectionChanged.connect(
            self._update_action_buttons
        )
        layout.addWidget(self.drives_table)

        actions = QHBoxLayout()
        self.new_button = QPushButton(
            translation_manager.translate("SharedDrivesDialog", "New...")
        )
        self.new_button.clicked.connect(self.create_shared_drive)
        self.rename_button = QPushButton(
            translation_manager.translate("SharedDrivesDialog", "Rename...")
        )
        self.rename_button.clicked.connect(self.rename_shared_drive)
        self.delete_button = QPushButton(
            translation_manager.translate("SharedDrivesDialog", "Delete")
        )
        self.delete_button.clicked.connect(self.delete_shared_drive)
        self.members_button = QPushButton(
            translation_manager.translate(
                "SharedDrivesDialog", "Members..."
            )
        )
        self.members_button.clicked.connect(self.manage_members)
        self.refresh_button = QPushButton(
            translation_manager.translate("SharedDrivesDialog", "Refresh")
        )
        self.refresh_button.clicked.connect(self.refresh)
        self.close_button = QPushButton(
            translation_manager.translate("Buttons", "Close")
        )
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.new_button)
        actions.addWidget(self.rename_button)
        actions.addWidget(self.delete_button)
        actions.addWidget(self.members_button)
        actions.addStretch(1)
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)

        self._update_action_buttons()
        if self._filesystem is not None:
            self.refresh()

    def drives(self):
        """Returns the most recently loaded Shared Drive list."""
        return [dict(drive) for drive in self._drives]

    def _show_error(self, message):
        QMessageBox.warning(
            self,
            translation_manager.translate(
                "SharedDrivesDialog", "Shared Drives"
            ),
            str(message),
        )

    def selected_drive(self):
        row = self.drives_table.currentRow()
        if 0 <= row < len(self._drives):
            return self._drives[row]
        return None

    def _update_action_buttons(self):
        selected = self.selected_drive() is not None
        self.rename_button.setEnabled(selected)
        self.delete_button.setEnabled(selected)
        self.members_button.setEnabled(selected)

    def refresh(self, checked=False, show_errors=True):
        """Reloads the Shared Drive list from the provider."""
        if self._filesystem is None:
            return False
        try:
            raw_drives = list(
                self._filesystem.list_shared_drives() or []
            )
        except Exception as error:  # noqa: BLE001 - shown to the user
            self.last_error = str(error)
            if show_errors:
                self._show_error(self.last_error)
            return False
        self.last_error = ""
        drives = []
        for item in raw_drives:
            if not isinstance(item, dict):
                continue
            drive_id = str(item.get("id") or "").strip()
            if not drive_id:
                continue
            drives.append(
                {
                    "id": drive_id,
                    "name": str(item.get("name") or drive_id),
                }
            )
        self._drives = drives
        self.drives_table.setRowCount(len(self._drives))
        for row, drive in enumerate(self._drives):
            name_item = QTableWidgetItem(drive["name"])
            name_item.setData(Qt.ItemDataRole.UserRole, drive["id"])
            self.drives_table.setItem(row, 0, name_item)
            self.drives_table.setItem(
                row, 1, QTableWidgetItem(drive["id"])
            )
        self.drives_table.clearSelection()
        self._update_action_buttons()
        return True

    def create_shared_drive(self, checked=False):
        """Prompts for a name and creates a new Shared Drive."""
        if self._filesystem is None:
            return False
        name, accepted = QInputDialog.getText(
            self,
            translation_manager.translate(
                "SharedDrivesDialog", "Create Shared Drive"
            ),
            translation_manager.translate(
                "SharedDrivesDialog", "Shared Drive name:"
            ),
        )
        if not accepted:
            return False
        name = str(name or "").strip()
        if not name:
            self._show_error(
                translation_manager.translate(
                    "SharedDrivesDialog", "Enter a Shared Drive name."
                )
            )
            return False
        try:
            self._filesystem.create_shared_drive(name)
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        self.refresh(show_errors=False)
        return True

    def rename_shared_drive(self, checked=False):
        """Renames the selected Shared Drive."""
        if self._filesystem is None:
            return False
        drive = self.selected_drive()
        if drive is None:
            return False
        name, accepted = QInputDialog.getText(
            self,
            translation_manager.translate(
                "SharedDrivesDialog", "Rename Shared Drive"
            ),
            translation_manager.translate(
                "SharedDrivesDialog", "New name:"
            ),
            text=drive["name"],
        )
        if not accepted:
            return False
        name = str(name or "").strip()
        if not name or name == drive["name"]:
            return False
        try:
            self._filesystem.rename_shared_drive(drive["id"], name)
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        self.refresh(show_errors=False)
        return True

    def delete_shared_drive(self, checked=False):
        """Deletes the selected Shared Drive after confirmation."""
        if self._filesystem is None:
            return False
        drive = self.selected_drive()
        if drive is None:
            return False
        answer = QMessageBox.question(
            self,
            translation_manager.translate(
                "SharedDrivesDialog", "Delete Shared Drive"
            ),
            translation_manager.translate(
                "SharedDrivesDialog",
                "Delete Shared Drive '{name}'? This action cannot be "
                "undone.",
            ).format(name=drive["name"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        try:
            self._filesystem.delete_shared_drive(drive["id"])
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        self.refresh(show_errors=False)
        return True

    def manage_members(self, checked=False):
        """Opens the member management dialog for the selected Shared Drive."""
        if self._filesystem is None:
            return False
        drive = self.selected_drive()
        if drive is None:
            return False
        dialog = RemoteShareDialog(
            self,
            filesystem=self._filesystem,
            drive_id=drive["id"],
            drive_name=drive["name"],
        )
        dialog.exec()
        return True
