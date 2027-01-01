# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote create/rename/delete operations against a real FTP server.

The manager is the host half of the remote mutation contract. These tests use
the bundled provider so planning, recursive deletion and the provider calls run
together over the loopback.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import hashlib
import importlib.util
import os
import stat
import threading
import zlib

import pytest
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

from app.plugin_system.api import (
    Capability,
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystem,
    RemoteFileSystemError,
    RemoteOperationCancelled,
    supports_capability,
)
from app.remote.operations import RemoteOperationError, RemoteOperationManager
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
        "quickfile_ftp_provider_operations", os.path.join(plugin_dir, "ftp_provider.py")
    )


@pytest.fixture
def ftp_server(tmp_path):
    root = tmp_path / "server"
    root.mkdir()
    (root / "hello.txt").write_text("hello", encoding="utf-8")
    (root / "subdir").mkdir()
    (root / "subdir" / "nested.txt").write_text("nested", encoding="utf-8")
    (root / "subdir" / "deep").mkdir()
    (root / "subdir" / "deep" / "inner.txt").write_text("inner", encoding="utf-8")
    (root / "empty").mkdir()

    authorizer = DummyAuthorizer()
    authorizer.add_user("user", "pass", str(root), perm="elradfmwMT")
    handler = FTPHandler
    handler.authorizer = authorizer
    handler.banner = "QuickFile operation test server"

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
        self.events = []

    def set_details(self, value):
        self.details.append(value)

    def emit_data_event(self, name, payload=None):
        self.events.append((name, payload or {}))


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


def _manager(provider):
    sessions = _SessionManager(provider)
    return RemoteOperationManager(sessions), sessions


def test_create_directory(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    task = _Task(["ftp://Test/newdir"], None, {"action": "create_directory"})
    try:
        result = manager.execute(task)
    finally:
        provider.close()

    assert (ftp_server["root"] / "newdir").is_dir()
    assert result["action"] == "create_directory"
    assert task.details == ["newdir"]


def test_create_directory_rejects_an_existing_name(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    task = _Task(["ftp://Test/subdir"], None, {"action": "create_directory"})
    try:
        with pytest.raises(RemoteOperationError, match="already exists"):
            manager.execute(task)
    finally:
        provider.close()


def test_create_file_creates_an_empty_file(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    task = _Task(["ftp://Test/new.txt"], None, {"action": "create_file"})
    try:
        result = manager.execute(task)
    finally:
        provider.close()

    target = ftp_server["root"] / "new.txt"
    assert target.is_file()
    assert target.read_text(encoding="utf-8") == ""
    assert result == {
        "action": "create_file",
        "path": "ftp://Test/new.txt",
    }
    assert task.details == ["new.txt"]


def test_create_file_rejects_existing_entries_and_the_root(
    provider_module, ftp_server
):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        with pytest.raises(RemoteOperationError, match="already exists"):
            manager.execute(
                _Task(
                    ["ftp://Test/hello.txt"],
                    None,
                    {"action": "create_file"},
                )
            )
        with pytest.raises(RemoteOperationError, match="remote root"):
            manager.execute(
                _Task(["ftp://Test/"], None, {"action": "create_file"})
            )
    finally:
        provider.close()

    assert (ftp_server["root"] / "hello.txt").read_text(
        encoding="utf-8"
    ) == "hello"


def test_create_file_reports_a_provider_without_support():
    class Provider(RemoteFileSystem):
        def _listdir(self, path):
            return []

    manager, _sessions = _manager(Provider({}))
    task = _Task(["ftp://Test/new.txt"], None, {"action": "create_file"})
    with pytest.raises(
        RemoteOperationError, match="does not support creating files"
    ):
        manager.execute(task)


def test_rename_file_and_directory(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        manager.execute(
            _Task(
                ["ftp://Test/hello.txt"],
                "ftp://Test/greeting.txt",
                {"action": "rename"},
            )
        )
        manager.execute(
            _Task(
                ["ftp://Test/subdir"],
                "ftp://Test/renamed",
                {"action": "rename"},
            )
        )
    finally:
        provider.close()

    assert not (ftp_server["root"] / "hello.txt").exists()
    assert (ftp_server["root"] / "greeting.txt").read_text(encoding="utf-8") == "hello"
    assert not (ftp_server["root"] / "subdir").exists()
    assert (ftp_server["root"] / "renamed" / "nested.txt").exists()


def test_rename_rejects_an_existing_target(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    task = _Task(
        ["ftp://Test/hello.txt"],
        "ftp://Test/subdir",
        {"action": "rename"},
    )
    try:
        with pytest.raises(RemoteOperationError, match="already exists"):
            manager.execute(task)
    finally:
        provider.close()


def test_rename_must_stay_in_the_same_folder(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    task = _Task(
        ["ftp://Test/hello.txt"],
        "ftp://Test/subdir/moved.txt",
        {"action": "rename"},
    )
    try:
        with pytest.raises(RemoteOperationError, match="same folder"):
            manager.execute(task)
    finally:
        provider.close()


def test_delete_a_file(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        result = manager.execute(
            _Task(["ftp://Test/hello.txt"], None, {"action": "delete"})
        )
    finally:
        provider.close()

    assert result == {"action": "delete", "entries": 1}
    assert not (ftp_server["root"] / "hello.txt").exists()


def test_delete_a_directory_tree_and_report_progress(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    progress = []
    try:
        result = manager.execute(
            _Task(["ftp://Test/subdir"], None, {"action": "delete"}),
            progress_callback=progress.append,
        )
    finally:
        provider.close()

    assert result == {"action": "delete", "entries": 4}
    assert not (ftp_server["root"] / "subdir").exists()
    assert progress[-1] == 100


def test_delete_rejects_the_remote_root(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        with pytest.raises(RemoteOperationError, match="root"):
            manager.execute(_Task(["ftp://Test/"], None, {"action": "delete"}))
    finally:
        provider.close()


def test_delete_reports_a_missing_entry(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        with pytest.raises(RemoteOperationError, match="not found"):
            manager.execute(
                _Task(["ftp://Test/missing.txt"], None, {"action": "delete"})
            )
    finally:
        provider.close()


def test_cancellation_stops_before_the_first_removal(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        with pytest.raises(RemoteOperationCancelled):
            manager.execute(
                _Task(["ftp://Test/subdir"], None, {"action": "delete"}),
                task_context=_CancelledContext(),
            )
    finally:
        provider.close()

    assert (ftp_server["root"] / "subdir" / "nested.txt").exists()


def test_an_unknown_action_is_reported(tmp_path):
    manager = RemoteOperationManager(_SessionManager(None))

    with pytest.raises(RemoteOperationError, match="Unknown remote operation"):
        manager.execute(_Task([], None, {"action": "unknown_action"}))


def test_set_permissions_changes_a_remote_file(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    task = _Task(
        ["ftp://Test/hello.txt"],
        None,
        {"action": "set_permissions", "mode": 0o640},
    )
    try:
        result = manager.execute(task)
    finally:
        provider.close()

    assert result == {
        "action": "set_permissions",
        "path": "/hello.txt",
        "mode": 0o640,
    }
    assert task.details == ["hello.txt"]
    local = os.stat(os.path.join(ftp_server["root"], "hello.txt"))
    assert stat.S_IMODE(local.st_mode) == 0o640


def test_set_permissions_accepts_an_octal_string(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        result = manager.execute(
            _Task(
                ["ftp://Test/hello.txt"],
                None,
                {"action": "set_permissions", "mode": "0640"},
            )
        )
    finally:
        provider.close()

    assert result["mode"] == 0o640


def test_set_permissions_rejects_the_remote_root(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        with pytest.raises(RemoteOperationError, match="root"):
            manager.execute(
                _Task(
                    ["ftp://Test/"],
                    None,
                    {"action": "set_permissions", "mode": 0o755},
                )
            )
    finally:
        provider.close()


def test_set_permissions_reports_a_missing_entry(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        with pytest.raises(RemoteOperationError, match="not found"):
            manager.execute(
                _Task(
                    ["ftp://Test/missing.txt"],
                    None,
                    {"action": "set_permissions", "mode": 0o644},
                )
            )
    finally:
        provider.close()


@pytest.mark.parametrize("mode", [None, True, -1, 0o10000, "no-mode"])
def test_set_permissions_rejects_an_invalid_mode(mode):
    manager = RemoteOperationManager(_SessionManager(None))

    with pytest.raises(RemoteOperationError, match="Invalid permission mode"):
        manager.execute(
            _Task(
                ["ftp://Test/hello.txt"],
                None,
                {"action": "set_permissions", "mode": mode},
            )
        )


class _OwnershipProvider:
    def __init__(self):
        self.calls = []
        self.entries = {
            "/": [
                RemoteEntry(
                    "hello.txt",
                    "/hello.txt",
                    False,
                    5,
                    owner="1000",
                    group="100",
                )
            ]
        }

    def listdir(self, path):
        return list(self.entries.get(path, []))

    def set_ownership(self, path, owner="", group=""):
        self.calls.append((path, owner, group))

    def close(self):
        pass


def test_set_ownership_sends_owner_and_group_to_the_provider():
    provider = _OwnershipProvider()
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/hello.txt"],
        None,
        {"action": "set_ownership", "owner": " 2000 ", "group": " 2001 "},
    )

    result = manager.execute(task)

    assert result == {
        "action": "set_ownership",
        "path": "/hello.txt",
        "owner": "2000",
        "group": "2001",
    }
    assert task.details == ["hello.txt"]
    assert provider.calls == [("/hello.txt", "2000", "2001")]


def test_set_ownership_supports_changing_only_one_side():
    provider = _OwnershipProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    result = manager.execute(
        _Task(
            ["ftp://Test/hello.txt"],
            None,
            {"action": "set_ownership", "owner": "", "group": "2001"},
        )
    )

    assert result["owner"] == ""
    assert result["group"] == "2001"
    assert provider.calls == [("/hello.txt", "", "2001")]


def test_set_ownership_rejects_the_remote_root():
    provider = _OwnershipProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(RemoteOperationError, match="root"):
        manager.execute(
            _Task(
                ["ftp://Test/"],
                None,
                {"action": "set_ownership", "owner": "1000"},
            )
        )
    assert provider.calls == []


def test_set_ownership_reports_a_missing_entry():
    provider = _OwnershipProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(RemoteOperationError, match="not found"):
        manager.execute(
            _Task(
                ["ftp://Test/missing.txt"],
                None,
                {"action": "set_ownership", "owner": "1000"},
            )
        )
    assert provider.calls == []


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"owner": "", "group": ""},
        {"owner": "   ", "group": None},
    ],
)
def test_set_ownership_rejects_an_empty_request(options):
    provider = _OwnershipProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(
        RemoteOperationError, match="cannot both be empty"
    ):
        manager.execute(
            _Task(
                ["ftp://Test/hello.txt"],
                None,
                {"action": "set_ownership", **options},
            )
        )
    assert provider.calls == []


@pytest.mark.parametrize(
    "options",
    [
        {"owner": 1000},
        {"owner": True},
        {"group": "1000\nDELE /x"},
        {"owner": "x" * 256},
    ],
)
def test_set_ownership_rejects_invalid_values(options):
    provider = _OwnershipProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(RemoteOperationError, match="Invalid owner or group"):
        manager.execute(
            _Task(
                ["ftp://Test/hello.txt"],
                None,
                {"action": "set_ownership", **options},
            )
        )
    assert provider.calls == []


class _AuthFailureProvider:
    def __init__(self):
        self.closed = False

    def listdir(self, path):
        raise RemoteAuthenticationError("bad password")

    def close(self):
        self.closed = True


def test_authentication_failure_evicts_the_session():
    provider = _AuthFailureProvider()
    sessions = _SessionManager(provider)
    manager = RemoteOperationManager(sessions)

    with pytest.raises(RemoteAuthenticationError):
        manager.execute(
            _Task(["ftp://Test/hello.txt"], None, {"action": "delete"})
        )

    assert sessions.closed == [("ftp", "test")]
    assert provider.closed is True


class _SymlinkDeleteProvider:
    def __init__(self):
        self.listings = []
        self.removed = []
        self.entries = {
            "/": [
                RemoteEntry(
                    "linked_dir",
                    "/linked_dir",
                    True,
                    is_symlink=True,
                    link_target="target",
                ),
                RemoteEntry("tree", "/tree", True),
            ],
            "/tree": [
                RemoteEntry(
                    "nested_link",
                    "/tree/nested_link",
                    True,
                    is_symlink=True,
                    link_target="../target",
                ),
                RemoteEntry("plain.txt", "/tree/plain.txt", False, 4),
            ],
            "/target": [
                RemoteEntry("keep.txt", "/target/keep.txt", False, 4),
            ],
        }

    def listdir(self, path):
        self.listings.append(path)
        return list(self.entries[path])

    def remove(self, path, is_dir=False):
        self.removed.append((path, is_dir))

    def close(self):
        pass


def test_delete_removes_symlinks_as_leaves_without_walking_their_targets():
    provider = _SymlinkDeleteProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    result = manager.execute(
        _Task(
            ["ftp://Test/linked_dir", "ftp://Test/tree"],
            None,
            {"action": "delete"},
        )
    )

    assert result == {"action": "delete", "entries": 4}
    assert provider.removed == [
        ("/linked_dir", False),
        ("/tree/nested_link", False),
        ("/tree/plain.txt", False),
        ("/tree", True),
    ]
    assert "/target" not in provider.listings
    assert "/tree/nested_link" not in provider.listings


class _SymlinkCreateProvider:
    def __init__(self):
        self.created = []
        self.entries = {
            "/": [
                RemoteEntry("hello.txt", "/hello.txt", False, 5),
                RemoteEntry("subdir", "/subdir", True),
            ],
            "/subdir": [
                RemoteEntry("nested.txt", "/subdir/nested.txt", False, 6),
            ],
        }

    def listdir(self, path):
        return list(self.entries.get(path, []))

    def create_symlink(self, link_path, target_path):
        self.created.append((link_path, target_path))

    def close(self):
        pass


def test_create_symlink_stores_a_relative_target_next_to_the_link():
    provider = _SymlinkCreateProvider()
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/link.txt"],
        "ftp://Test/hello.txt",
        {"action": "create_symlink"},
    )

    result = manager.execute(task)

    assert result == {"action": "create_symlink", "path": "/link.txt"}
    assert provider.created == [("/link.txt", "hello.txt")]
    assert task.details == ["link.txt"]


def test_create_symlink_in_a_subdirectory_resolves_the_target_relatively():
    provider = _SymlinkCreateProvider()
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/subdir/link.txt"],
        "ftp://Test/hello.txt",
        {"action": "create_symlink"},
    )

    result = manager.execute(task)

    assert result == {
        "action": "create_symlink",
        "path": "/subdir/link.txt",
    }
    assert provider.created == [("/subdir/link.txt", "../hello.txt")]


def test_create_symlink_must_stay_on_the_same_connection():
    provider = _SymlinkCreateProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(RemoteOperationError, match="same connection"):
        manager.execute(
            _Task(
                ["ftp://Test/link.txt"],
                "ftp://Other/hello.txt",
                {"action": "create_symlink"},
            )
        )
    assert provider.created == []


def test_create_symlink_rejects_root_missing_and_existing_paths():
    provider = _SymlinkCreateProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(RemoteOperationError, match="root"):
        manager.execute(
            _Task(
                ["ftp://Test/"],
                "ftp://Test/hello.txt",
                {"action": "create_symlink"},
            )
        )
    with pytest.raises(RemoteOperationError, match="not found"):
        manager.execute(
            _Task(
                ["ftp://Test/missing/link.txt"],
                "ftp://Test/hello.txt",
                {"action": "create_symlink"},
            )
        )
    with pytest.raises(RemoteOperationError, match="already exists"):
        manager.execute(
            _Task(
                ["ftp://Test/hello.txt"],
                "ftp://Test/subdir/nested.txt",
                {"action": "create_symlink"},
            )
        )
    with pytest.raises(RemoteOperationError, match="not found"):
        manager.execute(
            _Task(
                ["ftp://Test/link.txt"],
                "ftp://Test/missing.txt",
                {"action": "create_symlink"},
            )
        )
    assert provider.created == []


def test_create_symlink_reports_a_provider_without_symlink_support():
    from app.plugin_system.api import RemoteFileSystemError

    class UnsupportedProvider:
        def listdir(self, path):
            return [RemoteEntry("hello.txt", "/hello.txt", False, 5)]

        def create_symlink(self, link_path, target_path):
            raise RemoteFileSystemError(
                "This remote file system does not support symbolic links."
            )

        def close(self):
            pass

    manager = RemoteOperationManager(
        _SessionManager(UnsupportedProvider())
    )

    with pytest.raises(RemoteOperationError, match="does not support symbolic"):
        manager.execute(
            _Task(
                ["ftp://Test/link.txt"],
                "ftp://Test/hello.txt",
                {"action": "create_symlink"},
            )
        )


def test_directory_size_sums_nested_files_and_reports_progress(
    provider_module, ftp_server
):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    progress = []
    try:
        result = manager.execute(
            _Task(
                ["ftp://Test/"],
                None,
                {"action": "directory_size"},
            ),
            progress_callback=progress.append,
        )
    finally:
        provider.close()

    assert result == {
        "action": "directory_size",
        "path": "ftp://Test/",
        "size": 16,
    }
    assert progress[-1] == 100


def test_directory_size_scans_a_subdirectory(provider_module, ftp_server):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        result = manager.execute(
            _Task(
                ["ftp://Test/subdir"],
                None,
                {"action": "directory_size"},
            )
        )
    finally:
        provider.close()

    assert result == {
        "action": "directory_size",
        "path": "ftp://Test/subdir",
        "size": 11,
    }


def test_directory_size_rejects_a_file_and_a_missing_entry(
    provider_module, ftp_server
):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        with pytest.raises(RemoteOperationError, match="not a directory"):
            manager.execute(
                _Task(
                    ["ftp://Test/hello.txt"],
                    None,
                    {"action": "directory_size"},
                )
            )
        with pytest.raises(RemoteOperationError, match="not found"):
            manager.execute(
                _Task(
                    ["ftp://Test/missing"],
                    None,
                    {"action": "directory_size"},
                )
            )
    finally:
        provider.close()


class _DirectorySizeProvider:
    def __init__(self):
        self.listings = []
        self.entries = {
            "/": [
                RemoteEntry("tree", "/tree", True),
                RemoteEntry("link", "/link", True, is_symlink=True),
            ],
            "/tree": [
                RemoteEntry("file.txt", "/tree/file.txt", False, 10),
                RemoteEntry("nested", "/tree/nested", True),
                RemoteEntry(
                    "file_link",
                    "/tree/file_link",
                    False,
                    100,
                    is_symlink=True,
                ),
            ],
            "/tree/nested": [
                RemoteEntry("inner.txt", "/tree/nested/inner.txt", False, 5),
            ],
        }

    def listdir(self, path):
        self.listings.append(path)
        return list(self.entries.get(path, []))

    def close(self):
        pass


def test_directory_size_skips_symlinks_and_never_follows_links():
    provider = _DirectorySizeProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    result = manager.execute(
        _Task(
            ["ftp://Test/tree"],
            None,
            {"action": "directory_size"},
        )
    )

    assert result == {
        "action": "directory_size",
        "path": "ftp://Test/tree",
        "size": 15,
    }
    assert provider.listings == ["/", "/tree", "/tree/nested"]

    provider.listings.clear()
    with pytest.raises(RemoteOperationCancelled):
        manager.execute(
            _Task(
                ["ftp://Test/"],
                None,
                {"action": "directory_size"},
            ),
            task_context=_CancelledContext(),
        )

    assert provider.listings == []


class _ChecksumProvider:
    def __init__(self, files, entries):
        self.files = files
        self.entries = entries
        self.listings = []
        self.streamed = []
        self.uploaded = []
        self.upload_error = None
        self.checkpoints = 0
        self.closed = 0

    def listdir(self, path):
        self.listings.append(path)
        return list(self.entries.get(path, []))

    def download_stream(
        self, remote_path, writable, progress=None, checkpoint=None, offset=0
    ):
        self.streamed.append(remote_path)
        data = self.files[remote_path]
        for index in range(0, len(data), 4):
            if checkpoint is not None:
                self.checkpoints += 1
                checkpoint()
            chunk = data[index:index + 4]
            writable.write(chunk)
            if progress is not None:
                progress(len(chunk))
        return len(data)

    def upload_stream(
        self, readable, remote_path, progress=None, checkpoint=None, offset=0
    ):
        if self.upload_error is not None:
            raise self.upload_error
        if checkpoint is not None:
            self.checkpoints += 1
            checkpoint()
        data = readable.read()
        self.uploaded.append((remote_path, data))
        self.files[remote_path] = data
        return len(data)

    def close(self):
        self.closed += 1


def _expected_digests(data, algorithms):
    expected = {}
    for algorithm in algorithms:
        if algorithm == "crc32":
            expected[algorithm] = f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"
        else:
            expected[algorithm] = hashlib.new(algorithm, data).hexdigest()
    return expected


def test_calculate_checksum_streams_remote_files_without_local_io(mocker):
    open_local = mocker.patch(
        "builtins.open", side_effect=AssertionError("local file opened")
    )
    files = {
        "/alpha.txt": b"hello",
        "/dir/beta.bin": b"\x00\x01\x02\x03\x04",
    }
    provider = _ChecksumProvider(
        files,
        {
            "/": [RemoteEntry("alpha.txt", "/alpha.txt", False, 5)],
            "/dir": [RemoteEntry("beta.bin", "/dir/beta.bin", False, 5)],
        },
    )
    sessions = _SessionManager(provider)
    manager = RemoteOperationManager(sessions)
    algorithms = ["crc32", "md5", "sha1", "sha256"]
    task = _Task(
        ["ftp://Test/alpha.txt", "ftp://Test/dir/beta.bin"],
        None,
        {"action": "calculate_checksum", "algorithms": algorithms},
    )
    progress = []

    result = manager.execute(task, progress_callback=progress.append)

    open_local.assert_not_called()
    assert result == {
        "action": "calculate_checksum",
        "results": {
            "ftp://Test/alpha.txt": _expected_digests(
                files["/alpha.txt"], algorithms
            ),
            "ftp://Test/dir/beta.bin": _expected_digests(
                files["/dir/beta.bin"], algorithms
            ),
        },
    }
    assert provider.listings == ["/", "/dir"]
    assert provider.streamed == ["/alpha.txt", "/dir/beta.bin"]
    assert task.details == ["1/2 alpha.txt", "2/2 beta.bin"]
    assert provider.checkpoints == 4
    assert progress == [40, 50, 90, 99, 100]
    assert sessions.closed == []


class _MetadataChecksumProvider(_ChecksumProvider):
    def __init__(self, files, entries, metadata, capabilities=None):
        super().__init__(files, entries)
        self.metadata = metadata
        self.capabilities_value = capabilities
        self.checksum_calls = []

    def capabilities(self):
        if self.capabilities_value is not None:
            return self.capabilities_value
        return frozenset({Capability.REMOTE_CHECKSUM})

    def checksums(self, path, algorithms=None):
        self.checksum_calls.append((path, list(algorithms or [])))
        return dict(self.metadata.get(path, {}))


def test_calculate_checksum_uses_metadata_and_streams_only_missing_files():
    files = {
        "/alpha.txt": b"hello",
        "/dir/beta.bin": b"\x00\x01\x02\x03\x04",
    }
    alpha = files["/alpha.txt"]
    provider = _MetadataChecksumProvider(
        files,
        {
            "/": [RemoteEntry("alpha.txt", "/alpha.txt", False, 5)],
            "/dir": [RemoteEntry("beta.bin", "/dir/beta.bin", False, 5)],
        },
        {
            "/alpha.txt": {
                "MD5": hashlib.md5(alpha).hexdigest().upper(),
                "sha-1": hashlib.sha1(alpha).hexdigest(),
            }
        },
    )
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/alpha.txt", "ftp://Test/dir/beta.bin"],
        None,
        {"action": "calculate_checksum", "algorithms": ["md5", "sha1"]},
    )
    progress = []

    result = manager.execute(task, progress_callback=progress.append)

    assert result["results"]["ftp://Test/alpha.txt"] == {
        "md5": hashlib.md5(alpha).hexdigest(),
        "sha1": hashlib.sha1(alpha).hexdigest(),
    }
    assert result["results"]["ftp://Test/dir/beta.bin"] == _expected_digests(
        files["/dir/beta.bin"], ["md5", "sha1"]
    )
    assert provider.streamed == ["/dir/beta.bin"]
    assert provider.checksum_calls == [
        ("/alpha.txt", ["md5", "sha1"]),
        ("/dir/beta.bin", ["md5", "sha1"]),
    ]
    assert progress == [50, 90, 99, 100]


def test_calculate_checksum_merges_partial_metadata_with_streamed_digest():
    data = b"hello world"
    provider = _MetadataChecksumProvider(
        {"/file.txt": data},
        {"/": [RemoteEntry("file.txt", "/file.txt", False, len(data))]},
        {"/file.txt": {"md5": "0" * 32}},
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    result = manager.execute(
        _Task(
            ["ftp://Test/file.txt"],
            None,
            {
                "action": "calculate_checksum",
                "algorithms": ["md5", "sha256"],
            },
        )
    )

    assert result["results"]["ftp://Test/file.txt"] == {
        "md5": "0" * 32,
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    assert provider.streamed == ["/file.txt"]


def test_calculate_checksum_metadata_only_still_saves_remote_file():
    data = b"hello"
    md5 = hashlib.md5(data).hexdigest()
    provider = _MetadataChecksumProvider(
        {"/alpha.txt": data},
        {"/": [RemoteEntry("alpha.txt", "/alpha.txt", False, 5)]},
        {"/alpha.txt": {"md5": md5}},
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    result = manager.execute(
        _Task(
            ["ftp://Test/alpha.txt"],
            None,
            {
                "action": "calculate_checksum",
                "algorithm": "md5",
                "save_to_file": True,
            },
        )
    )

    assert result["results"]["ftp://Test/alpha.txt"] == {"md5": md5}
    assert provider.streamed == []
    assert provider.uploaded == [
        (
            "/alpha.txt.checksum",
            f"{md5}  alpha.txt\n".encode("utf-8"),
        )
    ]


def test_calculate_checksum_falls_back_when_metadata_returns_nothing():
    data = b"hello"
    provider = _MetadataChecksumProvider(
        {"/alpha.txt": data},
        {"/": [RemoteEntry("alpha.txt", "/alpha.txt", False, 5)]},
        {"/alpha.txt": {"sha1": hashlib.sha1(data).hexdigest()}},
        capabilities=frozenset(),
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    result = manager.execute(
        _Task(
            ["ftp://Test/alpha.txt"],
            None,
            {"action": "calculate_checksum", "algorithm": "sha1"},
        )
    )

    assert result["results"]["ftp://Test/alpha.txt"] == {
        "sha1": hashlib.sha1(data).hexdigest()
    }
    assert provider.streamed == ["/alpha.txt"]
    assert provider.checksum_calls == []


def test_calculate_checksum_saves_remote_checksum_files_without_local_io(
    mocker,
):
    open_local = mocker.patch(
        "builtins.open", side_effect=AssertionError("local file opened")
    )
    files = {
        "/alpha.txt": b"hello",
        "/dir/beta.bin": b"\x00\x01\x02\x03\x04",
    }
    provider = _ChecksumProvider(
        files,
        {
            "/": [RemoteEntry("alpha.txt", "/alpha.txt", False, 5)],
            "/dir": [RemoteEntry("beta.bin", "/dir/beta.bin", False, 5)],
        },
    )
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/alpha.txt", "ftp://Test/dir/beta.bin"],
        None,
        {
            "action": "calculate_checksum",
            "algorithms": ["sha256", "md5"],
            "save_to_file": True,
        },
    )

    result = manager.execute(task)

    open_local.assert_not_called()
    assert result == {
        "action": "calculate_checksum",
        "results": {
            "ftp://Test/alpha.txt": _expected_digests(
                files["/alpha.txt"], ["sha256", "md5"]
            ),
            "ftp://Test/dir/beta.bin": _expected_digests(
                files["/dir/beta.bin"], ["sha256", "md5"]
            ),
        },
    }
    beta = files["/dir/beta.bin"]
    assert provider.uploaded == [
        (
            "/alpha.txt.checksum",
            (
                "md5: "
                f"{hashlib.md5(b'hello').hexdigest()}  alpha.txt\n"
                "sha256: "
                f"{hashlib.sha256(b'hello').hexdigest()}  alpha.txt\n"
            ).encode("utf-8"),
        ),
        (
            "/dir/beta.bin.checksum",
            (
                "md5: "
                + hashlib.md5(beta).hexdigest()
                + "  beta.bin\nsha256: "
                + hashlib.sha256(beta).hexdigest()
                + "  beta.bin\n"
            ).encode("utf-8"),
        ),
    ]


def test_calculate_checksum_overwrites_a_regular_remote_checksum_file():
    files = {"/alpha.txt": b"hello"}
    provider = _ChecksumProvider(
        files,
        {
            "/": [
                RemoteEntry("alpha.txt", "/alpha.txt", False, 5),
                RemoteEntry(
                    "alpha.txt.checksum", "/alpha.txt.checksum", False, 3
                ),
            ],
        },
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    manager.execute(
        _Task(
            ["ftp://Test/alpha.txt"],
            None,
            {
                "action": "calculate_checksum",
                "algorithm": "sha256",
                "save_to_file": True,
            },
        )
    )

    assert provider.uploaded == [
        (
            "/alpha.txt.checksum",
            (
                f"{hashlib.sha256(b'hello').hexdigest()}"
                "  alpha.txt\n"
            ).encode("utf-8"),
        )
    ]


def test_calculate_checksum_rejects_a_directory_checksum_target():
    files = {"/alpha.txt": b"hello"}
    provider = _ChecksumProvider(
        files,
        {
            "/": [
                RemoteEntry("alpha.txt", "/alpha.txt", False, 5),
                RemoteEntry(
                    "alpha.txt.checksum", "/alpha.txt.checksum", True
                ),
            ],
        },
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(
        RemoteOperationError,
        match="not a regular file: ftp://Test/alpha.txt.checksum",
    ):
        manager.execute(
            _Task(
                ["ftp://Test/alpha.txt"],
                None,
                {
                    "action": "calculate_checksum",
                    "algorithm": "sha256",
                    "save_to_file": True,
                },
            )
        )

    assert provider.uploaded == []


def test_calculate_checksum_reports_a_remote_checksum_upload_error():
    files = {"/alpha.txt": b"hello"}
    provider = _ChecksumProvider(
        files,
        {"/": [RemoteEntry("alpha.txt", "/alpha.txt", False, 5)]},
    )
    provider.upload_error = RemoteFileSystemError(
        "Could not upload '/alpha.txt.checksum'"
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(
        RemoteOperationError, match="Could not upload '/alpha.txt.checksum'"
    ):
        manager.execute(
            _Task(
                ["ftp://Test/alpha.txt"],
                None,
                {
                    "action": "calculate_checksum",
                    "algorithm": "sha256",
                    "save_to_file": True,
                },
            )
        )

    assert provider.uploaded == []


def test_calculate_checksum_accepts_one_hyphenated_algorithm():
    data = b"abc"
    provider = _ChecksumProvider(
        {"/file.txt": data},
        {"/": [RemoteEntry("file.txt", "/file.txt", False, len(data))]},
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    result = manager.execute(
        _Task(
            ["ftp://Test/file.txt"],
            None,
            {"action": "calculate_checksum", "algorithm": "SHA-256"},
        )
    )

    assert result["results"]["ftp://Test/file.txt"] == {
        "sha256": hashlib.sha256(data).hexdigest()
    }


def test_calculate_checksum_rejects_missing_or_invalid_inputs():
    files = {"/dir/file.txt": b"data"}
    provider = _ChecksumProvider(
        files,
        {
            "/": [RemoteEntry("dir", "/dir", True)],
            "/dir": [
                RemoteEntry("file.txt", "/dir/file.txt", False, len(b"data"))
            ],
        },
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    cases = [
        (
            ["ftp://Test/"],
            {"action": "calculate_checksum", "algorithm": "md5"},
            "not a file",
        ),
        (
            ["ftp://Test/dir"],
            {"action": "calculate_checksum", "algorithm": "md5"},
            "not a file",
        ),
        (
            ["ftp://Test/missing.txt"],
            {"action": "calculate_checksum", "algorithm": "md5"},
            "not found",
        ),
        (
            ["/tmp/local.txt"],
            {"action": "calculate_checksum", "algorithm": "md5"},
            "Invalid remote location",
        ),
        (
            [],
            {"action": "calculate_checksum", "algorithm": "md5"},
            "No remote files selected",
        ),
        (
            ["ftp://Test/dir/file.txt"],
            {"action": "calculate_checksum"},
            "No checksum algorithm selected",
        ),
        (
            ["ftp://Test/dir/file.txt"],
            {"action": "calculate_checksum", "algorithms": []},
            "No checksum algorithm selected",
        ),
        (
            ["ftp://Test/dir/file.txt"],
            {"action": "calculate_checksum", "algorithms": ["md5", "bogus"]},
            "Unsupported checksum algorithm: bogus",
        ),
        (
            ["ftp://Test/dir/file.txt"],
            {"action": "calculate_checksum", "algorithms": [123]},
            "Unsupported checksum algorithm: 123",
        ),
    ]
    for source_paths, options, message in cases:
        with pytest.raises(RemoteOperationError, match=message):
            manager.execute(_Task(source_paths, None, options))

    assert provider.streamed == []
    assert provider.closed == 0


class _CancelDuringStreamContext:
    def __init__(self):
        self.is_cancelled = False
        self.wait_calls = 0

    def wait_if_paused(self):
        self.wait_calls += 1
        if self.wait_calls >= 3:
            self.is_cancelled = True


def test_calculate_checksum_cancellation_closes_the_stream_session():
    provider = _ChecksumProvider(
        {"/file.txt": b"12345678"},
        {"/": [RemoteEntry("file.txt", "/file.txt", False, 8)]},
    )
    sessions = _SessionManager(provider)
    manager = RemoteOperationManager(sessions)
    task = _Task(
        ["ftp://Test/file.txt"],
        None,
        {"action": "calculate_checksum", "algorithm": "sha256"},
    )

    with pytest.raises(RemoteOperationCancelled):
        manager.execute(task, task_context=_CancelDuringStreamContext())

    assert provider.streamed == ["/file.txt"]
    assert sessions.closed == [("ftp", "test")]
    assert provider.closed == 1


def test_calculate_checksum_stops_before_connecting_when_already_cancelled():
    provider = _ChecksumProvider(
        {"/file.txt": b"data"},
        {"/": [RemoteEntry("file.txt", "/file.txt", False, 4)]},
    )
    sessions = _SessionManager(provider)
    manager = RemoteOperationManager(sessions)

    with pytest.raises(RemoteOperationCancelled):
        manager.execute(
            _Task(
                ["ftp://Test/file.txt"],
                None,
                {"action": "calculate_checksum", "algorithm": "md5"},
            ),
            task_context=_CancelledContext(),
        )

    assert provider.listings == []
    assert provider.streamed == []
    assert sessions.closed == []


def test_calculate_checksum_streams_from_the_real_ftp_provider(
    provider_module, ftp_server
):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    expected = hashlib.sha256(
        (ftp_server["root"] / "hello.txt").read_bytes()
    ).hexdigest()
    try:
        result = manager.execute(
            _Task(
                ["ftp://Test/hello.txt"],
                None,
                {"action": "calculate_checksum", "algorithm": "sha256"},
            )
        )
    finally:
        provider.close()

    assert result["results"]["ftp://Test/hello.txt"] == {
        "sha256": expected
    }


def test_calculate_checksum_saves_the_remote_checksum_on_ftp(
    provider_module, ftp_server
):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    expected = hashlib.sha256(
        (ftp_server["root"] / "hello.txt").read_bytes()
    ).hexdigest()
    try:
        result = manager.execute(
            _Task(
                ["ftp://Test/hello.txt"],
                None,
                {
                    "action": "calculate_checksum",
                    "algorithm": "sha256",
                    "save_to_file": True,
                },
            )
        )
    finally:
        provider.close()

    assert result["results"]["ftp://Test/hello.txt"] == {
        "sha256": expected
    }
    assert (
        (ftp_server["root"] / "hello.txt.checksum").read_text(
            encoding="utf-8"
        )
        == f"{expected}  hello.txt\n"
    )


class _SearchProvider:
    def __init__(self, entries):
        self.entries = entries
        self.listings = []
        self.closed = 0

    def listdir(self, path):
        self.listings.append(path)
        if path not in self.entries:
            raise RemoteFileSystemError(f"Could not list '{path}'")
        return list(self.entries[path])

    def close(self):
        self.closed += 1


class _SearchCapabilityProvider(_SearchProvider):
    def __init__(self, entries, results=None, capabilities=None):
        super().__init__(entries)
        self.results = list(results or [])
        self.capabilities_value = capabilities
        self.search_calls = []
        self.search_checkpoints = 0

    def capabilities(self):
        if self.capabilities_value is not None:
            return self.capabilities_value
        return frozenset({Capability.REMOTE_SEARCH})

    def search(self, path, options=None, checkpoint=None):
        self.search_calls.append((path, dict(options or {})))
        if callable(checkpoint):
            self.search_checkpoints += 1
            checkpoint()
        return list(self.results)


def _search_tree():
    return {
        "/": [
            RemoteEntry("pub", "/pub", True),
        ],
        "/pub": [
            RemoteEntry("alpha.txt", "/pub/alpha.txt", False, 5),
            RemoteEntry("Beta.TXT", "/pub/Beta.TXT", False, 6),
            RemoteEntry(".hidden.txt", "/pub/.hidden.txt", False, 1),
            RemoteEntry("docs", "/pub/docs", True),
            RemoteEntry(
                "linkdir", "/pub/linkdir", True, is_symlink=True
            ),
            RemoteEntry(
                "link.txt", "/pub/link.txt", False, is_symlink=True
            ),
        ],
        "/pub/docs": [
            RemoteEntry("notes.md", "/pub/docs/notes.md", False, 7),
            RemoteEntry("nested.txt", "/pub/docs/nested.txt", False, 8),
            RemoteEntry("secret", "/pub/docs/secret", True),
        ],
        "/pub/docs/secret": [
            RemoteEntry(
                "hidden_from_search.txt",
                "/pub/docs/secret/hidden_from_search.txt",
                False,
                9,
            ),
        ],
    }


def _search_urls(task):
    return [
        payload["path"]
        for name, payload in task.events
        if name == "item_found"
    ]


def test_search_matches_files_without_local_io_and_skips_symlink_dirs(
    mocker,
):
    open_local = mocker.patch(
        "builtins.open", side_effect=AssertionError("local file opened")
    )
    provider = _SearchProvider(_search_tree())
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/pub"],
        None,
        {"action": "search", "file_name": "*.txt"},
    )
    progress = []

    result = manager.execute(task, progress_callback=progress.append)

    open_local.assert_not_called()
    assert result == {
        "action": "search",
        "path": "ftp://Test/pub",
        "count": 6,
    }
    assert _search_urls(task) == [
        "ftp://Test/pub/alpha.txt",
        "ftp://Test/pub/Beta.TXT",
        "ftp://Test/pub/.hidden.txt",
        "ftp://Test/pub/link.txt",
        "ftp://Test/pub/docs/nested.txt",
        "ftp://Test/pub/docs/secret/hidden_from_search.txt",
    ]
    assert provider.listings == [
        "/",
        "/pub",
        "/pub/docs",
        "/pub/docs/secret",
    ]
    assert "/pub/linkdir" not in provider.listings
    assert progress == [100]


def test_search_honours_case_extension_hidden_and_exclusions():
    provider = _SearchProvider(_search_tree())
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/pub"],
        None,
        {
            "action": "search",
            "file_name": "*.txt",
            "include_hidden": False,
            "exclude_paths": [
                "ftp://Test/pub/docs/secret",
                "alpha.txt",
                "ftp://Other/pub/docs",
            ],
        },
    )

    result = manager.execute(task)

    assert _search_urls(task) == [
        "ftp://Test/pub/Beta.TXT",
        "ftp://Test/pub/link.txt",
        "ftp://Test/pub/docs/nested.txt",
    ]
    assert result["count"] == 3
    assert provider.listings == ["/", "/pub", "/pub/docs"]


def test_search_filters_names_and_extensions_with_case_sensitivity():
    provider = _SearchProvider(_search_tree())
    manager = RemoteOperationManager(_SessionManager(provider))
    case_sensitive_name = _Task(
        ["ftp://Test/pub"],
        None,
        {
            "action": "search",
            "file_name": "*.TXT",
            "file_name_case_sensitive": True,
        },
    )

    manager.execute(case_sensitive_name)

    assert _search_urls(case_sensitive_name) == [
        "ftp://Test/pub/Beta.TXT",
    ]

    case_sensitive_extension = _Task(
        ["ftp://Test/pub"],
        None,
        {
            "action": "search",
            "file_name": "*",
            "extension": "md, *.TXT",
            "extension_case_sensitive": True,
        },
    )

    result = manager.execute(case_sensitive_extension)

    assert _search_urls(case_sensitive_extension) == [
        "ftp://Test/pub/Beta.TXT",
        "ftp://Test/pub/docs/notes.md",
    ]
    assert result["count"] == 2


def test_search_can_start_at_the_remote_root():
    provider = _SearchProvider(
        {
            "/": [
                RemoteEntry("root.txt", "/root.txt", False, 1),
                RemoteEntry("sub", "/sub", True),
            ],
            "/sub": [
                RemoteEntry("child.log", "/sub/child.log", False, 2),
            ],
        }
    )
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/"],
        None,
        {"action": "search", "file_name": "*"},
    )

    result = manager.execute(task)

    assert _search_urls(task) == [
        "ftp://Test/root.txt",
        "ftp://Test/sub/child.log",
    ]
    assert result["count"] == 2


def test_search_rejects_invalid_starts_and_exclusions():
    provider = _SearchProvider(_search_tree())
    manager = RemoteOperationManager(_SessionManager(provider))

    cases = [
        (
            [],
            {"action": "search", "file_name": "*"},
            "No remote directory selected",
        ),
        (
            ["ftp://Test/pub", "ftp://Test/docs"],
            {"action": "search", "file_name": "*"},
            "No remote directory selected",
        ),
        (
            ["ftp://Test/pub/missing"],
            {"action": "search", "file_name": "*"},
            "not found",
        ),
        (
            ["ftp://Test/pub/alpha.txt"],
            {"action": "search", "file_name": "*"},
            "not a directory",
        ),
        (
            ["/tmp/local"],
            {"action": "search", "file_name": "*"},
            "Invalid remote location",
        ),
        (
            ["ftp://Test/pub"],
            {
                "action": "search",
                "file_name": "*",
                "exclude_paths": ["ftp:///secret"],
            },
            "Invalid remote location",
        ),
    ]
    for source_paths, options, message in cases:
        with pytest.raises(RemoteOperationError, match=message):
            manager.execute(_Task(source_paths, None, options))

    assert provider.listings == ["/pub", "/pub", "/"]


def test_search_stops_before_listing_when_cancelled():
    provider = _SearchProvider(_search_tree())
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/pub"],
        None,
        {"action": "search", "file_name": "*.txt"},
    )

    with pytest.raises(RemoteOperationCancelled):
        manager.execute(task, task_context=_CancelledContext())

    assert provider.listings == []
    assert task.events == []


def test_search_streams_from_the_real_ftp_provider(
    provider_module, ftp_server
):
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    task = _Task(
        ["ftp://Test/"],
        None,
        {"action": "search", "file_name": "*.txt"},
    )
    try:
        result = manager.execute(task)
    finally:
        provider.close()

    assert set(_search_urls(task)) == {
        "ftp://Test/hello.txt",
        "ftp://Test/subdir/nested.txt",
        "ftp://Test/subdir/deep/inner.txt",
    }
    assert result["count"] == 3


def test_search_uses_provider_side_search_and_rechecks_filters():
    entries = {
        "/": [RemoteEntry("pub", "/pub", True)],
    }
    results = [
        RemoteEntry("ok.txt", "/pub/ok.txt", False, 2),
        RemoteEntry(".hidden.txt", "/pub/.hidden.txt", False, 2),
        RemoteEntry("secret.txt", "/pub/secret/secret.txt", False, 2),
        RemoteEntry("outside.txt", "/public/outside.txt", False, 2),
        RemoteEntry("nested.txt", "/pub/sub/nested.txt", False, 2),
        RemoteEntry("folder.txt", "/pub/folder.txt", True),
        RemoteEntry("ok.txt", "/pub/ok.txt", False, 2),
        RemoteEntry("Beta.TXT", "/pub/Beta.TXT", False, 2),
        RemoteEntry("notes.md", "/pub/notes.md", False, 2),
    ]
    provider = _SearchCapabilityProvider(entries, results=results)
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/pub"],
        None,
        {
            "action": "search",
            "file_name": "*.txt",
            "include_hidden": False,
            "exclude_paths": ["ftp://Test/pub/secret", "other.md"],
            "extension": ".txt, md",
        },
    )
    progress = []

    result = manager.execute(task, progress_callback=progress.append)

    assert result == {
        "action": "search",
        "path": "ftp://Test/pub",
        "count": 3,
    }
    assert _search_urls(task) == [
        "ftp://Test/pub/ok.txt",
        "ftp://Test/pub/sub/nested.txt",
        "ftp://Test/pub/Beta.TXT",
    ]
    assert provider.listings == ["/"]
    assert provider.search_calls == [
        (
            "/pub",
            {
                "file_name": "*.txt",
                "case_sensitive": False,
                "extensions": ["txt", "md"],
                "extension_case_sensitive": False,
                "include_hidden": False,
                "exclude_paths": ["/pub/other.md", "/pub/secret"],
            },
        )
    ]
    assert provider.search_checkpoints == 1
    assert progress == [100]
    assert provider.closed == 0


def test_search_keeps_empty_provider_result_without_tree_fallback():
    provider = _SearchCapabilityProvider({}, results=[])
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/"],
        None,
        {"action": "search", "file_name": "*"},
    )

    result = manager.execute(task)

    assert result == {
        "action": "search",
        "path": "ftp://Test/",
        "count": 0,
    }
    assert provider.search_calls == [
        (
            "/",
            {
                "file_name": "*",
                "case_sensitive": False,
                "extensions": [],
                "extension_case_sensitive": False,
                "include_hidden": True,
                "exclude_paths": [],
            },
        )
    ]
    assert provider.listings == []
    assert task.events == []


def test_search_falls_back_to_tree_when_provider_lacks_capability():
    provider = _SearchCapabilityProvider(
        {
            "/": [
                RemoteEntry("root.txt", "/root.txt", False, 1),
                RemoteEntry("sub", "/sub", True),
            ],
            "/sub": [
                RemoteEntry("child.txt", "/sub/child.txt", False, 2),
            ],
        },
        results=[RemoteEntry("ignored.txt", "/ignored.txt", False, 2)],
        capabilities=frozenset(),
    )
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        ["ftp://Test/"],
        None,
        {"action": "search", "file_name": "*.txt"},
    )

    result = manager.execute(task)

    assert result["count"] == 2
    assert _search_urls(task) == [
        "ftp://Test/root.txt",
        "ftp://Test/sub/child.txt",
    ]
    assert provider.search_calls == []
    assert provider.listings == ["/", "/sub"]


def test_search_provider_failure_propagates_as_remote_operation_error():
    class _FailingSearchProvider(_SearchCapabilityProvider):
        def search(self, path, options=None, checkpoint=None):
            raise RemoteFileSystemError("Drive search failed")

    provider = _FailingSearchProvider({})
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(RemoteOperationError, match="Drive search failed"):
        manager.execute(
            _Task(
                ["ftp://Test/"],
                None,
                {"action": "search", "file_name": "*"},
            )
        )


class _CompareProvider:
    def __init__(self, entries, files):
        self.entries = entries
        self.files = files
        self.listings = []
        self.streamed = []
        self.closed = 0

    def listdir(self, path):
        self.listings.append(path)
        return list(self.entries.get(path, []))

    def download_stream(
        self, remote_path, writable, progress=None, checkpoint=None, offset=0
    ):
        self.streamed.append(remote_path)
        data = self.files[remote_path]
        for index in range(0, len(data), 4):
            if checkpoint is not None:
                checkpoint()
            chunk = data[index:index + 4]
            writable.write(chunk)
            if progress is not None:
                progress(len(chunk))
        return len(data)

    def close(self):
        self.closed += 1


def _compare_task(left, right):
    return _Task([left, right], None, {"action": "compare"})


def test_compare_files_streams_remote_files_without_local_io(mocker):
    open_local = mocker.patch(
        "builtins.open", side_effect=AssertionError("local file opened")
    )
    provider = _CompareProvider(
        {
            "/": [
                RemoteEntry("a.txt", "/a.txt", False, 9),
                RemoteEntry("b.txt", "/b.txt", False, 9),
                RemoteEntry("c.txt", "/c.txt", False, 9),
            ]
        },
        {
            "/a.txt": b"same data",
            "/b.txt": b"same data",
            "/c.txt": b"diff data",
        },
    )
    manager = RemoteOperationManager(_SessionManager(provider))
    progress = []

    same = manager.execute(
        _compare_task("ftp://Test/a.txt", "ftp://Test/b.txt"),
        progress_callback=progress.append,
    )
    different = manager.execute(
        _compare_task("ftp://Test/a.txt", "ftp://Test/c.txt")
    )

    open_local.assert_not_called()
    assert same == {
        "action": "compare",
        "kind": "file",
        "left": "ftp://Test/a.txt",
        "right": "ftp://Test/b.txt",
        "identical": True,
    }
    assert different["identical"] is False
    assert provider.streamed == [
        "/a.txt",
        "/b.txt",
        "/a.txt",
        "/c.txt",
    ]
    assert progress and progress[-1] == 100
    assert all(0 <= percent <= 100 for percent in progress)


def test_compare_rejects_missing_mismatched_and_link_entries():
    provider = _CompareProvider(
        {
            "/": [
                RemoteEntry("a.txt", "/a.txt", False, 1),
                RemoteEntry("docs", "/docs", True),
                RemoteEntry(
                    "link.txt", "/link.txt", False, is_symlink=True
                ),
            ]
        },
        {"/a.txt": b"a"},
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    cases = [
        ([], "Two paths are required"),
        (["ftp://Test/missing.txt", "ftp://Test/a.txt"], "not found"),
        (["ftp://Test/a.txt", "ftp://Test/docs"], "file with a directory"),
        (["ftp://Test/link.txt", "ftp://Test/a.txt"], "these items"),
        (["/tmp/definitely-missing-quickfile-file", "ftp://Test/a.txt"], "Local entry not found"),
    ]
    for paths, message in cases:
        with pytest.raises(RemoteOperationError, match=message):
            manager.execute(_compare_task(paths[0] if paths else None, paths[1] if len(paths) > 1 else None))

    assert provider.streamed == []


def test_compare_directories_builds_the_report_and_skips_symlinks():
    provider = _CompareProvider(
        {
            "/": [
                RemoteEntry("left", "/left", True),
                RemoteEntry("right", "/right", True),
            ],
            "/left": [
                RemoteEntry("same.txt", "/left/same.txt", False, 4),
                RemoteEntry("diff.txt", "/left/diff.txt", False, 4),
                RemoteEntry("left-only.txt", "/left/left-only.txt", False, 1),
                RemoteEntry("docs", "/left/docs", True),
                RemoteEntry("typechange", "/left/typechange", False, 1),
                RemoteEntry(
                    "same-link", "/left/same-link", False, is_symlink=True
                ),
                RemoteEntry(
                    "dir-link",
                    "/left/dir-link",
                    True,
                    is_symlink=True,
                ),
            ],
            "/right": [
                RemoteEntry("same.txt", "/right/same.txt", False, 4),
                RemoteEntry("diff.txt", "/right/diff.txt", False, 4),
                RemoteEntry("right-only.txt", "/right/right-only.txt", False, 1),
                RemoteEntry("docs", "/right/docs", True),
                RemoteEntry("typechange", "/right/typechange", True),
                RemoteEntry(
                    "same-link", "/right/same-link", False, is_symlink=True
                ),
            ],
            "/left/docs": [
                RemoteEntry("nested.txt", "/left/docs/nested.txt", False, 4),
                RemoteEntry(
                    "only-left.txt", "/left/docs/only-left.txt", False, 1
                ),
            ],
            "/right/docs": [
                RemoteEntry("nested.txt", "/right/docs/nested.txt", False, 4),
                RemoteEntry(
                    "only-right.txt", "/right/docs/only-right.txt", False, 1
                ),
            ],
        },
        {
            "/left/same.txt": b"same",
            "/right/same.txt": b"same",
            "/left/diff.txt": b"left",
            "/right/diff.txt": b"rght",
            "/left/typechange": b"data",
            "/left/docs/nested.txt": b"nest",
            "/right/docs/nested.txt": b"nest",
        },
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    result = manager.execute(
        _compare_task("ftp://Test/left", "ftp://Test/right")
    )

    assert result["action"] == "compare"
    assert result["kind"] == "directory"
    assert result["left"] == "ftp://Test/left"
    assert result["right"] == "ftp://Test/right"
    report = result["report"]
    assert report["left_only"] == ["dir-link", "left-only.txt"]
    assert report["right_only"] == ["right-only.txt"]
    assert report["diff_files"] == ["diff.txt"]
    assert report["same_files"] == ["same.txt"]
    assert report["common_files"] == ["diff.txt", "same.txt"]
    assert report["common_dirs"] == ["docs"]
    assert report["common_funny"] == ["same-link", "typechange"]
    assert report["subdirs"]["docs"]["left_only"] == ["only-left.txt"]
    assert report["subdirs"]["docs"]["right_only"] == ["only-right.txt"]
    assert report["subdirs"]["docs"]["same_files"] == ["nested.txt"]
    assert "/left/dir-link" not in provider.listings
    assert "/right/dir-link" not in provider.listings


def test_compare_local_directory_with_remote_never_passes_urls_to_local_io(
    tmp_path, monkeypatch
):
    left = tmp_path / "left"
    (left / "docs").mkdir(parents=True)
    (left / "same.txt").write_bytes(b"same")
    (left / "diff.txt").write_bytes(b"left")
    (left / "local-only.txt").write_bytes(b"x")
    (left / "docs" / "nested.txt").write_bytes(b"nest")
    (left / "dir-link").symlink_to(left / "docs", target_is_directory=True)

    provider = _CompareProvider(
        {
            "/": [RemoteEntry("right", "/right", True)],
            "/right": [
                RemoteEntry("same.txt", "/right/same.txt", False, 4),
                RemoteEntry("diff.txt", "/right/diff.txt", False, 4),
                RemoteEntry("remote-only.txt", "/right/remote-only.txt", False, 1),
                RemoteEntry("docs", "/right/docs", True),
            ],
            "/right/docs": [
                RemoteEntry("nested.txt", "/right/docs/nested.txt", False, 4),
            ],
        },
        {
            "/right/same.txt": b"same",
            "/right/diff.txt": b"rght",
            "/right/docs/nested.txt": b"nest",
        },
    )
    manager = RemoteOperationManager(_SessionManager(provider))

    original_open = open
    remote_prefixes = ("ftp://", "ftps://", "sftp://")

    def reject_remote(value):
        if isinstance(value, str) and value.startswith(remote_prefixes):
            raise AssertionError(f"remote URL reached local I/O: {value}")

    def guarded_open(file, *args, **kwargs):
        reject_remote(str(file))
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", guarded_open)
    for name in (
        "normpath",
        "islink",
        "isdir",
        "isfile",
        "exists",
        "basename",
        "getsize",
        "join",
    ):
        original = getattr(os.path, name)

        def make_guard(function):
            def guarded(*args, **kwargs):
                for value in args:
                    reject_remote(value)
                return function(*args, **kwargs)

            return guarded

        monkeypatch.setattr(os.path, name, make_guard(original))

    result = manager.execute(
        _compare_task(str(left), "ftp://Test/right")
    )

    assert result["kind"] == "directory"
    assert result["left"] == str(left)
    assert result["right"] == "ftp://Test/right"
    report = result["report"]
    assert report["left_only"] == ["dir-link", "local-only.txt"]
    assert report["right_only"] == ["remote-only.txt"]
    assert report["diff_files"] == ["diff.txt"]
    assert report["same_files"] == ["same.txt"]
    assert report["common_dirs"] == ["docs"]
    assert report["subdirs"]["docs"]["same_files"] == ["nested.txt"]


def test_compare_stops_before_connecting_when_already_cancelled():
    provider = _CompareProvider(
        {"/": [RemoteEntry("a.txt", "/a.txt", False, 4)]},
        {"/a.txt": b"data"},
    )
    sessions = _SessionManager(provider)
    manager = RemoteOperationManager(sessions)

    with pytest.raises(RemoteOperationCancelled):
        manager.execute(
            _compare_task("ftp://Test/a.txt", "ftp://Test/a.txt"),
            task_context=_CancelledContext(),
        )

    assert provider.listings == []
    assert provider.streamed == []
    assert sessions.closed == []


class _CancelAfterStreamContext:
    def __init__(self, provider):
        self.provider = provider
        self.is_cancelled = False

    def wait_if_paused(self):
        if self.provider.streamed:
            self.is_cancelled = True


def test_compare_cancellation_during_stream_closes_the_session():
    provider = _CompareProvider(
        {
            "/": [
                RemoteEntry("a.txt", "/a.txt", False, 8),
                RemoteEntry("b.txt", "/b.txt", False, 8),
            ]
        },
        {"/a.txt": b"12345678", "/b.txt": b"12345678"},
    )
    sessions = _SessionManager(provider)
    manager = RemoteOperationManager(sessions)

    with pytest.raises(RemoteOperationCancelled):
        manager.execute(
            _compare_task("ftp://Test/a.txt", "ftp://Test/b.txt"),
            task_context=_CancelAfterStreamContext(provider),
        )

    assert provider.streamed == ["/a.txt"]
    assert sessions.closed == [("ftp", "test")]
    assert provider.closed == 1


def test_compare_streams_from_the_real_ftp_provider(provider_module, ftp_server):
    root = ftp_server["root"]
    (root / "copy.txt").write_text("hello", encoding="utf-8")
    (root / "different.txt").write_text("world", encoding="utf-8")
    provider = _provider(provider_module, ftp_server)
    manager, _sessions = _manager(provider)
    try:
        same = manager.execute(
            _compare_task(
                "ftp://Test/hello.txt", "ftp://Test/copy.txt"
            )
        )
        different = manager.execute(
            _compare_task(
                "ftp://Test/hello.txt", "ftp://Test/different.txt"
            )
        )
        directory = manager.execute(
            _compare_task(
                "ftp://Test/subdir", "ftp://Test/subdir"
            )
        )
    finally:
        provider.close()

    assert same["kind"] == "file"
    assert same["identical"] is True
    assert different["identical"] is False
    report = directory["report"]
    assert report["same_files"] == ["nested.txt"]
    assert report["common_dirs"] == ["deep"]
    assert report["subdirs"]["deep"]["same_files"] == ["inner.txt"]


class _TrashProvider:
    def __init__(self, supports=True):
        self.supports = supports
        self.listings = []
        self.trashed = []
        self.entries = {
            "/": [
                RemoteEntry("file.txt", "/file.txt", False, 5),
                RemoteEntry("folder", "/folder", True),
            ],
            "/folder": [
                RemoteEntry("nested.txt", "/folder/nested.txt", False, 5)
            ],
        }

    def capabilities(self):
        if self.supports:
            return frozenset({Capability.REMOTE_TRASH})
        return frozenset()

    def listdir(self, path):
        self.listings.append(path)
        return list(self.entries.get(path, []))

    def trash(self, path, is_dir=False):
        self.trashed.append((path, is_dir))

    def close(self):
        pass


def test_trash_moves_entries_without_walking_folders():
    provider = _TrashProvider()
    manager = RemoteOperationManager(_SessionManager(provider))
    task = _Task(
        [
            "ftp://Test/file.txt",
            "ftp://Test/folder",
            "ftp://Test/file.txt",
        ],
        None,
        {"action": "trash"},
    )
    progress = []

    result = manager.execute(task, progress_callback=progress.append)

    assert result == {"action": "trash", "entries": 2}
    assert provider.trashed == [
        ("/file.txt", False),
        ("/folder", True),
    ]
    assert "/folder" not in provider.listings
    assert "/folder/nested.txt" not in provider.listings
    assert provider.listings == ["/", "/", "/"]
    assert progress == [50, 100]
    assert task.details == ["1/2 file.txt", "2/2 folder"]


def test_trash_rejects_unsupported_providers_and_roots_without_mutation():
    provider = _TrashProvider(supports=False)
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(RemoteOperationError, match="does not support a trash"):
        manager.execute(
            _Task(
                ["ftp://Test/file.txt"],
                None,
                {"action": "trash"},
            )
        )
    assert provider.trashed == []

    provider = _TrashProvider()
    manager = RemoteOperationManager(_SessionManager(provider))
    with pytest.raises(RemoteOperationError, match="root"):
        manager.execute(
            _Task(["ftp://Test/"], None, {"action": "trash"})
        )
    assert provider.trashed == []


def test_trash_validates_every_path_before_mutating():
    provider = _TrashProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(RemoteOperationError, match="not found"):
        manager.execute(
            _Task(
                ["ftp://Test/file.txt", "ftp://Test/missing.txt"],
                None,
                {"action": "trash"},
            )
        )

    assert provider.trashed == []


def test_trash_can_be_cancelled_before_the_first_entry():
    provider = _TrashProvider()
    manager = RemoteOperationManager(_SessionManager(provider))

    with pytest.raises(RemoteOperationCancelled):
        manager.execute(
            _Task(
                ["ftp://Test/file.txt"],
                None,
                {"action": "trash"},
            ),
            task_context=_CancelledContext(),
        )

    assert provider.trashed == []


class _LegacyTrashFileSystem(RemoteFileSystem):
    def supports_trash(self):
        return True

    def _listdir(self, path):
        return []


class _CapabilityOnlyFileSystem(RemoteFileSystem):
    def capabilities(self):
        return frozenset({Capability.REMOTE_TRASH})

    def _listdir(self, path):
        return []


def test_remote_capabilities_replace_legacy_supports_trash_reads():
    legacy = _LegacyTrashFileSystem({})
    modern = _CapabilityOnlyFileSystem({})

    assert legacy.capabilities() == frozenset({Capability.REMOTE_TRASH})
    assert legacy.supports(Capability.REMOTE_TRASH) is True
    assert modern.supports(Capability.REMOTE_TRASH) is True
    assert modern.supports_trash() is True
    assert supports_capability(modern, Capability.REMOTE_TRASH) is True
    assert supports_capability(modern, Capability.REMOTE_SEARCH) is False
    assert supports_capability(legacy, Capability.REMOTE_TRASH) is True
    assert supports_capability(object(), Capability.REMOTE_TRASH) is False

    class LegacyDouble:
        def supports_trash(self):
            return True

    assert supports_capability(LegacyDouble(), Capability.REMOTE_TRASH) is True
