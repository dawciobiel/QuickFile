# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog that lists and removes QuickFile-trusted FTPS certificates.

Removing an entry makes the next connection ask the user to trust the
certificate again. System CA certificates are validated by the TLS stack and
are not stored here.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from app.remote.known_certificates import (
    KnownCertificate,
    KnownCertificatesError,
    list_trusted_certificates,
    quickfile_known_certificates_path,
    remove_trusted_certificate,
)
from app.translation_manager import translation_manager


class KnownCertificatesDialog(QDialog):
    def __init__(self, parent=None, path: str | None = None):
        super().__init__(parent)
        self._path = path or quickfile_known_certificates_path()
        self.setWindowTitle(
            translation_manager.translate(
                "KnownCertificatesDialog", "Manage FTPS Certificates"
            )
        )
        self.setModal(True)
        self.resize(640, 360)

        layout = QVBoxLayout(self)

        self.hint_label = QLabel(
            translation_manager.translate(
                "KnownCertificatesDialog",
                "QuickFile stores user-approved FTPS certificates in {path}. "
                "Certificates issued by trusted system CAs are accepted "
                "without an entry here.",
            ).format(path=self._path)
        )
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.entries_tree = QTreeWidget()
        self.entries_tree.setRootIsDecorated(False)
        self.entries_tree.setAlternatingRowColors(True)
        self.entries_tree.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.entries_tree.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.entries_tree.setHeaderLabels(
            [
                translation_manager.translate(
                    "KnownCertificatesDialog", "Host"
                ),
                translation_manager.translate(
                    "KnownCertificatesDialog", "Fingerprint"
                ),
            ]
        )
        layout.addWidget(self.entries_tree, 1)

        row = QHBoxLayout()
        self.remove_button = QPushButton(
            translation_manager.translate(
                "KnownCertificatesDialog", "Remove Selected"
            )
        )
        row.addWidget(self.remove_button)
        row.addStretch(1)
        layout.addLayout(row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(
            translation_manager.translate(
                "KnownCertificatesDialog", "Close"
            )
        )
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.entries_tree.itemSelectionChanged.connect(
            self._update_buttons
        )
        self.remove_button.clicked.connect(self.remove_selected)

        self._refresh()

    def _show_warning(self, message):
        QMessageBox.warning(
            self,
            translation_manager.translate(
                "KnownCertificatesDialog", "FTPS Certificates"
            ),
            message,
        )

    def _refresh(self):
        self.entries_tree.clear()
        try:
            entries = list_trusted_certificates(self._path)
        except KnownCertificatesError as error:
            self._show_warning(str(error))
            entries = []

        for entry in entries:
            item = QTreeWidgetItem([entry.host, entry.fingerprint])
            item.setData(0, Qt.ItemDataRole.UserRole, entry)
            self.entries_tree.addTopLevelItem(item)

        if entries:
            self.status_label.setText(
                translation_manager.translate(
                    "KnownCertificatesDialog",
                    "{count} trusted FTPS certificate(s) are stored by "
                    "QuickFile.",
                ).format(count=len(entries))
            )
        else:
            self.status_label.setText(
                translation_manager.translate(
                    "KnownCertificatesDialog",
                    "No trusted FTPS certificates are stored by QuickFile.",
                )
            )
        self._update_buttons()

    def _selected_entry(self) -> KnownCertificate | None:
        items = self.entries_tree.selectedItems()
        if not items:
            return None
        return items[0].data(0, Qt.ItemDataRole.UserRole)

    def _update_buttons(self):
        self.remove_button.setEnabled(self._selected_entry() is not None)

    def remove_selected(self):
        entry = self._selected_entry()
        if entry is None:
            return
        answer = QMessageBox.question(
            self,
            translation_manager.translate(
                "KnownCertificatesDialog", "Remove FTPS Certificate"
            ),
            translation_manager.translate(
                "KnownCertificatesDialog",
                "Remove the trusted certificate for '{host}'? The next "
                "connection will ask to trust it again.",
            ).format(host=entry.host),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            remove_trusted_certificate(entry, self._path)
        except KnownCertificatesError as error:
            self._show_warning(str(error))
        self._refresh()
