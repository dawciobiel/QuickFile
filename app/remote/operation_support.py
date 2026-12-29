# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Shared provider state and validation helpers for remote operations.

The host-facing ``RemoteOperationManager`` composes the operation mixins in
``app.remote.operations`` with this base class, so every handler uses the same
provider lookup, checkpoint, error and session-closing rules.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import threading

from app.plugin_system.api import RemoteOperationCancelled
from app.remote.paths import parse_remote_path
from app.translation_manager import translation_manager


class RemoteOperationError(RuntimeError):
    """A remote mutation cannot be planned or completed."""


class RemoteOperationSupport:
    """Holds the provider cache and shared validation helpers."""

    def __init__(self, session_manager):
        self._session_manager = session_manager
        self._providers = {}
        self._lock = threading.Lock()

    def _entry(self, provider, parent, name):
        for entry in provider.listdir(parent or "/"):
            if entry.name == name:
                return entry
        return None

    def _provider_for(self, parsed):
        key = (parsed.scheme, parsed.profile.casefold())
        provider = self._providers.get(key)
        if provider is None:
            provider = self._session_manager.get(parsed.scheme, parsed.profile)
            if provider is None:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Connection '{profile}' is not open.",
                    ).format(profile=parsed.profile)
                )
            self._providers[key] = provider
        return provider

    @staticmethod
    def _parsed(remote_url):
        parsed = parse_remote_path(remote_url)
        if parsed is None:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation", "Invalid remote location: {path}"
                ).format(path=remote_url)
            )
        return parsed

    @staticmethod
    def _checkpoint(task_context):
        if task_context is None:
            return
        if task_context.is_cancelled:
            raise RemoteOperationCancelled(
                translation_manager.translate(
                    "RemoteOperation", "Operation cancelled."
                )
            )
        task_context.wait_if_paused()
        if task_context.is_cancelled:
            raise RemoteOperationCancelled(
                translation_manager.translate(
                    "RemoteOperation", "Operation cancelled."
                )
            )

    @staticmethod
    def _root_error():
        return RemoteOperationError(
            translation_manager.translate(
                "RemoteOperation", "The remote root cannot be changed."
            )
        )

    @staticmethod
    def _exists_error(name):
        return RemoteOperationError(
            translation_manager.translate(
                "RemoteOperation",
                "A remote entry named '{name}' already exists.",
            ).format(name=name)
        )

    @staticmethod
    def _missing_error(path):
        return RemoteOperationError(
            translation_manager.translate(
                "RemoteOperation", "Remote entry not found: {path}"
            ).format(path=path)
        )

    def _close_targets(self):
        for scheme, profile in list(self._providers):
            self._session_manager.close(scheme, profile)
        self._providers.clear()
