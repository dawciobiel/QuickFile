# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote directory view used by the existing browser panels.

The widget implements the same interface as a local ``AbstractFileView`` so
``PanelWidget`` and ``FolderBrowser`` can keep routing actions to the active
panel. Listing happens in a thread pool: the UI thread never waits for the
network, and a result that arrives after the user navigated elsewhere is
discarded.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import logging
import stat

from PyQt6.QtCore import (
    QModelIndex,
    QObject,
    QRunnable,
    Qt,
    QThreadPool,
    pyqtSignal,
)
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QInputDialog,
    QLineEdit,
    QMenu,
    QStyle,
    QTableView,
)

from app.column_widths import ColumnWidthPersistence
from app.plugin_system.api import RemoteAuthenticationError
from app.remote.paths import (
    build_remote_path,
    is_remote_path,
    parse_remote_path,
    remote_parent,
)
from app.remote.session import RemoteSessionError
from app.remote.ssh_config import profile_identity_file
from app.remote.ssh_keys import private_key_needs_passphrase
from app.remote.vault import RemoteVaultError, RemoteVaultLocked
from app.translation_manager import translation_manager
from plugins.base import AbstractFileSystemModel, AbstractFileView
from ui.remote_oauth_dialog import authorize_remote_profile
from ui.vault_password_dialog import ask_master_password
from utils.dialogs import show_error_message


def _format_size(value: int) -> str:
    if value is None:
        return ""
    amount = float(value)
    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while amount >= 1024 and index < len(units) - 1:
        amount /= 1024
        index += 1
    if index == 0:
        return f"{int(amount)} B"
    return f"{amount:.1f} {units[index]}"


class RemoteFileSystemModel(AbstractFileSystemModel):
    """Table model backed by ``RemoteEntry`` objects, not the local disk."""

    def __init__(
        self,
        parent=None,
        file_permissions_display_mode="symbolic",
        show_uid_column=True,
        show_gid_column=True,
        show_permissions_column=True,
    ):
        super().__init__(parent)
        self._current_path = "/"
        self._items = []
        self._entries = {}
        self._file_permissions_display_mode = file_permissions_display_mode
        self._show_permissions_column = show_permissions_column
        self._show_uid_column = show_uid_column
        self._show_gid_column = show_gid_column
        self._directory_sizes = {}
        self.insert_selected_items = set()

    def set_file_permissions_display_mode(self, mode):
        if self._file_permissions_display_mode != mode:
            self._file_permissions_display_mode = mode
            self.layoutChanged.emit()

    def set_show_permissions_column(self, show):
        if self._show_permissions_column != show:
            self._show_permissions_column = show
            self.layoutChanged.emit()

    def set_show_uid_column(self, show):
        if self._show_uid_column != show:
            self._show_uid_column = show
            self.layoutChanged.emit()

    def set_show_gid_column(self, show):
        if self._show_gid_column != show:
            self._show_gid_column = show
            self.layoutChanged.emit()

    def set_directory(self, path, entries):
        self.beginResetModel()
        self._current_path = path
        self._directory_sizes = {}
        self._entries = {entry.path: entry for entry in entries}
        items = []

        parsed = parse_remote_path(path)
        if parsed is not None:
            parent = build_remote_path(
                parsed.scheme,
                parsed.profile,
                remote_parent(parsed.path),
            )
            if parent != path:
                items.append(
                    (
                        "..",
                        parent,
                        True,
                        0,
                        "",
                        "",
                        False,
                        "",
                        False,
                        "",
                        "",
                        0,
                    )
                )

        for entry in sorted(entries, key=lambda item: (not item.is_dir, item.name.lower())):
            items.append(
                (
                    entry.name,
                    entry.path,
                    entry.is_dir,
                    entry.size,
                    entry.modified,
                    entry.permissions,
                    entry.is_symlink,
                    entry.link_target,
                    entry.is_broken_symlink,
                    entry.owner,
                    entry.group,
                    entry.mode,
                )
            )
        self._items = items
        self.endResetModel()

    def set_current_path(self, path):
        self._current_path = path

    def refresh(self):
        # The view owns the asynchronous reload; a model reset without data
        # would only flicker.
        pass

    def update_directory_size(self, path, size):
        self._directory_sizes[path] = size
        for row, item in enumerate(self._items):
            if item[1] == path and item[2]:
                index = self.index(row, 1)
                self.dataChanged.emit(
                    index, index, [Qt.ItemDataRole.DisplayRole]
                )
                break

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid():
            return 0
        return len(self._items)

    def columnCount(self, parent=QModelIndex()):
        if parent.isValid():
            return 0
        columns = 4
        if self._show_permissions_column:
            columns += 1
        if self._show_uid_column:
            columns += 1
        if self._show_gid_column:
            columns += 1
        return columns

    def column_key(self, section):
        base = ("name", "size", "type", "modified")
        if 0 <= section < len(base):
            return base[section]
        current = len(base)
        if self._show_permissions_column:
            if section == current:
                return "permissions"
            current += 1
        if self._show_uid_column:
            if section == current:
                return "owner"
            current += 1
        if self._show_gid_column:
            if section == current:
                return "group"
            current += 1
        return None

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.column() == 0:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None

        (
            name,
            path,
            is_dir,
            size,
            modified,
            permissions,
            is_symlink,
            link_target,
            is_broken_symlink,
            owner,
            group,
            mode,
        ) = self._items[index.row()]
        column_key = self.column_key(index.column())

        if role == Qt.ItemDataRole.ToolTipRole and is_symlink and link_target:
            return translation_manager.translate(
                "RemoteFileSystemModel", "Link target: {target}"
            ).format(target=link_target)

        if role == Qt.ItemDataRole.CheckStateRole and column_key == "name":
            if name == "..":
                return None
            return (
                Qt.CheckState.Checked
                if path in self.insert_selected_items
                else Qt.CheckState.Unchecked
            )

        if role == Qt.ItemDataRole.DecorationRole and column_key == "name":
            style = QApplication.style()
            if style is not None:
                if is_symlink:
                    pixmap = (
                        QStyle.StandardPixmap.SP_DirLinkIcon
                        if is_dir and not is_broken_symlink
                        else QStyle.StandardPixmap.SP_FileLinkIcon
                    )
                else:
                    pixmap = (
                        QStyle.StandardPixmap.SP_DirIcon
                        if is_dir
                        else QStyle.StandardPixmap.SP_FileIcon
                    )
                return style.standardIcon(pixmap)
            return None

        if role == Qt.ItemDataRole.TextAlignmentRole and column_key == "size":
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        if role == Qt.ItemDataRole.DisplayRole:
            if column_key == "name":
                return name
            if column_key == "size":
                if is_dir:
                    directory_size = self._directory_sizes.get(path)
                    return (
                        ""
                        if directory_size is None
                        else _format_size(directory_size)
                    )
                return _format_size(size)
            if column_key == "type":
                if is_symlink:
                    if is_broken_symlink:
                        return translation_manager.translate(
                            "RemoteFileSystemModel", "Broken Link"
                        )
                    if is_dir:
                        return translation_manager.translate(
                            "RemoteFileSystemModel", "Link to Folder"
                        )
                    return translation_manager.translate(
                        "RemoteFileSystemModel", "Link to File"
                    )
                return (
                    translation_manager.translate("RemoteFileSystemModel", "Folder")
                    if is_dir
                    else translation_manager.translate("RemoteFileSystemModel", "File")
                )
            if column_key == "modified":
                return modified
            if column_key == "permissions":
                if self._file_permissions_display_mode == "numeric":
                    return f"{mode:03o}" if mode else ""
                if len(permissions) == 9:
                    return permissions
                if mode:
                    return stat.filemode(stat.S_IFREG | mode)[1:]
                return permissions
            if column_key == "owner":
                return owner
            if column_key == "group":
                return group
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole or orientation != Qt.Orientation.Horizontal:
            return None
        labels = {
            "name": "Name",
            "size": "Size",
            "type": "Type",
            "modified": "Date Modified",
            "permissions": "Permissions",
            "owner": "Owner",
            "group": "Group",
        }
        column_key = self.column_key(section)
        if column_key is None:
            return None
        return translation_manager.translate(
            "RemoteFileSystemModel", labels[column_key]
        )

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if (
            role != Qt.ItemDataRole.CheckStateRole
            or not index.isValid()
            or index.column() != 0
            or not (0 <= index.row() < len(self._items))
        ):
            return False
        if self._items[index.row()][0] == "..":
            return False

        path = self._items[index.row()][1]
        if value == Qt.CheckState.Checked:
            self.insert_selected_items.add(path)
        else:
            self.insert_selected_items.discard(path)
        self.dataChanged.emit(index, index, [role])
        return True

    def filePath(self, index):
        if index.isValid() and 0 <= index.row() < len(self._items):
            return self._items[index.row()][1]
        return None

    def isDir(self, index):
        if index.isValid() and 0 <= index.row() < len(self._items):
            return self._items[index.row()][2]
        return False

    def fileName(self, index):
        if index.isValid() and 0 <= index.row() < len(self._items):
            return self._items[index.row()][0]
        return None

    def get_selected_paths(self):
        return [
            item[1]
            for item in self._items
            if item[0] != ".." and item[1] in self.insert_selected_items
        ]

    def get_entries_for_paths(self, paths):
        wanted = set(paths)
        return [entry for path, entry in self._entries.items() if path in wanted]

    def toggle_selection_by_index(self, index):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return False
        if self._items[index.row()][0] == "..":
            return False
        state = self.data(index, Qt.ItemDataRole.CheckStateRole)
        new_state = (
            Qt.CheckState.Unchecked
            if state == Qt.CheckState.Checked
            else Qt.CheckState.Checked
        )
        return self.setData(index, new_state, Qt.ItemDataRole.CheckStateRole)

    def select_items_by_paths(self, paths_to_select):
        for path in paths_to_select:
            self.insert_selected_items.add(path)
        for row, item in enumerate(self._items):
            if item[1] in paths_to_select:
                index = self.index(row, 0)
                self.dataChanged.emit(index, index)


class _ListingSignals(QObject):
    completed = pyqtSignal(int, str, object)
    failed = pyqtSignal(int, str, str, bool)


class _ListingJob(QRunnable):
    def __init__(self, session_manager, parsed, request_id, signals):
        super().__init__()
        self._session_manager = session_manager
        self._parsed = parsed
        self._request_id = request_id
        self._signals = signals

    def run(self):
        try:
            entries = self._session_manager.listdir(
                self._parsed.scheme, self._parsed.profile, self._parsed.path
            )
        except RemoteAuthenticationError as error:
            self._safe_emit(
                self._signals.failed,
                self._request_id,
                str(self._parsed),
                str(error),
                True,
            )
        except Exception as error:  # noqa: BLE001 - report every provider error
            logging.exception("Remote listing failed for %s", self._parsed)
            self._safe_emit(
                self._signals.failed,
                self._request_id,
                str(self._parsed),
                str(error),
                False,
            )
        else:
            self._safe_emit(
                self._signals.completed,
                self._request_id,
                str(self._parsed),
                entries,
            )

    @staticmethod
    def _safe_emit(signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            # The panel was closed while the listing was in flight; there is
            # nobody left to receive the result.
            pass


class RemoteFileView(AbstractFileView):
    """A panel view for ``ftp://profile/path`` locations."""

    path_changed = pyqtSignal(str)
    file_selected = pyqtSignal(str)
    file_open_requested = pyqtSignal(str)
    insert_selection_changed = pyqtSignal()
    load_finished = pyqtSignal(str)
    load_failed = pyqtSignal(str, str)

    is_remote = True

    def __init__(self, settings_manager, session_manager, parent=None):
        super().__init__(settings_manager, parent)
        self.session_manager = session_manager
        self._current_path = ""
        self._request_id = 0
        self._pending_signals = {}
        self._needs_authentication = False
        self._rejected_profiles = set()

        self.model = RemoteFileSystemModel(
            self,
            file_permissions_display_mode=self.settings_manager.get_setting(
                "file_permissions_display_mode", "symbolic"
            ),
            show_uid_column=self.settings_manager.get_setting(
                "show_uid_column", True
            ),
            show_gid_column=self.settings_manager.get_setting(
                "show_gid_column", True
            ),
            show_permissions_column=self.settings_manager.get_setting(
                "show_permissions_column", True
            ),
        )
        self.model.insert_selected_items = set()

        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.show_context_menu)
        self.view.doubleClicked.connect(self.on_item_double_clicked)
        self.layout.addWidget(self.view)
        self._column_widths = ColumnWidthPersistence(
            self.view.horizontalHeader(), self.settings_manager
        )
        self.configure_columns()

    def configure_columns(self):
        column_keys = [
            self.model.column_key(column)
            for column in range(self.model.columnCount())
        ]
        self._column_widths.configure(
            column_keys,
            defaults={
                "name": 300,
                "size": 100,
                "type": 100,
                "modified": 170,
                "permissions": 100,
                "owner": 120,
                "group": 120,
            },
        )

    def update_view_settings(self):
        self.model.set_file_permissions_display_mode(
            self.settings_manager.get_setting(
                "file_permissions_display_mode", "symbolic"
            )
        )
        self.model.set_show_permissions_column(
            self.settings_manager.get_setting("show_permissions_column", True)
        )
        self.model.set_show_uid_column(
            self.settings_manager.get_setting("show_uid_column", True)
        )
        self.model.set_show_gid_column(
            self.settings_manager.get_setting("show_gid_column", True)
        )
        self.configure_columns()

    def set_path(self, path, prompt=True):
        parsed = parse_remote_path(path)
        if parsed is None:
            raise ValueError(
                translation_manager.translate(
                    "RemoteFileView", "Not a remote path: {path}"
                ).format(path=path)
            )

        self._current_path = str(parsed)
        self.model.set_directory(self._current_path, [])
        self.path_changed.emit(self._current_path)
        self._load_current(parsed, prompt=prompt)

    def _load_current(self, parsed, prompt):
        if not self.session_manager.has_session(parsed.scheme, parsed.profile):
            profile = self.session_manager.profile_for(parsed.scheme, parsed.profile)
            if profile is None:
                self._needs_authentication = True
                if prompt:
                    self._report_error(
                        translation_manager.translate(
                            "RemoteFileView",
                            "Connection profile '{profile}' was not found.",
                        ).format(profile=parsed.profile)
                    )
                return

            if not prompt:
                self._needs_authentication = True
                return

            password = self._ask_password(profile)
            if password is None:
                self._needs_authentication = True
                return

            try:
                self.session_manager.open(profile, password)
            except RemoteSessionError as error:
                self._needs_authentication = True
                self._report_error(str(error))
                return

        self._needs_authentication = False
        self._request_id += 1
        signals = _ListingSignals(self)
        self._pending_signals[self._request_id] = signals
        signals.completed.connect(self._on_listing_completed)
        signals.failed.connect(self._on_listing_failed)
        QThreadPool.globalInstance().start(
            _ListingJob(
                self.session_manager, parsed, self._request_id, signals
            )
        )

    def _stored_password(self, profile):
        key = (profile.protocol, profile.name.casefold())
        if key in self._rejected_profiles:
            return None
        try:
            stored = self.session_manager.saved_password(profile)
        except RemoteVaultLocked:
            master_password = ask_master_password(self, creating=False)
            if master_password is None:
                return None
            try:
                stored = self.session_manager.saved_password(
                    profile, master_password
                )
            except RemoteVaultError as error:
                self._report_error(str(error))
                return None
        except RemoteVaultError as error:
            self._report_error(str(error))
            return None
        return stored

    def _ask_password(self, profile):
        if self.session_manager.requires_oauth(profile.protocol):
            stored = self._stored_password(profile)
            if stored is not None:
                return stored
            return authorize_remote_profile(
                self, self.session_manager, profile
            )
        if getattr(profile, "use_agent", False):
            return ""
        identity_file = profile_identity_file(profile)
        if identity_file and not private_key_needs_passphrase(identity_file):
            return ""
        stored = self._stored_password(profile)
        if stored is not None:
            return stored
        if identity_file:
            prompt = translation_manager.translate(
                "RemoteFileView", "Passphrase for '{profile}':"
            ).format(profile=profile.name)
        else:
            prompt = translation_manager.translate(
                "RemoteFileView", "Password for '{profile}':"
            ).format(profile=profile.name)
        password, accepted = QInputDialog.getText(
            self,
            translation_manager.translate("RemoteFileView", "Remote Connection"),
            prompt,
            QLineEdit.EchoMode.Password,
        )
        if not accepted:
            return None
        return password

    def ensure_session(self):
        """Makes sure this panel has an authenticated session.

        The connection dialog and transfers run before a background listing
        starts, so they need a synchronous way to ask for a missing password
        or key passphrase. Returns ``False`` when the user cancels or the
        profile is gone.
        """
        parsed = parse_remote_path(self._current_path)
        if parsed is None:
            return False
        if self.session_manager.has_session(parsed.scheme, parsed.profile):
            return True

        profile = self.session_manager.profile_for(parsed.scheme, parsed.profile)
        if profile is None:
            self._report_error(
                translation_manager.translate(
                    "RemoteFileView",
                    "Connection profile '{profile}' was not found.",
                ).format(profile=parsed.profile)
            )
            return False

        password = self._ask_password(profile)
        if password is None:
            return False

        try:
            self.session_manager.open(profile, password)
        except RemoteSessionError as error:
            self._report_error(str(error))
            return False

        self._needs_authentication = False
        self._rejected_profiles.discard(
            (profile.protocol, profile.name.casefold())
        )
        return True

    def _on_listing_completed(self, request_id, path, entries):
        self._pending_signals.pop(request_id, None)
        if request_id != self._request_id:
            return
        parsed = parse_remote_path(path)
        if parsed is not None:
            self._rejected_profiles.discard(
                (parsed.scheme, parsed.profile.casefold())
            )
            for entry in entries:
                if not is_remote_path(entry.path):
                    entry.path = build_remote_path(
                        parsed.scheme, parsed.profile, entry.path
                    )
        self.model.set_directory(path, entries)
        self.load_finished.emit(path)

    def _on_listing_failed(self, request_id, path, message, authentication):
        self._pending_signals.pop(request_id, None)
        if request_id != self._request_id:
            return
        if authentication:
            self._needs_authentication = True
            parsed = parse_remote_path(path)
            if parsed is not None:
                self._rejected_profiles.add(
                    (parsed.scheme, parsed.profile.casefold())
                )
        self.load_failed.emit(path, message)
        self._report_error(
            translation_manager.translate("RemoteFileView", "Could not list the remote directory: {error}").format(
                error=message
            )
        )

    def _report_error(self, message):
        notification_manager = getattr(self.parent(), "notification_manager", None)
        if notification_manager is not None:
            show_error_message(
                notification_manager,
                translation_manager.translate("RemoteFileView", "Remote Connection"),
                message,
            )
        else:
            logging.error(message)

    def get_current_path(self):
        return self._current_path

    def get_selected_paths(self):
        return self.model.get_selected_paths()

    def get_current_selected_path(self):
        indexes = self.view.selectionModel().selectedIndexes()
        if indexes:
            return self.model.filePath(indexes[0])
        return None

    def on_item_double_clicked(self, index):
        if self.model.isDir(index):
            self.set_path(self.model.filePath(index))
            return
        path = self.model.filePath(index)
        if path:
            self.file_open_requested.emit(path)

    def refresh(self):
        parsed = parse_remote_path(self._current_path)
        if parsed is not None:
            self._load_current(parsed, prompt=True)

    def go_up(self):
        parsed = parse_remote_path(self._current_path)
        if parsed is None:
            return
        parent = remote_parent(parsed.path)
        self.set_path(build_remote_path(parsed.scheme, parsed.profile, parent))

    def toggle_selection(self):
        if self.model.toggle_selection_by_index(self.view.currentIndex()):
            self.model.dataChanged.emit(
                self.view.currentIndex(),
                self.view.currentIndex(),
                [Qt.ItemDataRole.CheckStateRole],
            )
            self.insert_selection_changed.emit()

    def get_insert_selected_paths(self):
        return list(self.model.insert_selected_items)

    def clear_selection(self):
        self.model.insert_selected_items.clear()
        self.model.layoutChanged.emit()
        self.insert_selection_changed.emit()

    def select_items_by_paths(self, paths_to_select):
        self.model.select_items_by_paths(paths_to_select)
        self.insert_selection_changed.emit()

    def handle_key_event(self, event):
        if event.key() == Qt.Key.Key_Insert:
            self.toggle_selection()
            current = self.view.currentIndex()
            if current.isValid() and current.row() < self.model.rowCount() - 1:
                following = self.model.index(current.row() + 1, 0)
                self.view.setCurrentIndex(following)
                self.view.scrollTo(following)
            return True
        if event.key() == Qt.Key.Key_Home:
            if self.model.rowCount() > 0:
                index = self.model.index(0, 0)
                self.view.setCurrentIndex(index)
                self.view.scrollToTop()
            return True
        if event.key() == Qt.Key.Key_End:
            if self.model.rowCount() > 0:
                index = self.model.index(self.model.rowCount() - 1, 0)
                self.view.setCurrentIndex(index)
                self.view.scrollToBottom()
            return True

        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            index = self.view.currentIndex()
            if not index.isValid():
                return True
            if self.model.isDir(index):
                self.set_path(self.model.filePath(index))
                return True
            path = self.model.filePath(index)
            if path:
                self.file_open_requested.emit(path)
            return True

        return False

    def show_context_menu(self, point):
        menu = QMenu(self)
        refresh_action = QAction(
            translation_manager.translate("RemoteFileView", "Refresh"), self
        )
        refresh_action.triggered.connect(self.refresh)
        menu.addAction(refresh_action)
        menu.exec(self.view.mapToGlobal(point))
