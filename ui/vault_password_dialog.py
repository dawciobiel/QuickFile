# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog that asks for the master password of the encrypted vault.

Creating a new vault or changing the master password shows a confirmation
field. Creating warns that forgetting the master password makes the saved
remote passwords unrecoverable; changing only rewraps the data key. Unlocking
an existing vault asks for one field only.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)

from app.translation_manager import translation_manager


class VaultPasswordDialog(QDialog):
    def __init__(
        self,
        parent=None,
        creating: bool = False,
        changing: bool = False,
    ):
        super().__init__(parent)
        self._creating = creating
        self._changing = changing
        self._ask_confirmation = creating or changing
        self._password = ""
        self.setModal(True)
        if creating:
            title = translation_manager.translate(
                "VaultPasswordDialog", "Create Encrypted Vault"
            )
        elif changing:
            title = translation_manager.translate(
                "VaultPasswordDialog", "Change Master Password"
            )
        else:
            title = translation_manager.translate(
                "VaultPasswordDialog", "Unlock Saved Passwords"
            )
        self.setWindowTitle(title)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(
            translation_manager.translate(
                "VaultPasswordDialog", "Master password:"
            ),
            self.password_edit,
        )

        self.confirm_edit = None
        if self._ask_confirmation:
            self.confirm_edit = QLineEdit()
            self.confirm_edit.setEchoMode(QLineEdit.EchoMode.Password)
            form.addRow(
                translation_manager.translate(
                    "VaultPasswordDialog", "Repeat master password:"
                ),
                self.confirm_edit,
            )
        layout.addLayout(form)

        if creating:
            note = translation_manager.translate(
                "VaultPasswordDialog",
                "There is no recovery if you forget the master password. "
                "Saved remote passwords are encrypted with AES-256-GCM and "
                "a key derived from it with scrypt.",
            )
        elif changing:
            note = translation_manager.translate(
                "VaultPasswordDialog",
                "Choose a new master password. The stored data key is "
                "rewrapped without re-encrypting the saved remote passwords.",
            )
        else:
            note = translation_manager.translate(
                "VaultPasswordDialog",
                "Enter the master password to unlock saved remote passwords "
                "for this session.",
            )
        self.note_label = QLabel(note)
        self.note_label.setWordWrap(True)
        layout.addWidget(self.note_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        if creating:
            accept_text = translation_manager.translate(
                "VaultPasswordDialog", "Create"
            )
        elif changing:
            accept_text = translation_manager.translate(
                "VaultPasswordDialog", "Change"
            )
        else:
            accept_text = translation_manager.translate(
                "VaultPasswordDialog", "Unlock"
            )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(accept_text)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            translation_manager.translate("VaultPasswordDialog", "Cancel")
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _validate_and_accept(self):
        if not self.password_edit.text():
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "VaultPasswordDialog", "Encrypted Vault"
                ),
                translation_manager.translate(
                    "VaultPasswordDialog", "The master password cannot be empty."
                ),
            )
            return
        if (
            self._ask_confirmation
            and self.confirm_edit is not None
            and self.password_edit.text() != self.confirm_edit.text()
        ):
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "VaultPasswordDialog", "Encrypted Vault"
                ),
                translation_manager.translate(
                    "VaultPasswordDialog", "The master passwords do not match."
                ),
            )
            return
        self._password = self.password_edit.text()
        self.accept()

    def get_password(self) -> str:
        return self._password


def ask_master_password(
    parent, creating: bool = False, changing: bool = False
) -> str | None:
    dialog = VaultPasswordDialog(parent, creating=creating, changing=changing)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return dialog.get_password() or None
