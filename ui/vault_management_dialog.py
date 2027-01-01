# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog that manages the encrypted vault of saved remote passwords.

The dialog never displays a saved password. It can create or unlock the
vault, list which remote profiles have stored credentials, remove individual
entries, change the master password without re-encrypting saved secrets and
delete the whole vault (also while it is locked, as a last resort when the
master password is forgotten).

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from app.remote.vault import RemoteVaultError
from app.translation_manager import translation_manager
from ui.vault_password_dialog import ask_master_password


class VaultManagementDialog(QDialog):
    def __init__(self, parent, session_manager):
        super().__init__(parent)
        self._sessions = session_manager
        self.setWindowTitle(
            translation_manager.translate(
                "VaultManagementDialog", "Manage Saved Passwords"
            )
        )
        self.setModal(True)
        self.resize(460, 340)

        layout = QVBoxLayout(self)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.hint_label = QLabel(
            translation_manager.translate(
                "VaultManagementDialog",
                "Stored passwords are encrypted with AES-256-GCM and are "
                "never shown here.",
            )
        )
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.entries_list = QListWidget()
        self.entries_list.currentItemChanged.connect(self._update_buttons)
        layout.addWidget(self.entries_list)

        row = QHBoxLayout()
        self.create_button = QPushButton(
            translation_manager.translate(
                "VaultManagementDialog", "Create Vault..."
            )
        )
        self.unlock_button = QPushButton(
            translation_manager.translate(
                "VaultManagementDialog", "Unlock..."
            )
        )
        self.change_button = QPushButton(
            translation_manager.translate(
                "VaultManagementDialog", "Change Master Password..."
            )
        )
        row.addWidget(self.create_button)
        row.addWidget(self.unlock_button)
        row.addWidget(self.change_button)
        layout.addLayout(row)

        row = QHBoxLayout()
        self.remove_button = QPushButton(
            translation_manager.translate(
                "VaultManagementDialog", "Remove Selected"
            )
        )
        self.delete_button = QPushButton(
            translation_manager.translate(
                "VaultManagementDialog", "Delete Vault..."
            )
        )
        row.addWidget(self.remove_button)
        row.addWidget(self.delete_button)
        row.addStretch(1)
        layout.addLayout(row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(
            translation_manager.translate("VaultManagementDialog", "Close")
        )
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.create_button.clicked.connect(self.create_vault)
        self.unlock_button.clicked.connect(self.unlock_vault)
        self.change_button.clicked.connect(self.change_master_password)
        self.remove_button.clicked.connect(self.remove_selected)
        self.delete_button.clicked.connect(self.delete_vault)

        self._refresh()

    def _vault_exists(self) -> bool:
        return self._sessions.vault_exists()

    def _vault_unlocked(self) -> bool:
        return self._sessions.vault_unlocked()

    def _refresh(self):
        exists = self._vault_exists()
        unlocked = exists and self._vault_unlocked()
        self.entries_list.clear()
        if not exists:
            status = translation_manager.translate(
                "VaultManagementDialog",
                "No encrypted vault has been created yet.",
            )
        elif not unlocked:
            status = translation_manager.translate(
                "VaultManagementDialog", "The password vault is locked."
            )
        else:
            status = translation_manager.translate(
                "VaultManagementDialog", "The password vault is unlocked."
            )
        self.status_label.setText(status)

        if unlocked:
            try:
                entries = self._sessions.saved_password_entries()
            except RemoteVaultError as error:
                self._show_warning(str(error))
                entries = []
            for protocol, profile_name in entries:
                item = QListWidgetItem(f"{protocol}://{profile_name}")
                item.setData(Qt.ItemDataRole.UserRole, (protocol, profile_name))
                self.entries_list.addItem(item)

        self.entries_list.setEnabled(unlocked)
        self.create_button.setEnabled(not exists)
        self.unlock_button.setEnabled(exists and not unlocked)
        self.change_button.setEnabled(unlocked)
        self.delete_button.setEnabled(exists)
        self._update_buttons()

    def _update_buttons(self):
        selected = self.entries_list.currentItem() is not None
        self.remove_button.setEnabled(
            self._vault_unlocked() and selected
        )

    def _show_warning(self, message):
        QMessageBox.warning(
            self,
            translation_manager.translate(
                "VaultManagementDialog", "Encrypted Vault"
            ),
            message,
        )

    def create_vault(self):
        master_password = ask_master_password(self, creating=True)
        if master_password is None:
            return
        try:
            self._sessions.create_vault(master_password)
        except RemoteVaultError as error:
            self._show_warning(str(error))
        self._refresh()

    def unlock_vault(self):
        if self._sessions.try_unlock_from_keychain():
            self._refresh()
            return
        master_password = ask_master_password(self, creating=False)
        if master_password is None:
            return
        try:
            self._sessions.unlock_vault(master_password)
        except RemoteVaultError as error:
            self._show_warning(str(error))
        self._refresh()

    def change_master_password(self):
        new_password = ask_master_password(self, changing=True)
        if new_password is None:
            return
        try:
            self._sessions.change_vault_master_password(new_password)
        except RemoteVaultError as error:
            self._show_warning(str(error))
        self._refresh()

    def remove_selected(self):
        item = self.entries_list.currentItem()
        if item is None:
            return
        protocol, profile_name = item.data(Qt.ItemDataRole.UserRole)
        answer = QMessageBox.question(
            self,
            translation_manager.translate(
                "VaultManagementDialog", "Remove Saved Password"
            ),
            translation_manager.translate(
                "VaultManagementDialog",
                "Remove the saved password for '{profile}'? Any stored "
                "OAuth authorization will be revoked.",
            ).format(profile=f"{protocol}://{profile_name}"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        removal = None
        try:
            remover = getattr(
                self._sessions, "remove_saved_credential", None
            )
            if callable(remover):
                removal = remover(protocol, profile_name)
            else:
                self._sessions.remove_saved_password(
                    protocol, profile_name
                )
        except RemoteVaultError as error:
            self._show_warning(str(error))
        else:
            if removal is not None and getattr(removal, "error", ""):
                self._show_warning(
                    translation_manager.translate(
                        "VaultManagementDialog",
                        "The saved credential was removed, but the "
                        "authorization could not be revoked: {error}",
                    ).format(error=removal.error)
                )
        self._refresh()

    def delete_vault(self):
        answer = QMessageBox.question(
            self,
            translation_manager.translate(
                "VaultManagementDialog", "Delete Encrypted Vault"
            ),
            translation_manager.translate(
                "VaultManagementDialog",
                "Delete the encrypted vault and all saved passwords? "
                "This cannot be undone.",
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._sessions.destroy_vault()
        except RemoteVaultError as error:
            self._show_warning(str(error))
        self._refresh()
