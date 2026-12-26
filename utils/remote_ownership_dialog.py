# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog for changing the remote owner and/or group of one entry."""

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
)

from app.translation_manager import translation_manager


def ownership_error(owner, group, numeric_ids=False):
    """Returns an error code for invalid owner/group input, or ``None``."""
    owner = "" if owner is None else str(owner).strip()
    group = "" if group is None else str(group).strip()
    if not owner and not group:
        return "empty"
    for value in (owner, group):
        if len(value) > 255 or any(
            ord(character) < 32 or ord(character) == 127
            for character in value
        ):
            return "invalid"
    if numeric_ids:
        for value in (owner, group):
            if not value:
                continue
            if not (value.isascii() and value.isdigit()):
                return "numeric"
            if int(value) > 0xFFFFFFFF:
                return "numeric"
    else:
        for value in (owner, group):
            if any(character.isspace() for character in value):
                return "invalid"
    return None


def normalize_ownership(owner, group, numeric_ids=False):
    """Returns stripped ``(owner, group)`` values or ``None`` when invalid."""
    if ownership_error(owner, group, numeric_ids=numeric_ids) is not None:
        return None
    return (
        "" if owner is None else str(owner).strip(),
        "" if group is None else str(group).strip(),
    )


class RemoteOwnershipDialog(QDialog):
    """Asks for a remote owner and/or group before queueing the change."""

    def __init__(
        self,
        parent=None,
        path="",
        owner="",
        group="",
        numeric_ids=False,
    ):
        super().__init__(parent)
        self._ownership = None
        self._numeric_ids = bool(numeric_ids)
        self.setWindowTitle(
            translation_manager.translate(
                "RemoteOwnershipDialog", "Change Owner & Group"
            )
        )

        layout = QFormLayout(self)
        if path:
            path_label = QLabel(str(path))
            path_label.setWordWrap(True)
            layout.addRow(
                QLabel(
                    translation_manager.translate(
                        "RemoteOwnershipDialog", "Remote path:"
                    )
                ),
                path_label,
            )

        self.owner_edit = QLineEdit(str(owner or ""))
        self.group_edit = QLineEdit(str(group or ""))
        placeholder = translation_manager.translate(
            "RemoteOwnershipDialog", "e.g. 1000"
        )
        self.owner_edit.setPlaceholderText(placeholder)
        self.group_edit.setPlaceholderText(placeholder)
        layout.addRow(
            QLabel(
                translation_manager.translate(
                    "RemoteOwnershipDialog", "Owner:"
                )
            ),
            self.owner_edit,
        )
        layout.addRow(
            QLabel(
                translation_manager.translate(
                    "RemoteOwnershipDialog", "Group:"
                )
            ),
            self.group_edit,
        )

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = self.button_box.button(
            QDialogButtonBox.StandardButton.Ok
        )
        ok_button.setText(translation_manager.translate("Buttons", "OK"))
        cancel_button = self.button_box.button(
            QDialogButtonBox.StandardButton.Cancel
        )
        cancel_button.setText(translation_manager.translate("Buttons", "Cancel"))
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addRow(self.button_box)

    def _validation_message(self, error):
        if error == "empty":
            key = "Enter an owner or group."
        elif error == "numeric":
            key = "Owner and group must be numeric IDs for SFTP."
        else:
            key = "Invalid owner or group."
        return translation_manager.translate("RemoteOwnershipDialog", key)

    def accept(self):
        owner = self.owner_edit.text()
        group = self.group_edit.text()
        error = ownership_error(
            owner, group, numeric_ids=self._numeric_ids
        )
        if error is not None:
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "RemoteOwnershipDialog", "Invalid Owner & Group"
                ),
                self._validation_message(error),
            )
            return
        self._ownership = normalize_ownership(
            owner, group, numeric_ids=self._numeric_ids
        )
        super().accept()

    def get_ownership(self):
        return self._ownership

    def ownership(self):
        return self._ownership
