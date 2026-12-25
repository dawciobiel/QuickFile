# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Octal permission input for remote entries is validated before queueing."""

import pytest
from PyQt6.QtWidgets import QDialog

from utils.remote_permissions_dialog import (
    RemotePermissionsDialog,
    parse_permission_mode,
)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("0644", 0o644),
        ("644", 0o644),
        ("0o755", 0o755),
        (" 0755 ", 0o755),
        ("4755", 0o4755),
        ("7777", 0o7777),
        ("0", 0),
    ],
)
def test_parse_permission_mode_accepts_octal_values(text, expected):
    assert parse_permission_mode(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "888",
        "abcd",
        "07777",
        "0o",
        "0x755",
        None,
        644,
    ],
)
def test_parse_permission_mode_rejects_invalid_values(text):
    assert parse_permission_mode(text) is None


def test_dialog_prefills_the_current_mode(qapp):
    dialog = RemotePermissionsDialog(
        path="ftp://Work/pub/script.sh",
        mode=0o640,
        permissions="rw-r-----",
    )

    assert dialog.mode_edit.text() == "0640"
    assert dialog.get_mode() is None


def test_accept_returns_the_parsed_mode(qapp):
    dialog = RemotePermissionsDialog(
        path="ftp://Work/pub/script.sh",
        mode=0o644,
        permissions="rw-r--r--",
    )
    dialog.mode_edit.setText("0755")

    dialog.accept()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.get_mode() == 0o755
    assert dialog.mode() == 0o755


def test_accept_rejects_an_invalid_mode(qapp, mocker):
    warning = mocker.patch(
        "utils.remote_permissions_dialog.QMessageBox.warning"
    )
    dialog = RemotePermissionsDialog(
        path="ftp://Work/pub/script.sh",
        mode=0o644,
        permissions="rw-r--r--",
    )
    dialog.mode_edit.setText("999")

    dialog.accept()

    warning.assert_called_once()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.get_mode() is None


def test_zero_or_missing_mode_starts_empty(qapp):
    dialog = RemotePermissionsDialog(path="ftp://Work/pub/script.sh")

    assert dialog.mode_edit.text() == ""
