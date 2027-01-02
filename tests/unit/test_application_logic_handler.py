# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import pytest
from unittest.mock import MagicMock, patch
from app.application_logic_handler import ApplicationLogicHandler
from app.enums import TaskStatus, TaskType
from app.task_queue_manager import Task

@pytest.fixture
def mock_dependencies(mocker):
    """Fixture to create all necessary mocks for ApplicationLogicHandler."""
    mocks = {
        "main_window": MagicMock(),
        "file_manager": MagicMock(),
        "file_comparator": MagicMock(),
        "favorites_manager": MagicMock(),
        "directory_synchronizer": MagicMock(),
        "theme_manager": MagicMock(),
        "ui_state_provider": MagicMock(),
        "dialog_handler": MagicMock(),
        "settings_handler": MagicMock(),
        "background_task_manager": MagicMock(),
        "task_queue_manager": MagicMock(),
    }
    # Mock the translation manager to avoid issues with translations in tests
    mocker.patch('app.application_logic_handler.translation_manager.translate', side_effect=lambda _, s: s)
    return mocks

@pytest.fixture
def app_logic_handler(mock_dependencies):
    """Fixture to create an ApplicationLogicHandler instance with mocked dependencies."""
    # The handler connects a signal in __init__, so we need the mock to have it
    mock_dependencies["task_queue_manager"].task_completed = MagicMock()
    mock_dependencies["task_queue_manager"].active_tasks = {}
    return ApplicationLogicHandler(**mock_dependencies)

def test_add_favorite(app_logic_handler):
    """Test that add_favorite calls the favorites_manager with the correct path."""
    # Arrange
    fake_path = "/home/user/documents"
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = fake_path
    
    # Act
    app_logic_handler.add_favorite()
    
    # Assert
    app_logic_handler.favorites_manager.add_favorite.assert_called_once_with(fake_path)
    app_logic_handler.main_window.statusBar().showMessage.assert_called_once()

def test_add_favorite_no_path(app_logic_handler):
    """Test that add_favorite does nothing if no path is returned."""
    # Arrange
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = None

    # Act
    app_logic_handler.add_favorite()

    # Assert
    app_logic_handler.favorites_manager.add_favorite.assert_not_called()


def test_switch_remote_profile_delegates_to_dialog_handler(app_logic_handler):
    app_logic_handler.switch_remote_profile()

    app_logic_handler.dialog_handler.switch_remote_profile.assert_called_once_with()


@patch('app.application_logic_handler.show_info_message')
def test_remote_path_can_be_added_to_favorites(mock_show_info, app_logic_handler):
    """A remote panel stores its URL in favorites without local path code."""
    app_logic_handler.ui_state_provider.get_selected_paths.return_value = []
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = (
        "ftp://Work/pub"
    )

    app_logic_handler.add_favorite()

    app_logic_handler.favorites_manager.add_favorite.assert_called_once_with(
        "ftp://Work/pub"
    )
    mock_show_info.assert_not_called()
    app_logic_handler.main_window.statusBar().showMessage.assert_called_once()


@patch('app.application_logic_handler.show_info_message')
def test_remote_directory_size_is_queued_as_a_remote_operation(
    mock_show_info, app_logic_handler, mocker
):
    """A remote folder is measured by the provider, never by local os."""
    local_isdir = mocker.patch(
        "app.application_logic_handler.os.path.isdir",
        side_effect=AssertionError("local lookup"),
    )
    app_logic_handler.ui_state_provider.get_selected_paths.return_value = []
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = (
        "ftp://Work/pub"
    )
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/pub/data"
    )

    app_logic_handler.calculate_directory_size()

    mock_show_info.assert_not_called()
    local_isdir.assert_not_called()
    task = app_logic_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == ["ftp://Work/pub/data"]
    assert task.options == {"action": "directory_size"}


@patch('app.application_logic_handler.show_info_message')
def test_local_directory_size_keeps_using_the_size_plugin(
    mock_show_info, app_logic_handler, mocker
):
    local_isdir = mocker.patch(
        "app.application_logic_handler.os.path.isdir", return_value=True
    )
    app_logic_handler.ui_state_provider.get_selected_paths.return_value = [
        "/tmp/data"
    ]
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = "/tmp"
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "/tmp/data"
    )

    app_logic_handler.calculate_directory_size()

    local_isdir.assert_called_once_with("/tmp/data")
    mock_show_info.assert_not_called()
    task = app_logic_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.CALCULATE_SIZE
    assert task.source_paths == ["/tmp/data"]


def test_completed_remote_directory_size_updates_the_panel(app_logic_handler):
    task = Task(
        TaskType.REMOTE_OPERATION,
        ["ftp://Work/pub/data"],
        options={"action": "directory_size"},
    )
    task.result = {
        "action": "directory_size",
        "path": "ftp://Work/pub/data",
        "size": 2048,
    }
    task.set_status(TaskStatus.FINISHED)

    app_logic_handler._on_task_completed(task)

    app_logic_handler.ui_state_provider.folder_browser.update_directory_size.assert_called_once_with(
        "ftp://Work/pub/data", 2048
    )


@patch('app.application_logic_handler.show_info_message')
def test_local_path_is_not_blocked(mock_show_info, app_logic_handler):
    app_logic_handler.ui_state_provider.get_selected_paths.return_value = []
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = "/tmp"

    app_logic_handler.add_favorite()

    app_logic_handler.favorites_manager.add_favorite.assert_called_once_with("/tmp")
    mock_show_info.assert_not_called()


def test_create_link_between_remote_paths_uses_the_remote_dialog(
    app_logic_handler,
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/docs/a.txt"
    )
    app_logic_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "ftp://Work/links"
    )

    app_logic_handler.create_link()

    app_logic_handler.dialog_handler.create_remote_symlink.assert_called_once_with(
        "ftp://Work/docs/a.txt", "ftp://Work/links"
    )
    plugin_manager = app_logic_handler.task_queue_manager.plugin_manager
    plugin_manager.get_symlink_plugin.assert_not_called()


@patch('app.application_logic_handler.QMessageBox.warning')
def test_create_link_rejects_a_mixed_local_and_remote_location(
    mock_warning, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/docs/a.txt"
    )
    app_logic_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "/tmp/links"
    )

    app_logic_handler.create_link()

    mock_warning.assert_called_once()
    app_logic_handler.dialog_handler.create_remote_symlink.assert_not_called()


@patch('app.application_logic_handler.QMessageBox.warning')
def test_create_link_rejects_two_remote_connections(
    mock_warning, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/docs/a.txt"
    )
    app_logic_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "ftp://Other/links"
    )

    app_logic_handler.create_link()

    mock_warning.assert_called_once()
    app_logic_handler.dialog_handler.create_remote_symlink.assert_not_called()


def test_create_link_between_local_paths_uses_the_local_plugin(
    app_logic_handler,
):
    plugin = MagicMock()
    app_logic_handler.task_queue_manager.plugin_manager.get_symlink_plugin.return_value = (
        plugin
    )
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "/tmp/a.txt"
    )
    app_logic_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "/tmp/links"
    )

    app_logic_handler.create_link()

    plugin.create_link.assert_called_once_with(
        "/tmp/a.txt", "/tmp/links", app_logic_handler.main_window
    )
    app_logic_handler.ui_state_provider.folder_browser.refresh_all_views.assert_called_once()

@patch('app.application_logic_handler.subprocess.Popen')
def test_execute_external_command_with_f_placeholder(mock_popen, app_logic_handler):
    """Test that %f is correctly replaced and quoted."""
    app_logic_handler._execute_external_command("kate %f", "/path/with spaces/file.txt")
    mock_popen.assert_called_once_with('kate "/path/with spaces/file.txt"', shell=True)

@patch('app.application_logic_handler.subprocess.Popen')
def test_execute_external_command_with_d_placeholder(mock_popen, app_logic_handler):
    """Test that %d is correctly replaced and quoted."""
    app_logic_handler._execute_external_command("konsole --workdir %d", "/path/with spaces")
    mock_popen.assert_called_once_with('konsole --workdir "/path/with spaces"', shell=True)

@patch('app.application_logic_handler.subprocess.Popen')
def test_execute_external_command_no_placeholder(mock_popen, app_logic_handler):
    """Test that path is appended and quoted if no placeholder exists."""
    app_logic_handler._execute_external_command("nautilus", "/path/with spaces")
    mock_popen.assert_called_once_with('nautilus "/path/with spaces"', shell=True)

@patch('app.application_logic_handler.subprocess.Popen')
def test_execute_external_command_already_quoted(mock_popen, app_logic_handler):
    """Test that no extra quotes are added if the placeholder is already quoted."""
    app_logic_handler._execute_external_command('kate "%f"', "/path/file.txt")
    mock_popen.assert_called_once_with('kate "/path/file.txt"', shell=True)

@patch('app.application_logic_handler.os.path.isfile', return_value=True)
def test_handle_f3_internal_viewer(mock_isfile, app_logic_handler):
    """Test F3 key uses internal viewer when configured."""
    app_logic_handler.settings_handler.settings_manager.get_setting.return_value = True
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = "/fake/file.txt"
    
    app_logic_handler._handle_f3_key()
    
    app_logic_handler.dialog_handler.show_file_viewer_dialog.assert_called_once()

@patch('app.application_logic_handler.os.path.isfile', return_value=True)
def test_handle_f3_external_viewer(mock_isfile, app_logic_handler):
    """Test F3 key uses external viewer when configured."""
    app_logic_handler.settings_handler.settings_manager.get_setting.side_effect = [False, "gedit %f"] # First call for use_internal, second for viewer_command
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = "/fake/file.txt"
    app_logic_handler._execute_external_command = MagicMock() # Mock the internal method
    
    app_logic_handler._handle_f3_key()
    
    app_logic_handler.dialog_handler.show_file_viewer_dialog.assert_not_called()
    app_logic_handler._execute_external_command.assert_called_once_with("gedit %f", "/fake/file.txt")

@patch('app.application_logic_handler.os.path.isfile', return_value=True)
def test_handle_f4_internal_editor(mock_isfile, app_logic_handler):
    """Test F4 key uses internal editor when configured."""
    app_logic_handler.settings_handler.settings_manager.get_setting.return_value = True
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = "/fake/file.txt"
    
    app_logic_handler._handle_f4_key()
    
    app_logic_handler.dialog_handler.show_file_editor_dialog.assert_called_once()

@patch('app.application_logic_handler.os.path.isfile', return_value=True)
def test_handle_f4_external_editor(mock_isfile, app_logic_handler):
    """Test F4 key uses external editor when configured."""
    app_logic_handler.settings_handler.settings_manager.get_setting.side_effect = [False, "nano %f"]
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = "/fake/file.txt"
    app_logic_handler._execute_external_command = MagicMock()
    
    app_logic_handler._handle_f4_key()
    
    app_logic_handler.dialog_handler.show_file_editor_dialog.assert_not_called()
    app_logic_handler._execute_external_command.assert_called_once_with("nano %f", "/fake/file.txt")

@patch('app.application_logic_handler.SelectDialog')
def test_show_select_dialog_selects_files(MockSelectDialog, app_logic_handler):
    """Test that show_select_dialog correctly filters and selects files."""
    # Arrange
    mock_dialog_instance = MockSelectDialog.return_value
    mock_dialog_instance.exec.return_value = True
    mock_dialog_instance.get_selection_options.return_value = {
        "pattern": "*.txt",
        "case_sensitive": True,
        "only_files": True
    }

    mock_view = MagicMock()
    mock_model = MagicMock()
    mock_view.model = mock_model
    app_logic_handler.ui_state_provider.get_active_panel_view.return_value = mock_view

    # Mock the model's items
    model_items = [
        {"name": "file1.txt", "path": "/path/file1.txt", "is_dir": False},
        {"name": "image.jpg", "path": "/path/image.jpg", "is_dir": False},
        {"name": "file2.txt", "path": "/path/file2.txt", "is_dir": False},
    ]
    
    mock_model.rowCount.return_value = len(model_items)
    
    def get_mock_index(row, col):
        mock_index = MagicMock()
        mock_index.row.return_value = row
        mock_index.column.return_value = col
        return mock_index
        
    mock_model.index.side_effect = get_mock_index
    mock_model.fileName.side_effect = lambda index: model_items[index.row()]["name"]
    mock_model.filePath.side_effect = lambda index: model_items[index.row()]["path"]
    mock_model.isDir.side_effect = lambda index: model_items[index.row()]["is_dir"]

    # Act
    app_logic_handler.show_select_dialog()

    # Assert
    MockSelectDialog.assert_called_once()
    mock_view.select_items_by_paths.assert_called_once_with(["/path/file1.txt", "/path/file2.txt"])

@patch('app.application_logic_handler.SelectDialog')
def test_show_select_dialog_cancelled(MockSelectDialog, app_logic_handler):
    """Test that show_select_dialog does nothing if cancelled."""
    # Arrange
    mock_dialog_instance = MockSelectDialog.return_value
    mock_dialog_instance.exec.return_value = False # User cancels
    mock_view = MagicMock()
    app_logic_handler.ui_state_provider.get_active_panel_view.return_value = mock_view

    # Act
    app_logic_handler.show_select_dialog()

    # Assert
    mock_view.select_items_by_paths.assert_not_called()


def test_relaunch_as_admin_does_nothing_when_the_user_declines(
    app_logic_handler, mocker
):
    mocker.patch("app.application_logic_handler.is_elevated", return_value=False)
    mocker.patch(
        "app.application_logic_handler.QMessageBox.question",
        return_value=MagicMock(),
    )
    launch = mocker.patch("app.application_logic_handler.launch_with_privileges")

    app_logic_handler.relaunch_as_admin()

    launch.assert_not_called()
    app_logic_handler.main_window.close.assert_not_called()


class _FakeRelaunchProcess:
    def __init__(self, pid=4321, exit_code=None):
        self.pid = pid
        self.exit_code = exit_code
        self.terminated = False

    def poll(self):
        return self.exit_code

    def terminate(self):
        self.terminated = True


def _relaunch_once(app_logic_handler, mocker, process):
    """Run the action and return the captured timer callbacks and launch mock."""
    from PyQt6.QtWidgets import QMessageBox

    mocker.patch("app.application_logic_handler.is_elevated", return_value=False)
    mocker.patch(
        "app.application_logic_handler.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    callbacks = []
    mocker.patch(
        "app.application_logic_handler.QTimer.singleShot",
        side_effect=lambda interval, callback: callbacks.append(callback),
    )
    launch = mocker.patch(
        "app.application_logic_handler.launch_with_privileges",
        return_value=process,
    )

    app_logic_handler.relaunch_as_admin()

    return callbacks, launch


def _ack_path_from(launch):
    from app.admin_relaunch import RELAUNCH_ACK_ARGUMENT

    extra = launch.call_args.kwargs["extra_args"]
    return extra[0][len(RELAUNCH_ACK_ARGUMENT) :]


def test_relaunch_as_admin_hides_and_returns_after_the_elevated_instance_exits(
    app_logic_handler, mocker
):
    import os

    process = _FakeRelaunchProcess()
    callbacks, launch = _relaunch_once(app_logic_handler, mocker, process)

    app_logic_handler.main_window.persist_session_state.assert_called_once()
    app_logic_handler.main_window.close.assert_not_called()
    ack_path = _ack_path_from(launch)

    with open(ack_path, "w", encoding="ascii") as stream:
        stream.write(str(process.pid))
    callbacks[0]()

    app_logic_handler.main_window.hide.assert_called_once_with()
    app_logic_handler.main_window.show.assert_not_called()
    app_logic_handler.main_window.close.assert_not_called()
    assert os.path.exists(ack_path) is False

    process.exit_code = 0
    callbacks[1]()

    app_logic_handler.main_window.show.assert_called_once_with()
    app_logic_handler.main_window.raise_.assert_called_once_with()
    app_logic_handler.main_window.activateWindow.assert_called_once_with()
    app_logic_handler.main_window.folder_browser.refresh_all_views.assert_called_once_with()
    app_logic_handler.main_window.close.assert_not_called()


def test_relaunch_as_admin_restores_the_window_before_reporting_a_crash(
    app_logic_handler, mocker
):
    error = mocker.patch("app.application_logic_handler.show_error_message")
    process = _FakeRelaunchProcess()
    callbacks, launch = _relaunch_once(app_logic_handler, mocker, process)
    ack_path = _ack_path_from(launch)

    with open(ack_path, "w", encoding="ascii") as stream:
        stream.write(str(process.pid))
    callbacks[0]()

    process.exit_code = 1
    callbacks[1]()

    app_logic_handler.main_window.show.assert_called_once_with()
    error.assert_called_once()
    assert "exit code 1" in error.call_args.args[2]


def test_enter_and_return_toggle_the_quit_on_close_attribute(
    app_logic_handler, qapp
):
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QMainWindow

    window = QMainWindow()
    window.folder_browser = MagicMock()
    app_logic_handler.main_window = window

    app_logic_handler._enter_elevated_mode()

    assert window.isVisible() is False
    assert window.testAttribute(Qt.WidgetAttribute.WA_QuitOnClose) is False

    app_logic_handler._return_from_elevated_mode()

    assert window.isVisible() is True
    assert window.testAttribute(Qt.WidgetAttribute.WA_QuitOnClose) is True
    window.close()


def test_relaunch_as_admin_does_not_time_out_after_the_elevated_instance_started(
    app_logic_handler, mocker
):
    error = mocker.patch("app.application_logic_handler.show_error_message")
    mocker.patch(
        "app.application_logic_handler.time.monotonic",
        side_effect=[0, 10_000],
    )
    process = _FakeRelaunchProcess()
    callbacks, launch = _relaunch_once(app_logic_handler, mocker, process)
    ack_path = _ack_path_from(launch)

    with open(ack_path, "w", encoding="ascii") as stream:
        stream.write(str(process.pid))
    callbacks[0]()

    # The first poll consumed the acknowledgement and skipped the deadline.
    assert len(callbacks) == 2
    callbacks[1]()

    assert process.terminated is False
    error.assert_not_called()


def test_relaunch_as_admin_reports_cancelled_authorization(
    app_logic_handler, mocker
):
    error = mocker.patch("app.application_logic_handler.show_error_message")
    process = _FakeRelaunchProcess(exit_code=126)
    callbacks, _launch = _relaunch_once(app_logic_handler, mocker, process)

    callbacks[0]()

    assert error.call_args.args[2] == (
        "Administrator authorization was cancelled or denied."
    )
    app_logic_handler.main_window.close.assert_not_called()


def test_relaunch_as_admin_ignores_a_clean_exit_without_acknowledgement(
    app_logic_handler, mocker
):
    error = mocker.patch("app.application_logic_handler.show_error_message")
    process = _FakeRelaunchProcess(exit_code=0)
    callbacks, _launch = _relaunch_once(app_logic_handler, mocker, process)

    callbacks[0]()

    error.assert_not_called()
    app_logic_handler.main_window.close.assert_not_called()


def test_relaunch_as_admin_reports_a_crashed_instance_with_its_log(
    app_logic_handler, mocker, tmp_path
):
    log_path = tmp_path / "relaunch.log"
    log_path.write_text(
        "qt.qpa.plugin: could not load the Qt platform plugin",
        encoding="utf-8",
    )
    mocker.patch(
        "app.application_logic_handler.RELAUNCH_LOG_PATH", str(log_path)
    )
    error = mocker.patch("app.application_logic_handler.show_error_message")
    process = _FakeRelaunchProcess(exit_code=1)
    callbacks, _launch = _relaunch_once(app_logic_handler, mocker, process)

    callbacks[0]()

    message = error.call_args.args[2]
    assert "exit code 1" in message
    assert "could not load the Qt platform plugin" in message
    app_logic_handler.main_window.close.assert_not_called()


def test_relaunch_as_admin_terminates_a_launcher_that_never_answers(
    app_logic_handler, mocker
):
    error = mocker.patch("app.application_logic_handler.show_error_message")
    mocker.patch(
        "app.application_logic_handler.time.monotonic",
        side_effect=[0, 10_000],
    )
    process = _FakeRelaunchProcess()
    callbacks, _launch = _relaunch_once(app_logic_handler, mocker, process)

    callbacks[0]()

    assert process.terminated is True
    assert error.call_args.args[2] == (
        "Timed out waiting for the elevated QuickFile to start."
    )
    app_logic_handler.main_window.close.assert_not_called()


def test_relaunch_as_admin_closes_immediately_when_no_ack_is_possible(
    app_logic_handler, mocker
):
    mocker.patch("app.application_logic_handler.uses_startup_ack", return_value=False)
    timer = mocker.patch("app.application_logic_handler.QTimer.singleShot")
    _callbacks, launch = _relaunch_once(app_logic_handler, mocker, None)

    timer.assert_not_called()
    assert launch.call_args.kwargs["extra_args"] == []
    app_logic_handler.main_window.close.assert_called_once_with()


def test_relaunch_as_admin_skips_the_prompt_when_already_elevated(
    app_logic_handler, mocker
):
    mocker.patch("app.application_logic_handler.is_elevated", return_value=True)
    question = mocker.patch("app.application_logic_handler.QMessageBox.question")
    info = mocker.patch("app.application_logic_handler.show_info_message")
    launch = mocker.patch("app.application_logic_handler.launch_with_privileges")

    app_logic_handler.relaunch_as_admin()

    question.assert_not_called()
    launch.assert_not_called()
    assert info.call_args.args[2] == (
        "QuickFile is already running with administrator rights."
    )


def test_relaunch_as_admin_waits_for_running_tasks(app_logic_handler, mocker):
    app_logic_handler.task_queue_manager.active_tasks = {"task": MagicMock()}
    mocker.patch("app.application_logic_handler.is_elevated", return_value=False)
    question = mocker.patch("app.application_logic_handler.QMessageBox.question")
    info = mocker.patch("app.application_logic_handler.show_info_message")
    launch = mocker.patch("app.application_logic_handler.launch_with_privileges")

    app_logic_handler.relaunch_as_admin()

    question.assert_not_called()
    launch.assert_not_called()
    assert info.call_args.args[2] == (
        "Wait for running tasks to finish before relaunching."
    )


def test_relaunch_as_admin_reports_a_missing_pkexec(app_logic_handler, mocker):
    from PyQt6.QtWidgets import QMessageBox
    from app.admin_relaunch import AdminRelaunchError

    mocker.patch("app.application_logic_handler.is_elevated", return_value=False)
    mocker.patch(
        "app.application_logic_handler.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    mocker.patch(
        "app.application_logic_handler.launch_with_privileges",
        side_effect=AdminRelaunchError("pkexec-not-found"),
    )
    error = mocker.patch("app.application_logic_handler.show_error_message")

    app_logic_handler.relaunch_as_admin()

    assert error.call_args.args[2] == (
        "The 'pkexec' program was not found. Install polkit or start QuickFile "
        "with administrator rights manually."
    )
    app_logic_handler.main_window.close.assert_not_called()


def test_relaunch_as_admin_reports_the_failure_detail(app_logic_handler, mocker):
    from PyQt6.QtWidgets import QMessageBox
    from app.admin_relaunch import AdminRelaunchError

    mocker.patch("app.application_logic_handler.is_elevated", return_value=False)
    mocker.patch(
        "app.application_logic_handler.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    mocker.patch(
        "app.application_logic_handler.launch_with_privileges",
        side_effect=AdminRelaunchError("launch-failed", "permission denied"),
    )
    error = mocker.patch("app.application_logic_handler.show_error_message")

    app_logic_handler.relaunch_as_admin()

    assert error.call_args.args[2] == (
        "Could not start QuickFile with administrator rights: permission denied"
    )


def test_check_for_updates_delegates_to_the_dialog_handler(app_logic_handler):
    app_logic_handler.check_for_updates()

    app_logic_handler.dialog_handler.check_for_updates.assert_called_once_with()


@patch('app.application_logic_handler.show_info_message')
def test_remote_create_rename_delete_delegate_to_the_dialog_handler(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub/old.txt"
    ]
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/pub/old.txt"
    )

    app_logic_handler.create_new_file("ftp://Work/pub")
    app_logic_handler.create_new_directory("ftp://Work/pub")
    app_logic_handler.rename_selected_item()
    app_logic_handler.delete_selected_item()

    app_logic_handler.dialog_handler.create_new_file.assert_called_once_with(
        "ftp://Work/pub"
    )
    app_logic_handler.dialog_handler.create_new_directory.assert_called_once_with(
        "ftp://Work/pub"
    )
    app_logic_handler.dialog_handler.rename_selected_item.assert_called_once_with()
    app_logic_handler.dialog_handler.delete_selected_item.assert_called_once_with()
    mock_show_info.assert_not_called()


@patch('app.application_logic_handler.show_info_message')
def test_remote_move_delegates_to_the_dialog_handler(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub/old.txt"
    ]
    app_logic_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "/tmp"
    )

    app_logic_handler.move_selected_item()

    app_logic_handler.dialog_handler.move_selected_item.assert_called_once_with()
    mock_show_info.assert_not_called()


@patch('app.application_logic_handler.show_info_message')
def test_manage_saved_passwords_delegates_to_the_dialog_handler(
    mock_show_info, app_logic_handler
):
    app_logic_handler.manage_saved_passwords()

    app_logic_handler.dialog_handler.manage_saved_passwords.assert_called_once_with()
    mock_show_info.assert_not_called()


@patch('app.application_logic_handler.show_info_message')
def test_manage_ssh_host_keys_delegates_to_the_dialog_handler(
    mock_show_info, app_logic_handler
):
    app_logic_handler.manage_ssh_host_keys()

    app_logic_handler.dialog_handler.manage_ssh_host_keys.assert_called_once_with()
    mock_show_info.assert_not_called()


@patch('app.application_logic_handler.show_info_message')
def test_manage_ftps_certificates_delegates_to_the_dialog_handler(
    mock_show_info, app_logic_handler
):
    app_logic_handler.manage_ftps_certificates()

    app_logic_handler.dialog_handler.manage_ftps_certificates.assert_called_once_with()
    mock_show_info.assert_not_called()


def test_f3_on_a_remote_file_uses_the_remote_viewer(app_logic_handler):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/pub/readme.txt"
    )

    app_logic_handler._handle_f3_key()

    app_logic_handler.dialog_handler.show_file_viewer_dialog.assert_called_once()


def test_f4_on_a_remote_file_uses_the_remote_editor(app_logic_handler):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/pub/readme.txt"
    )

    app_logic_handler._handle_f4_key()

    app_logic_handler.dialog_handler.show_file_editor_dialog.assert_called_once()


def test_system_default_open_sends_a_remote_file_to_the_viewer(app_logic_handler):
    app_logic_handler.open_file_with_system_default(
        "ftp://Work/pub/readme.txt"
    )

    app_logic_handler.dialog_handler.open_remote_file.assert_called_once_with(
        "ftp://Work/pub/readme.txt", edit=False
    )


@patch("app.application_logic_handler.show_info_message")
def test_change_permissions_on_a_remote_path_uses_the_remote_dialog(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/pub/script.sh"
    )

    app_logic_handler.change_permissions()

    app_logic_handler.dialog_handler.set_remote_permissions.assert_called_once_with(
        "ftp://Work/pub/script.sh"
    )
    mock_show_info.assert_not_called()


@patch("app.application_logic_handler.show_info_message")
def test_change_permissions_on_a_local_path_is_rejected(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "/tmp/script.sh"
    )

    app_logic_handler.set_permissions()

    app_logic_handler.dialog_handler.set_remote_permissions.assert_not_called()
    mock_show_info.assert_called_once()


@patch("app.application_logic_handler.show_info_message")
def test_change_permissions_without_a_selection_is_reported(
    mock_show_info, app_logic_handler, mocker
):
    error = mocker.patch("app.application_logic_handler.show_error_message")
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        None
    )

    app_logic_handler.change_permissions()

    app_logic_handler.dialog_handler.set_remote_permissions.assert_not_called()
    mock_show_info.assert_not_called()
    error.assert_called_once()
    assert "No file or folder selected" in error.call_args.args[2]


def test_show_properties_for_a_remote_path_delegates(app_logic_handler):
    app_logic_handler.show_properties_dialog()

    app_logic_handler.dialog_handler.show_properties_dialog.assert_called_once_with(
        False, None
    )


@patch("app.application_logic_handler.show_info_message")
def test_change_owner_on_a_remote_path_uses_the_remote_dialog(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/pub/script.sh"
    )

    app_logic_handler.change_owner()

    app_logic_handler.dialog_handler.set_remote_ownership.assert_called_once_with(
        "ftp://Work/pub/script.sh"
    )
    plugin_manager = app_logic_handler.task_queue_manager.plugin_manager
    plugin_manager.get_attribute_editor_plugin.assert_not_called()
    mock_show_info.assert_not_called()


@patch("app.application_logic_handler.show_info_message")
def test_change_owner_keeps_blocking_remote_panels_for_local_paths(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "/tmp/script.sh"
    )
    app_logic_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub"
    ]
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = (
        "ftp://Work/pub"
    )

    app_logic_handler.change_owner()

    plugin_manager = app_logic_handler.task_queue_manager.plugin_manager
    plugin_manager.get_attribute_editor_plugin.assert_not_called()
    app_logic_handler.dialog_handler.set_remote_ownership.assert_not_called()
    mock_show_info.assert_called_once()


@patch("app.application_logic_handler.show_info_message")
def test_calculate_checksum_delegates_for_remote_paths(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub/hello.txt"
    ]
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = (
        "ftp://Work/pub"
    )

    app_logic_handler.calculate_checksum()

    app_logic_handler.dialog_handler.calculate_checksum.assert_called_once_with()
    mock_show_info.assert_not_called()


def test_completed_remote_checksum_shows_the_results(app_logic_handler):
    task = Task(
        TaskType.REMOTE_OPERATION,
        ["ftp://Work/pub/hello.txt"],
        options={"action": "calculate_checksum", "show_in_dialog": False},
    )
    task.result = {
        "action": "calculate_checksum",
        "results": {
            "ftp://Work/pub/hello.txt": {"md5": "abc"},
        },
    }
    task.set_status(TaskStatus.FINISHED)

    app_logic_handler._on_task_completed(task)

    app_logic_handler.dialog_handler.show_checksum_results.assert_called_once_with(
        ["ftp://Work/pub/hello.txt"], task.result, False
    )


def test_unfinished_remote_checksum_does_not_show_results(app_logic_handler):
    task = Task(
        TaskType.REMOTE_OPERATION,
        ["ftp://Work/pub/hello.txt"],
        options={"action": "calculate_checksum"},
    )
    task.result = {"action": "calculate_checksum", "results": {}}
    task.set_status(TaskStatus.ERROR)

    app_logic_handler._on_task_completed(task)

    app_logic_handler.dialog_handler.show_checksum_results.assert_not_called()


def test_completed_local_checksum_saves_the_result_file(
    app_logic_handler, tmp_path
):
    source = tmp_path / "report.txt"
    source.write_text("data", encoding="utf-8")
    task = Task(
        TaskType.CHECKSUM,
        [str(source)],
        options={"save_to_file": True},
    )
    task.result = {"sha256": "abc123"}
    task.set_status(TaskStatus.FINISHED)

    app_logic_handler._on_task_completed(task)

    assert (tmp_path / "report.txt.checksum").read_text(
        encoding="utf-8"
    ) == "abc123  report.txt\n"


def test_completed_local_checksum_without_save_option_writes_nothing(
    app_logic_handler, tmp_path
):
    source = tmp_path / "report.txt"
    source.write_text("data", encoding="utf-8")
    task = Task(
        TaskType.CHECKSUM,
        [str(source)],
        options={"save_to_file": False},
    )
    task.result = {"sha256": "abc123"}
    task.set_status(TaskStatus.FINISHED)

    app_logic_handler._on_task_completed(task)

    assert not (tmp_path / "report.txt.checksum").exists()


def test_completed_local_checksum_reports_a_save_error(
    app_logic_handler, tmp_path, mocker
):
    source = tmp_path / "report.txt"
    source.write_text("data", encoding="utf-8")
    (tmp_path / "report.txt.checksum").mkdir()
    show_error = mocker.patch(
        "app.application_logic_handler.show_error_message"
    )
    task = Task(
        TaskType.CHECKSUM,
        [str(source)],
        options={"save_to_file": True},
    )
    task.result = {"sha256": "abc123"}
    task.set_status(TaskStatus.FINISHED)

    app_logic_handler._on_task_completed(task)

    show_error.assert_called_once()
    _notification_manager, title, message = show_error.call_args.args
    assert title == "Could not save checksum file"
    assert str(source) in message


def test_completed_local_checksum_never_writes_a_remote_address(
    app_logic_handler, mocker
):
    writer = mocker.patch(
        "app.application_logic_handler.write_local_checksum"
    )
    task = Task(
        TaskType.CHECKSUM,
        ["ftp://Work/pub/hello.txt"],
        options={"save_to_file": True},
    )
    task.result = {"sha256": "abc123"}
    task.set_status(TaskStatus.FINISHED)

    app_logic_handler._on_task_completed(task)

    writer.assert_not_called()


@patch('app.application_logic_handler.show_info_message')
def test_remote_file_search_is_not_blocked(mock_show_info, app_logic_handler):
    app_logic_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub/file.txt"
    ]
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = (
        "ftp://Work/pub"
    )

    app_logic_handler.start_file_search()

    app_logic_handler.dialog_handler.start_search.assert_called_once_with()
    mock_show_info.assert_not_called()


@patch("app.application_logic_handler.show_info_message")
def test_share_selected_item_on_a_remote_path_uses_the_share_dialog(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "gdrive://Work/pub/script.sh"
    )

    app_logic_handler.share_selected_item()

    app_logic_handler.dialog_handler.set_remote_sharing.assert_called_once_with(
        "gdrive://Work/pub/script.sh"
    )
    mock_show_info.assert_not_called()


@patch("app.application_logic_handler.show_info_message")
def test_share_selected_item_on_a_local_path_is_rejected(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "/tmp/script.sh"
    )

    app_logic_handler.share_selected_item()

    app_logic_handler.dialog_handler.set_remote_sharing.assert_not_called()
    mock_show_info.assert_called_once()


@patch("app.application_logic_handler.show_info_message")
def test_share_selected_item_without_a_selection_is_reported(
    mock_show_info, app_logic_handler, mocker
):
    error = mocker.patch(
        "app.application_logic_handler.show_error_message"
    )
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        None
    )

    app_logic_handler.share_selected_item()

    app_logic_handler.dialog_handler.set_remote_sharing.assert_not_called()
    mock_show_info.assert_not_called()
    error.assert_called_once()
    assert "No file or folder selected" in error.call_args.args[2]


@patch("app.application_logic_handler.show_info_message")
def test_open_remote_trash_uses_selected_remote_path(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "gdrive://Work/docs/report.txt"
    )

    app_logic_handler.open_remote_trash()

    app_logic_handler.dialog_handler.set_remote_trash.assert_called_once_with(
        "gdrive://Work/docs/report.txt"
    )
    mock_show_info.assert_not_called()


@patch("app.application_logic_handler.show_info_message")
def test_open_remote_trash_falls_back_to_the_active_remote_path(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        None
    )
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = (
        "gdrive://Work/"
    )

    app_logic_handler.open_remote_trash()

    app_logic_handler.dialog_handler.set_remote_trash.assert_called_once_with(
        "gdrive://Work/"
    )
    mock_show_info.assert_not_called()


@patch("app.application_logic_handler.show_info_message")
def test_open_remote_trash_rejects_local_paths(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "/tmp/report.txt"
    )
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = (
        "/tmp"
    )

    app_logic_handler.open_remote_trash()

    app_logic_handler.dialog_handler.set_remote_trash.assert_not_called()
    mock_show_info.assert_called_once()
    assert "Trash" == mock_show_info.call_args.args[1]
    assert "remote" in mock_show_info.call_args.args[2].casefold()


@patch("app.application_logic_handler.show_info_message")
def test_open_remote_versions_uses_selected_remote_path(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "gdrive://Work/docs/report.txt"
    )

    app_logic_handler.open_remote_versions()

    app_logic_handler.dialog_handler.set_remote_versions.assert_called_once_with(
        "gdrive://Work/docs/report.txt"
    )
    mock_show_info.assert_not_called()


@patch("app.application_logic_handler.show_info_message")
def test_open_remote_versions_falls_back_to_the_active_remote_path(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        None
    )
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = (
        "gdrive://Work/"
    )

    app_logic_handler.open_remote_versions()

    app_logic_handler.dialog_handler.set_remote_versions.assert_called_once_with(
        "gdrive://Work/"
    )
    mock_show_info.assert_not_called()


@patch("app.application_logic_handler.show_info_message")
def test_open_remote_versions_rejects_local_paths(
    mock_show_info, app_logic_handler
):
    app_logic_handler.ui_state_provider.get_current_selected_path.return_value = (
        "/tmp/report.txt"
    )
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = (
        "/tmp"
    )

    app_logic_handler.open_remote_versions()

    app_logic_handler.dialog_handler.set_remote_versions.assert_not_called()
    mock_show_info.assert_called_once()
    assert "Version History" == mock_show_info.call_args.args[1]
    assert "remote" in mock_show_info.call_args.args[2].casefold()


@patch('app.application_logic_handler.show_info_message')
def test_remote_panels_can_be_synchronized(mock_show_info, app_logic_handler):
    app_logic_handler.ui_state_provider.get_selected_paths.return_value = []
    app_logic_handler.ui_state_provider.get_active_panel_path.return_value = (
        "ftp://Work/left"
    )
    app_logic_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "ftp://Work/right"
    )

    app_logic_handler.synchronize_directories()

    app_logic_handler.dialog_handler.synchronize_directories.assert_called_once_with()
    mock_show_info.assert_not_called()
