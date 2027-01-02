# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""A remote location replaces the local view in the existing panel.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import hashlib
from unittest.mock import MagicMock

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog

from app.enums import TaskStatus, TaskType
from app.plugin_system.api import (
    RemoteEntry,
    RemoteFileSystem,
    RemoteFileSystemError,
)
from app.remote.profiles import RemoteProfile
from app.task_queue_manager import Task
from browser.remote_view import RemoteFileView


class FakeFileSystem(RemoteFileSystem):
    def __init__(self, profile, password=""):
        super().__init__(profile, password)
        self.uploaded = []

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

    def download_stream(
        self, remote_path, writable, progress=None, checkpoint=None, offset=0
    ):
        if remote_path != "/pub/remote.txt":
            raise RemoteFileSystemError(f"Missing file: {remote_path}")
        if checkpoint is not None:
            checkpoint()
        data = b"data"
        writable.write(data)
        if progress is not None:
            progress(len(data))
        return len(data)

    def upload_stream(
        self, readable, remote_path, progress=None, checkpoint=None, offset=0
    ):
        data = readable.read()
        self.uploaded.append((remote_path, data))
        return len(data)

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


class TreeFileSystem(RemoteFileSystem):
    def _listdir(self, path):
        if path == "/pub":
            return [
                RemoteEntry("docs", "/pub/docs", True),
                RemoteEntry("root.txt", "/pub/root.txt", False, 3),
            ]
        if path == "/pub/docs":
            return [
                RemoteEntry("a.txt", "/pub/docs/a.txt", False, 1024),
                RemoteEntry("deep", "/pub/docs/deep", True),
            ]
        if path == "/pub/docs/deep":
            return [
                RemoteEntry("b.txt", "/pub/docs/deep/b.txt", False, 2048)
            ]
        return []

    def close(self):
        pass


def test_remote_directory_size_is_measured_and_shown(
    main_window, qtbot
):
    window, _env = main_window
    browser = window.folder_browser
    panel = browser.get_left_panel_widget()
    browser.set_active_panel(panel)

    profile = browser.remote_profiles.save(
        RemoteProfile("Work", "ftp", "example.com", 21, "user", "/")
    )
    browser.remote_sessions.register(
        "ftp", profile.name, TreeFileSystem(profile.to_dict())
    )

    browser.set_active_panel(panel)
    browser.navigate_to_path("ftp://Work/pub")
    qtbot.waitUntil(
        lambda: isinstance(panel.file_view, RemoteFileView)
        and panel.file_view.model.rowCount() == 3,
        timeout=3000,
    )

    model = panel.file_view.model
    docs_row = next(
        row
        for row in range(model.rowCount())
        if model.fileName(model.index(row, 0)) == "docs"
    )
    panel.file_view.view.selectRow(docs_row)
    browser.set_active_panel(panel)
    assert (
        window.app_handler.ui_state_provider.get_current_selected_path()
        == "ftp://Work/pub/docs"
    )

    window.app_handler.calculate_directory_size()

    size_index = model.index(docs_row, 1)
    qtbot.waitUntil(
        lambda: model.data(size_index, Qt.ItemDataRole.DisplayRole)
        == "3.0 KB",
        timeout=3000,
    )
    assert (
        model.data(size_index, Qt.ItemDataRole.DisplayRole) == "3.0 KB"
    )


def test_remote_navigation_records_recent_paths_only_for_remote(
    main_window, qtbot, tmp_path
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
    qtbot.waitUntil(
        lambda: window.favorites_manager.get_recent_paths()
        == ["ftp://Work/pub"],
        timeout=3000,
    )

    browser.set_active_panel(panel)
    browser.navigate_to_path(str(tmp_path))
    assert window.favorites_manager.get_recent_paths() == [
        "ftp://Work/pub"
    ]

    browser.set_active_panel(panel)
    browser.navigate_to_path("ftp://Work/docs")
    qtbot.waitUntil(
        lambda: window.favorites_manager.get_recent_paths()
        == ["ftp://Work/docs", "ftp://Work/pub"],
        timeout=3000,
    )


def test_quick_switch_changes_the_active_panel_profile(
    main_window, qtbot, mocker
):
    window, _env = main_window
    browser = window.folder_browser
    panel = browser.get_left_panel_widget()
    browser.set_active_panel(panel)

    work = browser.remote_profiles.save(
        RemoteProfile("Work", "ftp", "example.com", 21, "user", "/")
    )
    home = browser.remote_profiles.save(
        RemoteProfile("Home", "ftp", "home.example.com", 21, "user", "/home")
    )
    browser.remote_sessions.register(
        "ftp", work.name, FakeFileSystem(work.to_dict())
    )
    browser.remote_sessions.register(
        "ftp", home.name, FakeFileSystem(home.to_dict())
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
    get_item = mocker.patch(
        "app.dialog_handler.QInputDialog.getItem",
        return_value=("Home", True),
    )
    window.app_handler.switch_remote_profile()

    get_item.assert_called_once()
    qtbot.waitUntil(
        lambda: isinstance(panel.file_view, RemoteFileView)
        and panel.file_view.get_current_path() == "ftp://Home/home"
        and panel.file_view.model.rowCount() > 1,
        timeout=3000,
    )
    assert panel.path_edit.text() == "ftp://Home/home"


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


def test_remote_checksum_is_computed_and_shown(main_window, qtbot, mocker):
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
        and panel.file_view.model.rowCount() > 1,
        timeout=3000,
    )

    model = panel.file_view.model
    row = next(
        row
        for row in range(model.rowCount())
        if model.fileName(model.index(row, 0)) == "remote.txt"
    )
    panel.file_view.view.selectRow(row)
    browser.set_active_panel(panel)
    assert (
        window.app_handler.ui_state_provider.get_selected_paths()
        == ["ftp://Work/pub/remote.txt"]
    )

    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_options.return_value = {
        "algorithm": "sha256",
        "show_in_dialog": True,
        "save_to_file": False,
    }
    shown = mocker.patch.object(
        window.dialog_handler, "show_checksum_results"
    )

    window.app_handler.calculate_checksum()

    qtbot.waitUntil(lambda: shown.called, timeout=3000)
    source_paths, result, show_in_dialog = shown.call_args.args
    assert source_paths == ["ftp://Work/pub/remote.txt"]
    assert result == {
        "action": "calculate_checksum",
        "results": {
            "ftp://Work/pub/remote.txt": {
                "sha256": hashlib.sha256(b"data").hexdigest(),
            },
        },
    }
    assert show_in_dialog is True


def test_remote_checksum_can_save_the_result_to_a_checksum_file(
    main_window, qtbot, mocker
):
    window, _env = main_window
    browser = window.folder_browser
    panel = browser.get_left_panel_widget()
    browser.set_active_panel(panel)

    profile = browser.remote_profiles.save(
        RemoteProfile("Work", "ftp", "example.com", 21, "user", "/")
    )
    provider = FakeFileSystem(profile.to_dict())
    browser.remote_sessions.register("ftp", profile.name, provider)

    browser.set_active_panel(panel)
    browser.navigate_to_path("ftp://Work/pub")
    qtbot.waitUntil(
        lambda: isinstance(panel.file_view, RemoteFileView)
        and panel.file_view.model.rowCount() > 1,
        timeout=3000,
    )

    model = panel.file_view.model
    row = next(
        row
        for row in range(model.rowCount())
        if model.fileName(model.index(row, 0)) == "remote.txt"
    )
    panel.file_view.view.selectRow(row)
    browser.set_active_panel(panel)

    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_options.return_value = {
        "algorithm": "sha256",
        "show_in_dialog": False,
        "save_to_file": True,
    }
    shown = mocker.patch.object(
        window.dialog_handler, "show_checksum_results"
    )

    window.app_handler.calculate_checksum()

    qtbot.waitUntil(lambda: shown.called, timeout=3000)
    assert provider.uploaded == [
        (
            "/pub/remote.txt.checksum",
            (
                f"{hashlib.sha256(b'data').hexdigest()}  remote.txt\n"
            ).encode("utf-8"),
        )
    ]


def test_completed_remote_checksum_does_not_refresh_the_views(
    main_window, mocker
):
    window, _env = main_window
    refresh = mocker.patch.object(
        window.folder_browser, "refresh_all_views"
    )
    task = Task(
        TaskType.REMOTE_OPERATION,
        ["ftp://Work/pub/remote.txt"],
        options={"action": "calculate_checksum"},
    )
    task.set_status(TaskStatus.FINISHED)

    window.folder_browser.handle_task_completion(task)

    refresh.assert_not_called()


def test_completed_remote_checksum_with_save_refreshes_the_views(
    main_window, mocker
):
    window, _env = main_window
    refresh = mocker.patch.object(
        window.folder_browser, "refresh_all_views"
    )
    task = Task(
        TaskType.REMOTE_OPERATION,
        ["ftp://Work/pub/remote.txt"],
        options={"action": "calculate_checksum", "save_to_file": True},
    )
    task.set_status(TaskStatus.FINISHED)

    window.folder_browser.handle_task_completion(task)

    refresh.assert_called_once_with()


def test_completed_local_checksum_with_save_refreshes_the_views(
    main_window, mocker
):
    window, _env = main_window
    refresh = mocker.patch.object(
        window.folder_browser, "refresh_all_views"
    )
    task = Task(
        TaskType.CHECKSUM,
        ["/tmp/local.txt"],
        options={"save_to_file": True},
    )
    task.set_status(TaskStatus.FINISHED)

    window.folder_browser.handle_task_completion(task)

    refresh.assert_called_once_with()


def test_main_window_local_checksum_completion_passes_show_option(
    main_window, mocker
):
    window, _env = main_window
    shown = mocker.patch.object(
        window.dialog_handler, "show_checksum_results"
    )
    task = Task(
        TaskType.CHECKSUM,
        ["/tmp/local.txt"],
        options={"show_in_dialog": False},
    )
    task.result = {"md5": "abc"}
    task.set_status(TaskStatus.FINISHED)

    window.on_task_completed(task)

    shown.assert_called_once_with(
        ["/tmp/local.txt"], {"md5": "abc"}, False
    )

class SearchTreeFileSystem(RemoteFileSystem):
    def _listdir(self, path):
        if path == "/":
            return [RemoteEntry("pub", "/pub", True)]
        if path == "/pub":
            return [RemoteEntry("docs", "/pub/docs", True)]
        if path == "/pub/docs":
            return [
                RemoteEntry("a.txt", "/pub/docs/a.txt", False, 1024),
                RemoteEntry("deep", "/pub/docs/deep", True),
                RemoteEntry(
                    "link.txt", "/pub/docs/link.txt", False, is_symlink=True
                ),
            ]
        if path == "/pub/docs/deep":
            return [RemoteEntry("b.log", "/pub/docs/deep/b.log", False, 10)]
        return []

    def close(self):
        pass


def test_remote_search_streams_results_without_refreshing_views(
    main_window, qtbot, mocker
):
    window, _env = main_window
    browser = window.folder_browser
    panel = browser.get_left_panel_widget()
    browser.set_active_panel(panel)

    profile = browser.remote_profiles.save(
        RemoteProfile("Work", "ftp", "example.com", 21, "user", "/")
    )
    browser.remote_sessions.register(
        "ftp", profile.name, SearchTreeFileSystem(profile.to_dict())
    )
    browser.set_active_panel(panel)
    browser.navigate_to_path("ftp://Work/pub")
    qtbot.waitUntil(
        lambda: isinstance(panel.file_view, RemoteFileView)
        and panel.file_view.model.rowCount() > 1,
        timeout=3000,
    )

    refresh = mocker.patch.object(browser, "refresh_all_views")
    dialog_class = mocker.patch("app.dialog_handler.SearchDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_options.return_value = {
        "file_name": "*.txt",
        "file_name_case_sensitive": False,
        "case_sensitive": False,
        "extension": "",
        "extension_case_sensitive": False,
        "start_path": "ftp://Work/pub",
        "exclude_paths": [],
        "plugin_id": "org.quickfile.search_standard",
    }

    window.app_handler.start_file_search()

    model = window.search_results_panel.model
    qtbot.waitUntil(lambda: model.rowCount() == 2, timeout=3000)
    paths = {model.data(model.index(row, 0)) for row in range(model.rowCount())}
    assert paths == {
        "ftp://Work/pub/docs/a.txt",
        "ftp://Work/pub/docs/link.txt",
    }
    qtbot.waitUntil(
        lambda: window.task_queue_manager.active_tasks == {},
        timeout=3000,
    )
    assert window.mainTabWidget.currentWidget() is window.search_tab
    refresh.assert_not_called()



class CompareFileSystem(RemoteFileSystem):
    entries = {
        "/pub": [
            RemoteEntry("a.txt", "/pub/a.txt", False, 4),
            RemoteEntry("b.txt", "/pub/b.txt", False, 4),
            RemoteEntry("docs", "/pub/docs", True),
            RemoteEntry("other", "/pub/other", True),
        ],
        "/pub/docs": [
            RemoteEntry("shared.txt", "/pub/docs/shared.txt", False, 4),
            RemoteEntry("x.txt", "/pub/docs/x.txt", False, 3),
        ],
        "/pub/other": [
            RemoteEntry("shared.txt", "/pub/other/shared.txt", False, 4),
            RemoteEntry("x.txt", "/pub/other/x.txt", False, 3),
            RemoteEntry("only.txt", "/pub/other/only.txt", False, 1),
        ],
    }
    files = {
        "/pub/a.txt": b"data",
        "/pub/b.txt": b"data",
        "/pub/docs/shared.txt": b"same",
        "/pub/other/shared.txt": b"same",
        "/pub/docs/x.txt": b"xxx",
        "/pub/other/x.txt": b"xxx",
    }

    def _listdir(self, path):
        return list(self.entries.get(path, []))

    def download_stream(
        self, remote_path, writable, progress=None, checkpoint=None, offset=0
    ):
        data = self.files[remote_path]
        for index in range(0, len(data), 2):
            if checkpoint is not None:
                checkpoint()
            chunk = data[index:index + 2]
            writable.write(chunk)
            if progress is not None:
                progress(len(chunk))
        return len(data)

    def close(self):
        pass


def _open_remote_compare_panel(window, qtbot):
    browser = window.folder_browser
    panel = browser.get_left_panel_widget()
    browser.set_active_panel(panel)
    profile = browser.remote_profiles.save(
        RemoteProfile("Work", "ftp", "example.com", 21, "user", "/")
    )
    browser.remote_sessions.register(
        "ftp", profile.name, CompareFileSystem(profile.to_dict())
    )
    browser.set_active_panel(panel)
    browser.navigate_to_path("ftp://Work/pub")
    qtbot.waitUntil(
        lambda: isinstance(panel.file_view, RemoteFileView)
        and panel.file_view.model.rowCount() == 5,
        timeout=3000,
    )
    return browser


def test_remote_file_compare_runs_in_background_and_shows_the_result(
    main_window, qtbot, mocker
):
    window, _env = main_window
    browser = _open_remote_compare_panel(window, qtbot)
    shown = mocker.patch.object(
        window.dialog_handler, "show_comparison_result"
    )
    refresh = mocker.patch.object(browser, "refresh_all_views")

    assert (
        window.dialog_handler.compare_paths(
            "ftp://Work/pub/a.txt", "ftp://Work/pub/b.txt"
        )
        is True
    )
    qtbot.waitUntil(lambda: shown.called, timeout=3000)

    source_paths, result = shown.call_args.args
    assert source_paths == [
        "ftp://Work/pub/a.txt",
        "ftp://Work/pub/b.txt",
    ]
    assert result == {
        "action": "compare",
        "kind": "file",
        "left": "ftp://Work/pub/a.txt",
        "right": "ftp://Work/pub/b.txt",
        "identical": True,
    }
    refresh.assert_not_called()


def test_remote_directory_compare_runs_in_background_and_shows_the_report(
    main_window, qtbot, mocker
):
    window, _env = main_window
    browser = _open_remote_compare_panel(window, qtbot)
    shown = mocker.patch.object(
        window.dialog_handler, "show_comparison_result"
    )
    refresh = mocker.patch.object(browser, "refresh_all_views")

    assert (
        window.dialog_handler.compare_paths(
            "ftp://Work/pub/docs", "ftp://Work/pub/other"
        )
        is True
    )
    qtbot.waitUntil(lambda: shown.called, timeout=3000)

    source_paths, result = shown.call_args.args
    assert source_paths == [
        "ftp://Work/pub/docs",
        "ftp://Work/pub/other",
    ]
    assert result["kind"] == "directory"
    assert result["left"] == "ftp://Work/pub/docs"
    assert result["right"] == "ftp://Work/pub/other"
    assert result["report"] == {
        "left_only": [],
        "right_only": ["only.txt"],
        "diff_files": [],
        "same_files": ["shared.txt", "x.txt"],
        "common_dirs": [],
        "common_files": ["shared.txt", "x.txt"],
        "common_funny": [],
        "subdirs": {},
    }
    refresh.assert_not_called()


def test_completed_remote_compare_does_not_refresh_the_views(
    main_window, mocker
):
    window, _env = main_window
    refresh = mocker.patch.object(
        window.folder_browser, "refresh_all_views"
    )
    task = Task(
        TaskType.REMOTE_OPERATION,
        ["ftp://Work/pub/a.txt", "ftp://Work/pub/b.txt"],
        options={"action": "compare"},
    )
    task.set_status(TaskStatus.FINISHED)

    window.folder_browser.handle_task_completion(task)

    refresh.assert_not_called()


def test_completed_sync_task_refreshes_the_views(main_window, mocker):
    window, _env = main_window
    refresh = mocker.patch.object(
        window.folder_browser, "refresh_all_views"
    )
    task = Task(
        TaskType.SYNC,
        ["/tmp/local"],
        "/tmp/remote",
        {},
    )
    task.set_status(TaskStatus.FINISHED)

    window.folder_browser.handle_task_completion(task)

    refresh.assert_called_once_with()
