# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog for browsing, downloading and restoring remote file revisions."""

from __future__ import annotations

import os
import posixpath

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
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


class RemoteVersionsDialog(QDialog):
    """Lists historical revisions and restores or downloads one of them."""

    def __init__(self, parent=None, filesystem=None, path="", remote_path=None):
        super().__init__(parent)
        self._filesystem = filesystem
        self._path = str(remote_path if remote_path is not None else path)
        self._revisions = []
        self.last_error = ""
        self.last_downloaded_path = ""
        self.setWindowTitle(
            translation_manager.translate(
                "RemoteVersionsDialog", "Version History..."
            )
        )
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                translation_manager.translate(
                    "RemoteVersionsDialog", "Revisions of '{path}':"
                ).format(path=self._path)
            )
        )

        self.versions_table = QTableWidget(0, 4)
        self.versions_table.setHorizontalHeaderLabels(
            [
                translation_manager.translate(
                    "RemoteVersionsDialog", "Modified"
                ),
                translation_manager.translate(
                    "RemoteVersionsDialog", "Size"
                ),
                translation_manager.translate(
                    "RemoteVersionsDialog", "Author"
                ),
                translation_manager.translate(
                    "RemoteVersionsDialog", "Keep Forever"
                ),
            ]
        )
        self.versions_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.versions_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.versions_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.versions_table.horizontalHeader().setStretchLastSection(True)
        self.versions_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.versions_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.versions_table.itemSelectionChanged.connect(
            self._update_action_buttons
        )
        self.revisions_table = self.versions_table
        layout.addWidget(self.versions_table, 1)

        actions = QHBoxLayout()
        self.download_button = QPushButton(
            translation_manager.translate(
                "RemoteVersionsDialog", "Download..."
            )
        )
        self.download_button.clicked.connect(self.download_selected)
        self.restore_button = QPushButton(
            translation_manager.translate(
                "RemoteVersionsDialog", "Restore"
            )
        )
        self.restore_button.clicked.connect(self.restore_selected)
        self.refresh_button = QPushButton(
            translation_manager.translate(
                "RemoteVersionsDialog", "Refresh"
            )
        )
        self.refresh_button.clicked.connect(self.refresh)
        self.close_button = QPushButton(
            translation_manager.translate("Buttons", "Close")
        )
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.restore_button)
        actions.addWidget(self.download_button)
        actions.addStretch(1)
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)

        self._update_action_buttons()
        if self._filesystem is not None:
            self.refresh()

    def revisions(self):
        """Returns the most recently loaded revisions."""
        return list(self._revisions)

    def _show_error(self, title, message):
        QMessageBox.warning(self, title, str(message))

    def _selected_revision(self):
        selected_rows = self.versions_table.selectionModel().selectedRows()
        if not selected_rows:
            return None
        row = selected_rows[0].row()
        if 0 <= row < len(self._revisions):
            return self._revisions[row]
        return None

    def _update_action_buttons(self):
        selected = self._selected_revision() is not None
        self.restore_button.setEnabled(selected)
        self.download_button.setEnabled(selected)

    def refresh(self, checked=False, show_errors=True):
        """Reloads the revision listing from the provider."""
        if self._filesystem is None:
            return False
        try:
            revisions = list(self._filesystem.list_revisions(self._path) or [])
        except Exception as error:  # noqa: BLE001 - shown to the user
            self.last_error = str(error)
            if show_errors:
                self._show_error(
                    translation_manager.translate(
                        "RemoteVersionsDialog", "Version History Failed"
                    ),
                    self.last_error,
                )
            return False
        self.last_error = ""
        self._revisions = list(revisions)
        self.versions_table.setRowCount(len(self._revisions))
        for row, revision in enumerate(self._revisions):
            modified_item = QTableWidgetItem(
                str(getattr(revision, "modified", "") or "")
            )
            modified_item.setData(
                Qt.ItemDataRole.UserRole,
                str(getattr(revision, "id", "") or ""),
            )
            self.versions_table.setItem(row, 0, modified_item)
            size = getattr(revision, "size", 0) or 0
            self.versions_table.setItem(
                row,
                1,
                QTableWidgetItem(format_size(size) if size else ""),
            )
            self.versions_table.setItem(
                row,
                2,
                QTableWidgetItem(
                    str(getattr(revision, "author", "") or "")
                ),
            )
            keep_forever = bool(getattr(revision, "keep_forever", False))
            self.versions_table.setItem(
                row,
                3,
                QTableWidgetItem(
                    translation_manager.translate(
                        "RemoteVersionsDialog", "Yes"
                    )
                    if keep_forever
                    else translation_manager.translate(
                        "RemoteVersionsDialog", "No"
                    )
                ),
            )
        self.versions_table.clearSelection()
        self._update_action_buttons()
        return True

    def download_selected(self, checked=False, destination=None):
        """Downloads the selected revision to a local file."""
        if self._filesystem is None:
            return False
        revision = self._selected_revision()
        if revision is None:
            return False
        if destination is None:
            suggested_name = posixpath.basename(self._path) or "revision"
            destination, _selected_filter = QFileDialog.getSaveFileName(
                self,
                translation_manager.translate(
                    "RemoteVersionsDialog", "Save Revision As"
                ),
                suggested_name,
            )
            if not destination:
                return False
        destination = str(destination)
        if not destination:
            return False
        partial = f"{destination}.qfpart"
        try:
            with open(partial, "wb") as handle:
                self._filesystem.download_revision(
                    self._path, revision.id, handle
                )
            os.replace(partial, destination)
        except Exception as error:  # noqa: BLE001 - shown to the user
            try:
                os.remove(partial)
            except OSError:
                pass
            self.last_error = str(error)
            self._show_error(
                translation_manager.translate(
                    "RemoteVersionsDialog", "Download Failed"
                ),
                self.last_error,
            )
            return False
        self.last_error = ""
        self.last_downloaded_path = destination
        return True

    def restore_selected(self, checked=False):
        """Restores the selected revision as the current file content."""
        if self._filesystem is None:
            return False
        revision = self._selected_revision()
        if revision is None:
            return False
        name = posixpath.basename(self._path)
        answer = QMessageBox.question(
            self,
            translation_manager.translate(
                "RemoteVersionsDialog", "Restore Version"
            ),
            translation_manager.translate(
                "RemoteVersionsDialog",
                "Restore this version as the current version of '{name}'?",
            ).format(name=name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        try:
            self._filesystem.restore_revision(self._path, revision.id)
        except Exception as error:  # noqa: BLE001 - shown to the user
            self.last_error = str(error)
            self._show_error(
                translation_manager.translate(
                    "RemoteVersionsDialog", "Restore Failed"
                ),
                self.last_error,
            )
            return False
        self.last_error = ""
        self.refresh(show_errors=False)
        return True
