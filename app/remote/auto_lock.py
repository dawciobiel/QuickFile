# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Locks the encrypted password vault after a period of inactivity.

The controller watches real user input at the ``QApplication`` level and
restarts a single-shot timer on every key press, mouse click, wheel turn,
drag/drop or window activation. When the timer fires, the vault is locked and
its data key is forgotten. Open remote sessions keep the password inside their
provider object until they are closed, exactly like the explicit
``Options -> Lock Saved Passwords`` action.

The interval comes from ``remote_vault_auto_lock_minutes``; ``0`` disables the
automatic lock. Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication

from app.translation_manager import translation_manager

SETTINGS_KEY = "remote_vault_auto_lock_minutes"
DEFAULT_AUTO_LOCK_MINUTES = 15
MIN_AUTO_LOCK_MINUTES = 1
MAX_AUTO_LOCK_MINUTES = 240

#: Only genuine user input resets the timer; background refreshes must not.
ACTIVITY_EVENTS = frozenset(
    {
        QEvent.Type.KeyPress,
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonDblClick,
        QEvent.Type.Wheel,
        QEvent.Type.DragEnter,
        QEvent.Type.Drop,
        QEvent.Type.TouchBegin,
        QEvent.Type.ApplicationActivate,
    }
)


class RemoteVaultAutoLock(QObject):
    """Locks :class:`RemotePasswordVault` after the user stops interacting."""

    locked = pyqtSignal()

    def __init__(
        self,
        session_manager,
        settings_manager,
        parent=None,
        status_callback=None,
        application=None,
    ):
        super().__init__(parent)
        self._sessions = session_manager
        self._settings = settings_manager
        self._status_callback = status_callback
        self._application = (
            application
            if application is not None
            else QApplication.instance()
        )
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)
        self._minutes = DEFAULT_AUTO_LOCK_MINUTES
        self._installed = False
        self.reload()

    @property
    def interval_minutes(self) -> int:
        """The effective timeout; ``0`` means the automatic lock is off."""
        return self._minutes

    @property
    def is_running(self) -> bool:
        """Whether the idle countdown is currently ticking."""
        return self._timer.isActive()

    def start(self) -> None:
        if self._application is not None and not self._installed:
            self._application.installEventFilter(self)
            self._installed = True
        self._restart_timer()

    def stop(self) -> None:
        """Stops the timer and removes the application event filter."""
        self._timer.stop()
        if self._installed and self._application is not None:
            self._application.removeEventFilter(self)
        self._installed = False

    def reload(self) -> None:
        """Re-reads the interval after the settings dialog was accepted."""
        value = self._settings.get_setting(
            SETTINGS_KEY, DEFAULT_AUTO_LOCK_MINUTES
        )
        try:
            minutes = int(value)
        except (TypeError, ValueError):
            minutes = DEFAULT_AUTO_LOCK_MINUTES
        self._minutes = max(0, min(MAX_AUTO_LOCK_MINUTES, minutes))
        self._restart_timer()

    def note_activity(self) -> None:
        """Restarts the idle countdown; called by the application filter."""
        self._restart_timer()

    def eventFilter(self, watched, event):
        if event.type() in ACTIVITY_EVENTS:
            self._restart_timer()
        # Never consume the event; the widget must still receive it.
        return False

    def _restart_timer(self) -> None:
        if not self._installed or self._minutes <= 0:
            self._timer.stop()
            return
        self._timer.start(self._minutes * 60_000)

    def _on_timeout(self) -> None:
        if self._minutes <= 0:
            return
        if self._sessions is not None and self._sessions.vault_unlocked():
            self._sessions.lock_vault()
            self.locked.emit()
            if self._status_callback is not None:
                self._status_callback(
                    translation_manager.translate(
                        "RemoteVaultAutoLock",
                        "Saved passwords were locked after inactivity.",
                    )
                )
        # Keep watching, so a later unlock is protected by the same timeout.
        self._timer.start(self._minutes * 60_000)
