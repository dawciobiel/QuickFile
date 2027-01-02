# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Local, remote and remote-to-remote synchronization through the FTP provider.

The suite runs a real FTP server on the loopback so scanning, directory
creation, partial-file uploads/downloads, remote copies, timestamps and
deletions are all exercised against the bundled provider contract.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import importlib.util
import os
import threading

import pytest
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

from app.plugin_system.api import RemoteAuthenticationError
from app.remote.sync import RemoteSyncError, SyncEngine
from app.remote.sync_state import SyncStateStore
from file_operations.directory_synchronizer import (
    DirectorySynchronizer,
    DirectorySynchronizerError,
)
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
        "quickfile_ftp_provider_sync",
        os.path.join(plugin_dir, "ftp_provider.py"),
    )


@pytest.fixture
def ftp_server(tmp_path):
    root = tmp_path / "server"
    root.mkdir()
    authorizer = DummyAuthorizer()
    authorizer.add_user("user", "pass", str(root), perm="elradfmwMT")
    handler = FTPHandler
    handler.authorizer = authorizer
    handler.banner = "QuickFile sync test server"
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
    def __init__(self, provider, profile="Test"):
        self.provider = provider
        self.profile = profile
        self.closed = []

    def get(self, scheme, profile):
        if scheme != "ftp" or profile.casefold() != self.profile.casefold():
            return None
        return self.provider

    def close(self, scheme, profile):
        self.closed.append((scheme, profile))
        if self.provider is not None:
            self.provider.close()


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


def _write(path, text, mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def _synchronizer(tmp_path, sessions):
    return DirectorySynchronizer(
        session_manager=sessions,
        state_store=SyncStateStore(str(tmp_path / "sync_state.json")),
    )


def test_local_to_remote_upload_copies_tree_and_skips_symlinks(
    provider_module, ftp_server, tmp_path
):
    (ftp_server["root"] / "remote").mkdir()
    local = tmp_path / "local"
    local.mkdir()
    _write(local / "top.txt", "top", mtime=1_600_000_000)
    _write(local / "nested" / "inner.txt", "inner", mtime=1_600_000_010)
    outside = tmp_path / "outside.txt"
    _write(outside, "outside")
    os.symlink(outside, local / "link.txt")

    provider = _provider(provider_module, ftp_server)
    sessions = _SessionManager(provider)
    try:
        result = _synchronizer(tmp_path, sessions).synchronize(
            str(local), "ftp://Test/remote", {}
        )
    finally:
        provider.close()

    assert "successfully" in result
    assert (ftp_server["root"] / "remote" / "top.txt").read_text(
        encoding="utf-8"
    ) == "top"
    assert (ftp_server["root"] / "remote" / "nested" / "inner.txt").read_text(
        encoding="utf-8"
    ) == "inner"
    assert not (ftp_server["root"] / "remote" / "link.txt").exists()
    assert not list((ftp_server["root"] / "remote").rglob("*.qfpart"))
    assert abs(
        (ftp_server["root"] / "remote" / "top.txt").stat().st_mtime
        - 1_600_000_000
    ) < 1


def test_remote_to_local_download_copies_tree_and_keeps_timestamp(
    provider_module, ftp_server, tmp_path
):
    remote = ftp_server["root"] / "remote"
    _write(remote / "top.txt", "top", mtime=1_600_000_000)
    _write(remote / "nested" / "inner.txt", "inner", mtime=1_600_000_010)
    local = tmp_path / "local"
    local.mkdir()

    provider = _provider(provider_module, ftp_server)
    sessions = _SessionManager(provider)
    try:
        _synchronizer(tmp_path, sessions).synchronize(
            str(local), "ftp://Test/remote", {"direction": "rtl"}
        )
    finally:
        provider.close()

    assert (local / "top.txt").read_text(encoding="utf-8") == "top"
    assert (local / "nested" / "inner.txt").read_text(encoding="utf-8") == "inner"
    assert abs((local / "top.txt").stat().st_mtime - 1_600_000_000) < 1
    assert not list(local.rglob("*.qfpart"))
    assert not list(local.rglob(".*.qfpart"))


def test_remote_to_remote_copy_on_the_same_profile(
    provider_module, ftp_server, tmp_path
):
    _write(ftp_server["root"] / "left" / "one.txt", "one", mtime=1_600_000_000)
    _write(
        ftp_server["root"] / "left" / "sub" / "two.txt",
        "two",
        mtime=1_600_000_020,
    )
    (ftp_server["root"] / "right").mkdir()

    provider = _provider(provider_module, ftp_server)
    sessions = _SessionManager(provider)
    try:
        _synchronizer(tmp_path, sessions).synchronize(
            "ftp://Test/left", "ftp://Test/right", {}
        )
    finally:
        provider.close()

    assert (ftp_server["root"] / "right" / "one.txt").read_text(
        encoding="utf-8"
    ) == "one"
    assert (
        ftp_server["root"] / "right" / "sub" / "two.txt"
    ).read_text(encoding="utf-8") == "two"
    assert not list((ftp_server["root"] / "right").rglob("*.qfpart"))
    assert abs(
        (ftp_server["root"] / "right" / "one.txt").stat().st_mtime
        - 1_600_000_000
    ) < 1


def test_two_way_remote_sync_updates_and_deletes_with_snapshot(
    provider_module, ftp_server, tmp_path
):
    local = tmp_path / "local"
    local.mkdir()
    (ftp_server["root"] / "remote").mkdir()
    _write(local / "local.txt", "local", mtime=1_600_000_000)
    _write(
        ftp_server["root"] / "remote" / "remote.txt",
        "remote",
        mtime=1_600_000_010,
    )
    options = {"two_way": True, "delete": True}

    provider = _provider(provider_module, ftp_server)
    sessions = _SessionManager(provider)
    synchronizer = _synchronizer(tmp_path, sessions)
    try:
        synchronizer.synchronize(str(local), "ftp://Test/remote", options)
        assert (local / "remote.txt").read_text(encoding="utf-8") == "remote"
        assert (
            ftp_server["root"] / "remote" / "local.txt"
        ).read_text(encoding="utf-8") == "local"

        (ftp_server["root"] / "remote" / "local.txt").unlink()
        _write(local / "remote.txt", "updated", mtime=1_600_000_200)
        synchronizer.synchronize(str(local), "ftp://Test/remote", options)
    finally:
        provider.close()

    assert not (local / "local.txt").exists()
    assert (
        ftp_server["root"] / "remote" / "remote.txt"
    ).read_text(encoding="utf-8") == "updated"


def test_remote_sync_does_not_pass_remote_urls_to_local_filesystem(
    provider_module, ftp_server, tmp_path, monkeypatch
):
    _write(ftp_server["root"] / "remote" / "file.txt", "remote")
    local = tmp_path / "local"
    local.mkdir()

    original_scandir = os.scandir
    original_isdir = os.path.isdir
    original_abspath = os.path.abspath
    original_realpath = os.path.realpath

    def guarded_scandir(path):
        if "://" in str(path):
            raise AssertionError(f"remote URL reached os.scandir: {path}")
        return original_scandir(path)

    def guarded_isdir(path):
        if "://" in str(path):
            raise AssertionError(f"remote URL reached os.path.isdir: {path}")
        return original_isdir(path)

    def guarded_abspath(path):
        if "://" in str(path):
            raise AssertionError(f"remote URL reached os.path.abspath: {path}")
        return original_abspath(path)

    def guarded_realpath(path):
        if "://" in str(path):
            raise AssertionError(f"remote URL reached os.path.realpath: {path}")
        return original_realpath(path)

    monkeypatch.setattr(os, "scandir", guarded_scandir)
    monkeypatch.setattr(os.path, "isdir", guarded_isdir)
    monkeypatch.setattr(os.path, "abspath", guarded_abspath)
    monkeypatch.setattr(os.path, "realpath", guarded_realpath)

    provider = _provider(provider_module, ftp_server)
    sessions = _SessionManager(provider)
    try:
        _synchronizer(tmp_path, sessions).synchronize(
            str(local), "ftp://Test/remote", {"direction": "rtl"}
        )
    finally:
        provider.close()

    assert (local / "file.txt").read_text(encoding="utf-8") == "remote"


class _AuthFailureProvider:
    def __init__(self):
        self.closed = False

    def listdir(self, path):
        raise RemoteAuthenticationError("bad password")

    def close(self):
        self.closed = True


class _RecordingSessionManager:
    def __init__(self, provider):
        self.provider = provider
        self.closed = []

    def get(self, scheme, profile):
        return self.provider

    def close(self, scheme, profile):
        self.closed.append((scheme, profile))
        if self.provider is not None:
            self.provider.close()


def test_authentication_failure_closes_the_session(tmp_path):
    provider = _AuthFailureProvider()
    sessions = _RecordingSessionManager(provider)
    left = tmp_path / "left"
    left.mkdir()
    engine = SyncEngine(session_manager=sessions)

    with pytest.raises(RemoteAuthenticationError):
        engine.synchronize(str(left), "ftp://Test/remote", {})

    assert provider.closed is True
    assert sessions.closed == [("ftp", "test")]


def test_unavailable_connection_is_reported_by_directory_synchronizer(tmp_path):
    left = tmp_path / "left"
    left.mkdir()
    synchronizer = DirectorySynchronizer(
        session_manager=_RecordingSessionManager(None),
        state_store=SyncStateStore(str(tmp_path / "state.json")),
    )

    with pytest.raises(DirectorySynchronizerError) as error:
        synchronizer.synchronize(str(left), "ftp://Test/remote", {})

    assert "not open" in str(error.value)


def test_remote_to_remote_rejects_root_with_its_subfolder(tmp_path):
    engine = SyncEngine(session_manager=_RecordingSessionManager(None))
    with pytest.raises(RemoteSyncError):
        engine.synchronize("ftp://Test/", "ftp://Test/child", {})
