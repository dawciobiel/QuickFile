# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Progress dialog for downloading a remote file before opening it.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from PyQt6.QtWidgets import QDialog

from app.translation_manager import translation_manager
from ui.remote_download_dialog import RemoteDownloadDialog


def test_dialog_shows_translated_title_message_and_cancel_button(qtbot):
    dialog = RemoteDownloadDialog(None, "readme.txt")
    qtbot.addWidget(dialog)

    assert dialog.windowTitle() == translation_manager.translate(
        "RemoteDownloadDialog", "Opening Remote File"
    )
    assert dialog.message_label.text() == translation_manager.translate(
        "RemoteDownloadDialog", "Downloading '{name}'..."
    ).format(name="readme.txt")
    assert dialog.cancel_button.text() == translation_manager.translate(
        "Buttons", "Cancel"
    )
    assert dialog.progress_bar.maximum() == 0


def test_dialog_updates_determinate_and_indeterminate_progress(qtbot):
    dialog = RemoteDownloadDialog(None, "readme.txt")
    qtbot.addWidget(dialog)

    dialog.set_progress(50, 200)
    assert dialog.progress_bar.minimum() == 0
    assert dialog.progress_bar.maximum() == 100
    assert dialog.progress_bar.value() == 25

    dialog.set_progress(400, 200)
    assert dialog.progress_bar.value() == 100

    dialog.set_progress(10, 0)
    assert dialog.progress_bar.minimum() == 0
    assert dialog.progress_bar.maximum() == 0


def test_cancel_button_requests_cancel_once_and_disables_itself(qtbot):
    dialog = RemoteDownloadDialog(None, "readme.txt")
    qtbot.addWidget(dialog)
    requests = []
    dialog.cancel_requested.connect(lambda: requests.append(True))
    dialog.show()

    dialog.cancel_button.click()

    assert requests == [True]
    assert dialog.cancel_button.isEnabled() is False
    assert dialog.message_label.text() == translation_manager.translate(
        "RemoteDownloadDialog", "Cancelling..."
    )

    dialog.reject()
    assert requests == [True]


def test_closing_an_active_dialog_requests_cancel_without_hiding_it(qtbot):
    dialog = RemoteDownloadDialog(None, "readme.txt")
    qtbot.addWidget(dialog)
    requests = []
    dialog.cancel_requested.connect(lambda: requests.append(True))
    dialog.show()

    dialog.close()

    assert requests == [True]
    assert dialog.isVisible() is True

    dialog.finish(False)
    assert dialog.isVisible() is False


def test_finish_accepts_or_rejects_the_dialog(qtbot):
    accepted = RemoteDownloadDialog(None, "readme.txt")
    qtbot.addWidget(accepted)
    accepted.show()
    accepted.finish(True)
    assert accepted.result() == QDialog.DialogCode.Accepted
    assert accepted.isVisible() is False

    rejected = RemoteDownloadDialog(None, "readme.txt")
    qtbot.addWidget(rejected)
    rejected.show()
    requests = []
    rejected.cancel_requested.connect(lambda: requests.append(True))
    rejected.finish(False)
    assert rejected.result() == QDialog.DialogCode.Rejected
    assert rejected.isVisible() is False
    assert requests == []
