# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The favorites dialog lists favorites and recent remote paths."""

from favorites.favorites_manager import FavoritesManager
from utils.favorites_dialog import FavoritesDialog


def _manager(tmp_path):
    settings = FavoritesManager()
    settings.favorites_file = str(tmp_path / "favorites.json")
    settings.recent_paths_file = str(tmp_path / "recent_paths.json")
    settings.favorites = []
    settings.recent_paths = []
    return settings


def test_dialog_lists_favorites_and_recent_paths(qapp, qtbot, tmp_path, mocker):
    manager = _manager(tmp_path)
    manager.add_favorite("/tmp/docs")
    manager.add_recent_path("ftp://Work/docs")
    manager.add_recent_path("sftp://Home/pub")
    mocker.patch("utils.favorites_dialog.FavoritesManager", return_value=manager)

    dialog = FavoritesDialog([], None)
    qtbot.addWidget(dialog)

    assert [
        dialog.bookmarks_list.item(index).text()
        for index in range(dialog.bookmarks_list.count())
    ] == ["/tmp/docs"]
    assert [
        dialog.recent_list.item(index).text()
        for index in range(dialog.recent_list.count())
    ] == ["sftp://Home/pub", "ftp://Work/docs"]
    assert dialog.clear_recent_button.isEnabled() is True


def test_dialog_filter_applies_to_favorites_and_recent_paths(
    qapp, qtbot, tmp_path, mocker
):
    manager = _manager(tmp_path)
    manager.add_favorite("/tmp/docs")
    manager.add_favorite("/tmp/music")
    manager.add_recent_path("ftp://Work/docs")
    manager.add_recent_path("sftp://Home/pub")
    mocker.patch("utils.favorites_dialog.FavoritesManager", return_value=manager)

    dialog = FavoritesDialog([], None)
    qtbot.addWidget(dialog)
    dialog.filter_input.setText("docs")

    assert [
        dialog.bookmarks_list.item(index).text()
        for index in range(dialog.bookmarks_list.count())
    ] == ["/tmp/docs"]
    assert [
        dialog.recent_list.item(index).text()
        for index in range(dialog.recent_list.count())
    ] == ["ftp://Work/docs"]


def test_dialog_returns_a_selected_recent_path(qapp, qtbot, tmp_path, mocker):
    manager = _manager(tmp_path)
    manager.add_recent_path("ftp://Work/docs")
    mocker.patch("utils.favorites_dialog.FavoritesManager", return_value=manager)

    dialog = FavoritesDialog([], None)
    qtbot.addWidget(dialog)
    dialog.accept_selection(dialog.recent_list.item(0))

    assert dialog.selected_favorite == "ftp://Work/docs"


def test_dialog_clear_recent_button_removes_paths(qapp, qtbot, tmp_path, mocker):
    manager = _manager(tmp_path)
    manager.add_recent_path("ftp://Work/docs")
    mocker.patch("utils.favorites_dialog.FavoritesManager", return_value=manager)

    dialog = FavoritesDialog([], None)
    qtbot.addWidget(dialog)
    dialog.clear_recent_button.click()

    assert manager.get_recent_paths() == []
    assert dialog.recent_list.count() == 0
    assert dialog.clear_recent_button.isEnabled() is False
