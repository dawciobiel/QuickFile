# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Opening remote files in the local editor and viewer.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import os
import posixpath
import threading
import time
from pathlib import Path

import pytest
from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox, QWidget

from app.plugin_system.api import (
    RemoteEntry,
    RemoteFileSystem,
    RemoteFileSystemError,
)
from app.remote.documents import (
    RemoteDocumentCancelled,
    RemoteDocumentError,
    RemoteDocumentManager,
)
from app.remote.profiles import RemoteProfile, RemoteProfileStore
from app.remote.session import RemoteSessionManager
from ui.remote_download_dialog import RemoteDownloadDialog

REMOTE_URL = "ftp://Work/pub/readme.txt"
REMOTE_PATH = "/pub/readme.txt"


class FakeSettingsManager:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


class FakeRemotePluginManager:
    def get_remote_filesystem_plugin(self, scheme):
        return None


class FakeFileSystem(RemoteFileSystem):
    def __init__(self, profile, password=""):
        super().__init__(profile, password)
        self.files = {}
        self.entries = {}
        self.downloads = []
        self.uploads = []
        self.removed = []
        self.renamed = []
        self.fail_download = False
        self.fail_upload = False

    def add_file(self, path, content, modified="2026-01-01 00:00:00"):
        data = bytes(content)
        self.files[path] = data
        self._set_entry(path, data, modified)

    def change_remote(self, path, content, modified="2026-02-02 00:00:00"):
        self.add_file(path, content, modified)

    def _set_entry(self, path, content, modified):
        parent, name = posixpath.split(path)
        self.entries[path] = RemoteEntry(
            name, path, False, len(content), modified
        )

    def _listdir(self, path):
        normalized = path.rstrip("/") or "/"
        return [
            RemoteEntry(
                entry.name,
                entry.path,
                entry.is_dir,
                entry.size,
                entry.modified,
                entry.permissions,
                entry.modified_epoch,
                entry.is_symlink,
                entry.link_target,
                entry.is_broken_symlink,
            )
            for entry_path, entry in sorted(self.entries.items())
            if (posixpath.split(entry_path)[0] or "/") == normalized
        ]

    def download_file(
        self, remote_path, local_path, progress=None, checkpoint=None
    ):
        if self.fail_download:
            raise RemoteFileSystemError("download failed")
        data = self.files[remote_path]
        Path(local_path).write_bytes(data)
        self.downloads.append((remote_path, local_path))
        return len(data)

    def upload_file(
        self, local_path, remote_path, progress=None, checkpoint=None
    ):
        if self.fail_upload:
            raise RemoteFileSystemError("upload failed")
        data = Path(local_path).read_bytes()
        self.uploads.append((local_path, remote_path, data))
        self.files[remote_path] = data
        self._set_entry(remote_path, data, "2026-01-03 00:00:00")
        return len(data)

    def remove(self, path, is_dir=False):
        self.removed.append(path)
        self.files.pop(path, None)
        self.entries.pop(path, None)

    def rename(self, old_path, new_path):
        self.renamed.append((old_path, new_path))
        data = self.files.pop(old_path)
        old_entry = self.entries.pop(old_path, None)
        self.files[new_path] = data
        self._set_entry(
            new_path,
            data,
            old_entry.modified if old_entry else "2026-01-03 00:00:00",
        )

    def close(self):
        pass


class FakeWindow(QWidget):
    closed = pyqtSignal()

    def __init__(self, file_path, parent=None):
        super().__init__(parent)
        self.file_path = file_path

    def emit_closed(self):
        self.closed.emit()


class FakeViewerPlugin:
    def __init__(self, return_window=True):
        self.return_window = return_window
        self.paths = []
        self.windows = {}
        self.open_viewers = {}

    def view_file(self, file_path, theme_manager=None, parent=None):
        self.paths.append(file_path)
        window = FakeWindow(file_path)
        window.show()
        self.windows[file_path] = window
        self.open_viewers[file_path] = window
        return window if self.return_window else None


class FakeEditorPlugin:
    def __init__(self):
        self.paths = []
        self.windows = {}
        self.open_editors = {}

    def open_editor(self, file_path, theme_manager=None, parent=None):
        self.paths.append(file_path)
        window = FakeWindow(file_path)
        window.show()
        self.windows[file_path] = window
        self.open_editors[file_path] = window
        return window


class FakePluginManager:
    def __init__(self, viewer=None, editor=None):
        self.viewer = viewer
        self.editor = editor

    def get_viewer_for_file(self, file_path):
        return self.viewer

    def get_editor_for_file(self, file_path):
        return self.editor


@pytest.fixture
def document_setup(qapp, tmp_path):
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    profile = store.save(
        RemoteProfile("Work", "ftp", "example.com", 21, "user", "/")
    )
    provider = FakeFileSystem(profile.to_dict(), "secret")
    session_manager = RemoteSessionManager(FakeRemotePluginManager(), store)
    session_manager.register("ftp", profile.name, provider)

    viewer = FakeViewerPlugin()
    editor = FakeEditorPlugin()
    plugin_manager = FakePluginManager(viewer, editor)
    documents = RemoteDocumentManager(
        session_manager,
        plugin_manager,
        temp_root=tmp_path,
        ensure_session=lambda _parsed: True,
    )

    yield documents, provider, viewer, editor, session_manager, profile

    documents.close_all()
    for window in [
        *viewer.windows.values(),
        *editor.windows.values(),
    ]:
        window.close()


def _add_readme(provider, content=b"hello"):
    provider.add_file(REMOTE_PATH, content)


def _warm_up_text_rendering():
    """Initializes Qt's font database before timing the event loop."""
    warmup = QLabel("warmup")
    warmup.show()
    QApplication.processEvents()
    warmup.close()


def test_open_viewer_uses_a_private_local_copy(
    document_setup, tmp_path
):
    documents, provider, viewer, _editor, _sessions, _profile = document_setup
    _add_readme(provider)

    local_path = documents.open(REMOTE_URL)

    assert local_path != REMOTE_URL
    assert str(tmp_path) in local_path
    assert Path(local_path).read_bytes() == b"hello"
    assert Path(local_path).name == "readme.txt"
    assert viewer.paths == [local_path]
    assert provider.downloads == [(REMOTE_PATH, local_path)]
    if os.name != "nt":
        assert os.stat(Path(local_path).parent).st_mode & 0o777 == 0o700


def test_closing_the_viewer_removes_the_temporary_copy(
    document_setup
):
    documents, provider, viewer, _editor, _sessions, _profile = document_setup
    _add_readme(provider)
    local_path = documents.open(REMOTE_URL)

    viewer.windows[local_path].emit_closed()

    assert not Path(local_path).exists()
    assert not Path(local_path).parent.exists()
    assert documents.has_document(REMOTE_URL) is False


def test_viewer_plugin_that_returns_no_window_is_found_by_registry(
    document_setup
):
    documents, provider, viewer, _editor, _sessions, _profile = document_setup
    viewer.return_window = False
    _add_readme(provider)

    local_path = documents.open(REMOTE_URL)
    viewer.open_viewers[local_path].emit_closed()

    assert not Path(local_path).exists()
    assert documents.has_document(REMOTE_URL) is False


def test_editor_save_is_uploaded_through_the_provider(
    document_setup
):
    documents, provider, _viewer, editor, _sessions, _profile = document_setup
    _add_readme(provider)
    local_path = documents.open(REMOTE_URL, edit=True)
    Path(local_path).write_bytes(b"changed locally")

    documents.flush_pending_uploads()

    assert provider.files[REMOTE_PATH] == b"changed locally"
    assert provider.uploads[0][2] == b"changed locally"
    assert provider.uploads[0][1].startswith(f"{REMOTE_PATH}.qfpart-")
    assert provider.renamed[-1] == (provider.uploads[0][1], REMOTE_PATH)
    assert provider.removed == [REMOTE_PATH]

    editor.windows[local_path].emit_closed()
    assert not Path(local_path).exists()
    assert documents.has_document(REMOTE_URL) is False


def test_closing_the_editor_flushes_an_unwatched_save(
    document_setup
):
    documents, provider, _viewer, editor, _sessions, _profile = document_setup
    _add_readme(provider)
    local_path = documents.open(REMOTE_URL, edit=True)
    Path(local_path).write_bytes(b"saved on close")

    editor.windows[local_path].emit_closed()

    assert provider.files[REMOTE_PATH] == b"saved on close"
    assert not Path(local_path).exists()
    assert documents.has_document(REMOTE_URL) is False


def test_closing_a_clean_editor_does_not_upload(
    document_setup
):
    documents, provider, _viewer, editor, _sessions, _profile = document_setup
    _add_readme(provider)
    local_path = documents.open(REMOTE_URL, edit=True)

    editor.windows[local_path].emit_closed()

    assert provider.uploads == []
    assert not Path(local_path).exists()


def test_a_remote_change_asks_before_overwriting(
    document_setup, mocker
):
    documents, provider, _viewer, _editor, _sessions, _profile = document_setup
    _add_readme(provider)
    local_path = documents.open(REMOTE_URL, edit=True)
    provider.change_remote(REMOTE_PATH, b"server copy")
    Path(local_path).write_bytes(b"local copy")
    question = mocker.patch.object(
        QMessageBox,
        "question",
        return_value=QMessageBox.StandardButton.No,
    )

    documents.flush_pending_uploads()

    question.assert_called_once()
    assert provider.files[REMOTE_PATH] == b"server copy"
    assert Path(local_path).read_bytes() == b"local copy"
    assert documents.has_document(REMOTE_URL) is True

    question.return_value = QMessageBox.StandardButton.Yes
    documents.flush_pending_uploads()

    assert provider.files[REMOTE_PATH] == b"local copy"


def test_a_removed_remote_file_can_be_uploaded_again(
    document_setup, mocker
):
    documents, provider, _viewer, _editor, _sessions, _profile = document_setup
    _add_readme(provider)
    local_path = documents.open(REMOTE_URL, edit=True)
    provider.remove(REMOTE_PATH)
    Path(local_path).write_bytes(b"recreated")
    mocker.patch.object(
        QMessageBox,
        "question",
        return_value=QMessageBox.StandardButton.Yes,
    )

    documents.flush_pending_uploads()

    assert provider.files[REMOTE_PATH] == b"recreated"


def test_missing_viewer_plugin_cleans_up_without_opening(
    document_setup, tmp_path
):
    documents, provider, _viewer, _editor, _sessions, _profile = document_setup
    documents._plugin_manager.viewer = None
    _add_readme(provider)

    with pytest.raises(RemoteDocumentError):
        documents.open(REMOTE_URL)

    assert list(tmp_path.iterdir()) == []
    assert documents.has_document(REMOTE_URL) is False


def test_missing_editor_plugin_cleans_up_without_opening(
    document_setup, tmp_path
):
    documents, provider, _viewer, _editor, _sessions, _profile = document_setup
    documents._plugin_manager.editor = None
    _add_readme(provider)

    with pytest.raises(RemoteDocumentError):
        documents.open(REMOTE_URL, edit=True)

    assert list(tmp_path.iterdir()) == []
    assert documents.has_document(REMOTE_URL) is False


def test_cancelled_password_prompt_creates_no_temporary_copy(
    document_setup, tmp_path
):
    documents, provider, _viewer, _editor, sessions, profile = document_setup
    sessions.close("ftp", profile.name)
    _add_readme(provider)
    documents._ensure_session_callback = lambda _parsed: False

    with pytest.raises(RemoteDocumentError):
        documents.open(REMOTE_URL)

    assert provider.downloads == []
    assert list(tmp_path.iterdir()) == []


def test_download_failure_creates_no_temporary_copy(
    document_setup, tmp_path
):
    documents, provider, _viewer, _editor, _sessions, _profile = document_setup
    _add_readme(provider)
    provider.fail_download = True

    with pytest.raises(RemoteDocumentError):
        documents.open(REMOTE_URL)

    assert list(tmp_path.iterdir()) == []
    assert documents.has_document(REMOTE_URL) is False


def test_viewer_and_editor_share_one_download(
    document_setup
):
    documents, provider, viewer, editor, _sessions, _profile = document_setup
    _add_readme(provider)

    local_path = documents.open(REMOTE_URL)
    same_path = documents.open(REMOTE_URL, edit=True)

    assert same_path == local_path
    assert len(provider.downloads) == 1
    assert viewer.paths == [local_path]
    assert editor.paths == [local_path]

    editor.windows[local_path].emit_closed()
    viewer.windows[local_path].emit_closed()
    assert not Path(local_path).exists()


def test_close_all_removes_temporary_copies(document_setup):
    documents, provider, _viewer, _editor, _sessions, _profile = document_setup
    _add_readme(provider)
    local_path = documents.open(REMOTE_URL, edit=True)

    documents.close_all()

    assert not Path(local_path).exists()
    assert documents.has_document(REMOTE_URL) is False


def test_open_with_progress_downloads_off_the_gui_thread(
    document_setup, monkeypatch
):
    documents, provider, viewer, _editor, _sessions, _profile = document_setup
    data = b"x" * (12 * 512)
    provider.add_file(REMOTE_PATH, data)

    def slow_download(remote_path, local_path, progress=None, checkpoint=None):
        with open(local_path, "wb") as handle:
            for offset in range(0, len(data), 512):
                if checkpoint is not None:
                    checkpoint()
                chunk = data[offset : offset + 512]
                handle.write(chunk)
                if progress is not None:
                    progress(len(chunk))
                time.sleep(0.01)
        return len(data)

    monkeypatch.setattr(provider, "download_file", slow_download)

    # The first text widget initializes the font database in Qt, which can
    # block the event loop before the timer starts producing ticks.
    _warm_up_text_rendering()

    ticks = []
    heartbeat = QTimer()
    heartbeat.setInterval(10)
    heartbeat.timeout.connect(lambda: ticks.append(1))
    heartbeat.start()

    seen_progress = []

    def inspect_dialog():
        for widget in QApplication.topLevelWidgets():
            if (
                isinstance(widget, RemoteDownloadDialog)
                and widget.isVisible()
            ):
                seen_progress.append(
                    (widget.progress_bar.maximum(), widget.progress_bar.value())
                )

    poll = QTimer()
    poll.setInterval(5)
    poll.timeout.connect(inspect_dialog)
    poll.start()
    try:
        local_path = documents.open_with_progress(REMOTE_URL)
    finally:
        heartbeat.stop()
        poll.stop()

    assert Path(local_path).read_bytes() == data
    assert viewer.paths == [local_path]
    assert len(ticks) >= 3
    assert any(maximum == 100 for maximum, _value in seen_progress)
    assert any(
        maximum == 100 and value > 0 for maximum, value in seen_progress
    )


def test_open_with_progress_can_be_cancelled(
    document_setup, monkeypatch, tmp_path
):
    documents, provider, viewer, _editor, _sessions, _profile = document_setup
    provider.add_file(REMOTE_PATH, b"y" * (200 * 1024))
    started = threading.Event()

    def slow_download(remote_path, local_path, progress=None, checkpoint=None):
        started.set()
        with open(local_path, "wb") as handle:
            for _index in range(200):
                if checkpoint is not None:
                    checkpoint()
                handle.write(b"y" * 1024)
                if progress is not None:
                    progress(1024)
                time.sleep(0.01)
        return 200 * 1024

    monkeypatch.setattr(provider, "download_file", slow_download)

    _warm_up_text_rendering()

    ticks = []
    heartbeat = QTimer()
    heartbeat.setInterval(10)
    heartbeat.timeout.connect(lambda: ticks.append(1))
    heartbeat.start()

    clicked = []

    def cancel_dialog():
        for widget in QApplication.topLevelWidgets():
            if (
                isinstance(widget, RemoteDownloadDialog)
                and widget.isVisible()
                and widget.cancel_button.isEnabled()
            ):
                widget.cancel_button.click()
                clicked.append(True)

    poll = QTimer()
    poll.setInterval(10)

    def poll_dialog():
        if started.is_set() and len(ticks) >= 3:
            cancel_dialog()

    poll.timeout.connect(poll_dialog)
    poll.start()
    try:
        with pytest.raises(RemoteDocumentCancelled):
            documents.open_with_progress(REMOTE_URL)
    finally:
        heartbeat.stop()
        poll.stop()

    assert clicked == [True]
    assert viewer.paths == []
    assert documents.has_document(REMOTE_URL) is False
    assert list(tmp_path.iterdir()) == []
    assert len(ticks) >= 3


def test_open_with_progress_reports_download_failure(
    document_setup, tmp_path
):
    documents, provider, viewer, _editor, _sessions, _profile = document_setup
    _add_readme(provider)
    provider.fail_download = True

    with pytest.raises(RemoteDocumentError) as error:
        documents.open_with_progress(REMOTE_URL)

    assert not isinstance(error.value, RemoteDocumentCancelled)
    assert viewer.paths == []
    assert documents.has_document(REMOTE_URL) is False
    assert list(tmp_path.iterdir()) == []


def test_open_with_progress_reuses_an_already_downloaded_copy(
    document_setup
):
    documents, provider, viewer, editor, _sessions, _profile = document_setup
    _add_readme(provider)

    local_path = documents.open(REMOTE_URL)
    same_path = documents.open_with_progress(REMOTE_URL, edit=True)

    assert same_path == local_path
    assert len(provider.downloads) == 1
    assert viewer.paths == [local_path]
    assert editor.paths == [local_path]

    editor.windows[local_path].emit_closed()
    viewer.windows[local_path].emit_closed()


def test_opening_a_broken_remote_symlink_reports_it_without_a_copy(
    document_setup, tmp_path
):
    documents, provider, viewer, _editor, _sessions, _profile = document_setup
    provider.entries[REMOTE_PATH] = RemoteEntry(
        "readme.txt",
        REMOTE_PATH,
        False,
        is_symlink=True,
        link_target="missing.txt",
        is_broken_symlink=True,
    )

    with pytest.raises(RemoteDocumentError, match="broken"):
        documents.open_with_progress(REMOTE_URL)

    assert viewer.paths == []
    assert documents.has_document(REMOTE_URL) is False
    assert list(tmp_path.iterdir()) == []


def test_opening_a_symlink_to_a_file_downloads_its_target(
    document_setup
):
    documents, provider, viewer, _editor, _sessions, _profile = document_setup
    provider.add_file(REMOTE_PATH, b"hello")
    entry = provider.entries[REMOTE_PATH]
    provider.entries[REMOTE_PATH] = RemoteEntry(
        entry.name,
        entry.path,
        False,
        entry.size,
        entry.modified,
        is_symlink=True,
        link_target="target.txt",
    )

    local_path = documents.open(REMOTE_URL)

    assert Path(local_path).read_bytes() == b"hello"
    assert viewer.paths == [local_path]
