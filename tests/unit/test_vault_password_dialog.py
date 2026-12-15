# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The master password dialog validates new passwords before accepting.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from PyQt6.QtWidgets import QMessageBox

from ui.vault_password_dialog import VaultPasswordDialog


def test_creating_requires_two_matching_non_empty_passwords(qtbot, monkeypatch):
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args)),
    )
    dialog = VaultPasswordDialog(None, creating=True)
    qtbot.addWidget(dialog)

    dialog.password_edit.setText("secret")
    dialog.confirm_edit.setText("other")
    dialog._validate_and_accept()
    assert warnings

    dialog.password_edit.setText("")
    dialog.confirm_edit.setText("")
    dialog._validate_and_accept()
    assert len(warnings) == 2

    dialog.password_edit.setText("master-secret")
    dialog.confirm_edit.setText("master-secret")
    dialog._validate_and_accept()
    assert dialog.get_password() == "master-secret"


def test_unlocking_asks_only_for_the_master_password(qtbot):
    dialog = VaultPasswordDialog(None, creating=False)
    qtbot.addWidget(dialog)
    dialog.password_edit.setText("master-secret")

    dialog._validate_and_accept()

    assert dialog.confirm_edit is None
    assert dialog.get_password() == "master-secret"


def test_changing_the_master_password_asks_for_confirmation(qtbot):
    dialog = VaultPasswordDialog(None, changing=True)
    qtbot.addWidget(dialog)

    assert dialog.confirm_edit is not None
    dialog.password_edit.setText("new-master")
    dialog.confirm_edit.setText("new-master")
    dialog._validate_and_accept()

    assert dialog.get_password() == "new-master"
