# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Resolving OpenSSH client configuration for SFTP profiles.

Only profiles with ``use_ssh_config`` enabled read ``~/.ssh/config``. The
supported options are ``HostName``, ``User``, ``Port``, ``IdentityFile``,
``ProxyJump`` and ``ProxyCommand``. Proxy directives are resolved for the
destination profile; jump hosts read their own ``HostName``, ``User``,
``Port`` and ``IdentityFile`` values, but never recurse into their own proxy
options.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import getpass
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import paramiko

from app.remote.paths import SFTP
from app.remote.profiles import DEFAULT_PORTS
from app.translation_manager import translation_manager


class SshConfigError(RuntimeError):
    """The OpenSSH config cannot be read or uses an unsupported option."""


class _RawProxySshConfig(paramiko.SSHConfig):
    """Keeps proxy directives raw for OpenSSH-compatible token expansion."""

    def _expand_variables(self, config, target_hostname):
        raw_proxy = {
            key: config[key]
            for key in ("proxycommand", "proxyjump")
            if key in config
        }
        expanded = super()._expand_variables(config, target_hostname)
        for key, value in raw_proxy.items():
            expanded[key] = value
        return expanded


@dataclass(frozen=True)
class SshProxyJump:
    """One jump host from a ``ProxyJump`` chain."""

    host: str
    hostname: str
    port: int
    username: str
    identity_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class ResolvedSshConnection:
    """Connection values after applying the matching ``~/.ssh/config`` block."""

    hostname: str
    port: int
    username: str
    identity_files: tuple[str, ...] = ()
    proxy_jumps: tuple[SshProxyJump, ...] = ()
    proxy_command: str = ""
    host_alias: str = field(default="", compare=False)


def user_ssh_config_path() -> str:
    return os.path.expanduser("~/.ssh/config")


def load_ssh_config(path: str | None = None):
    """Loads the OpenSSH config file or returns ``None`` when it is absent."""
    config_path = path or user_ssh_config_path()
    if not os.path.isfile(config_path):
        return None
    try:
        return _RawProxySshConfig.from_path(config_path)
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


def _invalid_port(host: str) -> SshConfigError:
    return SshConfigError(
        translation_manager.translate(
            "RemoteSshConfig",
            "SSH config port for '{host}' is invalid.",
        ).format(host=host)
    )


def _invalid_proxy_jump(host: str, value: str) -> SshConfigError:
    return SshConfigError(
        translation_manager.translate(
            "RemoteSshConfig",
            "SSH config ProxyJump for '{host}' is invalid: '{value}'.",
        ).format(host=host, value=value)
    )


def _parse_config_port(value, host: str) -> int:
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError) as error:
        raise _invalid_port(host) from error
    if not 1 <= port <= 65535:
        raise _invalid_port(host)
    return port


def _resolve_values(host, port, username, options, *, port_is_explicit=False):
    hostname = str(options.get("hostname") or host).strip() or host
    resolved_username = username or str(options.get("user") or "").strip()
    resolved_port = int(port or DEFAULT_PORTS[SFTP])
    if (
        not port_is_explicit
        and resolved_port == DEFAULT_PORTS[SFTP]
        and options.get("port")
    ):
        resolved_port = _parse_config_port(options["port"], host)
    return (
        hostname,
        resolved_port,
        resolved_username,
        _identity_files(options),
    )


_PROXY_TOKEN = re.compile(r"%([%hnpr])")


def expand_proxy_tokens(
    value: str,
    host_alias: str,
    hostname: str,
    port: int,
    username: str,
) -> str:
    """Expands the tokens accepted by ``ProxyCommand`` and ``ProxyJump``."""
    replacements = {
        "%": "%",
        "h": hostname,
        "n": host_alias,
        "p": str(port),
        "r": username,
    }

    def replace(match):
        return str(replacements[match.group(1)])

    return _PROXY_TOKEN.sub(replace, str(value or ""))


def _parse_proxy_jump_spec(spec: str, host: str):
    raw = spec.strip()
    if not raw:
        raise _invalid_proxy_jump(host, spec)
    try:
        if raw.lower().startswith("ssh://"):
            parts = urlsplit(raw)
            if (
                parts.scheme.lower() != "ssh"
                or not parts.hostname
                or parts.path not in ("", "/")
                or parts.query
                or parts.fragment
                or parts.password is not None
            ):
                raise _invalid_proxy_jump(host, spec)
            jump_host = parts.hostname
            jump_user = parts.username or ""
            jump_port = parts.port
        else:
            token = raw
            jump_user = ""
            if "@" in token:
                jump_user, token = token.rsplit("@", 1)
                if not jump_user or not token:
                    raise _invalid_proxy_jump(host, spec)
            jump_port = None
            if token.startswith("["):
                end = token.find("]")
                if end == -1:
                    raise _invalid_proxy_jump(host, spec)
                jump_host = token[1:end]
                remainder = token[end + 1 :]
                if remainder:
                    if not remainder.startswith(":"):
                        raise _invalid_proxy_jump(host, spec)
                    port_text = remainder[1:]
                    if not port_text:
                        raise _invalid_proxy_jump(host, spec)
                    jump_port = port_text
            elif token.count(":") == 1:
                jump_host, jump_port = token.rsplit(":", 1)
                if not jump_port:
                    raise _invalid_proxy_jump(host, spec)
            elif ":" in token:
                raise _invalid_proxy_jump(host, spec)
            else:
                jump_host = token
    except ValueError as error:
        raise _invalid_proxy_jump(host, spec) from error

    if not jump_host or any(character.isspace() for character in jump_host):
        raise _invalid_proxy_jump(host, spec)
    if jump_port is not None:
        try:
            jump_port = int(jump_port)
        except (TypeError, ValueError) as error:
            raise _invalid_proxy_jump(host, spec) from error
        if not 1 <= jump_port <= 65535:
            raise _invalid_proxy_jump(host, spec)
    return jump_host, jump_user, jump_port


def _resolve_jump(spec: str, host: str, config):
    alias, jump_user, explicit_port = _parse_proxy_jump_spec(spec, host)
    options = config.lookup(alias)
    hostname, port, username, identity_files = _resolve_values(
        alias,
        explicit_port or DEFAULT_PORTS[SFTP],
        jump_user,
        options,
        port_is_explicit=explicit_port is not None,
    )
    return SshProxyJump(
        host=alias,
        hostname=hostname,
        port=port,
        username=username,
        identity_files=identity_files,
    )


def _active_proxy_option(options, name: str) -> str:
    value = options.get(name)
    if value is None:
        return ""
    text = str(value).strip()
    if not text or text.lower() == "none":
        return ""
    return text


def resolve_ssh_connection(
    host: str,
    port: int,
    username: str = "",
    config_path: str | None = None,
) -> ResolvedSshConnection:
    """Applies the first matching OpenSSH config block to a connection.

    Profile values win when they are explicit: a non-empty user name overrides
    ``User`` and a port other than the SFTP default (22) overrides ``Port``.
    ``HostName`` always replaces the profile's server alias. When both proxy
    directives are present, the one that appears first in the config wins,
    matching OpenSSH.
    """
    host = str(host or "").strip()
    port = int(port or DEFAULT_PORTS[SFTP])
    username = str(username or "").strip()
    config = load_ssh_config(config_path)
    if config is None:
        return ResolvedSshConnection(host, port, username, host_alias=host)

    options = config.lookup(host)
    hostname, resolved_port, resolved_username, identity_files = _resolve_values(
        host, port, username, options
    )

    raw_jump = _active_proxy_option(options, "proxyjump")
    raw_command = _active_proxy_option(options, "proxycommand")
    use_jump = bool(raw_jump)
    if raw_jump and raw_command:
        keys = list(options.keys())
        use_jump = keys.index("proxyjump") < keys.index("proxycommand")

    proxy_jumps = ()
    proxy_command = ""
    if use_jump:
        token_username = resolved_username or getpass.getuser()
        expanded = expand_proxy_tokens(
            raw_jump,
            host,
            hostname,
            resolved_port,
            token_username,
        )
        specs = [item.strip() for item in expanded.split(",")]
        if any(not item for item in specs):
            raise _invalid_proxy_jump(host, raw_jump)
        proxy_jumps = tuple(
            _resolve_jump(spec, host, config) for spec in specs
        )
    elif raw_command:
        proxy_command = raw_command

    return ResolvedSshConnection(
        hostname=hostname,
        port=resolved_port,
        username=resolved_username,
        identity_files=identity_files,
        proxy_jumps=proxy_jumps,
        proxy_command=proxy_command,
        host_alias=host,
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
