# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog for listing and changing sharing permissions on a remote entry."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.translation_manager import translation_manager

SHARE_TYPES = ("user", "group", "domain", "anyone")
SHARE_ROLES = ("reader", "commenter", "writer", "owner")


def share_recipient_error(permission_type, recipient):
    """Returns an error code for invalid share recipient input, or ``None``."""
    permission_type = str(permission_type or "").strip().lower()
    recipient = "" if recipient is None else str(recipient).strip()
    if permission_type not in SHARE_TYPES:
        return "type"
    if permission_type in ("user", "group"):
        if (
            not recipient
            or any(character.isspace() for character in recipient)
            or recipient.count("@") != 1
        ):
            return "email"
        local, domain = recipient.split("@", 1)
        if (
            not local
            or not domain
            or "." not in domain
            or any(character in domain for character in "/\\")
        ):
            return "email"
        return None
    if permission_type == "domain":
        if (
            not recipient
            or any(character.isspace() for character in recipient)
            or "/" in recipient
            or "\\" in recipient
            or "@" in recipient
            or "." not in recipient
        ):
            return "domain"
        return None
    return None


def normalize_permission_request(
    permission_type, role, recipient="", allow_file_discovery=False
):
    """Returns a ``create_permission`` argument dict, or ``None`` when invalid."""
    permission_type = str(permission_type or "").strip().lower()
    role = str(role or "").strip().lower()
    recipient = "" if recipient is None else str(recipient).strip()
    if permission_type not in SHARE_TYPES or role not in SHARE_ROLES:
        return None
    if share_recipient_error(permission_type, recipient) is not None:
        return None
    return {
        "permission_type": permission_type,
        "role": role,
        "email_address": (
            recipient if permission_type in ("user", "group") else ""
        ),
        "domain": recipient if permission_type == "domain" else "",
        "allow_file_discovery": (
            bool(allow_file_discovery)
            if permission_type in ("domain", "anyone")
            else False
        ),
    }


def permission_type_label(permission_type):
    """Returns the translated display label for a permission type."""
    labels = {
        "user": translation_manager.translate("RemoteShareDialog", "User"),
        "group": translation_manager.translate("RemoteShareDialog", "Group"),
        "domain": translation_manager.translate(
            "RemoteShareDialog", "Domain"
        ),
        "anyone": translation_manager.translate(
            "RemoteShareDialog", "Anyone with the link"
        ),
    }
    key = str(permission_type or "")
    return labels.get(key, key)


def permission_role_label(role):
    """Returns the translated display label for a permission role."""
    labels = {
        "reader": translation_manager.translate(
            "RemoteShareDialog", "Reader"
        ),
        "commenter": translation_manager.translate(
            "RemoteShareDialog", "Commenter"
        ),
        "writer": translation_manager.translate(
            "RemoteShareDialog", "Writer"
        ),
        "owner": translation_manager.translate(
            "RemoteShareDialog", "Owner"
        ),
    }
    key = str(role or "")
    return labels.get(key, key)


def permission_recipient_label(permission):
    """Returns the address, domain or link label shown for a permission."""
    email_address = str(getattr(permission, "email_address", "") or "").strip()
    if email_address:
        return email_address
    domain = str(getattr(permission, "domain", "") or "").strip()
    if domain:
        return domain
    permission_type = str(getattr(permission, "type", "") or "").strip()
    if permission_type == "anyone":
        return translation_manager.translate(
            "RemoteShareDialog", "Anyone with the link"
        )
    display_name = str(getattr(permission, "display_name", "") or "").strip()
    return display_name or str(getattr(permission, "id", "") or "")


class RemoteShareDialog(QDialog):
    """Lists sharing permissions and lets the user add, update or remove them."""

    def __init__(self, parent=None, path="", filesystem=None):
        super().__init__(parent)
        self._path = str(path or "")
        self._filesystem = filesystem
        self._permissions = []
        self.last_error = ""
        self.last_link = ""
        self.setWindowTitle(
            translation_manager.translate("RemoteShareDialog", "Share...")
        )
        self.setModal(True)

        layout = QVBoxLayout(self)

        path_label = QLabel(self._path)
        path_label.setWordWrap(True)
        layout.addWidget(
            QLabel(
                translation_manager.translate(
                    "RemoteShareDialog", "Remote path:"
                )
            )
        )
        layout.addWidget(path_label)

        link_label = QLabel(
            translation_manager.translate(
                "RemoteShareDialog", "Sharing link:"
            )
        )
        layout.addWidget(link_label)
        link_row = QHBoxLayout()
        self.link_edit = QLineEdit()
        self.link_edit.setReadOnly(True)
        self.link_edit.setPlaceholderText(
            translation_manager.translate(
                "RemoteShareDialog", "No link loaded yet"
            )
        )
        link_row.addWidget(self.link_edit, 1)
        self.copy_link_button = QPushButton(
            translation_manager.translate(
                "RemoteShareDialog", "Copy Link"
            )
        )
        self.copy_link_button.clicked.connect(self.copy_share_link)
        link_row.addWidget(self.copy_link_button)
        layout.addLayout(link_row)

        form = QFormLayout()
        self.type_combo = QComboBox()
        for permission_type in SHARE_TYPES:
            self.type_combo.addItem(
                permission_type_label(permission_type), permission_type
            )
        form.addRow(
            QLabel(translation_manager.translate("RemoteShareDialog", "Type:")),
            self.type_combo,
        )

        self.recipient_label = QLabel(
            translation_manager.translate(
                "RemoteShareDialog", "Email address:"
            )
        )
        self.recipient_edit = QLineEdit()
        self.recipient_edit.setPlaceholderText(
            translation_manager.translate(
                "RemoteShareDialog", "name@example.com"
            )
        )
        form.addRow(self.recipient_label, self.recipient_edit)

        self.role_combo = QComboBox()
        for role in SHARE_ROLES:
            self.role_combo.addItem(permission_role_label(role), role)
        form.addRow(
            QLabel(translation_manager.translate("RemoteShareDialog", "Role:")),
            self.role_combo,
        )

        self.discovery_checkbox = QCheckBox(
            translation_manager.translate(
                "RemoteShareDialog", "Allow file discovery"
            )
        )
        form.addRow("", self.discovery_checkbox)

        self.notify_checkbox = QCheckBox(
            translation_manager.translate(
                "RemoteShareDialog", "Send notification email"
            )
        )
        self.notify_checkbox.setChecked(True)
        form.addRow("", self.notify_checkbox)

        self.add_button = QPushButton(
            translation_manager.translate("RemoteShareDialog", "Add")
        )
        form.addRow("", self.add_button)
        layout.addLayout(form)

        self.people_label = QLabel(
            translation_manager.translate(
                "RemoteShareDialog", "People with access:"
            )
        )
        layout.addWidget(self.people_label)

        self.permissions_table = QTableWidget(0, 3)
        self.permissions_table.setHorizontalHeaderLabels(
            [
                translation_manager.translate("RemoteShareDialog", "Type"),
                translation_manager.translate("RemoteShareDialog", "Role"),
                translation_manager.translate(
                    "RemoteShareDialog", "Recipient"
                ),
            ]
        )
        self.permissions_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.permissions_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.permissions_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.permissions_table.horizontalHeader().setStretchLastSection(True)
        self.permissions_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.permissions_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self.permissions_table.itemSelectionChanged.connect(
            self._update_action_buttons
        )
        layout.addWidget(self.permissions_table)

        actions = QHBoxLayout()
        self.change_role_button = QPushButton(
            translation_manager.translate(
                "RemoteShareDialog", "Change Role..."
            )
        )
        self.change_role_button.clicked.connect(self.change_selected_role)
        self.remove_button = QPushButton(
            translation_manager.translate("RemoteShareDialog", "Remove")
        )
        self.remove_button.clicked.connect(self.remove_selected)
        self.refresh_button = QPushButton(
            translation_manager.translate("RemoteShareDialog", "Refresh")
        )
        self.refresh_button.clicked.connect(self.refresh)
        self.close_button = QPushButton(
            translation_manager.translate("Buttons", "Close")
        )
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.change_role_button)
        actions.addWidget(self.remove_button)
        actions.addStretch(1)
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)

        self.type_combo.currentIndexChanged.connect(
            self._update_type_fields
        )
        self.add_button.clicked.connect(self.add_permission)
        self._update_type_fields()
        self._update_action_buttons()
        if self._filesystem is not None:
            self.refresh()

    def permissions(self):
        """Returns the most recently loaded permission list."""
        return list(self._permissions)

    def _show_error(self, message):
        QMessageBox.warning(
            self,
            translation_manager.translate(
                "RemoteShareDialog", "Sharing Failed"
            ),
            str(message),
        )

    def _validation_message(self, error):
        if error == "email":
            return translation_manager.translate(
                "RemoteShareDialog", "Enter a valid email address."
            )
        if error == "domain":
            return translation_manager.translate(
                "RemoteShareDialog", "Enter a valid domain name."
            )
        return translation_manager.translate(
            "RemoteShareDialog", "Select a permission type and role."
        )

    def _update_type_fields(self):
        permission_type = self.type_combo.currentData() or "user"
        needs_recipient = permission_type in ("user", "group", "domain")
        self.recipient_edit.setEnabled(needs_recipient)
        if permission_type in ("user", "group"):
            self.recipient_label.setText(
                translation_manager.translate(
                    "RemoteShareDialog", "Email address:"
                )
            )
            self.recipient_edit.setPlaceholderText(
                translation_manager.translate(
                    "RemoteShareDialog", "name@example.com"
                )
            )
        elif permission_type == "domain":
            self.recipient_label.setText(
                translation_manager.translate(
                    "RemoteShareDialog", "Domain:"
                )
            )
            self.recipient_edit.setPlaceholderText(
                translation_manager.translate(
                    "RemoteShareDialog", "example.com"
                )
            )
        else:
            self.recipient_label.setText(
                translation_manager.translate("RemoteShareDialog", "Link:")
            )
            self.recipient_edit.setPlaceholderText(
                translation_manager.translate(
                    "RemoteShareDialog", "Not required for link sharing"
                )
            )
        self.discovery_checkbox.setEnabled(
            permission_type in ("domain", "anyone")
        )
        self.notify_checkbox.setEnabled(
            permission_type in ("user", "group")
        )

    def _update_action_buttons(self):
        selected = self._selected_permission() is not None
        self.change_role_button.setEnabled(selected)
        self.remove_button.setEnabled(selected)

    def _selected_permission(self):
        row = self.permissions_table.currentRow()
        if 0 <= row < len(self._permissions):
            return self._permissions[row]
        return None

    def refresh(self, checked=False, show_errors=True):
        """Reloads the permission list from the provider."""
        if self._filesystem is None:
            return False
        try:
            permissions = list(
                self._filesystem.list_permissions(self._path) or []
            )
        except Exception as error:  # noqa: BLE001 - shown to the user
            self.last_error = str(error)
            if show_errors:
                self._show_error(self.last_error)
            return False
        self.last_error = ""
        self._permissions = list(permissions)
        self.permissions_table.setRowCount(len(self._permissions))
        for row, permission in enumerate(self._permissions):
            type_item = QTableWidgetItem(
                permission_type_label(getattr(permission, "type", ""))
            )
            type_item.setData(
                Qt.ItemDataRole.UserRole, getattr(permission, "id", "")
            )
            self.permissions_table.setItem(row, 0, type_item)
            self.permissions_table.setItem(
                row,
                1,
                QTableWidgetItem(
                    permission_role_label(getattr(permission, "role", ""))
                ),
            )
            self.permissions_table.setItem(
                row,
                2,
                QTableWidgetItem(permission_recipient_label(permission)),
            )
        self.permissions_table.clearSelection()
        self._update_action_buttons()
        return True

    def copy_share_link(self, checked=False):
        """Fetches the provider sharing link and copies it to the clipboard."""
        if self._filesystem is None:
            return False
        getter = getattr(self._filesystem, "get_share_link", None)
        if not callable(getter):
            self._show_error(
                translation_manager.translate(
                    "RemoteShareDialog",
                    "This remote file system does not support sharing links.",
                )
            )
            return False
        try:
            link = str(getter(self._path) or "").strip()
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        if not link:
            self._show_error(
                translation_manager.translate(
                    "RemoteShareDialog",
                    "The provider did not return a sharing link.",
                )
            )
            return False
        self.last_link = link
        self.link_edit.setText(link)
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(link)
        return True

    def add_permission(self, checked=False):
        """Validates the form and creates a new permission."""
        if self._filesystem is None:
            return False
        permission_type = self.type_combo.currentData()
        role = self.role_combo.currentData()
        recipient = self.recipient_edit.text().strip()
        error = share_recipient_error(permission_type, recipient)
        request = normalize_permission_request(
            permission_type,
            role,
            recipient,
            self.discovery_checkbox.isChecked(),
        )
        if error is not None or request is None:
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "RemoteShareDialog", "Invalid Permission"
                ),
                self._validation_message(error),
            )
            return False
        try:
            self._filesystem.create_permission(
                self._path,
                request["permission_type"],
                request["role"],
                email_address=request["email_address"],
                domain=request["domain"],
                allow_file_discovery=request["allow_file_discovery"],
                send_notification_email=self.notify_checkbox.isChecked(),
            )
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        self.recipient_edit.clear()
        self.refresh(show_errors=False)
        return True

    def change_selected_role(self, checked=False):
        """Changes the role of the selected permission."""
        if self._filesystem is None:
            return False
        permission = self._selected_permission()
        if permission is None:
            return False
        roles = list(SHARE_ROLES)
        labels = [permission_role_label(role) for role in roles]
        current_role = str(getattr(permission, "role", "") or "")
        current_index = (
            roles.index(current_role) if current_role in roles else 0
        )
        selected_label, accepted = QInputDialog.getItem(
            self,
            translation_manager.translate(
                "RemoteShareDialog", "Change Role"
            ),
            translation_manager.translate(
                "RemoteShareDialog", "Select a new role:"
            ),
            labels,
            current_index,
            False,
        )
        if not accepted or selected_label not in labels:
            return False
        role = roles[labels.index(selected_label)]
        if role == current_role:
            return False
        try:
            self._filesystem.update_permission(
                self._path, permission.id, role
            )
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        self.refresh(show_errors=False)
        return True

    def remove_selected(self, checked=False):
        """Removes the selected permission after confirmation."""
        if self._filesystem is None:
            return False
        permission = self._selected_permission()
        if permission is None:
            return False
        recipient = permission_recipient_label(permission)
        answer = QMessageBox.question(
            self,
            translation_manager.translate(
                "RemoteShareDialog", "Remove Permission"
            ),
            translation_manager.translate(
                "RemoteShareDialog", "Remove access for '{recipient}'?"
            ).format(recipient=recipient),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        try:
            self._filesystem.delete_permission(
                self._path, permission.id
            )
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        self.refresh(show_errors=False)
        return True
