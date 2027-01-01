# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Polling remote providers for server-side changes.

Providers declaring :attr:`Capability.REMOTE_CHANGES` expose Drive-like change
feeds through ``changes_token()`` and ``list_changes(token)``. The monitor
keeps one opaque token per open connection, polls the provider in the thread
pool so the UI stays responsive and emits ``changes_detected`` when a poll
returns affected paths. The first poll after a session opens only records the
baseline token, so opening a connection does not refresh panels by itself.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QTimer, pyqtSignal

from app.plugin_system.api import (
    Capability,
    RemoteAuthenticationError,
    supports_capability,
)

DEFAULT_CHANGES_POLL_INTERVAL_MS = 15000


class _ChangesSignals(QObject):
    completed = pyqtSignal(str, str, bool, str, object)
    failed = pyqtSignal(str, str, str, bool)


class _ChangesJob(QRunnable):
    """Reads a change baseline or polls changes for one connection."""

    def __init__(
        self, scheme, profile_name, filesystem, token, signals
    ):
        super().__init__()
        self._scheme = scheme
        self._profile_name = profile_name
        self._filesystem = filesystem
        self._token = token
        self._signals = signals

    def run(self):
        try:
            if self._token is None:
                token = self._filesystem.changes_token()
                if not isinstance(token, str) or not token.strip():
                    raise ValueError(
                        "Provider returned an empty changes token."
                    )
                self._emit(
                    self._signals.completed,
                    self._scheme,
                    self._profile_name,
                    True,
                    token,
                    [],
                )
                return
            result = self._filesystem.list_changes(self._token)
            if (
                not isinstance(result, (tuple, list))
                or len(result) != 2
            ):
                raise ValueError(
                    "Provider returned an invalid changes result."
                )
            token, paths = result
            if not isinstance(token, str) or not token.strip():
                raise ValueError(
                    "Provider returned an empty changes token."
                )
            if not isinstance(paths, (list, tuple, set, frozenset)):
                raise ValueError(
                    "Provider returned an invalid changes path list."
                )
            affected = [
                str(path).strip()
                for path in paths
                if str(path or "").strip()
            ]
            self._emit(
                self._signals.completed,
                self._scheme,
                self._profile_name,
                False,
                token,
                affected,
            )
        except Exception as error:  # noqa: BLE001 - poll errors must not crash
            self._emit(
                self._signals.failed,
                self._scheme,
                self._profile_name,
                str(error),
                isinstance(error, RemoteAuthenticationError),
            )

    @staticmethod
    def _emit(signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            # The window closed while the poll was in flight.
            pass


class RemoteChangesMonitor(QObject):
    """Polls change-enabled remote sessions and reports affected panels."""

    changes_detected = pyqtSignal(str, str, object)

    def __init__(
        self,
        session_manager,
        *,
        interval_ms=DEFAULT_CHANGES_POLL_INTERVAL_MS,
        thread_pool=None,
        parent=None,
    ):
        super().__init__(parent)
        self._session_manager = session_manager
        try:
            interval = max(1000, int(interval_ms))
        except (TypeError, ValueError):
            interval = DEFAULT_CHANGES_POLL_INTERVAL_MS
        self._timer = QTimer(self)
        self._timer.setInterval(interval)
        self._timer.timeout.connect(self.poll_now)
        self._thread_pool = (
            thread_pool
            if thread_pool is not None
            else QThreadPool.globalInstance()
        )
        self._tokens = {}
        self._pending = set()
        self._started = False
        self._signals = _ChangesSignals(self)
        self._signals.completed.connect(self._on_completed)
        self._signals.failed.connect(self._on_failed)

    @property
    def poll_interval_ms(self) -> int:
        return self._timer.interval()

    @property
    def is_running(self) -> bool:
        return self._started

    def tokens(self) -> dict:
        return dict(self._tokens)

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        add_listener = getattr(
            self._session_manager, "add_session_listener", None
        )
        if callable(add_listener):
            add_listener(self._on_session_opened)
        self._timer.start()
        self.poll_now()

    def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        self._timer.stop()
        remove_listener = getattr(
            self._session_manager, "remove_session_listener", None
        )
        if callable(remove_listener):
            remove_listener(self._on_session_opened)

    def _on_session_opened(self, scheme, profile_name) -> None:
        if self._started:
            key = (
                str(scheme or "").lower(),
                str(profile_name or "").casefold(),
            )
            # A reopened connection must take a fresh baseline instead of
            # reusing a token that belonged to the previous provider object.
            self._tokens.pop(key, None)
            self.poll_now()

    def _active_sessions(self):
        getter = getattr(self._session_manager, "open_sessions", None)
        if not callable(getter):
            return []
        try:
            items = getter()
        except Exception as error:  # noqa: BLE001 - keep the UI alive
            logging.warning(
                "Could not list open remote sessions for change polling: %s",
                error,
            )
            return []
        sessions = []
        seen = set()
        for item in items or []:
            if not isinstance(item, (tuple, list)) or len(item) < 3:
                continue
            scheme = str(item[0] or "").lower()
            profile_name = str(item[1] or "")
            filesystem = item[2]
            if not scheme or not profile_name or filesystem is None:
                continue
            key = (scheme, profile_name.casefold())
            if key in seen:
                continue
            seen.add(key)
            sessions.append((scheme, profile_name, filesystem))
        return sessions

    def poll_now(self) -> None:
        if not self._started:
            return
        sessions = self._active_sessions()
        active_keys = {
            (scheme, profile_name.casefold())
            for scheme, profile_name, _filesystem in sessions
        }
        self._tokens = {
            key: value
            for key, value in self._tokens.items()
            if key in active_keys
        }
        for scheme, profile_name, filesystem in sessions:
            if not supports_capability(
                filesystem, Capability.REMOTE_CHANGES
            ):
                continue
            key = (scheme, profile_name.casefold())
            if key in self._pending:
                continue
            self._pending.add(key)
            self._thread_pool.start(
                _ChangesJob(
                    scheme,
                    profile_name,
                    filesystem,
                    self._tokens.get(key),
                    self._signals,
                )
            )

    def _on_completed(
        self, scheme, profile_name, baseline, token, paths
    ) -> None:
        key = (str(scheme).lower(), str(profile_name).casefold())
        self._pending.discard(key)
        if not self._started:
            return
        active_keys = {
            (item_scheme, item_profile.casefold())
            for item_scheme, item_profile, _filesystem in
            self._active_sessions()
        }
        if key not in active_keys:
            return
        self._tokens[key] = token
        if baseline:
            return
        if isinstance(paths, (list, tuple)) and paths:
            self.changes_detected.emit(
                scheme, profile_name, list(paths)
            )

    def _on_failed(
        self, scheme, profile_name, message, authentication
    ) -> None:
        key = (str(scheme).lower(), str(profile_name).casefold())
        self._pending.discard(key)
        # Drop the token so the next poll re-baselines instead of retrying a
        # rejected or expired token forever.
        self._tokens.pop(key, None)
        kind = "authentication" if authentication else "poll"
        logging.warning(
            "Remote changes %s failed for %s://%s: %s",
            kind,
            scheme,
            profile_name,
            message,
        )
