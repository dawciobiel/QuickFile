# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Downloads and uploads through a real FTP server on the loopback.

The transfer manager is the host half of the remote contract: it plans a
transfer, creates directories, applies overwrite rules and streams one file at
a time through the provider. These tests use the bundled provider, so the
planning, the provider and the temporary-file rename are exercised together.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import importlib.util
import os
import threading

import pytest
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteTransferCancelled,
)
from app.remote.transfer import RemoteTransferError, RemoteTransferManager
from tests.plugin_helpers import get_latest_plugin_path


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def provider_module():
    plugin_dir = get_latest_plugin_path("org.quickfile", "ftp_filesystem")
    return _load_module(
        "quickfile_ftp_provider_transfer", os.path.join(plugin_dir, "ftp_provider.py")
    )


@pytest.fixture
def ftp_server(tmp_path):
    root = tmp_path / "server"
    root.mkdir()
    (root / "hello.txt").write_text("hello", encoding="utf-8")
    (root / "subdir").mkdir()
    (root / "subdir" / "nested.txt").write_text("nested", encoding="utf-8")

    authorizer = DummyAuthorizer()
    authorizer.add_user("user", "pass", str(root), perm="elradfmwMT")
    handler = FTPHandler
    handler.authorizer = authorizer
    handler.banner = "QuickFile transfer test server"

    server = FTPServer(("127.0.0.1", 0), handler)

    def serve():
        try:
            server.serve_forever(timeout=0.05)
        except OSError:
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield {
            "host": "127.0.0.1",
            "port": server.socket.getsockname()[1],
            "root": root,
        }
    finally:
        server.close_all()
        thread.join(timeout=5)


class _SessionManager:
    def __init__(self, provider):
        self.provider = provider
        self.closed = []

    def get(self, scheme, profile):
        return self.provider

    def close(self, scheme, profile):
        self.closed.append((scheme, profile))
        if self.provider is not None:
            self.provider.close()


class _Task:
    def __init__(self, source_paths, destination_path, options):
        self.source_paths = source_paths
        self.destination_path = destination_path
        self.options = options
        self.details = []

    def set_details(self, value):
        self.details.append(value)


class _CancelledContext:
    is_cancelled = True

    def wait_if_paused(self):
        return None


def _provider(provider_module, server):
    profile = {
        "name": "Test",
        "protocol": "ftp",
        "host": server["host"],
        "port": server["port"],
        "username": "user",
        "start_path": "/",
    }
    return provider_module.FtpFileSystem(profile, "pass")


def test_download_copies_one_file_and_reports_progress(
    provider_module, ftp_server, tmp_path
):
    provider = _provider(provider_module, ftp_server)
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt"], str(local_dir), {"direction": "download"}
    )
    progress = []
    try:
        result = manager.transfer(task, progress_callback=progress.append)
    finally:
        provider.close()

    assert (local_dir / "hello.txt").read_text(encoding="utf-8") == "hello"
    assert result == {"files": 1, "bytes": 5}
    assert progress[-1][0] == 100
    assert task.details == ["1/1 hello.txt"]


def test_download_walks_directories_and_respects_overwrite(
    provider_module, ftp_server, tmp_path
):
    provider = _provider(provider_module, ftp_server)
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    (local_dir / "hello.txt").write_text("keep me", encoding="utf-8")
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt", "ftp://Test/subdir"],
        str(local_dir),
        {"direction": "download", "overwrite": False},
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    # Existing files are skipped, new subtree is copied.
    assert (local_dir / "hello.txt").read_text(encoding="utf-8") == "keep me"
    assert (local_dir / "subdir" / "nested.txt").read_text(encoding="utf-8") == "nested"
    assert result["files"] == 1


def test_download_overwrites_when_asked(provider_module, ftp_server, tmp_path):
    provider = _provider(provider_module, ftp_server)
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    (local_dir / "hello.txt").write_text("old", encoding="utf-8")
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt"],
        str(local_dir),
        {"direction": "download", "overwrite": True},
    )
    try:
        manager.transfer(task)
    finally:
        provider.close()

    assert (local_dir / "hello.txt").read_text(encoding="utf-8") == "hello"


def test_upload_creates_directories_and_copies_a_tree(
    provider_module, ftp_server, tmp_path
):
    provider = _provider(provider_module, ftp_server)
    source = tmp_path / "source"
    source.mkdir()
    (source / "top.txt").write_text("top", encoding="utf-8")
    (source / "nested").mkdir()
    (source / "nested" / "inner.txt").write_text("inner", encoding="utf-8")

    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task([str(source)], "ftp://Test/", {"direction": "upload"})
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert (ftp_server["root"] / "source" / "top.txt").read_text(encoding="utf-8") == "top"
    assert (
        ftp_server["root"] / "source" / "nested" / "inner.txt"
    ).read_text(encoding="utf-8") == "inner"
    assert result["files"] == 2


def test_upload_skips_or_replaces_an_existing_file(
    provider_module, ftp_server, tmp_path
):
    provider = _provider(provider_module, ftp_server)
    source = tmp_path / "hello.txt"
    source.write_text("new", encoding="utf-8")
    manager = RemoteTransferManager(_SessionManager(provider))

    skipped = _Task(
        [str(source)],
        "ftp://Test/",
        {"direction": "upload", "overwrite": False},
    )
    try:
        first = manager.transfer(skipped)
    finally:
        provider.close()

    assert first["files"] == 0
    assert (ftp_server["root"] / "hello.txt").read_text(encoding="utf-8") == "hello"

    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    replaced = _Task(
        [str(source)],
        "ftp://Test/",
        {"direction": "upload", "overwrite": True},
    )
    try:
        second = manager.transfer(replaced)
    finally:
        provider.close()

    assert second["files"] == 1
    assert (ftp_server["root"] / "hello.txt").read_text(encoding="utf-8") == "new"
    assert not list(ftp_server["root"].glob("*.qfpart-*"))


def test_cancellation_stops_before_the_first_file(
    provider_module, ftp_server, tmp_path
):
    provider = _provider(provider_module, ftp_server)
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt"], str(local_dir), {"direction": "download"}
    )
    try:
        with pytest.raises(RemoteTransferCancelled):
            manager.transfer(task, task_context=_CancelledContext())
    finally:
        provider.close()

    assert not (local_dir / "hello.txt").exists()


def test_a_closed_connection_is_reported_before_planning(
    provider_module, ftp_server, tmp_path
):
    manager = RemoteTransferManager(_SessionManager(None))
    task = _Task(
        ["ftp://Test/hello.txt"], str(tmp_path), {"direction": "download"}
    )

    with pytest.raises(RemoteTransferError, match="not open"):
        manager.transfer(task)


class _AuthFailureProvider:
    def __init__(self):
        self.closed = False

    def listdir(self, path):
        raise RemoteAuthenticationError("bad password")

    def close(self):
        self.closed = True


def test_authentication_failure_evicts_the_session(tmp_path):
    provider = _AuthFailureProvider()
    sessions = _SessionManager(provider)
    manager = RemoteTransferManager(sessions)
    task = _Task(
        ["ftp://Test/hello.txt"], str(tmp_path), {"direction": "download"}
    )

    with pytest.raises(RemoteAuthenticationError):
        manager.transfer(task)

    assert sessions.closed == [("ftp", "test")]
    assert provider.closed is True


def test_download_move_removes_the_remote_source(
    provider_module, ftp_server, tmp_path
):
    provider = _provider(provider_module, ftp_server)
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt", "ftp://Test/subdir"],
        str(local_dir),
        {"direction": "download", "move": True},
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert (local_dir / "hello.txt").read_text(encoding="utf-8") == "hello"
    assert (local_dir / "subdir" / "nested.txt").read_text(encoding="utf-8") == "nested"
    assert not (ftp_server["root"] / "hello.txt").exists()
    assert not (ftp_server["root"] / "subdir").exists()
    assert result == {"files": 2, "bytes": 11, "removed": 2}


def test_upload_move_removes_the_local_source(
    provider_module, ftp_server, tmp_path
):
    provider = _provider(provider_module, ftp_server)
    source = tmp_path / "source"
    source.mkdir()
    (source / "top.txt").write_text("top", encoding="utf-8")
    (source / "nested").mkdir()
    (source / "nested" / "inner.txt").write_text("inner", encoding="utf-8")

    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        [str(source)], "ftp://Test/", {"direction": "upload", "move": True}
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert (ftp_server["root"] / "source" / "top.txt").read_text(encoding="utf-8") == "top"
    assert (
        ftp_server["root"] / "source" / "nested" / "inner.txt"
    ).read_text(encoding="utf-8") == "inner"
    assert not source.exists()
    assert result == {"files": 2, "bytes": 8, "removed": 2}


def test_move_keeps_a_source_file_that_was_skipped_on_collision(
    provider_module, ftp_server, tmp_path
):
    provider = _provider(provider_module, ftp_server)
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    (local_dir / "hello.txt").write_text("keep me", encoding="utf-8")
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt"],
        str(local_dir),
        {"direction": "download", "move": True, "overwrite": False},
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert (local_dir / "hello.txt").read_text(encoding="utf-8") == "keep me"
    assert (ftp_server["root"] / "hello.txt").read_text(encoding="utf-8") == "hello"
    assert result == {"files": 0, "bytes": 0, "removed": 0}


def test_move_keeps_a_source_directory_with_a_skipped_file(
    provider_module, ftp_server, tmp_path
):
    provider = _provider(provider_module, ftp_server)
    local_dir = tmp_path / "local"
    (local_dir / "subdir").mkdir(parents=True)
    (local_dir / "subdir" / "nested.txt").write_text("keep", encoding="utf-8")
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/subdir"],
        str(local_dir),
        {"direction": "download", "move": True, "overwrite": False},
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert (local_dir / "subdir" / "nested.txt").read_text(encoding="utf-8") == "keep"
    assert (ftp_server["root"] / "subdir" / "nested.txt").exists()
    assert result == {"files": 0, "bytes": 0, "removed": 0}


def test_move_rejects_the_remote_root(provider_module, ftp_server, tmp_path):
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/"], str(tmp_path), {"direction": "download", "move": True}
    )
    try:
        with pytest.raises(RemoteTransferError, match="remote root"):
            manager.transfer(task)
    finally:
        provider.close()


def test_move_rejects_the_local_filesystem_root(
    provider_module, ftp_server, tmp_path
):
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        [os.path.abspath(os.sep)],
        "ftp://Test/",
        {"direction": "upload", "move": True},
    )
    try:
        with pytest.raises(RemoteTransferError, match="filesystem root"):
            manager.transfer(task)
    finally:
        provider.close()


def test_move_reports_a_source_file_it_could_not_remove(
    provider_module, ftp_server, tmp_path, monkeypatch
):
    provider = _provider(provider_module, ftp_server)
    source = tmp_path / "keep.txt"
    source.write_text("data", encoding="utf-8")
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        [str(source)], "ftp://Test/", {"direction": "upload", "move": True}
    )

    def refuse_remove(path):
        raise PermissionError("read-only source")

    monkeypatch.setattr("app.remote.transfer.os.remove", refuse_remove)
    try:
        with pytest.raises(RemoteTransferError, match="could not remove 1"):
            manager.transfer(task)
    finally:
        provider.close()

    assert source.exists()
    assert (ftp_server["root"] / "keep.txt").read_text(encoding="utf-8") == "data"


def test_download_move_removes_an_empty_source_directory(
    provider_module, ftp_server, tmp_path
):
    (ftp_server["root"] / "empty").mkdir()
    provider = _provider(provider_module, ftp_server)
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/empty"], str(local_dir), {"direction": "download", "move": True}
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert (local_dir / "empty").is_dir()
    assert not (ftp_server["root"] / "empty").exists()
    assert result == {"files": 0, "bytes": 0, "removed": 0}
