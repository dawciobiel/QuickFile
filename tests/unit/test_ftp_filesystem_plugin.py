# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The bundled FTP plugin lists real directories over the local loopback.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import importlib.util
import json
import os
import sys
import threading

import pytest
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteFileSystemError,
)
from tests.plugin_helpers import get_latest_plugin_path


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def plugin_dir():
    return get_latest_plugin_path("org.quickfile", "ftp_filesystem")


@pytest.fixture(scope="module")
def provider_module(plugin_dir):
    return _load_module(
        "quickfile_ftp_provider", os.path.join(plugin_dir, "ftp_provider.py")
    )


@pytest.fixture(scope="module")
def plugin_module(plugin_dir):
    sys.path.insert(0, plugin_dir)
    try:
        return _load_module("quickfile_ftp_plugin", os.path.join(plugin_dir, "plugin.py"))
    finally:
        sys.path.remove(plugin_dir)
        sys.modules.pop("ftp_provider", None)


@pytest.fixture
def ftp_server(tmp_path):
    (tmp_path / "hello.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "subdir").mkdir()
    (tmp_path / "subdir" / "nested.txt").write_text("nested", encoding="utf-8")
    (tmp_path / "zażółć.txt").write_text("utf-8", encoding="utf-8")

    authorizer = DummyAuthorizer()
    authorizer.add_user("user", "pass", str(tmp_path), perm="elradfmwMT")
    handler = FTPHandler
    handler.authorizer = authorizer
    handler.banner = "QuickFile test server"

    server = FTPServer(("127.0.0.1", 0), handler)

    def serve():
        try:
            server.serve_forever(timeout=0.05)
        except OSError:
            # The fixture may close the server before this thread reaches its
            # start-up log line; that is a teardown race, not a test failure.
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield {
            "host": "127.0.0.1",
            "port": server.socket.getsockname()[1],
            "root": str(tmp_path),
        }
    finally:
        server.close_all()
        thread.join(timeout=5)


def _profile(server, **overrides):
    profile = {
        "name": "Test",
        "protocol": "ftp",
        "host": server["host"],
        "port": server["port"],
        "username": "user",
        "start_path": "/",
    }
    profile.update(overrides)
    return profile


def test_plugin_metadata_declares_the_schemes_it_handles(plugin_dir):
    with open(os.path.join(plugin_dir, "metadata.json"), encoding="utf-8") as handle:
        metadata = json.load(handle)

    assert metadata["version"] == "1.6.0"
    assert metadata["type"] == "remote_filesystem"
    assert metadata["schemes"] == ["ftp", "ftps", "sftp"]
    assert metadata["sandboxed"] is False


def test_plugin_creates_a_provider_for_ftp(plugin_module, ftp_server):
    plugin = plugin_module.FtpFileSystemPlugin()

    assert plugin.get_schemes() == ["ftp", "ftps", "sftp"]
    filesystem = plugin.create_filesystem(_profile(ftp_server), "pass")
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert {"hello.txt", "subdir", "zażółć.txt"} <= names


def test_ftps_uses_the_tls_client(provider_module):
    filesystem = provider_module.FtpFileSystem(
        {
            "protocol": "ftps",
            "host": "example.com",
            "port": 21,
            "username": "",
        }
    )
    assert filesystem._create_client().__class__.__name__ == "FTP_TLS"


def test_listing_returns_sizes_and_directory_flags(provider_module, ftp_server):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
        nested = filesystem.listdir("/subdir")
    finally:
        filesystem.close()

    assert entries["subdir"].is_dir is True
    assert entries["hello.txt"].is_dir is False
    assert entries["hello.txt"].size == 5
    assert entries["hello.txt"].path == "/hello.txt"
    assert [entry.name for entry in nested] == ["nested.txt"]


def test_wrong_password_is_an_authentication_error(provider_module, ftp_server):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "wrong")
    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()


def test_list_fallback_parses_unix_output(provider_module, ftp_server):
    class FakeClient:
        def mlsd(self, path, facts=None):
            import ftplib

            raise ftplib.error_perm("500 MLSD not understood")

        def retrlines(self, command, callback):
            callback("total 2")
            callback("-rw-r--r-- 1 user group 5 Jan 02 12:30 hello.txt")
            callback("drwxr-xr-x 2 user group 0 Jan 02 2025 subdir")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert entries["hello.txt"].size == 5
    assert entries["hello.txt"].is_dir is False
    assert entries["subdir"].is_dir is True
    assert entries["subdir"].modified == "2025-01-02 00:00:00"


def test_broken_connection_is_dropped_for_the_next_refresh(provider_module):
    class BrokenClient:
        def __init__(self):
            self.closed = False

        def mlsd(self, path, facts=None):
            raise OSError("connection reset")

        def close(self):
            self.closed = True

    filesystem = provider_module.FtpFileSystem(
        {"protocol": "ftp", "host": "example.com", "port": 21, "username": ""}
    )
    client = BrokenClient()
    filesystem._client = client

    with pytest.raises(RemoteFileSystemError):
        filesystem.listdir("/")

    assert filesystem._client is None
    assert client.closed is True


def test_download_writes_the_file_and_reports_each_chunk(
    provider_module, ftp_server, tmp_path
):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    target_dir = tmp_path / "downloads"
    target_dir.mkdir()
    target = target_dir / "hello.txt"
    chunks = []
    try:
        written = filesystem.download_file(
            "/hello.txt", str(target), progress=chunks.append
        )
    finally:
        filesystem.close()

    assert target.read_text(encoding="utf-8") == "hello"
    assert written == 5
    assert sum(chunks) == 5


def test_upload_writes_the_file_on_the_server(provider_module, ftp_server, tmp_path):
    source_dir = tmp_path / "uploads"
    source_dir.mkdir()
    source = source_dir / "report.txt"
    source.write_text("uploaded", encoding="utf-8")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    chunks = []
    try:
        written = filesystem.upload_file(
            str(source), "/report.txt", progress=chunks.append
        )
    finally:
        filesystem.close()

    assert written == 8
    assert sum(chunks) == 8
    assert (tmp_path / "report.txt").read_text(encoding="utf-8") == "uploaded"


def test_mkdir_rename_and_remove_change_the_server(provider_module, ftp_server, tmp_path):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        filesystem.mkdir("/created")
        assert (tmp_path / "created").is_dir()

        filesystem.rename("/created", "/renamed")
        assert not (tmp_path / "created").exists()
        assert (tmp_path / "renamed").is_dir()

        filesystem.rename("/hello.txt", "/renamed/hello.txt")
        assert (tmp_path / "renamed" / "hello.txt").read_text(encoding="utf-8") == "hello"

        filesystem.remove("/renamed/hello.txt")
        filesystem.remove("/renamed", is_dir=True)
    finally:
        filesystem.close()

    assert not (tmp_path / "renamed").exists()


def test_cancelling_a_download_drops_the_connection(
    provider_module, ftp_server, tmp_path
):
    from app.plugin_system.api import RemoteTransferCancelled

    target_dir = tmp_path / "downloads"
    target_dir.mkdir()
    target = target_dir / "hello.txt"

    def checkpoint():
        raise RemoteTransferCancelled("cancelled")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        with pytest.raises(RemoteTransferCancelled):
            filesystem.download_file("/hello.txt", str(target), checkpoint=checkpoint)

        # The interrupted command may leave a reply on the shared channel.
        assert filesystem._client is None
    finally:
        filesystem.close()


def test_a_listing_waits_for_a_running_transfer(provider_module):
    """Browsing and transferring share one control channel, so they serialise."""
    filesystem = provider_module.FtpFileSystem(
        {"protocol": "ftp", "host": "example.com", "port": 21, "username": ""}
    )
    started = threading.Event()
    release = threading.Event()

    class FakeClient:
        def delete(self, path):
            started.set()
            assert release.wait(2)

    filesystem._client = FakeClient()
    transfer = threading.Thread(target=filesystem.remove, args=("/anything.txt",))
    transfer.start()
    try:
        assert started.wait(2)

        acquired = []

        def probe():
            got = filesystem._lock.acquire(timeout=0.1)
            acquired.append(got)
            if got:
                filesystem._lock.release()

        waiter = threading.Thread(target=probe)
        waiter.start()
        waiter.join(timeout=2)

        assert acquired == [False]
    finally:
        release.set()
        transfer.join(timeout=2)

    assert transfer.is_alive() is False



def test_list_fallback_drops_names_that_could_leave_the_directory(provider_module):
    import ftplib

    class FakeClient:
        def mlsd(self, path, facts=None):
            raise ftplib.error_perm("500 MLSD not understood")

        def retrlines(self, command, callback):
            callback("total 2")
            callback("-rw-r--r-- 1 user group 5 Jan 02 12:30 ../escape.txt")
            callback("-rw-r--r-- 1 user group 5 Jan 02 12:30 safe.txt")

    filesystem = provider_module.FtpFileSystem(
        {"protocol": "ftp", "host": "example.com", "port": 21, "username": ""}
    )
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        names = [entry.name for entry in filesystem.listdir("/pub")]
    finally:
        filesystem.close()

    assert names == ["safe.txt"]


def test_cancelling_an_upload_drops_the_connection(
    provider_module, ftp_server, tmp_path
):
    from app.plugin_system.api import RemoteTransferCancelled

    source_dir = tmp_path / "uploads"
    source_dir.mkdir()
    source = source_dir / "large.txt"
    source.write_bytes(b"x" * 20000)

    def checkpoint():
        raise RemoteTransferCancelled("cancelled")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        with pytest.raises(RemoteTransferCancelled):
            filesystem.upload_file(str(source), "/large.txt", checkpoint=checkpoint)

        assert filesystem._client is None
    finally:
        filesystem.close()


def test_download_with_offset_resumes_an_interrupted_download(
    provider_module, ftp_server, tmp_path
):
    target_dir = tmp_path / "downloads"
    target_dir.mkdir()
    target = target_dir / "hello.txt"
    target.write_text("he", encoding="utf-8")
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    chunks = []
    try:
        written = filesystem.download_file(
            "/hello.txt", str(target), progress=chunks.append, offset=2
        )
    finally:
        filesystem.close()

    assert target.read_text(encoding="utf-8") == "hello"
    assert written == 3
    assert sum(chunks) == 3


def test_upload_with_offset_resumes_an_interrupted_upload(
    provider_module, ftp_server, tmp_path
):
    root = ftp_server["root"]
    with open(os.path.join(root, "resume.txt"), "w", encoding="utf-8") as handle:
        handle.write("he")
    source_dir = tmp_path / "uploads"
    source_dir.mkdir()
    source = source_dir / "resume.txt"
    source.write_text("hello", encoding="utf-8")
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    chunks = []
    try:
        written = filesystem.upload_file(
            str(source), "/resume.txt", progress=chunks.append, offset=2
        )
    finally:
        filesystem.close()

    assert written == 3
    assert sum(chunks) == 3
    with open(os.path.join(root, "resume.txt"), encoding="utf-8") as handle:
        assert handle.read() == "hello"


def test_set_modified_time_updates_the_remote_file(
    provider_module, ftp_server
):
    fixed = 1_700_000_000.0
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        filesystem.set_modified_time("/hello.txt", fixed)
    finally:
        filesystem.close()

    modified = os.stat(
        os.path.join(ftp_server["root"], "hello.txt")
    ).st_mtime
    assert abs(modified - fixed) < 1


def test_listing_exposes_the_modification_time_as_an_epoch(
    provider_module, ftp_server
):
    fixed = 1_700_000_000.0
    os.utime(
        os.path.join(ftp_server["root"], "hello.txt"), (fixed, fixed)
    )
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert abs(entries["hello.txt"].modified_epoch - fixed) < 1
