# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Live remote connections shared by the browser panels.

The session manager keeps one provider per profile for the lifetime of the
process. It is the only place that knows a password can be missing: profiles
on disk never contain one, so the first panel that opens a profile asks for it
and stores it inside the provider object.
"""

from __future__ import annotations

import logging

from app.plugin_system.api import RemoteAuthenticationError
from app.remote.profiles import RemoteProfile, RemoteProfileStore
from app.translation_manager import translation_manager


class RemoteSessionError(RuntimeError):
    """A remote profile cannot be opened or used."""


class RemoteSessionManager:
    def __init__(self, plugin_manager, profile_store: RemoteProfileStore):
        self._plugin_manager = plugin_manager
        self._profile_store = profile_store
        self._sessions = {}

    def has_session(self, scheme: str, profile_name: str) -> bool:
        return (scheme, profile_name.casefold()) in self._sessions

    def profile_for(self, scheme: str, profile_name: str) -> RemoteProfile | None:
        profile = self._profile_store.get(profile_name)
        if profile is None or profile.protocol != scheme:
            return None
        return profile

    def open(self, profile: RemoteProfile, password: str = ""):
        """Creates and stores a provider; connecting happens on first use."""
        key = (profile.protocol, profile.name.casefold())
        existing = self._sessions.get(key)
        if existing is not None:
            return existing

        plugin = self._plugin_manager.get_remote_filesystem_plugin(profile.protocol)
        if plugin is None:
            raise RemoteSessionError(
                translation_manager.translate("RemoteSession", "No remote file system plugin handles '{protocol}'.").format(
                    protocol=profile.protocol
                )
            )

        try:
            filesystem = plugin.create_filesystem(profile.to_dict(), password)
        except Exception as error:
            raise RemoteSessionError(
                translation_manager.translate("RemoteSession", "Could not open remote connection '{profile}': {error}").format(
                    profile=profile.name, error=error
                )
            ) from error

        self._sessions[key] = filesystem
        logging.info(
            "Opened remote session for %s (%s)", profile.name, profile.protocol
        )
        return filesystem

    def register(self, scheme: str, profile_name: str, filesystem) -> None:
        """Injects a provider; used by tests and future local providers."""
        self._sessions[(scheme, profile_name.casefold())] = filesystem

    def get(self, scheme: str, profile_name: str):
        return self._sessions.get((scheme, profile_name.casefold()))

    def listdir(self, scheme: str, profile_name: str, path: str):
        filesystem = self.get(scheme, profile_name)
        if filesystem is None:
            raise RemoteSessionError(
                translation_manager.translate("RemoteSession", "Connection '{profile}' is not open.").format(profile=profile_name)
            )
        try:
            return filesystem.listdir(path)
        except RemoteAuthenticationError:
            # A wrong password must ask again on the next refresh instead of
            # leaving a dead provider in the cache.
            self.close(scheme, profile_name)
            raise

    def home_path(self, scheme: str, profile_name: str) -> str:
        filesystem = self.get(scheme, profile_name)
        if filesystem is not None:
            return filesystem.home()
        profile = self.profile_for(scheme, profile_name)
        return profile.start_path if profile else "/"

    def close(self, scheme: str, profile_name: str) -> None:
        filesystem = self._sessions.pop((scheme, profile_name.casefold()), None)
        if filesystem is None:
            return
        try:
            filesystem.close()
        except Exception as error:
            logging.warning(
                "Could not close remote session %s: %s", profile_name, error
            )

    def close_all(self) -> None:
        for scheme, profile_name in list(self._sessions):
            self.close(scheme, profile_name)
