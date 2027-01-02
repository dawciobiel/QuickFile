# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Sharing dialog validation and Drive permission actions."""

from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QDateTime, Qt
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from app.plugin_system.api import RemotePermission
from ui.remote_share_dialog import (
    RemoteExpirationDialog,
    RemoteShareDialog,
    normalize_permission_request,
    permission_access_label,
    permission_expiration_label,
    permission_recipient_label,
    permission_role_label,
    permission_type_label,
    share_recipient_error,
)


class FakeFilesystem:
    def __init__(self, permissions=None):
        self.permissions = list(permissions or [])
        self.list_calls = []
        self.created = []
        self.updated = []
        self.deleted = []
        self.list_error = None
        self.write_error = None
        self.link = "https://drive.google.com/file/d/file-id/view"
        self.link_calls = []
        self.link_error = None
        self.transfers = []

    def list_permissions(self, path):
        self.list_calls.append(path)
        if self.list_error is not None:
            raise self.list_error
        return list(self.permissions)

    def create_permission(self, path, permission_type, role, **kwargs):
        if self.write_error is not None:
            raise self.write_error
        self.created.append((path, permission_type, role, kwargs))
        permission = RemotePermission(
            id="new-id",
            permission_type=permission_type,
            role=role,
            email_address=kwargs.get("email_address", ""),
            domain=kwargs.get("domain", ""),
            allow_file_discovery=kwargs.get("allow_file_discovery", False),
        )
        self.permissions.append(permission)
        return permission

    def update_permission(self, path, permission_id, role, **kwargs):
        if self.write_error is not None:
            raise self.write_error
        if kwargs:
            self.updated.append((path, permission_id, role, kwargs))
        else:
            self.updated.append((path, permission_id, role))
        return SimpleNamespace(id=permission_id, role=role)

    def transfer_ownership(self, path, email_address, **kwargs):
        if self.write_error is not None:
            raise self.write_error
        self.transfers.append((path, email_address, kwargs))
        return RemotePermission(
            id="owner-id",
            permission_type="user",
            role="owner",
            email_address=email_address,
        )

    def delete_permission(self, path, permission_id):
        if self.write_error is not None:
            raise self.write_error
        self.deleted.append((path, permission_id))

    def get_share_link(self, path):
        self.link_calls.append(path)
        if self.link_error is not None:
            raise self.link_error
        return self.link


@pytest.mark.parametrize(
    "permission_type, recipient",
    [
        ("user", "alice@example.com"),
        ("group", "team@example.com"),
        ("domain", "example.com"),
        ("anyone", ""),
    ],
)
def test_share_recipient_accepts_valid_inputs(permission_type, recipient):
    assert share_recipient_error(permission_type, recipient) is None


@pytest.mark.parametrize(
    "permission_type, recipient, error",
    [
        ("person", "alice@example.com", "type"),
        ("user", "", "email"),
        ("user", "alice", "email"),
        ("user", "alice@example", "email"),
        ("user", "alice @example.com", "email"),
        ("group", "a@b@example.com", "email"),
        ("domain", "", "domain"),
        ("domain", "localhost", "domain"),
        ("domain", "example.com/path", "domain"),
        ("domain", "user@example.com", "domain"),
        ("domain", "exa mple.com", "domain"),
    ],
)
def test_share_recipient_rejects_invalid_inputs(
    permission_type, recipient, error
):
    assert share_recipient_error(permission_type, recipient) == error


def test_normalize_permission_request_maps_recipient_fields():
    assert normalize_permission_request(
        "user", "writer", "alice@example.com", allow_file_discovery=True
    ) == {
        "permission_type": "user",
        "role": "writer",
        "email_address": "alice@example.com",
        "domain": "",
        "allow_file_discovery": False,
    }
    assert normalize_permission_request(
        "domain", "reader", "Example.COM", allow_file_discovery=True
    ) == {
        "permission_type": "domain",
        "role": "reader",
        "email_address": "",
        "domain": "Example.COM",
        "allow_file_discovery": True,
    }
    assert normalize_permission_request(
        "anyone", "reader", allow_file_discovery=True
    ) == {
        "permission_type": "anyone",
        "role": "reader",
        "email_address": "",
        "domain": "",
        "allow_file_discovery": True,
    }
    assert normalize_permission_request("user", "admin", "a@b.com") is None
    assert normalize_permission_request("user", "reader", "bad") is None


def test_permission_labels_cover_types_roles_and_recipients():
    assert permission_type_label("user") == "User"
    assert permission_type_label("unknown") == "unknown"
    assert permission_role_label("writer") == "Writer"
    assert permission_role_label("unknown") == "unknown"
    assert (
        permission_recipient_label(
            RemotePermission(
                id="p1",
                permission_type="user",
                role="reader",
                email_address="alice@example.com",
            )
        )
        == "alice@example.com"
    )
    assert (
        permission_recipient_label(
            RemotePermission(
                id="p2",
                permission_type="domain",
                role="reader",
                domain="example.com",
            )
        )
        == "example.com"
    )
    assert (
        permission_recipient_label(
            RemotePermission(
                id="p3", permission_type="anyone", role="reader"
            )
        )
        == "Anyone with the link"
    )
    assert (
        permission_recipient_label(
            RemotePermission(
                id="p4",
                permission_type="user",
                role="reader",
                display_name="Alice",
            )
        )
        == "Alice"
    )


def test_dialog_lists_permissions_and_action_buttons(qapp):
    filesystem = FakeFilesystem(
        [
            RemotePermission(
                id="p1",
                permission_type="user",
                role="owner",
                email_address="owner@example.com",
            ),
            RemotePermission(
                id="p2",
                permission_type="anyone",
                role="reader",
            ),
        ]
    )

    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )

    assert filesystem.list_calls == ["gdrive://Work/file.txt"]
    assert dialog.permissions_table.rowCount() == 2
    assert dialog.permissions_table.item(0, 0).data(256) == "p1"
    assert dialog.permissions_table.item(0, 1).text() == "Owner"
    assert dialog.permissions_table.item(0, 2).text() == "owner@example.com"
    assert (
        dialog.permissions_table.item(1, 2).text() == "Anyone with the link"
    )
    assert not dialog.change_role_button.isEnabled()
    assert not dialog.remove_button.isEnabled()


def test_dialog_updates_fields_for_selected_permission_type(qapp):
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=FakeFilesystem()
    )

    dialog.type_combo.setCurrentIndex(
        dialog.type_combo.findData("domain")
    )
    assert dialog.recipient_edit.isEnabled()
    assert dialog.discovery_checkbox.isEnabled()
    assert not dialog.notify_checkbox.isEnabled()

    dialog.type_combo.setCurrentIndex(
        dialog.type_combo.findData("anyone")
    )
    assert not dialog.recipient_edit.isEnabled()
    assert dialog.discovery_checkbox.isEnabled()
    assert not dialog.notify_checkbox.isEnabled()

    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("user"))
    assert dialog.recipient_edit.isEnabled()
    assert not dialog.discovery_checkbox.isEnabled()
    assert dialog.notify_checkbox.isEnabled()


def test_dialog_add_permission_validates_before_calling_provider(
    qapp, mocker
):
    filesystem = FakeFilesystem()
    warning = mocker.patch(
        "ui.remote_share_dialog.QMessageBox.warning"
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("user"))
    dialog.recipient_edit.setText("not-an-email")

    assert dialog.add_permission() is False
    assert filesystem.created == []
    warning.assert_called_once()
    assert warning.call_args.args[2] == "Enter a valid email address."


def test_dialog_add_permission_creates_and_refreshes(qapp):
    filesystem = FakeFilesystem()
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("group"))
    dialog.role_combo.setCurrentIndex(dialog.role_combo.findData("commenter"))
    dialog.recipient_edit.setText("team@example.com")
    dialog.notify_checkbox.setChecked(False)

    assert dialog.add_permission() is True

    assert filesystem.created == [
        (
            "gdrive://Work/file.txt",
            "group",
            "commenter",
            {
                "email_address": "team@example.com",
                "domain": "",
                "allow_file_discovery": False,
                "send_notification_email": False,
            },
        )
    ]
    assert dialog.recipient_edit.text() == ""
    assert dialog.permissions_table.rowCount() == 1
    assert len(filesystem.list_calls) == 2


def test_dialog_add_permission_reports_provider_errors(qapp, mocker):
    filesystem = FakeFilesystem()
    filesystem.write_error = RuntimeError("permission denied")
    warning = mocker.patch(
        "ui.remote_share_dialog.QMessageBox.warning"
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("domain"))
    dialog.recipient_edit.setText("example.com")

    assert dialog.add_permission() is False
    warning.assert_called_once()
    assert warning.call_args.args[2] == "permission denied"


def test_dialog_change_role_updates_selected_permission(qapp, mocker):
    permission = RemotePermission(
        id="p1",
        permission_type="user",
        role="reader",
        email_address="alice@example.com",
    )
    filesystem = FakeFilesystem([permission])
    mocker.patch(
        "ui.remote_share_dialog.QInputDialog.getItem",
        return_value=("Writer", True),
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.permissions_table.selectRow(0)

    assert dialog.change_selected_role() is True

    assert filesystem.updated == [
        ("gdrive://Work/file.txt", "p1", "writer")
    ]


def test_dialog_change_role_ignores_cancel_and_unchanged_role(
    qapp, mocker
):
    permission = RemotePermission(
        id="p1",
        permission_type="user",
        role="reader",
        email_address="alice@example.com",
    )
    filesystem = FakeFilesystem([permission])
    get_item = mocker.patch(
        "ui.remote_share_dialog.QInputDialog.getItem",
        return_value=("Reader", True),
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.permissions_table.selectRow(0)

    assert dialog.change_selected_role() is False
    get_item.return_value = ("Writer", False)
    assert dialog.change_selected_role() is False
    assert filesystem.updated == []


def test_dialog_remove_permission_requires_confirmation(qapp, mocker):
    permission = RemotePermission(
        id="p1",
        permission_type="user",
        role="reader",
        email_address="alice@example.com",
    )
    filesystem = FakeFilesystem([permission])
    question = mocker.patch(
        "ui.remote_share_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.permissions_table.selectRow(0)

    assert dialog.remove_selected() is False
    assert filesystem.deleted == []
    question.return_value = QMessageBox.StandardButton.Yes
    assert dialog.remove_selected() is True
    assert filesystem.deleted == [("gdrive://Work/file.txt", "p1")]


def test_dialog_refresh_reports_list_errors(qapp, mocker):
    filesystem = FakeFilesystem()
    filesystem.list_error = RuntimeError("listing failed")
    warning = mocker.patch(
        "ui.remote_share_dialog.QMessageBox.warning"
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    warning.reset_mock()

    assert dialog.refresh() is False
    assert dialog.last_error == "listing failed"
    warning.assert_called_once()


def test_dialog_copy_link_fetches_shows_and_copies_to_clipboard(qapp):
    link = "https://drive.google.com/file/d/file-id/view"
    filesystem = FakeFilesystem()
    filesystem.link = link
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    assert dialog.link_edit.text() == ""

    assert dialog.copy_share_link() is True

    assert filesystem.link_calls == ["gdrive://Work/file.txt"]
    assert dialog.last_link == link
    assert dialog.link_edit.text() == link
    assert QApplication.clipboard().text() == link


def test_dialog_copy_link_reports_provider_error(qapp, mocker):
    filesystem = FakeFilesystem()
    filesystem.link_error = RuntimeError("link failed")
    warning = mocker.patch(
        "ui.remote_share_dialog.QMessageBox.warning"
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )

    assert dialog.copy_share_link() is False
    warning.assert_called_once()
    assert warning.call_args.args[2] == "link failed"


def test_dialog_copy_link_rejects_empty_or_unsupported_links(qapp, mocker):
    warning = mocker.patch(
        "ui.remote_share_dialog.QMessageBox.warning"
    )
    filesystem = FakeFilesystem()
    filesystem.link = ""
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    assert dialog.copy_share_link() is False
    assert warning.call_args.args[2] == (
        "The provider did not return a sharing link."
    )

    warning.reset_mock()
    unsupported = SimpleNamespace(list_permissions=lambda path: [])
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=unsupported
    )
    assert dialog.copy_share_link() is False
    assert warning.call_args.args[2] == (
        "This remote file system does not support sharing links."
    )


class SharedDriveFakeFilesystem:
    def __init__(self, permissions=None):
        self.permissions = list(permissions or [])
        self.list_drive_calls = []
        self.created = []
        self.updated = []
        self.deleted = []

    def list_shared_drive_permissions(self, drive_id):
        self.list_drive_calls.append(drive_id)
        return list(self.permissions)

    def create_shared_drive_permission(
        self, drive_id, permission_type, role, **kwargs
    ):
        self.created.append(
            (drive_id, permission_type, role, kwargs)
        )
        permission = RemotePermission(
            id="new-member",
            permission_type=permission_type,
            role=role,
            email_address=kwargs.get("email_address", ""),
        )
        self.permissions.append(permission)
        return permission

    def update_shared_drive_permission(
        self, drive_id, permission_id, role, **kwargs
    ):
        self.updated.append((drive_id, permission_id, role, kwargs))
        return RemotePermission(
            id=permission_id, permission_type="user", role=role
        )

    def delete_shared_drive_permission(self, drive_id, permission_id):
        self.deleted.append((drive_id, permission_id))


def test_permission_expiration_and_access_labels(qapp):
    expiring = RemotePermission(
        id="p1",
        permission_type="user",
        role="reader",
        expiration_time="2030-01-02T03:04:05Z",
    )
    inherited = RemotePermission(
        id="p2",
        permission_type="group",
        role="writer",
        inherited=True,
        inherited_from="drive-1",
    )
    inherited_without_source = RemotePermission(
        id="p3",
        permission_type="group",
        role="writer",
        inherited=True,
    )

    assert permission_expiration_label(expiring) == "2030-01-02T03:04:05Z"
    assert permission_expiration_label(inherited) == "Never"
    assert permission_access_label(expiring) == "Direct"
    assert permission_access_label(inherited) == "Inherited from drive-1"
    assert permission_access_label(inherited_without_source) == "Inherited"


def test_expiration_dialog_sets_and_clears_the_timestamp(qapp):
    dialog = RemoteExpirationDialog(
        expiration_time="2030-01-02T03:04:05Z"
    )
    assert dialog.expiration_checkbox.isChecked() is True
    assert dialog.get_expiration() == "2030-01-02T03:04:05Z"

    dialog.expiration_checkbox.setChecked(False)
    assert dialog.expiration_edit.isEnabled() is False
    assert dialog.get_expiration() == ""

    dialog.expiration_checkbox.setChecked(True)
    dialog.expiration_edit.setDateTime(
        QDateTime.fromString(
            "2031-05-06T07:08:09Z", Qt.DateFormat.ISODate
        )
    )
    assert dialog.get_expiration() == "2031-05-06T07:08:09Z"


def test_dialog_lists_expiration_and_inherited_access(qapp):
    filesystem = FakeFilesystem(
        [
            RemotePermission(
                id="p1",
                permission_type="user",
                role="writer",
                email_address="alice@example.com",
                expiration_time="2030-01-02T03:04:05Z",
            ),
            RemotePermission(
                id="p2",
                permission_type="group",
                role="reader",
                email_address="team@example.com",
                inherited=True,
                inherited_from="drive-1",
            ),
        ]
    )

    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )

    assert dialog.permissions_table.item(0, 3).text() == (
        "2030-01-02T03:04:05Z"
    )
    assert dialog.permissions_table.item(1, 3).text() == "Never"
    assert dialog.permissions_table.item(0, 4).text() == "Direct"
    assert dialog.permissions_table.item(1, 4).text() == (
        "Inherited from drive-1"
    )
    dialog.permissions_table.selectRow(1)
    assert dialog.change_role_button.isEnabled() is False
    assert dialog.expiration_button.isEnabled() is False
    assert dialog.remove_button.isEnabled() is False
    assert dialog.transfer_button.isEnabled() is False
    dialog.permissions_table.selectRow(0)
    assert dialog.change_role_button.isEnabled() is True
    assert dialog.expiration_button.isEnabled() is True
    assert dialog.remove_button.isEnabled() is True


def test_dialog_add_permission_includes_expiration_for_users(qapp):
    filesystem = FakeFilesystem()
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("user"))
    dialog.recipient_edit.setText("alice@example.com")
    dialog.expiration_checkbox.setChecked(True)
    dialog.expiration_edit.setDateTime(
        QDateTime.fromString(
            "2030-01-02T03:04:05Z", Qt.DateFormat.ISODate
        )
    )

    assert dialog.add_permission() is True

    assert filesystem.created[0][3]["expiration_time"] == (
        "2030-01-02T03:04:05Z"
    )
    assert dialog.expiration_checkbox.isChecked() is False


def test_dialog_expiration_toggle_follows_permission_type(qapp):
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=FakeFilesystem()
    )
    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("user"))
    assert dialog.expiration_checkbox.isEnabled() is True
    dialog.expiration_checkbox.setChecked(True)
    assert dialog.expiration_edit.isEnabled() is True

    dialog.type_combo.setCurrentIndex(
        dialog.type_combo.findData("anyone")
    )
    assert dialog.expiration_checkbox.isEnabled() is False
    assert dialog.expiration_checkbox.isChecked() is False
    assert dialog.expiration_edit.isEnabled() is False


def test_dialog_changes_and_clears_permission_expiration(qapp, mocker):
    permission = RemotePermission(
        id="p1",
        permission_type="user",
        role="reader",
        email_address="alice@example.com",
    )
    filesystem = FakeFilesystem([permission])
    expiration_dialog = mocker.patch(
        "ui.remote_share_dialog.RemoteExpirationDialog"
    )
    expiration_dialog.return_value.exec.return_value = (
        QDialog.DialogCode.Accepted
    )
    expiration_dialog.return_value.get_expiration.return_value = (
        "2030-01-02T03:04:05Z"
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.permissions_table.selectRow(0)

    assert dialog.change_selected_expiration() is True
    assert filesystem.updated == [
        (
            "gdrive://Work/file.txt",
            "p1",
            "reader",
            {
                "expiration_time": "2030-01-02T03:04:05Z",
                "remove_expiration": False,
            },
        )
    ]

    permission.expiration_time = "2030-01-02T03:04:05Z"
    filesystem.permissions = [permission]
    dialog.refresh()
    dialog.permissions_table.selectRow(0)
    expiration_dialog.return_value.get_expiration.return_value = ""
    assert dialog.change_selected_expiration() is True
    assert filesystem.updated[-1] == (
        "gdrive://Work/file.txt",
        "p1",
        "reader",
        {"expiration_time": None, "remove_expiration": True},
    )


def test_dialog_expiration_ignores_cancel_and_unchanged_value(qapp, mocker):
    permission = RemotePermission(
        id="p1",
        permission_type="user",
        role="reader",
        email_address="alice@example.com",
        expiration_time="2030-01-02T03:04:05Z",
    )
    filesystem = FakeFilesystem([permission])
    expiration_dialog = mocker.patch(
        "ui.remote_share_dialog.RemoteExpirationDialog"
    )
    expiration_dialog.return_value.exec.return_value = (
        QDialog.DialogCode.Rejected
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.permissions_table.selectRow(0)

    assert dialog.change_selected_expiration() is False
    expiration_dialog.return_value.exec.return_value = (
        QDialog.DialogCode.Accepted
    )
    expiration_dialog.return_value.get_expiration.return_value = (
        "2030-01-02T03:04:05Z"
    )
    assert dialog.change_selected_expiration() is False
    assert filesystem.updated == []


def test_dialog_transfers_ownership_after_confirmation(qapp, mocker):
    permission = RemotePermission(
        id="p1",
        permission_type="user",
        role="writer",
        email_address="bob@example.com",
    )
    filesystem = FakeFilesystem([permission])
    question = mocker.patch(
        "ui.remote_share_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.permissions_table.selectRow(0)

    assert dialog.transfer_button.isEnabled() is True
    assert dialog.transfer_selected_ownership() is False
    assert filesystem.transfers == []

    question.return_value = QMessageBox.StandardButton.Yes
    assert dialog.transfer_selected_ownership() is True
    assert filesystem.transfers == [
        (
            "gdrive://Work/file.txt",
            "bob@example.com",
            {"send_notification_email": True},
        )
    ]


def test_dialog_transfer_reports_unsupported_provider(qapp, mocker):
    permission = RemotePermission(
        id="p1",
        permission_type="user",
        role="writer",
        email_address="bob@example.com",
    )
    filesystem = SimpleNamespace(
        list_permissions=lambda path: [permission],
        get_share_link=lambda path: "https://example.com/link",
    )
    mocker.patch(
        "ui.remote_share_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    warning = mocker.patch(
        "ui.remote_share_dialog.QMessageBox.warning"
    )
    dialog = RemoteShareDialog(
        path="gdrive://Work/file.txt", filesystem=filesystem
    )
    dialog.permissions_table.selectRow(0)

    assert dialog.transfer_selected_ownership() is False
    warning.assert_called_once()
    assert "transferring ownership" in warning.call_args.args[2]


def test_shared_drive_member_dialog_uses_drive_endpoints(qapp, mocker):
    permission = RemotePermission(
        id="member-1",
        permission_type="user",
        role="reader",
        email_address="reader@example.com",
    )
    filesystem = SharedDriveFakeFilesystem([permission])
    dialog = RemoteShareDialog(
        filesystem=filesystem,
        drive_id="drive-1",
        drive_name="Team Drive",
    )

    assert filesystem.list_drive_calls == ["drive-1"]
    assert dialog.windowTitle() == "Shared Drive Members"
    assert dialog.transfer_button.isHidden() is True
    assert dialog.copy_link_button.isHidden() is True
    assert dialog.role_combo.findData("organizer") >= 0
    assert dialog.role_combo.findData("fileorganizer") >= 0

    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("user"))
    dialog.role_combo.setCurrentIndex(
        dialog.role_combo.findData("fileorganizer")
    )
    dialog.recipient_edit.setText("member@example.com")
    dialog.notify_checkbox.setChecked(False)
    assert dialog.add_permission() is True
    assert filesystem.created == [
        (
            "drive-1",
            "user",
            "fileorganizer",
            {
                "email_address": "member@example.com",
                "domain": "",
                "allow_file_discovery": False,
                "send_notification_email": False,
                "expiration_time": "",
            },
        )
    ]

    mocker.patch(
        "ui.remote_share_dialog.QInputDialog.getItem",
        return_value=("Writer", True),
    )
    dialog.permissions_table.selectRow(0)
    assert dialog.change_selected_role() is True
    assert filesystem.updated == [
        ("drive-1", "member-1", "writer", {})
    ]

    mocker.patch(
        "ui.remote_share_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    dialog.permissions_table.selectRow(0)
    assert dialog.remove_selected() is True
    assert filesystem.deleted == [("drive-1", "member-1")]


def test_shared_drive_member_expiration_uses_drive_endpoint(qapp, mocker):
    permission = RemotePermission(
        id="member-1",
        permission_type="user",
        role="organizer",
        email_address="lead@example.com",
    )
    filesystem = SharedDriveFakeFilesystem([permission])
    expiration_dialog = mocker.patch(
        "ui.remote_share_dialog.RemoteExpirationDialog"
    )
    expiration_dialog.return_value.exec.return_value = (
        QDialog.DialogCode.Accepted
    )
    expiration_dialog.return_value.get_expiration.return_value = (
        "2030-01-02T03:04:05Z"
    )
    dialog = RemoteShareDialog(
        filesystem=filesystem,
        drive_id="drive-1",
        drive_name="Team Drive",
    )
    dialog.permissions_table.selectRow(0)

    assert dialog.change_selected_expiration() is True
    assert filesystem.updated == [
        (
            "drive-1",
            "member-1",
            "organizer",
            {
                "expiration_time": "2030-01-02T03:04:05Z",
                "remove_expiration": False,
            },
        )
    ]
