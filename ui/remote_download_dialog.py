# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Progress dialog shown while a remote file is downloaded to open locally.

The download runs in a worker thread; this dialog stays responsive and lets the
user cancel the operation. Closing the window or pressing Cancel while the
transfer is active requests cancellation and keeps the dialog visible until
the provider stops at the next checkpoint.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from app.translation_manager import translation_manager


class RemoteDownloadDialog(QDialog):
    """Shows download progress and a Cancel button for an opening file."""

    cancel_requested = pyqtSignal()

    def __init__(self, parent, file_name):
        super().__init__(parent)
        self.file_name = file_name
        self._cancelling = False
        self._finished = False

        self.setWindowTitle(
            translation_manager.translate(
                "RemoteDownloadDialog", "Opening Remote File"
            )
        )
        self.setModal(True)
        self.setWindowModality(Qt.WindowModality.WindowModal)

        layout = QVBoxLayout(self)
        self.message_label = QLabel(
            translation_manager.translate(
                "RemoteDownloadDialog", "Downloading '{name}'..."
            ).format(name=file_name)
        )
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        layout.addWidget(self.progress_bar)

        self.cancel_button = QPushButton(
            translation_manager.translate("Buttons", "Cancel")
        )
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setDefault(False)
        self.cancel_button.clicked.connect(self._request_cancel)
        layout.addWidget(self.cancel_button)
        self.setMinimumWidth(420)

    def set_progress(self, received, total):
        """Updates the bar; unknown sizes keep it in busy mode."""
        if total and total > 0:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(
                max(0, min(100, int(received * 100 / total)))
            )
        else:
            self.progress_bar.setRange(0, 0)

    def _request_cancel(self):
        if self._cancelling or self._finished:
            return
        self._cancelling = True
        self.cancel_button.setEnabled(False)
        self.message_label.setText(
            translation_manager.translate(
                "RemoteDownloadDialog", "Cancelling..."
            )
        )
        self.cancel_requested.emit()

    def reject(self):
        if self._finished:
            super().reject()
            return
        self._request_cancel()

    def closeEvent(self, event):
        if self._finished:
            super().closeEvent(event)
            return
        event.ignore()
        self._request_cancel()

    def finish(self, accepted):
        """Closes the dialog after the worker has actually finished."""
        if self._finished:
            return
        self._finished = True
        if accepted:
            super().accept()
        else:
            super().reject()
