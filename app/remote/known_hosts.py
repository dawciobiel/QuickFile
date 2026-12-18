# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""QuickFile-owned OpenSSH ``known_hosts`` storage.

The SFTP provider checks host keys against the user's OpenSSH
``~/.ssh/known_hosts`` (read-only) and against a QuickFile-owned file in
``~/.config/QuickFile/known_hosts``. New hosts are only trusted after the user
confirms the key in a dialog and the login succeeds. This module parses, lists
and removes entries from the QuickFile file, formats host names and SHA-256
fingerprints, and writes the file atomically with owner-only permissions.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import os
import tempfile
from dataclasses import dataclass

from app.translation_manager import translation_manager


class KnownHostsError(RuntimeError):
    """The QuickFile known-hosts file cannot be read or written."""


@dataclass(frozen=True)
class KnownHostEntry:
    """One trusted host key line from a known-hosts file."""

    host: str
    key_type: str
    key_data: str
    fingerprint: str = ""
    comment: str = ""
    marker: str = ""


def quickfile_known_hosts_path() -> str:
    """Returns the QuickFile-owned known-hosts file path."""
    return os.path.join(
        os.path.expanduser("~"), ".config", "QuickFile", "known_hosts"
    )


def system_known_hosts_path() -> str:
    """Returns the read-only OpenSSH known-hosts path."""
    return os.path.join(os.path.expanduser("~"), ".ssh", "known_hosts")


def known_host_name(host: str, port: int) -> str:
    """Returns the OpenSSH known-hosts host name for ``host`` and ``port``."""
    try:
        numeric_port = int(port)
    except (TypeError, ValueError):
        numeric_port = 22
    name = str(host)
    if numeric_port == 22:
        return name
    return f"[{name}]:{numeric_port}"


def key_fingerprint(key_data: str) -> str:
    """Returns the OpenSSH SHA-256 fingerprint of a base64 key blob."""
    try:
        padded = key_data + "=" * (-len(key_data) % 4)
        blob = base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        return ""
    digest = base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii")
    return f"SHA256:{digest.rstrip('=')}"


def _parse_known_host_line(line: str) -> KnownHostEntry | None:
    """Parses one known_hosts line, or returns ``None`` for non-entries."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None

    fields = stripped.split()
    marker = ""
    if fields and fields[0].startswith("@"):
        marker = fields[0]
        fields = fields[1:]
    if len(fields) < 3:
        return None

    host, key_type, key_data = fields[0], fields[1], fields[2]
    fingerprint = key_fingerprint(key_data)
    if not host or not key_type or not fingerprint:
        return None
    return KnownHostEntry(
        host=host,
        key_type=key_type,
        key_data=key_data,
        fingerprint=fingerprint,
        comment=" ".join(fields[3:]),
        marker=marker,
    )


def _same_entry(first: KnownHostEntry, second: KnownHostEntry) -> bool:
    return (
        first.marker,
        first.host,
        first.key_type,
        first.key_data,
    ) == (
        second.marker,
        second.host,
        second.key_type,
        second.key_data,
    )


def _atomic_write(path: str, content: bytes) -> None:
    """Writes ``path`` atomically with ``0600`` permissions."""
    directory = os.path.dirname(path) or "."
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        handle, temporary = tempfile.mkstemp(
            prefix=".known_hosts.", dir=directory
        )
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    except Exception as error:
        raise KnownHostsError(
            translation_manager.translate(
                "RemoteKnownHosts",
                "Could not write the known hosts file: {error}",
            ).format(error=error)
        ) from error


def save_host_keys(host_keys, path: str | None = None) -> None:
    """Persists a Paramiko ``HostKeys`` collection atomically."""
    target = path or quickfile_known_hosts_path()
    directory = os.path.dirname(target) or "."
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        handle, temporary = tempfile.mkstemp(
            prefix=".known_hosts.", dir=directory
        )
        os.close(handle)
        try:
            host_keys.save(temporary)
            os.chmod(temporary, 0o600)
            with open(temporary, "rb+") as stream:
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    except Exception as error:
        raise KnownHostsError(
            translation_manager.translate(
                "RemoteKnownHosts",
                "Could not write the known hosts file: {error}",
            ).format(error=error)
        ) from error


def list_known_host_entries(path: str | None = None) -> list[KnownHostEntry]:
    """Lists valid key entries stored in the QuickFile known-hosts file."""
    target = path or quickfile_known_hosts_path()
    if not os.path.isfile(target):
        return []
    try:
        with open(target, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except (OSError, UnicodeError) as error:
        raise KnownHostsError(
            translation_manager.translate(
                "RemoteKnownHosts",
                "Could not read the known hosts file: {error}",
            ).format(error=error)
        ) from error

    entries = []
    for line in lines:
        entry = _parse_known_host_line(line)
        if entry is not None:
            entries.append(entry)
        elif line.strip() and not line.lstrip().startswith("#"):
            logging.debug("Ignoring an invalid known_hosts line.")
    return entries


def remove_known_host_entry(
    entry: KnownHostEntry, path: str | None = None
) -> bool:
    """Removes entries matching ``entry`` from the QuickFile known-hosts file."""
    target = path or quickfile_known_hosts_path()
    if not os.path.isfile(target):
        return False
    try:
        with open(target, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except (OSError, UnicodeError) as error:
        raise KnownHostsError(
            translation_manager.translate(
                "RemoteKnownHosts",
                "Could not read the known hosts file: {error}",
            ).format(error=error)
        ) from error

    remaining = []
    removed = False
    for line in lines:
        parsed = _parse_known_host_line(line)
        if parsed is not None and _same_entry(parsed, entry):
            removed = True
            continue
        remaining.append(line)

    if not removed:
        return False
    _atomic_write(target, "".join(remaining).encode("utf-8"))
    return True
