# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os

from PyQt6.QtWidgets import QDialog

from app.enums import TaskStatus, TaskType
from app.task_queue_manager import Task
from utils.compare_dialog import CompareDialog

def test_compare_no_selection(create_app_handler, mocker):
    # 1. Przygotowanie
    app_handler = create_app_handler()
    
    # Mock get_selected_paths to return empty list or list with wrong number of items
    app_handler.ui_state_provider.get_selected_paths.return_value = []

    # Mock show_error_message instead of QMessageBox directly
    mock_show_error = mocker.patch('app.application_logic_handler.show_error_message')

    # 2. Wywołanie
    app_handler.compare_selected_items()

    # 3. Asercja
    mock_show_error.assert_called_once()

def test_compare_file_with_directory_error(create_app_handler, mocker):
    # 1. Przygotowanie
    app_handler = create_app_handler()
    file_path = "/path/to/file.txt"
    dir_path = "/path/to/dir"

    app_handler.ui_state_provider.get_selected_paths.return_value = [file_path, dir_path]

    mocker.patch('os.path.isdir', side_effect=lambda p: p == dir_path)
    mocker.patch('os.path.isfile', side_effect=lambda p: p == file_path)

    mock_show_error = mocker.patch('app.application_logic_handler.show_error_message')

    # 2. Wywołanie
    app_handler.compare_selected_items()

    # 3. Asercja
    mock_show_error.assert_called_once()

def test_compare_identical_files(create_app_handler, mocker):
    # 1. Przygotowanie
    app_handler = create_app_handler()
    file1_path = "/path/to/file1.txt"
    file2_path = "/path/to/file2.txt"

    app_handler.ui_state_provider.get_selected_paths.return_value = [file1_path, file2_path]

    mocker.patch('os.path.isdir', return_value=False)
    mocker.patch('os.path.isfile', return_value=True)
    app_handler.file_comparator.compare_files.return_value = True

    mock_qmessagebox_information = mocker.patch('app.dialog_handler.QMessageBox.information')

    # 2. Wywołanie
    app_handler.compare_selected_items()

    # 3. Asercja
    app_handler.file_comparator.compare_files.assert_called_once_with(file1_path, file2_path)
    mock_qmessagebox_information.assert_called_once()
    assert "identical" in mock_qmessagebox_information.call_args[0][2]

def test_compare_different_files(create_app_handler, mocker):
    # 1. Przygotowanie
    app_handler = create_app_handler()
    file1_path = "/path/to/file1.txt"
    file2_path = "/path/to/file2.txt"

    app_handler.ui_state_provider.get_selected_paths.return_value = [file1_path, file2_path]

    mocker.patch('os.path.isdir', return_value=False)
    mocker.patch('os.path.isfile', return_value=True)
    app_handler.file_comparator.compare_files.return_value = False

    mock_qmessagebox_information = mocker.patch('app.dialog_handler.QMessageBox.information')

    # 2. Wywołanie
    app_handler.compare_selected_items()

    # 3. Asercja
    app_handler.file_comparator.compare_files.assert_called_once_with(file1_path, file2_path)
    mock_qmessagebox_information.assert_called_once()
    assert "different" in mock_qmessagebox_information.call_args[0][2]

def test_compare_directories_with_dialog(create_app_handler, mocker):
    # 1. Przygotowanie
    app_handler = create_app_handler()
    dir1_path = "/path/to/dir1"
    dir2_path = "/path/to/dir2"
    mock_dircmp_obj = mocker.MagicMock()
    mock_report = "Comparison Report"

    app_handler.ui_state_provider.get_selected_paths.return_value = [dir1_path, dir2_path]

    mocker.patch('os.path.isdir', return_value=True)
    mocker.patch('os.path.isfile', return_value=False)
    app_handler.file_comparator.compare_directories.return_value = mock_dircmp_obj
    app_handler.file_comparator.get_directory_comparison_report.return_value = mock_report

    MockCompareDialog = mocker.patch('app.dialog_handler.CompareDialog')
    MockCompareDialog.return_value.exec.return_value = QDialog.DialogCode.Accepted

    # 2. Wywołanie
    app_handler.compare_selected_items()

    # 3. Asercja
    app_handler.file_comparator.compare_directories.assert_called_once_with(dir1_path, dir2_path)
    app_handler.file_comparator.get_directory_comparison_report.assert_called_once_with(mock_dircmp_obj)
    MockCompareDialog.assert_called_once_with(app_handler.main_window, mock_report, dir1_path, dir2_path)


def _reject_remote_io(mocker, name, capture=None):
    original = getattr(os.path, name)
    seen = []
    remote_prefixes = ("ftp://", "ftps://", "sftp://")

    def guarded(*args, **kwargs):
        if capture is not None:
            capture.append(args)
        for value in args:
            if isinstance(value, str) and value.startswith(remote_prefixes):
                raise AssertionError(f"remote URL reached os.path.{name}")
        return original(*args, **kwargs)

    return mocker.patch(f"os.path.{name}", side_effect=guarded), seen


def test_compare_two_remote_paths_does_not_touch_local_filesystem(
    create_app_handler, mocker
):
    app_handler = create_app_handler()
    paths = ["ftp://Work/pub/a.txt", "ftp://Other/pub/b.txt"]
    app_handler.ui_state_provider.get_selected_paths.return_value = paths
    is_file, file_calls = _reject_remote_io(mocker, "isfile", [])
    is_dir, dir_calls = _reject_remote_io(mocker, "isdir", [])
    exists, exists_calls = _reject_remote_io(mocker, "exists", [])
    compare_paths = mocker.patch.object(
        app_handler.dialog_handler, "compare_paths"
    )

    app_handler.compare_selected_items()

    compare_paths.assert_called_once_with(*paths)
    assert file_calls == []
    assert dir_calls == []
    assert exists_calls == []
    assert is_file.call_count == 0
    assert is_dir.call_count == 0
    assert exists.call_count == 0


def test_compare_single_remote_item_with_other_remote_panel_builds_url(
    create_app_handler, mocker
):
    app_handler = create_app_handler()
    app_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub/a.txt"
    ]
    app_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "ftp://Other/docs"
    )
    basename, basename_calls = _reject_remote_io(mocker, "basename", [])
    join, join_calls = _reject_remote_io(mocker, "join", [])
    compare_paths = mocker.patch.object(
        app_handler.dialog_handler, "compare_paths"
    )

    app_handler.compare_selected_items()

    compare_paths.assert_called_once_with(
        "ftp://Work/pub/a.txt", "ftp://Other/docs/a.txt"
    )
    assert all(
        not value.startswith(("ftp://", "ftps://", "sftp://"))
        for call in basename_calls
        for value in call
        if isinstance(value, str)
    )
    assert all(
        not value.startswith(("ftp://", "ftps://", "sftp://"))
        for call in join_calls
        for value in call
        if isinstance(value, str)
    )


def test_compare_single_local_item_with_other_remote_panel_builds_url(
    create_app_handler, mocker
):
    app_handler = create_app_handler()
    app_handler.ui_state_provider.get_selected_paths.return_value = [
        "/tmp/local.txt"
    ]
    app_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "ftp://Work/docs"
    )
    compare_paths = mocker.patch.object(
        app_handler.dialog_handler, "compare_paths"
    )

    app_handler.compare_selected_items()

    compare_paths.assert_called_once_with(
        "/tmp/local.txt", "ftp://Work/docs/local.txt"
    )


def test_compare_single_remote_item_with_local_other_panel_checks_local_path(
    create_app_handler, mocker
):
    app_handler = create_app_handler()
    app_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub/a.txt"
    ]
    app_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "/tmp/other"
    )
    exists = mocker.patch(
        "os.path.exists",
        side_effect=lambda path: path == "/tmp/other/a.txt",
    )
    compare_paths = mocker.patch.object(
        app_handler.dialog_handler, "compare_paths"
    )

    app_handler.compare_selected_items()

    exists.assert_called_once_with("/tmp/other/a.txt")
    compare_paths.assert_called_once_with(
        "ftp://Work/pub/a.txt", "/tmp/other/a.txt"
    )


def test_completed_remote_compare_shows_the_comparison_result(
    create_app_handler, mocker
):
    app_handler = create_app_handler()
    show_result = mocker.patch.object(
        app_handler.dialog_handler, "show_comparison_result"
    )
    result = {
        "action": "compare",
        "kind": "file",
        "left": "ftp://Work/pub/a.txt",
        "right": "ftp://Work/pub/b.txt",
        "identical": True,
    }
    task = Task(
        TaskType.REMOTE_OPERATION,
        ["ftp://Work/pub/a.txt", "ftp://Work/pub/b.txt"],
        options={"action": "compare"},
    )
    task.result = result
    task.set_status(TaskStatus.FINISHED)

    app_handler._on_task_completed(task)

    show_result.assert_called_once_with(
        ["ftp://Work/pub/a.txt", "ftp://Work/pub/b.txt"], result
    )


def test_compare_dialog_joins_remote_subdirectory_names_with_posix_paths():
    assert (
        CompareDialog._join_display_path("ftp://Work/pub", "docs")
        == "ftp://Work/pub/docs"
    )
    assert (
        CompareDialog._join_display_path("ftp://Work/", "docs")
        == "ftp://Work/docs"
    )
    assert CompareDialog._join_display_path(
        os.path.join("local", "base"), "docs"
    ) == os.path.join("local", "base", "docs")
