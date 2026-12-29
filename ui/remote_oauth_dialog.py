# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Modal progress dialog for an interactive remote OAuth authorization.

The provider's browser flow waits for a loopback callback, so it runs in a
background thread while this dialog keeps the Qt event loop responsive. The
Cancel button (or closing the window) signals the flow to stop waiting.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QMessageBox,
    QVBoxLayout,
)

from app.remote.vault import RemoteVaultError
from app.translation_manager import translation_manager
from ui.vault_password_dialog import ask_master_password


class _AuthorizationSignals(QObject):
    succeeded = pyqtSignal(str)
    failed = pyqtSignal(str)


class OAuthAuthorizationDialog(QDialog):
    def __init__(self, parent, session_manager, profile):
        super().__init__(parent)
        self._session_manager = session_manager
        self._profile = profile
        self._cancel_event = threading.Event()
        self.credential = None
        self.error = None

        self.setWindowTitle(
            translation_manager.translate(
                "RemoteOAuthDialog", "Remote Authorization"
            )
        )
        self.setModal(True)

        layout = QVBoxLayout(self)
        self.message_label = QLabel(
            translation_manager.translate(
                "RemoteOAuthDialog",
                "Waiting for authorization in your browser for '{profile}'.",
            ).format(profile=profile.name)
        )
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            translation_manager.translate("RemoteOAuthDialog", "Cancel")
        )
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._signals = _AuthorizationSignals(self)
        self._signals.succeeded.connect(self._on_succeeded)
        self._signals.failed.connect(self._on_failed)
        self._thread = threading.Thread(
            target=self._authorize,
            name="quickfile-oauth",
            daemon=True,
        )
        self._thread.start()

    def _authorize(self):
        try:
            credential = self._session_manager.authorize(
                self._profile, cancel_event=self._cancel_event
            )
        except Exception as error:  # noqa: BLE001 - delivered to the GUI
            try:
                self._signals.failed.emit(str(error))
            except RuntimeError:
                pass
            return
        try:
            self._signals.succeeded.emit(str(credential or ""))
        except RuntimeError:
            pass

    def _on_succeeded(self, credential):
        if self._cancel_event.is_set():
            return
        self.credential = credential
        self.accept()

    def _on_failed(self, message):
        if self._cancel_event.is_set():
            return
        self.error = message
        self.reject()

    def reject(self):
        self._cancel_event.set()
        super().reject()

    def closeEvent(self, event):
        self._cancel_event.set()
        super().closeEvent(event)


def _unlock_vault_for_plugin_secrets(parent, session_manager, profile):
    """Unlocks the vault when the scheme's plugin needs stored secrets."""
    getter = getattr(session_manager, "plugin_secret_names", None)
    try:
        names = list(getter(profile.protocol)) if callable(getter) else []
    except Exception:  # noqa: BLE001 - do not block authorization
        names = []
    if not names:
        return True
    try:
        if not session_manager.vault_exists():
            return True
        if session_manager.vault_unlocked():
            return True
        if session_manager.try_unlock_from_keychain():
            return True
    except Exception:  # noqa: BLE001 - fall back to asking below
        pass
    master_password = ask_master_password(parent, creating=False)
    if master_password is None:
        return False
    try:
        session_manager.unlock_vault(master_password)
    except RemoteVaultError as error:
        QMessageBox.warning(
            parent,
            translation_manager.translate(
                "RemoteOAuthDialog", "Encrypted Vault"
            ),
            str(error),
        )
        return False
    return True


def authorize_remote_profile(parent, session_manager, profile):
    """Authorizes a profile interactively; returns ``None`` when cancelled."""
    if not _unlock_vault_for_plugin_secrets(parent, session_manager, profile):
        return None
    dialog = OAuthAuthorizationDialog(parent, session_manager, profile)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.credential
    if dialog.error:
        QMessageBox.warning(
            parent,
            translation_manager.translate(
                "RemoteOAuthDialog", "Authorization Failed"
            ),
            dialog.error,
        )
    return None
