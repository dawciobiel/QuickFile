# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Shared Drive management dialog validation and provider actions."""

from PyQt6.QtWidgets import QDialog, QMessageBox

from ui.shared_drives_dialog import SharedDrivesDialog


class FakeSharedDrivesFilesystem:
    def __init__(self, drives=None):
        self.drives = list(
            drives
            if drives is not None
            else [
                {"id": "drive-a", "name": "Alpha"},
                {"id": "drive-b", "name": "Bravo"},
            ]
        )
        self.list_calls = 0
        self.created = []
        self.renamed = []
        self.deleted = []
        self.list_error = None
        self.write_error = None

    def list_shared_drives(self):
        self.list_calls += 1
        if self.list_error is not None:
            raise self.list_error
        return list(self.drives)

    def create_shared_drive(self, name):
        if self.write_error is not None:
            raise self.write_error
        self.created.append(name)
        drive = {"id": f"drive-{len(self.drives) + 1}", "name": name}
        self.drives.append(drive)
        return drive

    def rename_shared_drive(self, drive_id, name):
        if self.write_error is not None:
            raise self.write_error
        self.renamed.append((drive_id, name))
        for drive in self.drives:
            if drive["id"] == drive_id:
                drive["name"] = name
                return drive
        return {"id": drive_id, "name": name}

    def delete_shared_drive(self, drive_id):
        if self.write_error is not None:
            raise self.write_error
        self.deleted.append(drive_id)
        self.drives = [
            drive for drive in self.drives if drive["id"] != drive_id
        ]


def test_dialog_lists_drives_and_enables_actions_on_selection(qapp):
    filesystem = FakeSharedDrivesFilesystem()

    dialog = SharedDrivesDialog(filesystem=filesystem)

    assert filesystem.list_calls == 1
    assert dialog.drives() == [
        {"id": "drive-a", "name": "Alpha"},
        {"id": "drive-b", "name": "Bravo"},
    ]
    assert dialog.drives_table.rowCount() == 2
    assert dialog.drives_table.item(0, 0).text() == "Alpha"
    assert dialog.drives_table.item(0, 1).text() == "drive-a"
    assert dialog.rename_button.isEnabled() is False
    assert dialog.delete_button.isEnabled() is False
    assert dialog.members_button.isEnabled() is False

    dialog.drives_table.selectRow(1)
    assert dialog.selected_drive() == {
        "id": "drive-b",
        "name": "Bravo",
    }
    assert dialog.rename_button.isEnabled() is True
    assert dialog.delete_button.isEnabled() is True
    assert dialog.members_button.isEnabled() is True


def test_dialog_create_prompts_validates_and_refreshes(qapp, mocker):
    filesystem = FakeSharedDrivesFilesystem()
    get_text = mocker.patch(
        "ui.shared_drives_dialog.QInputDialog.getText",
        return_value=("   ", True),
    )
    warning = mocker.patch(
        "ui.shared_drives_dialog.QMessageBox.warning"
    )
    dialog = SharedDrivesDialog(filesystem=filesystem)

    assert dialog.create_shared_drive() is False
    assert filesystem.created == []
    warning.assert_called_once()
    assert warning.call_args.args[2] == "Enter a Shared Drive name."

    get_text.return_value = ("Team", False)
    assert dialog.create_shared_drive() is False
    assert filesystem.created == []

    get_text.return_value = ("  Team  ", True)
    assert dialog.create_shared_drive() is True
    assert filesystem.created == ["Team"]
    assert filesystem.list_calls == 2
    assert dialog.drives_table.rowCount() == 3


def test_dialog_rename_ignores_cancel_and_unchanged_name(qapp, mocker):
    filesystem = FakeSharedDrivesFilesystem()
    get_text = mocker.patch(
        "ui.shared_drives_dialog.QInputDialog.getText",
        return_value=("Renamed", False),
    )
    dialog = SharedDrivesDialog(filesystem=filesystem)
    dialog.drives_table.selectRow(0)

    assert dialog.rename_shared_drive() is False
    assert filesystem.renamed == []

    get_text.return_value = ("Alpha", True)
    assert dialog.rename_shared_drive() is False
    assert filesystem.renamed == []

    get_text.return_value = ("Renamed", True)
    assert dialog.rename_shared_drive() is True
    assert filesystem.renamed == [("drive-a", "Renamed")]
    assert filesystem.list_calls == 2
    assert dialog.drives()[0]["name"] == "Renamed"


def test_dialog_delete_requires_confirmation(qapp, mocker):
    filesystem = FakeSharedDrivesFilesystem()
    question = mocker.patch(
        "ui.shared_drives_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    )
    dialog = SharedDrivesDialog(filesystem=filesystem)
    dialog.drives_table.selectRow(0)

    assert dialog.delete_shared_drive() is False
    assert filesystem.deleted == []

    question.return_value = QMessageBox.StandardButton.Yes
    assert dialog.delete_shared_drive() is True
    assert filesystem.deleted == ["drive-a"]
    assert filesystem.list_calls == 2
    assert [drive["id"] for drive in dialog.drives()] == ["drive-b"]


def test_dialog_manage_members_opens_member_dialog(qapp, mocker):
    filesystem = FakeSharedDrivesFilesystem()
    dialog_class = mocker.patch(
        "ui.shared_drives_dialog.RemoteShareDialog"
    )
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Rejected
    dialog = SharedDrivesDialog(filesystem=filesystem)
    dialog.drives_table.selectRow(1)

    assert dialog.manage_members() is True
    dialog_class.assert_called_once_with(
        dialog,
        filesystem=filesystem,
        drive_id="drive-b",
        drive_name="Bravo",
    )
    dialog_class.return_value.exec.assert_called_once()


def test_dialog_reports_refresh_errors(qapp, mocker):
    filesystem = FakeSharedDrivesFilesystem()
    filesystem.list_error = RuntimeError("drives unavailable")
    warning = mocker.patch(
        "ui.shared_drives_dialog.QMessageBox.warning"
    )

    dialog = SharedDrivesDialog(filesystem=filesystem)

    assert dialog.drives() == []
    assert dialog.last_error == "drives unavailable"
    warning.assert_called_once()
    assert warning.call_args.args[2] == "drives unavailable"


def test_dialog_reports_write_errors_without_refreshing(qapp, mocker):
    filesystem = FakeSharedDrivesFilesystem()
    filesystem.write_error = RuntimeError("permission denied")
    mocker.patch(
        "ui.shared_drives_dialog.QInputDialog.getText",
        return_value=("Team", True),
    )
    question = mocker.patch(
        "ui.shared_drives_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    warning = mocker.patch(
        "ui.shared_drives_dialog.QMessageBox.warning"
    )
    dialog = SharedDrivesDialog(filesystem=filesystem)
    dialog.drives_table.selectRow(0)

    assert dialog.create_shared_drive() is False
    assert warning.call_args.args[2] == "permission denied"
    assert filesystem.list_calls == 1

    dialog.drives_table.selectRow(0)
    assert dialog.rename_shared_drive() is False
    assert dialog.delete_shared_drive() is False
    assert question.called is True
    assert filesystem.list_calls == 1
