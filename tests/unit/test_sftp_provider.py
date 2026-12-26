# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The bundled SFTP provider operates against an in-process SSH/SFTP server.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import errno
import importlib.util
import io
import os
import posixpath
import shlex
import socket
import stat
import sys
import threading
import time

import paramiko
import pytest

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteFileSystemError,
    RemoteTransferCancelled,
)
from app.remote.known_hosts import key_fingerprint, known_host_name
from app.remote.transfer import RemoteTransferManager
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
        "quickfile_sftp_provider",
        os.path.join(plugin_dir, "sftp_provider.py"),
    )


@pytest.fixture(scope="module")
def plugin_module(plugin_dir):
    saved = {
        name: sys.modules.pop(name, None)
        for name in ("plugin", "ftp_provider", "sftp_provider")
    }
    sys.path.insert(0, plugin_dir)
    try:
        return _load_module(
            "quickfile_sftp_plugin", os.path.join(plugin_dir, "plugin.py")
        )
    finally:
        sys.path.remove(plugin_dir)
        for name in ("plugin", "ftp_provider", "sftp_provider"):
            sys.modules.pop(name, None)
        for name, module in saved.items():
            if module is not None:
                sys.modules[name] = module


@pytest.fixture(scope="module")
def host_key():
    return paramiko.RSAKey.generate(2048)


@pytest.fixture(scope="module")
def other_host_key():
    return paramiko.RSAKey.generate(2048)


class _TestSshServer(paramiko.ServerInterface):
    def __init__(self, username, password, record_auth, authorized_key=None, record_method=None):
        self.username = username
        self.password = password
        self.record_auth = record_auth
        self.authorized_key = authorized_key
        self.record_method = record_method
        self.direct_destinations = {}

    def check_channel_direct_tcpip_request(self, chanid, origin, destination):
        self.direct_destinations[chanid] = destination
        return paramiko.OPEN_SUCCEEDED

    def check_auth_password(self, username, password):
        self.record_auth()
        if self.record_method is not None:
            self.record_method("password")
        if username == self.username and password == self.password:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_auth_publickey(self, username, key):
        self.record_auth()
        if self.record_method is not None:
            self.record_method("publickey")
        if (
            username == self.username
            and self.authorized_key is not None
            and key.get_base64() == self.authorized_key.get_base64()
        ):
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        if self.authorized_key is not None:
            return "publickey,password"
        return "password"

    def check_channel_request(self, kind, chanid):
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED


class _TestSftpServerInterface(paramiko.SFTPServerInterface):
    def __init__(self, server, root):
        super().__init__(server)
        self.root = os.path.realpath(root)

    def _raw_path(self, path):
        normalized = posixpath.normpath("/" + str(path).lstrip("/"))
        local = os.path.abspath(
            os.path.join(self.root, normalized.lstrip("/"))
        )
        if local != self.root and not local.startswith(self.root + os.sep):
            raise OSError(errno.EACCES, "outside the test root")
        return local

    def _path(self, path):
        local = os.path.realpath(self._raw_path(path))
        if local != self.root and not local.startswith(self.root + os.sep):
            raise OSError(errno.EACCES, "outside the test root")
        return local

    def list_folder(self, path):
        try:
            local = self._path(path)
            entries = []
            for name in os.listdir(local):
                full = os.path.join(local, name)
                entries.append(
                    paramiko.SFTPAttributes.from_stat(
                        os.lstat(full), filename=name
                    )
                )
            return entries
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def stat(self, path):
        try:
            return paramiko.SFTPAttributes.from_stat(os.stat(self._path(path)))
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def lstat(self, path):
        try:
            return paramiko.SFTPAttributes.from_stat(
                os.lstat(self._raw_path(path))
            )
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def readlink(self, path):
        try:
            return os.readlink(self._raw_path(path))
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def symlink(self, target_path, path):
        try:
            os.symlink(target_path, self._raw_path(path))
            return paramiko.SFTP_OK
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def open(self, path, flags, attr):
        try:
            local = self._path(path)
            mode = 0o666
            if attr is not None and getattr(attr, "st_mode", None) is not None:
                mode = attr.st_mode
            descriptor = os.open(local, flags, mode)
            if flags & os.O_RDWR:
                stream = os.fdopen(descriptor, "r+b")
            elif flags & os.O_WRONLY:
                stream = os.fdopen(descriptor, "wb")
            else:
                stream = os.fdopen(descriptor, "rb")
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

        handle = paramiko.SFTPHandle(flags)
        if flags & os.O_RDWR:
            handle.readfile = stream
            handle.writefile = stream
        elif flags & os.O_WRONLY:
            handle.writefile = stream
        else:
            handle.readfile = stream
        return handle

    def mkdir(self, path, attr):
        try:
            mode = 0o777
            if attr is not None and getattr(attr, "st_mode", None):
                mode = attr.st_mode
            os.mkdir(self._raw_path(path), mode)
            return paramiko.SFTP_OK
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def rmdir(self, path):
        try:
            os.rmdir(self._raw_path(path))
            return paramiko.SFTP_OK
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def remove(self, path):
        try:
            os.unlink(self._raw_path(path))
            return paramiko.SFTP_OK
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def rename(self, oldpath, newpath):
        try:
            os.rename(self._raw_path(oldpath), self._raw_path(newpath))
            return paramiko.SFTP_OK
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def posix_rename(self, oldpath, newpath):
        return self.rename(oldpath, newpath)

    def chattr(self, path, attr):
        try:
            local = self._path(path)
            if getattr(attr, "st_mode", None) is not None:
                os.chmod(local, stat.S_IMODE(attr.st_mode))
            if getattr(attr, "st_mtime", None) is not None:
                os.utime(local, (time.time(), attr.st_mtime))
            return paramiko.SFTP_OK
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def canonicalize(self, path):
        normalized = posixpath.normpath("/" + str(path).lstrip("/"))
        return normalized


class _SftpTestServer:
    def __init__(self, root, host_key, username="user", password="pass", authorized_key=None):
        self.root = root
        self.host_key = host_key
        self.username = username
        self.password = password
        self.authorized_key = authorized_key
        self._stop = threading.Event()
        self._transports = []
        self._threads = []
        self.auth_attempts = 0
        self.auth_methods = []
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(16)
        self.socket.settimeout(0.1)
        self.port = self.socket.getsockname()[1]
        self._accept_thread = threading.Thread(
            target=self._serve, daemon=True
        )
        self._accept_thread.start()

    def _serve(self):
        while not self._stop.is_set():
            try:
                connection, _address = self.socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            thread = threading.Thread(
                target=self._handle, args=(connection,), daemon=True
            )
            self._threads.append(thread)
            thread.start()

    def _record_auth(self):
        self.auth_attempts += 1

    def _record_method(self, method):
        self.auth_methods.append(method)

    def _handle(self, connection):
        interface = _TestSshServer(
            self.username,
            self.password,
            self._record_auth,
            authorized_key=self.authorized_key,
            record_method=self._record_method,
        )
        transport = paramiko.Transport(connection)
        self._transports.append(transport)
        transport.add_server_key(self.host_key)
        transport.set_subsystem_handler(
            "sftp",
            paramiko.SFTPServer,
            _TestSftpServerInterface,
            root=self.root,
        )
        try:
            transport.start_server(server=interface)
            threading.Thread(
                target=self._accept_forwarded,
                args=(transport, interface),
                daemon=True,
            ).start()
            while transport.is_active() and not self._stop.wait(0.05):
                pass
        except Exception:
            pass
        finally:
            try:
                transport.close()
            except Exception:
                pass

    def _accept_forwarded(self, transport, interface):
        while transport.is_active() and not self._stop.is_set():
            try:
                channel = transport.accept(0.05)
            except Exception:
                break
            if channel is None:
                continue
            destination = interface.direct_destinations.pop(
                channel.get_id(), None
            )
            if destination is None:
                continue
            thread = threading.Thread(
                target=self._bridge_channel,
                args=(channel, destination),
                daemon=True,
            )
            self._threads.append(thread)
            thread.start()

    def _bridge_channel(self, channel, destination):
        try:
            sock = socket.create_connection(destination, timeout=5)
        except OSError:
            try:
                channel.close()
            except Exception:
                pass
            return
        sender = threading.Thread(
            target=self._bridge_channel_to_socket,
            args=(channel, sock),
            daemon=True,
        )
        sender.start()
        try:
            while True:
                data = sock.recv(32768)
                if not data:
                    break
                channel.sendall(data)
        except Exception:
            pass
        finally:
            try:
                sock.close()
            except OSError:
                pass
            try:
                channel.close()
            except Exception:
                pass
            sender.join(timeout=2)

    @staticmethod
    def _bridge_channel_to_socket(channel, sock):
        try:
            while True:
                data = channel.recv(32768)
                if not data:
                    break
                sock.sendall(data)
        except Exception:
            pass
        finally:
            try:
                sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def close(self):
        self._stop.set()
        try:
            self.socket.close()
        except OSError:
            pass
        for transport in list(self._transports):
            try:
                transport.close()
            except Exception:
                pass
        self._accept_thread.join(timeout=2)
        for thread in list(self._threads):
            thread.join(timeout=2)


@pytest.fixture(scope="module")
def user_key():
    return paramiko.RSAKey.generate(2048)


@pytest.fixture
def sftp_server(tmp_path, host_key, user_key, monkeypatch):
    root = tmp_path / "server_root"
    root.mkdir()
    (root / "hello.txt").write_text("hello", encoding="utf-8")
    (root / "subdir").mkdir()
    (root / "subdir" / "nested.txt").write_text("nested", encoding="utf-8")
    (root / "zażółć.txt").write_text("utf-8", encoding="utf-8")

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))

    server = _SftpTestServer(str(root), host_key, authorized_key=user_key)
    try:
        yield {
            "host": "127.0.0.1",
            "port": server.port,
            "root": root,
            "home": home,
            "server": server,
            "user_key": user_key,
        }
    finally:
        server.close()


def _profile(server, **overrides):
    profile = {
        "name": "Test",
        "protocol": "sftp",
        "host": server["host"],
        "port": server["port"],
        "username": "user",
        "start_path": "/",
    }
    profile.update(overrides)
    return profile


def _known_hosts(server):
    return server["home"] / ".config" / "QuickFile" / "known_hosts"


def _trusted(provider_module, profile, password="pass", prompt=None):
    filesystem = provider_module.SftpFileSystem(profile, password)
    filesystem.set_host_key_prompt(prompt or (lambda info: True))
    return filesystem


class _FakeAgent:
    def __init__(self, keys):
        self._keys = list(keys)
        self.closed = False

    def get_keys(self):
        return list(self._keys)

    def close(self):
        self.closed = True


def _use_agent(monkeypatch, keys):
    def factory():
        return _FakeAgent(keys)

    monkeypatch.setattr(paramiko, "Agent", factory)
    monkeypatch.setattr(paramiko.client, "Agent", factory)


def _ssh_config(server, text):
    path = server["home"] / ".ssh" / "config"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_proxy_command_script(tmp_path):
    script = tmp_path / "proxy_command.py"
    script.write_text(
        """
import os
import select
import socket
import sys

host = sys.argv[1]
port = int(sys.argv[2])
log = sys.argv[3]
original = sys.argv[4]
username = sys.argv[5]
with open(log, "w", encoding="utf-8") as handle:
    handle.write(f"{host}\\n{port}\\n{original}\\n{username}\\n")
sock = socket.create_connection((host, port), timeout=5)
stdin = sys.stdin.buffer
stdout = sys.stdout.buffer
inputs = [stdin, sock]
while inputs:
    readable, _, _ = select.select(inputs, [], [])
    for source in readable:
        data = os.read(source.fileno(), 4096)
        if not data:
            inputs.remove(source)
            if source is stdin:
                try:
                    sock.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
            continue
        if source is stdin:
            sock.sendall(data)
        else:
            stdout.write(data)
            stdout.flush()
sock.close()
""".lstrip(),
        encoding="utf-8",
    )
    return script, tmp_path / "proxy.log"


def test_ssh_agent_authentication_uses_the_agent_key_without_a_password(
    provider_module, sftp_server, monkeypatch
):
    _use_agent(monkeypatch, [sftp_server["user_key"]])

    filesystem = _trusted(
        provider_module,
        _profile(sftp_server, use_agent=True),
        "ignored-password",
    )
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert {"hello.txt", "subdir", "zażółć.txt"} <= names
    assert "publickey" in sftp_server["server"].auth_methods
    assert "password" not in sftp_server["server"].auth_methods


def test_ssh_agent_without_keys_rejects_before_connecting(
    provider_module, sftp_server, monkeypatch
):
    _use_agent(monkeypatch, [])
    attempts_before = sftp_server["server"].auth_attempts
    prompts = []

    filesystem = _trusted(
        provider_module,
        _profile(sftp_server, use_agent=True),
        "",
        prompt=lambda info: prompts.append(info) or True,
    )
    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()

    assert prompts == []
    assert sftp_server["server"].auth_attempts == attempts_before
    assert not _known_hosts(sftp_server).exists()


def test_ssh_agent_rejects_an_unknown_key_without_falling_back_to_password(
    provider_module, sftp_server, other_host_key, monkeypatch
):
    _use_agent(monkeypatch, [other_host_key])

    filesystem = _trusted(
        provider_module,
        _profile(sftp_server, use_agent=True),
        "ignored-password",
    )
    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()

    assert "publickey" in sftp_server["server"].auth_methods
    assert "password" not in sftp_server["server"].auth_methods
    assert not _known_hosts(sftp_server).exists()


def test_ssh_config_resolves_a_host_alias_and_its_port_and_user(
    provider_module, sftp_server
):
    _ssh_config(
        sftp_server,
        f"""
Host quickalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
""",
    )
    prompts = []

    filesystem = _trusted(
        provider_module,
        _profile(
            sftp_server,
            host="quickalias",
            port=22,
            username="",
            use_ssh_config=True,
        ),
        "pass",
        prompt=lambda info: prompts.append(info) or True,
    )
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert "hello.txt" in names
    assert len(prompts) == 1
    assert prompts[0]["hostname"] == sftp_server["host"]
    assert prompts[0]["port"] == sftp_server["port"]
    assert prompts[0]["host"] == known_host_name(
        sftp_server["host"], sftp_server["port"]
    )
    content = _known_hosts(sftp_server).read_text(encoding="utf-8")
    assert f"[{sftp_server['host']}]:{sftp_server['port']}" in content
    assert "quickalias" not in content


def test_ssh_config_identity_file_authenticates_without_a_password(
    provider_module, sftp_server, tmp_path
):
    key_path = _write_private_key(tmp_path, sftp_server["user_key"])
    _ssh_config(
        sftp_server,
        f"""
Host keyalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    IdentityFile {key_path}
""",
    )

    filesystem = _trusted(
        provider_module,
        _profile(
            sftp_server,
            host="keyalias",
            port=22,
            username="",
            use_ssh_config=True,
        ),
        "ignored-password",
    )
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert "hello.txt" in names
    assert "publickey" in sftp_server["server"].auth_methods
    assert "password" not in sftp_server["server"].auth_methods


def test_ssh_config_encrypted_identity_file_requires_the_passphrase(
    provider_module, sftp_server, tmp_path
):
    key_path = _write_private_key(
        tmp_path, sftp_server["user_key"], passphrase="key-secret"
    )
    _ssh_config(
        sftp_server,
        f"""
Host keyalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    IdentityFile {key_path}
""",
    )
    attempts_before = sftp_server["server"].auth_attempts

    filesystem = _trusted(
        provider_module,
        _profile(
            sftp_server,
            host="keyalias",
            port=22,
            username="",
            use_ssh_config=True,
        ),
        "",
    )
    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()

    assert sftp_server["server"].auth_attempts == attempts_before
    assert not _known_hosts(sftp_server).exists()


def test_ssh_config_missing_identity_file_falls_back_to_the_password(
    provider_module, sftp_server, tmp_path
):
    _ssh_config(
        sftp_server,
        f"""
Host missingkey
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    IdentityFile {tmp_path / 'missing-key'}
""",
    )

    filesystem = _trusted(
        provider_module,
        _profile(
            sftp_server,
            host="missingkey",
            port=22,
            username="",
            use_ssh_config=True,
        ),
        "pass",
    )
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert "hello.txt" in names
    assert "password" in sftp_server["server"].auth_methods


def test_ssh_config_proxy_jump_connects_through_the_jump_host(
    provider_module, sftp_server, host_key, user_key, tmp_path
):
    jump_root = tmp_path / "jump_root"
    jump_root.mkdir()
    jump_server = _SftpTestServer(
        str(jump_root),
        host_key,
        username="jumper",
        password="unused",
        authorized_key=user_key,
    )
    try:
        key_path = _write_private_key(tmp_path, user_key)
        _ssh_config(
            sftp_server,
            f"""
Host targetalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    ProxyJump bastion
Host bastion
    HostName 127.0.0.1
    Port {jump_server.port}
    User jumper
    IdentityFile {key_path}
""",
        )
        prompts = []

        filesystem = _trusted(
            provider_module,
            _profile(
                sftp_server,
                host="targetalias",
                port=22,
                username="",
                use_ssh_config=True,
            ),
            "pass",
            prompt=lambda info: prompts.append(info) or True,
        )
        try:
            names = {entry.name for entry in filesystem.listdir("/")}
        finally:
            filesystem.close()

        assert "hello.txt" in names
        assert "publickey" in jump_server.auth_methods
        assert "password" not in jump_server.auth_methods
        assert "password" in sftp_server["server"].auth_methods
        assert [
            (prompt["hostname"], prompt["port"]) for prompt in prompts
        ] == [
            ("127.0.0.1", jump_server.port),
            (sftp_server["host"], sftp_server["port"]),
        ]
        content = _known_hosts(sftp_server).read_text(encoding="utf-8")
        assert f"[127.0.0.1]:{jump_server.port}" in content
        assert (
            f"[{sftp_server['host']}]:{sftp_server['port']}" in content
        )
    finally:
        jump_server.close()


def test_ssh_config_proxy_jump_supports_multiple_jump_hosts(
    provider_module, sftp_server, host_key, user_key, tmp_path
):
    servers = []
    try:
        for name in ("first", "second"):
            root = tmp_path / f"{name}_root"
            root.mkdir()
            servers.append(
                _SftpTestServer(
                    str(root),
                    host_key,
                    username=name,
                    password="unused",
                    authorized_key=user_key,
                )
            )
        first, second = servers
        key_path = _write_private_key(tmp_path, user_key)
        _ssh_config(
            sftp_server,
            f"""
Host targetalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    ProxyJump first,second
Host first
    HostName 127.0.0.1
    Port {first.port}
    User first
    IdentityFile {key_path}
Host second
    HostName 127.0.0.1
    Port {second.port}
    User second
    IdentityFile {key_path}
""",
        )

        filesystem = _trusted(
            provider_module,
            _profile(
                sftp_server,
                host="targetalias",
                port=22,
                username="",
                use_ssh_config=True,
            ),
            "pass",
        )
        try:
            names = {entry.name for entry in filesystem.listdir("/")}
        finally:
            filesystem.close()

        assert "hello.txt" in names
        assert "publickey" in first.auth_methods
        assert "publickey" in second.auth_methods
        assert "password" not in first.auth_methods
        assert "password" not in second.auth_methods
    finally:
        for server in servers:
            server.close()


def test_ssh_config_proxy_jump_uses_the_ssh_agent(
    provider_module, sftp_server, host_key, user_key, tmp_path, monkeypatch
):
    jump_root = tmp_path / "jump_root"
    jump_root.mkdir()
    jump_server = _SftpTestServer(
        str(jump_root),
        host_key,
        username="jumper",
        password="unused",
        authorized_key=user_key,
    )
    try:
        _ssh_config(
            sftp_server,
            f"""
Host targetalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    ProxyJump bastion
Host bastion
    HostName 127.0.0.1
    Port {jump_server.port}
    User jumper
""",
        )
        _use_agent(monkeypatch, [user_key])

        filesystem = _trusted(
            provider_module,
            _profile(
                sftp_server,
                host="targetalias",
                port=22,
                username="",
                use_agent=True,
                use_ssh_config=True,
            ),
            "ignored-password",
        )
        try:
            names = {entry.name for entry in filesystem.listdir("/")}
        finally:
            filesystem.close()

        assert "hello.txt" in names
        assert "publickey" in jump_server.auth_methods
        assert "password" not in jump_server.auth_methods
        assert "publickey" in sftp_server["server"].auth_methods
        assert "password" not in sftp_server["server"].auth_methods
    finally:
        jump_server.close()


def test_ssh_config_proxy_jump_closes_all_jump_resources(
    provider_module, sftp_server, host_key, user_key, tmp_path, monkeypatch
):
    jump_root = tmp_path / "jump_root"
    jump_root.mkdir()
    jump_server = _SftpTestServer(
        str(jump_root),
        host_key,
        username="jumper",
        password="unused",
        authorized_key=user_key,
    )
    opened_clients = []
    opened_channels = []
    open_client = provider_module.SftpFileSystem._open_ssh_client
    open_channel = provider_module.SftpFileSystem._open_jump_channel

    def tracking_client(self, *args, **kwargs):
        ssh, policy = open_client(self, *args, **kwargs)
        opened_clients.append(ssh)
        return ssh, policy

    def tracking_channel(self, jump_ssh, host, port):
        channel = open_channel(self, jump_ssh, host, port)
        opened_channels.append(channel)
        return channel

    monkeypatch.setattr(
        provider_module.SftpFileSystem,
        "_open_ssh_client",
        tracking_client,
    )
    monkeypatch.setattr(
        provider_module.SftpFileSystem,
        "_open_jump_channel",
        tracking_channel,
    )
    try:
        key_path = _write_private_key(tmp_path, user_key)
        _ssh_config(
            sftp_server,
            f"""
Host targetalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    ProxyJump bastion
Host bastion
    HostName 127.0.0.1
    Port {jump_server.port}
    User jumper
    IdentityFile {key_path}
""",
        )
        filesystem = _trusted(
            provider_module,
            _profile(
                sftp_server,
                host="targetalias",
                port=22,
                username="",
                use_ssh_config=True,
            ),
            "pass",
        )
        try:
            filesystem.listdir("/")
        finally:
            filesystem.close()

        assert len(opened_clients) == 2
        assert len(opened_channels) == 1
        assert all(client.get_transport() is None for client in opened_clients)
        assert opened_channels[0].closed
    finally:
        jump_server.close()


def test_ssh_config_proxy_jump_does_not_send_the_profile_password_to_jump_host(
    provider_module, sftp_server, host_key, tmp_path
):
    jump_root = tmp_path / "jump_root"
    jump_root.mkdir()
    jump_server = _SftpTestServer(
        str(jump_root), host_key, username="jumper", password="jump-pass"
    )
    try:
        _ssh_config(
            sftp_server,
            f"""
Host targetalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    ProxyJump bastion
Host bastion
    HostName 127.0.0.1
    Port {jump_server.port}
    User jumper
""",
        )
        prompts = []
        attempts_before = sftp_server["server"].auth_attempts

        filesystem = _trusted(
            provider_module,
            _profile(
                sftp_server,
                host="targetalias",
                port=22,
                username="",
                use_ssh_config=True,
            ),
            "pass",
            prompt=lambda info: prompts.append(info) or True,
        )
        with pytest.raises(RemoteAuthenticationError):
            filesystem.listdir("/")
        filesystem.close()

        assert prompts == []
        assert jump_server.auth_attempts == 0
        assert sftp_server["server"].auth_attempts == attempts_before
        assert not _known_hosts(sftp_server).exists()
    finally:
        jump_server.close()


def test_ssh_config_declining_the_jump_host_key_rejects_before_auth(
    provider_module, sftp_server, host_key, user_key, tmp_path
):
    jump_root = tmp_path / "jump_root"
    jump_root.mkdir()
    jump_server = _SftpTestServer(
        str(jump_root),
        host_key,
        username="jumper",
        password="unused",
        authorized_key=user_key,
    )
    try:
        key_path = _write_private_key(tmp_path, user_key)
        _ssh_config(
            sftp_server,
            f"""
Host targetalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    ProxyJump bastion
Host bastion
    HostName 127.0.0.1
    Port {jump_server.port}
    User jumper
    IdentityFile {key_path}
""",
        )
        prompts = []
        target_attempts = sftp_server["server"].auth_attempts

        filesystem = _trusted(
            provider_module,
            _profile(
                sftp_server,
                host="targetalias",
                port=22,
                username="",
                use_ssh_config=True,
            ),
            "pass",
            prompt=lambda info: prompts.append(info) or False,
        )
        with pytest.raises(RemoteAuthenticationError):
            filesystem.listdir("/")
        filesystem.close()

        assert len(prompts) == 1
        assert prompts[0]["port"] == jump_server.port
        assert jump_server.auth_attempts == 0
        assert sftp_server["server"].auth_attempts == target_attempts
        assert not _known_hosts(sftp_server).exists()
    finally:
        jump_server.close()


def test_ssh_config_failed_target_login_does_not_save_jump_host_key(
    provider_module, sftp_server, host_key, user_key, tmp_path
):
    jump_root = tmp_path / "jump_root"
    jump_root.mkdir()
    jump_server = _SftpTestServer(
        str(jump_root),
        host_key,
        username="jumper",
        password="unused",
        authorized_key=user_key,
    )
    try:
        key_path = _write_private_key(tmp_path, user_key)
        _ssh_config(
            sftp_server,
            f"""
Host targetalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    ProxyJump bastion
Host bastion
    HostName 127.0.0.1
    Port {jump_server.port}
    User jumper
    IdentityFile {key_path}
""",
        )

        filesystem = _trusted(
            provider_module,
            _profile(
                sftp_server,
                host="targetalias",
                port=22,
                username="",
                use_ssh_config=True,
            ),
            "wrong",
        )
        with pytest.raises(RemoteAuthenticationError):
            filesystem.listdir("/")
        filesystem.close()

        assert "publickey" in jump_server.auth_methods
        assert not _known_hosts(sftp_server).exists()
    finally:
        jump_server.close()


def test_ssh_config_proxy_command_connects_and_expands_tokens(
    provider_module, sftp_server, tmp_path
):
    script, log_path = _write_proxy_command_script(tmp_path)
    command = " ".join(
        [
            shlex.quote(sys.executable),
            shlex.quote(str(script)),
            "%h",
            "%p",
            shlex.quote(str(log_path)),
            "%n",
            "%r",
        ]
    )
    _ssh_config(
        sftp_server,
        f"""
Host targetalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    ProxyCommand {command}
""",
    )
    prompts = []

    filesystem = _trusted(
        provider_module,
        _profile(
            sftp_server,
            host="targetalias",
            port=22,
            username="",
            use_ssh_config=True,
        ),
        "pass",
        prompt=lambda info: prompts.append(info) or True,
    )
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert "hello.txt" in names
    assert log_path.read_text(encoding="utf-8").splitlines() == [
        sftp_server["host"],
        str(sftp_server["port"]),
        "targetalias",
        "user",
    ]
    assert len(prompts) == 1
    assert prompts[0]["hostname"] == sftp_server["host"]
    assert prompts[0]["port"] == sftp_server["port"]


def test_ssh_config_proxy_command_is_closed_with_the_session(
    provider_module, sftp_server, tmp_path, monkeypatch
):
    script, log_path = _write_proxy_command_script(tmp_path)
    command = " ".join(
        [
            shlex.quote(sys.executable),
            shlex.quote(str(script)),
            "%h",
            "%p",
            shlex.quote(str(log_path)),
            shlex.quote("targetalias"),
            "%r",
        ]
    )
    _ssh_config(
        sftp_server,
        f"""
Host targetalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    ProxyCommand {command}
""",
    )
    opened = []
    start_proxy = provider_module._shell_proxy_command

    def tracking_proxy(proxy_command):
        sock = start_proxy(proxy_command)
        opened.append(sock)
        return sock

    monkeypatch.setattr(provider_module, "_shell_proxy_command", tracking_proxy)
    filesystem = _trusted(
        provider_module,
        _profile(
            sftp_server,
            host="targetalias",
            port=22,
            username="",
            use_ssh_config=True,
        ),
        "pass",
    )
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert "hello.txt" in names
    assert len(opened) == 1
    assert opened[0].closed


def test_ssh_config_proxy_command_that_cannot_start_is_reported(
    provider_module, sftp_server, tmp_path
):
    _ssh_config(
        sftp_server,
        f"""
Host targetalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
    ProxyCommand {tmp_path / 'missing-proxy-command'} %h %p
""",
    )
    attempts_before = sftp_server["server"].auth_attempts
    prompts = []

    filesystem = _trusted(
        provider_module,
        _profile(
            sftp_server,
            host="targetalias",
            port=22,
            username="",
            use_ssh_config=True,
        ),
        "pass",
        prompt=lambda info: prompts.append(info) or True,
    )
    with pytest.raises(RemoteFileSystemError):
        filesystem.listdir("/")
    filesystem.close()

    assert prompts == []
    assert sftp_server["server"].auth_attempts == attempts_before


def test_ssh_config_alias_checks_the_host_key_of_the_resolved_host(
    provider_module, sftp_server, other_host_key
):
    _ssh_config(
        sftp_server,
        f"""
Host quickalias
    HostName {sftp_server['host']}
    Port {sftp_server['port']}
    User user
""",
    )
    known_hosts = _known_hosts(sftp_server)
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    expected = (
        f"[{sftp_server['host']}]:{sftp_server['port']} "
        f"{other_host_key.get_name()} {other_host_key.get_base64()}\n"
    )
    known_hosts.write_text(expected, encoding="utf-8")
    attempts_before = sftp_server["server"].auth_attempts

    filesystem = _trusted(
        provider_module,
        _profile(
            sftp_server,
            host="quickalias",
            port=22,
            username="",
            use_ssh_config=True,
        ),
        "pass",
        prompt=lambda info: pytest.fail("prompted for a changed host key"),
    )
    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()

    assert known_hosts.read_text(encoding="utf-8") == expected
    assert sftp_server["server"].auth_attempts == attempts_before
def test_plugin_creates_an_sftp_provider(plugin_module, sftp_server):
    plugin = plugin_module.FtpFileSystemPlugin()

    assert plugin.get_schemes() == ["ftp", "ftps", "sftp"]
    filesystem = plugin.create_filesystem(_profile(sftp_server), "pass")
    filesystem.set_host_key_prompt(lambda info: True)
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert {"hello.txt", "subdir", "zażółć.txt"} <= names


def test_listing_returns_sizes_dates_permissions_and_utf8_names(
    provider_module, sftp_server
):
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
        nested = filesystem.listdir("/subdir")
    finally:
        filesystem.close()

    assert entries["subdir"].is_dir is True
    assert entries["hello.txt"].is_dir is False
    assert entries["hello.txt"].size == 5
    assert entries["hello.txt"].path == "/hello.txt"
    assert len(entries["hello.txt"].modified) == 19
    assert len(entries["hello.txt"].permissions) == 9
    local = (sftp_server["root"] / "hello.txt").stat()
    assert entries["hello.txt"].owner == str(local.st_uid)
    assert entries["hello.txt"].group == str(local.st_gid)
    assert entries["hello.txt"].mode == stat.S_IMODE(local.st_mode)
    assert entries["zażółć.txt"].size == 5
    assert [entry.name for entry in nested] == ["nested.txt"]


def test_listing_reports_symlink_permissions_from_the_link_itself(
    provider_module, sftp_server
):
    root = sftp_server["root"]
    os.symlink("hello.txt", root / "file_link")

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    link = entries["file_link"]
    link_stat = os.lstat(root / "file_link")
    assert link.mode == stat.S_IMODE(link_stat.st_mode)
    assert link.owner == str(link_stat.st_uid)
    assert link.group == str(link_stat.st_gid)
    assert link.permissions == stat.filemode(link_stat.st_mode)[1:]


def test_set_permissions_updates_the_remote_file(provider_module, sftp_server):
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        filesystem.set_permissions("/hello.txt", 0o640)
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    local = (sftp_server["root"] / "hello.txt").stat()
    assert stat.S_IMODE(local.st_mode) == 0o640
    assert entries["hello.txt"].mode == 0o640
    assert entries["hello.txt"].permissions == "rw-r-----"


def test_set_permissions_rejects_an_invalid_mode(provider_module, sftp_server):
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        for mode in (True, -1, 0o10000, "bad", None):
            with pytest.raises(
                RemoteFileSystemError, match="Invalid permission mode"
            ):
                filesystem.set_permissions("/hello.txt", mode)
    finally:
        filesystem.close()


def test_set_ownership_uses_chown_with_numeric_ids(
    provider_module, sftp_server
):
    class FakeSftp:
        def __init__(self):
            self.calls = []

        def stat(self, path):
            pytest.fail("stat should not be needed with both values")

        def chown(self, path, uid, gid):
            self.calls.append(("chown", path, uid, gid))

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    fake = FakeSftp()
    filesystem._ensure_connected = lambda: fake
    try:
        filesystem.set_ownership(
            "/hello.txt", owner="1000", group="1001"
        )
    finally:
        filesystem.close()

    assert fake.calls == [("chown", "/hello.txt", 1000, 1001)]


def test_set_ownership_preserves_the_unchanged_side(
    provider_module, sftp_server
):
    class FakeSftp:
        def __init__(self):
            self.calls = []

        def stat(self, path):
            self.calls.append(("stat", path))
            return type(
                "Attrs", (), {"st_uid": 1000, "st_gid": 1001}
            )()

        def chown(self, path, uid, gid):
            self.calls.append(("chown", path, uid, gid))

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    fake = FakeSftp()
    filesystem._ensure_connected = lambda: fake
    try:
        filesystem.set_ownership("/hello.txt", owner="2000")
        filesystem.set_ownership("/hello.txt", group="2001")
    finally:
        filesystem.close()

    assert fake.calls == [
        ("stat", "/hello.txt"),
        ("chown", "/hello.txt", 2000, 1001),
        ("stat", "/hello.txt"),
        ("chown", "/hello.txt", 1000, 2001),
    ]


def test_set_ownership_accepts_integer_ids_and_whitespace(
    provider_module, sftp_server
):
    class FakeSftp:
        def __init__(self):
            self.calls = []

        def chown(self, path, uid, gid):
            self.calls.append((path, uid, gid))

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    fake = FakeSftp()
    filesystem._ensure_connected = lambda: fake
    try:
        filesystem.set_ownership("/hello.txt", owner=1000, group=" 1001 ")
    finally:
        filesystem.close()

    assert fake.calls == [("/hello.txt", 1000, 1001)]


def test_set_ownership_rejects_invalid_input_before_connecting(
    provider_module, sftp_server
):
    class FakeSftp:
        def stat(self, path):
            pytest.fail("unexpected stat")

        def chown(self, path, uid, gid):
            pytest.fail("unexpected chown")

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeSftp()
    try:
        with pytest.raises(
            RemoteFileSystemError, match="without an owner or group"
        ):
            filesystem.set_ownership("/hello.txt", owner="", group="")
        for owner, group in (
            ("alice", ""),
            ("", "-1"),
            ("", "1.5"),
            (True, ""),
            ("4294967296", ""),
            ("", "1000\nDELE /x"),
        ):
            with pytest.raises(
                RemoteFileSystemError, match="Invalid (owner|group)"
            ):
                filesystem.set_ownership(
                    "/hello.txt", owner=owner, group=group
                )
        with pytest.raises(RemoteFileSystemError, match="line break"):
            filesystem.set_ownership(
                "/hello\nDELE /x", owner="1000", group=""
            )
        with pytest.raises(RemoteFileSystemError, match="without a path"):
            filesystem.set_ownership("", owner="1000", group="")
    finally:
        filesystem.close()


def test_set_ownership_reports_a_server_error(provider_module, sftp_server):
    class FakeSftp:
        def chown(self, path, uid, gid):
            raise OSError("Permission denied")

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeSftp()
    try:
        with pytest.raises(
            RemoteFileSystemError, match="Could not change ownership"
        ):
            filesystem.set_ownership(
                "/hello.txt", owner="1000", group=""
            )
    finally:
        filesystem.close()


def test_set_ownership_updates_the_remote_file(provider_module, sftp_server):
    local = (sftp_server["root"] / "hello.txt").stat()
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        filesystem.set_ownership(
            "/hello.txt",
            owner=str(local.st_uid),
            group=str(local.st_gid),
        )
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert entries["hello.txt"].owner == str(local.st_uid)
    assert entries["hello.txt"].group == str(local.st_gid)


def test_first_login_prompts_for_and_saves_the_host_key_with_owner_only_permissions(
    provider_module, sftp_server, host_key
):
    known_hosts = _known_hosts(sftp_server)
    assert not known_hosts.exists()
    prompts = []

    def prompt(info):
        prompts.append(info)
        return True

    filesystem = _trusted(
        provider_module, _profile(sftp_server), "pass", prompt=prompt
    )
    try:
        filesystem.listdir("/")
    finally:
        filesystem.close()

    assert len(prompts) == 1
    info = prompts[0]
    assert info["host"] == known_host_name(
        sftp_server["host"], sftp_server["port"]
    )
    assert info["hostname"] == sftp_server["host"]
    assert info["port"] == sftp_server["port"]
    assert info["key_type"] == host_key.get_name()
    assert info["key_data"] == host_key.get_base64()
    assert info["fingerprint"] == key_fingerprint(host_key.get_base64())
    content = known_hosts.read_text(encoding="utf-8")
    assert f"[{sftp_server['host']}]:{sftp_server['port']}" in content
    assert stat.S_IMODE(known_hosts.stat().st_mode) == 0o600


def test_wrong_password_is_an_authentication_error_and_stores_no_host_key(
    provider_module, sftp_server
):
    prompts = []
    filesystem = _trusted(
        provider_module,
        _profile(sftp_server),
        "wrong",
        prompt=lambda info: prompts.append(info) or True,
    )
    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()

    assert len(prompts) == 1
    assert not _known_hosts(sftp_server).exists()


def test_changed_host_key_is_rejected_without_overwriting_known_hosts(
    provider_module, sftp_server, other_host_key
):
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        filesystem.listdir("/")
    finally:
        filesystem.close()

    known_hosts = _known_hosts(sftp_server)
    expected = (
        f"[{sftp_server['host']}]:{sftp_server['port']} "
        f"{other_host_key.get_name()} {other_host_key.get_base64()}\n"
    )
    known_hosts.write_text(expected, encoding="utf-8")
    attempts_before = sftp_server["server"].auth_attempts

    filesystem = _trusted(
        provider_module,
        _profile(sftp_server),
        "pass",
        prompt=lambda info: pytest.fail("prompted for a changed host key"),
    )
    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()

    assert known_hosts.read_text(encoding="utf-8") == expected
    assert sftp_server["server"].auth_attempts == attempts_before


def test_declining_an_unknown_host_key_rejects_without_connecting_or_saving(
    provider_module, sftp_server
):
    known_hosts = _known_hosts(sftp_server)
    attempts_before = sftp_server["server"].auth_attempts
    prompts = []

    def prompt(info):
        prompts.append(info)
        return False

    filesystem = _trusted(
        provider_module, _profile(sftp_server), "pass", prompt=prompt
    )
    try:
        with pytest.raises(RemoteAuthenticationError):
            filesystem.listdir("/")
    finally:
        filesystem.close()

    assert len(prompts) == 1
    assert not known_hosts.exists()
    assert sftp_server["server"].auth_attempts == attempts_before


def test_unknown_host_key_without_a_prompt_is_rejected(
    provider_module, sftp_server
):
    attempts_before = sftp_server["server"].auth_attempts
    filesystem = provider_module.SftpFileSystem(
        _profile(sftp_server), "pass"
    )
    try:
        with pytest.raises(RemoteAuthenticationError):
            filesystem.listdir("/")
    finally:
        filesystem.close()

    assert not _known_hosts(sftp_server).exists()
    assert sftp_server["server"].auth_attempts == attempts_before


def test_trusted_host_key_is_not_prompted_again_on_later_connections(
    provider_module, sftp_server
):
    first = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        first.listdir("/")
    finally:
        first.close()

    second = _trusted(
        provider_module,
        _profile(sftp_server),
        "pass",
        prompt=lambda info: pytest.fail("prompted for a trusted host"),
    )
    try:
        names = {entry.name for entry in second.listdir("/")}
    finally:
        second.close()

    assert "hello.txt" in names


def test_download_writes_the_file_and_reports_each_chunk(
    provider_module, sftp_server, tmp_path
):
    target_dir = tmp_path / "downloads"
    target_dir.mkdir()
    target = target_dir / "hello.txt"

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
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


def test_upload_writes_the_file_and_reports_each_chunk(
    provider_module, sftp_server, tmp_path
):
    source = tmp_path / "report.txt"
    source.write_text("uploaded", encoding="utf-8")

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    chunks = []
    try:
        written = filesystem.upload_file(
            str(source), "/report.txt", progress=chunks.append
        )
    finally:
        filesystem.close()

    assert written == 8
    assert sum(chunks) == 8
    assert (sftp_server["root"] / "report.txt").read_text(
        encoding="utf-8"
    ) == "uploaded"


def test_mkdir_rename_and_remove_change_the_server(
    provider_module, sftp_server
):
    root = sftp_server["root"]
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        filesystem.mkdir("/created")
        assert (root / "created").is_dir()

        filesystem.rename("/created", "/renamed")
        assert not (root / "created").exists()
        assert (root / "renamed").is_dir()

        filesystem.rename("/hello.txt", "/renamed/hello.txt")
        assert (root / "renamed" / "hello.txt").read_text(
            encoding="utf-8"
        ) == "hello"

        filesystem.remove("/renamed/hello.txt")
        filesystem.remove("/renamed", is_dir=True)
    finally:
        filesystem.close()

    assert not (root / "renamed").exists()


def test_create_file_creates_an_empty_file(provider_module, sftp_server):
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        filesystem.create_file("/empty.txt")
    finally:
        filesystem.close()

    target = sftp_server["root"] / "empty.txt"
    assert target.is_file()
    assert target.read_bytes() == b""


def test_create_file_refuses_to_overwrite_an_existing_file(
    provider_module, sftp_server
):
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        with pytest.raises(RemoteFileSystemError):
            filesystem.create_file("/hello.txt")
    finally:
        filesystem.close()

    assert (sftp_server["root"] / "hello.txt").read_text(
        encoding="utf-8"
    ) == "hello"


def test_create_file_rejects_invalid_paths_before_connecting(
    provider_module, sftp_server
):
    class FakeSftp:
        def open(self, path, mode="r"):
            pytest.fail(f"unexpected open: {path} {mode}")

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeSftp()
    try:
        with pytest.raises(RemoteFileSystemError, match="without a path"):
            filesystem.create_file("")
        with pytest.raises(RemoteFileSystemError, match="line break"):
            filesystem.create_file("/a\nDELE /hello.txt")
        with pytest.raises(RemoteFileSystemError, match="line break"):
            filesystem.create_file("/a\r\nDELE /hello.txt")
    finally:
        filesystem.close()


def test_cancelling_a_download_drops_the_connection(
    provider_module, sftp_server, tmp_path
):
    target = tmp_path / "hello.txt"

    def checkpoint():
        raise RemoteTransferCancelled("cancelled")

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        with pytest.raises(RemoteTransferCancelled):
            filesystem.download_file(
                "/hello.txt", str(target), checkpoint=checkpoint
            )

        assert filesystem._sftp is None
        assert filesystem._ssh is None
    finally:
        filesystem.close()


def test_cancelling_an_upload_drops_the_connection(
    provider_module, sftp_server, tmp_path
):
    source = tmp_path / "large.txt"
    source.write_bytes(b"x" * 20000)

    def checkpoint():
        raise RemoteTransferCancelled("cancelled")

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        with pytest.raises(RemoteTransferCancelled):
            filesystem.upload_file(
                str(source), "/large.txt", checkpoint=checkpoint
            )

        assert filesystem._sftp is None
        assert filesystem._ssh is None
    finally:
        filesystem.close()


def test_failed_mutation_reconnects_for_the_next_operation(
    provider_module, sftp_server
):
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        with pytest.raises(RemoteFileSystemError):
            filesystem.remove("/missing.txt")

        assert filesystem._sftp is None
        assert filesystem._ssh is None
        assert {entry.name for entry in filesystem.listdir("/")} >= {"hello.txt"}
    finally:
        filesystem.close()


def test_listing_skips_unsafe_names(provider_module):
    class Attribute:
        def __init__(self, filename):
            self.filename = filename
            self.st_mode = stat.S_IFREG | 0o644
            self.st_size = 5
            self.st_mtime = 0

    class FakeSftp:
        def listdir_attr(self, path):
            return [
                Attribute("../escape.txt"),
                Attribute("sub/escape.txt"),
                Attribute("."),
                Attribute(".."),
                Attribute("safe.txt"),
            ]

    filesystem = _trusted(
        provider_module, {"protocol": "sftp", "host": "example.com", "port": 22, "username": ""}
    )
    filesystem._sftp = FakeSftp()
    try:
        names = [entry.name for entry in filesystem.listdir("/pub")]
    finally:
        filesystem.close()

    assert names == ["safe.txt"]


def test_broken_listing_drops_both_resources(provider_module):
    class BrokenSftp:
        def __init__(self):
            self.closed = False

        def listdir_attr(self, path):
            raise OSError("connection reset")

        def close(self):
            self.closed = True

    class FakeSsh:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    filesystem = _trusted(
        provider_module, {"protocol": "sftp", "host": "example.com", "port": 22, "username": ""}
    )
    sftp = BrokenSftp()
    ssh = FakeSsh()
    filesystem._sftp = sftp
    filesystem._ssh = ssh

    with pytest.raises(RemoteFileSystemError):
        filesystem.listdir("/")

    assert filesystem._sftp is None
    assert filesystem._ssh is None
    assert sftp.closed is True
    assert ssh.closed is True


def test_a_listing_waits_for_a_running_mutation(provider_module):
    filesystem = _trusted(
        provider_module, {"protocol": "sftp", "host": "example.com", "port": 22, "username": ""}
    )
    started = threading.Event()
    release = threading.Event()

    class FakeSftp:
        def mkdir(self, path):
            started.set()
            assert release.wait(2)

    filesystem._sftp = FakeSftp()
    operation = threading.Thread(target=filesystem.mkdir, args=("/anything",))
    operation.start()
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
        operation.join(timeout=2)

    assert operation.is_alive() is False


def _write_private_key(tmp_path, key, name="id_rsa", passphrase=None):
    path = tmp_path / name
    key.write_private_key_file(str(path), password=passphrase)
    return path


def test_private_key_authentication_uses_the_key_not_a_password(
    provider_module, sftp_server, tmp_path
):
    key_path = _write_private_key(tmp_path, sftp_server["user_key"])

    filesystem = _trusted(
        provider_module, _profile(sftp_server, private_key=str(key_path)), "ignored-password"
    )
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert {"hello.txt", "subdir", "zażółć.txt"} <= names
    assert "publickey" in sftp_server["server"].auth_methods
    assert "password" not in sftp_server["server"].auth_methods


def test_encrypted_private_key_uses_the_passphrase(
    provider_module, sftp_server, tmp_path
):
    key_path = _write_private_key(
        tmp_path, sftp_server["user_key"], passphrase="key-secret"
    )

    filesystem = _trusted(
        provider_module, _profile(sftp_server, private_key=str(key_path)), "key-secret"
    )
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert "hello.txt" in names
    assert "publickey" in sftp_server["server"].auth_methods
    assert "password" not in sftp_server["server"].auth_methods


@pytest.mark.parametrize("credential", ["", "wrong-passphrase"])
def test_encrypted_private_key_without_the_passphrase_is_an_authentication_error(
    provider_module, sftp_server, tmp_path, credential
):
    key_path = _write_private_key(
        tmp_path, sftp_server["user_key"], passphrase="key-secret"
    )
    attempts_before = sftp_server["server"].auth_attempts

    filesystem = _trusted(
        provider_module, _profile(sftp_server, private_key=str(key_path)), credential
    )
    try:
        with pytest.raises(RemoteAuthenticationError):
            filesystem.listdir("/")
    finally:
        filesystem.close()

    assert sftp_server["server"].auth_attempts == attempts_before
    assert not _known_hosts(sftp_server).exists()


def test_missing_private_key_is_a_file_system_error(
    provider_module, sftp_server, tmp_path
):
    attempts_before = sftp_server["server"].auth_attempts

    filesystem = _trusted(
        provider_module, _profile(sftp_server, private_key=str(tmp_path / "missing-key")), ""
    )
    try:
        with pytest.raises(RemoteFileSystemError):
            filesystem.listdir("/")
    finally:
        filesystem.close()

    assert sftp_server["server"].auth_attempts == attempts_before


def test_invalid_private_key_is_a_file_system_error(
    provider_module, sftp_server, tmp_path
):
    key_path = tmp_path / "not-a-key"
    key_path.write_text("not a private key", encoding="utf-8")
    attempts_before = sftp_server["server"].auth_attempts

    filesystem = _trusted(
        provider_module, _profile(sftp_server, private_key=str(key_path)), ""
    )
    try:
        with pytest.raises(RemoteFileSystemError):
            filesystem.listdir("/")
    finally:
        filesystem.close()

    assert sftp_server["server"].auth_attempts == attempts_before


def test_changed_host_key_rejects_key_auth_before_connecting(
    provider_module, sftp_server, tmp_path, other_host_key
):
    key_path = _write_private_key(tmp_path, sftp_server["user_key"])
    filesystem = _trusted(
        provider_module, _profile(sftp_server, private_key=str(key_path)), ""
    )
    try:
        filesystem.listdir("/")
    finally:
        filesystem.close()

    known_hosts = _known_hosts(sftp_server)
    expected = (
        f"[{sftp_server['host']}]:{sftp_server['port']} "
        f"{other_host_key.get_name()} {other_host_key.get_base64()}\n"
    )
    known_hosts.write_text(expected, encoding="utf-8")
    attempts_before = sftp_server["server"].auth_attempts

    filesystem = _trusted(
        provider_module,
        _profile(sftp_server, private_key=str(key_path)),
        "",
        prompt=lambda info: pytest.fail("prompted for a changed host key"),
    )
    try:
        with pytest.raises(RemoteAuthenticationError):
            filesystem.listdir("/")
    finally:
        filesystem.close()

    assert known_hosts.read_text(encoding="utf-8") == expected
    assert sftp_server["server"].auth_attempts == attempts_before


def test_download_with_offset_resumes_an_interrupted_download(
    provider_module, sftp_server, tmp_path
):
    target = tmp_path / "hello.txt"
    target.write_text("he", encoding="utf-8")
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        written = filesystem.download_file(
            "/hello.txt", str(target), offset=2
        )
    finally:
        filesystem.close()

    assert written == 3
    assert target.read_text(encoding="utf-8") == "hello"


def test_upload_with_offset_resumes_an_interrupted_upload(
    provider_module, sftp_server, tmp_path
):
    (sftp_server["root"] / "resume.txt").write_text("he", encoding="utf-8")
    source = tmp_path / "resume.txt"
    source.write_text("hello", encoding="utf-8")
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        written = filesystem.upload_file(
            str(source), "/resume.txt", offset=2
        )
    finally:
        filesystem.close()

    assert written == 3
    assert (sftp_server["root"] / "resume.txt").read_text(
        encoding="utf-8"
    ) == "hello"


def test_download_stream_and_upload_stream_move_bytes(
    provider_module, sftp_server
):
    class Sink:
        def __init__(self):
            self.data = bytearray()

        def write(self, chunk):
            self.data.extend(chunk)
            return len(chunk)

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    sink = Sink()
    downloaded = []
    uploaded = []
    try:
        written = filesystem.download_stream(
            "/hello.txt", sink, progress=downloaded.append
        )
        uploaded_bytes = filesystem.upload_stream(
            io.BytesIO(b"streamed"),
            "/streamed.txt",
            progress=uploaded.append,
        )
    finally:
        filesystem.close()

    assert bytes(sink.data) == b"hello"
    assert written == 5
    assert sum(downloaded) == 5
    assert uploaded_bytes == 8
    assert sum(uploaded) == 8
    assert (sftp_server["root"] / "streamed.txt").read_text(
        encoding="utf-8"
    ) == "streamed"


def test_copy_file_within_one_provider_resumes_from_the_offset(
    provider_module, sftp_server
):
    payload = os.urandom(20000)
    root = sftp_server["root"]
    (root / "source.bin").write_bytes(payload)
    (root / "target.bin.qfpart").write_bytes(payload[:5000])
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    chunks = []
    try:
        written = filesystem.copy_file(
            "/source.bin",
            "/target.bin.qfpart",
            progress=chunks.append,
            offset=5000,
        )
    finally:
        filesystem.close()

    assert written == 15000
    assert sum(chunks) == 15000
    assert (root / "target.bin.qfpart").read_bytes() == payload


def test_remote_copy_streams_between_two_sftp_profiles(
    provider_module, sftp_server
):
    class Task:
        source_paths = ["sftp://Source/hello.txt", "sftp://Source/subdir"]
        destination_path = "sftp://Dest/dest/"
        options = {"direction": "remote"}

        def set_details(self, value):
            pass

    class Sessions:
        def __init__(self, providers):
            self.providers = {
                (scheme, profile.casefold()): provider
                for (scheme, profile), provider in providers.items()
            }
            self.closed = []

        def get(self, scheme, profile):
            return self.providers[(scheme, profile.casefold())]

        def close(self, scheme, profile):
            self.closed.append((scheme, profile.casefold()))
            self.providers[(scheme, profile.casefold())].close()

    (sftp_server["root"] / "dest").mkdir()
    source = _trusted(
        provider_module,
        _profile(sftp_server, name="Source"),
        "pass",
    )
    destination = _trusted(
        provider_module,
        _profile(sftp_server, name="Dest"),
        "pass",
    )
    manager = RemoteTransferManager(
        Sessions(
            {
                ("sftp", "Source"): source,
                ("sftp", "Dest"): destination,
            }
        )
    )
    try:
        result = manager.transfer(Task())
    finally:
        source.close()
        destination.close()

    dest = sftp_server["root"] / "dest"
    assert (dest / "hello.txt").read_text(encoding="utf-8") == "hello"
    assert (dest / "subdir" / "nested.txt").read_text(
        encoding="utf-8"
    ) == "nested"
    assert result == {"files": 2, "bytes": 11}


def test_set_modified_time_updates_the_remote_file(
    provider_module, sftp_server
):
    fixed = 1_700_000_000.0
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        filesystem.set_modified_time("/hello.txt", fixed)
    finally:
        filesystem.close()

    modified = (sftp_server["root"] / "hello.txt").stat().st_mtime
    assert abs(modified - fixed) < 1


def test_listing_exposes_the_modification_time_as_an_epoch(
    provider_module, sftp_server
):
    fixed = 1_700_000_000.0
    os.utime(sftp_server["root"] / "hello.txt", (fixed, fixed))
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert abs(entries["hello.txt"].modified_epoch - fixed) < 1


def test_create_symlink_creates_file_and_directory_links(
    provider_module, sftp_server
):
    root = sftp_server["root"]
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        filesystem.create_symlink("/file_link", "hello.txt")
        filesystem.mkdir("/dir")
        filesystem.create_symlink("/dir/file_link", "../hello.txt")
        filesystem.create_symlink("/dir/dir_link", "..")
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
        nested = {
            entry.name: entry for entry in filesystem.listdir("/dir")
        }
    finally:
        filesystem.close()

    assert os.readlink(root / "file_link") == "hello.txt"
    assert entries["file_link"].is_symlink is True
    assert entries["file_link"].is_broken_symlink is False
    assert entries["file_link"].link_target == "hello.txt"
    assert nested["file_link"].is_symlink is True
    assert nested["file_link"].link_target == "../hello.txt"
    assert nested["dir_link"].is_symlink is True
    assert nested["dir_link"].is_dir is True
    assert (root / "dir" / "dir_link" / "subdir").is_dir()


def test_create_symlink_requires_both_paths(provider_module, sftp_server):
    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        with pytest.raises(RemoteFileSystemError):
            filesystem.create_symlink("", "hello.txt")
        with pytest.raises(RemoteFileSystemError):
            filesystem.create_symlink("/link", "")
    finally:
        filesystem.close()


def test_listing_reports_symlink_targets_and_types(
    provider_module, sftp_server
):
    root = sftp_server["root"]
    (root.parent / "outside.txt").write_text("outside", encoding="utf-8")
    os.symlink("hello.txt", root / "file_link")
    os.symlink("subdir", root / "dir_link")
    os.symlink(str(root / "hello.txt"), root / "absolute_link")
    os.symlink("missing.txt", root / "broken_link")
    os.symlink("../outside.txt", root / "escape_link")
    os.symlink("loop_link", root / "loop_link")

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert entries["hello.txt"].is_symlink is False
    assert entries["hello.txt"].is_broken_symlink is False

    file_link = entries["file_link"]
    assert file_link.is_symlink is True
    assert file_link.is_dir is False
    assert file_link.is_broken_symlink is False
    assert file_link.link_target == "hello.txt"
    assert file_link.size == 5

    dir_link = entries["dir_link"]
    assert dir_link.is_symlink is True
    assert dir_link.is_dir is True
    assert dir_link.is_broken_symlink is False
    assert dir_link.link_target == "subdir"
    assert dir_link.size == 0

    absolute_link = entries["absolute_link"]
    assert absolute_link.is_symlink is True
    assert absolute_link.is_dir is False
    assert absolute_link.is_broken_symlink is False
    assert absolute_link.link_target == str(root / "hello.txt")
    assert absolute_link.size == 5

    broken = entries["broken_link"]
    assert broken.is_symlink is True
    assert broken.is_dir is False
    assert broken.is_broken_symlink is True
    assert broken.link_target == "missing.txt"

    escape = entries["escape_link"]
    assert escape.is_symlink is True
    assert escape.is_dir is False
    assert escape.is_broken_symlink is True
    assert escape.link_target == "../outside.txt"

    loop = entries["loop_link"]
    assert loop.is_symlink is True
    assert loop.is_broken_symlink is True


def test_opening_and_removing_symlinks_does_not_touch_the_target(
    provider_module, sftp_server, tmp_path
):
    root = sftp_server["root"]
    os.symlink("hello.txt", root / "file_link")
    os.symlink("subdir", root / "dir_link")
    target = tmp_path / "opened.txt"

    filesystem = _trusted(provider_module, _profile(sftp_server), "pass")
    try:
        written = filesystem.download_file("/file_link", str(target))
        filesystem.remove("/file_link")
        filesystem.remove("/dir_link")
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert written == 5
    assert target.read_text(encoding="utf-8") == "hello"
    assert (root / "hello.txt").read_text(encoding="utf-8") == "hello"
    assert (root / "subdir" / "nested.txt").read_text(
        encoding="utf-8"
    ) == "nested"
    assert "file_link" not in names
    assert "dir_link" not in names
    assert "hello.txt" in names
    assert "subdir" in names


def test_listing_falls_back_when_readlink_is_not_supported(provider_module):
    link_attr = paramiko.SFTPAttributes()
    link_attr.filename = "link"
    link_attr.st_mode = stat.S_IFLNK | 0o777
    link_attr.st_size = 7
    link_attr.st_mtime = 1_700_000_000.0
    link_attr.st_uid = 1000
    link_attr.st_gid = 1001

    target_attr = paramiko.SFTPAttributes()
    target_attr.st_mode = stat.S_IFREG | 0o644
    target_attr.st_size = 5
    target_attr.st_mtime = 1_700_000_000.0
    target_attr.st_uid = 2000
    target_attr.st_gid = 2001

    class FakeSftp:
        def listdir_attr(self, path):
            return [link_attr]

        def readlink(self, path):
            raise OSError("readlink unsupported")

        def stat(self, path):
            return target_attr

    filesystem = provider_module.SftpFileSystem(
        {
            "name": "Test",
            "protocol": "sftp",
            "host": "example.com",
            "port": 22,
            "username": "user",
            "start_path": "/",
        },
        "pass",
    )
    filesystem._ensure_connected = lambda: FakeSftp()
    try:
        entries = filesystem.listdir("/")
    finally:
        filesystem.close()

    assert len(entries) == 1
    entry = entries[0]
    assert entry.name == "link"
    assert entry.is_symlink is True
    assert entry.link_target == ""
    assert entry.is_broken_symlink is False
    assert entry.is_dir is False
    assert entry.size == 5
    assert entry.mode == 0o777
    assert entry.owner == "1000"
    assert entry.group == "1001"
