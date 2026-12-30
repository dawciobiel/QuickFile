# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Connection profiles store addresses, never passwords.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import pytest

from app.remote.profiles import (
    DEFAULT_PORTS,
    SETTINGS_KEY,
    RemoteProfile,
    RemoteProfileError,
    RemoteProfileStore,
    normalize_profile,
)


class FakeSettingsManager:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


def make_profile(**overrides):
    data = {
        "name": "Work",
        "protocol": "ftp",
        "host": "ftp.example.com",
        "port": 21,
        "username": "alice",
        "start_path": "/pub",
    }
    data.update(overrides)
    return RemoteProfile(**data)


@pytest.mark.parametrize(
    ("protocol", "port"),
    [("ftp", 21), ("ftps", 21), ("sftp", 22), ("gdrive", 0)],
)
def test_default_ports_match_the_protocol(protocol, port):
    assert DEFAULT_PORTS[protocol] == port


def test_profile_is_normalized_for_storage():
    profile = normalize_profile(
        make_profile(
            name="  Work  ",
            protocol=" FTP ",
            host=" ftp.example.com ",
            port="2121",
            username=" alice ",
            start_path="/pub/../docs",
        )
    )

    assert profile.name == "Work"
    assert profile.protocol == "ftp"
    assert profile.host == "ftp.example.com"
    assert profile.port == 2121
    assert profile.username == "alice"
    assert profile.start_path == "/docs"


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"name": "with space"},
        {"name": "with/slash"},
        {"protocol": "gopher"},
        {"host": ""},
        {"host": "ftp example.com"},
        {"port": 0},
        {"port": 70000},
        {"port": "not-a-number"},
        {"username": "alice\nroot"},
    ],
)
def test_invalid_profiles_are_rejected(overrides):
    with pytest.raises(RemoteProfileError):
        normalize_profile(make_profile(**overrides))


def test_profiles_are_saved_without_passwords():
    import json

    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)

    saved = store.save(make_profile())

    assert saved.name == "Work"
    stored = settings.settings[SETTINGS_KEY]
    assert len(stored) == 1
    assert stored[0]["name"] == "Work"
    assert "password" not in json.dumps(stored).lower()


def test_profiles_can_be_listed_updated_and_deleted_case_insensitively():
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)

    store.save(make_profile(name="Work"))
    store.save(make_profile(name="home", host="home.example.com"))
    store.save(make_profile(name="WORK", host="new.example.com"))

    profiles = store.list_profiles()
    assert [profile.name for profile in profiles] == ["home", "WORK"]
    assert store.get("work").host == "new.example.com"

    assert store.delete("home") is True
    assert store.delete("missing") is False
    assert [profile.name for profile in store.list_profiles()] == ["WORK"]


def test_corrupted_settings_do_not_break_the_profile_list():
    settings = FakeSettingsManager()
    settings.settings[SETTINGS_KEY] = ["not a profile", {"name": ""}]
    store = RemoteProfileStore(settings)

    assert store.list_profiles() == []


def test_sftp_profiles_store_a_private_key_path_without_a_passphrase():
    import json

    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)

    saved = store.save(
        make_profile(
            protocol="sftp",
            port=22,
            private_key="  ~/.ssh/id_ed25519  ",
        )
    )

    assert saved.private_key == "~/.ssh/id_ed25519"
    stored = settings.settings[SETTINGS_KEY]
    assert stored[0]["private_key"] == "~/.ssh/id_ed25519"
    assert "passphrase" not in json.dumps(stored).lower()
    assert store.get("Work").private_key == "~/.ssh/id_ed25519"


def test_sftp_profiles_store_ssh_agent_and_config_flags():
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)

    saved = store.save(
        make_profile(
            protocol="sftp",
            port=22,
            use_agent=True,
            use_ssh_config=True,
        )
    )

    assert saved.use_agent is True
    assert saved.use_ssh_config is True
    stored = settings.settings[SETTINGS_KEY]
    assert stored[0]["use_agent"] is True
    assert stored[0]["use_ssh_config"] is True
    imported = store.get("Work")
    assert imported.use_agent is True
    assert imported.use_ssh_config is True


def test_old_profiles_without_a_private_key_still_load():
    settings = FakeSettingsManager()
    settings.settings[SETTINGS_KEY] = [
        {
            "name": "Legacy",
            "protocol": "sftp",
            "host": "sftp.example.com",
            "port": 22,
            "username": "alice",
            "start_path": "/",
        }
    ]

    profile = RemoteProfileStore(settings).get("Legacy")

    assert profile is not None
    assert profile.private_key == ""
    assert profile.use_agent is False
    assert profile.use_ssh_config is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"protocol": "ftp", "private_key": "/home/alice/.ssh/id_rsa"},
        {"protocol": "sftp", "port": 22, "private_key": "id_rsa\nother"},
        {"protocol": "sftp", "port": 22, "private_key": "id_rsa\rother"},
        {"protocol": "ftp", "use_agent": True},
        {"protocol": "ftp", "use_ssh_config": True},
        {
            "protocol": "sftp",
            "port": 22,
            "private_key": "/home/alice/.ssh/id_rsa",
            "use_agent": True,
        },
    ],
)
def test_invalid_private_key_settings_are_rejected(overrides):
    with pytest.raises(RemoteProfileError):
        normalize_profile(make_profile(**overrides))


def test_oauth_profiles_have_no_server_address_or_port():
    profile = normalize_profile(
        RemoteProfile(
            "Drive",
            "gdrive",
            "ignored.example.com",
            1234,
            username="ignored",
            start_path="/Docs",
        )
    )

    assert profile.protocol == "gdrive"
    assert profile.host == ""
    assert profile.port == 0
    assert profile.username == ""
    assert profile.start_path == "/Docs"


def test_oauth_profile_registration_still_requires_a_name():
    with pytest.raises(RemoteProfileError):
        normalize_profile(RemoteProfile("", "gdrive", "", 0))


def test_shared_drive_id_is_normalized_and_round_trips():
    profile = normalize_profile(
        RemoteProfile(
            "Team",
            "gdrive",
            "",
            0,
            shared_drive_id="  drive-123  ",
        )
    )

    assert profile.shared_drive_id == "drive-123"
    restored = RemoteProfile.from_dict(profile.to_dict())
    assert restored == profile


@pytest.mark.parametrize(
    "overrides",
    [
        {"protocol": "ftp", "shared_drive_id": "drive-123"},
        {"protocol": "sftp", "port": 22, "shared_drive_id": "drive-123"},
        {"protocol": "gdrive", "host": "", "port": 0, "shared_drive_id": "with space"},
        {"protocol": "gdrive", "host": "", "port": 0, "shared_drive_id": "with/slash"},
        {"protocol": "gdrive", "host": "", "port": 0, "shared_drive_id": "with\\slash"},
    ],
)
def test_invalid_shared_drive_ids_are_rejected(overrides):
    with pytest.raises(RemoteProfileError):
        normalize_profile(make_profile(**overrides))


def test_old_gdrive_profiles_without_shared_drive_load_with_an_empty_id():
    settings = FakeSettingsManager()
    settings.settings[SETTINGS_KEY] = [
        {
            "name": "LegacyDrive",
            "protocol": "gdrive",
            "host": "",
            "port": 0,
            "username": "",
            "start_path": "/",
        }
    ]

    profile = RemoteProfileStore(settings).get("LegacyDrive")

    assert profile is not None
    assert profile.shared_drive_id == ""
