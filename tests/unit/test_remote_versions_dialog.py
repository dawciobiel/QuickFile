# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote revision history dialog listing, download and restore."""

from PyQt6.QtWidgets import QMessageBox

from app.plugin_system.api import RemoteRevision
from ui.remote_versions_dialog import RemoteVersionsDialog


class FakeFilesystem:
    def __init__(self, revisions=None):
        self.revisions = list(revisions or [])
        self.list_calls = 0
        self.downloads = []
        self.restores = []
        self.list_error = None
        self.download_error = None
        self.restore_error = None
        self.content = b"old content"

    def list_revisions(self, path):
        self.list_calls += 1
        if self.list_error is not None:
            raise self.list_error
        return list(self.revisions)

    def download_revision(self, path, revision_id, writable, progress=None, checkpoint=None):
        self.downloads.append((path, revision_id))
        if self.download_error is not None:
            writable.write(b"partial")
            raise self.download_error
        writable.write(self.content)
        if progress is not None:
            progress(len(self.content))
        return len(self.content)

    def restore_revision(self, path, revision_id, progress=None, checkpoint=None):
        self.restores.append((path, revision_id))
        if self.restore_error is not None:
            raise self.restore_error


def _revisions():
    return [
        RemoteRevision(
            id="rev-new",
            modified="2026-01-03 04:05:06",
            modified_epoch=2.0,
            size=2048,
            author="bob@example.com",
            mime_type="text/plain",
            keep_forever=True,
        ),
        RemoteRevision(
            id="rev-old",
            modified="2026-01-02 03:04:05",
            modified_epoch=1.0,
            size=5,
            author="Alice",
            mime_type="text/plain",
        ),
    ]


def test_dialog_lists_revisions_and_disables_actions_without_selection(qapp):
    filesystem = FakeFilesystem(_revisions())
    dialog = RemoteVersionsDialog(
        filesystem=filesystem, remote_path="gdrive://Work/report.txt"
    )

    assert filesystem.list_calls == 1
    assert dialog.versions_table.rowCount() == 2
    assert dialog.versions_table.columnCount() == 4
    assert dialog.versions_table.item(0, 0).text() == "2026-01-03 04:05:06"
    assert "KB" in dialog.versions_table.item(0, 1).text()
    assert dialog.versions_table.item(0, 2).text() == "bob@example.com"
    assert dialog.versions_table.item(0, 3).text() == "Yes"
    assert dialog.versions_table.item(1, 0).text() == "2026-01-02 03:04:05"
    assert dialog.versions_table.item(1, 1).text() == "5.0 B"
    assert dialog.versions_table.item(1, 2).text() == "Alice"
    assert dialog.versions_table.item(1, 3).text() == "No"
    assert dialog.revisions_table is dialog.versions_table
    assert [item.id for item in dialog.revisions()] == ["rev-new", "rev-old"]
    assert dialog.download_button.isEnabled() is False
    assert dialog.restore_button.isEnabled() is False


def test_dialog_downloads_selected_revision_to_a_local_file(qapp, tmp_path):
    filesystem = FakeFilesystem(_revisions())
    dialog = RemoteVersionsDialog(
        filesystem=filesystem, remote_path="gdrive://Work/report.txt"
    )
    dialog.versions_table.selectRow(1)
    assert dialog.download_button.isEnabled() is True
    assert dialog.restore_button.isEnabled() is True
    destination = tmp_path / "old.txt"

    assert dialog.download_selected(destination=str(destination)) is True

    assert filesystem.downloads == [("gdrive://Work/report.txt", "rev-old")]
    assert destination.read_bytes() == filesystem.content
    assert not (tmp_path / "old.txt.qfpart").exists()
    assert dialog.last_downloaded_path == str(destination)
    assert dialog.last_error == ""


def test_dialog_download_uses_save_dialog_and_handles_cancellation(
    qapp, mocker, tmp_path
):
    filesystem = FakeFilesystem(_revisions())
    dialog = RemoteVersionsDialog(
        filesystem=filesystem, remote_path="gdrive://Work/report.txt"
    )
    dialog.versions_table.selectRow(0)
    destination = tmp_path / "chosen.txt"
    chooser = mocker.patch(
        "ui.remote_versions_dialog.QFileDialog.getSaveFileName",
        return_value=(str(destination), ""),
    )

    assert dialog.download_selected() is True
    chooser.assert_called_once()
    assert filesystem.downloads == [("gdrive://Work/report.txt", "rev-new")]

    chooser.return_value = ("", "")
    assert dialog.download_selected() is False
    assert len(filesystem.downloads) == 1


def test_dialog_reports_list_and_download_errors(qapp, mocker, tmp_path):
    filesystem = FakeFilesystem(_revisions())
    filesystem.list_error = RuntimeError("listing failed")
    warning = mocker.patch("ui.remote_versions_dialog.QMessageBox.warning")
    dialog = RemoteVersionsDialog(
        filesystem=filesystem, remote_path="gdrive://Work/report.txt"
    )

    assert dialog.versions_table.rowCount() == 0
    assert dialog.last_error == "listing failed"
    warning.assert_called_once()
    assert "listing failed" in warning.call_args.args[2]

    warning.reset_mock()
    filesystem.list_error = None
    assert dialog.refresh() is True
    dialog.versions_table.selectRow(0)
    filesystem.download_error = RuntimeError("download failed")
    destination = tmp_path / "failed.txt"

    assert dialog.download_selected(destination=str(destination)) is False
    assert dialog.last_error == "download failed"
    assert not destination.exists()
    assert not (tmp_path / "failed.txt.qfpart").exists()
    warning.assert_called_once()
    assert "download failed" in warning.call_args.args[2]


def test_dialog_restores_only_after_confirmation(qapp, mocker):
    filesystem = FakeFilesystem(_revisions())
    dialog = RemoteVersionsDialog(
        filesystem=filesystem, remote_path="gdrive://Work/report.txt"
    )
    dialog.versions_table.selectRow(1)
    question = mocker.patch(
        "ui.remote_versions_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    )

    assert dialog.restore_selected() is False
    assert filesystem.restores == []
    assert "report.txt" in question.call_args.args[2]

    question.return_value = QMessageBox.StandardButton.Yes
    filesystem.revisions = _revisions()[:1]
    assert dialog.restore_selected() is True
    assert filesystem.restores == [
        ("gdrive://Work/report.txt", "rev-old")
    ]
    assert filesystem.list_calls == 2
    assert dialog.versions_table.rowCount() == 1
    assert dialog.last_error == ""


def test_dialog_reports_restore_error_without_refreshing(qapp, mocker):
    filesystem = FakeFilesystem(_revisions())
    dialog = RemoteVersionsDialog(
        filesystem=filesystem, remote_path="gdrive://Work/report.txt"
    )
    dialog.versions_table.selectRow(1)
    mocker.patch(
        "ui.remote_versions_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    warning = mocker.patch("ui.remote_versions_dialog.QMessageBox.warning")
    filesystem.restore_error = RuntimeError("restore failed")

    assert dialog.restore_selected() is False
    assert dialog.last_error == "restore failed"
    assert filesystem.restores == [
        ("gdrive://Work/report.txt", "rev-old")
    ]
    assert filesystem.list_calls == 1
    warning.assert_called_once()
    assert "restore failed" in warning.call_args.args[2]


def test_dialog_without_filesystem_or_selection_is_inert(qapp):
    dialog = RemoteVersionsDialog()

    assert dialog.refresh() is False
    assert dialog.refresh(show_errors=False) is False
    assert dialog.download_selected(destination="/tmp/unused") is False
    assert dialog.restore_selected() is False
    assert dialog.download_button.isEnabled() is False
    assert dialog.restore_button.isEnabled() is False

    filesystem = FakeFilesystem(_revisions())
    dialog = RemoteVersionsDialog(
        filesystem=filesystem, remote_path="gdrive://Work/report.txt"
    )
    assert dialog.download_selected(destination="/tmp/unused") is False
    assert dialog.restore_selected() is False
