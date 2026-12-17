# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog that lists and removes Trusted SSH host keys.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import base64

from PyQt6.QtWidgets import QMessageBox

import ui.known_hosts_dialog as dialog_module
from app.remote.known_hosts import KnownHostsError
from app.translation_manager import translation_manager
from ui.known_hosts_dialog import KnownHostsDialog


def _blob(text):
    return base64.b64encode(text).decode("ascii")


def _known_hosts_file(tmp_path):
    path = tmp_path / "known_hosts"
    path.write_text(
        "# comment\n"
        f"[first.example]:22 ssh-ed25519 {_blob(b'first')} first\n"
        f"[second.example]:2222 ssh-rsa {_blob(b'second')}\n",
        encoding="utf-8",
    )
    return path


def _dialog(qtbot, path):
    dialog = KnownHostsDialog(None, str(path))
    qtbot.addWidget(dialog)
    return dialog


def test_dialog_lists_trusted_hosts_with_fingerprints(qtbot, tmp_path):
    path = _known_hosts_file(tmp_path)

    dialog = _dialog(qtbot, path)

    tree = dialog.entries_tree
    assert tree.topLevelItemCount() == 2
    assert tree.topLevelItem(0).text(0) == "[first.example]:22"
    assert tree.topLevelItem(0).text(1) == "ssh-ed25519"
    assert tree.topLevelItem(0).text(2).startswith("SHA256:")
    assert tree.topLevelItem(0).text(3) == "first"
    assert tree.topLevelItem(1).text(0) == "[second.example]:2222"
    assert dialog.remove_button.isEnabled() is False


def test_removing_the_selected_host_key_updates_the_file_and_list(
    qtbot, tmp_path, monkeypatch
):
    path = _known_hosts_file(tmp_path)
    dialog = _dialog(qtbot, path)
    dialog.entries_tree.setCurrentItem(dialog.entries_tree.topLevelItem(0))

    assert dialog.remove_button.isEnabled() is True
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes),
    )
    dialog.remove_button.click()

    content = path.read_text(encoding="utf-8")
    assert "[first.example]:22" not in content
    assert "[second.example]:2222" in content
    assert dialog.entries_tree.topLevelItemCount() == 1
    assert dialog.remove_button.isEnabled() is False


def test_declining_confirmation_keeps_the_host_key(qtbot, tmp_path, monkeypatch):
    path = _known_hosts_file(tmp_path)
    original = path.read_text(encoding="utf-8")
    dialog = _dialog(qtbot, path)
    dialog.entries_tree.setCurrentItem(dialog.entries_tree.topLevelItem(0))
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.No),
    )
    dialog.remove_button.click()

    assert path.read_text(encoding="utf-8") == original
    assert dialog.entries_tree.topLevelItemCount() == 2


def test_dialog_reports_unreadable_known_hosts_without_crashing(
    qtbot, tmp_path, monkeypatch
):
    warnings = []
    monkeypatch.setattr(
        dialog_module,
        "list_known_host_entries",
        lambda path: (_ for _ in ()).throw(KnownHostsError("cannot read")),
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args)),
    )

    dialog = _dialog(qtbot, tmp_path / "known_hosts")

    assert warnings
    assert dialog.entries_tree.topLevelItemCount() == 0
    assert dialog.status_label.text() == translation_manager.translate(
        "KnownHostsDialog",
        "No trusted host keys are stored by QuickFile.",
    )


def test_dialog_reports_removal_errors(qtbot, tmp_path, monkeypatch):
    path = _known_hosts_file(tmp_path)
    dialog = _dialog(qtbot, path)
    dialog.entries_tree.setCurrentItem(dialog.entries_tree.topLevelItem(0))
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes),
    )
    monkeypatch.setattr(
        dialog_module,
        "remove_known_host_entry",
        lambda *args, **kwargs: (_ for _ in ()).throw(KnownHostsError("denied")),
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args)),
    )

    dialog.remove_button.click()

    assert warnings
    assert dialog.entries_tree.topLevelItemCount() == 2
