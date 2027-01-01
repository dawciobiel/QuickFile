# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Persistent resumable upload state and host/provider session handoff."""

import json
import os
import posixpath
import stat

import pytest

from app.enums import TaskType
from app.plugin_system.api import (
    Capability,
    RemoteEntry,
    RemoteFileSystem,
    RemoteRevision,
    RemoteTransferCancelled,
    RemoteUploadSession,
)
from app.remote.transfer import RemoteTransferManager
from app.remote.upload_state import (
    RemoteUploadStateStore,
    quickfile_upload_state_path,
)


class _Task:
    def __init__(
        self,
        task_id,
        source_paths,
        destination_path,
        options,
        task_type=TaskType.REMOTE_TRANSFER,
    ):
        self.id = task_id
        self.type = task_type
        self.source_paths = list(source_paths)
        self.destination_path = destination_path
        self.options = dict(options)
        self.details = []

    def set_details(self, value):
        self.details.append(value)


class _SessionManager:
    def __init__(self, provider):
        self.provider = provider

    def get(self, scheme, profile):
        return self.provider

    def close(self, scheme, profile):
        pass


class _ResumableProvider:
    def __init__(self, files=None, fail_after=None):
        self.files = dict(files or {})
        self.fail_after = fail_after
        self.sessions = []

    def capabilities(self):
        return frozenset({Capability.REMOTE_RESUMABLE_UPLOAD})

    def supports(self, capability):
        return capability in self.capabilities()

    def listdir(self, path):
        parent = path or "/"
        entries = []
        for file_path, content in sorted(self.files.items()):
            if posixpath.dirname(file_path) != parent:
                continue
            entries.append(
                RemoteEntry(
                    posixpath.basename(file_path),
                    file_path,
                    False,
                    len(content),
                    "2026-01-02 03:04:05",
                    "rw-r--r--",
                    modified_epoch=1.0,
                )
            )
        return entries

    def upload_file(
        self,
        local_path,
        remote_path,
        progress=None,
        checkpoint=None,
        offset=0,
        session=None,
    ):
        assert isinstance(session, RemoteUploadSession)
        content = open(local_path, "rb").read()
        self.sessions.append(session)
        if not session.uri:
            session.uri = (
                f"https://upload.example/session/{len(self.sessions)}"
            )
        session.metadata.setdefault("remote_path", remote_path)
        session.offset = min(len(content), max(0, int(offset or 0)))
        if checkpoint is not None:
            checkpoint()
        if self.fail_after is not None:
            sent = min(len(content) - session.offset, self.fail_after)
            session.offset += sent
            if checkpoint is not None:
                checkpoint()
            if progress is not None and sent:
                progress(sent)
            raise RemoteTransferCancelled("interrupted by test")
        remaining = max(0, len(content) - session.offset)
        session.offset = len(content)
        if checkpoint is not None:
            checkpoint()
        if progress is not None and remaining:
            progress(remaining)
        self.files[remote_path] = content
        return remaining

    def remove(self, path, is_dir=False):
        self.files.pop(path, None)

    def rename(self, old_path, new_path):
        self.files[new_path] = self.files.pop(old_path, b"")

    def set_modified_time(self, path, epoch):
        pass


def test_upload_state_path_is_in_the_quickfile_config_directory(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert quickfile_upload_state_path() == os.path.join(
        str(tmp_path), ".config", "QuickFile", "remote_uploads.json"
    )
    assert RemoteUploadStateStore().path == quickfile_upload_state_path()


def test_store_persists_session_without_secrets_and_owner_only_permissions(
    tmp_path
):
    path = tmp_path / "config" / "remote_uploads.json"
    store = RemoteUploadStateStore(str(path))
    store.save_task(
        "task-1",
        {
            "task_id": "task-1",
            "task_type": "remote_transfer",
            "source_paths": ["/tmp/file.bin"],
            "destination_path": "gdrive://Drive/",
            "options": {
                "direction": "upload",
                "overwrite": True,
                "password": "never-store-me",
                "authorization": "Bearer secret",
                "nested": {"token": "nope"},
            },
        },
    )
    session = RemoteUploadSession(
        uri="https://upload.example/session/abc",
        offset=4096,
        metadata={
            "total": 10000,
            "remote_path": "/file.bin.qfpart",
            "refresh_token": "secret-token",
            "client_secret": "secret-client",
            "nested": {
                "safe": "kept",
                "password": "hidden",
                "authorization": "hidden",
            },
        },
    )
    store.set_upload(
        "task-1",
        "gdrive://Drive/file.bin",
        session,
        source_path="/tmp/file.bin",
        remote_path="/file.bin.qfpart",
        size=10000,
    )

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert set(payload) == {"version", "tasks"}
    task = payload["tasks"]["task-1"]
    assert task["task_id"] == "task-1"
    assert task["source_paths"] == ["/tmp/file.bin"]
    assert task["destination_path"] == "gdrive://Drive/"
    assert task["options"] == {"direction": "upload", "overwrite": True}
    upload = task["uploads"]["gdrive://Drive/file.bin"]
    assert upload["source_path"] == "/tmp/file.bin"
    assert upload["remote_path"] == "/file.bin.qfpart"
    assert upload["size"] == 10000
    assert upload["session"] == {
        "uri": "https://upload.example/session/abc",
        "offset": 4096,
        "metadata": {
            "total": 10000,
            "remote_path": "/file.bin.qfpart",
            "nested": {"safe": "kept"},
        },
    }
    raw = path.read_text(encoding="utf-8")
    assert "never-store-me" not in raw
    assert "secret-token" not in raw
    assert "Bearer secret" not in raw
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    reloaded = RemoteUploadStateStore(str(path))
    assert reloaded.list_tasks() == [reloaded.get_task("task-1")]
    assert reloaded.get_upload(
        "task-1", "gdrive://Drive/file.bin"
    )["session"]["offset"] == 4096
    assert reloaded.get_upload("task-1", "missing") is None
    assert reloaded.get_task("missing") is None


def test_store_preserves_uploads_when_task_metadata_is_saved_again(tmp_path):
    store = RemoteUploadStateStore(str(tmp_path / "uploads.json"))
    store.save_task(
        "task-1",
        {
            "task_id": "task-1",
            "source_paths": ["/tmp/a"],
            "destination_path": "gdrive://Drive/",
            "options": {"direction": "upload"},
        },
    )
    store.set_upload(
        "task-1",
        "gdrive://Drive/a",
        RemoteUploadSession(
            uri="https://upload.example/session/1",
            offset=3,
            metadata={"total": 5},
        ),
        source_path="/tmp/a",
        remote_path="/a.qfpart",
        size=5,
    )

    store.save_task(
        "task-1",
        {
            "task_id": "task-1",
            "task_type": "remote_transfer",
            "source_paths": ["/tmp/a"],
            "destination_path": "gdrive://Drive/",
            "options": {"direction": "upload", "move": False},
        },
    )

    saved = store.get_upload("task-1", "gdrive://Drive/a")
    assert saved["session"]["uri"] == "https://upload.example/session/1"
    assert saved["session"]["offset"] == 3
    assert saved["source_path"] == "/tmp/a"
    assert saved["remote_path"] == "/a.qfpart"
    assert saved["size"] == 5

    assert store.remove_upload("task-1", "gdrive://Drive/a") is True
    assert store.remove_upload("task-1", "gdrive://Drive/a") is False
    assert store.get_task("task-1") is not None
    assert store.get_task("task-1")["uploads"] == {}
    assert store.remove_task("task-1") is True
    assert store.remove_task("task-1") is False
    assert store.list_tasks() == []


def test_store_creates_a_task_when_saving_an_upload_without_metadata(tmp_path):
    store = RemoteUploadStateStore(str(tmp_path / "uploads.json"))
    store.set_upload(
        "task-2",
        "gdrive://Drive/file.bin",
        RemoteUploadSession(
            uri="https://upload.example/session/2",
            offset=2,
            metadata={"total": 8},
        ),
        source_path="/tmp/file.bin",
        size=8,
    )

    task = store.get_task("task-2")
    assert task["task_id"] == "task-2"
    assert task["task_type"] == "remote_transfer"
    assert task["options"] == {}
    assert task["uploads"]["gdrive://Drive/file.bin"]["session"]["uri"] == (
        "https://upload.example/session/2"
    )


def test_store_recovers_from_missing_corrupt_or_invalid_files(tmp_path):
    path = tmp_path / "uploads.json"
    store = RemoteUploadStateStore(str(path))
    assert store.list_tasks() == []

    path.write_text("{not json", encoding="utf-8")
    assert store.list_tasks() == []

    path.write_text(
        json.dumps(
            {
                "version": 1,
                "tasks": {
                    "": {"task_id": "empty"},
                    "valid": {
                        "task_id": "ignored-id",
                        "source_paths": "/tmp/single-file",
                        "destination_path": "gdrive://Drive/",
                        "options": {"direction": "upload", "token": "x"},
                        "uploads": {
                            "bad": "not-a-dict",
                            "ok": {
                                "size": "12",
                                "session": {"uri": "https://x", "offset": -5},
                            },
                        },
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    tasks = store.list_tasks()
    assert [task["task_id"] for task in tasks] == ["valid"]
    task = store.get_task("valid")
    assert task["source_paths"] == ["/tmp/single-file"]
    assert task["options"] == {"direction": "upload"}
    assert list(task["uploads"]) == ["ok"]
    assert task["uploads"]["ok"]["size"] == 12
    assert task["uploads"]["ok"]["session"]["offset"] == 0


def test_transfer_persists_resumable_session_and_resumes_after_restart(
    tmp_path
):
    store = RemoteUploadStateStore(str(tmp_path / "uploads.json"))
    source = tmp_path / "file.bin"
    content = b"0123456789"
    source.write_bytes(content)
    options = {"direction": "upload", "overwrite": True}
    task = _Task(
        "upload-task",
        [str(source)],
        "gdrive://Drive/",
        options,
    )

    first_provider = _ResumableProvider(fail_after=4)
    first_manager = RemoteTransferManager(
        _SessionManager(first_provider), state_store=store
    )
    with pytest.raises(RemoteTransferCancelled):
        first_manager.transfer(task)

    assert len(first_provider.sessions) == 1
    first_session = first_provider.sessions[0]
    assert first_session.uri == "https://upload.example/session/1"
    assert first_session.offset == 4
    saved_task = store.get_task("upload-task")
    assert saved_task["source_paths"] == [str(source)]
    assert saved_task["destination_path"] == "gdrive://Drive/"
    assert saved_task["options"] == options
    saved_upload = store.get_upload(
        "upload-task", "/file.bin"
    )
    assert saved_upload["source_path"] == str(source)
    assert saved_upload["remote_path"] == "/file.bin.qfpart"
    assert saved_upload["size"] == len(content)
    assert saved_upload["session"]["uri"] == (
        "https://upload.example/session/1"
    )
    assert saved_upload["session"]["offset"] == 4
    assert saved_upload["session"]["metadata"]["total"] == len(content)

    second_provider = _ResumableProvider()
    second_manager = RemoteTransferManager(
        _SessionManager(second_provider), state_store=store
    )
    progress = []

    result = second_manager.transfer(
        task, progress_callback=progress.append
    )

    assert result == {"files": 1, "bytes": len(content)}
    assert len(second_provider.sessions) == 1
    resumed_session = second_provider.sessions[0]
    assert resumed_session.uri == "https://upload.example/session/1"
    assert resumed_session.offset == len(content)
    assert second_provider.files["/file.bin"] == content
    assert "/file.bin.qfpart" not in second_provider.files
    assert progress[-1][0] == 100
    assert store.list_tasks() == []
    assert store.get_upload("upload-task", "/file.bin") is None


def test_transfer_without_resumable_capability_gets_no_session_or_state(
    tmp_path
):
    class LegacyProvider(RemoteFileSystem):
        def __init__(self):
            super().__init__({"name": "Legacy", "protocol": "ftp"})
            self.files = {}
            self.upload_kwargs = None

        def _listdir(self, path):
            return []

        def upload_file(
            self,
            local_path,
            remote_path,
            progress=None,
            checkpoint=None,
            offset=0,
        ):
            self.upload_kwargs = {"offset": offset}
            self.files[remote_path] = open(local_path, "rb").read()
            return len(self.files[remote_path])

        def remove(self, path, is_dir=False):
            self.files.pop(path, None)

        def rename(self, old_path, new_path):
            self.files[new_path] = self.files.pop(old_path)

        def set_modified_time(self, path, epoch):
            pass

    store = RemoteUploadStateStore(str(tmp_path / "uploads.json"))
    provider = LegacyProvider()
    source = tmp_path / "legacy.bin"
    source.write_bytes(b"legacy")
    task = _Task(
        "legacy-task",
        [str(source)],
        "ftp://Legacy/",
        {"direction": "upload"},
    )
    manager = RemoteTransferManager(
        _SessionManager(provider), state_store=store
    )

    result = manager.transfer(task)

    assert result["files"] == 1
    assert provider.upload_kwargs == {"offset": 0}
    assert store.list_tasks() == []


def test_api_session_and_revision_types_round_trip():
    session = RemoteUploadSession(
        uri="https://upload.example/session/9",
        offset="12",
        metadata={"total": 20},
    )
    assert session.to_dict() == {
        "uri": "https://upload.example/session/9",
        "offset": 12,
        "metadata": {"total": 20},
    }
    restored = RemoteUploadSession.from_dict(session.to_dict())
    assert (restored.uri, restored.offset, restored.metadata) == (
        session.uri,
        session.offset,
        session.metadata,
    )
    assert RemoteUploadSession.from_dict(None).to_dict() == {
        "uri": "",
        "offset": 0,
        "metadata": {},
    }

    revision = RemoteRevision(
        id="rev-1",
        modified="2026-01-02 03:04:05",
        modified_epoch="5.5",
        size="42",
        author="Alice",
        mime_type="text/plain",
        keep_forever=True,
    )
    assert revision.to_dict() == {
        "id": "rev-1",
        "modified": "2026-01-02 03:04:05",
        "modified_epoch": 5.5,
        "size": 42,
        "author": "Alice",
        "mime_type": "text/plain",
        "keep_forever": True,
    }
    assert "rev-1" in repr(revision)
    assert "https://upload.example/session/9" in repr(session)


def test_default_remote_filesystem_rejects_revision_methods():
    class MinimalFilesystem(RemoteFileSystem):
        def _listdir(self, path):
            return []

    provider = MinimalFilesystem({})
    with pytest.raises(Exception, match="does not support revision history"):
        provider.list_revisions("/file.txt")
    with pytest.raises(Exception, match="does not support downloading revisions"):
        provider.download_revision("/file.txt", "rev-1", None)
    with pytest.raises(Exception, match="does not support restoring revisions"):
        provider.restore_revision("/file.txt", "rev-1")
