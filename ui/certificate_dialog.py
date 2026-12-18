# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog that confirms an untrusted FTPS server certificate.

The FTP/FTPS provider calls the certificate prompt from a worker thread while
connecting. ``CertificatePrompt`` reuses the thread-safe bridge from
``HostKeyPrompt`` and shows ``CertificateDialog`` with the host, issuer and
SHA-256 fingerprint.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
)

from app.translation_manager import translation_manager
from ui.host_key_dialog import HostKeyPrompt


class CertificateDialog(QDialog):
    """Asks the user whether to trust an unverified FTPS certificate."""

    def __init__(self, parent, info):
        super().__init__(parent)
        self.info = dict(info)
        self.setWindowTitle(
            translation_manager.translate(
                "CertificateDialog", "Untrusted FTPS Certificate"
            )
        )
        self.setModal(True)

        layout = QVBoxLayout(self)

        self.message_label = QLabel(
            translation_manager.translate(
                "CertificateDialog",
                "The identity of host '{host}' cannot be verified. Check the "
                "certificate fingerprint before trusting it.",
            ).format(host=self.info.get("host", ""))
        )
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        form = QFormLayout()
        selectable = Qt.TextInteractionFlag.TextSelectableByMouse
        self.host_label = QLabel(str(self.info.get("host", "")))
        self.issuer_label = QLabel(str(self.info.get("issuer", "")))
        self.fingerprint_label = QLabel(
            str(self.info.get("fingerprint", ""))
        )
        for label in (
            self.host_label,
            self.issuer_label,
            self.fingerprint_label,
        ):
            label.setTextInteractionFlags(selectable)
            label.setWordWrap(True)
        form.addRow(
            translation_manager.translate("CertificateDialog", "Host"),
            self.host_label,
        )
        form.addRow(
            translation_manager.translate("CertificateDialog", "Issuer"),
            self.issuer_label,
        )
        form.addRow(
            translation_manager.translate("CertificateDialog", "Fingerprint"),
            self.fingerprint_label,
        )
        layout.addLayout(form)

        self.button_box = QDialogButtonBox()
        self.trust_button = self.button_box.addButton(
            translation_manager.translate("CertificateDialog", "Trust"),
            QDialogButtonBox.ButtonRole.AcceptRole,
        )
        self.cancel_button = self.button_box.addButton(
            translation_manager.translate("CertificateDialog", "Cancel"),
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
        """Shows the dialog modally and returns whether the cert was trusted."""
        dialog = cls(parent, info)
        return dialog.exec() == QDialog.DialogCode.Accepted


class CertificatePrompt(HostKeyPrompt):
    """Thread-safe bridge from provider worker threads to the cert dialog."""

    def _ask(self, info) -> bool:
        return CertificateDialog.ask(self._parent, info)
