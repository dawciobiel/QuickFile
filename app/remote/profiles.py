# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Connection profiles for remote panels.

Profiles are stored in ``settings.json`` under ``remote_profiles``. They hold
the address and user name but **never** a password: passwords live only in the
session, inside the provider objects. Encrypted credential storage is a later
step, tracked in the project TODO.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from app.remote.paths import (
    FTP,
    FTPS,
    GDRIVE,
    OAUTH_SCHEMES,
    PROFILE_NAME_PATTERN,
    REMOTE_SCHEMES,
    SFTP,
    normalize_remote_path,
)
from app.translation_manager import translation_manager

SETTINGS_KEY = "remote_profiles"

DEFAULT_PORTS = {
    FTP: 21,
    FTPS: 21,
    SFTP: 22,
    GDRIVE: 0,
}


class RemoteProfileError(ValueError):
    """A profile is incomplete or cannot be stored."""


@dataclass(frozen=True)
class RemoteProfile:
    """One saved remote connection, without credentials."""

    name: str
    protocol: str
    host: str
    port: int
    username: str = ""
    start_path: str = "/"
    private_key: str = ""
    use_agent: bool = False
    use_ssh_config: bool = False
    shared_drive_id: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "protocol": self.protocol,
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "start_path": self.start_path,
            "private_key": self.private_key,
            "use_agent": self.use_agent,
            "use_ssh_config": self.use_ssh_config,
            "shared_drive_id": self.shared_drive_id,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "RemoteProfile":
        if not isinstance(data, dict):
            raise RemoteProfileError(translation_manager.translate("RemoteProfiles", "Invalid connection profile."))
        return normalize_profile(
            cls(
                name=data.get("name", ""),
                protocol=data.get("protocol", ""),
                host=data.get("host", ""),
                port=data.get("port", 0),
                username=data.get("username", ""),
                start_path=data.get("start_path", "/"),
                private_key=data.get("private_key", ""),
                use_agent=bool(data.get("use_agent", False)),
                use_ssh_config=bool(data.get("use_ssh_config", False)),
                shared_drive_id=str(data.get("shared_drive_id", "") or ""),
            )
        )


def normalize_profile(profile: RemoteProfile) -> RemoteProfile:
    """Strips user input and fills defaults; raises on invalid data."""
    name = str(profile.name or "").strip()
    protocol = str(profile.protocol or "").strip().lower()
    host = str(profile.host or "").strip()
    username = str(profile.username or "").strip()
    private_key = str(profile.private_key or "").strip()
    use_agent = bool(profile.use_agent)
    use_ssh_config = bool(profile.use_ssh_config)
    shared_drive_id = str(profile.shared_drive_id or "").strip()

    if not name:
        raise RemoteProfileError(translation_manager.translate("RemoteProfiles", "Connection name is required."))
    if not PROFILE_NAME_PATTERN.match(name):
        raise RemoteProfileError(
            translation_manager.translate("RemoteProfiles", 
                "Connection name may contain only letters, digits, dots, "
                "underscores, and hyphens."
            )
        )

    if protocol not in REMOTE_SCHEMES:
        raise RemoteProfileError(
            translation_manager.translate("RemoteProfiles", "Unsupported remote protocol: {protocol}").format(
                protocol=protocol or "(empty)"
            )
        )

    if protocol in OAUTH_SCHEMES:
        # OAuth providers have no user-entered server address, port or user.
        host = ""
        port = 0
        username = ""
    else:
        if not host:
            raise RemoteProfileError(translation_manager.translate("RemoteProfiles", "Server address is required."))
        if any(character.isspace() for character in host):
            raise RemoteProfileError(translation_manager.translate("RemoteProfiles", "Server address must not contain spaces."))

        try:
            port = int(profile.port)
        except (TypeError, ValueError) as error:
            raise RemoteProfileError(
                translation_manager.translate("RemoteProfiles", "Port must be a number between 1 and 65535.")
            ) from error
        if not 1 <= port <= 65535:
            raise RemoteProfileError(translation_manager.translate("RemoteProfiles", "Port must be a number between 1 and 65535."))

    if "\n" in username or "\r" in username:
        raise RemoteProfileError(translation_manager.translate("RemoteProfiles", "User name must not contain line breaks."))

    if "\n" in private_key or "\r" in private_key:
        raise RemoteProfileError(
            translation_manager.translate(
                "RemoteProfiles",
                "Private key path must not contain line breaks.",
            )
        )
    if private_key and protocol != SFTP:
        raise RemoteProfileError(
            translation_manager.translate(
                "RemoteProfiles",
                "Private key is only supported for SFTP profiles.",
            )
        )
    if use_agent and protocol != SFTP:
        raise RemoteProfileError(
            translation_manager.translate(
                "RemoteProfiles",
                "SSH agent is only supported for SFTP profiles.",
            )
        )
    if use_ssh_config and protocol != SFTP:
        raise RemoteProfileError(
            translation_manager.translate(
                "RemoteProfiles",
                "SSH config is only supported for SFTP profiles.",
            )
        )
    if use_agent and private_key:
        raise RemoteProfileError(
            translation_manager.translate(
                "RemoteProfiles",
                "Choose either a private key or SSH agent authentication.",
            )
        )
    if shared_drive_id and protocol != GDRIVE:
        raise RemoteProfileError(
            translation_manager.translate(
                "RemoteProfiles",
                "Shared Drive ID is only supported for Google Drive profiles.",
            )
        )
    if shared_drive_id and (
        any(character.isspace() for character in shared_drive_id)
        or "/" in shared_drive_id
        or "\\" in shared_drive_id
    ):
        raise RemoteProfileError(
            translation_manager.translate(
                "RemoteProfiles",
                "Shared Drive ID must not contain spaces or slashes.",
            )
        )

    start_path = normalize_remote_path(str(profile.start_path or "/"))

    return replace(
        profile,
        name=name,
        protocol=protocol,
        host=host,
        port=port,
        username=username,
        start_path=start_path,
        private_key=private_key,
        use_agent=use_agent,
        use_ssh_config=use_ssh_config,
        shared_drive_id=shared_drive_id,
    )


class RemoteProfileStore:
    """Reads and writes :class:`RemoteProfile` objects in the settings file."""

    def __init__(self, settings_manager):
        self._settings_manager = settings_manager

    def list_profiles(self) -> list[RemoteProfile]:
        raw = self._settings_manager.get_setting(SETTINGS_KEY, [])
        if not isinstance(raw, list):
            logging.warning("Ignoring remote_profiles: settings value is not a list.")
            return []

        profiles = []
        seen = set()
        for item in raw:
            try:
                profile = RemoteProfile.from_dict(item)
            except (RemoteProfileError, TypeError):
                logging.warning("Ignoring an invalid remote connection profile.")
                continue
            key = profile.name.casefold()
            if key in seen:
                continue
            seen.add(key)
            profiles.append(profile)
        return sorted(profiles, key=lambda item: item.name.casefold())

    def get(self, name: str) -> RemoteProfile | None:
        wanted = (name or "").casefold()
        for profile in self.list_profiles():
            if profile.name.casefold() == wanted:
                return profile
        return None

    def save(self, profile: RemoteProfile) -> RemoteProfile:
        profile = normalize_profile(profile)
        profiles = [
            stored
            for stored in self.list_profiles()
            if stored.name.casefold() != profile.name.casefold()
        ]
        profiles.append(profile)
        profiles.sort(key=lambda item: item.name.casefold())
        self._write(profiles)
        return profile

    def delete(self, name: str) -> bool:
        wanted = (name or "").casefold()
        profiles = self.list_profiles()
        remaining = [item for item in profiles if item.name.casefold() != wanted]
        if len(remaining) == len(profiles):
            return False
        self._write(remaining)
        return True

    def _write(self, profiles: list[RemoteProfile]) -> None:
        self._settings_manager.set_setting(
            SETTINGS_KEY, [profile.to_dict() for profile in profiles]
        )
