# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The remote transfer dialog is the copy dialog with a direction.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from unittest.mock import MagicMock

from app.enums import TaskType
from utils.remote_transfer_dialog import RemoteTransferDialog


def _dialog(qapp, direction="upload"):
    return RemoteTransferDialog(
        None,
        ["/tmp/report.txt"],
        "ftp://Work/",
        MagicMock(),
        MagicMock(),
        MagicMock(),
        direction,
    )


def test_upload_dialog_queues_a_remote_transfer(qapp):
    dialog = _dialog(qapp, "upload")

    options = dialog.get_options()

    assert dialog.task_type == TaskType.REMOTE_TRANSFER
    assert options["direction"] == "upload"
    assert options["preserve_timestamp"] is True
    assert dialog.preserve_timestamp_checkbox.isVisibleTo(dialog)
    assert "plugin_id" not in options


def test_download_dialog_keeps_the_chosen_speed_limit(qapp):
    dialog = _dialog(qapp, "download")
    dialog.speed_limit_spinbox.setValue(2)

    options = dialog.get_options()

    assert options["direction"] == "download"
    assert options["speed_limit_bytes_per_second"] == 2 * 1024 * 1024


def test_move_dialog_queues_a_remote_move(qapp):
    dialog = RemoteTransferDialog(
        None,
        ["ftp://Work/report.txt"],
        "/tmp",
        MagicMock(),
        MagicMock(),
        MagicMock(),
        "download",
        move=True,
    )

    options = dialog.get_options()

    assert dialog.task_type == TaskType.REMOTE_TRANSFER
    assert dialog.action_name == "remote_move"
    assert dialog.windowTitle() == "Move"
    assert options["direction"] == "download"
    assert options["move"] is True


def test_remote_copy_dialog_has_the_remote_direction_title_and_action(qapp):
    dialog = _dialog(qapp, "remote")

    options = dialog.get_options()

    assert dialog.task_type == TaskType.REMOTE_TRANSFER
    assert dialog.action_name == "remote_copy"
    assert dialog.windowTitle() == "Remote Copy"
    assert options["direction"] == "remote"
    assert "plugin_id" not in options


def test_remote_move_dialog_queues_a_remote_to_remote_move(qapp):
    dialog = RemoteTransferDialog(
        None,
        ["ftp://Work/report.txt"],
        "ftp://Other/",
        MagicMock(),
        MagicMock(),
        MagicMock(),
        "remote",
        move=True,
    )

    options = dialog.get_options()

    assert dialog.task_type == TaskType.REMOTE_TRANSFER
    assert dialog.action_name == "remote_move"
    assert dialog.windowTitle() == "Move"
    assert options["direction"] == "remote"
    assert options["move"] is True
