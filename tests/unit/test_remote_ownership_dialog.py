# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Owner/group input for remote entries is validated before queueing."""

import pytest
from PyQt6.QtWidgets import QDialog

from utils.remote_ownership_dialog import (
    RemoteOwnershipDialog,
    normalize_ownership,
    ownership_error,
)


@pytest.mark.parametrize(
    "owner, group, numeric_ids, expected",
    [
        ("alice", "staff", False, ("alice", "staff")),
        (" 1000 ", " 1001 ", True, ("1000", "1001")),
        ("alice", "", False, ("alice", "")),
        ("", "1001", True, ("", "1001")),
    ],
)
def test_normalize_ownership_accepts_valid_values(
    owner, group, numeric_ids, expected
):
    assert normalize_ownership(owner, group, numeric_ids) == expected


@pytest.mark.parametrize(
    "owner, group, numeric_ids, error",
    [
        ("", "", False, "empty"),
        (" ", " ", True, "empty"),
        (None, None, False, "empty"),
        ("alice", "staff", True, "numeric"),
        ("1000x", "", True, "numeric"),
        ("4294967296", "", True, "numeric"),
        ("alice smith", "", False, "invalid"),
        ("alice\nDELE /x", "", False, "invalid"),
        ("", "sta\tff", False, "invalid"),
        ("x" * 256, "", False, "invalid"),
    ],
)
def test_ownership_error_reports_invalid_values(
    owner, group, numeric_ids, error
):
    assert ownership_error(owner, group, numeric_ids) == error
    assert normalize_ownership(owner, group, numeric_ids) is None


def test_dialog_prefills_the_current_owner_and_group(qapp):
    dialog = RemoteOwnershipDialog(
        path="sftp://Work/pub/script.sh",
        owner="1000",
        group="1001",
        numeric_ids=True,
    )

    assert dialog.owner_edit.text() == "1000"
    assert dialog.group_edit.text() == "1001"
    assert dialog.get_ownership() is None


def test_accept_returns_the_normalized_ownership(qapp):
    dialog = RemoteOwnershipDialog(
        path="ftp://Work/pub/script.sh",
        owner="alice",
        group="staff",
    )
    dialog.owner_edit.setText("  alice ")
    dialog.group_edit.setText("staff")

    dialog.accept()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.get_ownership() == ("alice", "staff")
    assert dialog.ownership() == ("alice", "staff")


def test_accept_accepts_numeric_ids_for_sftp(qapp):
    dialog = RemoteOwnershipDialog(
        path="sftp://Work/pub/script.sh",
        owner="1000",
        group="",
        numeric_ids=True,
    )
    dialog.owner_edit.setText("2000")
    dialog.group_edit.setText("2001")

    dialog.accept()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.get_ownership() == ("2000", "2001")


def test_accept_requires_sftp_numeric_ids(qapp, mocker):
    warning = mocker.patch(
        "utils.remote_ownership_dialog.QMessageBox.warning"
    )
    dialog = RemoteOwnershipDialog(
        path="sftp://Work/pub/script.sh",
        owner="1000",
        group="1001",
        numeric_ids=True,
    )
    dialog.owner_edit.setText("alice")

    dialog.accept()

    warning.assert_called_once()
    assert "numeric IDs" in warning.call_args.args[2]
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.get_ownership() is None


def test_accept_requires_an_owner_or_group(qapp, mocker):
    warning = mocker.patch(
        "utils.remote_ownership_dialog.QMessageBox.warning"
    )
    dialog = RemoteOwnershipDialog(
        path="ftp://Work/pub/script.sh",
    )

    dialog.accept()

    warning.assert_called_once()
    assert "owner or group" in warning.call_args.args[2]
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.get_ownership() is None


def test_accept_rejects_invalid_ftp_ownership(qapp, mocker):
    warning = mocker.patch(
        "utils.remote_ownership_dialog.QMessageBox.warning"
    )
    dialog = RemoteOwnershipDialog(
        path="ftp://Work/pub/script.sh",
        owner="alice smith",
    )

    dialog.accept()

    warning.assert_called_once()
    assert "Invalid owner or group" in warning.call_args.args[2]
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.get_ownership() is None
