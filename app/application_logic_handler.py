import fnmatch
import functools
import logging
import os
import posixpath
import subprocess
import platform
import time

from PyQt6.QtCore import QObject, Qt, QTimer
from PyQt6.QtWidgets import QMessageBox

from app.admin_relaunch import (
    RELAUNCH_ACK_ARGUMENT,
    AdminRelaunchError,
    create_ack_path,
    is_elevated,
    launch_with_privileges,
    read_ack_pid,
    read_log_tail,
    remove_ack,
    uses_startup_ack,
)
from app.checksum_files import write_local_checksum
from app.task_queue_manager import Task, TaskType, TaskStatus
from app.translation_manager import translation_manager
from app.remote.paths import (
    RemotePathError,
    build_remote_path,
    is_remote_path,
    parse_remote_path,
)
from app.file_association_manager import FileAction
from utils.dialogs import show_error_message, show_info_message
from utils.select_dialog import SelectDialog


RELAUNCH_ACK_TIMEOUT_SECONDS = 120
RELAUNCH_POLL_INTERVAL_MS = 250
RELAUNCH_LOG_PATH = os.path.join("logs", "relaunch.log")


def handle_error(func):
    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)
        except Exception as e:
            logging.exception(f"An unexpected error occurred in {func.__name__}: {e}")
            # Access notification_manager through the dialog_handler which is guaranteed to exist
            if self.dialog_handler and hasattr(self.dialog_handler.main_window, 'notification_manager'):
                show_error_message(self.dialog_handler.main_window.notification_manager, translation_manager.translate("Global", "Error"), str(e))
            else:
                # Fallback for early errors before full initialization
                QMessageBox.critical(None, translation_manager.translate("Global", "Critical Error"), str(e))
    return wrapper


class ApplicationLogicHandler(QObject):
    def __init__(self, main_window, file_manager, file_comparator, favorites_manager, directory_synchronizer, theme_manager, ui_state_provider, dialog_handler, settings_handler, background_task_manager, task_queue_manager, file_association_manager=None):
        super().__init__()
        self.main_window = main_window
        self.file_manager = file_manager
        self.file_comparator = file_comparator
        self.favorites_manager = favorites_manager
        self.directory_synchronizer = directory_synchronizer
        self.theme_manager = theme_manager
        self.ui_state_provider = ui_state_provider
        self.dialog_handler = dialog_handler
        self.settings_handler = settings_handler
        self.background_task_manager = background_task_manager
        self.task_queue_manager = task_queue_manager
        self.file_association_manager = file_association_manager
        
        self.task_queue_manager.task_completed.connect(self._on_task_completed)

    def initialize_ui_plugins(self):
        """
        Initializes all UI extension plugins.
        """
        ui_plugins = self.task_queue_manager.plugin_manager.get_ui_extension_plugins()
        for plugin in ui_plugins:
            try:
                plugin.initialize(self.main_window)
                logging.info(f"Initialized UI plugin: {plugin.name}")
            except Exception as e:
                logging.error(f"Failed to initialize UI plugin {plugin.name}: {e}")

    def _on_task_completed(self, task):
        if task.status != TaskStatus.FINISHED:
            return

        if task.type == TaskType.CALCULATE_SIZE:
            path = task.source_paths[0]
            size = task.result
            self.ui_state_provider.folder_browser.update_directory_size(path, size)
        elif (
            task.type == TaskType.REMOTE_OPERATION
            and task.options.get("action") == "directory_size"
            and isinstance(task.result, dict)
        ):
            path = task.result.get("path")
            size = task.result.get("size")
            if path is not None and size is not None:
                self.ui_state_provider.folder_browser.update_directory_size(
                    path, size
                )
        elif (
            task.type == TaskType.REMOTE_OPERATION
            and task.options.get("action") == "calculate_checksum"
            and isinstance(task.result, dict)
        ):
            self.dialog_handler.show_checksum_results(
                task.source_paths,
                task.result,
                task.options.get("show_in_dialog", True),
            )
        elif (
            task.type == TaskType.REMOTE_OPERATION
            and task.options.get("action") == "compare"
            and isinstance(task.result, dict)
        ):
            self.dialog_handler.show_comparison_result(
                task.source_paths, task.result
            )
        elif task.type == TaskType.CHECKSUM:
            self._save_local_checksum(task)

    def _save_local_checksum(self, task):
        if not task.options.get("save_to_file"):
            return
        if not task.source_paths or not isinstance(task.result, dict):
            return
        if not task.result:
            return
        path = task.source_paths[0]
        if is_remote_path(path):
            return
        try:
            write_local_checksum(path, task.result)
        except OSError as error:
            logging.exception("Could not save checksum file for %s", path)
            show_error_message(
                self.main_window.notification_manager,
                translation_manager.translate(
                    "ApplicationLogicHandler",
                    "Could not save checksum file",
                ),
                translation_manager.translate(
                    "ApplicationLogicHandler",
                    "Could not save checksum file for '{path}': {error}",
                ).format(path=path, error=error),
            )

    def _execute_external_command(self, command_template: str, file_path: str):
        try:
            if "%f" in command_template:
                # Ensure the file path is quoted to handle spaces
                if '"%f"' in command_template or "'%f'" in command_template:
                    # User has already quoted, just replace
                    command = command_template.replace("%f", file_path)
                else:
                    # User has not quoted, add quotes automatically
                    command = command_template.replace("%f", f'"{file_path}"')
            elif "%d" in command_template:
                 # Ensure the directory path is quoted to handle spaces
                if '"%d"' in command_template or "'%d'" in command_template:
                    command = command_template.replace("%d", file_path)
                else:
                    command = command_template.replace("%d", f'"{file_path}"')
            else:
                # Fallback for commands that don't use placeholders, just append the path
                command = f'{command_template} "{file_path}"'

            logging.info(f"Executing external command: {command}")
            subprocess.Popen(command, shell=True)
        except Exception as e:
            logging.error(f"Failed to execute command '{command_template}' for file {file_path}: {e}")
            show_error_message(
                self.dialog_handler.main_window.notification_manager,
                translation_manager.translate("Global", "Error"),
                translation_manager.translate(
                    "ApplicationLogicHandler", "Failed to execute command: {error}"
                ).format(error=e),
            )

    def _open_with_system_default(self, file_path):
        """Launch ``file_path`` with the program associated by the OS."""
        system = platform.system()
        if system == 'Windows':
            os.startfile(file_path)
            return

        command = ('open', file_path) if system == 'Darwin' else ('xdg-open', file_path)
        status = subprocess.call(command)
        if status != 0:
            raise RuntimeError(
                translation_manager.translate(
                    "ApplicationLogicHandler",
                    "{command} exited with status {status} for {path}",
                ).format(
                    command=command[0], status=status, path=file_path
                )
            )

    def _show_system_open_error(self, error):
        logging.error(f"Failed to open file with system default: {error}")
        show_error_message(
            self.dialog_handler.main_window.notification_manager,
            translation_manager.translate("Global", "Error"),
            translation_manager.translate(
                "ApplicationLogicHandler", "Failed to open file: {error}"
            ).format(error=error),
        )

    @handle_error
    def open_file_with_system_default(self, file_path):
        """Open a file with the program associated with its type in the OS."""
        if not file_path:
            return
        if is_remote_path(file_path):
            # A remote URL cannot be handed to the operating system. The
            # internal viewer gets a downloaded copy instead.
            self.dialog_handler.open_remote_file(file_path, edit=False)
            return
        if not os.path.exists(file_path):
            return

        if os.path.isdir(file_path):
            return

        try:
            self._open_with_system_default(file_path)
        except Exception as error:
            self._show_system_open_error(error)

    @handle_error
    def open_file(self, file_path):
        """
        Opens a file based on file associations.
        """
        if not file_path:
            return
        if is_remote_path(file_path):
            # Local associations may point at a system command, so remote
            # files always use the internal viewer.
            self.dialog_handler.open_remote_file(file_path, edit=False)
            return
        if not os.path.exists(file_path):
            return

        if os.path.isdir(file_path):
            return

        if not self.file_association_manager:
            logging.warning("FileAssociationManager not initialized. Falling back to internal viewer.")
            self.dialog_handler.show_file_viewer_dialog()
            return

        action, command = self.file_association_manager.get_action_for_file(file_path)
        
        logging.info(f"Opening file: {file_path} with action: {action}, command: {command}")

        if action == FileAction.INTERNAL_VIEWER:
            self.dialog_handler.show_file_viewer_dialog()
        elif action == FileAction.INTERNAL_EDITOR:
            self.dialog_handler.show_file_editor_dialog()
        elif action == FileAction.SYSTEM_DEFAULT:
            try:
                self._open_with_system_default(file_path)
            except Exception as e:
                self._show_system_open_error(e)
                
        elif action == FileAction.CUSTOM_COMMAND:
            if command:
                self._execute_external_command(command, file_path)
            else:
                logging.warning(f"No command defined for custom action on {file_path}")
                show_error_message(
                    self.dialog_handler.main_window.notification_manager,
                    translation_manager.translate("Global", "Error"),
                    translation_manager.translate(
                        "ApplicationLogicHandler",
                        "No command defined for this file type.",
                    ),
                )

    @handle_error
    def open_terminal_in_path(self, path):
        if not path or not os.path.isdir(path):
            logging.warning(f"Cannot open terminal: Invalid path '{path}'")
            return

        use_default = self.settings_handler.settings_manager.get_setting("use_default_terminal", True)
        
        if use_default:
            command_template = self.settings_handler.settings_manager.get_default_terminal_command()
        else:
            command_template = self.settings_handler.settings_manager.get_setting("custom_terminal_command")
            
        if command_template:
            self._execute_external_command(command_template, path)
        else:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("MenuPanel", "Configuration Error"),
                translation_manager.translate("MenuPanel", "Terminal command is empty."),
            )

    @handle_error
    def open_admin_terminal_in_path(self, path):
        if not path or not os.path.isdir(path):
            logging.warning(f"Cannot open admin terminal: Invalid path '{path}'")
            return

        use_default = self.settings_handler.settings_manager.get_setting("use_default_admin_terminal", True)
        
        if use_default:
            command_template = self.settings_handler.settings_manager.get_default_admin_terminal_command()
        else:
            command_template = self.settings_handler.settings_manager.get_setting("custom_admin_terminal_command")
            
        if command_template:
            self._execute_external_command(command_template, path)
        else:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("MenuPanel", "Configuration Error"),
                translation_manager.translate(
                    "MenuPanel", "Admin terminal command is empty."
                ),
            )

    @handle_error
    def relaunch_as_admin(self, checked=False):
        """Restart QuickFile with elevated privileges.

        A running instance keeps its tasks; the elevated copy would share the
        same files, so the user has to wait for them to finish. The session
        state is saved before spawning so the closing window cannot overwrite
        it after the new instance starts.
        """
        if is_elevated():
            show_info_message(
                self.main_window,
                translation_manager.translate(
                    "ApplicationLogicHandler", "Relaunch with Administrator Rights"
                ),
                translation_manager.translate(
                    "ApplicationLogicHandler",
                    "QuickFile is already running with administrator rights.",
                ),
            )
            return

        if getattr(self.task_queue_manager, "active_tasks", None):
            show_info_message(
                self.main_window,
                translation_manager.translate(
                    "ApplicationLogicHandler", "Relaunch with Administrator Rights"
                ),
                translation_manager.translate(
                    "ApplicationLogicHandler",
                    "Wait for running tasks to finish before relaunching.",
                ),
            )
            return

        answer = QMessageBox.question(
            self.main_window,
            translation_manager.translate(
                "ApplicationLogicHandler", "Relaunch with Administrator Rights"
            ),
            translation_manager.translate(
                "ApplicationLogicHandler",
                "Relaunch QuickFile with administrator rights?\n\n"
                "The current window will close and QuickFile will start again "
                "with elevated privileges. Your system will ask for "
                "authorization.",
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        persist_state = getattr(self.main_window, "persist_session_state", None)
        if callable(persist_state):
            persist_state()

        ack_path = create_ack_path() if uses_startup_ack() else None
        try:
            process = launch_with_privileges(
                extra_args=(
                    [f"{RELAUNCH_ACK_ARGUMENT}{ack_path}"] if ack_path else []
                ),
                log_path=RELAUNCH_LOG_PATH,
            )
        except AdminRelaunchError as error:
            show_error_message(
                self.main_window.notification_manager,
                translation_manager.translate("Global", "Error"),
                self._admin_relaunch_error_message(error),
            )
            return

        if process is None or ack_path is None:
            self.main_window.close()
            return

        self.main_window.statusBar().showMessage(
            translation_manager.translate(
                "ApplicationLogicHandler",
                "Waiting for administrator authorization...",
            )
        )
        deadline = time.monotonic() + RELAUNCH_ACK_TIMEOUT_SECONDS
        QTimer.singleShot(
            RELAUNCH_POLL_INTERVAL_MS,
            lambda: self._poll_relaunch(process, ack_path, deadline),
        )

    def _poll_relaunch(self, process, ack_path, deadline, elevated_started=False):
        """Hide while the elevated instance runs, then restore this window.

        The original process stays alive as the parent of ``pkexec``. When the
        elevated window is closed the launcher exits and this window comes
        back with the same panels and session state instead of leaving the
        user without a running application.
        """
        exit_code = process.poll()
        if exit_code is not None:
            if elevated_started:
                self._return_from_elevated_mode()
            else:
                self._remove_ack(ack_path)
                self.main_window.statusBar().clearMessage()
            # A clean exit without an acknowledgement means the elevated
            # instance ran and was closed; it is not a relaunch failure.
            if exit_code != 0:
                self._report_relaunch_exit(exit_code)
            return

        # A complete acknowledgement contains a pid; an empty or partially
        # written file means the elevated process is still starting.
        if not elevated_started and read_ack_pid(ack_path) is not None:
            elevated_started = True
            self._remove_ack(ack_path)
            self._enter_elevated_mode()

        # The startup timeout only covers authorization and startup. Once the
        # elevated window is up it may stay open as long as the user needs.
        if not elevated_started and time.monotonic() >= deadline:
            self._remove_ack(ack_path)
            process.terminate()
            self.main_window.statusBar().clearMessage()
            show_error_message(
                self.main_window.notification_manager,
                translation_manager.translate("Global", "Error"),
                translation_manager.translate(
                    "ApplicationLogicHandler",
                    "Timed out waiting for the elevated QuickFile to start.",
                ),
            )
            return

        QTimer.singleShot(
            RELAUNCH_POLL_INTERVAL_MS,
            lambda: self._poll_relaunch(
                process, ack_path, deadline, elevated_started
            ),
        )

    def _enter_elevated_mode(self):
        """Hide this window and keep the process alive for the return trip."""
        self.main_window.statusBar().clearMessage()
        self.main_window.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.main_window.hide()

    def _return_from_elevated_mode(self):
        """Show the original window again after the elevated instance exits."""
        self.main_window.statusBar().clearMessage()
        self.main_window.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, True)
        refresh = getattr(
            self.main_window.folder_browser, "refresh_all_views", None
        )
        if callable(refresh):
            refresh()
        self.main_window.show()
        self.main_window.raise_()
        self.main_window.activateWindow()

    def _report_relaunch_exit(self, exit_code):
        if exit_code in (126, 127):
            message = translation_manager.translate(
                "ApplicationLogicHandler",
                "Administrator authorization was cancelled or denied.",
            )
        else:
            message = translation_manager.translate(
                "ApplicationLogicHandler",
                "The elevated QuickFile did not start (exit code {code}).",
            ).format(code=exit_code)
            details = read_log_tail(RELAUNCH_LOG_PATH)
            if details:
                message = f"{message}\n\n{details}"
        show_error_message(
            self.main_window.notification_manager,
            translation_manager.translate("Global", "Error"),
            message,
        )

    def _remove_ack(self, ack_path):
        remove_ack(ack_path)

    def _admin_relaunch_error_message(self, error):
        if error.reason == "pkexec-not-found":
            return translation_manager.translate(
                "ApplicationLogicHandler",
                "The 'pkexec' program was not found. Install polkit or start "
                "QuickFile with administrator rights manually.",
            )
        if error.reason == "unsupported-platform":
            return translation_manager.translate(
                "ApplicationLogicHandler",
                "This platform does not support relaunching with "
                "administrator rights.",
            )
        return translation_manager.translate(
            "ApplicationLogicHandler",
            "Could not start QuickFile with administrator rights: {error}",
        ).format(error=error.detail or error.reason)

    def _remote_action_blocked(
        self, include_active_path=True, include_inactive_path=False
    ):
        """Stops a local-file operation when the panel shows a remote path.

        Browsing, transfers, favorites and the create/rename/delete actions
        have their own remote handlers. Every other operation still refuses
        to pass ``ftp://...`` to ``os`` and to local plugins.
        """
        paths = []
        selected_paths = self.ui_state_provider.get_selected_paths()
        if isinstance(selected_paths, (list, tuple, set)):
            paths.extend(
                path for path in selected_paths if isinstance(path, str)
            )
        if include_active_path:
            active_path = self.ui_state_provider.get_active_panel_path()
            if isinstance(active_path, str) and active_path:
                paths.append(active_path)
        if include_inactive_path:
            inactive_path = self.ui_state_provider.get_inactive_panel_path()
            if isinstance(inactive_path, str) and inactive_path:
                paths.append(inactive_path)
        if not any(is_remote_path(path) for path in paths):
            return False

        show_info_message(
            self.main_window,
            translation_manager.translate(
                "ApplicationLogicHandler", "Remote Connection"
            ),
            translation_manager.translate(
                "ApplicationLogicHandler",
                "This operation is not supported for remote files yet.",
            ),
        )
        return True

    @handle_error
    def open_terminal_here(self, checked=False):
        if self._remote_action_blocked():
            return
        current_path = self.ui_state_provider.get_active_panel_path()
        self.open_terminal_in_path(current_path)

    @handle_error
    def open_admin_terminal_here(self, checked=False):
        if self._remote_action_blocked():
            return
        current_path = self.ui_state_provider.get_active_panel_path()
        self.open_admin_terminal_in_path(current_path)

    @handle_error
    def _handle_f3_key(self, checked=False):
        selected_path = self.ui_state_provider.get_current_selected_path()
        if not selected_path:
            return
        if is_remote_path(selected_path):
            self.dialog_handler.show_file_viewer_dialog()
            return
        if self._remote_action_blocked(include_active_path=False):
            return
        if not os.path.isfile(selected_path):
            return  # Silently ignore if not a file

        use_internal = self.settings_handler.settings_manager.get_setting("use_internal_viewer", True)
        if use_internal:
            self.dialog_handler.show_file_viewer_dialog()
        else:
            viewer_command = self.settings_handler.settings_manager.get_setting("viewer_command", "xdg-open %f")
            self._execute_external_command(viewer_command, selected_path)

    @handle_error
    def _handle_f4_key(self, checked=False):
        selected_path = self.ui_state_provider.get_current_selected_path()
        if not selected_path:
            return
        if is_remote_path(selected_path):
            self.dialog_handler.show_file_editor_dialog()
            return
        if self._remote_action_blocked(include_active_path=False):
            return
        if not os.path.isfile(selected_path):
            return  # Silently ignore if not a file

        use_internal = self.settings_handler.settings_manager.get_setting("use_internal_editor", True)
        if use_internal:
            self.dialog_handler.show_file_editor_dialog()
        else:
            editor_command = self.settings_handler.settings_manager.get_setting("editor_command", "xdg-open %f")
            self._execute_external_command(editor_command, selected_path)

    @handle_error
    def change_owner(self, checked=False):
        selected_path = self.ui_state_provider.get_current_selected_path()
        if not selected_path:
            raise ValueError(translation_manager.translate("MenuPanel", "No file or folder selected."))
        if is_remote_path(selected_path):
            self.dialog_handler.set_remote_ownership(selected_path)
            return
        if self._remote_action_blocked():
            return

        plugin = self.task_queue_manager.plugin_manager.get_attribute_editor_plugin()
        if plugin:
            plugin.open_editor(selected_path, self.main_window)
        else:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("MenuPanel", "Not Supported"),
                translation_manager.translate(
                    "MenuPanel", "Attribute editing is not supported on this system."
                ),
            )

    @handle_error
    def change_permissions(self, checked=False):
        selected_path = self.ui_state_provider.get_current_selected_path()
        if not selected_path:
            raise ValueError(
                translation_manager.translate(
                    "MenuPanel", "No file or folder selected."
                )
            )
        if is_remote_path(selected_path):
            self.dialog_handler.set_remote_permissions(selected_path)
            return
        show_info_message(
            self.main_window,
            translation_manager.translate(
                "ApplicationLogicHandler", "Change Permissions"
            ),
            translation_manager.translate(
                "ApplicationLogicHandler",
                "Changing permissions is only supported for remote files.",
            ),
        )

    def set_permissions(self, checked=False):
        self.change_permissions(checked)

    @handle_error
    def share_selected_item(self, checked=False):
        selected_path = self.ui_state_provider.get_current_selected_path()
        if not selected_path:
            raise ValueError(
                translation_manager.translate(
                    "MenuPanel", "No file or folder selected."
                )
            )
        if is_remote_path(selected_path):
            self.dialog_handler.set_remote_sharing(selected_path)
            return
        show_info_message(
            self.main_window,
            translation_manager.translate("ApplicationLogicHandler", "Share"),
            translation_manager.translate(
                "ApplicationLogicHandler",
                "Sharing is only supported for remote files.",
            ),
        )

    @handle_error
    def open_remote_trash(self, checked=False):
        selected_path = self.ui_state_provider.get_current_selected_path()
        path = selected_path if is_remote_path(selected_path) else None
        if path is None:
            active_path = self.ui_state_provider.get_active_panel_path()
            if is_remote_path(active_path):
                path = active_path
        if path:
            self.dialog_handler.set_remote_trash(path)
            return
        show_info_message(
            self.main_window,
            translation_manager.translate("ApplicationLogicHandler", "Trash"),
            translation_manager.translate(
                "ApplicationLogicHandler",
                "Trash is only supported for remote files.",
            ),
        )

    @handle_error
    def open_remote_versions(self, checked=False):
        selected_path = self.ui_state_provider.get_current_selected_path()
        path = selected_path if is_remote_path(selected_path) else None
        if path is None:
            active_path = self.ui_state_provider.get_active_panel_path()
            if is_remote_path(active_path):
                path = active_path
        if path:
            self.dialog_handler.set_remote_versions(path)
            return
        show_info_message(
            self.main_window,
            translation_manager.translate(
                "ApplicationLogicHandler", "Version History"
            ),
            translation_manager.translate(
                "ApplicationLogicHandler",
                "Version history is only supported for remote files.",
            ),
        )

    @handle_error
    def update_status_bar_path(self, path):
        self.main_window.statusBar().showMessage(path)

    @handle_error
    def start_file_search(self, checked=False):
        self.dialog_handler.start_search()

    @handle_error
    def add_favorite(self, checked=False):
        # Remote locations are stored as plain URLs; they never reach local
        # path helpers. Passwords are not part of the address.
        current_path = self.ui_state_provider.get_active_panel_path()
        if current_path:
            self.favorites_manager.add_favorite(current_path)
            self.main_window.statusBar().showMessage(
                translation_manager.translate("MenuPanel", "Added to favorites: {path}").format(
                    path=current_path
                )
            )

    @handle_error
    def open_favorites_dialog(self, checked=False):
        self.dialog_handler.open_favorites_dialog()

    @handle_error
    def create_new_file(self, current_dir=None, checked=False):
        self.dialog_handler.create_new_file(current_dir)

    @handle_error
    def create_new_directory(self, current_dir=None, checked=False):
        self.dialog_handler.create_new_directory(current_dir)

    @handle_error
    def copy_selected_item(self, checked=False):
        self.dialog_handler.copy_selected_item()

    @handle_error
    def move_selected_item(self, checked=False):
        self.dialog_handler.move_selected_item()

    @handle_error
    def delete_selected_item(self, checked=False):
        self.dialog_handler.delete_selected_item()

    @handle_error
    def rename_selected_item(self, checked=False):
        self.dialog_handler.rename_selected_item()

    @handle_error
    def open_remote_connection_dialog(self, checked=False):
        self.dialog_handler.open_remote_connection_dialog()

    @handle_error
    def switch_remote_profile(self, checked=False):
        self.dialog_handler.switch_remote_profile()

    @handle_error
    def manage_saved_passwords(self, checked=False):
        self.dialog_handler.manage_saved_passwords()

    @handle_error
    def lock_saved_passwords(self, checked=False):
        self.dialog_handler.lock_saved_passwords()

    @handle_error
    def manage_ssh_host_keys(self, checked=False):
        self.dialog_handler.manage_ssh_host_keys()

    def manage_ftps_certificates(self, checked=False):
        self.dialog_handler.manage_ftps_certificates()

    @handle_error
    def open_general_settings_dialog(self, checked=False):
        new_settings = self.dialog_handler.open_general_settings_dialog()
        if new_settings:
            self.settings_handler.apply_general_settings(new_settings)

    @handle_error
    def open_shortcuts_dialog(self, checked=False):
        self.dialog_handler.open_shortcuts_dialog()

    @handle_error
    def show_properties_dialog(self, checked=False, parent=None):
        self.dialog_handler.show_properties_dialog(checked, parent)

    @handle_error
    @handle_error
    def check_for_updates(self, checked=False):
        """Ask GitHub for the latest release without blocking the window."""
        self.dialog_handler.check_for_updates()

    def show_about_dialog(self, checked=False):
        self.dialog_handler.show_about_dialog()

    @handle_error
    def show_select_dialog(self, checked=False):
        """Shows a dialog to select files by pattern."""
        logging.debug("show_select_dialog: Opening select dialog.")
        dialog = SelectDialog(self.settings_handler.settings_manager, self.main_window)
        if not dialog.exec():
            logging.debug("show_select_dialog: Dialog cancelled.")
            return

        options = dialog.get_selection_options()
        logging.debug(f"show_select_dialog: Options received: {options}")
        pattern = options["pattern"]
        case_sensitive = options["case_sensitive"]
        only_files = options["only_files"]

        active_view_wrapper = self.ui_state_provider.get_active_panel_view()
        if not active_view_wrapper:
            logging.warning("show_select_dialog: No active view found.")
            return

        # Clear existing selection before applying new one
        if hasattr(active_view_wrapper, 'clear_selection'):
            logging.debug("show_select_dialog: Clearing existing selection.")
            active_view_wrapper.clear_selection()

        model = active_view_wrapper.model
        if not model:
            logging.warning("show_select_dialog: No model found for the active view.")
            return

        match_pattern = pattern if case_sensitive else pattern.lower()
        paths_to_select = []

        for row in range(model.rowCount()):
            index = model.index(row, 0)
            if not index.isValid():
                continue

            if not hasattr(model, 'filePath') or not hasattr(model, 'isDir') or not hasattr(model, 'fileName'):
                logging.error("The model is missing required methods: filePath, isDir, or fileName.")
                break

            file_name = model.fileName(index)
            # Exclude the parent directory ".." from selection
            if file_name == "..":
                continue

            if only_files and model.isDir(index):
                continue

            file_name_to_match = file_name if case_sensitive else file_name.lower()

            if fnmatch.fnmatch(file_name_to_match, match_pattern):
                paths_to_select.append(model.filePath(index))

        logging.debug(f"show_select_dialog: Found {len(paths_to_select)} matching paths: {paths_to_select}")

        if paths_to_select:
            if hasattr(active_view_wrapper, 'select_items_by_paths'):
                logging.debug("show_select_dialog: Calling 'select_items_by_paths' on the active view.")
                active_view_wrapper.select_items_by_paths(paths_to_select)
            else:
                logging.error("The active view does not support 'select_items_by_paths'.")
        else:
            logging.debug("show_select_dialog: No paths to select.")

    def _show_comparison_error(self, key):
        show_error_message(
            self.dialog_handler.main_window.notification_manager,
            translation_manager.translate("Global", "Error"),
            translation_manager.translate("MenuPanel", key),
        )

    @staticmethod
    def _other_panel_remote_path(path1, other_panel_path):
        if is_remote_path(path1):
            try:
                parsed = parse_remote_path(path1)
            except RemotePathError:
                return None
            if parsed is None:
                return None
            name = posixpath.basename(parsed.path.rstrip("/"))
        else:
            name = os.path.basename(path1)
        if not name:
            return None
        if is_remote_path(other_panel_path):
            try:
                other = parse_remote_path(other_panel_path)
            except RemotePathError:
                return None
            if other is None:
                return None
            return build_remote_path(
                other.scheme,
                other.profile,
                posixpath.join(other.path, name),
            )
        candidate = os.path.join(other_panel_path, name)
        if not os.path.exists(candidate):
            return None
        return candidate

    def _other_panel_compare_path(self, path1, other_panel_path):
        if not is_remote_path(path1) and not is_remote_path(
            other_panel_path
        ):
            candidate = os.path.join(
                other_panel_path, os.path.basename(path1)
            )
            return candidate if os.path.exists(candidate) else None
        return self._other_panel_remote_path(path1, other_panel_path)

    def _compare_paths(self, path1, path2):
        if not is_remote_path(path1) and not is_remote_path(path2):
            if os.path.isfile(path1) and os.path.isfile(path2):
                self.dialog_handler._compare_files(path1, path2)
            elif os.path.isdir(path1) and os.path.isdir(path2):
                self.dialog_handler._compare_directories(path1, path2)
            else:
                self._show_comparison_error(
                    "Cannot compare a file with a directory."
                )
            return
        self.dialog_handler.compare_paths(path1, path2)

    @handle_error
    def compare_selected_items(self, checked=False):
        selected_paths = self.ui_state_provider.get_selected_paths()

        if len(selected_paths) == 2:
            path1, path2 = selected_paths
            self._compare_paths(path1, path2)
        elif len(selected_paths) == 1:
            path1 = selected_paths[0]
            other_panel_path = self.ui_state_provider.get_inactive_panel_path()
            if other_panel_path:
                path2 = self._other_panel_compare_path(
                    path1, other_panel_path
                )
                if path2 is None:
                    self._show_comparison_error(
                        "Item not found in the other panel."
                    )
                else:
                    self._compare_paths(path1, path2)
            else:
                self._show_comparison_error("No other panel active.")
        else:
            self._show_comparison_error(
                "Select exactly two items to compare, or one item to compare with the other panel."
            )

    @handle_error
    def create_archive(self, checked=False):
        if self._remote_action_blocked(include_active_path=False):
            return
        self.dialog_handler.create_archive()

    @handle_error
    def extract_archive(self, checked=False):
        if self._remote_action_blocked(include_active_path=False):
            return
        self.dialog_handler.extract_archive()

    @handle_error
    def synchronize_directories(self, checked=False):
        self.dialog_handler.synchronize_directories()

    @handle_error
    def calculate_checksum(self, checked=False):
        self.dialog_handler.calculate_checksum()

    @handle_error
    def calculate_directory_size(self, checked=False):
        path = self.ui_state_provider.get_current_selected_path()
        if path and is_remote_path(path):
            task = Task(
                TaskType.REMOTE_OPERATION,
                [path],
                options={"action": "directory_size"},
            )
            self.task_queue_manager.add_task(task)
            return
        if self._remote_action_blocked():
            return
        if path and os.path.isdir(path):
            task = Task(TaskType.CALCULATE_SIZE, [path])
            self.task_queue_manager.add_task(task)

    @handle_error
    def new_tab(self, checked=False):
        self.ui_state_provider.folder_browser.add_new_tab()

    @handle_error
    def close_tab(self, checked=False):
        self.ui_state_provider.folder_browser.close_current_tab()

    @handle_error
    def set_focus_on_path_edit(self, checked=False):
        if self.ui_state_provider.folder_browser.active_panel_widget:
            self.ui_state_provider.folder_browser.active_panel_widget.path_edit.setFocus()
            self.ui_state_provider.folder_browser.active_panel_widget.path_edit.selectAll()

    @handle_error
    def create_link(self, checked=False):
        source_path = self.ui_state_provider.get_current_selected_path()
        if not source_path:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("MenuPanel", "Warning"),
                translation_manager.translate(
                    "MenuPanel", "Please select a source file or directory."
                ),
            )
            return

        link_dir = self.ui_state_provider.get_inactive_panel_path()
        if not link_dir:
            link_dir = self.ui_state_provider.get_active_panel_path()

        source_is_remote = is_remote_path(source_path)
        link_dir_is_remote = is_remote_path(link_dir)
        if source_is_remote or link_dir_is_remote:
            if not (source_is_remote and link_dir_is_remote):
                QMessageBox.warning(
                    self.main_window,
                    translation_manager.translate(
                        "ApplicationLogicHandler", "Remote Connection"
                    ),
                    translation_manager.translate(
                        "ApplicationLogicHandler",
                        "Creating a symbolic link between local and remote locations is not supported.",
                    ),
                )
                return
            source_parsed = parse_remote_path(source_path)
            link_dir_parsed = parse_remote_path(link_dir)
            if (
                source_parsed is None
                or link_dir_parsed is None
                or source_parsed.scheme != link_dir_parsed.scheme
                or source_parsed.profile.casefold()
                != link_dir_parsed.profile.casefold()
            ):
                QMessageBox.warning(
                    self.main_window,
                    translation_manager.translate(
                        "ApplicationLogicHandler", "Remote Connection"
                    ),
                    translation_manager.translate(
                        "ApplicationLogicHandler",
                        "A remote symbolic link must stay on the same connection.",
                    ),
                )
                return
            self.dialog_handler.create_remote_symlink(source_path, link_dir)
            return

        plugin = self.task_queue_manager.plugin_manager.get_symlink_plugin()
        if plugin:
            plugin.create_link(source_path, link_dir, self.main_window)
            self.ui_state_provider.folder_browser.refresh_all_views()
        else:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("MenuPanel", "Not Supported"),
                translation_manager.translate(
                    "MenuPanel",
                    "Symlink creation is not supported on this system or no plugin is available.",
                ),
            )

    @handle_error
    def modify_symbolic_link(self, checked=False):
        if self._remote_action_blocked():
            return
        link_path = self.ui_state_provider.get_current_selected_path()
        if not link_path:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("MenuPanel", "Warning"),
                translation_manager.translate(
                    "MenuPanel", "Please select a symbolic link to modify."
                ),
            )
            return

        plugin = self.task_queue_manager.plugin_manager.get_symlink_plugin()
        if plugin:
            plugin.modify_link(link_path, self.main_window)
            self.ui_state_provider.folder_browser.refresh_all_views()
        else:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("MenuPanel", "Not Supported"),
                translation_manager.translate(
                    "MenuPanel",
                    "Symlink modification is not supported on this system or no plugin is available.",
                ),
            )

    @handle_error
    def refresh_all_views(self, checked=False):
        self.ui_state_provider.folder_browser.refresh_all_views()

    @handle_error
    def go_up_directory(self, checked=False):
        self.ui_state_provider.folder_browser.go_up_directory()

    @handle_error
    def toggle_toolbar_visibility(self, checked):
        self.main_window.mainToolbar.setVisible(checked)
        self.settings_handler.settings_manager.set_setting("toolbar_visible", checked)

    def _get_active_panel_path(self):
        return self.ui_state_provider.get_active_panel_path()
