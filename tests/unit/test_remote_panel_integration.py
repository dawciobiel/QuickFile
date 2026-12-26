# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""A remote location replaces the local view in the existing panel.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from unittest.mock import MagicMock

from PyQt6.QtWidgets import QDialog

from app.plugin_system.api import RemoteEntry, RemoteFileSystem
from app.remote.profiles import RemoteProfile
from browser.remote_view import RemoteFileView


class FakeFileSystem(RemoteFileSystem):
    def _listdir(self, path):
        base = path.rstrip("/") or "/"
        return [
            RemoteEntry(
                "remote.txt",
                f"{base}/remote.txt".replace("//", "/"),
                False,
                4,
                "2026-01-02 03:04:05",
            )
        ]

    def close(self):
        pass


def test_remote_path_switches_the_panel_to_the_remote_view(
    main_window, qtbot, tmp_path
):
    window, _env = main_window
    browser = window.folder_browser
    panel = browser.get_left_panel_widget()
    browser.set_active_panel(panel)

    profile = browser.remote_profiles.save(
        RemoteProfile("Work", "ftp", "example.com", 21, "user", "/")
    )
    browser.remote_sessions.register("ftp", profile.name, FakeFileSystem(profile.to_dict()))
    (tmp_path / "local.txt").write_text("local", encoding="utf-8")

    browser.set_active_panel(panel)
    browser.navigate_to_path("ftp://Work/pub")
    qtbot.waitUntil(
        lambda: isinstance(panel.file_view, RemoteFileView)
        and panel.file_view.model.rowCount() > 1,
        timeout=3000,
    )

    assert isinstance(panel.file_view, RemoteFileView)
    assert panel.file_view.get_current_path() == "ftp://Work/pub"
    assert panel.path_edit.text() == "ftp://Work/pub"
    names = [
        panel.file_view.model.fileName(panel.file_view.model.index(row, 0))
        for row in range(panel.file_view.model.rowCount())
    ]
    assert names == ["..", "remote.txt"]

    browser.set_active_panel(panel)
    browser.navigate_to_path(str(tmp_path))
    assert not isinstance(panel.file_view, RemoteFileView)
    assert panel.file_view.get_current_path() == str(tmp_path)

    browser.set_active_panel(panel)
    browser.navigate_to_path("ftp:///pub")
    assert panel.path_edit.text() == "ftp:///pub"
    assert panel.file_view.isEnabled() is False


def test_remote_path_is_stored_and_opened_from_favorites(
    main_window, qtbot, tmp_path, mocker
):
    window, _env = main_window
    browser = window.folder_browser
    panel = browser.get_left_panel_widget()
    browser.set_active_panel(panel)

    profile = browser.remote_profiles.save(
        RemoteProfile("Work", "ftp", "example.com", 21, "user", "/")
    )
    browser.remote_sessions.register(
        "ftp", profile.name, FakeFileSystem(profile.to_dict())
    )

    browser.set_active_panel(panel)
    browser.navigate_to_path("ftp://Work/pub")
    qtbot.waitUntil(
        lambda: isinstance(panel.file_view, RemoteFileView)
        and panel.file_view.get_current_path() == "ftp://Work/pub"
        and panel.file_view.model.rowCount() > 1,
        timeout=3000,
    )

    browser.set_active_panel(panel)
    assert (
        window.app_handler.ui_state_provider.get_active_panel_path()
        == "ftp://Work/pub"
    )
    window.app_handler.add_favorite()
    assert window.favorites_manager.get_favorites() == ["ftp://Work/pub"]

    browser.set_active_panel(panel)
    browser.navigate_to_path(str(tmp_path))
    assert not isinstance(panel.file_view, RemoteFileView)

    dialog = MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.selected_favorite = "ftp://Work/pub"
    mocker.patch("app.dialog_handler.FavoritesDialog", return_value=dialog)

    window.dialog_handler.open_favorites_dialog()

    qtbot.waitUntil(
        lambda: isinstance(panel.file_view, RemoteFileView)
        and panel.file_view.get_current_path() == "ftp://Work/pub"
        and panel.file_view.model.rowCount() > 1,
        timeout=3000,
    )
    assert panel.path_edit.text() == "ftp://Work/pub"
