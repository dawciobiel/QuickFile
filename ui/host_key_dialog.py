# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog that confirms an unknown SSH host key before trusting it.

The SFTP provider calls the host prompt from a worker thread while connecting.
``HostKeyPrompt`` marshals that request to the GUI thread, opens
``HostKeyDialog`` and waits for the Trust/Cancel answer. The dialog shows the
host, key type and SHA-256 fingerprint using the same naming as
``KnownHostsDialog``.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
)

from app.translation_manager import translation_manager


class HostKeyDialog(QDialog):
    """Asks the user whether to trust a previously unknown SSH host key."""

    def __init__(self, parent, info):
        super().__init__(parent)
        self.info = dict(info)
        self.setWindowTitle(
            translation_manager.translate(
                "HostKeyDialog", "Unknown SSH Host Key"
            )
        )
        self.setModal(True)

        layout = QVBoxLayout(self)

        self.message_label = QLabel(
            translation_manager.translate(
                "HostKeyDialog",
                "The authenticity of host '{host}' cannot be established. "
                "Verify the key fingerprint before trusting it.",
            ).format(host=self.info.get("host", ""))
        )
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        form = QFormLayout()
        selectable = Qt.TextInteractionFlag.TextSelectableByMouse
        self.host_label = QLabel(str(self.info.get("host", "")))
        self.key_type_label = QLabel(str(self.info.get("key_type", "")))
        self.fingerprint_label = QLabel(
            str(self.info.get("fingerprint", ""))
        )
        for label in (
            self.host_label,
            self.key_type_label,
            self.fingerprint_label,
        ):
            label.setTextInteractionFlags(selectable)
        form.addRow(
            translation_manager.translate("HostKeyDialog", "Host"),
            self.host_label,
        )
        form.addRow(
            translation_manager.translate("HostKeyDialog", "Key Type"),
            self.key_type_label,
        )
        form.addRow(
            translation_manager.translate("HostKeyDialog", "Fingerprint"),
            self.fingerprint_label,
        )
        layout.addLayout(form)

        self.button_box = QDialogButtonBox()
        self.trust_button = self.button_box.addButton(
            translation_manager.translate("HostKeyDialog", "Trust"),
            QDialogButtonBox.ButtonRole.AcceptRole,
        )
        self.cancel_button = self.button_box.addButton(
            translation_manager.translate("HostKeyDialog", "Cancel"),
            QDialogButtonBox.ButtonRole.RejectRole,
        )
        self.trust_button.setAutoDefault(False)
        self.trust_button.setDefault(False)
        self.cancel_button.setDefault(True)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    @classmethod
    def ask(cls, parent, info) -> bool:
        """Shows the dialog modally and returns whether the key was trusted."""
        dialog = cls(parent, info)
        return dialog.exec() == QDialog.DialogCode.Accepted


class HostKeyPrompt(QObject):
    """Thread-safe bridge from provider worker threads to the GUI dialog."""

    _deliver = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._parent = parent
        self._deliver.connect(self._run_request)

    def _run_request(self, callback):
        callback()

    def _ask(self, info) -> bool:
        return HostKeyDialog.ask(self._parent, info)

    def confirm(self, info) -> bool:
        """Shows the dialog on the GUI thread and blocks until it is closed."""
        done = threading.Event()
        result = {"trusted": False}

        def show():
            try:
                result["trusted"] = self._ask(info)
            finally:
                done.set()

        self._deliver.emit(show)
        done.wait()
        return result["trusted"]
