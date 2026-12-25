# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog for changing Unix permission bits on a remote entry."""

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
)

from app.translation_manager import translation_manager


def parse_permission_mode(text):
    """Parses a 1-4 digit octal permission string into permission bits."""
    if not isinstance(text, str):
        return None
    value = text.strip().lower()
    if not value:
        return None
    if value.startswith("0o"):
        value = value[2:]
    if not value or len(value) > 4:
        return None
    if any(character not in "01234567" for character in value):
        return None
    parsed = int(value, 8)
    if parsed < 0 or parsed > 0o7777:
        return None
    return parsed


class RemotePermissionsDialog(QDialog):
    """Asks for octal permissions and validates them before accepting."""

    def __init__(self, parent=None, path="", mode=0, permissions=""):
        super().__init__(parent)
        self._mode = None
        self.setWindowTitle(
            translation_manager.translate(
                "RemotePermissionsDialog", "Change Permissions"
            )
        )

        layout = QFormLayout(self)
        if path:
            path_label = QLabel(str(path))
            path_label.setWordWrap(True)
            layout.addRow(
                QLabel(
                    translation_manager.translate(
                        "RemotePermissionsDialog", "Remote path:"
                    )
                ),
                path_label,
            )
        if permissions:
            layout.addRow(
                QLabel(
                    translation_manager.translate(
                        "RemotePermissionsDialog", "Current permissions:"
                    )
                ),
                QLabel(str(permissions)),
            )

        self.mode_edit = QLineEdit()
        if mode:
            try:
                self.mode_edit.setText(f"{int(mode) & 0o7777:04o}")
            except (TypeError, ValueError):
                self.mode_edit.setText("")
        self.mode_edit.setPlaceholderText(
            translation_manager.translate(
                "RemotePermissionsDialog", "e.g. 0644"
            )
        )
        layout.addRow(
            QLabel(
                translation_manager.translate(
                    "RemotePermissionsDialog", "Permission mode (octal):"
                )
            ),
            self.mode_edit,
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

    def accept(self):
        text = self.mode_edit.text()
        parsed = parse_permission_mode(text)
        if parsed is None:
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "RemotePermissionsDialog", "Invalid Permissions"
                ),
                translation_manager.translate(
                    "RemotePermissionsDialog",
                    "Invalid permission mode: {mode}",
                ).format(mode=text),
            )
            return
        self._mode = parsed
        super().accept()

    def get_mode(self):
        return self._mode

    def mode(self):
        return self._mode
