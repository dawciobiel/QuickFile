# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Host polling of provider change feeds refreshes affected panels.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from unittest.mock import MagicMock

import pytest

from app.plugin_system.api import (
    Capability,
    RemoteFileSystem,
    RemoteFileSystemError,
)
from plugins.base import AbstractFileView
from app.remote.changes import (
    DEFAULT_CHANGES_POLL_INTERVAL_MS,
    RemoteChangesMonitor,
)
from browser.folder_browser import FolderBrowser


class FakeSignals:
    def __init__(self):
        self.events = []

    def emit(self, *args):
        self.events.append(args)


class FakeThreadPool:
    def __init__(self):
        self.jobs = []

    def start(self, job):
        self.jobs.append(job)
        job.run()


class FakeFileSystem(RemoteFileSystem):
    def __init__(self, token="token-1", changes=None, error=None):
        super().__init__({"name": "Drive", "protocol": "gdrive"}, "")
        self.token = token
        self.changes = list(changes or [])
        self.error = error
        self.token_calls = 0
        self.poll_calls = []

    def _listdir(self, path):
        return []

    def capabilities(self):
        return frozenset({Capability.REMOTE_CHANGES})

    def changes_token(self):
        self.token_calls += 1
        if self.error is not None:
            raise self.error
        return self.token

    def list_changes(self, token, checkpoint=None):
        self.poll_calls.append(token)
        if checkpoint is not None:
            checkpoint()
        if self.error is not None:
            raise self.error
        if not self.changes:
            return self.token, []
        return self.changes.pop(0)


class FakeSessionManager:
    def __init__(self):
        self.listeners = []
        self.sessions = []

    def add_session_listener(self, listener):
        self.listeners.append(listener)

    def remove_session_listener(self, listener):
        if listener in self.listeners:
            self.listeners.remove(listener)

    def open_sessions(self):
        return list(self.sessions)


def _monitor(manager, filesystem, interval=DEFAULT_CHANGES_POLL_INTERVAL_MS):
    pool = FakeThreadPool()
    monitor = RemoteChangesMonitor(
        manager, interval_ms=interval, thread_pool=pool, parent=None
    )
    manager.sessions.append(("gdrive", "Drive", filesystem))
    return monitor, pool


def test_first_poll_records_baseline_without_refreshing(qapp):
    manager = FakeSessionManager()
    filesystem = FakeFileSystem(
        token="start-token",
        changes=[("next-token", ["/Docs"])],
    )
    monitor, pool = _monitor(manager, filesystem)
    detected = []
    monitor.changes_detected.connect(
        lambda scheme, profile, paths: detected.append(
            (scheme, profile, paths)
        )
    )

    monitor.start()
    monitor.stop()

    assert filesystem.token_calls == 1
    assert filesystem.poll_calls == []
    assert monitor.tokens() == {
        ("gdrive", "drive"): "start-token"
    }
    assert detected == []
    assert len(pool.jobs) == 1


def test_poll_emits_changes_and_advances_token(qapp):
    manager = FakeSessionManager()
    filesystem = FakeFileSystem(token="start-token")
    filesystem.changes = [
        (
            "token-2",
            ["/Docs", "/Docs/report.txt", "/Starred"],
        )
    ]
    monitor, pool = _monitor(manager, filesystem)
    detected = []
    monitor.changes_detected.connect(
        lambda scheme, profile, paths: detected.append(
            (scheme, profile, paths)
        )
    )
    monitor.start()
    detected.clear()

    monitor.poll_now()

    assert filesystem.poll_calls == ["start-token"]
    assert monitor.tokens() == {("gdrive", "drive"): "token-2"}
    assert detected == [
        ("gdrive", "Drive", ["/Docs", "/Docs/report.txt", "/Starred"])
    ]

    monitor.poll_now()
    assert filesystem.poll_calls == ["start-token", "token-2"]
    assert len(detected) == 1
    monitor.stop()


def test_no_change_paths_are_not_emitted(qapp):
    manager = FakeSessionManager()
    filesystem = FakeFileSystem(token="start-token")
    monitor, _pool = _monitor(manager, filesystem)
    detected = []
    monitor.changes_detected.connect(lambda *args: detected.append(args))
    monitor.start()
    detected.clear()

    filesystem.changes = [("token-2", [])]
    monitor.poll_now()

    assert monitor.tokens() == {("gdrive", "drive"): "token-2"}
    assert detected == []
    monitor.stop()


def test_failed_poll_drops_token_for_rebaseline(qapp):
    manager = FakeSessionManager()
    filesystem = FakeFileSystem(token="start-token")
    monitor, _pool = _monitor(manager, filesystem)
    monitor.start()

    filesystem.error = RemoteFileSystemError("transient")
    monitor.poll_now()

    assert monitor.tokens() == {}
    assert filesystem.token_calls == 1
    monitor.poll_now()
    assert filesystem.token_calls == 2
    monitor.stop()


def test_only_sessions_with_changes_capability_are_polled(qapp):
    class OtherFileSystem(RemoteFileSystem):
        def __init__(self):
            super().__init__({"name": "FTP", "protocol": "ftp"}, "")

        def _listdir(self, path):
            return []

    manager = FakeSessionManager()
    filesystem = FakeFileSystem(token="start-token")
    manager.sessions.append(("ftp", "Work", OtherFileSystem()))
    monitor, pool = _monitor(manager, filesystem)

    monitor.start()
    monitor.stop()

    assert len(pool.jobs) == 1
    assert monitor.tokens() == {("gdrive", "drive"): "start-token"}


def test_session_opened_listener_triggers_baseline_poll(qapp):
    manager = FakeSessionManager()
    filesystem = FakeFileSystem(token="start-token")
    monitor, pool = _monitor(manager, filesystem)
    monitor.start()
    assert filesystem.token_calls == 1
    assert len(pool.jobs) == 1

    second = FakeFileSystem(token="second-token")
    manager.sessions.append(("gdrive", "Second", second))
    for listener in list(manager.listeners):
        listener("gdrive", "Second")

    assert filesystem.token_calls == 1
    assert filesystem.poll_calls == ["start-token"]
    assert second.token_calls == 1
    assert len(pool.jobs) == 3
    assert monitor.tokens() == {
        ("gdrive", "drive"): "start-token",
        ("gdrive", "second"): "second-token",
    }
    monitor.stop()
    assert manager.listeners == []


def test_invalid_interval_falls_back_and_clamps(qapp):
    manager = FakeSessionManager()
    filesystem = FakeFileSystem()
    monitor, _pool = _monitor(manager, filesystem, interval="bad")
    assert monitor.poll_interval_ms == DEFAULT_CHANGES_POLL_INTERVAL_MS
    monitor, _pool = _monitor(manager, filesystem, interval=500)
    assert monitor.poll_interval_ms == 1000
    monitor.stop()


def test_remote_changes_api_defaults_reject_unsupported_providers():
    class PlainFileSystem(RemoteFileSystem):
        def _listdir(self, path):
            return []

    filesystem = PlainFileSystem(
        {"name": "Work", "protocol": "ftp"}, ""
    )
    with pytest.raises(RemoteFileSystemError, match="change tracking"):
        filesystem.changes_token()
    with pytest.raises(RemoteFileSystemError, match="change tracking"):
        filesystem.list_changes("token")
    assert Capability.REMOTE_CHANGES in Capability.ALL


def test_session_manager_exposes_and_removes_open_sessions():
    from app.remote.profiles import RemoteProfile, RemoteProfileStore
    from app.remote.session import RemoteSessionManager

    class Settings:
        def __init__(self):
            self.settings = {}

        def get_setting(self, key, default=None):
            return self.settings.get(key, default)

        def set_setting(self, key, value):
            self.settings[key] = value

    settings = Settings()
    store = RemoteProfileStore(settings)
    profile = store.save(
        RemoteProfile("Drive", "gdrive", "", 0, "", "/")
    )
    manager = RemoteSessionManager(MagicMock(), store)
    filesystem = FakeFileSystem()
    manager.register("gdrive", "Drive", filesystem)
    listener = MagicMock()
    manager.add_session_listener(listener)
    manager.remove_session_listener(listener)
    manager.remove_session_listener(listener)

    assert manager.open_sessions() == [
        ("gdrive", profile.name, filesystem)
    ]


class FakeTabWidget:
    def __init__(self, panels):
        self.panels = panels

    def count(self):
        return len(self.panels)

    def widget(self, index):
        return self.panels[index]


class FakePanel:
    def __init__(self, path):
        self.file_view = MagicMock(spec=AbstractFileView)
        self.file_view.get_current_path.return_value = path
        self.refresh_view = MagicMock()


def _browser(panels):
    browser = FolderBrowser.__new__(FolderBrowser)
    browser.leftTabWidget = FakeTabWidget(panels)
    browser.rightTabWidget = FakeTabWidget([])
    return browser


def test_folder_browser_refreshes_matching_remote_panels():
    docs = FakePanel("gdrive://Drive/Docs")
    other_drive = FakePanel("gdrive://Other/Docs")
    local = FakePanel("/tmp")
    browser = _browser([docs, other_drive, local])

    browser._on_remote_changes_detected(
        "gdrive", "Drive", ["/Docs", "/Docs/report.txt"]
    )

    docs.refresh_view.assert_called_once_with()
    other_drive.refresh_view.assert_not_called()
    local.refresh_view.assert_not_called()


def test_folder_browser_refreshes_virtual_views_and_root_changes():
    starred = FakePanel("gdrive://Drive/Starred")
    recent = FakePanel("gdrive://Drive/Recent")
    shared = FakePanel("gdrive://Drive/Shared%20with%20me")
    docs = FakePanel("gdrive://Drive/Docs")
    browser = _browser([starred, recent, shared, docs])

    browser._on_remote_changes_detected(
        "gdrive", "Drive", ["/Starred"]
    )
    starred.refresh_view.assert_called_once_with()
    recent.refresh_view.assert_not_called()
    shared.refresh_view.assert_not_called()
    docs.refresh_view.assert_not_called()

    browser._on_remote_changes_detected("gdrive", "Drive", ["/"])
    recent.refresh_view.assert_called_once_with()
    shared.refresh_view.assert_called_once_with()
    docs.refresh_view.assert_called_once_with()


def test_folder_browser_ignores_empty_changes_and_stops_monitor():
    docs = FakePanel("gdrive://Drive/Docs")
    browser = _browser([docs])
    browser._on_remote_changes_detected("gdrive", "Drive", [])
    docs.refresh_view.assert_not_called()

    browser.remote_changes = MagicMock()
    browser.shutdown()
    browser.remote_changes.stop.assert_called_once_with()
