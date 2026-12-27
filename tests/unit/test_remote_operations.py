# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote create/rename/delete operations against a real FTP server.

The manager is the host half of the remote mutation contract. These tests use
the bundled provider so planning, recursive deletion and the provider calls run
together over the loopback.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import importlib.util
import os
import stat
import threading

import pytest
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystem,
    RemoteOperationCancelled,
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
