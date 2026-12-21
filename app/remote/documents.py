# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Opens remote files in the local editor and viewer.

A remote URL never reaches ``os``, ``shutil`` or a local plugin. The manager
downloads the file into a private temporary directory, opens that local copy,
and uploads it back when the editor writes it. A file system watcher notices
saves made by the editor; closing the editor is a second safety net that
flushes a pending change before the temporary directory is removed.

The manager also guards against overwriting a file that changed on the server
while it was open locally. The comparison uses the size and modification time
reported by the provider when the file was downloaded.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import hashlib
import logging
import os
import posixpath
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field

from PyQt6.QtCore import (
    QFileSystemWatcher,
    QObject,
    QRunnable,
    QThreadPool,
    QTimer,
    pyqtSignal,
    pyqtSlot,
)
from PyQt6.QtWidgets import QApplication, QMessageBox, QWidget

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteFileSystemError,
    RemoteTransferCancelled,
)
from app.remote.paths import RemotePath, parse_remote_path
from app.remote.session import RemoteSessionError
from app.translation_manager import translation_manager
from ui.remote_download_dialog import RemoteDownloadDialog
from utils.win_paths import display_path

#: Editors may write a file in several steps; wait before uploading.
UPLOAD_DEBOUNCE_MS = 250

_INVALID_WINDOWS_CHARACTERS = set('<>:"/\\|?*')
_RESERVED_WINDOWS_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        "COM1",
        "COM2",
        "COM3",
        "COM4",
        "COM5",
        "COM6",
        "COM7",
        "COM8",
        "COM9",
        "LPT1",
        "LPT2",
        "LPT3",
        "LPT4",
        "LPT5",
        "LPT6",
        "LPT7",
        "LPT8",
        "LPT9",
    }
)


class RemoteDocumentError(RuntimeError):
    """A remote file cannot be downloaded, opened or uploaded."""


class RemoteDocumentCancelled(RemoteDocumentError):
    """The user cancelled opening the remote file."""


def _cancellation_error() -> RemoteDocumentCancelled:
    return RemoteDocumentCancelled(
        translation_manager.translate(
            "RemoteDocument", "Opening the remote file was cancelled."
        )
    )


@dataclass
class _RemoteDocument:
    remote_url: str
    parsed: RemotePath
    local_path: str
    temp_dir: str
    remote_size: int
    remote_modified: str
    last_uploaded_hash: str
    windows: dict = field(default_factory=dict)
    watcher: QFileSystemWatcher | None = None
    upload_timer: QTimer | None = None
    dirty: bool = False


def _safe_local_name(name: str) -> str:
    """Returns a file name that is safe on every supported platform."""
    value = str(name or "").strip()
    if value in {"", ".", ".."}:
        value = "remote-file"

    cleaned = "".join(
        "_" if ord(character) < 32 or character in _INVALID_WINDOWS_CHARACTERS
        else character
        for character in value
    )
    cleaned = cleaned.rstrip(" .")
    if not cleaned:
        cleaned = "remote-file"

    stem = cleaned.split(".", 1)[0].rstrip(" ").upper()
    if stem in _RESERVED_WINDOWS_NAMES:
        cleaned = f"_{cleaned}"

    # Keep well below the usual 255-byte component limit while preserving the
    # extension used by syntax highlighting and the viewer.
    if len(cleaned) > 200:
        suffix = os.path.splitext(cleaned)[1]
        cleaned = cleaned[: 200 - len(suffix)] + suffix
    return cleaned


def _file_hash(path: str, checkpoint=None) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            if checkpoint is not None:
                checkpoint()
            digest.update(chunk)
    return digest.hexdigest()


class _DownloadSignals(QObject):
    progress = pyqtSignal(int, int)
    completed = pyqtSignal(object, object)


class _DownloadJob(QRunnable):
    """Downloads one file off the GUI thread and reports its progress."""

    def __init__(self, download, signals, cancel_event):
        super().__init__()
        self._download = download
        self._signals = signals
        self._cancel_event = cancel_event
        self._last_percent = -1
        self._last_emit = None

    def run(self):
        def progress(received, total):
            if total and total > 0:
                percent = int(received * 100 / total)
                if percent == self._last_percent:
                    return
                self._last_percent = percent
            else:
                now = time.monotonic()
                if (
                    self._last_emit is not None
                    and now - self._last_emit < 0.1
                ):
                    return
                self._last_emit = now
            self._safe_emit(self._signals.progress, received, total)

        def checkpoint():
            if self._cancel_event.is_set():
                raise RemoteTransferCancelled()

        try:
            document = self._download(progress, checkpoint)
        except Exception as error:  # noqa: BLE001 - delivered to the GUI
            self._safe_emit(self._signals.completed, None, error)
            return

        if self._cancel_event.is_set():
            shutil.rmtree(document.temp_dir, ignore_errors=True)
            self._safe_emit(
                self._signals.completed, None, _cancellation_error()
            )
            return
        self._safe_emit(self._signals.completed, document, None)

    @staticmethod
    def _safe_emit(signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            pass


class _DownloadState(QObject):
    """Receives worker results on the GUI thread and drives the dialog."""

    def __init__(self, parent, dialog, cancel_event):
        super().__init__(parent)
        self._dialog = dialog
        self._cancel_event = cancel_event
        self.document = None
        self.error = None

    @pyqtSlot(int, int)
    def on_progress(self, received, total):
        self._dialog.set_progress(received, total)

    @pyqtSlot()
    def request_cancel(self):
        self._cancel_event.set()

    @pyqtSlot(object, object)
    def on_completed(self, document, error):
        if error is None and self._cancel_event.is_set():
            if document is not None:
                shutil.rmtree(document.temp_dir, ignore_errors=True)
            document = None
            error = _cancellation_error()
        self.document = document
        self.error = error
        self._dialog.finish(error is None)


class RemoteDocumentManager(QObject):
    """Downloads remote files for local editors and viewers.

    ``ensure_session`` is the host hook that asks for a password when the
    profile has no live connection yet. It returns ``True`` when the session
    is ready and ``False`` when the user cancels.
    """

    def __init__(
        self,
        session_manager,
        plugin_manager,
        theme_manager=None,
        parent=None,
        ensure_session=None,
        status_callback=None,
        error_callback=None,
        temp_root=None,
    ):
        super().__init__(parent)
        self._session_manager = session_manager
        self._plugin_manager = plugin_manager
        self._theme_manager = theme_manager
        self._parent = parent
        self._ensure_session_callback = ensure_session
        self._status_callback = status_callback
        self._error_callback = error_callback
        self._temp_root = temp_root
        self._documents: dict[str, _RemoteDocument] = {}

    # -- public API -----------------------------------------------------

    @staticmethod
    def _parse_file_url(remote_url: str) -> RemotePath:
        parsed = parse_remote_path(remote_url)
        if parsed is None:
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument",
                    "Not a remote file location: {path}",
                ).format(path=remote_url)
            )
        if not parsed.path or parsed.path == "/" or parsed.path.endswith("/"):
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument",
                    "The remote location must point to a file.",
                )
            )
        return parsed

    def _get_or_download(self, parsed: RemotePath) -> _RemoteDocument:
        key = str(parsed)
        document = self._documents.get(key)
        if document is None or not os.path.isfile(document.local_path):
            if document is not None:
                self._discard(document)
            document = self._download(parsed)
            self._documents[key] = document
        return document

    def _open_document(self, document: _RemoteDocument, edit: bool):
        if edit:
            self._open_editor(document)
        else:
            self._open_viewer(document)

    def open(self, remote_url: str, edit: bool = False) -> str:
        """Opens ``remote_url`` and returns the local path used by the plugin."""
        parsed = self._parse_file_url(remote_url)
        self._ensure_session(parsed)
        document = self._get_or_download(parsed)
        self._open_document(document, edit)
        return document.local_path

    def open_with_progress(self, remote_url: str, edit: bool = False) -> str:
        """Opens ``remote_url`` while showing a cancellable download dialog."""
        parsed = self._parse_file_url(remote_url)
        self._ensure_session(parsed)
        key = str(parsed)
        document = self._documents.get(key)
        if document is not None and not os.path.isfile(document.local_path):
            self._discard(document)
            document = None
        if document is None:
            document = self._download_with_progress(parsed)
            self._documents[key] = document
        self._open_document(document, edit)
        return document.local_path

    def flush_pending_uploads(self) -> None:
        """Uploads changes that a watcher debounce has not sent yet."""
        for document in list(self._documents.values()):
            self._stop_timer(document)
            self._upload_if_changed(document)

    def close_all(self) -> None:
        """Stops watching and removes every temporary copy."""
        for document in list(self._documents.values()):
            self._discard(document)

    def has_document(self, remote_url: str) -> bool:
        parsed = parse_remote_path(remote_url)
        return parsed is not None and str(parsed) in self._documents

    def local_path_for(self, remote_url: str) -> str | None:
        parsed = parse_remote_path(remote_url)
        if parsed is None:
            return None
        document = self._documents.get(str(parsed))
        return document.local_path if document is not None else None

    # -- download -------------------------------------------------------

    def _ensure_session(self, parsed: RemotePath) -> None:
        if self._session_manager.has_session(parsed.scheme, parsed.profile):
            return
        if self._ensure_session_callback is None:
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument",
                    "Connection '{profile}' is not open.",
                ).format(profile=parsed.profile)
            )

        try:
            ready = self._ensure_session_callback(parsed)
        except Exception as error:  # noqa: BLE001 - report host prompt failures
            raise RemoteDocumentError(str(error)) from error
        if not ready:
            raise _cancellation_error()

    def _download_with_progress(self, parsed: RemotePath) -> _RemoteDocument:
        cancel_event = threading.Event()
        signals = _DownloadSignals()
        dialog = RemoteDownloadDialog(
            self._parent, posixpath.basename(parsed.path)
        )
        state = _DownloadState(self, dialog, cancel_event)
        signals.progress.connect(state.on_progress)
        signals.completed.connect(state.on_completed)
        dialog.cancel_requested.connect(state.request_cancel)

        job = _DownloadJob(
            lambda progress, checkpoint: self._download(
                parsed, progress=progress, checkpoint=checkpoint
            ),
            signals,
            cancel_event,
        )
        QThreadPool.globalInstance().start(job)
        dialog.exec()

        if state.error is not None:
            raise state.error
        if state.document is None:
            cancel_event.set()
            raise _cancellation_error()
        return state.document

    def _download(
        self, parsed: RemotePath, progress=None, checkpoint=None
    ) -> _RemoteDocument:
        entry = self._entry_for(parsed)
        if entry is None:
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument", "Remote entry not found: {path}"
                ).format(path=parsed)
            )
        if entry.is_dir:
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument", "The remote location is a folder: {path}"
                ).format(path=parsed)
            )
        if getattr(entry, "is_broken_symlink", False):
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument",
                    "The remote symbolic link is broken: {path}",
                ).format(path=parsed)
            )

        provider = self._provider(parsed)
        temp_dir = tempfile.mkdtemp(
            prefix="quickfile-remote-", dir=self._temp_root
        )
        try:
            os.chmod(temp_dir, 0o700)
        except OSError:
            pass

        name = _safe_local_name(posixpath.basename(parsed.path))
        local_path = os.path.join(temp_dir, name)
        received = 0

        def report_chunk(amount):
            nonlocal received
            try:
                received += max(0, int(amount or 0))
            except (TypeError, ValueError):
                return
            if progress is not None:
                progress(received, entry.size)

        try:
            provider.download_file(
                parsed.path,
                local_path,
                progress=report_chunk if progress is not None else None,
                checkpoint=checkpoint,
            )
            if checkpoint is not None:
                checkpoint()
        except RemoteTransferCancelled as error:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise _cancellation_error() from error
        except RemoteAuthenticationError as error:
            self._session_manager.close(parsed.scheme, parsed.profile)
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument", "Authentication failed: {error}"
                ).format(error=error)
            ) from error
        except Exception as error:  # noqa: BLE001 - always clean the copy
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument", "Could not download '{name}': {error}"
                ).format(
                    name=posixpath.basename(parsed.path), error=error
                )
            ) from error

        try:
            uploaded_hash = _file_hash(local_path, checkpoint=checkpoint)
        except RemoteTransferCancelled as error:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise _cancellation_error() from error
        except OSError:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise

        return _RemoteDocument(
            remote_url=str(parsed),
            parsed=parsed,
            local_path=local_path,
            temp_dir=temp_dir,
            remote_size=entry.size,
            remote_modified=entry.modified,
            last_uploaded_hash=uploaded_hash,
        )

    # -- plugin windows -------------------------------------------------

    def _open_viewer(self, document: _RemoteDocument) -> None:
        if self._plugin_manager is None:
            self._cleanup_if_unused(document)
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument",
                    "No suitable built-in viewer plugin found for this file type.",
                )
            )
        plugin = self._plugin_manager.get_viewer_for_file(document.local_path)
        if plugin is None:
            self._cleanup_if_unused(document)
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument",
                    "No suitable built-in viewer plugin found for this file type.",
                )
            )

        try:
            result = plugin.view_file(
                document.local_path,
                self._theme_manager,
                self._parent,
            )
        except Exception as error:  # noqa: BLE001 - report any plugin failure
            self._cleanup_if_unused(document)
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument", "Could not open the remote file: {error}"
                ).format(error=error)
            ) from error

        window = self._resolve_window(plugin, document, result, "open_viewers")
        if window is not None:
            self._track_window(document, window, "viewer")

    def _open_editor(self, document: _RemoteDocument) -> None:
        if self._plugin_manager is None:
            self._cleanup_if_unused(document)
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument",
                    "No suitable built-in editor plugin found for this file type.",
                )
            )
        plugin = self._plugin_manager.get_editor_for_file(document.local_path)
        if plugin is None:
            self._cleanup_if_unused(document)
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument",
                    "No suitable built-in editor plugin found for this file type.",
                )
            )

        try:
            result = plugin.open_editor(
                document.local_path,
                self._theme_manager,
                self._parent,
            )
        except Exception as error:  # noqa: BLE001 - report any plugin failure
            self._cleanup_if_unused(document)
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument", "Could not open the remote file: {error}"
                ).format(error=error)
            ) from error

        window = self._resolve_window(plugin, document, result, "open_editors")
        if window is not None:
            self._track_window(document, window, "editor")
            self._watch(document)

    @staticmethod
    def _window_candidates(document: _RemoteDocument) -> tuple[str, ...]:
        return (
            document.local_path,
            os.path.abspath(document.local_path),
            display_path(document.local_path),
        )

    def _resolve_window(self, plugin, document, result, registry_name):
        if isinstance(result, QWidget):
            return result

        registry = getattr(plugin, registry_name, None)
        if isinstance(registry, dict):
            for candidate in self._window_candidates(document):
                window = registry.get(candidate)
                if isinstance(window, QWidget):
                    return window

        candidates = set(self._window_candidates(document))
        for widget in QApplication.topLevelWidgets():
            if (
                isinstance(widget, QWidget)
                and getattr(widget, "file_path", None) in candidates
            ):
                return widget
        return None

    def _track_window(self, document, window, role):
        if window in document.windows:
            return
        document.windows[window] = role
        closed = getattr(window, "closed", None)
        if closed is not None and hasattr(closed, "connect"):
            closed.connect(
                lambda w=window, d=document: self._on_window_closed(d, w)
            )
            return
        destroyed = getattr(window, "destroyed", None)
        if destroyed is not None and hasattr(destroyed, "connect"):
            destroyed.connect(
                lambda _object=None, w=window, d=document: self._on_window_closed(
                    d, w
                )
            )

    def _on_window_closed(self, document, window):
        role = document.windows.pop(window, None)
        if role == "editor":
            self._stop_watching(document)
            self._upload_if_changed(document)
        if document.windows:
            return
        if document.dirty:
            return
        self._discard(document)

    # -- local changes --------------------------------------------------

    def _watch(self, document: _RemoteDocument) -> None:
        if document.watcher is None:
            document.watcher = QFileSystemWatcher(self)
            document.watcher.fileChanged.connect(
                lambda _path, d=document: self._on_file_changed(d)
            )
        if document.local_path not in document.watcher.files():
            document.watcher.addPath(document.local_path)

        if document.upload_timer is None:
            document.upload_timer = QTimer(self)
            document.upload_timer.setSingleShot(True)
            document.upload_timer.setInterval(UPLOAD_DEBOUNCE_MS)
            document.upload_timer.timeout.connect(
                lambda d=document: self._upload_if_changed(d)
            )

    def _on_file_changed(self, document: _RemoteDocument) -> None:
        if not os.path.isfile(document.local_path):
            return
        if (
            document.watcher is not None
            and document.local_path not in document.watcher.files()
        ):
            document.watcher.addPath(document.local_path)
        if document.upload_timer is not None:
            document.upload_timer.start()

    def _stop_timer(self, document: _RemoteDocument) -> None:
        if document.upload_timer is not None:
            document.upload_timer.stop()

    def _stop_watching(self, document: _RemoteDocument) -> None:
        self._stop_timer(document)
        if document.watcher is not None:
            files = document.watcher.files()
            if files:
                document.watcher.removePaths(files)
            document.watcher.deleteLater()
            document.watcher = None
        if document.upload_timer is not None:
            document.upload_timer.deleteLater()
            document.upload_timer = None

    def _upload_if_changed(self, document: _RemoteDocument) -> bool:
        if not os.path.isfile(document.local_path):
            return True
        try:
            local_hash = _file_hash(document.local_path)
        except OSError as error:
            document.dirty = True
            self._report_upload_error(document, error)
            return False

        if local_hash == document.last_uploaded_hash:
            document.dirty = False
            return True

        try:
            current = self._entry_for(document.parsed)
        except RemoteDocumentError as error:
            document.dirty = True
            self._report_upload_error(document, error)
            return False
        if self._remote_changed(document, current):
            if not self._confirm_overwrite(document, current):
                document.dirty = True
                return False

        provider = self._session_manager.get(
            document.parsed.scheme, document.parsed.profile
        )
        if provider is None:
            document.dirty = True
            self._report_upload_error(
                document,
                translation_manager.translate(
                    "RemoteDocument", "Connection '{profile}' is not open."
                ).format(profile=document.parsed.profile),
            )
            return False

        temp_remote = (
            f"{document.parsed.path}.qfpart-{uuid.uuid4().hex}"
        )
        try:
            provider.upload_file(document.local_path, temp_remote)
            if current is not None:
                provider.remove(document.parsed.path)
            provider.rename(temp_remote, document.parsed.path)
        except RemoteAuthenticationError as error:
            self._session_manager.close(
                document.parsed.scheme, document.parsed.profile
            )
            self._remove_remote_quietly(provider, temp_remote)
            document.dirty = True
            self._report_upload_error(document, error)
            return False
        except Exception as error:  # noqa: BLE001 - report every provider error
            self._remove_remote_quietly(provider, temp_remote)
            document.dirty = True
            self._report_upload_error(document, error)
            return False

        entry = self._safe_entry_for(document.parsed)
        if entry is not None:
            document.remote_size = entry.size
            document.remote_modified = entry.modified
        else:
            try:
                document.remote_size = os.path.getsize(document.local_path)
            except OSError:
                document.remote_size = 0
            document.remote_modified = ""
        document.last_uploaded_hash = local_hash
        document.dirty = False
        self._report_status(
            translation_manager.translate(
                "RemoteDocument", "Uploaded '{name}'."
            ).format(name=posixpath.basename(document.parsed.path))
        )
        return True

    @staticmethod
    def _remote_changed(document, current) -> bool:
        if current is None or current.is_dir:
            return True
        if current.size != document.remote_size:
            return True
        if (
            document.remote_modified
            and current.modified
            and current.modified != document.remote_modified
        ):
            return True
        return False

    def _confirm_overwrite(self, document, current) -> bool:
        name = posixpath.basename(document.parsed.path)
        if current is None:
            message = translation_manager.translate(
                "RemoteDocument",
                "The remote file '{name}' was removed on the server. "
                "Upload your changes anyway?",
            ).format(name=name)
        else:
            message = translation_manager.translate(
                "RemoteDocument",
                "The remote file '{name}' changed since it was opened. "
                "Overwrite it with your changes?",
            ).format(name=name)
        answer = QMessageBox.question(
            self._parent,
            translation_manager.translate("RemoteDocument", "Remote File Changed"),
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    # -- helpers --------------------------------------------------------

    def _provider(self, parsed: RemotePath):
        provider = self._session_manager.get(parsed.scheme, parsed.profile)
        if provider is None:
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument", "Connection '{profile}' is not open."
                ).format(profile=parsed.profile)
            )
        return provider

    def _entry_for(self, parsed: RemotePath):
        parent, name = posixpath.split(parsed.path)
        try:
            entries = self._session_manager.listdir(
                parsed.scheme, parsed.profile, parent or "/"
            )
        except RemoteAuthenticationError as error:
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument", "Authentication failed: {error}"
                ).format(error=error)
            ) from error
        except (RemoteSessionError, RemoteFileSystemError) as error:
            raise RemoteDocumentError(
                translation_manager.translate(
                    "RemoteDocument", "Could not read the remote folder: {error}"
                ).format(error=error)
            ) from error

        for entry in entries:
            if entry.name == name:
                return entry
        return None

    def _safe_entry_for(self, parsed: RemotePath):
        try:
            return self._entry_for(parsed)
        except RemoteDocumentError as error:
            logging.warning("Could not verify remote file %s: %s", parsed, error)
            return None

    def _remove_remote_quietly(self, provider, path: str) -> None:
        try:
            provider.remove(path)
        except Exception as error:  # noqa: BLE001 - best-effort cleanup
            logging.warning("Could not remove remote temporary file %s: %s", path, error)

    def _cleanup_if_unused(self, document: _RemoteDocument) -> None:
        if not document.windows:
            self._discard(document)

    def _discard(self, document: _RemoteDocument) -> None:
        self._stop_watching(document)
        shutil.rmtree(document.temp_dir, ignore_errors=True)
        if self._documents.get(document.remote_url) is document:
            del self._documents[document.remote_url]

    def _report_upload_error(self, document, error) -> None:
        message = translation_manager.translate(
            "RemoteDocument", "Uploading '{name}' failed: {error}"
        ).format(
            name=posixpath.basename(document.parsed.path), error=error
        )
        logging.error(message)
        if self._error_callback is not None:
            self._error_callback(message)

    def _report_status(self, message: str) -> None:
        if self._status_callback is not None:
            self._status_callback(message)
