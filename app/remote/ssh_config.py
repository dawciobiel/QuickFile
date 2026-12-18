# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Resolving OpenSSH client configuration for SFTP profiles.

Only profiles with ``use_ssh_config`` enabled read ``~/.ssh/config``. The
supported options are ``HostName``, ``User``, ``Port`` and ``IdentityFile``.
Options that would change the connection path (``ProxyJump`` and
``ProxyCommand``) are rejected instead of being silently ignored.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import paramiko

from app.remote.paths import SFTP
from app.remote.profiles import DEFAULT_PORTS
from app.translation_manager import translation_manager


class SshConfigError(RuntimeError):
    """The OpenSSH config cannot be read or uses an unsupported option."""


@dataclass(frozen=True)
class ResolvedSshConnection:
    """Connection values after applying the matching ``~/.ssh/config`` block."""

    hostname: str
    port: int
    username: str
    identity_files: tuple[str, ...] = ()


def user_ssh_config_path() -> str:
    return os.path.expanduser("~/.ssh/config")


def load_ssh_config(path: str | None = None):
    """Loads the OpenSSH config file or returns ``None`` when it is absent."""
    config_path = path or user_ssh_config_path()
    if not os.path.isfile(config_path):
        return None
    try:
        return paramiko.SSHConfig.from_path(config_path)
    except (OSError, UnicodeError, paramiko.ConfigParseError) as error:
        raise SshConfigError(
            translation_manager.translate(
                "RemoteSshConfig",
                "Could not read SSH config '{path}': {error}",
            ).format(path=config_path, error=error)
        ) from error


def _expand_identity_path(value) -> str:
    path = os.path.expanduser(str(value or "").strip())
    if path and not os.path.isabs(path):
        path = os.path.join(os.path.expanduser("~"), path)
    return path


def _identity_files(options) -> tuple[str, ...]:
    raw = options.get("identityfile") or []
    if isinstance(raw, str):
        raw = [raw]
    paths = []
    for item in raw:
        expanded = _expand_identity_path(item)
        if expanded and expanded not in paths:
            paths.append(expanded)
    return tuple(paths)


def resolve_ssh_connection(
    host: str,
    port: int,
    username: str = "",
    config_path: str | None = None,
) -> ResolvedSshConnection:
    """Applies the first matching OpenSSH config block to a connection.

    Profile values win when they are explicit: a non-empty user name overrides
    ``User`` and a port other than the SFTP default (22) overrides ``Port``.
    ``HostName`` always replaces the profile's server alias.
    """
    host = str(host or "").strip()
    port = int(port or DEFAULT_PORTS[SFTP])
    username = str(username or "").strip()
    config = load_ssh_config(config_path)
    if config is None:
        return ResolvedSshConnection(host, port, username)

    options = config.lookup(host)
    for option in ("proxyjump", "proxycommand"):
        if options.get(option):
            raise SshConfigError(
                translation_manager.translate(
                    "RemoteSshConfig",
                    "SSH config option '{option}' is not supported for '{host}'.",
                ).format(option=option, host=host)
            )

    hostname = str(options.get("hostname") or host).strip() or host
    resolved_username = username or str(options.get("user") or "").strip()
    resolved_port = port
    if port == DEFAULT_PORTS[SFTP] and options.get("port"):
        try:
            resolved_port = int(options["port"])
        except (TypeError, ValueError) as error:
            raise SshConfigError(
                translation_manager.translate(
                    "RemoteSshConfig",
                    "SSH config port for '{host}' is invalid.",
                ).format(host=host)
            ) from error
        if not 1 <= resolved_port <= 65535:
            raise SshConfigError(
                translation_manager.translate(
                    "RemoteSshConfig",
                    "SSH config port for '{host}' is invalid.",
                ).format(host=host)
            )

    return ResolvedSshConnection(
        hostname=hostname,
        port=resolved_port,
        username=resolved_username,
        identity_files=_identity_files(options),
    )


def _profile_value(profile, name, default=None):
    if isinstance(profile, dict):
        return profile.get(name, default)
    return getattr(profile, name, default)


def profile_identity_file(profile, config_path: str | None = None) -> str:
    """Returns the key file an SFTP profile should use, or an empty string.

    An explicit ``private_key`` wins over ``IdentityFile`` in the OpenSSH
    config. Config identity files are ignored when SSH agent authentication is
    enabled, and the first existing IdentityFile is used.
    """
    explicit = str(_profile_value(profile, "private_key", "") or "").strip()
    if explicit:
        return _expand_identity_path(explicit)
    if bool(_profile_value(profile, "use_agent", False)):
        return ""
    if not bool(_profile_value(profile, "use_ssh_config", False)):
        return ""

    host = str(_profile_value(profile, "host", "") or "").strip()
    if not host:
        return ""
    try:
        resolved = resolve_ssh_connection(
            host,
            int(_profile_value(profile, "port", 0) or DEFAULT_PORTS[SFTP]),
            str(_profile_value(profile, "username", "") or "").strip(),
            config_path=config_path,
        )
    except SshConfigError:
        return ""
    for candidate in resolved.identity_files:
        if os.path.isfile(candidate):
            return candidate
    return ""
