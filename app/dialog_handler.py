import logging
import os
import posixpath
import subprocess

from PyQt6.QtWidgets import QDialog, QLineEdit, QMessageBox, QInputDialog

from app.action_logger import action_logger
from app.background_task_manager import BackgroundTaskManager
from app.external_tools import missing_tools
from app.plugin_ids import (
    CHECKSUM_PLUGIN_ID,
    COPY_PLUGIN_ID,
    DELETE_PLUGIN_ID,
    MOVE_PLUGIN_ID,
    SEARCH_PLUGIN_ID,
)
from app.plugin_system.api import Capability, supports_capability
from app.remote.documents import (
    RemoteDocumentCancelled,
    RemoteDocumentError,
    RemoteDocumentManager,
)
from app.remote.paths import (
    RemotePathError,
    build_remote_path,
    is_remote_path,
    parse_remote_path,
)
from app.remote.session import RemoteSessionError
from app.remote.ssh_config import profile_identity_file
from app.remote.ssh_keys import private_key_needs_passphrase
from app.remote.vault import RemoteVaultError, RemoteVaultLocked
from app.settings_manager import SettingsManager
from app.task_queue_manager import TaskQueueManager, Task, TaskType
from app.translation_manager import task_queued_message, translation_manager
from app.ui_state_provider import UIStateProvider
from favorites.favorites_manager import FavoritesManager
from file_operations.directory_synchronizer import DirectorySynchronizer
from file_operations.file_comparator import FileComparator
from file_operations.file_manager import FileManager
from file_operations.properties_manager import get_file_properties
from utils.about_dialog import AboutDialog
from utils.checksum_dialog import ChecksumDialog
from utils.checksum_result_dialog import ChecksumResultDialog
from utils.compare_dialog import CompareDialog
from utils.copy_dialog import CopyDialog
from utils.create_archive_dialog import CreateArchiveDialog
from utils.delete_dialog import DeleteDialog
from utils.favorites_dialog import FavoritesDialog
from utils.move_dialog import MoveDialog
from ui.remote_share_dialog import RemoteShareDialog
from ui.remote_trash_dialog import RemoteTrashDialog
from ui.remote_versions_dialog import RemoteVersionsDialog
from utils.remote_ownership_dialog import RemoteOwnershipDialog
from utils.remote_permissions_dialog import RemotePermissionsDialog
from utils.remote_transfer_dialog import RemoteTransferDialog
from utils.properties_dialog import PropertiesDialog
from utils.search_dialog import SearchDialog
from utils.settings_dialog import SettingsDialog
from utils.shortcuts_dialog import ShortcutsDialog
from utils.sync_dialog import SyncDialog
from utils.update_check_dialog import check_for_updates_interactive
from __version__ import __version__


_PROFILE_AUTH_CANCELLED = object()


class DialogHandler:
    def __init__(self, main_window, file_manager: FileManager, file_comparator: FileComparator,
                 favorites_manager: FavoritesManager, directory_synchronizer: DirectorySynchronizer, 
                 ui_state_provider: UIStateProvider, settings_manager: SettingsManager, 
                 background_task_manager: BackgroundTaskManager, task_queue_manager: TaskQueueManager = None, theme_manager=None):
        self.main_window = main_window
        self.file_manager = file_manager
        self.file_comparator = file_comparator
        self.favorites_manager = favorites_manager
        self.directory_synchronizer = directory_synchronizer
        self.ui_state_provider = ui_state_provider
        self.settings_manager = settings_manager
        self.background_task_manager = background_task_manager
        self.task_queue_manager = task_queue_manager
        self.theme_manager = theme_manager
        self._remote_document_manager = None
        self._active_search_task_id = None

    def _show_task_queued(self, task_type):
        self.main_window.statusBar().showMessage(task_queued_message(task_type))

    def _get_remote_document_manager(self):
        """Creates the manager that opens remote files through local plugins."""
        if self._remote_document_manager is not None:
            return self._remote_document_manager

        folder_browser = getattr(self.main_window, "folder_browser", None)
        sessions = getattr(folder_browser, "remote_sessions", None)
        if sessions is None:
            raise RemoteDocumentError(
                translation_manager.translate(
                    "DialogHandler", "Remote connections are not available."
                )
            )

        def ensure_session(parsed):
            getter = getattr(
                self.ui_state_provider, "get_active_panel_view", None
            )
            view = getter() if callable(getter) else None
            if view is not None and callable(
                getattr(view, "ensure_session", None)
            ):
                return view.ensure_session()
            return sessions.has_session(parsed.scheme, parsed.profile)

        plugin_manager = None
        if self.task_queue_manager is not None:
            plugin_manager = getattr(
                self.task_queue_manager, "plugin_manager", None
            )

        self._remote_document_manager = RemoteDocumentManager(
            sessions,
            plugin_manager,
            theme_manager=self.theme_manager,
            parent=self.main_window,
            ensure_session=ensure_session,
            status_callback=self._show_remote_document_status,
            error_callback=self._show_remote_document_error,
        )
        return self._remote_document_manager

    def _show_remote_document_status(self, message):
        status_bar = getattr(self.main_window, "statusBar", None)
        if callable(status_bar):
            status_bar().showMessage(message)

    def _show_remote_document_error(self, message):
        QMessageBox.warning(
            self.main_window,
            translation_manager.translate("DialogHandler", "Remote File"),
            message,
        )

    def open_remote_file(self, remote_url, edit=False):
        """Opens a remote file in the local viewer or editor."""
        action_logger.log_action(
            "edit_remote_file" if edit else "view_remote_file",
            path=remote_url,
        )
        try:
            manager = self._get_remote_document_manager()
            manager.open_with_progress(remote_url, edit=edit)
        except RemoteDocumentCancelled as error:
            self._show_remote_document_status(str(error))
        except RemoteDocumentError as error:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("DialogHandler", "Remote File"),
                str(error),
            )

    def shutdown_remote_documents(self):
        if self._remote_document_manager is not None:
            self._remote_document_manager.flush_pending_uploads()
            self._remote_document_manager.close_all()

    def show_about_dialog(self, checked=False):
        action_logger.log_action("show_about")
        dialog = AboutDialog(self.main_window)
        dialog.exec()

    def check_for_updates(self):
        """Check GitHub Releases in the background and report the result."""
        action_logger.log_action("check_for_updates")
        check_for_updates_interactive(
            self.main_window,
            __version__,
            channel=self.settings_manager.get_setting(
                "update_channel", "stable"
            ),
        )

    def show_file_viewer_dialog(self, checked=False):
        selected_path = self.ui_state_provider.get_current_selected_path()
        if is_remote_path(selected_path):
            self.open_remote_file(selected_path, edit=False)
            return
        if not selected_path or not os.path.isfile(selected_path):
            raise ValueError(translation_manager.translate("MenuPanel", "No file selected or selected item is a directory."))

        action_logger.log_action("view_file", path=selected_path)

        use_internal = self.settings_manager.get_setting("use_internal_viewer", True)

        if use_internal:
            viewer_plugin = self.task_queue_manager.plugin_manager.get_viewer_for_file(selected_path)
            if viewer_plugin:
                viewer_plugin.view_file(selected_path, self.theme_manager, self.main_window)
            else:
                QMessageBox.warning(
                    self.main_window,
                    translation_manager.translate("DialogHandler", "Viewer Not Found"),
                    translation_manager.translate(
                        "DialogHandler",
                        "No suitable built-in viewer plugin found for this file type.",
                    ),
                )
        else:
            command = self.settings_manager.get_setting("viewer_command")
            if not command:
                QMessageBox.warning(
                    self.main_window,
                    translation_manager.translate("DialogHandler", "Command Not Set"),
                    translation_manager.translate(
                        "DialogHandler",
                        "External viewer command is not configured in settings.",
                    ),
                )
                return

            try:
                full_command = command.replace("%f", f'"{selected_path}"')
                subprocess.Popen(full_command, shell=True)
            except Exception as e:
                QMessageBox.critical(
                    self.main_window,
                    translation_manager.translate("DialogHandler", "Error"),
                    translation_manager.translate(
                        "DialogHandler", "Failed to launch external viewer:\n{error}"
                    ).format(error=e),
                )

    def show_file_editor_dialog(self, checked=False):
        selected_path = self.ui_state_provider.get_current_selected_path()
        if is_remote_path(selected_path):
            self.open_remote_file(selected_path, edit=True)
            return
        if not selected_path or not os.path.isfile(selected_path):
            raise ValueError(translation_manager.translate("MenuPanel", "No file selected or selected item is a directory."))

        action_logger.log_action("edit_file", path=selected_path)

        editor_plugin = self.task_queue_manager.plugin_manager.get_editor_for_file(selected_path)
        
        if editor_plugin:
            editor_plugin.open_editor(selected_path, self.theme_manager, self.main_window)
        else:
             QMessageBox.warning(
                 self.main_window,
                 translation_manager.translate("DialogHandler", "Editor Not Found"),
                 translation_manager.translate(
                     "DialogHandler",
                     "No suitable built-in editor plugin found for this file type.",
                 ),
             )

    def show_properties_dialog(self, checked=False, parent=None):
        selected_path = self.ui_state_provider.get_current_selected_path()
        if not selected_path:
            raise ValueError(translation_manager.translate("MenuPanel", "No file or folder selected."))
        action_logger.log_action("show_properties", path=selected_path)
        if is_remote_path(selected_path):
            properties = self._get_remote_properties(selected_path)
        else:
            properties = get_file_properties(selected_path)

        dialog_parent = parent if parent else self.main_window
        
        if properties:
            PropertiesDialog(properties, dialog_parent).exec()
        else:
            raise ValueError(
                translation_manager.translate(
                    "DialogHandler", "Could not retrieve properties for: {path}"
                ).format(path=selected_path)
            )

    def _ensure_remote_session(self, browser):
        panel = getattr(browser, "active_panel_widget", None)
        view = getattr(panel, "file_view", None)
        ensure_session = getattr(view, "ensure_session", None)
        if callable(ensure_session) and not ensure_session():
            return False
        return True

    def _get_remote_entry(self, remote_url, ensure_session=True):
        parsed = parse_remote_path(remote_url)
        if parsed is None:
            return None
        browser = getattr(self.main_window, "folder_browser", None)
        sessions = getattr(browser, "remote_sessions", None)
        if sessions is None:
            return None
        if ensure_session and not self._ensure_remote_session(browser):
            return None
        parent = posixpath.dirname(parsed.path) or "/"
        name = posixpath.basename(parsed.path)
        if not name:
            return None
        try:
            entries = sessions.listdir(parsed.scheme, parsed.profile, parent)
        except Exception as error:  # noqa: BLE001 - reported as dialog error
            logging.warning(
                "Could not list remote parent of %s: %s", remote_url, error
            )
            raise
        for entry in entries:
            if getattr(entry, "name", None) == name:
                return entry
        return None

    def _get_remote_properties(self, remote_url):
        parsed = parse_remote_path(remote_url)
        if parsed is None:
            return None
        try:
            entry = self._get_remote_entry(remote_url)
        except Exception as error:  # noqa: BLE001 - shown in properties dialog
            return {
                "Full path": remote_url,
                "Error": translation_manager.translate(
                    "PropertiesDialog",
                    "Could not retrieve all properties: {error}",
                ).format(error=error),
            }
        if entry is None:
            if parsed.path == "/":
                return {"Full path": remote_url}
            return None

        properties = {
            "Full path": remote_url,
            "Size": translation_manager.translate(
                "PropertiesDialog", "{size} bytes"
            ).format(size=entry.size),
            "Modification date": entry.modified,
            "Permissions": entry.permissions,
            "Owner": entry.owner,
            "Group": entry.group,
        }
        if entry.is_symlink and entry.link_target:
            properties["Link target"] = entry.link_target
        return properties

    def _show_remote_warning(self, message):
        QMessageBox.warning(
            self.main_window,
            translation_manager.translate("DialogHandler", "Remote Connection"),
            message,
        )

    def _show_comparison_warning(self, message):
        QMessageBox.warning(
            self.main_window,
            translation_manager.translate("DialogHandler", "Comparison Error"),
            message,
        )

    def _resolve_remote_entry_for_dialog(self, remote_url):
        """Validates a remote URL and resolves its entry for an edit dialog."""
        parsed = parse_remote_path(remote_url)
        if parsed is None:
            return None
        if parsed.path == "/":
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler",
                    "The remote root cannot be changed.",
                )
            )
            return None
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is None:
            return None
        try:
            entry = self._get_remote_entry(remote_url)
        except Exception as error:  # noqa: BLE001 - shown as warning
            self._show_remote_warning(str(error))
            return None
        if entry is None:
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler", "Remote entry not found: {path}"
                ).format(path=remote_url)
            )
            return None
        return parsed, browser, entry

    def set_remote_permissions(self, remote_url):
        """Opens the permission dialog and queues a remote chmod operation."""
        resolved = self._resolve_remote_entry_for_dialog(remote_url)
        if resolved is None:
            return False
        _parsed, browser, entry = resolved

        dialog = RemotePermissionsDialog(
            self.main_window,
            path=remote_url,
            mode=entry.mode,
            permissions=entry.permissions,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        mode = dialog.get_mode()
        if mode is None:
            return False
        action_logger.log_action(
            "set_permissions", path=remote_url, mode=format(mode, "04o")
        )
        return self._queue_remote_operation(
            browser,
            "set_permissions",
            [remote_url],
            options={"mode": mode},
        )

    def change_remote_permissions(self, remote_url):
        return self.set_remote_permissions(remote_url)

    def set_remote_ownership(self, remote_url):
        """Opens the owner/group dialog and queues a remote chown operation."""
        resolved = self._resolve_remote_entry_for_dialog(remote_url)
        if resolved is None:
            return False
        parsed, browser, entry = resolved

        dialog = RemoteOwnershipDialog(
            self.main_window,
            path=remote_url,
            owner=entry.owner,
            group=entry.group,
            numeric_ids=parsed.scheme == "sftp",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        values = dialog.get_ownership()
        if values is None:
            return False
        new_owner, new_group = values
        options = {}
        if new_owner and new_owner != entry.owner:
            options["owner"] = new_owner
        if new_group and new_group != entry.group:
            options["group"] = new_group
        if not options:
            return False
        action_logger.log_action(
            "set_ownership",
            path=remote_url,
            owner=options.get("owner", ""),
            group=options.get("group", ""),
        )
        return self._queue_remote_operation(
            browser,
            "set_ownership",
            [remote_url],
            options=options,
        )

    def change_remote_ownership(self, remote_url):
        return self.set_remote_ownership(remote_url)

    def set_remote_sharing(self, remote_url):
        """Opens the sharing dialog for one remote entry."""
        resolved = self._resolve_remote_entry_for_dialog(remote_url)
        if resolved is None:
            return False
        parsed, browser, _entry = resolved
        filesystem = browser.remote_sessions.get(
            parsed.scheme, parsed.profile
        )
        if filesystem is None:
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler",
                    "Connection '{profile}' is not open.",
                ).format(profile=parsed.profile)
            )
            return False
        action_logger.log_action("share", path=remote_url)
        dialog = RemoteShareDialog(
            self.main_window,
            path=remote_url,
            filesystem=filesystem,
        )
        dialog.exec()
        return True

    def set_remote_trash(self, remote_url):
        """Opens the trash browser for the connection of a remote path."""
        parsed = parse_remote_path(remote_url)
        if parsed is None:
            return False
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is None:
            return False
        sessions = getattr(browser, "remote_sessions", None)
        if sessions is None:
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler", "Connection '{profile}' is not open."
                ).format(profile=getattr(parsed, "profile", ""))
            )
            return False
        filesystem = sessions.get(parsed.scheme, parsed.profile)
        if filesystem is None:
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler", "Connection '{profile}' is not open."
                ).format(profile=parsed.profile)
            )
            return False
        if not supports_capability(filesystem, Capability.REMOTE_TRASH):
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler",
                    "This remote file system does not support a trash.",
                )
            )
            return False
        action_logger.log_action("trash", path=remote_url)
        dialog = RemoteTrashDialog(
            self.main_window,
            filesystem=filesystem,
        )
        dialog.exec()
        refresh = getattr(browser, "refresh_all_views", None)
        if callable(refresh):
            refresh()
        return True

    def open_remote_trash(self, remote_url):
        """Alias for :meth:`set_remote_trash` used by the menu action."""
        return self.set_remote_trash(remote_url)

    def set_remote_versions(self, remote_url):
        """Opens the revision history browser for a remote file."""
        resolved = self._resolve_remote_entry_for_dialog(remote_url)
        if resolved is None:
            return False
        parsed, browser, entry = resolved
        if getattr(entry, "is_dir", False):
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler",
                    "Version history is only available for files.",
                )
            )
            return False
        filesystem = browser.remote_sessions.get(
            parsed.scheme, parsed.profile
        )
        if filesystem is None:
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler", "Connection '{profile}' is not open."
                ).format(profile=parsed.profile)
            )
            return False
        if not supports_capability(filesystem, Capability.REMOTE_VERSIONS):
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler",
                    "This remote file system does not support version history.",
                )
            )
            return False
        action_logger.log_action("versions", path=remote_url)
        dialog = RemoteVersionsDialog(
            self.main_window,
            filesystem=filesystem,
            path=remote_url,
        )
        dialog.exec()
        refresh = getattr(browser, "refresh_all_views", None)
        if callable(refresh):
            refresh()
        return True

    def open_remote_versions(self, remote_url):
        """Alias for :meth:`set_remote_versions` used by the menu action."""
        return self.set_remote_versions(remote_url)

    def open_remote_connection_dialog(self, checked=False):
        """Creates a remote profile and opens it in the active panel."""
        action_logger.log_action("open_remote_connection")

        browser = getattr(self.main_window, "folder_browser", None)
        if browser is None:
            return

        from ui.remote_connection_dialog import RemoteConnectionDialog

        schemes = []
        plugin_manager = None
        if self.task_queue_manager is not None:
            plugin_manager = getattr(
                self.task_queue_manager, "plugin_manager", None
            )
            if plugin_manager is not None:
                schemes = plugin_manager.get_remote_schemes()
        dialog = RemoteConnectionDialog(
            self.main_window,
            browser.remote_profiles,
            schemes,
            settings_manager=self.settings_manager,
            plugin_manager=plugin_manager,
            session_manager=browser.remote_sessions,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        profile, password = dialog.get_connection()
        if browser.remote_sessions.requires_oauth(profile.protocol) is True:
            from ui.remote_oauth_dialog import authorize_remote_profile

            # A credential returned by the dialog (for example after loading
            # Shared Drives) avoids a second browser authorization.
            if not password:
                try:
                    password = browser.remote_sessions.saved_password(profile)
                except RemoteVaultError:
                    password = None
                if password is None:
                    password = authorize_remote_profile(
                        self.main_window, browser.remote_sessions, profile
                    )
            if password is None:
                return
        try:
            browser.remote_sessions.open(profile, password)
        except RemoteSessionError as error:
            QMessageBox.critical(
                self.main_window,
                translation_manager.translate("DialogHandler", "Remote Connection"),
                str(error),
            )
            return

        if dialog.remembers_password() and password:
            self._remember_remote_password(browser, profile, password)

        path = build_remote_path(
            profile.protocol, profile.name, profile.start_path
        )
        browser.open_remote_path(path)

    def switch_remote_profile(self, checked=False):
        """Switches the active panel to another saved remote profile."""
        action_logger.log_action("switch_remote_profile")
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is None:
            return

        profiles = browser.remote_profiles.list_profiles()
        if not profiles:
            QMessageBox.information(
                self.main_window,
                translation_manager.translate("DialogHandler", "Remote Connection"),
                translation_manager.translate(
                    "DialogHandler", "No saved remote connection profiles."
                ),
            )
            return

        current_path = self.ui_state_provider.get_active_panel_path() or ""
        current_profile = ""
        if is_remote_path(current_path):
            try:
                parsed_current = parse_remote_path(current_path)
            except ValueError:
                parsed_current = None
            if parsed_current is not None:
                current_profile = parsed_current.profile.casefold()

        labels = [profile.name for profile in profiles]
        current_index = next(
            (
                index
                for index, profile in enumerate(profiles)
                if profile.name.casefold() == current_profile
            ),
            0,
        )
        choice, accepted = QInputDialog.getItem(
            self.main_window,
            translation_manager.translate(
                "DialogHandler", "Switch Remote Profile"
            ),
            translation_manager.translate(
                "DialogHandler", "Select a remote connection profile:"
            ),
            labels,
            current_index,
            False,
        )
        if not accepted:
            return
        try:
            profile = profiles[labels.index(choice)]
        except ValueError:
            return

        target_path = build_remote_path(
            profile.protocol, profile.name, profile.start_path
        )
        if current_profile and current_profile == profile.name.casefold():
            try:
                parsed_current = parse_remote_path(current_path)
            except ValueError:
                parsed_current = None
            if (
                parsed_current is not None
                and parsed_current.scheme == profile.protocol
            ):
                target_path = str(parsed_current)
        self._open_switched_profile(browser, profile, target_path)

    def _open_switched_profile(self, browser, profile, target_path):
        sessions = browser.remote_sessions
        if not sessions.has_session(profile.protocol, profile.name):
            credential = self._profile_credential(sessions, profile)
            if credential is None:
                return
            try:
                sessions.open(profile, credential)
            except RemoteSessionError as error:
                QMessageBox.critical(
                    self.main_window,
                    translation_manager.translate(
                        "DialogHandler", "Remote Connection"
                    ),
                    str(error),
                )
                return
        browser.open_remote_path(target_path)

    def _saved_profile_credential(self, sessions, profile):
        """Returns a stored secret, ``None`` or the cancelled sentinel."""
        try:
            return sessions.saved_password(profile)
        except RemoteVaultLocked:
            from ui.vault_password_dialog import ask_master_password

            master_password = ask_master_password(
                self.main_window, creating=False
            )
            if master_password is None:
                return _PROFILE_AUTH_CANCELLED
            try:
                return sessions.saved_password(profile, master_password)
            except RemoteVaultError as error:
                QMessageBox.warning(
                    self.main_window,
                    translation_manager.translate(
                        "DialogHandler", "Encrypted Vault"
                    ),
                    str(error),
                )
                return _PROFILE_AUTH_CANCELLED
        except RemoteVaultError as error:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate(
                    "DialogHandler", "Encrypted Vault"
                ),
                str(error),
            )
            return _PROFILE_AUTH_CANCELLED

    def _profile_credential(self, sessions, profile):
        """Obtains the credential needed to open a saved remote profile."""
        if sessions.requires_oauth(profile.protocol):
            stored = self._saved_profile_credential(sessions, profile)
            if stored is _PROFILE_AUTH_CANCELLED:
                return None
            if stored is not None:
                return stored
            from ui.remote_oauth_dialog import authorize_remote_profile

            return authorize_remote_profile(
                self.main_window, sessions, profile
            )
        if getattr(profile, "use_agent", False):
            return ""
        identity_file = profile_identity_file(profile)
        if identity_file and not private_key_needs_passphrase(identity_file):
            return ""
        stored = self._saved_profile_credential(sessions, profile)
        if stored is _PROFILE_AUTH_CANCELLED:
            return None
        if stored is not None:
            return stored
        if identity_file:
            prompt = translation_manager.translate(
                "DialogHandler", "Passphrase for '{profile}':"
            ).format(profile=profile.name)
        else:
            prompt = translation_manager.translate(
                "DialogHandler", "Password for '{profile}':"
            ).format(profile=profile.name)
        password, accepted = QInputDialog.getText(
            self.main_window,
            translation_manager.translate(
                "DialogHandler", "Remote Connection"
            ),
            prompt,
            QLineEdit.EchoMode.Password,
        )
        if not accepted:
            return None
        return password

    def _remember_remote_password(self, browser, profile, password):
        """Stores a remote password in the encrypted vault after connecting."""
        from ui.vault_password_dialog import ask_master_password

        sessions = browser.remote_sessions
        master_password = None
        if not sessions.vault_exists():
            master_password = ask_master_password(
                self.main_window, creating=True
            )
            if master_password is None:
                return
        elif not sessions.vault_unlocked():
            if not sessions.try_unlock_from_keychain():
                master_password = ask_master_password(
                    self.main_window, creating=False
                )
                if master_password is None:
                    return
        try:
            sessions.remember_password(
                profile, password, master_password
            )
        except RemoteVaultError as error:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("DialogHandler", "Encrypted Vault"),
                str(error),
            )

    def manage_saved_passwords(self):
        """Opens the dialog that manages the encrypted password vault."""
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is None:
            return

        from ui.vault_management_dialog import VaultManagementDialog

        dialog = VaultManagementDialog(
            self.main_window, browser.remote_sessions
        )
        dialog.exec()

    def lock_saved_passwords(self):
        """Locks the encrypted vault and forgets the in-memory data key."""
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is None:
            return
        browser.remote_sessions.lock_vault()

    def manage_ssh_host_keys(self):
        """Opens the dialog that lists and removes QuickFile trusted host keys."""
        from ui.known_hosts_dialog import KnownHostsDialog

        dialog = KnownHostsDialog(self.main_window)
        dialog.exec()

    def manage_ftps_certificates(self):
        """Opens the dialog that manages QuickFile trusted FTPS certificates."""
        from ui.known_certificates_dialog import KnownCertificatesDialog

        dialog = KnownCertificatesDialog(self.main_window)
        dialog.exec()

    def open_general_settings_dialog(self, checked=False):
        action_logger.log_action("open_settings")
        dialog = SettingsDialog(
            self.main_window,
            self.settings_manager,
            self.main_window.theme_manager,
            self.main_window.notification_manager,
            keychain=getattr(
                getattr(self.main_window, "folder_browser", None),
                "remote_keychain",
                None,
            ),
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_settings = dialog.get_settings()
            action_logger.log_action("save_settings", settings=new_settings)
            return new_settings
        return None

    def open_shortcuts_dialog(self, checked=False):
        action_logger.log_action("open_shortcuts")
        dialog = ShortcutsDialog(self.main_window, self.main_window.shortcuts_manager.shortcuts)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_shortcuts = dialog.get_shortcuts()
            action_logger.log_action("save_shortcuts", shortcuts=new_shortcuts)
            self.main_window.shortcuts_manager.apply_shortcuts_settings(new_shortcuts)

    @staticmethod
    def _comparison_display_name(path):
        if is_remote_path(path):
            try:
                parsed = parse_remote_path(path)
            except RemotePathError:
                return path
            if parsed is not None:
                return posixpath.basename(parsed.path.rstrip("/")) or parsed.path
        return os.path.basename(path)

    @staticmethod
    def _comparison_entry_kind(entry):
        if entry.is_symlink:
            return "other"
        if entry.is_dir:
            return "dir"
        return "file"

    def _ensure_compare_sessions(self, browser, paths):
        """Asks every panel owning one of the compared connections to connect."""
        wanted = []
        for path in paths:
            if not is_remote_path(path):
                continue
            try:
                parsed = parse_remote_path(path)
            except RemotePathError:
                continue
            if parsed is not None:
                wanted.append((parsed.scheme, parsed.profile.casefold()))
        if not wanted:
            return True

        panels = [
            getattr(browser, "active_panel_widget", None),
            browser.get_inactive_panel_widget(),
        ]
        views = []
        for panel in panels:
            if panel is None:
                continue
            view = getattr(panel, "file_view", None)
            if view is None:
                continue
            key = None
            getter = getattr(view, "get_current_path", None)
            if callable(getter):
                try:
                    current_path = getter()
                except Exception:  # noqa: BLE001 - panel may not be ready
                    current_path = None
                if isinstance(current_path, str):
                    try:
                        current = parse_remote_path(current_path)
                    except RemotePathError:
                        current = None
                    if current is not None:
                        key = (
                            current.scheme,
                            current.profile.casefold(),
                        )
            views.append((key, view))

        active_view = views[0][1] if views else None
        checked = set()
        for key in wanted:
            if key in checked:
                continue
            checked.add(key)
            candidates = [
                view for view_key, view in views if view_key == key
            ]
            if not candidates and active_view is not None:
                candidates = [active_view]
            for view in candidates:
                ensure = getattr(view, "ensure_session", None)
                if callable(ensure) and not ensure():
                    return False
        return True

    def _comparison_item_kind(self, path):
        if is_remote_path(path):
            try:
                parsed = parse_remote_path(path)
            except RemotePathError as error:
                self._show_remote_warning(str(error))
                return None
            if parsed is None:
                return None
            browser = getattr(self.main_window, "folder_browser", None)
            if browser is None:
                return None
            if parsed.path == "/":
                if not self._ensure_remote_session(browser):
                    return None
                return "dir"
            try:
                entry = self._get_remote_entry(
                    path, ensure_session=False
                )
            except Exception as error:  # noqa: BLE001 - shown as warning
                self._show_remote_warning(str(error))
                return None
            if entry is None:
                self._show_remote_warning(
                    translation_manager.translate(
                        "DialogHandler",
                        "Remote entry not found: {path}",
                    ).format(path=path)
                )
                return None
            return self._comparison_entry_kind(entry)

        if not os.path.exists(path):
            self._show_comparison_warning(
                translation_manager.translate(
                    "DialogHandler", "Item not found: {path}"
                ).format(path=path)
            )
            return None
        if os.path.islink(path):
            return "other"
        if os.path.isdir(path):
            return "dir"
        if os.path.isfile(path):
            return "file"
        return "other"

    def compare_paths(self, path1, path2):
        """Queues a safe comparison of files or directories.

        At least one path is remote (or the caller asks directly); every
        remote lookup stays in the provider and never touches ``os.path``.
        """
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is None:
            return False
        if not self._ensure_compare_sessions(browser, (path1, path2)):
            return False
        left_kind = self._comparison_item_kind(path1)
        if left_kind is None:
            return False
        right_kind = self._comparison_item_kind(path2)
        if right_kind is None:
            return False
        if left_kind not in ("file", "dir") or right_kind not in (
            "file",
            "dir",
        ):
            self._show_comparison_warning(
                translation_manager.translate(
                    "DialogHandler", "Cannot compare these items."
                )
            )
            return False
        if left_kind != right_kind:
            self._show_comparison_warning(
                translation_manager.translate(
                    "DialogHandler",
                    "Cannot compare a file with a directory.",
                )
            )
            return False

        action_logger.log_action(
            "compare", path1=path1, path2=path2
        )
        return self._queue_remote_operation(
            browser, "compare", [path1, path2]
        )

    def show_comparison_result(self, source_paths, result=None):
        if result is None and isinstance(source_paths, dict):
            result = source_paths
            source_paths = [
                result.get("left", ""),
                result.get("right", ""),
            ]
        if not isinstance(result, dict):
            return None
        paths = list(source_paths or [])
        left = result.get("left")
        if not isinstance(left, str) or not left:
            left = paths[0] if len(paths) > 0 else ""
        right = result.get("right")
        if not isinstance(right, str) or not right:
            right = paths[1] if len(paths) > 1 else ""

        if result.get("kind") == "directory":
            report = result.get("report")
            if not isinstance(report, dict):
                report = {}
            dialog = CompareDialog(
                self.main_window, report, left, right
            )
            dialog.exec()
            return dialog

        if result.get("kind") != "file":
            return None
        title = translation_manager.translate(
            "DialogHandler", "File Comparison Result"
        )
        if result.get("identical"):
            template = translation_manager.translate(
                "DialogHandler",
                "Files '{file1}' and '{file2}' are identical.",
            )
        else:
            template = translation_manager.translate(
                "DialogHandler",
                "Files '{file1}' and '{file2}' are different.",
            )
        message = template.format(
            file1=self._comparison_display_name(left),
            file2=self._comparison_display_name(right),
        )
        QMessageBox.information(self.main_window, title, message)
        return None

    def _compare_files(self, file1_path, file2_path):
        action_logger.log_action("compare_files", file1=file1_path, file2=file2_path)
        are_identical = self.file_comparator.compare_files(file1_path, file2_path)
        title = translation_manager.translate("DialogHandler", "File Comparison Result")
        if are_identical:
            message = translation_manager.translate("DialogHandler", "Files '{file1}' and '{file2}' are identical.").format(file1=self._comparison_display_name(file1_path), file2=self._comparison_display_name(file2_path))
            QMessageBox.information(self.main_window, title, message)
        else:
            message = translation_manager.translate("DialogHandler", "Files '{file1}' and '{file2}' are different.").format(file1=self._comparison_display_name(file1_path), file2=self._comparison_display_name(file2_path))
            QMessageBox.information(self.main_window, title, message)

    def _compare_directories(self, dir1_path, dir2_path):
        action_logger.log_action("compare_dirs", dir1=dir1_path, dir2=dir2_path)
        dircmp_obj = self.file_comparator.compare_directories(dir1_path, dir2_path)
        if dircmp_obj:
            report = self.file_comparator.get_directory_comparison_report(dircmp_obj)
            dialog = CompareDialog(self.main_window, report, dir1_path, dir2_path)
            dialog.exec()
        else:
            logging.error("Directory Comparison Error: Could not compare directories.")
            QMessageBox.critical(
                self.main_window,
                translation_manager.translate(
                    "DialogHandler", "Directory Comparison Error"
                ),
                translation_manager.translate(
                    "DialogHandler",
                    "Could not compare directories. Ensure both paths are valid directories.",
                ),
            )

    def open_favorites_dialog(self, checked=False):
        action_logger.log_action("open_favorites")
        favorites = self.favorites_manager.get_favorites()
        dialog = FavoritesDialog(favorites, self.main_window)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selected_favorite:
            selected = dialog.selected_favorite
            action_logger.log_action("navigate_favorite", path=selected)
            browser = self.ui_state_provider.folder_browser
            if is_remote_path(selected):
                browser.open_remote_path(selected)
            else:
                browser.navigate_to_path(selected)

    def create_archive(self, checked=False):
        paths_to_archive = self.ui_state_provider.get_selected_paths()
        if not paths_to_archive:
            raise ValueError(
                translation_manager.translate("DialogHandler", "No file/folder selected for archiving.")
            )

        if len(paths_to_archive) > 1:
            base_dir = self.ui_state_provider.get_active_panel_path()
        else:
            base_dir = os.path.dirname(paths_to_archive[0])

        dialog = CreateArchiveDialog(
            self.main_window,
            self.task_queue_manager.plugin_manager,
            base_dir,
            settings_manager=self.settings_manager,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = dialog.get_data()
            if data:
                archive_path = data["destination_path"]
                options = data["options"]

                action_logger.log_action("create_archive", sources=paths_to_archive, destination=archive_path, options=options)

                task = Task(TaskType.CREATE_ARCHIVE, source_paths=paths_to_archive, destination_path=archive_path, options=options)
                self.task_queue_manager.add_task(task)
                self._show_task_queued(TaskType.CREATE_ARCHIVE)
                self.ui_state_provider.folder_browser.refresh_all_views()
                self.ui_state_provider.folder_browser.clear_selection()

    def extract_archive(self, checked=False):
        selected_archive_path = self.ui_state_provider.get_current_selected_path()
        if not selected_archive_path:
            raise ValueError(
                translation_manager.translate("DialogHandler", "No archive file selected.")
            )
        
        # Find appropriate plugin for extraction based on file extension
        extract_plugin = self.task_queue_manager.plugin_manager.get_archiver_for_file(
            selected_archive_path, Capability.ARCHIVE_EXTRACT
        )
        if not extract_plugin:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("DialogHandler", "Extraction Error"),
                translation_manager.translate(
                    "DialogHandler",
                    "No suitable plugin found to extract this archive type.",
                ),
            )
            return

        # Check the host binaries before asking for a destination: queueing a
        # task that cannot run wastes the user's time and hides the real cause.
        missing = missing_tools(extract_plugin.metadata)
        if missing:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("DialogHandler", "Missing external tool"),
                self._missing_tools_message(extract_plugin, missing),
            )
            return

        extract_path, ok = QInputDialog.getText(self.main_window, translation_manager.translate("DialogHandler", "Extract Archive"), translation_manager.translate("DialogHandler", "Destination path:"), text=os.path.dirname(selected_archive_path))
        if ok and extract_path:
            action_logger.log_action("extract_archive", source=selected_archive_path, destination=extract_path)

            options = {'plugin_id': extract_plugin.metadata['id']} # Ustawiamy plugin_id
            task = Task(TaskType.EXTRACT_ARCHIVE, source_paths=[selected_archive_path], destination_path=extract_path, options=options)
            self.task_queue_manager.add_task(task)
            self._show_task_queued(TaskType.EXTRACT_ARCHIVE)
            self.ui_state_provider.folder_browser.refresh_all_views()
            self.ui_state_provider.folder_browser.clear_selection()

    @staticmethod
    def _missing_tools_message(plugin, missing) -> str:
        """Explain what to install, using the plugin's own wording for the tool."""
        metadata = getattr(plugin, "metadata", None) or {}
        plugin_name = metadata.get("name") or metadata.get("id", "")
        template = translation_manager.translate(
            "DialogHandler",
            "{plugin} requires an external tool: {tool}. Install one of: {executables}.",
        )

        return "\n\n".join(
            template.format(
                plugin=translation_manager.translate("PluginName", plugin_name),
                tool=status.requirement.name,
                executables=", ".join(status.requirement.executables),
            )
            for status in missing
        )

    def _available_checksum_algorithms(self):
        algorithms = set()
        plugin_manager = getattr(
            getattr(self.task_queue_manager, "plugin_manager", None),
            "get_checksum_plugins",
            None,
        )
        if callable(plugin_manager):
            for plugin in plugin_manager():
                algorithms.update(plugin.get_supported_algorithms())
        if not algorithms:
            raise ValueError(
                translation_manager.translate(
                    "DialogHandler", "No checksum plugins available."
                )
            )
        return sorted(algorithms)

    def _calculate_remote_checksum(self, remote_paths):
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is None:
            return False
        for remote_url in remote_paths:
            try:
                parsed = parse_remote_path(remote_url)
            except RemotePathError:
                parsed = None
            if parsed is None:
                self._show_remote_warning(
                    translation_manager.translate(
                        "DialogHandler", "Not a remote path: {path}"
                    ).format(path=remote_url)
                )
                return False
            try:
                entry = self._get_remote_entry(remote_url)
            except Exception as error:  # noqa: BLE001 - shown as warning
                self._show_remote_warning(str(error))
                return False
            if entry is None:
                self._show_remote_warning(
                    translation_manager.translate(
                        "DialogHandler",
                        "Remote entry not found: {path}",
                    ).format(path=remote_url)
                )
                return False
            if entry.is_dir:
                self._show_remote_warning(
                    translation_manager.translate(
                        "DialogHandler",
                        "Checksum can only be calculated for files.",
                    )
                )
                return False

        algorithms = self._available_checksum_algorithms()
        dialog = ChecksumDialog(
            self.main_window, list(remote_paths), algorithms
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        options = dialog.get_options()
        if options.get("algorithm") and not options.get("algorithms"):
            options["algorithms"] = [options["algorithm"]]
        action_logger.log_action(
            "calculate_checksum", paths=list(remote_paths), options=options
        )
        return self._queue_remote_operation(
            browser,
            "calculate_checksum",
            list(remote_paths),
            options=options,
        )

    def calculate_checksum(self, checked=False):
        selected_paths = self.ui_state_provider.get_selected_paths()
        if not selected_paths:
            raise ValueError(
                translation_manager.translate(
                    "DialogHandler",
                    "No file selected for checksum calculation.",
                )
            )

        remote_flags = [is_remote_path(path) for path in selected_paths]
        if any(remote_flags):
            if not all(remote_flags):
                QMessageBox.information(
                    self.main_window,
                    translation_manager.translate(
                        "DialogHandler", "Remote Connection"
                    ),
                    translation_manager.translate(
                        "DialogHandler",
                        "Calculating a checksum for a mix of local and remote files is not supported.",
                    ),
                )
                return
            self._calculate_remote_checksum(selected_paths)
            return

        files_only = [p for p in selected_paths if os.path.isfile(p)]
        if not files_only:
            raise ValueError(
                translation_manager.translate(
                    "DialogHandler",
                    "Checksum can only be calculated for files.",
                )
            )

        algorithms = self._available_checksum_algorithms()
        dialog = ChecksumDialog(self.main_window, files_only, algorithms)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            options = dialog.get_options()
            options['plugin_id'] = CHECKSUM_PLUGIN_ID
            if options.get("algorithm") and not options.get("algorithms"):
                options["algorithms"] = [options["algorithm"]]
            action_logger.log_action("calculate_checksum", paths=files_only, options=options)

            for file_path in files_only:
                task = Task(
                    TaskType.CHECKSUM,
                    source_paths=[file_path],
                    options=dict(options),
                )
                self.task_queue_manager.add_task(task)
            self._show_task_queued(TaskType.CHECKSUM)
            self.ui_state_provider.folder_browser.clear_selection()

    def _format_checksum_results(self, source_paths, result):
        lines = []
        if isinstance(result, dict) and isinstance(
            result.get("results"), dict
        ):
            entries = result["results"].items()
        else:
            path = source_paths[0] if source_paths else ""
            entries = [(path, result)]
        for path, digests in entries:
            if lines:
                lines.append("")
            lines.append(str(path))
            if isinstance(digests, dict):
                for algorithm, digest in digests.items():
                    lines.append(f"  {algorithm}: {digest}")
            else:
                lines.append(f"  {digests}")
        return "\n".join(lines)

    def show_checksum_results(
        self, source_paths, result, show_in_dialog=True
    ):
        if not show_in_dialog or not result:
            return None
        dialog = ChecksumResultDialog(
            self.main_window,
            translation_manager.translate(
                "ChecksumResultDialog", "Checksum Result"
            ),
            self._format_checksum_results(source_paths, result),
        )
        dialog.exec()
        return dialog

    def start_search(self, checked=False):
        current_path = self.ui_state_provider.get_active_panel_path()
        if not current_path:
            raise ValueError(
                translation_manager.translate("DialogHandler", "Cannot determine search path.")
            )

        dialog = SearchDialog(self.main_window, current_path)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        options = dialog.get_options()
        logging.debug(f"DialogHandler: Options from SearchDialog: {options}")
        query = options.get("file_name")
        start_path = options.get("start_path") or current_path
        options["start_path"] = start_path

        if not query:
            return

        action_logger.log_action("search", path=start_path, query=query, options=options)

        if is_remote_path(start_path):
            try:
                parsed = parse_remote_path(start_path)
            except RemotePathError as error:
                self._show_remote_warning(str(error))
                return
            if parsed is None:
                self._show_remote_warning(
                    translation_manager.translate(
                        "DialogHandler", "Not a remote path: {path}"
                    ).format(path=start_path)
                )
                return
            self._start_remote_search(str(parsed), options)
            return

        options['plugin_id'] = SEARCH_PLUGIN_ID
        self._active_search_task_id = None

        # Clear previous results and switch to search tab
        self.main_window.search_results_panel.clear_results()
        self.main_window.switchToSearchResultsTab()

        # Connect to the plugin's data event signal
        search_plugin = self.task_queue_manager.plugin_manager.get_plugin_by_id(SEARCH_PLUGIN_ID)
        if search_plugin:
            # Disconnect previous handlers to avoid duplicates
            try:
                search_plugin.data_event_received.disconnect()
            except TypeError: # Signal has no slots to disconnect
                pass
            search_plugin.data_event_received.connect(self._on_search_item_found)

        task = Task(TaskType.SEARCH, source_paths=[start_path], options=options)
        self.task_queue_manager.add_task(task)
        self._show_task_queued(TaskType.SEARCH)

    def _start_remote_search(self, start_url, options):
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is None:
            return False
        panel = getattr(browser, "active_panel_widget", None)
        view = getattr(panel, "file_view", None)
        ensure_session = getattr(view, "ensure_session", None)
        if callable(ensure_session) and not ensure_session():
            return False

        self.main_window.search_results_panel.clear_results()
        self.main_window.switchToSearchResultsTab()

        task_options = dict(options)
        task_options.pop("plugin_id", None)
        task_options["action"] = "search"
        task_options["start_path"] = start_url
        task = Task(
            TaskType.SEARCH,
            source_paths=[start_url],
            options=task_options,
        )
        self._active_search_task_id = task.id
        signal = getattr(self.task_queue_manager, "task_data_event", None)
        if signal is not None:
            try:
                signal.disconnect(self._on_remote_search_event)
            except (TypeError, RuntimeError):
                pass
            signal.connect(self._on_remote_search_event)
        self.task_queue_manager.add_task(task)
        self._show_task_queued(TaskType.SEARCH)
        return True

    def _on_search_item_found(self, task_id, event_name, payload):
        if event_name == "item_found":
            self.main_window.search_results_panel.add_search_result(payload['path'])

    def _on_remote_search_event(self, task_id, event_name, payload):
        if task_id != self._active_search_task_id:
            return
        if event_name != "item_found" or not isinstance(payload, dict):
            return
        path = payload.get("path")
        if isinstance(path, str) and path:
            self.main_window.search_results_panel.add_search_result(path)

    def synchronize_directories(self, checked=False):
        left_path = self.ui_state_provider.folder_browser.get_left_panel_widget().file_view.get_current_path()
        right_path = self.ui_state_provider.folder_browser.get_right_panel_widget().file_view.get_current_path()
        if not (left_path and right_path):
            raise ValueError(
                translation_manager.translate("DialogHandler", "Both panels must have valid paths for synchronization.")
            )
        if is_remote_path(left_path) or is_remote_path(right_path):
            browser = getattr(self.main_window, "folder_browser", None)
            if browser is None:
                return
            try:
                if not self._ensure_compare_sessions(
                    browser, (left_path, right_path)
                ):
                    return
            except RemotePathError as error:
                self._show_remote_warning(str(error))
                return

        dialog = SyncDialog(self.main_window, left_path, right_path)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            options = dialog.get_options()
            # Synchronisation runs in DirectorySynchronizer, not in a plugin,
            # so it deliberately has no plugin_id.
            action_logger.log_action("sync_dirs", source=left_path, destination=right_path, options=options)
            task = Task(TaskType.SYNC, source_paths=[left_path], destination_path=right_path, options=options)
            self.task_queue_manager.add_task(task)
            self._show_task_queued(TaskType.SYNC)

    def create_new_file(self, current_dir=None, checked=False):
        if not current_dir:
            current_dir = self.ui_state_provider.get_active_panel_path()
        if is_remote_path(current_dir):
            self._create_remote_file(current_dir)
            return
        name, ok = QInputDialog.getText(self.main_window, translation_manager.translate("DialogHandler", "New File"), translation_manager.translate("DialogHandler", "File name:"))
        if ok and name:
            action_logger.log_action("create_file", path=os.path.join(current_dir, name))
            message = self.file_manager.create_file(current_dir, name)
            self.main_window.statusBar().showMessage(message)
            self.ui_state_provider.folder_browser.refresh_all_views()

    def create_new_directory(self, current_dir=None, checked=False):
        if not current_dir:
            current_dir = self.ui_state_provider.get_active_panel_path()
        if is_remote_path(current_dir):
            self._create_remote_directory(current_dir)
            return
        name, ok = QInputDialog.getText(self.main_window, translation_manager.translate("DialogHandler", "New Folder"), translation_manager.translate("DialogHandler", "Folder name:"))
        if ok and name:
            action_logger.log_action("create_directory", path=os.path.join(current_dir, name))
            message = self.file_manager.create_directory(current_dir, name)
            self.main_window.statusBar().showMessage(message)
            self.ui_state_provider.folder_browser.refresh_all_views()

    def _remote_child_url(self, parent_url, name):
        parsed = parse_remote_path(parent_url)
        if parsed is None:
            raise ValueError(
                translation_manager.translate("DialogHandler", "Not a remote path: {path}").format(
                    path=parent_url
                )
            )
        return build_remote_path(
            parsed.scheme,
            parsed.profile,
            posixpath.join(parsed.path, name),
        )

    def _remote_name_is_invalid(self, name):
        if name in ("", ".", "..") or "/" in name or "\\" in name:
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("DialogHandler", "Invalid Name"),
                translation_manager.translate(
                    "DialogHandler",
                    "Enter a name without '/' or '\\'.",
                ),
            )
            return True
        return False

    def _queue_remote_operation(
        self,
        browser,
        action,
        source_paths,
        destination_path=None,
        clear_selection=False,
        options=None,
    ):
        panel = getattr(browser, "active_panel_widget", None)
        view = getattr(panel, "file_view", None)
        ensure_session = getattr(view, "ensure_session", None)
        if callable(ensure_session) and not ensure_session():
            return False

        task_options = {"action": action}
        if options:
            task_options.update(options)
        task = Task(
            TaskType.REMOTE_OPERATION,
            source_paths,
            destination_path,
            task_options,
        )
        self.task_queue_manager.add_task(task)
        self._show_task_queued(TaskType.REMOTE_OPERATION)
        if clear_selection:
            browser.clear_selection()
        return True

    def _create_remote_file(self, parent_url):
        name, ok = QInputDialog.getText(
            self.main_window,
            translation_manager.translate("DialogHandler", "New File"),
            translation_manager.translate("DialogHandler", "File name:"),
        )
        name = (name or "").strip()
        if not ok or self._remote_name_is_invalid(name):
            return
        target = self._remote_child_url(parent_url, name)
        action_logger.log_action("create_file", path=target)
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is not None:
            self._queue_remote_operation(browser, "create_file", [target])

    def _create_remote_directory(self, parent_url):
        name, ok = QInputDialog.getText(
            self.main_window,
            translation_manager.translate("DialogHandler", "New Folder"),
            translation_manager.translate("DialogHandler", "Folder name:"),
        )
        name = (name or "").strip()
        if not ok or self._remote_name_is_invalid(name):
            return
        target = self._remote_child_url(parent_url, name)
        action_logger.log_action("create_directory", path=target)
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is not None:
            self._queue_remote_operation(
                browser, "create_directory", [target]
            )

    def _rename_remote_item(self, selected_path):
        parsed = parse_remote_path(selected_path)
        if parsed is None or parsed.path == "/":
            return
        old_name = posixpath.basename(parsed.path)
        new_name, ok = QInputDialog.getText(
            self.main_window,
            translation_manager.translate("DialogHandler", "Rename"),
            translation_manager.translate("DialogHandler", "New name:"),
            text=old_name,
        )
        new_name = (new_name or "").strip()
        if not ok or new_name == old_name:
            return
        if self._remote_name_is_invalid(new_name):
            return
        target = build_remote_path(
            parsed.scheme,
            parsed.profile,
            posixpath.join(posixpath.dirname(parsed.path), new_name),
        )
        action_logger.log_action("rename", path=selected_path, new_name=new_name)
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is not None:
            self._queue_remote_operation(
                browser,
                "rename",
                [selected_path],
                destination_path=target,
                clear_selection=True,
            )

    def create_remote_symlink(self, target_url, link_dir_url):
        """Queues creation of a symbolic link on one remote connection."""
        target = parse_remote_path(target_url)
        link_dir = parse_remote_path(link_dir_url)
        if target is None or link_dir is None:
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler",
                    "Creating a symbolic link between local and remote locations is not supported.",
                )
            )
            return
        if (
            target.scheme != link_dir.scheme
            or target.profile.casefold() != link_dir.profile.casefold()
        ):
            self._show_remote_warning(
                translation_manager.translate(
                    "DialogHandler",
                    "A remote symbolic link must stay on the same connection.",
                )
            )
            return

        default_name = posixpath.basename(target.path) or target.profile
        name, ok = QInputDialog.getText(
            self.main_window,
            translation_manager.translate("DialogHandler", "Create Link"),
            translation_manager.translate("DialogHandler", "Link name:"),
            text=default_name,
        )
        name = (name or "").strip()
        if not ok or self._remote_name_is_invalid(name):
            return
        link_url = build_remote_path(
            link_dir.scheme,
            link_dir.profile,
            posixpath.join(link_dir.path, name),
        )
        if link_url == str(target):
            QMessageBox.warning(
                self.main_window,
                translation_manager.translate("DialogHandler", "Invalid Name"),
                translation_manager.translate(
                    "DialogHandler",
                    "The symbolic link must have a different name than its target.",
                ),
            )
            return
        action_logger.log_action(
            "create_symlink", link=link_url, target=str(target)
        )
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is not None:
            self._queue_remote_operation(
                browser,
                "create_symlink",
                [link_url],
                destination_path=str(target),
            )

    def _remote_paths_support_trash(self, selected_paths):
        if not selected_paths:
            return False
        first = parse_remote_path(selected_paths[0])
        if first is None:
            return False
        for remote_url in selected_paths[1:]:
            parsed = parse_remote_path(remote_url)
            if parsed is None:
                return False
            if (
                parsed.scheme != first.scheme
                or parsed.profile.casefold() != first.profile.casefold()
            ):
                return False
        browser = getattr(self.main_window, "folder_browser", None)
        sessions = getattr(browser, "remote_sessions", None)
        if sessions is None:
            return False
        filesystem = sessions.get(first.scheme, first.profile)
        if filesystem is None:
            return False
        return supports_capability(
            filesystem, Capability.REMOTE_TRASH
        ) and callable(getattr(filesystem, "trash", None))

    def _delete_remote_items(self, selected_paths):
        use_trash = self._remote_paths_support_trash(selected_paths)
        if use_trash:
            title = translation_manager.translate(
                "DialogHandler", "Move to Trash"
            )
            message = translation_manager.translate(
                "DialogHandler",
                "Move {count} remote item(s) to the trash?",
            ).format(count=len(selected_paths))
        else:
            title = translation_manager.translate(
                "DialogHandler", "Delete Remote Items"
            )
            message = translation_manager.translate(
                "DialogHandler",
                "Permanently delete {count} remote item(s)? Folders are deleted with their contents.",
            ).format(count=len(selected_paths))
        answer = QMessageBox.question(
            self.main_window,
            title,
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        action = "trash" if use_trash else "delete"
        action_logger.log_action(action, paths=selected_paths)
        browser = getattr(self.main_window, "folder_browser", None)
        if browser is not None:
            self._queue_remote_operation(
                browser,
                action,
                selected_paths,
                clear_selection=True,
            )

    def _transfer_to_or_from_remote(
        self, browser, source_paths, destination_path, move=False
    ):
        """Starts a remote transfer handled by ``RemoteTransferManager``.

        Supports download, upload and remote-to-remote copy/move. Returns
        ``True`` when the transfer was handled here, so the local copy/move
        dialog is not opened with ``ftp://`` paths. A move uses the same dialog
        and task type; the manager removes the source after all files arrive.
        """
        remote_sources = [is_remote_path(path) for path in source_paths]
        destination_is_remote = is_remote_path(destination_path)
        if not any(remote_sources) and not destination_is_remote:
            return False

        if any(remote_sources) and not all(remote_sources):
            QMessageBox.information(
                self.main_window,
                translation_manager.translate("DialogHandler", "Remote Connection"),
                translation_manager.translate(
                    "DialogHandler",
                    "Moving a mix of local and remote items is not supported."
                    if move
                    else "Copying a mix of local and remote items is not supported.",
                ),
            )
            return True

        if all(remote_sources) and destination_is_remote:
            direction = "remote"
            panels = [
                getattr(browser, "active_panel_widget", None),
                browser.get_inactive_panel_widget(),
            ]
        elif all(remote_sources):
            direction = "download"
            panels = [getattr(browser, "active_panel_widget", None)]
        else:
            direction = "upload"
            panels = [browser.get_inactive_panel_widget()]

        for panel in panels:
            view = getattr(panel, "file_view", None)
            ensure_session = getattr(view, "ensure_session", None)
            if callable(ensure_session) and not ensure_session():
                return True

        dialog = RemoteTransferDialog(
            self.main_window,
            source_paths,
            destination_path,
            self.task_queue_manager,
            self.background_task_manager,
            self.theme_manager,
            direction,
            move=move,
        )
        dialog.exec()

        if dialog.result() == QDialog.DialogCode.Accepted and not dialog.task:
            options = dialog.get_options()
            action_logger.log_action(
                dialog.action_name,
                sources=source_paths,
                destination=destination_path,
                options=options,
            )
            task = Task(
                TaskType.REMOTE_TRANSFER,
                source_paths,
                destination_path,
                options,
            )
            self.task_queue_manager.add_task(task)
            self._show_task_queued(TaskType.REMOTE_TRANSFER)
            browser.refresh_all_views()
            browser.clear_selection()
        elif dialog.result() == QDialog.DialogCode.Accepted and dialog.task:
            browser.refresh_all_views()
            browser.clear_selection()
        return True

    def copy_selected_item(self, checked=False):
        source_paths = self.ui_state_provider.get_selected_paths()
        if not source_paths:
            raise ValueError(
                translation_manager.translate("DialogHandler", "No file/folder selected for copying.")
            )
        destination_path = self.ui_state_provider.get_inactive_panel_path()
        if not destination_path:
            raise ValueError(
                translation_manager.translate("DialogHandler", "No inactive panel path to copy to.")
            )

        browser = getattr(self.main_window, "folder_browser", None)
        if browser is not None and self._transfer_to_or_from_remote(
            browser, source_paths, destination_path
        ):
            return

        dialog = CopyDialog(self.main_window, source_paths, destination_path, self.task_queue_manager, self.background_task_manager, self.theme_manager)
        dialog.exec()

        if dialog.result() == QDialog.DialogCode.Accepted and not dialog.task:
            options = dialog.get_options()
            options['plugin_id'] = COPY_PLUGIN_ID
            action_logger.log_action("copy", sources=source_paths, destination=destination_path, options=options)
            task = Task(TaskType.COPY, source_paths, destination_path, options)
            self.task_queue_manager.add_task(task)
            self._show_task_queued(TaskType.COPY)
            self.ui_state_provider.folder_browser.refresh_all_views()
            self.ui_state_provider.folder_browser.clear_selection()
        elif dialog.result() == QDialog.DialogCode.Accepted and dialog.task:
            self.ui_state_provider.folder_browser.refresh_all_views()
            self.ui_state_provider.folder_browser.clear_selection()

    def move_selected_item(self, checked=False):
        paths_to_move = self.ui_state_provider.get_selected_paths()
        if not paths_to_move:
            raise ValueError(
                translation_manager.translate("DialogHandler", "No file/folder selected for moving.")
            )
        destination_path = self.ui_state_provider.get_inactive_panel_path()
        if not destination_path:
            raise ValueError(
                translation_manager.translate("DialogHandler", "No inactive panel path to move to.")
            )

        browser = getattr(self.main_window, "folder_browser", None)
        if browser is not None and self._transfer_to_or_from_remote(
            browser, paths_to_move, destination_path, move=True
        ):
            return

        dialog = MoveDialog(self.main_window, paths_to_move, destination_path, self.task_queue_manager, self.background_task_manager, self.theme_manager)
        dialog.exec()

        if dialog.result() == QDialog.DialogCode.Accepted and not dialog.task:
            options = dialog.get_options()
            options['plugin_id'] = MOVE_PLUGIN_ID
            action_logger.log_action("move", sources=paths_to_move, destination=destination_path, options=options)
            task = Task(TaskType.MOVE, paths_to_move, destination_path, options)
            self.task_queue_manager.add_task(task)
            self._show_task_queued(TaskType.MOVE)
            self.ui_state_provider.folder_browser.refresh_all_views()
            self.ui_state_provider.folder_browser.clear_selection()
        elif dialog.result() == QDialog.DialogCode.Accepted and dialog.task:
            self.ui_state_provider.folder_browser.refresh_all_views()
            self.ui_state_provider.folder_browser.clear_selection()

    def delete_selected_item(self, checked=False):
        selected_paths = self.ui_state_provider.get_selected_paths()
        if not selected_paths:
            raise ValueError(
                translation_manager.translate("DialogHandler", "No file/folder selected for deletion.")
            )

        remote_flags = [is_remote_path(path) for path in selected_paths]
        if any(remote_flags):
            if not all(remote_flags):
                QMessageBox.information(
                    self.main_window,
                    translation_manager.translate("DialogHandler", "Remote Connection"),
                    translation_manager.translate(
                        "DialogHandler",
                        "Deleting a mix of local and remote items is not supported.",
                    ),
                )
                return
            self._delete_remote_items(selected_paths)
            return

        dialog = DeleteDialog(self.main_window, selected_paths, self.task_queue_manager, self.background_task_manager, self.theme_manager)
        dialog.exec()

        if dialog.result() == QDialog.DialogCode.Accepted and not dialog.task:
            options = dialog.get_options()
            options['plugin_id'] = DELETE_PLUGIN_ID
            action_logger.log_action("delete", paths=selected_paths, options=options)
            task = Task(TaskType.DELETE, selected_paths, options=options)
            self.task_queue_manager.add_task(task)
            self._show_task_queued(TaskType.DELETE)
            self.ui_state_provider.folder_browser.refresh_all_views()
            self.ui_state_provider.folder_browser.clear_selection()
        elif dialog.result() == QDialog.DialogCode.Accepted and dialog.task:
            self.ui_state_provider.folder_browser.refresh_all_views()
            self.ui_state_provider.folder_browser.clear_selection()

    def rename_selected_item(self, checked=False):
        selected_path = self.ui_state_provider.get_current_selected_path()
        if not selected_path:
            raise ValueError(
                translation_manager.translate("DialogHandler", "No file/folder selected for renaming.")
            )
        if is_remote_path(selected_path):
            self._rename_remote_item(selected_path)
            return
        old_name = os.path.basename(selected_path)
        new_name, ok = QInputDialog.getText(self.main_window, translation_manager.translate("DialogHandler", "Rename"), translation_manager.translate("DialogHandler", "New name:"), text=old_name)
        if ok and new_name:
            action_logger.log_action("rename", path=selected_path, new_name=new_name)
            message = self.file_manager.rename_item(selected_path, new_name)
            self.main_window.statusBar().showMessage(message)
            self.ui_state_provider.folder_browser.refresh_all_views()
