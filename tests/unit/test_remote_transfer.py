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
    RemoteEntry,
    RemoteFileSystemError,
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


class _ProfileSessionManager:
    def __init__(self, providers):
        self.providers = {
            (scheme, profile.casefold()): provider
            for (scheme, profile), provider in providers.items()
        }
        self.closed = []

    def get(self, scheme, profile):
        return self.providers.get((scheme.lower(), profile.casefold()))

    def close(self, scheme, profile):
        key = (scheme.lower(), profile.casefold())
        self.closed.append(key)
        provider = self.providers.get(key)
        if provider is not None:
            provider.close()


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


def _provider(provider_module, server, name="Test"):
    profile = {
        "name": name,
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
    assert not list(ftp_server["root"].glob("*.qfpart"))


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


class _ToggleContext:
    is_cancelled = False

    def wait_if_paused(self):
        return None


def test_download_resumes_from_the_partial_file(
    provider_module, ftp_server, tmp_path
):
    payload = os.urandom(20000)
    (ftp_server["root"] / "large.bin").write_bytes(payload)
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    partial = local_dir / ".large.bin.qfpart"
    partial.write_bytes(payload[:5000])
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/large.bin"], str(local_dir), {"direction": "download"}
    )
    progress = []
    try:
        result = manager.transfer(task, progress_callback=progress.append)
    finally:
        provider.close()

    assert (local_dir / "large.bin").read_bytes() == payload
    assert not partial.exists()
    assert result == {"files": 1, "bytes": 20000}
    assert progress[-1][0] == 100


def test_download_restarts_when_the_partial_is_not_smaller_than_the_source(
    provider_module, ftp_server, tmp_path
):
    payload = b"fresh content"
    (ftp_server["root"] / "fresh.txt").write_bytes(payload)
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    partial = local_dir / ".fresh.txt.qfpart"
    partial.write_bytes(b"x" * len(payload))
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/fresh.txt"], str(local_dir), {"direction": "download"}
    )
    try:
        manager.transfer(task)
    finally:
        provider.close()

    assert (local_dir / "fresh.txt").read_bytes() == payload
    assert not partial.exists()


def test_cancelled_download_keeps_the_partial_and_the_next_run_resumes(
    provider_module, ftp_server, tmp_path
):
    payload = os.urandom(20000)
    (ftp_server["root"] / "large.bin").write_bytes(payload)
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    partial = local_dir / ".large.bin.qfpart"
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/large.bin"], str(local_dir), {"direction": "download"}
    )
    context = _ToggleContext()

    def cancel_after_first_chunk(_update):
        context.is_cancelled = True

    try:
        with pytest.raises(RemoteTransferCancelled):
            manager.transfer(
                task,
                progress_callback=cancel_after_first_chunk,
                task_context=context,
            )
    finally:
        provider.close()

    assert partial.exists()
    assert 0 < partial.stat().st_size < len(payload)
    assert not (local_dir / "large.bin").exists()

    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    try:
        manager.transfer(task)
    finally:
        provider.close()

    assert (local_dir / "large.bin").read_bytes() == payload
    assert not partial.exists()


def test_upload_resumes_from_the_remote_partial_file(
    provider_module, ftp_server, tmp_path
):
    payload = os.urandom(20000)
    source = tmp_path / "large.bin"
    source.write_bytes(payload)
    (ftp_server["root"] / "large.bin.qfpart").write_bytes(payload[:7000])
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task([str(source)], "ftp://Test/", {"direction": "upload"})
    progress = []
    try:
        result = manager.transfer(task, progress_callback=progress.append)
    finally:
        provider.close()

    assert (ftp_server["root"] / "large.bin").read_bytes() == payload
    assert not (ftp_server["root"] / "large.bin.qfpart").exists()
    assert result == {"files": 1, "bytes": 20000}
    assert progress[-1][0] == 100


def test_upload_restarts_when_the_partial_is_not_smaller_than_the_source(
    provider_module, ftp_server, tmp_path
):
    payload = b"fresh content"
    source = tmp_path / "fresh.txt"
    source.write_bytes(payload)
    (ftp_server["root"] / "fresh.txt.qfpart").write_bytes(b"x" * 100)
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task([str(source)], "ftp://Test/", {"direction": "upload"})
    try:
        manager.transfer(task)
    finally:
        provider.close()

    assert (ftp_server["root"] / "fresh.txt").read_bytes() == payload
    assert not (ftp_server["root"] / "fresh.txt.qfpart").exists()


def test_upload_refuses_a_directory_that_uses_the_partial_name(
    provider_module, ftp_server, tmp_path
):
    (ftp_server["root"] / "fresh.txt.qfpart").mkdir()
    source = tmp_path / "fresh.txt"
    source.write_text("data", encoding="utf-8")
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task([str(source)], "ftp://Test/", {"direction": "upload"})
    try:
        with pytest.raises(RemoteTransferError, match="remote folder"):
            manager.transfer(task)
    finally:
        provider.close()

    assert not (ftp_server["root"] / "fresh.txt").exists()


def test_cancelled_upload_keeps_the_partial_and_the_next_run_resumes(
    provider_module, ftp_server, tmp_path
):
    payload = os.urandom(20000)
    source = tmp_path / "large.bin"
    source.write_bytes(payload)
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task([str(source)], "ftp://Test/", {"direction": "upload"})
    context = _ToggleContext()

    def cancel_after_first_chunk(_update):
        context.is_cancelled = True

    try:
        with pytest.raises(RemoteTransferCancelled):
            manager.transfer(
                task,
                progress_callback=cancel_after_first_chunk,
                task_context=context,
            )
    finally:
        provider.close()

    partial = ftp_server["root"] / "large.bin.qfpart"
    assert partial.exists()
    assert not (ftp_server["root"] / "large.bin").exists()

    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    try:
        manager.transfer(task)
    finally:
        provider.close()

    assert (ftp_server["root"] / "large.bin").read_bytes() == payload
    assert not partial.exists()


def test_upload_and_download_preserve_the_modification_time(
    provider_module, ftp_server, tmp_path
):
    fixed = 1_700_000_000.0
    source = tmp_path / "dated.txt"
    source.write_text("dated", encoding="utf-8")
    os.utime(source, (fixed, fixed))
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    upload = _Task([str(source)], "ftp://Test/", {"direction": "upload"})
    try:
        manager.transfer(upload)
    finally:
        provider.close()

    remote = ftp_server["root"] / "dated.txt"
    assert abs(remote.stat().st_mtime - fixed) < 1

    local_dir = tmp_path / "downloads"
    local_dir.mkdir()
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    download = _Task(
        ["ftp://Test/dated.txt"], str(local_dir), {"direction": "download"}
    )
    try:
        manager.transfer(download)
    finally:
        provider.close()

    downloaded = local_dir / "dated.txt"
    assert downloaded.read_text(encoding="utf-8") == "dated"
    assert abs(downloaded.stat().st_mtime - fixed) < 1


def test_transfer_can_leave_the_original_modification_time_alone(
    provider_module, ftp_server, tmp_path
):
    fixed = 1_700_000_000.0
    source = tmp_path / "undated.txt"
    source.write_text("undated", encoding="utf-8")
    os.utime(source, (fixed, fixed))
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        [str(source)],
        "ftp://Test/",
        {"direction": "upload", "preserve_timestamp": False},
    )
    try:
        manager.transfer(task)
    finally:
        provider.close()

    remote = ftp_server["root"] / "undated.txt"
    assert remote.stat().st_mtime > fixed + 100000


def test_remote_copy_same_profile_copies_a_tree(provider_module, ftp_server):
    (ftp_server["root"] / "dest").mkdir()
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt", "ftp://Test/subdir"],
        "ftp://Test/dest/",
        {"direction": "remote"},
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    dest = ftp_server["root"] / "dest"
    assert (dest / "hello.txt").read_text(encoding="utf-8") == "hello"
    assert (dest / "subdir" / "nested.txt").read_text(encoding="utf-8") == "nested"
    assert result == {"files": 2, "bytes": 11}


def test_remote_copy_cross_profile_streams_between_providers(
    provider_module, ftp_server
):
    (ftp_server["root"] / "dest").mkdir()
    source_provider = _provider(provider_module, ftp_server, "Source")
    dest_provider = _provider(provider_module, ftp_server, "Dest")
    sessions = _ProfileSessionManager(
        {("ftp", "Source"): source_provider, ("ftp", "Dest"): dest_provider}
    )
    manager = RemoteTransferManager(sessions)
    task = _Task(
        ["ftp://Source/hello.txt", "ftp://Source/subdir"],
        "ftp://Dest/dest/",
        {"direction": "remote"},
    )
    progress = []
    try:
        result = manager.transfer(task, progress_callback=progress.append)
    finally:
        source_provider.close()
        dest_provider.close()

    dest = ftp_server["root"] / "dest"
    assert (dest / "hello.txt").read_text(encoding="utf-8") == "hello"
    assert (dest / "subdir" / "nested.txt").read_text(encoding="utf-8") == "nested"
    assert result == {"files": 2, "bytes": 11}
    assert progress[-1][0] == 100


def test_remote_copy_skips_or_overwrites_an_existing_file(
    provider_module, ftp_server
):
    (ftp_server["root"] / "dest").mkdir()
    (ftp_server["root"] / "dest" / "hello.txt").write_text(
        "old", encoding="utf-8"
    )
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    skipped = _Task(
        ["ftp://Test/hello.txt"],
        "ftp://Test/dest/",
        {"direction": "remote", "overwrite": False},
    )
    try:
        first = manager.transfer(skipped)
    finally:
        provider.close()

    dest_file = ftp_server["root"] / "dest" / "hello.txt"
    assert first["files"] == 0
    assert dest_file.read_text(encoding="utf-8") == "old"

    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    replaced = _Task(
        ["ftp://Test/hello.txt"],
        "ftp://Test/dest/",
        {"direction": "remote", "overwrite": True},
    )
    try:
        second = manager.transfer(replaced)
    finally:
        provider.close()

    assert second["files"] == 1
    assert dest_file.read_text(encoding="utf-8") == "hello"
    assert not list((ftp_server["root"] / "dest").glob("*.qfpart"))


def test_remote_move_removes_sources_across_profiles(
    provider_module, ftp_server
):
    (ftp_server["root"] / "dest").mkdir()
    source_provider = _provider(provider_module, ftp_server, "Source")
    dest_provider = _provider(provider_module, ftp_server, "Dest")
    sessions = _ProfileSessionManager(
        {("ftp", "Source"): source_provider, ("ftp", "Dest"): dest_provider}
    )
    manager = RemoteTransferManager(sessions)
    task = _Task(
        ["ftp://Source/hello.txt", "ftp://Source/subdir"],
        "ftp://Dest/dest/",
        {"direction": "remote", "move": True},
    )
    try:
        result = manager.transfer(task)
    finally:
        source_provider.close()
        dest_provider.close()

    dest = ftp_server["root"] / "dest"
    assert (dest / "hello.txt").exists()
    assert (dest / "subdir" / "nested.txt").exists()
    assert not (ftp_server["root"] / "hello.txt").exists()
    assert not (ftp_server["root"] / "subdir").exists()
    assert result == {"files": 2, "bytes": 11, "removed": 2}


def test_remote_move_keeps_a_skipped_collision_and_its_directory(
    provider_module, ftp_server
):
    (ftp_server["root"] / "dest").mkdir()
    (ftp_server["root"] / "dest" / "subdir").mkdir()
    (ftp_server["root"] / "dest" / "subdir" / "nested.txt").write_text(
        "keep", encoding="utf-8"
    )
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/subdir"],
        "ftp://Test/dest/",
        {"direction": "remote", "move": True, "overwrite": False},
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert (
        ftp_server["root"] / "dest" / "subdir" / "nested.txt"
    ).read_text(encoding="utf-8") == "keep"
    assert (ftp_server["root"] / "subdir" / "nested.txt").exists()
    assert result == {"files": 0, "bytes": 0, "removed": 0}


def test_remote_copy_rejects_a_folder_into_itself(
    provider_module, ftp_server
):
    (ftp_server["root"] / "subdir" / "deeper").mkdir()
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/subdir"],
        "ftp://Test/subdir/deeper/",
        {"direction": "remote"},
    )
    try:
        with pytest.raises(RemoteTransferError, match="into itself"):
            manager.transfer(task)
    finally:
        provider.close()


def test_remote_move_rejects_the_remote_root(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/"],
        "ftp://Test/subdir/",
        {"direction": "remote", "move": True},
    )
    try:
        with pytest.raises(RemoteTransferError, match="remote root"):
            manager.transfer(task)
    finally:
        provider.close()


def test_remote_copy_skips_a_file_copied_onto_itself(
    provider_module, ftp_server
):
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt"],
        "ftp://Test/",
        {"direction": "remote", "overwrite": True, "move": True},
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert (ftp_server["root"] / "hello.txt").read_text(
        encoding="utf-8"
    ) == "hello"
    assert result == {"files": 0, "bytes": 0, "removed": 0}


def test_remote_copy_preserves_the_modification_time(
    provider_module, ftp_server
):
    (ftp_server["root"] / "dest").mkdir()
    fixed = 1_700_000_000.0
    os.utime(ftp_server["root"] / "hello.txt", (fixed, fixed))
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt"],
        "ftp://Test/dest/",
        {"direction": "remote", "preserve_timestamp": True},
    )
    try:
        manager.transfer(task)
    finally:
        provider.close()

    copied = ftp_server["root"] / "dest" / "hello.txt"
    assert abs(copied.stat().st_mtime - fixed) < 1


def test_remote_copy_resumes_a_same_profile_partial_file(
    provider_module, ftp_server
):
    (ftp_server["root"] / "dest").mkdir()
    partial = ftp_server["root"] / "dest" / "hello.txt.qfpart"
    partial.write_bytes(b"he")
    provider = _provider(provider_module, ftp_server)
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt"],
        "ftp://Test/dest/",
        {"direction": "remote"},
    )
    progress = []
    try:
        result = manager.transfer(task, progress_callback=progress.append)
    finally:
        provider.close()

    assert (ftp_server["root"] / "dest" / "hello.txt").read_text(
        encoding="utf-8"
    ) == "hello"
    assert not partial.exists()
    assert result == {"files": 1, "bytes": 5}
    assert progress[-1][0] == 100


def test_cancelled_remote_copy_keeps_the_partial_and_the_next_run_resumes(
    provider_module, ftp_server
):
    payload = os.urandom(200000)
    (ftp_server["root"] / "large.bin").write_bytes(payload)
    (ftp_server["root"] / "dest").mkdir()
    source_provider = _provider(provider_module, ftp_server, "Source")
    dest_provider = _provider(provider_module, ftp_server, "Dest")
    sessions = _ProfileSessionManager(
        {("ftp", "Source"): source_provider, ("ftp", "Dest"): dest_provider}
    )
    manager = RemoteTransferManager(sessions)
    task = _Task(
        ["ftp://Source/large.bin"],
        "ftp://Dest/dest/",
        {"direction": "remote", "speed_limit_bytes_per_second": 200000},
    )
    context = _ToggleContext()
    partial = ftp_server["root"] / "dest" / "large.bin.qfpart"

    def cancel_after_partial_is_written(_update):
        if partial.exists() and partial.stat().st_size > 0:
            context.is_cancelled = True

    try:
        with pytest.raises(RemoteTransferCancelled):
            manager.transfer(
                task,
                progress_callback=cancel_after_partial_is_written,
                task_context=context,
            )
    finally:
        source_provider.close()
        dest_provider.close()

    assert partial.exists()
    assert 0 < partial.stat().st_size < len(payload)
    assert not (ftp_server["root"] / "dest" / "large.bin").exists()

    source_provider = _provider(provider_module, ftp_server, "Source")
    dest_provider = _provider(provider_module, ftp_server, "Dest")
    sessions = _ProfileSessionManager(
        {("ftp", "Source"): source_provider, ("ftp", "Dest"): dest_provider}
    )
    manager = RemoteTransferManager(sessions)
    try:
        result = manager.transfer(task)
    finally:
        source_provider.close()
        dest_provider.close()

    assert (ftp_server["root"] / "dest" / "large.bin").read_bytes() == payload
    assert not partial.exists()
    assert result == {"files": 1, "bytes": 200000}


def test_remote_copy_authentication_failure_evicts_both_sessions(ftp_server):
    class DestinationProvider:
        def __init__(self):
            self.closed = False

        def listdir(self, path):
            return []

        def close(self):
            self.closed = True

    class SourceProvider:
        def __init__(self):
            self.closed = False

        def listdir(self, path):
            raise RemoteAuthenticationError("bad password")

        def close(self):
            self.closed = True

    destination = DestinationProvider()
    source = SourceProvider()
    sessions = _ProfileSessionManager(
        {("ftp", "Source"): source, ("ftp", "Dest"): destination}
    )
    manager = RemoteTransferManager(sessions)
    task = _Task(
        ["ftp://Source/hello.txt"],
        "ftp://Dest/",
        {"direction": "remote"},
    )

    with pytest.raises(RemoteAuthenticationError):
        manager.transfer(task)

    assert destination.closed is True
    assert source.closed is True
    assert set(sessions.closed) == {("ftp", "source"), ("ftp", "dest")}


def test_remote_copy_source_auth_error_is_not_masked_by_the_destination():
    class SourceProvider:
        def __init__(self):
            self.closed = False

        def listdir(self, path):
            return [
                RemoteEntry(
                    name="hello.txt",
                    path="/hello.txt",
                    is_dir=False,
                    size=5,
                )
            ]

        def download_stream(self, remote_path, writable, **kwargs):
            writable.write(b"he")
            raise RemoteAuthenticationError("source password expired")

        def close(self):
            self.closed = True

    class DestinationProvider:
        def __init__(self):
            self.closed = False

        def listdir(self, path):
            return []

        def upload_stream(self, readable, remote_path, **kwargs):
            try:
                while readable.read(65536):
                    pass
            except Exception as error:
                raise RemoteFileSystemError(f"upload failed: {error}") from error
            return 0

        def remove(self, path):
            return None

        def close(self):
            self.closed = True

    source = SourceProvider()
    destination = DestinationProvider()
    sessions = _ProfileSessionManager(
        {("ftp", "Source"): source, ("ftp", "Dest"): destination}
    )
    manager = RemoteTransferManager(sessions)
    task = _Task(
        ["ftp://Source/hello.txt"],
        "ftp://Dest/",
        {"direction": "remote"},
    )

    with pytest.raises(RemoteAuthenticationError, match="source password"):
        manager.transfer(task)

    assert source.closed is True
    assert destination.closed is True


class _SymlinkDownloadProvider:
    def __init__(self):
        self.listings = []
        self.downloads = []

    def listdir(self, path):
        self.listings.append(path)
        if path == "/":
            return [
                RemoteEntry("real", "/real", True),
                RemoteEntry(
                    "linked_dir",
                    "/linked_dir",
                    True,
                    is_symlink=True,
                    link_target="real",
                ),
                RemoteEntry(
                    "linked_file",
                    "/linked_file",
                    False,
                    5,
                    is_symlink=True,
                    link_target="real/hello.txt",
                ),
                RemoteEntry(
                    "broken",
                    "/broken",
                    False,
                    is_symlink=True,
                    link_target="missing",
                    is_broken_symlink=True,
                ),
            ]
        if path == "/real":
            return [
                RemoteEntry("hello.txt", "/real/hello.txt", False, 5)
            ]
        raise AssertionError(f"unexpected listing: {path}")

    def download_file(
        self, remote_path, local_path, progress=None, **kwargs
    ):
        self.downloads.append(remote_path)
        with open(local_path, "wb") as handle:
            handle.write(b"hello")
        if progress is not None:
            progress(5)
        return 5

    def close(self):
        pass


def test_download_preserves_symbolic_links_without_following_them(tmp_path):
    provider = _SymlinkDownloadProvider()
    manager = RemoteTransferManager(_SessionManager(provider))
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    task = _Task(
        ["ftp://Test/"], str(local_dir), {"direction": "download"}
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert provider.downloads == ["/real/hello.txt"]
    assert provider.listings == ["/", "/real"]
    assert os.path.islink(local_dir / "linked_dir")
    assert os.readlink(local_dir / "linked_dir") == "real"
    assert os.path.islink(local_dir / "linked_file")
    assert os.readlink(local_dir / "linked_file") == "real/hello.txt"
    assert os.path.islink(local_dir / "broken")
    assert os.readlink(local_dir / "broken") == "missing"
    assert (local_dir / "real" / "hello.txt").read_text(
        encoding="utf-8"
    ) == "hello"
    assert result == {"files": 4, "bytes": 5}


class _SymlinkUploadDestinationProvider:
    def __init__(self):
        self.uploads = []
        self.mkdirs = []

    def listdir(self, path):
        if path == "/":
            return [
                RemoteEntry(
                    "folder",
                    "/folder",
                    True,
                    is_symlink=True,
                    link_target="elsewhere",
                )
            ]
        return []

    def mkdir(self, path):
        self.mkdirs.append(path)

    def upload_file(self, local_path, remote_path, **kwargs):
        self.uploads.append(remote_path)
        return 0

    def close(self):
        pass


def test_upload_refuses_to_write_through_a_remote_directory_symlink(tmp_path):
    source = tmp_path / "folder"
    source.mkdir()
    (source / "file.txt").write_text("new", encoding="utf-8")
    provider = _SymlinkUploadDestinationProvider()
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task([str(source)], "ftp://Test/", {"direction": "upload"})

    with pytest.raises(RemoteTransferError, match="symbolic link"):
        manager.transfer(task)

    assert provider.uploads == []
    assert provider.mkdirs == []


class _PartialSymlinkProvider:
    def __init__(self):
        self.entries = [
            RemoteEntry(
                "report.txt.qfpart",
                "/report.txt.qfpart",
                False,
                3,
                is_symlink=True,
                link_target="victim.txt",
            )
        ]
        self.removed = []
        self.uploads = []
        self.renamed = []

    def listdir(self, path):
        if path == "/":
            return list(self.entries)
        return []

    def remove(self, path, is_dir=False):
        self.removed.append(path)
        self.entries = [
            entry for entry in self.entries if entry.path != path
        ]

    def upload_file(self, local_path, remote_path, **kwargs):
        with open(local_path, "rb") as handle:
            data = handle.read()
        self.uploads.append((remote_path, data))
        return len(data)

    def rename(self, old_path, new_path):
        self.renamed.append((old_path, new_path))
        self.entries = [
            entry for entry in self.entries if entry.path != old_path
        ]

    def close(self):
        pass


def test_upload_replaces_a_partial_symlink_instead_of_resuming_into_it(
    tmp_path,
):
    source = tmp_path / "report.txt"
    source.write_text("new", encoding="utf-8")
    provider = _PartialSymlinkProvider()
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        [str(source)],
        "ftp://Test/",
        {"direction": "upload", "preserve_timestamp": False},
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert provider.removed == ["/report.txt.qfpart"]
    assert provider.uploads == [("/report.txt.qfpart", b"new")]
    assert provider.renamed == [
        ("/report.txt.qfpart", "/report.txt")
    ]
    assert result == {"files": 1, "bytes": 3}


def test_remote_copy_preserves_a_symlinked_source():
    class SourceProvider:
        def __init__(self):
            self.copied = []

        def listdir(self, path):
            if path == "/":
                return [
                    RemoteEntry(
                        "linked_dir",
                        "/linked_dir",
                        True,
                        is_symlink=True,
                        link_target="real",
                    )
                ]
            return []

        def copy_file(self, source_path, destination_path, **kwargs):
            self.copied.append((source_path, destination_path))
            return 0

        def close(self):
            pass

    class DestinationProvider:
        def __init__(self):
            self.uploads = []
            self.symlinks = []

        def listdir(self, path):
            return []

        def upload_stream(self, readable, remote_path, **kwargs):
            self.uploads.append(remote_path)
            return 0

        def create_symlink(self, link_path, target_path):
            self.symlinks.append((link_path, target_path))

        def remove(self, path):
            return None

        def close(self):
            pass

    source = SourceProvider()
    destination = DestinationProvider()
    sessions = _ProfileSessionManager(
        {("ftp", "Source"): source, ("ftp", "Dest"): destination}
    )
    manager = RemoteTransferManager(sessions)
    task = _Task(
        ["ftp://Source/linked_dir"],
        "ftp://Dest/",
        {"direction": "remote"},
    )

    result = manager.transfer(task)

    assert result == {"files": 1, "bytes": 0}
    assert source.copied == []
    assert destination.uploads == []
    assert destination.symlinks == [("/linked_dir", "real")]


def test_remote_move_recreates_a_symlink_and_leaves_its_target():
    class Provider:
        def __init__(self):
            self.entries = {
                "/": [
                    RemoteEntry("source", "/source", True),
                    RemoteEntry("target.txt", "/target.txt", False, 3),
                ],
                "/source": [
                    RemoteEntry(
                        "link",
                        "/source/link",
                        False,
                        is_symlink=True,
                        link_target="../target.txt",
                    ),
                    RemoteEntry("real.txt", "/source/real.txt", False, 3),
                ],
            }
            self.removed = []
            self.mkdirs = []
            self.symlinks = []
            self.uploads = []

        def listdir(self, path):
            return list(self.entries.get(path, []))

        def mkdir(self, path):
            self.mkdirs.append(path)

        def create_symlink(self, link_path, target_path):
            self.symlinks.append((link_path, target_path))

        def upload_stream(self, readable, remote_path, **kwargs):
            self.uploads.append(remote_path)
            data = readable.read()
            return len(data)

        def copy_file(
            self,
            source_path,
            destination_path,
            progress=None,
            checkpoint=None,
            offset=0,
            **kwargs,
        ):
            remaining = 3 - offset
            if progress is not None:
                progress(remaining)
            return remaining

        def rename(self, old_path, new_path):
            self.uploads.append(new_path)

        def remove(self, path, is_dir=False):
            self.removed.append((path, is_dir))

        def close(self):
            pass

    provider = Provider()
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/source"],
        "ftp://Test/dest",
        {"direction": "remote", "move": True},
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert provider.symlinks == [("/dest/source/link", "../target.txt")]
    assert provider.removed == [
        ("/source/link", False),
        ("/source/real.txt", False),
        ("/source", True),
    ]
    assert result == {"files": 2, "bytes": 3, "removed": 2}
    assert "/target.txt" not in [path for path, _ in provider.removed]


def test_upload_preserves_local_symbolic_links_and_move_removes_only_the_links(
    tmp_path,
):
    targets = tmp_path / "targets"
    targets.mkdir()
    target_file = targets / "real.txt"
    target_file.write_text("keep", encoding="utf-8")
    target_dir = targets / "real_dir"
    target_dir.mkdir()
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    os.symlink("../targets/real.txt", source_dir / "file_link")
    os.symlink("../targets/real_dir", source_dir / "dir_link")
    os.symlink("../targets/missing.txt", source_dir / "broken_link")

    class DestinationProvider:
        def __init__(self):
            self.uploads = []
            self.mkdirs = []
            self.symlinks = []

        def listdir(self, path):
            return []

        def mkdir(self, path):
            self.mkdirs.append(path)

        def upload_file(self, local_path, remote_path, **kwargs):
            self.uploads.append(remote_path)
            return 0

        def create_symlink(self, link_path, target_path):
            self.symlinks.append((link_path, target_path))

        def remove(self, path, is_dir=False):
            return None

        def close(self):
            pass

    provider = DestinationProvider()
    manager = RemoteTransferManager(_SessionManager(provider))
    task = _Task(
        [str(source_dir)],
        "ftp://Test/",
        {"direction": "upload", "move": True},
    )
    try:
        result = manager.transfer(task)
    finally:
        provider.close()

    assert provider.uploads == []
    assert sorted(provider.symlinks) == [
        ("/source/broken_link", "../targets/missing.txt"),
        ("/source/dir_link", "../targets/real_dir"),
        ("/source/file_link", "../targets/real.txt"),
    ]
    assert result == {"files": 3, "bytes": 0, "removed": 3}
    # The links are gone, but their targets were never followed or removed.
    assert not os.path.lexists(source_dir / "file_link")
    assert not os.path.lexists(source_dir / "dir_link")
    assert not os.path.lexists(source_dir / "broken_link")
    assert target_file.read_text(encoding="utf-8") == "keep"
    assert target_dir.is_dir()


def test_remote_copy_skips_a_symlink_collision_unless_overwrite_is_set():
    class SourceProvider:
        def listdir(self, path):
            if path == "/":
                return [
                    RemoteEntry(
                        "link",
                        "/link",
                        False,
                        is_symlink=True,
                        link_target="target.txt",
                    )
                ]
            return []

        def close(self):
            pass

    class DestinationProvider:
        def __init__(self):
            self.removed = []
            self.symlinks = []

        def listdir(self, path):
            if path == "/":
                return [
                    RemoteEntry(
                        "link",
                        "/link",
                        False,
                        is_symlink=True,
                        link_target="old.txt",
                    )
                ]
            return []

        def remove(self, path, is_dir=False):
            self.removed.append(path)

        def create_symlink(self, link_path, target_path):
            self.symlinks.append((link_path, target_path))

        def close(self):
            pass

    source = SourceProvider()
    skipped_destination = DestinationProvider()
    sessions = _ProfileSessionManager(
        {("ftp", "Source"): source, ("ftp", "Dest"): skipped_destination}
    )
    manager = RemoteTransferManager(sessions)
    skipped = manager.transfer(
        _Task(
            ["ftp://Source/link"],
            "ftp://Dest/",
            {"direction": "remote", "overwrite": False},
        )
    )
    assert skipped == {"files": 0, "bytes": 0}
    assert skipped_destination.removed == []
    assert skipped_destination.symlinks == []

    destination = DestinationProvider()
    sessions = _ProfileSessionManager(
        {("ftp", "Source"): source, ("ftp", "Dest"): destination}
    )
    manager = RemoteTransferManager(sessions)
    replaced = manager.transfer(
        _Task(
            ["ftp://Source/link"],
            "ftp://Dest/",
            {"direction": "remote", "overwrite": True},
        )
    )
    assert replaced == {"files": 1, "bytes": 0}
    assert destination.removed == ["/link"]
    assert destination.symlinks == [("/link", "target.txt")]
