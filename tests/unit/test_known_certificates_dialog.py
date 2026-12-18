# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog that lists and removes QuickFile-trusted FTPS certificates.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from PyQt6.QtWidgets import QMessageBox

import ui.known_certificates_dialog as dialog_module
from app.remote.known_certificates import (
    KnownCertificatesError,
    save_trusted_certificate,
)
from app.translation_manager import translation_manager
from ui.known_certificates_dialog import KnownCertificatesDialog


def _certificates_file(tmp_path):
    path = tmp_path / "known_certificates"
    save_trusted_certificate(
        "first.example:2121", "SHA256:first", str(path)
    )
    save_trusted_certificate(
        "second.example", "SHA256:second", str(path)
    )
    return path


def _dialog(qtbot, path):
    dialog = KnownCertificatesDialog(None, str(path))
    qtbot.addWidget(dialog)
    return dialog


def test_dialog_lists_trusted_certificates_with_fingerprints(qtbot, tmp_path):
    path = _certificates_file(tmp_path)

    dialog = _dialog(qtbot, path)

    tree = dialog.entries_tree
    assert tree.topLevelItemCount() == 2
    assert tree.topLevelItem(0).text(0) == "first.example:2121"
    assert tree.topLevelItem(0).text(1) == "SHA256:first"
    assert tree.topLevelItem(1).text(0) == "second.example"
    assert tree.topLevelItem(1).text(1) == "SHA256:second"
    assert dialog.remove_button.isEnabled() is False
    assert dialog.status_label.text() == translation_manager.translate(
        "KnownCertificatesDialog",
        "{count} trusted FTPS certificate(s) are stored by QuickFile.",
    ).format(count=2)


def test_removing_the_selected_certificate_updates_the_file_and_list(
    qtbot, tmp_path, monkeypatch
):
    path = _certificates_file(tmp_path)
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
    assert "first.example:2121" not in content
    assert "second.example" in content
    assert dialog.entries_tree.topLevelItemCount() == 1
    assert dialog.remove_button.isEnabled() is False


def test_declining_confirmation_keeps_the_certificate(
    qtbot, tmp_path, monkeypatch
):
    path = _certificates_file(tmp_path)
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


def test_dialog_reports_unreadable_certificates_without_crashing(
    qtbot, tmp_path, monkeypatch
):
    warnings = []
    monkeypatch.setattr(
        dialog_module,
        "list_trusted_certificates",
        lambda path: (_ for _ in ()).throw(
            KnownCertificatesError("cannot read")
        ),
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args)),
    )

    dialog = _dialog(qtbot, tmp_path / "known_certificates")

    assert warnings
    assert dialog.entries_tree.topLevelItemCount() == 0
    assert dialog.status_label.text() == translation_manager.translate(
        "KnownCertificatesDialog",
        "No trusted FTPS certificates are stored by QuickFile.",
    )


def test_dialog_reports_removal_errors(qtbot, tmp_path, monkeypatch):
    path = _certificates_file(tmp_path)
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
        "remove_trusted_certificate",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            KnownCertificatesError("denied")
        ),
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args)),
    )

    dialog.remove_button.click()

    assert warnings
    assert dialog.entries_tree.topLevelItemCount() == 2
