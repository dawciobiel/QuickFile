# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""SFTP provider for the remote file system plugin API.

The provider keeps one SSH connection with one SFTP session. Browsing,
transfers and mutations share the provider lock, so panel refreshes cannot
interleave requests with a transfer on the same session.

Authentication uses a password, an explicit private key when the profile
contains ``private_key``, SSH agent keys when ``use_agent`` is enabled, or an
IdentityFile resolved from ``~/.ssh/config`` when ``use_ssh_config`` is
enabled. The second constructor argument is the password or explicit key
passphrase; it is never stored in the profile. Host keys are checked against
the user's OpenSSH ``known_hosts`` and a QuickFile-owned
``~/.config/QuickFile/known_hosts``. A previously unknown host key is only
accepted after the host callback confirms it (the GUI shows a Trust/Cancel
dialog with the SHA-256 fingerprint); the key is recorded in the QuickFile
file only after authentication succeeds. A changed key or an untrusted new
key is rejected as an authentication error before any credentials are sent.
"""

import datetime
import getpass
import logging
import os
import posixpath
import stat

import paramiko

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystem,
    RemoteFileSystemError,
    RemoteTransferCancelled,
)
from app.remote.known_hosts import (
    KnownHostsError,
    key_fingerprint,
    known_host_name,
    quickfile_known_hosts_path,
    save_host_keys,
)
from app.remote.ssh_config import (
    SshConfigError,
    resolve_ssh_connection,
)
from app.remote.ssh_keys import (
    PrivateKeyError,
    PrivateKeyPassphraseError,
    PrivateKeyPassphraseRequired,
    load_private_key,
)

DEFAULT_TIMEOUT = 20
CHUNK_SIZE = 32768


class _ConfirmHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    """Asks the host before accepting an unknown server host key.

    The key is added to the client's in-memory host keys only after the
    callback confirms it. Persistence is done by the provider after
    authentication succeeds, so a failed login cannot leave an unverified
    entry in the known-hosts file and a rejected prompt never sends
    credentials.
    """

    def __init__(self, prompt, hostname, port):
        self._prompt = prompt
        self._hostname = hostname
        self._port = port
        self.confirmed = False

    def missing_host_key(self, client, hostname, key):
        if self._prompt is None:
            raise RemoteAuthenticationError(
                f"Host key verification failed for '{self._hostname}'."
            )
        key_data = key.get_base64()
        info = {
            "host": known_host_name(self._hostname, self._port),
            "hostname": self._hostname,
            "port": self._port,
            "key_type": key.get_name(),
            "key_data": key_data,
            "fingerprint": key_fingerprint(key_data),
        }
        if not self._prompt(info):
            raise RemoteAuthenticationError(
                f"Host key verification was cancelled for "
                f"'{self._hostname}'."
            )
        client.get_host_keys().add(hostname, key.get_name(), key)
        self.confirmed = True
        logging.info(
            "Trusted new SSH host key %s for %s.",
            key.get_name(),
            hostname,
        )


def _join(path, name):
    return posixpath.join(path or "/", name)


def _format_mtime(value):
    if value is None:
        return ""
    try:
        return datetime.datetime.fromtimestamp(float(value)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


def _format_permissions(mode):
    if not mode:
        return ""
    try:
        return stat.filemode(int(mode))[1:]
    except (TypeError, ValueError):
        return ""


def _mtime_epoch(value):
    if value is None:
        return 0.0
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


class SftpFileSystem(RemoteFileSystem):
    """An SFTP connection with shared browsing and transfer calls."""

    def __init__(self, profile, password=""):
        super().__init__(profile, password)
        self._ssh = None
        self._sftp = None

    def _ensure_connected(self):
        if self._sftp is not None:
            return self._sftp

        host = str(self.profile.get("host", "") or "").strip()
        port = int(self.profile.get("port") or 22)
        username = str(self.profile.get("username") or "").strip()
        credential = self._password
        known_hosts = quickfile_known_hosts_path()
        key_path = str(self.profile.get("private_key") or "").strip()
        use_agent = bool(self.profile.get("use_agent"))
        use_ssh_config = bool(self.profile.get("use_ssh_config"))
        identity_files = ()

        if use_ssh_config:
            try:
                resolved = resolve_ssh_connection(host, port, username)
            except SshConfigError as error:
                raise RemoteFileSystemError(str(error)) from error
            host = resolved.hostname
            port = resolved.port
            username = resolved.username
            identity_files = resolved.identity_files
        if not username:
            username = getpass.getuser()

        if key_path:
            identity_path = key_path
        elif use_agent:
            identity_path = ""
        else:
            identity_path = next(
                (
                    candidate
                    for candidate in identity_files
                    if os.path.isfile(candidate)
                ),
                "",
            )

        pkey = None
        if identity_path:
            try:
                pkey = load_private_key(identity_path, credential)
            except (
                PrivateKeyPassphraseRequired,
                PrivateKeyPassphraseError,
            ) as error:
                raise RemoteAuthenticationError(str(error)) from error
            except PrivateKeyError as error:
                raise RemoteFileSystemError(str(error)) from error

        if use_agent and pkey is None:
            try:
                agent = paramiko.Agent()
                try:
                    keys = agent.get_keys()
                finally:
                    agent.close()
            except Exception as error:
                raise RemoteAuthenticationError(
                    f"Could not read keys from the SSH agent for "
                    f"'{host}': {error}"
                ) from error
            if not keys:
                raise RemoteAuthenticationError(
                    f"No keys are available in the SSH agent for '{host}'."
                )

        ssh = paramiko.SSHClient()
        policy = _ConfirmHostKeyPolicy(
            self._host_key_prompt, host, port
        )
        try:
            ssh.load_system_host_keys()
            if os.path.isfile(known_hosts):
                ssh.load_host_keys(known_hosts)
            ssh.set_missing_host_key_policy(policy)
            if pkey is not None:
                auth = {
                    "password": None,
                    "pkey": pkey,
                    "allow_agent": False,
                    "look_for_keys": False,
                }
            elif use_agent:
                auth = {
                    "password": None,
                    "pkey": None,
                    "allow_agent": True,
                    "look_for_keys": False,
                }
            else:
                auth = {
                    "password": credential,
                    "pkey": None,
                    "allow_agent": False,
                    "look_for_keys": False,
                }
            ssh.connect(
                hostname=host,
                port=port,
                username=username,
                timeout=DEFAULT_TIMEOUT,
                banner_timeout=DEFAULT_TIMEOUT,
                auth_timeout=DEFAULT_TIMEOUT,
                **auth,
            )
            sftp = ssh.open_sftp()
        except RemoteAuthenticationError:
            self._safe_close(ssh)
            raise
        except paramiko.BadHostKeyException as error:
            self._safe_close(ssh)
            raise RemoteAuthenticationError(
                f"Host key verification failed for '{host}'."
            ) from error
        except paramiko.AuthenticationException as error:
            self._safe_close(ssh)
            raise RemoteAuthenticationError(
                f"Authentication failed for '{host}'."
            ) from error
        except Exception as error:
            self._safe_close(ssh)
            raise RemoteFileSystemError(
                f"Could not connect to '{host}:{port}': {error}"
            ) from error

        if policy.confirmed:
            try:
                save_host_keys(ssh.get_host_keys(), known_hosts)
            except KnownHostsError as error:
                logging.warning(
                    "Could not save the SSH host key to %s: %s",
                    known_hosts,
                    error,
                )

        self._ssh = ssh
        self._sftp = sftp
        return sftp

    @staticmethod
    def _safe_close(resource):
        if resource is None:
            return
        try:
            resource.close()
        except Exception:
            pass

    def close(self):
        sftp, self._sftp = self._sftp, None
        ssh, self._ssh = self._ssh, None
        self._safe_close(sftp)
        self._safe_close(ssh)

    def _reset_client(self):
        self.close()

    def _listdir(self, path):
        path = path or "/"
        try:
            sftp = self._ensure_connected()
            attributes = sftp.listdir_attr(path)
        except RemoteFileSystemError:
            raise
        except Exception as error:
            self._reset_client()
            raise RemoteFileSystemError(
                f"Could not list '{path}': {error}"
            ) from error

        entries = []
        for attribute in attributes:
            name = getattr(attribute, "filename", "")
            if not name or name in (".", ".."):
                continue
            if "/" in name or "\\" in name:
                # A name with a separator cannot be represented in the panel.
                continue

            try:
                mode = int(getattr(attribute, "st_mode", 0) or 0)
            except (TypeError, ValueError):
                mode = 0
            is_symlink = stat.S_ISLNK(mode)
            is_dir = stat.S_ISDIR(mode)
            is_broken_symlink = False
            link_target = ""
            metadata = attribute
            if is_symlink:
                full_path = _join(path, name)
                try:
                    link_target = str(sftp.readlink(full_path) or "")
                except Exception as error:  # noqa: BLE001 - optional metadata
                    logging.debug(
                        "Could not read the SFTP symlink %s: %s",
                        full_path,
                        error,
                    )
                try:
                    target = sftp.stat(full_path)
                except Exception as error:  # noqa: BLE001 - broken or looped
                    is_broken_symlink = True
                    logging.debug(
                        "Could not resolve the SFTP symlink %s: %s",
                        full_path,
                        error,
                    )
                else:
                    metadata = target
                    try:
                        target_mode = int(getattr(target, "st_mode", 0) or 0)
                    except (TypeError, ValueError):
                        target_mode = 0
                    is_dir = stat.S_ISDIR(target_mode)

            try:
                size = 0 if is_dir else int(
                    getattr(metadata, "st_size", 0) or 0
                )
            except (TypeError, ValueError):
                size = 0

            modified_value = getattr(metadata, "st_mtime", None)
            entries.append(
                RemoteEntry(
                    name=name,
                    path=_join(path, name),
                    is_dir=is_dir,
                    size=size,
                    modified=_format_mtime(modified_value),
                    permissions=_format_permissions(mode),
                    modified_epoch=_mtime_epoch(modified_value),
                    is_symlink=is_symlink,
                    link_target=link_target,
                    is_broken_symlink=is_broken_symlink,
                )
            )
        return entries

    def _transfer(self, action, operation):
        with self._lock:
            sftp = self._ensure_connected()
            try:
                return operation(sftp)
            except RemoteTransferCancelled:
                # The open SFTP channel may be left mid-request; drop the
                # whole connection so the next operation starts cleanly.
                self._reset_client()
                raise
            except RemoteFileSystemError:
                raise
            except Exception as error:
                self._reset_client()
                raise RemoteFileSystemError(f"{action}: {error}") from error

    def download_file(
        self, remote_path, local_path, progress=None, checkpoint=None, offset=0
    ):
        offset = max(0, int(offset or 0))

        def operation(sftp):
            written = 0
            remote = sftp.open(remote_path, "rb")
            try:
                if offset:
                    remote.seek(offset)
                with open(local_path, "ab" if offset else "wb") as handle:
                    while True:
                        chunk = remote.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        if checkpoint is not None:
                            checkpoint()
                        handle.write(chunk)
                        written += len(chunk)
                        if progress is not None:
                            progress(len(chunk))
            finally:
                try:
                    remote.close()
                except Exception:
                    pass
            return written

        return self._transfer(f"Could not download '{remote_path}'", operation)

    def upload_file(
        self, local_path, remote_path, progress=None, checkpoint=None, offset=0
    ):
        offset = max(0, int(offset or 0))

        def operation(sftp):
            written = 0
            with open(local_path, "rb") as handle:
                if offset:
                    handle.seek(offset)
                remote = sftp.open(remote_path, "r+b" if offset else "wb")
                try:
                    if offset:
                        remote.seek(offset)
                    while True:
                        chunk = handle.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        if checkpoint is not None:
                            checkpoint()
                        remote.write(chunk)
                        written += len(chunk)
                        if progress is not None:
                            progress(len(chunk))
                finally:
                    try:
                        remote.close()
                    except Exception:
                        pass
            return written

        return self._transfer(f"Could not upload '{remote_path}'", operation)

    def download_stream(
        self, remote_path, writable, progress=None, checkpoint=None, offset=0
    ):
        offset = max(0, int(offset or 0))

        def operation(sftp):
            written = 0
            remote = sftp.open(remote_path, "rb")
            try:
                if offset:
                    remote.seek(offset)
                while True:
                    chunk = remote.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    if checkpoint is not None:
                        checkpoint()
                    writable.write(chunk)
                    written += len(chunk)
                    if progress is not None:
                        progress(len(chunk))
            finally:
                try:
                    remote.close()
                except Exception:
                    pass
            return written

        return self._transfer(
            f"Could not download '{remote_path}'", operation
        )

    def upload_stream(
        self, readable, remote_path, progress=None, checkpoint=None, offset=0
    ):
        offset = max(0, int(offset or 0))

        def operation(sftp):
            written = 0
            remote = sftp.open(remote_path, "r+b" if offset else "wb")
            try:
                if offset:
                    remote.seek(offset)
                while True:
                    if checkpoint is not None:
                        checkpoint()
                    chunk = readable.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    remote.write(chunk)
                    written += len(chunk)
                    if progress is not None:
                        progress(len(chunk))
            finally:
                try:
                    remote.close()
                except Exception:
                    pass
            return written

        return self._transfer(f"Could not upload '{remote_path}'", operation)

    def copy_file(
        self, source_path, destination_path, progress=None, checkpoint=None,
        offset=0,
    ):
        offset = max(0, int(offset or 0))

        def operation(sftp):
            written = 0
            source = sftp.open(source_path, "rb")
            try:
                if offset:
                    source.seek(offset)
                destination = sftp.open(
                    destination_path, "r+b" if offset else "wb"
                )
                try:
                    if offset:
                        destination.seek(offset)
                    while True:
                        chunk = source.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        if checkpoint is not None:
                            checkpoint()
                        destination.write(chunk)
                        written += len(chunk)
                        if progress is not None:
                            progress(len(chunk))
                finally:
                    try:
                        destination.close()
                    except Exception:
                        pass
            finally:
                try:
                    source.close()
                except Exception:
                    pass
            return written

        return self._transfer(
            f"Could not copy '{source_path}' to '{destination_path}'",
            operation,
        )

    def set_modified_time(self, path, timestamp):
        try:
            epoch = float(timestamp)
        except (TypeError, ValueError):
            return
        if epoch <= 0:
            return
        self._transfer(
            f"Could not set the modification time of '{path}'",
            lambda sftp: sftp.utime(path, (epoch, epoch)),
        )

    def mkdir(self, path):
        self._transfer(
            f"Could not create the directory '{path}'",
            lambda sftp: sftp.mkdir(path),
        )

    def remove(self, path, is_dir=False):
        def operation(sftp):
            if is_dir:
                sftp.rmdir(path)
            else:
                sftp.remove(path)

        self._transfer(f"Could not remove '{path}'", operation)

    def rename(self, old_path, new_path):
        self._transfer(
            f"Could not rename '{old_path}' to '{new_path}'",
            lambda sftp: sftp.rename(old_path, new_path),
        )
