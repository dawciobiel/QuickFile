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
    SshProxyJump,
    expand_proxy_tokens,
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


def test_proxy_jump_resolves_the_jump_host_with_its_own_config(tmp_path):
    path = _config(
        tmp_path,
        """
Host production
    HostName prod.example.com
    User deploy
    Port 2222
    ProxyJump bastion
Host bastion
    HostName jump.example.com
    User jumper
    Port 2200
    IdentityFile ~/.ssh/id_jump
""",
    )

    resolved = resolve_ssh_connection("production", 22, "", config_path=path)

    assert resolved.proxy_command == ""
    assert resolved.proxy_jumps == (
        SshProxyJump(
            host="bastion",
            hostname="jump.example.com",
            port=2200,
            username="jumper",
            identity_files=(os.path.expanduser("~/.ssh/id_jump"),),
        ),
    )


def test_proxy_jump_parses_multiple_hosts_and_explicit_user_and_port(
    tmp_path,
):
    path = _config(
        tmp_path,
        """
Host production
    HostName prod.example.com
    ProxyJump ops@bastion:2222,second
Host bastion
    HostName jump.example.com
    User config-user
    Port 2200
Host second
    HostName second.example.com
    User second-user
""",
    )

    resolved = resolve_ssh_connection("production", 22, "", config_path=path)

    assert [
        (jump.host, jump.hostname, jump.port, jump.username)
        for jump in resolved.proxy_jumps
    ] == [
        ("bastion", "jump.example.com", 2222, "ops"),
        ("second", "second.example.com", 22, "second-user"),
    ]


def test_proxy_jump_expands_tokens_and_accepts_bracketed_ipv6(tmp_path):
    path = _config(
        tmp_path,
        """
Host production
    HostName prod.example.com
    User deploy
    Port 2222
    ProxyJump ops@[2001:db8::1]:2200,%r@jump-%p
Host jump-2222
    HostName jump.example.com
""",
    )

    resolved = resolve_ssh_connection("production", 22, "", config_path=path)

    assert [
        (jump.host, jump.hostname, jump.port, jump.username)
        for jump in resolved.proxy_jumps
    ] == [
        ("2001:db8::1", "2001:db8::1", 2200, "ops"),
        ("jump-2222", "jump.example.com", 22, "deploy"),
    ]


def test_proxy_jump_accepts_an_ssh_uri_and_ignores_nested_proxy_options(
    tmp_path,
):
    path = _config(
        tmp_path,
        """
Host production
    HostName prod.example.com
    ProxyJump ssh://ops@bastion:2201
Host bastion
    HostName jump.example.com
    ProxyJump other-bastion
Host other-bastion
    HostName other.example.com
""",
    )

    resolved = resolve_ssh_connection("production", 22, "", config_path=path)

    assert len(resolved.proxy_jumps) == 1
    jump = resolved.proxy_jumps[0]
    assert jump.host == "bastion"
    assert jump.hostname == "jump.example.com"
    assert jump.port == 2201
    assert jump.username == "ops"


def test_proxy_jump_none_disables_the_proxy(tmp_path):
    path = _config(
        tmp_path,
        """
Host production
    HostName prod.example.com
    ProxyJump none
""",
    )

    resolved = resolve_ssh_connection("production", 22, "", config_path=path)

    assert resolved.proxy_jumps == ()
    assert resolved.proxy_command == ""


def test_proxy_command_is_resolved_with_tokens_preserved(tmp_path):
    path = _config(
        tmp_path,
        """
Host production
    HostName prod.example.com
    User deploy
    Port 2222
    ProxyCommand ssh -W %h:%p %r
""",
    )

    resolved = resolve_ssh_connection("production", 22, "", config_path=path)

    assert resolved.proxy_command == "ssh -W %h:%p %r"
    assert resolved.proxy_jumps == ()
    assert expand_proxy_tokens(
        resolved.proxy_command,
        resolved.host_alias,
        resolved.hostname,
        resolved.port,
        resolved.username,
    ) == "ssh -W prod.example.com:2222 deploy"


def test_proxy_tokens_expand_literal_percent_and_original_host():
    assert expand_proxy_tokens(
        "%h %n %p %r %%h", "alias", "resolved.example.com", 2200, "bob"
    ) == "resolved.example.com alias 2200 bob %h"


def test_first_proxy_directive_wins_when_both_are_configured(tmp_path):
    path = _config(
        tmp_path,
        """
Host command-first
    ProxyCommand nc %h %p
    ProxyJump bastion
Host jump-first
    ProxyJump bastion
    ProxyCommand nc %h %p
Host bastion
    HostName jump.example.com
""",
    )

    command_first = resolve_ssh_connection(
        "command-first", 22, "", config_path=path
    )
    jump_first = resolve_ssh_connection(
        "jump-first", 22, "", config_path=path
    )

    assert command_first.proxy_command == "nc %h %p"
    assert command_first.proxy_jumps == ()
    assert jump_first.proxy_command == ""
    assert len(jump_first.proxy_jumps) == 1


@pytest.mark.parametrize(
    "value",
    [
        "bastion:not-a-port",
        "bastion:70000",
        "bastion:0",
        ",bastion",
        "bastion,,other",
        "ssh://user@bastion:bad-port",
        "ssh://bastion?query=1",
        "ssh://bastion#fragment",
        "2001:db8::1",
        "[2001:db8::1",
    ],
)
def test_invalid_proxy_jump_is_rejected(tmp_path, value):
    path = _config(
        tmp_path,
        f"""
Host production
    HostName prod.example.com
    ProxyJump {value}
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
