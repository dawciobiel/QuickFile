# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog for listing and changing sharing permissions on a remote entry."""

from __future__ import annotations

from PyQt6.QtCore import QDateTime, Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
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
SHARED_DRIVE_ROLES = (
    "organizer",
    "fileorganizer",
    "writer",
    "commenter",
    "reader",
)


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
    permission_type,
    role,
    recipient="",
    allow_file_discovery=False,
    expiration_time="",
    roles=SHARE_ROLES,
):
    """Returns a ``create_permission`` argument dict, or ``None`` when invalid."""
    permission_type = str(permission_type or "").strip().lower()
    role = str(role or "").strip().lower()
    recipient = "" if recipient is None else str(recipient).strip()
    if permission_type not in SHARE_TYPES or role not in roles:
        return None
    if share_recipient_error(permission_type, recipient) is not None:
        return None
    request = {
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
    expiration = str(expiration_time or "").strip()
    if expiration:
        request["expiration_time"] = expiration
    return request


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
        "organizer": translation_manager.translate(
            "RemoteShareDialog", "Organizer"
        ),
        "fileorganizer": translation_manager.translate(
            "RemoteShareDialog", "File Organizer"
        ),
    }
    key = str(role or "").strip().lower()
    return labels.get(key, str(role or ""))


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


def permission_expiration_label(permission):
    """Returns the displayed expiration timestamp or a translated never."""
    expiration = str(
        getattr(permission, "expiration_time", "") or ""
    ).strip()
    if expiration:
        return expiration
    return translation_manager.translate("RemoteShareDialog", "Never")


def permission_access_label(permission):
    """Returns whether a permission is direct or inherited."""
    if getattr(permission, "inherited", False):
        source = str(getattr(permission, "inherited_from", "") or "").strip()
        if source:
            return translation_manager.translate(
                "RemoteShareDialog", "Inherited from {source}"
            ).format(source=source)
        return translation_manager.translate("RemoteShareDialog", "Inherited")
    return translation_manager.translate("RemoteShareDialog", "Direct")


def format_expiration_time(qdatetime):
    """Formats a QDateTime as a UTC RFC 3339 timestamp."""
    utc = qdatetime.toUTC()
    date_text = utc.date().toString("yyyy-MM-dd")
    time_text = utc.time().toString("HH:mm:ss")
    return f"{date_text}T{time_text}Z"


class RemoteExpirationDialog(QDialog):
    """Small dialog that sets or clears one permission's expiration."""

    def __init__(self, parent=None, expiration_time=""):
        super().__init__(parent)
        self.setWindowTitle(
            translation_manager.translate(
                "RemoteShareDialog", "Change Expiration"
            )
        )
        self.setModal(True)
        initial = str(expiration_time or "").strip()
        layout = QVBoxLayout(self)
        self.expiration_checkbox = QCheckBox(
            translation_manager.translate("RemoteShareDialog", "Set expiration")
        )
        self.expiration_checkbox.setChecked(bool(initial))
        layout.addWidget(self.expiration_checkbox)

        self.expiration_edit = QDateTimeEdit()
        self.expiration_edit.setCalendarPopup(True)
        self.expiration_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        if initial:
            parsed = QDateTime.fromString(initial, Qt.DateFormat.ISODate)
            if parsed.isValid():
                self.expiration_edit.setDateTime(parsed)
            else:
                self.expiration_edit.setDateTime(
                    QDateTime.currentDateTime().addDays(7)
                )
        else:
            self.expiration_edit.setDateTime(
                QDateTime.currentDateTime().addDays(7)
            )
        self.expiration_edit.setEnabled(bool(initial))
        layout.addWidget(self.expiration_edit)
        self.expiration_checkbox.toggled.connect(
            self.expiration_edit.setEnabled
        )

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            translation_manager.translate("Buttons", "OK")
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            translation_manager.translate("Buttons", "Cancel")
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_expiration(self):
        """Returns the selected RFC 3339 timestamp, or empty to clear it."""
        if not self.expiration_checkbox.isChecked():
            return ""
        return format_expiration_time(self.expiration_edit.dateTime())


class RemoteShareDialog(QDialog):
    """Lists sharing permissions and lets the user add, update or remove them."""

    def __init__(
        self,
        parent=None,
        path="",
        filesystem=None,
        drive_id="",
        drive_name="",
    ):
        super().__init__(parent)
        self._path = str(path or "")
        self._drive_id = str(drive_id or "")
        self._drive_name = str(drive_name or "")
        self._filesystem = filesystem
        self._roles = (
            SHARED_DRIVE_ROLES if self._drive_id else SHARE_ROLES
        )
        self._permissions = []
        self.last_error = ""
        self.last_link = ""
        if self._drive_id:
            title = translation_manager.translate(
                "RemoteShareDialog", "Shared Drive Members"
            )
        else:
            title = translation_manager.translate(
                "RemoteShareDialog", "Share..."
            )
        self.setWindowTitle(title)
        self.setModal(True)

        layout = QVBoxLayout(self)

        if self._drive_id:
            target_text = (
                f"{self._drive_name} ({self._drive_id})"
                if self._drive_name
                else self._drive_id
            )
            header_label = translation_manager.translate(
                "RemoteShareDialog", "Shared Drive:"
            )
        else:
            target_text = self._path
            header_label = translation_manager.translate(
                "RemoteShareDialog", "Remote path:"
            )
        path_label = QLabel(target_text)
        path_label.setWordWrap(True)
        layout.addWidget(QLabel(header_label))
        layout.addWidget(path_label)

        if not self._drive_id:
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
        else:
            self.link_edit = QLineEdit()
            self.link_edit.setVisible(False)
            self.copy_link_button = QPushButton()
            self.copy_link_button.setVisible(False)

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
        for role in self._roles:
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

        self.expiration_checkbox = QCheckBox(
            translation_manager.translate(
                "RemoteShareDialog", "Set expiration"
            )
        )
        form.addRow("", self.expiration_checkbox)
        self.expiration_edit = QDateTimeEdit(
            QDateTime.currentDateTime().addDays(7)
        )
        self.expiration_edit.setCalendarPopup(True)
        self.expiration_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        form.addRow(
            QLabel(
                translation_manager.translate("RemoteShareDialog", "Expires:")
            ),
            self.expiration_edit,
        )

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

        self.permissions_table = QTableWidget(0, 5)
        self.permissions_table.setHorizontalHeaderLabels(
            [
                translation_manager.translate("RemoteShareDialog", "Type"),
                translation_manager.translate("RemoteShareDialog", "Role"),
                translation_manager.translate(
                    "RemoteShareDialog", "Recipient"
                ),
                translation_manager.translate(
                    "RemoteShareDialog", "Expires"
                ),
                translation_manager.translate(
                    "RemoteShareDialog", "Access"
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
        self.expiration_button = QPushButton(
            translation_manager.translate(
                "RemoteShareDialog", "Change Expiration..."
            )
        )
        self.expiration_button.clicked.connect(
            self.change_selected_expiration
        )
        self.remove_button = QPushButton(
            translation_manager.translate("RemoteShareDialog", "Remove")
        )
        self.remove_button.clicked.connect(self.remove_selected)
        self.transfer_button = QPushButton(
            translation_manager.translate(
                "RemoteShareDialog", "Transfer Ownership..."
            )
        )
        self.transfer_button.clicked.connect(
            self.transfer_selected_ownership
        )
        self.transfer_button.setVisible(not self._drive_id)
        self.refresh_button = QPushButton(
            translation_manager.translate("RemoteShareDialog", "Refresh")
        )
        self.refresh_button.clicked.connect(self.refresh)
        self.close_button = QPushButton(
            translation_manager.translate("Buttons", "Close")
        )
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.change_role_button)
        actions.addWidget(self.expiration_button)
        actions.addWidget(self.remove_button)
        actions.addWidget(self.transfer_button)
        actions.addStretch(1)
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)

        self.type_combo.currentIndexChanged.connect(
            self._update_type_fields
        )
        self.expiration_checkbox.toggled.connect(
            self._update_expiration_enabled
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
        can_expire = permission_type in ("user", "group")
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
        self.expiration_checkbox.setEnabled(can_expire)
        if not can_expire:
            self.expiration_checkbox.setChecked(False)
        self.expiration_edit.setEnabled(
            can_expire and self.expiration_checkbox.isChecked()
        )

    def _update_expiration_enabled(self, checked=False):
        permission_type = self.type_combo.currentData() or "user"
        self.expiration_edit.setEnabled(
            permission_type in ("user", "group") and bool(checked)
        )

    def _update_action_buttons(self):
        permission = self._selected_permission()
        editable = permission is not None and not bool(
            getattr(permission, "inherited", False)
        )
        self.change_role_button.setEnabled(editable)
        self.expiration_button.setEnabled(editable)
        self.remove_button.setEnabled(editable)
        can_transfer = (
            editable
            and not self._drive_id
            and str(getattr(permission, "type", "") or "") == "user"
            and bool(
                str(getattr(permission, "email_address", "") or "").strip()
            )
        )
        self.transfer_button.setEnabled(bool(can_transfer))

    def _selected_permission(self):
        row = self.permissions_table.currentRow()
        if 0 <= row < len(self._permissions):
            return self._permissions[row]
        return None

    def _list_provider_permissions(self):
        if self._drive_id:
            return self._filesystem.list_shared_drive_permissions(
                self._drive_id
            )
        return self._filesystem.list_permissions(self._path)

    def refresh(self, checked=False, show_errors=True):
        """Reloads the permission list from the provider."""
        if self._filesystem is None:
            return False
        try:
            permissions = list(self._list_provider_permissions() or [])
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
            self.permissions_table.setItem(
                row,
                3,
                QTableWidgetItem(permission_expiration_label(permission)),
            )
            access_item = QTableWidgetItem(
                permission_access_label(permission)
            )
            inherited_from = str(
                getattr(permission, "inherited_from", "") or ""
            ).strip()
            if inherited_from:
                access_item.setToolTip(
                    translation_manager.translate(
                        "RemoteShareDialog", "Inherited from {source}"
                    ).format(source=inherited_from)
                )
            self.permissions_table.setItem(row, 4, access_item)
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
        expiration = ""
        if (
            permission_type in ("user", "group")
            and self.expiration_checkbox.isChecked()
        ):
            expiration = format_expiration_time(
                self.expiration_edit.dateTime()
            )
        request = normalize_permission_request(
            permission_type,
            role,
            recipient,
            self.discovery_checkbox.isChecked(),
            expiration_time=expiration,
            roles=self._roles,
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
            if self._drive_id:
                self._filesystem.create_shared_drive_permission(
                    self._drive_id,
                    request["permission_type"],
                    request["role"],
                    email_address=request["email_address"],
                    domain=request["domain"],
                    allow_file_discovery=request["allow_file_discovery"],
                    send_notification_email=(
                        self.notify_checkbox.isChecked()
                    ),
                    expiration_time=request.get("expiration_time", ""),
                )
            else:
                options = {
                    "email_address": request["email_address"],
                    "domain": request["domain"],
                    "allow_file_discovery": request["allow_file_discovery"],
                    "send_notification_email": (
                        self.notify_checkbox.isChecked()
                    ),
                }
                if request.get("expiration_time"):
                    options["expiration_time"] = request["expiration_time"]
                self._filesystem.create_permission(
                    self._path,
                    request["permission_type"],
                    request["role"],
                    **options,
                )
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        self.recipient_edit.clear()
        self.expiration_checkbox.setChecked(False)
        self.refresh(show_errors=False)
        return True

    def change_selected_role(self, checked=False):
        """Changes the role of the selected permission."""
        if self._filesystem is None:
            return False
        permission = self._selected_permission()
        if permission is None or getattr(permission, "inherited", False):
            return False
        roles = list(self._roles)
        labels = [permission_role_label(role) for role in roles]
        current_role = str(getattr(permission, "role", "") or "").lower()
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
            if self._drive_id:
                self._filesystem.update_shared_drive_permission(
                    self._drive_id, permission.id, role
                )
            else:
                self._filesystem.update_permission(
                    self._path, permission.id, role
                )
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        self.refresh(show_errors=False)
        return True

    def change_selected_expiration(self, checked=False):
        """Changes or clears the expiration of the selected permission."""
        if self._filesystem is None:
            return False
        permission = self._selected_permission()
        if permission is None or getattr(permission, "inherited", False):
            return False
        dialog = RemoteExpirationDialog(
            self,
            expiration_time=getattr(permission, "expiration_time", ""),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        expiration = dialog.get_expiration()
        if expiration == str(
            getattr(permission, "expiration_time", "") or ""
        ).strip():
            return False
        try:
            if self._drive_id:
                self._filesystem.update_shared_drive_permission(
                    self._drive_id,
                    permission.id,
                    permission.role,
                    expiration_time=expiration or None,
                    remove_expiration=not expiration,
                )
            else:
                self._filesystem.update_permission(
                    self._path,
                    permission.id,
                    permission.role,
                    expiration_time=expiration or None,
                    remove_expiration=not expiration,
                )
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        self.refresh(show_errors=False)
        return True

    def transfer_selected_ownership(self, checked=False):
        """Transfers ownership of the entry to the selected user."""
        if self._filesystem is None or self._drive_id:
            return False
        permission = self._selected_permission()
        if (
            permission is None
            or getattr(permission, "inherited", False)
            or str(getattr(permission, "type", "") or "") != "user"
        ):
            return False
        email = str(getattr(permission, "email_address", "") or "").strip()
        if not email:
            return False
        answer = QMessageBox.question(
            self,
            translation_manager.translate(
                "RemoteShareDialog", "Transfer Ownership"
            ),
            translation_manager.translate(
                "RemoteShareDialog",
                "Transfer ownership to '{email}'? The current owner will "
                "become an editor.",
            ).format(email=email),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        transfer = getattr(self._filesystem, "transfer_ownership", None)
        if not callable(transfer):
            self._show_error(
                translation_manager.translate(
                    "RemoteShareDialog",
                    "This remote file system does not support transferring "
                    "ownership.",
                )
            )
            return False
        try:
            transfer(
                self._path,
                email,
                send_notification_email=(
                    self.notify_checkbox.isChecked()
                ),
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
        if permission is None or getattr(permission, "inherited", False):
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
            if self._drive_id:
                self._filesystem.delete_shared_drive_permission(
                    self._drive_id, permission.id
                )
            else:
                self._filesystem.delete_permission(
                    self._path, permission.id
                )
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_error(str(error))
            return False
        self.refresh(show_errors=False)
        return True
