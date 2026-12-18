# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""OpenSSH config resolution used by SFTP profiles.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import os

import pytest

from app.remote.ssh_config import (
    ResolvedSshConnection,
    SshConfigError,
    profile_identity_file,
    resolve_ssh_connection,
    user_ssh_config_path,
)


def _config(tmp_path, text):
    path = tmp_path / "ssh_config"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_missing_config_keeps_the_profile_values(tmp_path):
    missing = str(tmp_path / "missing")

    resolved = resolve_ssh_connection(
        "sftp.example.com", 22, "alice", config_path=missing
    )

    assert resolved == ResolvedSshConnection(
        hostname="sftp.example.com",
        port=22,
        username="alice",
    )


def test_matching_host_applies_hostname_user_port_and_identity_files(tmp_path):
    path = _config(
        tmp_path,
        """
Host production
    HostName prod.example.com
    User deploy
    Port 2222
    IdentityFile ~/.ssh/id_prod
    IdentityFile /keys/prod
Host *.example.com
    User wildcard
""",
    )

    resolved = resolve_ssh_connection(
        "production", 22, "", config_path=path
    )

    assert resolved.hostname == "prod.example.com"
    assert resolved.port == 2222
    assert resolved.username == "deploy"
    assert resolved.identity_files == (
        os.path.expanduser("~/.ssh/id_prod"),
        "/keys/prod",
    )


def test_profile_user_and_non_default_port_override_the_config(tmp_path):
    path = _config(
        tmp_path,
        """
Host production
    HostName prod.example.com
    User deploy
    Port 2222
""",
    )

    resolved = resolve_ssh_connection(
        "production", 2200, "alice", config_path=path
    )

    assert resolved.hostname == "prod.example.com"
    assert resolved.port == 2200
    assert resolved.username == "alice"


def test_wildcard_host_applies_to_the_original_server_name(tmp_path):
    path = _config(
        tmp_path,
        """
Host *.example.com
    User wildcard
    Port 2201
""",
    )

    resolved = resolve_ssh_connection(
        "sftp.example.com", 22, "", config_path=path
    )

    assert resolved.hostname == "sftp.example.com"
    assert resolved.port == 2201
    assert resolved.username == "wildcard"


def test_proxy_options_are_rejected_instead_of_being_ignored(tmp_path):
    path = _config(
        tmp_path,
        """
Host production
    HostName prod.example.com
    ProxyJump bastion
""",
    )

    with pytest.raises(SshConfigError):
        resolve_ssh_connection("production", 22, "", config_path=path)


def test_invalid_config_port_is_rejected(tmp_path):
    path = _config(
        tmp_path,
        """
Host production
    HostName prod.example.com
    Port not-a-number
""",
    )

    with pytest.raises(SshConfigError):
        resolve_ssh_connection("production", 22, "", config_path=path)


def test_invalid_config_file_is_reported(tmp_path):
    path = _config(tmp_path, "Host\n")

    with pytest.raises(SshConfigError):
        resolve_ssh_connection("production", 22, "", config_path=path)


def test_profile_identity_file_prefers_an_explicit_key(tmp_path):
    explicit = tmp_path / "explicit"
    explicit.write_text("key", encoding="utf-8")
    configured = tmp_path / "configured"
    configured.write_text("key", encoding="utf-8")
    path = _config(
        tmp_path,
        f"""
Host production
    HostName prod.example.com
    IdentityFile {configured}
""",
    )

    assert profile_identity_file(
        {
            "private_key": str(explicit),
            "use_agent": False,
            "use_ssh_config": True,
            "host": "production",
            "port": 22,
            "username": "",
        },
        config_path=path,
    ) == str(explicit)


def test_profile_identity_file_uses_the_first_existing_configured_key(
    tmp_path,
):
    missing = tmp_path / "missing"
    existing = tmp_path / "existing"
    existing.write_text("key", encoding="utf-8")
    path = _config(
        tmp_path,
        f"""
Host production
    HostName prod.example.com
    IdentityFile {missing}
    IdentityFile {existing}
""",
    )

    assert profile_identity_file(
        {
            "use_agent": False,
            "use_ssh_config": True,
            "host": "production",
            "port": 22,
            "username": "",
        },
        config_path=path,
    ) == str(existing)


def test_profile_identity_file_ignores_config_for_agent_and_disabled_profiles(
    tmp_path,
):
    configured = tmp_path / "configured"
    configured.write_text("key", encoding="utf-8")
    path = _config(
        tmp_path,
        f"""
Host production
    HostName prod.example.com
    IdentityFile {configured}
""",
    )

    for profile in (
        {
            "use_agent": True,
            "use_ssh_config": True,
            "host": "production",
            "port": 22,
            "username": "",
        },
        {
            "use_agent": False,
            "use_ssh_config": False,
            "host": "production",
            "port": 22,
            "username": "",
        },
    ):
        assert profile_identity_file(profile, config_path=path) == ""


def test_user_config_path_follows_the_home_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    assert user_ssh_config_path() == str(tmp_path / ".ssh" / "config")
