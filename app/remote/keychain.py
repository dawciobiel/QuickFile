# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Access to the operating system keychain.

Only one secret is stored here: the master password of the encrypted vault.
The vault file stays the source of truth for saved remote passwords, so losing
the keychain entry never loses data; the user simply types the master password
again.

The backend is selected explicitly instead of through ``keyring`` entry
points, which keeps a frozen PyInstaller build deterministic:

* Windows: Credential Locker (``WinVaultKeyring``),
* macOS: Keychain (``keyring.backends.macOS``),
* Linux: Freedesktop Secret Service (GNOME Keyring, KWallet, ...).

Every failure is reported as :class:`SystemKeychainError`; the caller falls
back to asking for the master password.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import logging
import sys

from app.translation_manager import translation_manager

SERVICE_NAME = "QuickFile"
MASTER_PASSWORD_ACCOUNT = "vault-master-password"
SETTINGS_KEY = "remote_vault_use_system_keychain"
DEFAULT_USE_SYSTEM_KEYCHAIN = False


class SystemKeychainError(RuntimeError):
    """The system keychain cannot be used or returned an error."""


def _create_backend():
    """Imports the backend for this platform without entry-point discovery."""
    if sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring

        return WinVaultKeyring()
    if sys.platform == "darwin":
        from keyring.backends.macOS import Keyring

        return Keyring()
    from keyring.backends.SecretService import Keyring

    return Keyring()


class SystemKeychain:
    """Reads and writes the vault master password in the OS keychain.

    ``backend`` is injectable for tests and for hosts that already selected a
    keyring backend. It only needs ``get_password``, ``set_password`` and
    ``delete_password`` methods.
    """

    def __init__(self, backend=None):
        self._backend = backend
        self._resolved = backend is not None

    def _get_backend(self):
        if not self._resolved:
            self._resolved = True
            try:
                self._backend = _create_backend()
            except Exception as error:  # noqa: BLE001 - optional dependency
                self._backend = None
                logging.info("System keychain is unavailable: %s", error)
        if self._backend is None:
            raise SystemKeychainError(
                translation_manager.translate(
                    "SystemKeychain", "The system keychain is not available."
                )
            )
        return self._backend

    def _require_usable_backend(self):
        backend = self._get_backend()
        try:
            viable = bool(backend.viable)
        except Exception as error:  # noqa: BLE001 - backend probe failed
            raise SystemKeychainError(
                translation_manager.translate(
                    "SystemKeychain",
                    "The system keychain is not available: {error}",
                ).format(error=error)
            ) from error
        if not viable:
            raise SystemKeychainError(
                translation_manager.translate(
                    "SystemKeychain", "The system keychain is not available."
                )
            )
        return backend

    def available(self) -> bool:
        """Whether a usable backend exists; never raises."""
        try:
            self._require_usable_backend()
            return True
        except SystemKeychainError:
            return False

    def backend_label(self) -> str:
        """A short product name for the settings page."""
        try:
            backend = self._get_backend()
        except SystemKeychainError:
            return ""
        return str(
            getattr(backend, "name", type(backend).__name__)
        )

    def get_master_password(self) -> str | None:
        backend = self._require_usable_backend()
        try:
            value = backend.get_password(
                SERVICE_NAME, MASTER_PASSWORD_ACCOUNT
            )
        except Exception as error:  # noqa: BLE001 - backend specific errors
            raise SystemKeychainError(
                translation_manager.translate(
                    "SystemKeychain",
                    "Could not read the master password from the system "
                    "keychain: {error}",
                ).format(error=error)
            ) from error
        return value or None

    def set_master_password(self, master_password: str) -> None:
        backend = self._require_usable_backend()
        try:
            backend.set_password(
                SERVICE_NAME, MASTER_PASSWORD_ACCOUNT, master_password
            )
        except Exception as error:  # noqa: BLE001 - backend specific errors
            raise SystemKeychainError(
                translation_manager.translate(
                    "SystemKeychain",
                    "Could not save the master password in the system "
                    "keychain: {error}",
                ).format(error=error)
            ) from error

    def delete_master_password(self) -> bool:
        """Removes the stored master password; missing entries are not errors."""
        try:
            backend = self._require_usable_backend()
        except SystemKeychainError:
            return False
        try:
            backend.delete_password(SERVICE_NAME, MASTER_PASSWORD_ACCOUNT)
        except Exception as error:  # noqa: BLE001 - usually "not found"
            logging.info(
                "Could not remove the master password from the system "
                "keychain: %s",
                error,
            )
            return False
        return True


def use_system_keychain(settings_manager) -> bool:
    """Whether the user opted into storing the master password."""
    try:
        value = settings_manager.get_setting(
            SETTINGS_KEY, DEFAULT_USE_SYSTEM_KEYCHAIN
        )
    except Exception:  # noqa: BLE001 - a broken settings file must not block
        return DEFAULT_USE_SYSTEM_KEYCHAIN
    return bool(value)


class VaultKeychain:
    """Ties the keychain to the opt-in setting and hides its failures.

    The vault remains the source of truth for saved remote passwords. This
    class only caches the master password, so an unavailable or wiped keychain
    costs one more prompt and never any data.
    """

    def __init__(self, settings_manager, keychain=None):
        self._settings = settings_manager
        self._keychain = (
            keychain if keychain is not None else SystemKeychain()
        )

    @property
    def enabled(self) -> bool:
        return use_system_keychain(self._settings)

    def available(self) -> bool:
        return self._keychain.available()

    def backend_label(self) -> str:
        return self._keychain.backend_label()

    def remember(self, master_password: str) -> bool:
        """Stores the master password when the user opted in."""
        if not master_password or not self.enabled:
            return False
        try:
            self._keychain.set_master_password(master_password)
        except SystemKeychainError as error:
            logging.info(
                "Could not store the master password in the system keychain: %s",
                error,
            )
            return False
        return True

    def recall(self) -> str | None:
        """Returns the stored master password, or ``None``."""
        if not self.enabled:
            return None
        try:
            return self._keychain.get_master_password()
        except SystemKeychainError as error:
            logging.info(
                "Could not read the master password from the system keychain: %s",
                error,
            )
            return None

    def forget(self) -> bool:
        """Removes the stored master password; works even when disabled."""
        return self._keychain.delete_master_password()
