# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog for browsing a remote provider trash and restoring entries."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.translation_manager import translation_manager
from utils.formatters import format_size


class RemoteTrashDialog(QDialog):
    """Lists trashed entries and restores or permanently deletes them."""

    def __init__(self, parent=None, filesystem=None):
        super().__init__(parent)
        self._filesystem = filesystem
        self._entries = []
        self.last_error = ""
        self.setWindowTitle(
            translation_manager.translate("RemoteTrashDialog", "Trash...")
        )
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                translation_manager.translate(
                    "RemoteTrashDialog", "Items in the trash:"
                )
            )
        )

        self.trash_table = QTableWidget(0, 4)
        self.trash_table.setHorizontalHeaderLabels(
            [
                translation_manager.translate("RemoteTrashDialog", "Name"),
                translation_manager.translate("RemoteTrashDialog", "Type"),
                translation_manager.translate("RemoteTrashDialog", "Size"),
                translation_manager.translate("RemoteTrashDialog", "Modified"),
            ]
        )
        self.trash_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.trash_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.trash_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.trash_table.horizontalHeader().setStretchLastSection(True)
        self.trash_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.trash_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.trash_table.itemSelectionChanged.connect(
            self._update_action_buttons
        )
        self.entries_table = self.trash_table
        layout.addWidget(self.trash_table, 1)

        actions = QHBoxLayout()
        self.restore_button = QPushButton(
            translation_manager.translate("RemoteTrashDialog", "Restore")
        )
        self.restore_button.clicked.connect(self.restore_selected)
        self.delete_button = QPushButton(
            translation_manager.translate(
                "RemoteTrashDialog", "Delete Permanently"
            )
        )
        self.delete_button.clicked.connect(self.delete_selected)
        self.delete_permanently_button = self.delete_button
        self.empty_trash_button = QPushButton(
            translation_manager.translate("RemoteTrashDialog", "Empty Trash")
        )
        self.empty_trash_button.clicked.connect(self.empty_trash)
        self.refresh_button = QPushButton(
            translation_manager.translate("RemoteTrashDialog", "Refresh")
        )
        self.refresh_button.clicked.connect(self.refresh)
        self.close_button = QPushButton(
            translation_manager.translate("Buttons", "Close")
        )
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.restore_button)
        actions.addWidget(self.delete_button)
        actions.addWidget(self.empty_trash_button)
        actions.addStretch(1)
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)

        self._update_action_buttons()
        if self._filesystem is not None:
            self.refresh()

    def entries(self):
        """Returns the most recently loaded trash entries."""
        return list(self._entries)

    def trash_entries(self):
        """Alias for :meth:`entries` kept for readability in callers."""
        return self.entries()

    def _show_error(self, title, message):
        QMessageBox.warning(self, title, str(message))

    def _update_action_buttons(self):
        selected = self._selected_entry() is not None
        self.restore_button.setEnabled(selected)
        self.delete_button.setEnabled(selected)
        self.empty_trash_button.setEnabled(
            self._filesystem is not None and bool(self._entries)
        )

    def _selected_entry(self):
        selected_rows = self.trash_table.selectionModel().selectedRows()
        if not selected_rows:
            return None
        row = selected_rows[0].row()
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def refresh(self, checked=False, show_errors=True):
        """Reloads the trash listing from the provider."""
        if self._filesystem is None:
            return False
        try:
            entries = list(self._filesystem.list_trash() or [])
        except Exception as error:  # noqa: BLE001 - shown to the user
            self.last_error = str(error)
            if show_errors:
                self._show_error(
                    translation_manager.translate(
                        "RemoteTrashDialog", "Trash Failed"
                    ),
                    self.last_error,
                )
            return False
        self.last_error = ""
        self._entries = list(entries)
        self.trash_table.setRowCount(len(self._entries))
        for row, entry in enumerate(self._entries):
            is_dir = bool(getattr(entry, "is_dir", False))
            name_item = QTableWidgetItem(
                str(getattr(entry, "name", "") or "")
            )
            name_item.setData(
                Qt.ItemDataRole.UserRole,
                str(getattr(entry, "id", "") or ""),
            )
            self.trash_table.setItem(row, 0, name_item)
            self.trash_table.setItem(
                row,
                1,
                QTableWidgetItem(
                    translation_manager.translate(
                        "RemoteTrashDialog", "Folder"
                    )
                    if is_dir
                    else translation_manager.translate(
                        "RemoteTrashDialog", "File"
                    )
                ),
            )
            size = (
                ""
                if is_dir
                else format_size(getattr(entry, "size", 0) or 0)
            )
            self.trash_table.setItem(row, 2, QTableWidgetItem(size))
            self.trash_table.setItem(
                row,
                3,
                QTableWidgetItem(
                    str(getattr(entry, "modified", "") or "")
                ),
            )
        self.trash_table.clearSelection()
        self._update_action_buttons()
        return True

    def restore_selected(self, checked=False):
        """Restores the selected entry from the provider trash."""
        if self._filesystem is None:
            return False
        entry = self._selected_entry()
        if entry is None:
            return False
        try:
            self._filesystem.restore_from_trash(entry.id)
        except Exception as error:  # noqa: BLE001 - shown to the user
            self.last_error = str(error)
            self._show_error(
                translation_manager.translate(
                    "RemoteTrashDialog", "Restore Failed"
                ),
                self.last_error,
            )
            return False
        self.refresh(show_errors=False)
        return True

    def delete_selected(self, checked=False):
        """Permanently deletes the selected entry after confirmation."""
        if self._filesystem is None:
            return False
        entry = self._selected_entry()
        if entry is None:
            return False
        answer = QMessageBox.question(
            self,
            translation_manager.translate(
                "RemoteTrashDialog", "Delete Permanently"
            ),
            translation_manager.translate(
                "RemoteTrashDialog",
                "Permanently delete '{name}'? This cannot be undone.",
            ).format(name=getattr(entry, "name", "")),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        try:
            self._filesystem.delete_from_trash(entry.id)
        except Exception as error:  # noqa: BLE001 - shown to the user
            self.last_error = str(error)
            self._show_error(
                translation_manager.translate(
                    "RemoteTrashDialog", "Delete Failed"
                ),
                self.last_error,
            )
            return False
        self.refresh(show_errors=False)
        return True

    def delete_permanently_selected(self, checked=False):
        """Alias for :meth:`delete_selected` used by explicit callers."""
        return self.delete_selected(checked)

    def empty_trash(self, checked=False):
        """Permanently deletes every entry in the trash after confirmation."""
        if self._filesystem is None:
            return False
        answer = QMessageBox.question(
            self,
            translation_manager.translate(
                "RemoteTrashDialog", "Empty Trash"
            ),
            translation_manager.translate(
                "RemoteTrashDialog",
                "Permanently delete all items in the trash? This cannot be undone.",
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        try:
            self._filesystem.empty_trash()
        except Exception as error:  # noqa: BLE001 - shown to the user
            self.last_error = str(error)
            self._show_error(
                translation_manager.translate(
                    "RemoteTrashDialog", "Empty Trash Failed"
                ),
                self.last_error,
            )
            return False
        self.last_error = ""
        self.refresh(show_errors=False)
        return True
