# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote trash dialog listing, restore and permanent deletion."""

from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QMessageBox

from app.plugin_system.api import (
    RemoteFileSystem,
    RemoteFileSystemError,
    RemoteTrashEntry,
)
from ui.remote_trash_dialog import RemoteTrashDialog


class FakeFilesystem:
    def __init__(self, entries=None):
        self.entries = list(entries or [])
        self.list_calls = 0
        self.restored = []
        self.deleted = []
        self.emptied = 0
        self.list_error = None
        self.write_error = None

    def list_trash(self):
        self.list_calls += 1
        if self.list_error is not None:
            raise self.list_error
        return list(self.entries)

    def restore_from_trash(self, entry_id):
        if self.write_error is not None:
            raise self.write_error
        self.restored.append(entry_id)
        self.entries = [
            entry for entry in self.entries if entry.id != entry_id
        ]

    def delete_from_trash(self, entry_id):
        if self.write_error is not None:
            raise self.write_error
        self.deleted.append(entry_id)
        self.entries = [
            entry for entry in self.entries if entry.id != entry_id
        ]

    def empty_trash(self):
        if self.write_error is not None:
            raise self.write_error
        self.emptied += 1
        self.entries = []


def _entries():
    return [
        RemoteTrashEntry(
            id="folder-1",
            name="Docs",
            is_dir=True,
            size=0,
            modified="2026-01-02 03:04:05",
            modified_epoch=1.0,
        ),
        RemoteTrashEntry(
            id="file-1",
            name="alpha.txt",
            is_dir=False,
            size=2048,
            modified="2026-01-03 04:05:06",
            modified_epoch=2.0,
        ),
    ]


def test_dialog_lists_trash_entries_and_disables_actions(qapp):
    filesystem = FakeFilesystem(_entries())
    dialog = RemoteTrashDialog(filesystem=filesystem)

    assert filesystem.list_calls == 1
    assert dialog.trash_table.rowCount() == 2
    assert dialog.trash_table.columnCount() == 4
    assert dialog.trash_table.item(0, 0).text() == "Docs"
    assert dialog.trash_table.item(0, 1).text() == "Folder"
    assert dialog.trash_table.item(0, 2).text() == ""
    assert dialog.trash_table.item(0, 3).text() == "2026-01-02 03:04:05"
    assert dialog.trash_table.item(1, 0).text() == "alpha.txt"
    assert dialog.trash_table.item(1, 1).text() == "File"
    assert dialog.trash_table.item(1, 2).text() != ""
    assert dialog.trash_table.item(1, 3).text() == "2026-01-03 04:05:06"
    assert len(dialog.entries()) == 2
    assert len(dialog.trash_entries()) == 2
    assert dialog.restore_button.isEnabled() is False
    assert dialog.delete_button.isEnabled() is False
    assert dialog.empty_trash_button.isEnabled() is True
    assert dialog.entries_table is dialog.trash_table


def test_dialog_selects_entry_and_restores_it(qapp):
    filesystem = FakeFilesystem(_entries())
    dialog = RemoteTrashDialog(filesystem=filesystem)
    dialog.trash_table.selectRow(0)

    assert dialog.restore_button.isEnabled() is True
    assert dialog.delete_button.isEnabled() is True

    assert dialog.restore_selected() is True

    assert filesystem.restored == ["folder-1"]
    assert filesystem.list_calls == 2
    assert dialog.trash_table.rowCount() == 1
    assert dialog.trash_table.item(0, 0).text() == "alpha.txt"
    assert dialog.restore_button.isEnabled() is False


def test_dialog_permanently_deletes_only_after_confirmation(qapp, mocker):
    filesystem = FakeFilesystem(_entries())
    dialog = RemoteTrashDialog(filesystem=filesystem)
    dialog.trash_table.selectRow(1)
    question = mocker.patch(
        "ui.remote_trash_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    )

    assert dialog.delete_selected() is False
    assert filesystem.deleted == []
    assert "alpha.txt" in question.call_args.args[2]

    question.return_value = QMessageBox.StandardButton.Yes
    assert dialog.delete_permanently_selected() is True
    assert filesystem.deleted == ["file-1"]
    assert dialog.trash_table.rowCount() == 1
    assert dialog.trash_table.item(0, 0).text() == "Docs"


def test_dialog_reports_list_and_action_errors(qapp, mocker):
    filesystem = FakeFilesystem(_entries())
    filesystem.list_error = RuntimeError("listing failed")
    warning = mocker.patch("ui.remote_trash_dialog.QMessageBox.warning")
    dialog = RemoteTrashDialog(filesystem=filesystem)

    assert dialog.trash_table.rowCount() == 0
    assert dialog.last_error == "listing failed"
    warning.assert_called_once()
    assert "listing failed" in warning.call_args.args[2]

    warning.reset_mock()
    filesystem.list_error = None
    filesystem.write_error = RuntimeError("restore failed")
    assert dialog.refresh() is True
    dialog.trash_table.selectRow(0)

    assert dialog.restore_selected() is False
    assert dialog.last_error == "restore failed"
    warning.assert_called_once()
    assert "restore failed" in warning.call_args.args[2]

    warning.reset_mock()
    mocker.patch(
        "ui.remote_trash_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    filesystem.write_error = RuntimeError("delete failed")
    assert dialog.delete_selected() is False
    assert dialog.last_error == "delete failed"
    warning.assert_called_once()
    assert "delete failed" in warning.call_args.args[2]


def test_dialog_empties_trash_only_after_confirmation(qapp, mocker):
    filesystem = FakeFilesystem(_entries())
    dialog = RemoteTrashDialog(filesystem=filesystem)
    question = mocker.patch(
        "ui.remote_trash_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    )

    assert dialog.empty_trash() is False
    assert filesystem.emptied == 0
    assert filesystem.list_calls == 1

    question.return_value = QMessageBox.StandardButton.Yes
    assert dialog.empty_trash() is True
    assert filesystem.emptied == 1
    assert filesystem.list_calls == 2
    assert dialog.trash_table.rowCount() == 0
    assert dialog.empty_trash_button.isEnabled() is False


def test_dialog_reports_empty_trash_error_and_keeps_entries(qapp, mocker):
    filesystem = FakeFilesystem(_entries())
    dialog = RemoteTrashDialog(filesystem=filesystem)
    mocker.patch(
        "ui.remote_trash_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    warning = mocker.patch("ui.remote_trash_dialog.QMessageBox.warning")
    filesystem.write_error = RuntimeError("empty failed")

    assert dialog.empty_trash() is False
    assert dialog.last_error == "empty failed"
    assert filesystem.emptied == 0
    assert dialog.trash_table.rowCount() == 2
    warning.assert_called_once()
    assert "empty failed" in warning.call_args.args[2]


def test_dialog_without_filesystem_or_selection_is_inert(qapp):
    dialog = RemoteTrashDialog()
    assert dialog.refresh() is False
    assert dialog.restore_selected() is False
    assert dialog.delete_selected() is False
    assert dialog.empty_trash() is False
    assert dialog.empty_trash_button.isEnabled() is False

    filesystem = FakeFilesystem(
        [SimpleNamespace(id="x", name="x", is_dir=False, size=0, modified="")]
    )
    dialog = RemoteTrashDialog(filesystem=filesystem)
    assert dialog.restore_selected() is False
    assert dialog.delete_selected() is False


def test_default_filesystem_rejects_empty_trash():
    class MinimalFilesystem(RemoteFileSystem):
        def _listdir(self, path):
            return []

    with pytest.raises(
        RemoteFileSystemError, match="does not support a trash"
    ):
        MinimalFilesystem({}).empty_trash()
