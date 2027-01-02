# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import pytest
from unittest.mock import MagicMock, patch
from PyQt6.QtWidgets import QDialog, QMessageBox
from app.dialog_handler import DialogHandler
from app.enums import TaskType
from app.plugin_system.api import Capability, RemoteEntry

@pytest.fixture
def mock_dependencies(mocker):
    """Fixture to create all necessary mocks for DialogHandler."""
    mocks = {
        "main_window": MagicMock(),
        "file_manager": MagicMock(),
        "file_comparator": MagicMock(),
        "favorites_manager": MagicMock(),
        "directory_synchronizer": MagicMock(),
        "ui_state_provider": MagicMock(),
        "settings_manager": MagicMock(),
        "background_task_manager": MagicMock(),
        "task_queue_manager": MagicMock(),
        "theme_manager": MagicMock(),
    }
    # Mock the translation manager to avoid issues with translations in tests
    mocker.patch('app.dialog_handler.translation_manager.translate', side_effect=lambda _, s: s)
    return mocks

@pytest.fixture
def dialog_handler(mock_dependencies):
    """Fixture to create a DialogHandler instance with mocked dependencies."""
    return DialogHandler(**mock_dependencies)

def test_create_new_file_confirmed(dialog_handler, mocker):
    """Test creating a new file when the user confirms the dialog."""
    # Arrange
    mock_qinput = mocker.patch('app.dialog_handler.QInputDialog.getText', return_value=("new_file.txt", True))
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "/fake/path"
    
    # Act
    dialog_handler.create_new_file()
    
    # Assert
    mock_qinput.assert_called_once()
    dialog_handler.file_manager.create_file.assert_called_once_with("/fake/path", "new_file.txt")
    dialog_handler.ui_state_provider.folder_browser.refresh_all_views.assert_called_once()

def test_create_new_file_cancelled(dialog_handler, mocker):
    """Test that no file is created when the user cancels the dialog."""
    # Arrange
    mocker.patch('app.dialog_handler.QInputDialog.getText', return_value=("", False))
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "/fake/path"
    
    # Act
    dialog_handler.create_new_file()
    
    # Assert
    dialog_handler.file_manager.create_file.assert_not_called()

def test_create_new_file_with_empty_name(dialog_handler, mocker):
    """Test that no file is created when the user provides an empty name."""
    # Arrange
    mocker.patch('app.dialog_handler.QInputDialog.getText', return_value=("", True))
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "/fake/path"
    
    # Act
    dialog_handler.create_new_file()
    
    # Assert
    # The call to create_file should not happen if the name is empty, this is handled by the if statement.
    dialog_handler.file_manager.create_file.assert_not_called()

def test_create_new_directory_confirmed(dialog_handler, mocker):
    """Test creating a new directory when the user confirms the dialog."""
    # Arrange
    mocker.patch('app.dialog_handler.QInputDialog.getText', return_value=("new_dir", True))
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "/fake/path"
    
    # Act
    dialog_handler.create_new_directory()
    
    # Assert
    dialog_handler.file_manager.create_directory.assert_called_once_with("/fake/path", "new_dir")
    dialog_handler.ui_state_provider.folder_browser.refresh_all_views.assert_called_once()

def test_rename_selected_item_confirmed(dialog_handler, mocker):
    """Test renaming an item when the user confirms the dialog."""
    # Arrange
    mocker.patch('app.dialog_handler.QInputDialog.getText', return_value=("new_name", True))
    dialog_handler.ui_state_provider.get_current_selected_path.return_value = "/fake/path/old_name"
    
    # Act
    dialog_handler.rename_selected_item()
    
    # Assert
    dialog_handler.file_manager.rename_item.assert_called_once_with("/fake/path/old_name", "new_name")
    dialog_handler.ui_state_provider.folder_browser.refresh_all_views.assert_called_once()

def test_rename_selected_item_no_selection(dialog_handler, mocker):
    """Test that rename does nothing if no item is selected."""
    # Arrange
    dialog_handler.ui_state_provider.get_current_selected_path.return_value = None
    mock_qinput = mocker.patch('app.dialog_handler.QInputDialog.getText')
    
    # Act & Assert
    with pytest.raises(ValueError):
        dialog_handler.rename_selected_item()
    
    mock_qinput.assert_not_called()
    dialog_handler.file_manager.rename_item.assert_not_called()

@patch('app.dialog_handler.get_file_properties')
@patch('app.dialog_handler.PropertiesDialog')
def test_show_properties_dialog_successfully(MockPropertiesDialog, mock_get_properties, dialog_handler):
    """Test showing the properties dialog for a selected file."""
    # Arrange
    fake_path = "/fake/path/file.txt"
    fake_properties = {"name": "file.txt", "size": 1024}
    dialog_handler.ui_state_provider.get_current_selected_path.return_value = fake_path
    mock_get_properties.return_value = fake_properties
    
    # Act
    dialog_handler.show_properties_dialog()
    
    # Assert
    mock_get_properties.assert_called_once_with(fake_path)
    MockPropertiesDialog.assert_called_once_with(fake_properties, dialog_handler.main_window)
    MockPropertiesDialog.return_value.exec.assert_called_once()

def test_show_properties_dialog_no_selection(dialog_handler):
    """Test that showing properties raises an error if no file is selected."""
    # Arrange
    dialog_handler.ui_state_provider.get_current_selected_path.return_value = None
    
    # Act & Assert
    with pytest.raises(ValueError, match="No file or folder selected"):
        dialog_handler.show_properties_dialog()

def test_copy_selected_item_dialog_accepted(dialog_handler, mocker):
    """Test that copy_selected_item correctly opens the CopyDialog."""
    # Arrange
    mock_copy_dialog = mocker.patch('app.dialog_handler.CopyDialog')
    mock_dialog_instance = mock_copy_dialog.return_value
    mock_dialog_instance.exec.return_value = QDialog.DialogCode.Accepted
    
    dialog_handler.ui_state_provider.get_selected_paths.return_value = ["/fake/source1", "/fake/source2"]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = "/fake/dest"
    
    # Act
    dialog_handler.copy_selected_item()
    
    # Assert
    mock_copy_dialog.assert_called_once_with(
        dialog_handler.main_window,
        ["/fake/source1", "/fake/source2"],
        "/fake/dest",
        dialog_handler.task_queue_manager,
        dialog_handler.background_task_manager,
        dialog_handler.theme_manager
    )
    # We don't check add_task here because it's handled inside CopyDialog, which is mocked.

def test_move_selected_item_dialog_accepted(dialog_handler, mocker):
    """Test that move_selected_item correctly opens the MoveDialog."""
    # Arrange
    mock_move_dialog = mocker.patch('app.dialog_handler.MoveDialog')
    mock_dialog_instance = mock_move_dialog.return_value
    mock_dialog_instance.exec.return_value = QDialog.DialogCode.Accepted
    
    dialog_handler.ui_state_provider.get_selected_paths.return_value = ["/fake/source1"]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = "/fake/dest"
    
    # Act
    dialog_handler.move_selected_item()
    
    # Assert
    mock_move_dialog.assert_called_once_with(
        dialog_handler.main_window,
        ["/fake/source1"],
        "/fake/dest",
        dialog_handler.task_queue_manager,
        dialog_handler.background_task_manager,
        dialog_handler.theme_manager
    )

def test_delete_selected_item_dialog_accepted(dialog_handler, mocker):
    """Test that delete_selected_item correctly opens the DeleteDialog."""
    # Arrange
    mock_delete_dialog = mocker.patch('app.dialog_handler.DeleteDialog')
    mock_dialog_instance = mock_delete_dialog.return_value
    
    dialog_handler.ui_state_provider.get_selected_paths.return_value = ["/fake/source1"]
    
    # Act
    dialog_handler.delete_selected_item()
    
    # Assert
    mock_delete_dialog.assert_called_once_with(
        dialog_handler.main_window,
        ["/fake/source1"],
        dialog_handler.task_queue_manager,
        dialog_handler.background_task_manager,
        dialog_handler.theme_manager
    )
    mock_dialog_instance.exec.assert_called_once()


def test_check_for_updates_uses_the_running_version(dialog_handler, mocker):
    from __version__ import __version__

    check = mocker.patch("app.dialog_handler.check_for_updates_interactive")
    dialog_handler.settings_manager.get_setting.return_value = "beta"

    dialog_handler.check_for_updates()

    check.assert_called_once_with(
        dialog_handler.main_window, __version__, channel="beta"
    )
    dialog_handler.settings_manager.get_setting.assert_called_once_with(
        "update_channel", "stable"
    )


def _accept_remote_transfer_dialog(mocker):
    dialog_class = mocker.patch("app.dialog_handler.RemoteTransferDialog")
    instance = dialog_class.return_value
    instance.exec.return_value = QDialog.DialogCode.Accepted
    instance.result.return_value = QDialog.DialogCode.Accepted
    instance.task = None
    instance.get_options.return_value = {"direction": "download"}
    instance.action_name = "remote_download"
    return dialog_class, instance


def test_copy_from_a_remote_panel_queues_a_download(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/hello.txt"
    ]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = "/tmp"
    dialog_handler.main_window.folder_browser.active_panel_widget.file_view.ensure_session.return_value = True
    dialog_class, _instance = _accept_remote_transfer_dialog(mocker)

    dialog_handler.copy_selected_item()

    dialog_class.assert_called_once()
    assert dialog_class.call_args.args[-1] == "download"
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_TRANSFER
    assert task.source_paths == ["ftp://Work/hello.txt"]
    assert task.destination_path == "/tmp"


def test_copy_to_a_remote_panel_checks_the_destination_session(
    dialog_handler, mocker
):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = ["/tmp/file"]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = "ftp://Work/"
    view = dialog_handler.main_window.folder_browser.get_inactive_panel_widget.return_value.file_view
    view.ensure_session.return_value = True
    dialog_class, instance = _accept_remote_transfer_dialog(mocker)
    instance.get_options.return_value = {"direction": "upload"}
    instance.action_name = "remote_upload"

    dialog_handler.copy_selected_item()

    view.ensure_session.assert_called_once_with()
    assert dialog_class.call_args.args[-1] == "upload"
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_TRANSFER
    assert task.destination_path == "ftp://Work/"


def test_copy_to_a_remote_panel_stops_when_the_password_is_cancelled(
    dialog_handler, mocker
):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = ["/tmp/file"]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = "ftp://Work/"
    view = dialog_handler.main_window.folder_browser.get_inactive_panel_widget.return_value.file_view
    view.ensure_session.return_value = False
    dialog_class, _instance = _accept_remote_transfer_dialog(mocker)

    dialog_handler.copy_selected_item()

    dialog_class.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_create_remote_directory_queues_an_operation(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "ftp://Work/docs"
    dialog_handler.main_window.folder_browser.active_panel_widget.file_view.ensure_session.return_value = True
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("new folder", True),
    )

    dialog_handler.create_new_directory()

    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == ["ftp://Work/docs/new folder"]
    assert task.options == {"action": "create_directory"}


def test_remote_directory_name_with_separator_is_rejected(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "ftp://Work/docs"
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("bad/name", True),
    )

    dialog_handler.create_new_directory()

    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_create_remote_file_queues_an_operation(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "ftp://Work/docs"
    dialog_handler.main_window.folder_browser.active_panel_widget.file_view.ensure_session.return_value = True
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("  notes.txt  ", True),
    )

    dialog_handler.create_new_file()

    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == ["ftp://Work/docs/notes.txt"]
    assert task.options == {"action": "create_file"}


def test_remote_file_name_with_separator_is_rejected(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "ftp://Work/docs"
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("bad/name", True),
    )

    dialog_handler.create_new_file()

    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_cancelled_remote_file_dialog_queues_nothing(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "ftp://Work/docs"
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("notes.txt", False),
    )

    dialog_handler.create_new_file()

    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_remote_create_file_stops_when_the_session_is_cancelled(
    dialog_handler, mocker
):
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "ftp://Work/docs"
    dialog_handler.main_window.folder_browser.active_panel_widget.file_view.ensure_session.return_value = False
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("notes.txt", True),
    )

    dialog_handler.create_new_file()

    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_create_remote_symlink_queues_an_operation(dialog_handler, mocker):
    dialog_handler.main_window.folder_browser.active_panel_widget.file_view.ensure_session.return_value = True
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("alias.txt", True),
    )

    dialog_handler.create_remote_symlink(
        "ftp://Work/docs/hello.txt", "ftp://Work/links"
    )

    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == ["ftp://Work/links/alias.txt"]
    assert task.destination_path == "ftp://Work/docs/hello.txt"
    assert task.options == {"action": "create_symlink"}


def test_create_remote_symlink_rejects_a_mixed_location(dialog_handler, mocker):
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    dialog_handler.create_remote_symlink("ftp://Work/hello.txt", "/tmp")

    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_create_remote_symlink_rejects_another_connection(dialog_handler, mocker):
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    dialog_handler.create_remote_symlink(
        "ftp://Work/hello.txt", "ftp://Other/links"
    )

    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_create_remote_symlink_rejects_an_invalid_name(dialog_handler, mocker):
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("bad/name", True),
    )

    dialog_handler.create_remote_symlink(
        "ftp://Work/hello.txt", "ftp://Work/links"
    )

    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_create_remote_symlink_rejects_the_target_name(dialog_handler, mocker):
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("link", True),
    )

    dialog_handler.create_remote_symlink(
        "ftp://Work/docs/link", "ftp://Work/docs"
    )

    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_rename_remote_item_queues_an_operation(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/docs/old.txt"
    )
    dialog_handler.main_window.folder_browser.active_panel_widget.file_view.ensure_session.return_value = True
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("new.txt", True),
    )

    dialog_handler.rename_selected_item()

    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == ["ftp://Work/docs/old.txt"]
    assert task.destination_path == "ftp://Work/docs/new.txt"
    assert task.options == {"action": "rename"}


def test_delete_remote_items_asks_for_confirmation(dialog_handler, mocker):
    paths = ["ftp://Work/docs/a.txt", "ftp://Work/docs/sub"]
    dialog_handler.ui_state_provider.get_selected_paths.return_value = paths
    dialog_handler.main_window.folder_browser.active_panel_widget.file_view.ensure_session.return_value = True
    question = mocker.patch(
        "app.dialog_handler.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )

    dialog_handler.delete_selected_item()

    question.assert_called_once()
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == paths
    assert task.options == {"action": "delete"}
    dialog_handler.main_window.folder_browser.clear_selection.assert_called_once()


def test_delete_remote_items_can_be_cancelled(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/docs/a.txt"
    ]
    mocker.patch(
        "app.dialog_handler.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    )

    dialog_handler.delete_selected_item()

    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_remote_operation_stops_when_the_password_is_cancelled(
    dialog_handler, mocker
):
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "ftp://Work/docs"
    dialog_handler.main_window.folder_browser.active_panel_widget.file_view.ensure_session.return_value = False
    mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("new", True),
    )

    dialog_handler.create_new_directory()

    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_move_from_a_remote_panel_queues_a_download(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/hello.txt"
    ]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = "/tmp"
    dialog_handler.main_window.folder_browser.active_panel_widget.file_view.ensure_session.return_value = True
    dialog_class, _instance = _accept_remote_transfer_dialog(mocker)
    _instance.get_options.return_value = {"direction": "download", "move": True}

    dialog_handler.move_selected_item()

    dialog_class.assert_called_once()
    assert dialog_class.call_args.args[-1] == "download"
    assert dialog_class.call_args.kwargs["move"] is True
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_TRANSFER
    assert task.source_paths == ["ftp://Work/hello.txt"]
    assert task.destination_path == "/tmp"
    assert task.options["move"] is True


def test_move_to_a_remote_panel_checks_the_destination_session(
    dialog_handler, mocker
):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = ["/tmp/file"]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = "ftp://Work/"
    view = dialog_handler.main_window.folder_browser.get_inactive_panel_widget.return_value.file_view
    view.ensure_session.return_value = True
    dialog_class, instance = _accept_remote_transfer_dialog(mocker)
    instance.get_options.return_value = {"direction": "upload", "move": True}
    instance.action_name = "remote_move"

    dialog_handler.move_selected_item()

    view.ensure_session.assert_called_once_with()
    assert dialog_class.call_args.args[-1] == "upload"
    assert dialog_class.call_args.kwargs["move"] is True
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.destination_path == "ftp://Work/"
    assert task.options["move"] is True


def test_move_rejects_a_mixed_selection(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "/tmp/file",
        "ftp://Work/file",
    ]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = "/tmp"
    info = mocker.patch("app.dialog_handler.QMessageBox.information")
    dialog_class, _instance = _accept_remote_transfer_dialog(mocker)

    dialog_handler.move_selected_item()

    info.assert_called_once()
    dialog_class.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_remote_copy_between_two_remote_panels_checks_both_sessions(
    dialog_handler, mocker
):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/hello.txt"
    ]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "ftp://Other/"
    )
    browser = dialog_handler.main_window.folder_browser
    source_view = browser.active_panel_widget.file_view
    destination_view = (
        browser.get_inactive_panel_widget.return_value.file_view
    )
    source_view.ensure_session.return_value = True
    destination_view.ensure_session.return_value = True
    dialog_class, instance = _accept_remote_transfer_dialog(mocker)
    instance.get_options.return_value = {"direction": "remote"}
    instance.action_name = "remote_copy"

    dialog_handler.copy_selected_item()

    source_view.ensure_session.assert_called_once_with()
    destination_view.ensure_session.assert_called_once_with()
    assert dialog_class.call_args.args[-1] == "remote"
    assert dialog_class.call_args.kwargs.get("move") is False
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_TRANSFER
    assert task.source_paths == ["ftp://Work/hello.txt"]
    assert task.destination_path == "ftp://Other/"
    assert task.options["direction"] == "remote"


def test_remote_move_between_two_remote_panels_queues_a_remote_move(
    dialog_handler, mocker
):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/hello.txt"
    ]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "ftp://Other/"
    )
    browser = dialog_handler.main_window.folder_browser
    browser.active_panel_widget.file_view.ensure_session.return_value = True
    (
        browser.get_inactive_panel_widget.return_value.file_view
        .ensure_session.return_value
    ) = True
    dialog_class, instance = _accept_remote_transfer_dialog(mocker)
    instance.get_options.return_value = {"direction": "remote", "move": True}
    instance.action_name = "remote_move"

    dialog_handler.move_selected_item()

    assert dialog_class.call_args.args[-1] == "remote"
    assert dialog_class.call_args.kwargs["move"] is True
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_TRANSFER
    assert task.options["move"] is True


def test_remote_copy_stops_when_the_source_session_is_cancelled(
    dialog_handler, mocker
):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/hello.txt"
    ]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "ftp://Other/"
    )
    browser = dialog_handler.main_window.folder_browser
    browser.active_panel_widget.file_view.ensure_session.return_value = False
    browser.get_inactive_panel_widget.return_value.file_view.ensure_session.return_value = (
        True
    )
    dialog_class, _instance = _accept_remote_transfer_dialog(mocker)

    dialog_handler.copy_selected_item()

    dialog_class.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_remote_copy_stops_when_the_destination_session_is_cancelled(
    dialog_handler, mocker
):
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/hello.txt"
    ]
    dialog_handler.ui_state_provider.get_inactive_panel_path.return_value = (
        "ftp://Other/"
    )
    browser = dialog_handler.main_window.folder_browser
    browser.active_panel_widget.file_view.ensure_session.return_value = True
    browser.get_inactive_panel_widget.return_value.file_view.ensure_session.return_value = (
        False
    )
    dialog_class, _instance = _accept_remote_transfer_dialog(mocker)

    dialog_handler.copy_selected_item()

    dialog_class.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def _remote_browser():
    browser = MagicMock()
    return browser


def test_remembering_a_password_creates_the_vault_with_a_master_password(
    dialog_handler, mocker
):
    browser = _remote_browser()
    browser.remote_sessions.vault_exists.return_value = False
    ask = mocker.patch(
        "ui.vault_password_dialog.ask_master_password", return_value="master-secret"
    )
    profile = MagicMock(protocol="ftp", name="Work")

    dialog_handler._remember_remote_password(browser, profile, "secret")

    ask.assert_called_once_with(dialog_handler.main_window, creating=True)
    browser.remote_sessions.remember_password.assert_called_once_with(
        profile, "secret", "master-secret"
    )


def test_remembering_a_password_unlocks_an_existing_vault(
    dialog_handler, mocker
):
    browser = _remote_browser()
    browser.remote_sessions.vault_exists.return_value = True
    browser.remote_sessions.vault_unlocked.return_value = False
    browser.remote_sessions.try_unlock_from_keychain.return_value = False
    ask = mocker.patch(
        "ui.vault_password_dialog.ask_master_password", return_value="master-secret"
    )
    profile = MagicMock(protocol="ftp", name="Work")

    dialog_handler._remember_remote_password(browser, profile, "secret")

    ask.assert_called_once_with(dialog_handler.main_window, creating=False)
    browser.remote_sessions.remember_password.assert_called_once_with(
        profile, "secret", "master-secret"
    )


def test_remembering_a_password_uses_the_keychain_without_a_prompt(
    dialog_handler, mocker
):
    browser = _remote_browser()
    browser.remote_sessions.vault_exists.return_value = True
    browser.remote_sessions.vault_unlocked.return_value = False
    browser.remote_sessions.try_unlock_from_keychain.return_value = True
    ask = mocker.patch("ui.vault_password_dialog.ask_master_password")
    profile = MagicMock(protocol="ftp", name="Work")

    dialog_handler._remember_remote_password(browser, profile, "secret")

    ask.assert_not_called()
    browser.remote_sessions.remember_password.assert_called_once_with(
        profile, "secret", None
    )


def test_cancelling_the_master_password_prompt_stores_nothing(
    dialog_handler, mocker
):
    browser = _remote_browser()
    browser.remote_sessions.vault_exists.return_value = False
    mocker.patch(
        "ui.vault_password_dialog.ask_master_password", return_value=None
    )

    dialog_handler._remember_remote_password(
        browser, MagicMock(protocol="ftp", name="Work"), "secret"
    )

    browser.remote_sessions.remember_password.assert_not_called()


def test_vault_errors_are_shown_as_a_warning(dialog_handler, mocker):
    from app.remote.vault import RemoteVaultError

    browser = _remote_browser()
    browser.remote_sessions.vault_exists.return_value = True
    browser.remote_sessions.vault_unlocked.return_value = True
    browser.remote_sessions.remember_password.side_effect = RemoteVaultError(
        "could not write"
    )
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    dialog_handler._remember_remote_password(
        browser, MagicMock(protocol="ftp", name="Work"), "secret"
    )

    warning.assert_called_once()


def test_remote_connection_dialog_remembers_the_password_when_checked(
    dialog_handler, mocker
):
    from app.remote.profiles import RemoteProfile

    browser = _remote_browser()
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.task_queue_manager.plugin_manager.get_remote_schemes.return_value = [
        "ftp"
    ]
    profile = RemoteProfile("Work", "ftp", "ftp.example.com", 21)
    dialog = MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.get_connection.return_value = (profile, "secret")
    dialog.remembers_password.return_value = True
    mocker.patch(
        "ui.remote_connection_dialog.RemoteConnectionDialog",
        return_value=dialog,
    )
    remember = mocker.patch.object(dialog_handler, "_remember_remote_password")

    dialog_handler.open_remote_connection_dialog()

    remember.assert_called_once_with(browser, profile, "secret")
    browser.open_remote_path.assert_called_once_with("ftp://Work/")


def test_locking_saved_passwords_locks_the_vault(dialog_handler):
    browser = MagicMock()
    dialog_handler.main_window.folder_browser = browser

    dialog_handler.lock_saved_passwords()

    browser.remote_sessions.lock_vault.assert_called_once_with()


def test_manage_saved_passwords_opens_the_management_dialog(dialog_handler, mocker):
    browser = MagicMock()
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("ui.vault_management_dialog.VaultManagementDialog")

    dialog_handler.manage_saved_passwords()

    dialog_class.assert_called_once_with(
        dialog_handler.main_window, browser.remote_sessions
    )
    dialog_class.return_value.exec.assert_called_once_with()


def test_manage_ssh_host_keys_opens_the_dialog(dialog_handler, mocker):
    dialog_class = mocker.patch("ui.known_hosts_dialog.KnownHostsDialog")

    dialog_handler.manage_ssh_host_keys()

    dialog_class.assert_called_once_with(dialog_handler.main_window)
    dialog_class.return_value.exec.assert_called_once_with()


def test_manage_ftps_certificates_opens_the_dialog(dialog_handler, mocker):
    dialog_class = mocker.patch(
        "ui.known_certificates_dialog.KnownCertificatesDialog"
    )

    dialog_handler.manage_ftps_certificates()

    dialog_class.assert_called_once_with(dialog_handler.main_window)
    dialog_class.return_value.exec.assert_called_once_with()


def test_viewing_a_remote_file_uses_the_document_manager(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/pub/readme.txt"
    )
    manager = mocker.patch.object(
        dialog_handler, "_get_remote_document_manager"
    )

    dialog_handler.show_file_viewer_dialog()

    manager.return_value.open_with_progress.assert_called_once_with(
        "ftp://Work/pub/readme.txt", edit=False
    )


def test_editing_a_remote_file_uses_the_document_manager(dialog_handler, mocker):
    dialog_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/pub/readme.txt"
    )
    manager = mocker.patch.object(
        dialog_handler, "_get_remote_document_manager"
    )

    dialog_handler.show_file_editor_dialog()

    manager.return_value.open_with_progress.assert_called_once_with(
        "ftp://Work/pub/readme.txt", edit=True
    )


def test_remote_document_errors_are_reported_to_the_user(dialog_handler, mocker):
    from app.remote.documents import RemoteDocumentError

    manager = mocker.patch.object(
        dialog_handler, "_get_remote_document_manager"
    )
    manager.return_value.open_with_progress.side_effect = RemoteDocumentError(
        "boom"
    )
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    dialog_handler.open_remote_file("ftp://Work/pub/readme.txt")

    warning.assert_called_once()


def test_cancelled_remote_open_is_reported_without_an_error_dialog(
    dialog_handler, mocker
):
    from app.remote.documents import RemoteDocumentCancelled

    manager = mocker.patch.object(
        dialog_handler, "_get_remote_document_manager"
    )
    manager.return_value.open_with_progress.side_effect = (
        RemoteDocumentCancelled("Opening the remote file was cancelled.")
    )
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    dialog_handler.open_remote_file("ftp://Work/pub/readme.txt")

    warning.assert_not_called()
    dialog_handler.main_window.statusBar.return_value.showMessage.assert_called_once_with(
        "Opening the remote file was cancelled."
    )


def _remote_browser_with_entry(*entries):
    browser = _remote_browser()
    browser.active_panel_widget.file_view.ensure_session.return_value = True
    browser.remote_sessions.listdir.return_value = list(entries)
    return browser


def test_set_remote_permissions_queues_a_chmod_operation(dialog_handler, mocker):
    browser = _remote_browser_with_entry(
        RemoteEntry(
            "hello.txt",
            "ftp://Work/pub/hello.txt",
            False,
            5,
            "2026-01-02 03:04:05",
            "rw-r--r--",
            owner="1000",
            group="100",
            mode=0o644,
        )
    )
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.RemotePermissionsDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_mode.return_value = 0o640

    result = dialog_handler.set_remote_permissions(
        "ftp://Work/pub/hello.txt"
    )

    assert result is True
    dialog_class.assert_called_once_with(
        dialog_handler.main_window,
        path="ftp://Work/pub/hello.txt",
        mode=0o644,
        permissions="rw-r--r--",
    )
    browser.remote_sessions.listdir.assert_called_once_with(
        "ftp", "Work", "/pub"
    )
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == ["ftp://Work/pub/hello.txt"]
    assert task.options == {"action": "set_permissions", "mode": 0o640}


def test_set_remote_permissions_rejects_the_remote_root(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry()
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    result = dialog_handler.set_remote_permissions("ftp://Work/")

    assert result is False
    warning.assert_called_once()
    browser.remote_sessions.listdir.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_set_remote_permissions_reports_a_missing_entry(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry()
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    result = dialog_handler.set_remote_permissions(
        "ftp://Work/pub/missing.txt"
    )

    assert result is False
    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_set_remote_permissions_reports_a_listing_error(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry()
    browser.remote_sessions.listdir.side_effect = OSError("connection lost")
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    result = dialog_handler.set_remote_permissions(
        "ftp://Work/pub/hello.txt"
    )

    assert result is False
    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_cancelled_permissions_dialog_queues_nothing(dialog_handler, mocker):
    browser = _remote_browser_with_entry(
        RemoteEntry("hello.txt", "ftp://Work/pub/hello.txt", False, 5)
    )
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.RemotePermissionsDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Rejected

    result = dialog_handler.set_remote_permissions(
        "ftp://Work/pub/hello.txt"
    )

    assert result is False
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_set_remote_ownership_queues_changed_owner_and_group(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry(
        RemoteEntry(
            "hello.txt",
            "ftp://Work/pub/hello.txt",
            False,
            5,
            "2026-01-02 03:04:05",
            "rw-r--r--",
            owner="alice",
            group="staff",
        )
    )
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.RemoteOwnershipDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_ownership.return_value = (
        "bob",
        "users",
    )

    result = dialog_handler.set_remote_ownership(
        "ftp://Work/pub/hello.txt"
    )

    assert result is True
    dialog_class.assert_called_once_with(
        dialog_handler.main_window,
        path="ftp://Work/pub/hello.txt",
        owner="alice",
        group="staff",
        numeric_ids=False,
    )
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == ["ftp://Work/pub/hello.txt"]
    assert task.options == {
        "action": "set_ownership",
        "owner": "bob",
        "group": "users",
    }


def test_set_remote_ownership_sends_only_changed_sides_for_sftp(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry(
        RemoteEntry(
            "script.sh",
            "sftp://Work/pub/script.sh",
            False,
            5,
            owner="1000",
            group="1001",
        )
    )
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.RemoteOwnershipDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_ownership.return_value = (
        "2000",
        "1001",
    )

    assert (
        dialog_handler.set_remote_ownership(
            "sftp://Work/pub/script.sh"
        )
        is True
    )

    assert dialog_class.call_args.kwargs["numeric_ids"] is True
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.options == {
        "action": "set_ownership",
        "owner": "2000",
    }


def test_set_remote_ownership_skips_unchanged_values(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry(
        RemoteEntry(
            "script.sh",
            "sftp://Work/pub/script.sh",
            False,
            5,
            owner="1000",
            group="1001",
        )
    )
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.RemoteOwnershipDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_ownership.return_value = (
        "1000",
        "1001",
    )

    result = dialog_handler.set_remote_ownership(
        "sftp://Work/pub/script.sh"
    )

    assert result is False
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_set_remote_ownership_rejects_the_remote_root(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry()
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    result = dialog_handler.set_remote_ownership("ftp://Work/")

    assert result is False
    warning.assert_called_once()
    browser.remote_sessions.listdir.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_set_remote_ownership_reports_a_missing_entry(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry()
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    result = dialog_handler.set_remote_ownership(
        "ftp://Work/pub/missing.txt"
    )

    assert result is False
    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_set_remote_ownership_reports_a_listing_error(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry()
    browser.remote_sessions.listdir.side_effect = OSError("connection lost")
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    result = dialog_handler.set_remote_ownership(
        "ftp://Work/pub/hello.txt"
    )

    assert result is False
    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_cancelled_ownership_dialog_queues_nothing(dialog_handler, mocker):
    browser = _remote_browser_with_entry(
        RemoteEntry("hello.txt", "ftp://Work/pub/hello.txt", False, 5)
    )
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.RemoteOwnershipDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Rejected

    result = dialog_handler.set_remote_ownership(
        "ftp://Work/pub/hello.txt"
    )

    assert result is False
    dialog_handler.task_queue_manager.add_task.assert_not_called()


@patch("app.dialog_handler.get_file_properties")
@patch("app.dialog_handler.PropertiesDialog")
def test_remote_properties_use_the_remote_entry_without_local_stat(
    MockPropertiesDialog, mock_get_properties, dialog_handler, mocker
):
    browser = _remote_browser_with_entry(
        RemoteEntry(
            "script.sh",
            "ftp://Work/pub/script.sh",
            False,
            12,
            "2026-01-02 03:04:05",
            "rwxr-xr-x",
            is_symlink=True,
            link_target="target.sh",
            owner="1000",
            group="staff",
            mode=0o755,
        )
    )
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/pub/script.sh"
    )
    local_stat = mocker.patch(
        "pathlib.Path.is_dir", side_effect=AssertionError("local lookup")
    )

    dialog_handler.show_properties_dialog()

    mock_get_properties.assert_not_called()
    local_stat.assert_not_called()
    properties = MockPropertiesDialog.call_args.args[0]
    assert properties == {
        "Full path": "ftp://Work/pub/script.sh",
        "Size": "12 bytes",
        "Modification date": "2026-01-02 03:04:05",
        "Permissions": "rwxr-xr-x",
        "Owner": "1000",
        "Group": "staff",
        "Link target": "target.sh",
    }
    MockPropertiesDialog.return_value.exec.assert_called_once()


@patch("app.dialog_handler.get_file_properties")
@patch("app.dialog_handler.PropertiesDialog")
def test_remote_root_properties_only_show_the_location(
    MockPropertiesDialog, mock_get_properties, dialog_handler
):
    browser = _remote_browser_with_entry()
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/"
    )

    dialog_handler.show_properties_dialog()

    mock_get_properties.assert_not_called()
    browser.remote_sessions.listdir.assert_not_called()
    MockPropertiesDialog.assert_called_once_with(
        {"Full path": "ftp://Work/"}, dialog_handler.main_window
    )


@patch("app.dialog_handler.get_file_properties")
@patch("app.dialog_handler.PropertiesDialog")
def test_remote_properties_report_a_listing_error(
    MockPropertiesDialog, mock_get_properties, dialog_handler
):
    browser = _remote_browser_with_entry()
    browser.remote_sessions.listdir.side_effect = OSError("connection lost")
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.ui_state_provider.get_current_selected_path.return_value = (
        "ftp://Work/pub/script.sh"
    )

    dialog_handler.show_properties_dialog()

    mock_get_properties.assert_not_called()
    properties = MockPropertiesDialog.call_args.args[0]
    assert properties["Full path"] == "ftp://Work/pub/script.sh"
    assert "connection lost" in properties["Error"]


def test_open_favorites_opens_a_remote_location_in_the_panel(
    dialog_handler, mocker
):
    browser = MagicMock()
    dialog_handler.ui_state_provider.folder_browser = browser
    dialog_handler.favorites_manager.get_favorites.return_value = [
        "ftp://Work/pub"
    ]
    dialog_class = mocker.patch("app.dialog_handler.FavoritesDialog")
    dialog = dialog_class.return_value
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.selected_favorite = "ftp://Work/pub"

    dialog_handler.open_favorites_dialog()

    dialog_class.assert_called_once_with(
        ["ftp://Work/pub"], dialog_handler.main_window
    )
    browser.open_remote_path.assert_called_once_with("ftp://Work/pub")
    browser.navigate_to_path.assert_not_called()


def test_open_favorites_keeps_local_navigation(dialog_handler, mocker):
    browser = MagicMock()
    dialog_handler.ui_state_provider.folder_browser = browser
    dialog_handler.favorites_manager.get_favorites.return_value = ["/tmp/pub"]
    dialog_class = mocker.patch("app.dialog_handler.FavoritesDialog")
    dialog = dialog_class.return_value
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.selected_favorite = "/tmp/pub"

    dialog_handler.open_favorites_dialog()

    browser.navigate_to_path.assert_called_once_with("/tmp/pub")
    browser.open_remote_path.assert_not_called()


def test_open_favorites_cancelled_does_not_navigate(dialog_handler, mocker):
    browser = MagicMock()
    dialog_handler.ui_state_provider.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.FavoritesDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Rejected
    dialog_class.return_value.selected_favorite = "ftp://Work/pub"

    dialog_handler.open_favorites_dialog()

    browser.open_remote_path.assert_not_called()
    browser.navigate_to_path.assert_not_called()


def _profile(name="Work", protocol="ftp", start_path="/pub"):
    from app.remote.profiles import RemoteProfile

    return RemoteProfile(
        name, protocol, "example.com", 21, "alice", start_path
    )


def test_switch_profile_without_profiles_shows_a_message(
    dialog_handler, mocker
):
    browser = MagicMock()
    browser.remote_profiles.list_profiles.return_value = []
    dialog_handler.main_window.folder_browser = browser
    info = mocker.patch("app.dialog_handler.QMessageBox.information")
    get_item = mocker.patch("app.dialog_handler.QInputDialog.getItem")

    dialog_handler.switch_remote_profile()

    info.assert_called_once()
    get_item.assert_not_called()


def test_switch_profile_prompts_for_password_and_opens_the_profile(
    dialog_handler, mocker
):
    browser = MagicMock()
    profile = _profile()
    browser.remote_profiles.list_profiles.return_value = [profile]
    browser.remote_sessions.has_session.return_value = False
    browser.remote_sessions.requires_oauth.return_value = False
    browser.remote_sessions.saved_password.return_value = None
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "/tmp"
    mocker.patch(
        "app.dialog_handler.QInputDialog.getItem",
        return_value=("Work", True),
    )
    get_text = mocker.patch(
        "app.dialog_handler.QInputDialog.getText",
        return_value=("secret", True),
    )

    dialog_handler.switch_remote_profile()

    get_text.assert_called_once()
    browser.remote_sessions.open.assert_called_once_with(profile, "secret")
    browser.open_remote_path.assert_called_once_with("ftp://Work/pub")


def test_switch_profile_uses_a_stored_password_without_prompting(
    dialog_handler, mocker
):
    browser = MagicMock()
    profile = _profile()
    browser.remote_profiles.list_profiles.return_value = [profile]
    browser.remote_sessions.has_session.return_value = False
    browser.remote_sessions.requires_oauth.return_value = False
    browser.remote_sessions.saved_password.return_value = "stored"
    dialog_handler.main_window.folder_browser = browser
    mocker.patch(
        "app.dialog_handler.QInputDialog.getItem",
        return_value=("Work", True),
    )
    get_text = mocker.patch("app.dialog_handler.QInputDialog.getText")

    dialog_handler.switch_remote_profile()

    get_text.assert_not_called()
    browser.remote_sessions.open.assert_called_once_with(profile, "stored")
    browser.open_remote_path.assert_called_once_with("ftp://Work/pub")


def test_switch_profile_keeps_the_current_folder_for_the_same_profile(
    dialog_handler, mocker
):
    browser = MagicMock()
    profile = _profile()
    browser.remote_profiles.list_profiles.return_value = [profile]
    browser.remote_sessions.has_session.return_value = True
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = (
        "ftp://Work/docs/deep"
    )
    get_item = mocker.patch(
        "app.dialog_handler.QInputDialog.getItem",
        return_value=("Work", True),
    )

    dialog_handler.switch_remote_profile()

    assert get_item.call_args.args[3] == ["Work"]
    assert get_item.call_args.args[4] == 0
    browser.remote_sessions.open.assert_not_called()
    browser.open_remote_path.assert_called_once_with(
        "ftp://Work/docs/deep"
    )


def test_switch_profile_cancel_does_not_open_anything(dialog_handler, mocker):
    browser = MagicMock()
    browser.remote_profiles.list_profiles.return_value = [_profile()]
    dialog_handler.main_window.folder_browser = browser
    mocker.patch(
        "app.dialog_handler.QInputDialog.getItem",
        return_value=("Work", False),
    )

    dialog_handler.switch_remote_profile()

    browser.remote_sessions.open.assert_not_called()
    browser.open_remote_path.assert_not_called()


def test_switch_profile_oauth_uses_stored_credential_or_authorizes(
    dialog_handler, mocker
):
    from app.remote.profiles import RemoteProfile

    browser = MagicMock()
    profile = RemoteProfile("Drive", "gdrive", "", 0)
    browser.remote_profiles.list_profiles.return_value = [profile]
    browser.remote_sessions.has_session.return_value = False
    browser.remote_sessions.requires_oauth.return_value = True
    browser.remote_sessions.saved_password.return_value = None
    dialog_handler.main_window.folder_browser = browser
    mocker.patch(
        "app.dialog_handler.QInputDialog.getItem",
        return_value=("Drive", True),
    )
    authorize = mocker.patch(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        return_value="token",
    )
    get_text = mocker.patch("app.dialog_handler.QInputDialog.getText")

    dialog_handler.switch_remote_profile()

    authorize.assert_called_once_with(
        dialog_handler.main_window, browser.remote_sessions, profile
    )
    get_text.assert_not_called()
    browser.remote_sessions.open.assert_called_once_with(profile, "token")
    browser.open_remote_path.assert_called_once_with("gdrive://Drive/")


def test_switch_profile_reports_session_errors(dialog_handler, mocker):
    from app.remote.session import RemoteSessionError

    browser = MagicMock()
    profile = _profile()
    browser.remote_profiles.list_profiles.return_value = [profile]
    browser.remote_sessions.has_session.return_value = False
    browser.remote_sessions.requires_oauth.return_value = False
    browser.remote_sessions.saved_password.return_value = "stored"
    browser.remote_sessions.open.side_effect = RemoteSessionError("failed")
    dialog_handler.main_window.folder_browser = browser
    mocker.patch(
        "app.dialog_handler.QInputDialog.getItem",
        return_value=("Work", True),
    )
    critical = mocker.patch("app.dialog_handler.QMessageBox.critical")

    dialog_handler.switch_remote_profile()

    critical.assert_called_once()
    browser.open_remote_path.assert_not_called()


def _configure_checksum_plugins(dialog_handler):
    plugin = MagicMock()
    plugin.get_supported_algorithms.return_value = [
        "crc32",
        "md5",
        "sha1",
        "sha256",
    ]
    dialog_handler.task_queue_manager.plugin_manager.get_checksum_plugins.return_value = [
        plugin
    ]
    return dialog_handler


def test_calculate_checksum_for_a_remote_file_queues_a_remote_operation(
    dialog_handler, mocker
):
    _configure_checksum_plugins(dialog_handler)
    browser = _remote_browser_with_entry(
        RemoteEntry("hello.txt", "ftp://Work/pub/hello.txt", False, 5)
    )
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_options.return_value = {
        "algorithm": "sha256",
        "show_in_dialog": True,
        "save_to_file": False,
    }
    local_isfile = mocker.patch(
        "app.dialog_handler.os.path.isfile",
        side_effect=AssertionError("local lookup"),
    )
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub/hello.txt"
    ]

    dialog_handler.calculate_checksum()

    local_isfile.assert_not_called()
    browser.remote_sessions.listdir.assert_called_once_with(
        "ftp", "Work", "/pub"
    )
    dialog_class.assert_called_once_with(
        dialog_handler.main_window,
        ["ftp://Work/pub/hello.txt"],
        ["crc32", "md5", "sha1", "sha256"],
    )
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == ["ftp://Work/pub/hello.txt"]
    assert task.options == {
        "action": "calculate_checksum",
        "algorithm": "sha256",
        "algorithms": ["sha256"],
        "show_in_dialog": True,
        "save_to_file": False,
    }


def test_calculate_checksum_rejects_a_remote_directory(dialog_handler, mocker):
    browser = _remote_browser_with_entry(
        RemoteEntry("pub", "ftp://Work/pub", True)
    )
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub"
    ]

    dialog_handler.calculate_checksum()

    warning.assert_called_once()
    dialog_class.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_calculate_checksum_reports_a_missing_remote_entry(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry()
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub/missing.txt"
    ]

    dialog_handler.calculate_checksum()

    warning.assert_called_once()
    dialog_class.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_calculate_checksum_reports_a_remote_listing_error(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry()
    browser.remote_sessions.listdir.side_effect = OSError("connection lost")
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub/hello.txt"
    ]

    dialog_handler.calculate_checksum()

    warning.assert_called_once()
    dialog_class.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_calculate_checksum_rejects_a_mixed_local_and_remote_selection(
    dialog_handler, mocker
):
    information = mocker.patch("app.dialog_handler.QMessageBox.information")
    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "/tmp/local.txt",
        "ftp://Work/pub/hello.txt",
    ]

    dialog_handler.calculate_checksum()

    information.assert_called_once()
    dialog_class.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_calculate_checksum_rejects_a_malformed_remote_path(
    dialog_handler, mocker
):
    browser = _remote_browser()
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp:///pub/hello.txt"
    ]

    dialog_handler.calculate_checksum()

    warning.assert_called_once()
    dialog_class.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_cancelled_remote_checksum_dialog_queues_nothing(
    dialog_handler, mocker
):
    _configure_checksum_plugins(dialog_handler)
    browser = _remote_browser_with_entry(
        RemoteEntry("hello.txt", "ftp://Work/pub/hello.txt", False, 5)
    )
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Rejected
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        "ftp://Work/pub/hello.txt"
    ]

    dialog_handler.calculate_checksum()

    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_local_calculate_checksum_fills_algorithms_from_the_selected_one(
    dialog_handler, mocker, tmp_path
):
    _configure_checksum_plugins(dialog_handler)
    source = tmp_path / "local.txt"
    source.write_text("local", encoding="utf-8")
    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_options.return_value = {
        "algorithm": "sha256",
        "show_in_dialog": True,
        "save_to_file": False,
    }
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        str(source)
    ]

    dialog_handler.calculate_checksum()

    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.CHECKSUM
    assert task.source_paths == [str(source)]
    assert task.options == {
        "algorithm": "sha256",
        "algorithms": ["sha256"],
        "show_in_dialog": True,
        "save_to_file": False,
        "plugin_id": "org.quickfile.checksum_standard",
    }
    dialog_handler.ui_state_provider.folder_browser.clear_selection.assert_called_once_with()


def test_local_calculate_checksum_queues_one_task_per_file(
    dialog_handler, mocker, tmp_path
):
    _configure_checksum_plugins(dialog_handler)
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("one", encoding="utf-8")
    second.write_text("two", encoding="utf-8")
    dialog_class = mocker.patch("app.dialog_handler.ChecksumDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_options.return_value = {
        "algorithm": "sha256",
        "show_in_dialog": True,
        "save_to_file": True,
    }
    dialog_handler.ui_state_provider.get_selected_paths.return_value = [
        str(first),
        str(second),
    ]

    dialog_handler.calculate_checksum()

    tasks = [
        call.args[0]
        for call in dialog_handler.task_queue_manager.add_task.call_args_list
    ]
    assert [task.source_paths for task in tasks] == [
        [str(first)],
        [str(second)],
    ]
    assert all(task.type == TaskType.CHECKSUM for task in tasks)
    assert all(task.options["save_to_file"] is True for task in tasks)
    assert all(
        task.options["plugin_id"] == "org.quickfile.checksum_standard"
        for task in tasks
    )
    assert tasks[0].options is not tasks[1].options
    dialog_handler.ui_state_provider.folder_browser.clear_selection.assert_called_once_with()


def test_show_checksum_results_formats_remote_digests(dialog_handler, mocker):
    dialog_class = mocker.patch("app.dialog_handler.ChecksumResultDialog")
    result = {
        "action": "calculate_checksum",
        "results": {
            "ftp://Work/pub/a.txt": {
                "md5": "abc",
                "sha256": "def",
            },
            "ftp://Work/pub/b.txt": {
                "crc32": "12345678",
            },
        },
    }

    dialog = dialog_handler.show_checksum_results(
        ["ftp://Work/pub/a.txt", "ftp://Work/pub/b.txt"], result, True
    )

    assert dialog is dialog_class.return_value
    dialog_class.assert_called_once_with(
        dialog_handler.main_window,
        "Checksum Result",
        "ftp://Work/pub/a.txt\n  md5: abc\n  sha256: def\n\n"
        "ftp://Work/pub/b.txt\n  crc32: 12345678",
    )
    dialog.exec.assert_called_once()


def test_show_checksum_results_can_skip_the_dialog(dialog_handler, mocker):
    dialog_class = mocker.patch("app.dialog_handler.ChecksumResultDialog")

    assert (
        dialog_handler.show_checksum_results(
            ["ftp://Work/pub/a.txt"], {"results": {}}, False
        )
        is None
    )
    assert (
        dialog_handler.show_checksum_results(
            ["ftp://Work/pub/a.txt"], {}, True
        )
        is None
    )
    dialog_class.assert_not_called()


def _search_options(start_path, **overrides):
    options = {
        "file_name": "*.txt",
        "file_name_case_sensitive": False,
        "case_sensitive": False,
        "extension": "",
        "extension_case_sensitive": False,
        "start_path": start_path,
        "exclude_paths": [],
        "permissions_enabled": False,
        "perm_owner": "",
        "perm_group": "",
        "perm_others": "",
        "suid": False,
        "sgid": False,
        "sticky": False,
        "plugin_id": "org.quickfile.search_standard",
    }
    options.update(overrides)
    return options


def test_remote_search_queues_a_search_task_without_a_plugin(
    dialog_handler, mocker
):
    browser = _remote_browser()
    browser.active_panel_widget.file_view.ensure_session.return_value = True
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = (
        "ftp://Work/pub"
    )
    log = mocker.patch("app.dialog_handler.action_logger.log_action")
    dialog_class = mocker.patch("app.dialog_handler.SearchDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_options.return_value = _search_options(
        "ftp://Work/pub", extension="txt, log"
    )

    dialog_handler.start_search()

    dialog_class.assert_called_once_with(
        dialog_handler.main_window, "ftp://Work/pub"
    )
    log.assert_called_once()
    browser.active_panel_widget.file_view.ensure_session.assert_called_once_with()
    dialog_handler.main_window.search_results_panel.clear_results.assert_called_once_with()
    dialog_handler.main_window.switchToSearchResultsTab.assert_called_once_with()
    connect = dialog_handler.task_queue_manager.task_data_event.connect
    connect.assert_called_once()
    assert connect.call_args.args[0].__self__ is dialog_handler
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.SEARCH
    assert task.source_paths == ["ftp://Work/pub"]
    assert task.options["action"] == "search"
    assert task.options["start_path"] == "ftp://Work/pub"
    assert task.options["extension"] == "txt, log"
    assert "plugin_id" not in task.options
    dialog_handler.task_queue_manager.plugin_manager.get_plugin_by_id.assert_not_called()
    dialog_handler._show_task_queued(TaskType.SEARCH)


def test_remote_search_stops_when_the_session_is_cancelled(
    dialog_handler, mocker
):
    browser = _remote_browser()
    browser.active_panel_widget.file_view.ensure_session.return_value = False
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = (
        "ftp://Work/pub"
    )
    mocker.patch("app.dialog_handler.action_logger.log_action")
    dialog_class = mocker.patch("app.dialog_handler.SearchDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_options.return_value = _search_options(
        "ftp://Work/pub"
    )

    dialog_handler.start_search()

    dialog_handler.task_queue_manager.add_task.assert_not_called()
    dialog_handler.main_window.search_results_panel.clear_results.assert_not_called()


def test_remote_search_rejects_a_malformed_remote_path(
    dialog_handler, mocker
):
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = (
        "ftp://Work/pub"
    )
    mocker.patch("app.dialog_handler.action_logger.log_action")
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.SearchDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_options.return_value = _search_options(
        "ftp:///pub"
    )

    dialog_handler.start_search()

    warning.assert_called_once()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_remote_search_events_add_only_the_active_search_results(
    dialog_handler,
):
    dialog_handler._active_search_task_id = "task-1"

    dialog_handler._on_remote_search_event(
        "other-task", "item_found", {"path": "ftp://Work/pub/ignored.txt"}
    )
    dialog_handler._on_remote_search_event(
        "task-1", "log", {"message": "ignored"}
    )
    dialog_handler._on_remote_search_event(
        "task-1", "item_found", {"path": "ftp://Work/pub/found.txt"}
    )
    dialog_handler._on_remote_search_event(
        "task-1", "item_found", {}
    )

    dialog_handler.main_window.search_results_panel.add_search_result.assert_called_once_with(
        "ftp://Work/pub/found.txt"
    )


def test_local_search_still_uses_the_search_plugin(dialog_handler, mocker):
    browser = _remote_browser()
    browser.active_panel_widget.file_view.ensure_session.return_value = True
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.ui_state_provider.get_active_panel_path.return_value = "/tmp"
    log = mocker.patch("app.dialog_handler.action_logger.log_action")
    dialog_class = mocker.patch("app.dialog_handler.SearchDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    dialog_class.return_value.get_options.return_value = _search_options(
        "/tmp"
    )

    dialog_handler.start_search()

    log.assert_called_once()
    plugin = dialog_handler.task_queue_manager.plugin_manager.get_plugin_by_id.return_value
    dialog_handler.task_queue_manager.plugin_manager.get_plugin_by_id.assert_called_once_with(
        "org.quickfile.search_standard"
    )
    plugin.data_event_received.connect.assert_called_once_with(
        dialog_handler._on_search_item_found
    )
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.SEARCH
    assert task.source_paths == ["/tmp"]
    assert task.options["plugin_id"] == "org.quickfile.search_standard"
    assert "action" not in task.options
    browser.active_panel_widget.file_view.ensure_session.assert_not_called()


def _remote_compare_entries():
    return [
        RemoteEntry("a.txt", "/pub/a.txt", False, 4),
        RemoteEntry("b.txt", "/pub/b.txt", False, 4),
        RemoteEntry("docs", "/pub/docs", True),
    ]


def test_compare_remote_files_queues_a_compare_operation(dialog_handler, mocker):
    browser = dialog_handler.main_window.folder_browser
    active_view = browser.active_panel_widget.file_view
    inactive_view = browser.get_inactive_panel_widget.return_value.file_view
    active_view.get_current_path.return_value = "ftp://Work/pub"
    inactive_view.get_current_path.return_value = "/tmp"
    active_view.ensure_session.return_value = True
    browser.remote_sessions.listdir.return_value = _remote_compare_entries()

    queued = dialog_handler.compare_paths(
        "ftp://Work/pub/a.txt", "ftp://Work/pub/b.txt"
    )

    assert queued is True
    active_view.ensure_session.assert_called()
    inactive_view.ensure_session.assert_not_called()
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == [
        "ftp://Work/pub/a.txt",
        "ftp://Work/pub/b.txt",
    ]
    assert task.options == {"action": "compare"}


def test_compare_local_and_remote_ensures_the_remote_panel_session(
    dialog_handler, mocker, tmp_path
):
    local_file = tmp_path / "local.txt"
    local_file.write_text("data", encoding="utf-8")
    browser = dialog_handler.main_window.folder_browser
    active_view = browser.active_panel_widget.file_view
    inactive_view = browser.get_inactive_panel_widget.return_value.file_view
    active_view.get_current_path.return_value = str(tmp_path)
    inactive_view.get_current_path.return_value = "ftp://Work/pub"
    active_view.ensure_session.return_value = True
    inactive_view.ensure_session.return_value = True
    browser.remote_sessions.listdir.return_value = _remote_compare_entries()

    queued = dialog_handler.compare_paths(
        str(local_file), "ftp://Work/pub/a.txt"
    )

    assert queued is True
    inactive_view.ensure_session.assert_called_once_with()
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.source_paths == [
        str(local_file),
        "ftp://Work/pub/a.txt",
    ]
    assert task.options == {"action": "compare"}


def test_compare_stops_when_a_remote_session_is_cancelled(dialog_handler, mocker):
    browser = dialog_handler.main_window.folder_browser
    active_view = browser.active_panel_widget.file_view
    active_view.get_current_path.return_value = "ftp://Work/pub"
    active_view.ensure_session.return_value = False

    assert (
        dialog_handler.compare_paths(
            "ftp://Work/pub/a.txt", "ftp://Work/pub/b.txt"
        )
        is False
    )
    browser.remote_sessions.listdir.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_compare_rejects_a_remote_file_with_a_directory(dialog_handler, mocker):
    browser = dialog_handler.main_window.folder_browser
    active_view = browser.active_panel_widget.file_view
    active_view.get_current_path.return_value = "ftp://Work/pub"
    active_view.ensure_session.return_value = True
    browser.remote_sessions.listdir.return_value = _remote_compare_entries()
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    assert (
        dialog_handler.compare_paths(
            "ftp://Work/pub/a.txt", "ftp://Work/pub/docs"
        )
        is False
    )

    warning.assert_called_once()
    assert warning.call_args.args[2] == "Cannot compare a file with a directory."
    dialog_handler.task_queue_manager.add_task.assert_not_called()


def test_compare_reports_a_missing_remote_entry(dialog_handler, mocker):
    browser = dialog_handler.main_window.folder_browser
    active_view = browser.active_panel_widget.file_view
    active_view.get_current_path.return_value = "ftp://Work/pub"
    active_view.ensure_session.return_value = True
    browser.remote_sessions.listdir.return_value = _remote_compare_entries()
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")

    assert (
        dialog_handler.compare_paths(
            "ftp://Work/pub/missing.txt", "ftp://Work/pub/a.txt"
        )
        is False
    )

    warning.assert_called_once()
    assert warning.call_args.args[2] == (
        "Remote entry not found: ftp://Work/pub/missing.txt"
    )
    dialog_handler.task_queue_manager.add_task.assert_not_called()


@pytest.mark.parametrize(
    ("identical", "word"),
    [(True, "identical"), (False, "different")],
)
def test_show_comparison_result_for_files_uses_basenames(
    dialog_handler, mocker, identical, word
):
    information = mocker.patch("app.dialog_handler.QMessageBox.information")
    result = {
        "action": "compare",
        "kind": "file",
        "left": "ftp://Work/pub/a.txt",
        "right": "ftp://Other/other/b.txt",
        "identical": identical,
    }

    assert (
        dialog_handler.show_comparison_result(
            ["ftp://Work/pub/a.txt", "ftp://Other/other/b.txt"], result
        )
        is None
    )

    information.assert_called_once_with(
        dialog_handler.main_window,
        "File Comparison Result",
        f"Files 'a.txt' and 'b.txt' are {word}.",
    )


def test_show_comparison_result_for_directories_opens_the_report(
    dialog_handler, mocker
):
    dialog_class = mocker.patch("app.dialog_handler.CompareDialog")
    report = {
        "left_only": [],
        "right_only": [],
        "diff_files": [],
        "same_files": ["a.txt"],
        "common_dirs": [],
        "common_files": ["a.txt"],
        "common_funny": [],
        "subdirs": {},
    }
    result = {
        "action": "compare",
        "kind": "directory",
        "left": "ftp://Work/pub",
        "right": "ftp://Other/pub",
        "report": report,
    }

    dialog = dialog_handler.show_comparison_result(
        ["ftp://Work/pub", "ftp://Other/pub"], result
    )

    assert dialog is dialog_class.return_value
    dialog_class.assert_called_once_with(
        dialog_handler.main_window,
        report,
        "ftp://Work/pub",
        "ftp://Other/pub",
    )
    dialog.exec.assert_called_once_with()


def test_oauth_connection_reuses_a_saved_credential(dialog_handler, mocker):
    from app.remote.profiles import RemoteProfile

    browser = _remote_browser()
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.task_queue_manager.plugin_manager.get_remote_schemes.return_value = [
        "gdrive"
    ]
    profile = RemoteProfile("Drive", "gdrive", "", 0)
    dialog = MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.get_connection.return_value = (profile, "")
    dialog.remembers_password.return_value = False
    dialog_class = mocker.patch(
        "ui.remote_connection_dialog.RemoteConnectionDialog",
        return_value=dialog,
    )
    browser.remote_sessions.requires_oauth.return_value = True
    browser.remote_sessions.saved_password.return_value = "stored-credential"
    authorize = mocker.patch("ui.remote_oauth_dialog.authorize_remote_profile")
    remember = mocker.patch.object(dialog_handler, "_remember_remote_password")

    dialog_handler.open_remote_connection_dialog()

    assert dialog_class.call_args.kwargs["session_manager"] is browser.remote_sessions
    assert dialog_class.call_args.kwargs["settings_manager"] is dialog_handler.settings_manager
    assert (
        dialog_class.call_args.kwargs["plugin_manager"]
        is dialog_handler.task_queue_manager.plugin_manager
    )
    browser.remote_sessions.saved_password.assert_called_once_with(profile)
    authorize.assert_not_called()
    browser.remote_sessions.open.assert_called_once_with(
        profile, "stored-credential"
    )
    remember.assert_not_called()
    browser.open_remote_path.assert_called_once_with("gdrive://Drive/")


def test_oauth_connection_authorizes_in_the_browser_and_remembers(
    dialog_handler, mocker
):
    from app.remote.profiles import RemoteProfile

    browser = _remote_browser()
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.task_queue_manager.plugin_manager.get_remote_schemes.return_value = [
        "gdrive"
    ]
    profile = RemoteProfile("Drive", "gdrive", "", 0)
    dialog = MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.get_connection.return_value = (profile, "")
    dialog.remembers_password.return_value = True
    mocker.patch(
        "ui.remote_connection_dialog.RemoteConnectionDialog",
        return_value=dialog,
    )
    browser.remote_sessions.requires_oauth.return_value = True
    browser.remote_sessions.saved_password.return_value = None
    authorize = mocker.patch(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        return_value="fresh-credential",
    )
    remember = mocker.patch.object(dialog_handler, "_remember_remote_password")

    dialog_handler.open_remote_connection_dialog()

    authorize.assert_called_once_with(
        dialog_handler.main_window, browser.remote_sessions, profile
    )
    browser.remote_sessions.open.assert_called_once_with(
        profile, "fresh-credential"
    )
    remember.assert_called_once_with(browser, profile, "fresh-credential")
    browser.open_remote_path.assert_called_once_with("gdrive://Drive/")


def test_oauth_connection_falls_back_to_the_browser_when_vault_is_locked(
    dialog_handler, mocker
):
    from app.remote.profiles import RemoteProfile
    from app.remote.vault import RemoteVaultError

    browser = _remote_browser()
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.task_queue_manager.plugin_manager.get_remote_schemes.return_value = [
        "gdrive"
    ]
    profile = RemoteProfile("Drive", "gdrive", "", 0)
    dialog = MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.get_connection.return_value = (profile, "")
    mocker.patch(
        "ui.remote_connection_dialog.RemoteConnectionDialog",
        return_value=dialog,
    )
    browser.remote_sessions.requires_oauth.return_value = True
    browser.remote_sessions.saved_password.side_effect = RemoteVaultError(
        "locked"
    )
    authorize = mocker.patch(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        return_value=None,
    )

    dialog_handler.open_remote_connection_dialog()

    authorize.assert_called_once()
    browser.remote_sessions.open.assert_not_called()
    browser.open_remote_path.assert_not_called()


def test_cancelled_oauth_authorization_does_not_open_the_panel(
    dialog_handler, mocker
):
    from app.remote.profiles import RemoteProfile

    browser = _remote_browser()
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.task_queue_manager.plugin_manager.get_remote_schemes.return_value = [
        "gdrive"
    ]
    profile = RemoteProfile("Drive", "gdrive", "", 0)
    dialog = MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.get_connection.return_value = (profile, "")
    mocker.patch(
        "ui.remote_connection_dialog.RemoteConnectionDialog",
        return_value=dialog,
    )
    browser.remote_sessions.requires_oauth.return_value = True
    browser.remote_sessions.saved_password.return_value = None
    mocker.patch(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        return_value=None,
    )
    remember = mocker.patch.object(dialog_handler, "_remember_remote_password")

    dialog_handler.open_remote_connection_dialog()

    browser.remote_sessions.open.assert_not_called()
    remember.assert_not_called()
    browser.open_remote_path.assert_not_called()


def test_oauth_connection_reuses_the_credential_from_the_dialog(
    dialog_handler, mocker
):
    from app.remote.profiles import RemoteProfile

    browser = _remote_browser()
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.task_queue_manager.plugin_manager.get_remote_schemes.return_value = [
        "gdrive"
    ]
    profile = RemoteProfile("Drive", "gdrive", "", 0)
    dialog = MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.get_connection.return_value = (profile, "dialog-credential")
    dialog.remembers_password.return_value = False
    mocker.patch(
        "ui.remote_connection_dialog.RemoteConnectionDialog",
        return_value=dialog,
    )
    browser.remote_sessions.requires_oauth.return_value = True
    authorize = mocker.patch(
        "ui.remote_oauth_dialog.authorize_remote_profile",
        return_value="other-credential",
    )
    remember = mocker.patch.object(dialog_handler, "_remember_remote_password")

    dialog_handler.open_remote_connection_dialog()

    browser.remote_sessions.saved_password.assert_not_called()
    authorize.assert_not_called()
    browser.remote_sessions.open.assert_called_once_with(
        profile, "dialog-credential"
    )
    remember.assert_not_called()
    browser.open_remote_path.assert_called_once_with("gdrive://Drive/")


def test_set_remote_sharing_opens_share_dialog_with_open_session(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry(
        RemoteEntry("hello.txt", "gdrive://Work/hello.txt", False, 5)
    )
    filesystem = MagicMock()
    browser.remote_sessions.get.return_value = filesystem
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.RemoteShareDialog")
    dialog_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
    log_action = mocker.patch("app.dialog_handler.action_logger.log_action")

    result = dialog_handler.set_remote_sharing("gdrive://Work/hello.txt")

    assert result is True
    browser.remote_sessions.get.assert_called_once_with("gdrive", "Work")
    dialog_class.assert_called_once_with(
        dialog_handler.main_window,
        path="gdrive://Work/hello.txt",
        filesystem=filesystem,
    )
    dialog_class.return_value.exec.assert_called_once()
    log_action.assert_called_once_with(
        "share", path="gdrive://Work/hello.txt"
    )


def test_set_remote_sharing_reports_a_closed_session(dialog_handler, mocker):
    browser = _remote_browser_with_entry(
        RemoteEntry("hello.txt", "gdrive://Work/hello.txt", False, 5)
    )
    browser.remote_sessions.get.return_value = None
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.RemoteShareDialog")

    result = dialog_handler.set_remote_sharing("gdrive://Work/hello.txt")

    assert result is False
    warning.assert_called_once()
    dialog_class.assert_not_called()


def test_set_remote_sharing_rejects_the_remote_root(dialog_handler, mocker):
    browser = _remote_browser_with_entry()
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.RemoteShareDialog")

    result = dialog_handler.set_remote_sharing("gdrive://Work/")

    assert result is False
    warning.assert_called_once()
    dialog_class.assert_not_called()


def test_set_remote_sharing_reports_a_missing_entry(dialog_handler, mocker):
    browser = _remote_browser_with_entry()
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.RemoteShareDialog")

    result = dialog_handler.set_remote_sharing("gdrive://Work/missing.txt")

    assert result is False
    warning.assert_called_once()
    dialog_class.assert_not_called()


def test_delete_remote_items_uses_trash_for_supported_provider(
    dialog_handler, mocker
):
    paths = ["gdrive://Work/docs/a.txt", "gdrive://Work/docs/sub"]
    browser = _remote_browser()
    filesystem = MagicMock()
    filesystem.capabilities.return_value = frozenset(
        {Capability.REMOTE_TRASH}
    )
    filesystem.supports.return_value = True
    filesystem.trash = MagicMock()
    browser.remote_sessions.get.return_value = filesystem
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.ui_state_provider.get_selected_paths.return_value = paths
    browser.active_panel_widget.file_view.ensure_session.return_value = True
    question = mocker.patch(
        "app.dialog_handler.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )
    log_action = mocker.patch("app.dialog_handler.action_logger.log_action")

    dialog_handler.delete_selected_item()

    browser.remote_sessions.get.assert_called_once_with("gdrive", "Work")
    assert "trash" in question.call_args.args[2].casefold()
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.REMOTE_OPERATION
    assert task.source_paths == paths
    assert task.options == {"action": "trash"}
    log_action.assert_called_once_with("trash", paths=paths)
    browser.clear_selection.assert_called_once()


def test_delete_remote_items_uses_permanent_delete_for_ftp_provider(
    dialog_handler, mocker
):
    paths = ["ftp://Work/docs/a.txt"]
    browser = _remote_browser()
    filesystem = MagicMock()
    filesystem.capabilities.return_value = frozenset()
    filesystem.supports.return_value = False
    browser.remote_sessions.get.return_value = filesystem
    dialog_handler.main_window.folder_browser = browser
    dialog_handler.ui_state_provider.get_selected_paths.return_value = paths
    browser.active_panel_widget.file_view.ensure_session.return_value = True
    question = mocker.patch(
        "app.dialog_handler.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    )

    dialog_handler.delete_selected_item()

    assert "permanently" in question.call_args.args[2].casefold()
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.options == {"action": "delete"}


def test_set_remote_trash_opens_dialog_for_supported_session(
    dialog_handler, mocker
):
    browser = _remote_browser()
    filesystem = MagicMock()
    filesystem.capabilities.return_value = frozenset(
        {Capability.REMOTE_TRASH}
    )
    filesystem.supports.return_value = True
    browser.remote_sessions.get.return_value = filesystem
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.RemoteTrashDialog")
    log_action = mocker.patch("app.dialog_handler.action_logger.log_action")

    result = dialog_handler.set_remote_trash("gdrive://Work/")

    assert result is True
    browser.remote_sessions.get.assert_called_once_with("gdrive", "Work")
    dialog_class.assert_called_once_with(
        dialog_handler.main_window,
        filesystem=filesystem,
    )
    dialog_class.return_value.exec.assert_called_once()
    browser.refresh_all_views.assert_called_once()
    log_action.assert_called_once_with("trash", path="gdrive://Work/")


def test_set_remote_trash_reports_closed_and_unsupported_sessions(
    dialog_handler, mocker
):
    browser = _remote_browser()
    browser.remote_sessions.get.return_value = None
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.RemoteTrashDialog")

    assert dialog_handler.set_remote_trash("gdrive://Work/") is False
    warning.assert_called_once()
    dialog_class.assert_not_called()

    warning.reset_mock()
    filesystem = MagicMock()
    filesystem.capabilities.return_value = frozenset()
    filesystem.supports.return_value = False
    browser.remote_sessions.get.return_value = filesystem
    assert dialog_handler.set_remote_trash("ftp://Work/") is False
    warning.assert_called_once()
    assert "trash" in warning.call_args.args[2].casefold()
    dialog_class.assert_not_called()


def test_set_remote_trash_rejects_non_remote_locations(dialog_handler):
    browser = _remote_browser()
    dialog_handler.main_window.folder_browser = browser

    assert dialog_handler.set_remote_trash("/tmp/file.txt") is False
    browser.remote_sessions.get.assert_not_called()


def test_set_remote_versions_opens_history_dialog_for_supported_file(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry(
        RemoteEntry(
            "report.txt",
            "gdrive://Work/report.txt",
            False,
            5,
            "2026-01-02 03:04:05",
        )
    )
    filesystem = MagicMock()
    filesystem.capabilities.return_value = frozenset(
        {Capability.REMOTE_VERSIONS}
    )
    filesystem.supports.return_value = True
    browser.remote_sessions.get.return_value = filesystem
    dialog_handler.main_window.folder_browser = browser
    dialog_class = mocker.patch("app.dialog_handler.RemoteVersionsDialog")
    log_action = mocker.patch("app.dialog_handler.action_logger.log_action")

    result = dialog_handler.set_remote_versions("gdrive://Work/report.txt")

    assert result is True
    browser.remote_sessions.get.assert_called_once_with("gdrive", "Work")
    dialog_class.assert_called_once_with(
        dialog_handler.main_window,
        filesystem=filesystem,
        path="gdrive://Work/report.txt",
    )
    dialog_class.return_value.exec.assert_called_once()
    browser.refresh_all_views.assert_called_once()
    log_action.assert_called_once_with(
        "versions", path="gdrive://Work/report.txt"
    )


def test_open_remote_versions_is_an_alias_for_set_remote_versions(
    dialog_handler, mocker
):
    mocker.patch.object(dialog_handler, "set_remote_versions", return_value=True)

    assert dialog_handler.open_remote_versions("gdrive://Work/report.txt") is True
    dialog_handler.set_remote_versions.assert_called_once_with(
        "gdrive://Work/report.txt"
    )


def test_set_remote_versions_rejects_dirs_closed_and_unsupported_sessions(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry(
        RemoteEntry("docs", "gdrive://Work/docs", True, 0)
    )
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.RemoteVersionsDialog")

    assert dialog_handler.set_remote_versions("gdrive://Work/docs") is False
    warning.assert_called_once()
    assert "files" in warning.call_args.args[2].casefold()
    browser.remote_sessions.get.assert_not_called()
    dialog_class.assert_not_called()

    browser = _remote_browser_with_entry(
        RemoteEntry("report.txt", "gdrive://Work/report.txt", False, 5)
    )
    browser.remote_sessions.get.return_value = None
    dialog_handler.main_window.folder_browser = browser
    warning.reset_mock()

    assert dialog_handler.set_remote_versions("gdrive://Work/report.txt") is False
    warning.assert_called_once()
    assert "not open" in warning.call_args.args[2].casefold()
    dialog_class.assert_not_called()

    filesystem = MagicMock()
    filesystem.capabilities.return_value = frozenset()
    filesystem.supports.return_value = False
    browser.remote_sessions.get.return_value = filesystem
    warning.reset_mock()

    assert dialog_handler.set_remote_versions("gdrive://Work/report.txt") is False
    warning.assert_called_once()
    assert "version history" in warning.call_args.args[2].casefold()
    dialog_class.assert_not_called()


def test_set_remote_versions_rejects_missing_entries_and_non_remote_paths(
    dialog_handler, mocker
):
    browser = _remote_browser_with_entry()
    dialog_handler.main_window.folder_browser = browser
    warning = mocker.patch("app.dialog_handler.QMessageBox.warning")
    dialog_class = mocker.patch("app.dialog_handler.RemoteVersionsDialog")

    assert dialog_handler.set_remote_versions("gdrive://Work/missing.txt") is False
    warning.assert_called_once()
    assert "not found" in warning.call_args.args[2].casefold()

    warning.reset_mock()
    assert dialog_handler.set_remote_versions("/tmp/report.txt") is False
    browser.remote_sessions.get.assert_not_called()
    dialog_class.assert_not_called()


def test_synchronize_remote_folders_ensures_sessions_and_queues_sync(
    dialog_handler, mocker
):
    browser = dialog_handler.main_window.folder_browser
    active_view = browser.active_panel_widget.file_view
    inactive_view = browser.get_inactive_panel_widget.return_value.file_view
    left_path = "ftp://Work/left"
    right_path = "ftp://Backup/right"
    active_view.get_current_path.return_value = left_path
    inactive_view.get_current_path.return_value = right_path
    active_view.ensure_session.return_value = True
    inactive_view.ensure_session.return_value = True
    left_panel = (
        dialog_handler.ui_state_provider.folder_browser
        .get_left_panel_widget.return_value
    )
    right_panel = (
        dialog_handler.ui_state_provider.folder_browser
        .get_right_panel_widget.return_value
    )
    left_panel.file_view.get_current_path.return_value = left_path
    right_panel.file_view.get_current_path.return_value = right_path

    dialog_class = mocker.patch("app.dialog_handler.SyncDialog")
    instance = dialog_class.return_value
    instance.exec.return_value = QDialog.DialogCode.Accepted
    options = {"two_way": True, "delete": True}
    instance.get_options.return_value = options

    dialog_handler.synchronize_directories()

    active_view.ensure_session.assert_called_once_with()
    inactive_view.ensure_session.assert_called_once_with()
    dialog_class.assert_called_once_with(
        dialog_handler.main_window, left_path, right_path
    )
    task = dialog_handler.task_queue_manager.add_task.call_args.args[0]
    assert task.type == TaskType.SYNC
    assert task.source_paths == [left_path]
    assert task.destination_path == right_path
    assert task.options == options


def test_synchronize_remote_folders_stops_when_session_is_cancelled(
    dialog_handler, mocker
):
    browser = dialog_handler.main_window.folder_browser
    active_view = browser.active_panel_widget.file_view
    active_view.get_current_path.return_value = "ftp://Work/left"
    active_view.ensure_session.return_value = False
    left_panel = (
        dialog_handler.ui_state_provider.folder_browser
        .get_left_panel_widget.return_value
    )
    right_panel = (
        dialog_handler.ui_state_provider.folder_browser
        .get_right_panel_widget.return_value
    )
    left_panel.file_view.get_current_path.return_value = "ftp://Work/left"
    right_panel.file_view.get_current_path.return_value = "/tmp/right"
    dialog_class = mocker.patch("app.dialog_handler.SyncDialog")

    dialog_handler.synchronize_directories()

    dialog_class.assert_not_called()
    dialog_handler.task_queue_manager.add_task.assert_not_called()
