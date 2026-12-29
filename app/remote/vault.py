# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Encrypted storage for saved remote connection passwords.

The vault uses envelope encryption. A random 256-bit data key (DEK) encrypts
the JSON payload with AES-256-GCM, and the DEK is wrapped with a key derived
from the master password with scrypt. The header (version, KDF parameters and
salt) is authenticated as associated data, so tampering with it breaks the
authentication tag instead of silently weakening the derivation.

Nothing here ever logs a password, a master password or key material. The file
is written atomically with mode ``0600`` and profiles in ``settings.json``
continue to hold only the address and user name.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import secrets
import tempfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from app.translation_manager import translation_manager

VAULT_VERSION = 1
KDF_NAME = "scrypt"
DEFAULT_SCRYPT_N = 2**15
DEFAULT_SCRYPT_R = 8
DEFAULT_SCRYPT_P = 1
KEY_BYTES = 32
SALT_BYTES = 16
NONCE_BYTES = 12
MAX_VAULT_BYTES = 1024 * 1024

# Scrypt parameters are stored in the header so they can be raised later
# without breaking existing vaults. These limits reject hostile files that
# would otherwise ask for gigabytes of memory during derivation.
MIN_SCRYPT_N = 2**12
MAX_SCRYPT_N = 2**22
MAX_SCRYPT_R = 32
MAX_SCRYPT_P = 16


class RemoteVaultError(RuntimeError):
    """The vault is missing, locked, damaged or cannot be written."""


class RemoteVaultLocked(RemoteVaultError):
    """A saved password was requested before the vault was unlocked."""


def default_vault_path() -> str:
    return os.path.join(
        os.path.expanduser("~"), ".config", "QuickFile", "secrets.vault"
    )


def _encode(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def _decode(value) -> bytes:
    if not isinstance(value, str):
        raise RemoteVaultError(
            translation_manager.translate(
                "RemoteVault", "The password vault is damaged."
            )
        )
    try:
        return base64.b64decode(value, validate=True)
    except Exception as error:
        raise RemoteVaultError(
            translation_manager.translate(
                "RemoteVault", "The password vault is damaged."
            )
        ) from error


def _profile_key(protocol: str, profile_name: str) -> str:
    return f"{str(protocol).strip().lower()}:{str(profile_name).strip().casefold()}"


def _plugin_secret_key(plugin_id: str, name: str) -> str:
    return f"{str(plugin_id).strip()}/{str(name).strip()}"


class RemotePasswordVault:
    """Reads and writes the encrypted password vault."""

    def __init__(self, path: str | None = None):
        self._path = path or default_vault_path()
        self._key: bytearray | None = None
        self._header: dict | None = None
        self._payload: dict | None = None

    @property
    def path(self) -> str:
        return self._path

    def exists(self) -> bool:
        return os.path.isfile(self._path)

    @property
    def is_unlocked(self) -> bool:
        return self._key is not None

    def create(self, master_password: str) -> None:
        """Creates a new empty vault; refuses to overwrite an existing one."""
        if self.exists():
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "The password vault already exists."
                )
            )
        if not master_password:
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "The master password cannot be empty."
                )
            )
        key = bytearray(secrets.token_bytes(KEY_BYTES))
        header = self._new_header(bytes(key), master_password)
        payload = {"profiles": {}, "plugin_secrets": {}}
        self._key = key
        self._header = header
        self._payload = payload
        self._write(header, payload)

    def unlock(self, master_password: str) -> None:
        """Derives the wrapping key and decrypts the vault payload."""
        if not self.exists():
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "No password vault has been created yet."
                )
            )
        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                envelope = json.load(handle)
        except (OSError, ValueError) as error:
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "Could not read the password vault: {error}"
                ).format(error=error)
            ) from error

        if not isinstance(envelope, dict):
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "The password vault is damaged."
                )
            )
        header = self._parse_header(envelope)
        salt = _decode(header["salt"])
        wrap_nonce = _decode(header["wrap_nonce"])
        wrapped_key = _decode(header["wrapped_key"])
        nonce = _decode(envelope.get("nonce"))
        ciphertext = _decode(envelope.get("ciphertext"))
        if len(wrap_nonce) != NONCE_BYTES or len(nonce) != NONCE_BYTES:
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "The password vault is damaged."
                )
            )

        try:
            wrapping_key = self._derive_key(master_password, salt, header)
            data_key = AESGCM(wrapping_key).decrypt(
                wrap_nonce, wrapped_key, self._aad(header)
            )
            plaintext = AESGCM(data_key).decrypt(
                nonce, ciphertext, self._aad(header)
            )
        except InvalidTag as error:
            self._key = None
            self._header = None
            self._payload = None
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault",
                    "The master password is incorrect or the vault is damaged.",
                )
            ) from error

        if len(data_key) != KEY_BYTES:
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "The password vault is damaged."
                )
            )
        try:
            payload = json.loads(plaintext.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "The password vault is damaged."
                )
            ) from error
        profiles = payload.get("profiles") if isinstance(payload, dict) else None
        plugin_secrets = (
            payload.get("plugin_secrets", {}) if isinstance(payload, dict) else None
        )
        if (
            not isinstance(profiles, dict)
            or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in profiles.items()
            )
            or not isinstance(plugin_secrets, dict)
            or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in plugin_secrets.items()
            )
        ):
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "The password vault is damaged."
                )
            )
        payload["plugin_secrets"] = dict(plugin_secrets)

        self._key = bytearray(data_key)
        self._header = header
        self._payload = payload

    def lock(self) -> None:
        """Drops the data key and the decrypted payload from memory."""
        if isinstance(self._key, bytearray):
            self._key[:] = b"\x00" * len(self._key)
        self._key = None
        self._header = None
        self._payload = None

    def _require_unlocked(self) -> dict:
        if self._key is None or self._header is None or self._payload is None:
            raise RemoteVaultLocked(
                translation_manager.translate(
                    "RemoteVault", "The password vault is locked."
                )
            )
        return self._payload["profiles"]

    def _require_plugin_secrets(self) -> dict:
        if self._key is None or self._header is None or self._payload is None:
            raise RemoteVaultLocked(
                translation_manager.translate(
                    "RemoteVault", "The password vault is locked."
                )
            )
        return self._payload["plugin_secrets"]

    def get(self, protocol: str, profile_name: str) -> str | None:
        profiles = self._require_unlocked()
        return profiles.get(_profile_key(protocol, profile_name))

    def list_entries(self) -> list[tuple[str, str]]:
        """Returns ``(protocol, profile name)`` pairs without their secrets."""
        profiles = self._require_unlocked()
        entries = []
        for key in sorted(profiles):
            protocol, separator, profile_name = key.partition(":")
            if separator and protocol and profile_name:
                entries.append((protocol, profile_name))
        return entries

    def set(self, protocol: str, profile_name: str, password: str) -> None:
        profiles = self._require_unlocked()
        profiles[_profile_key(protocol, profile_name)] = password
        self._save_payload()

    def delete(self, protocol: str, profile_name: str) -> bool:
        profiles = self._require_unlocked()
        if profiles.pop(_profile_key(protocol, profile_name), None) is None:
            return False
        self._save_payload()
        return True

    def get_plugin_secret(self, plugin_id: str, name: str) -> str | None:
        secrets = self._require_plugin_secrets()
        return secrets.get(_plugin_secret_key(plugin_id, name))

    def set_plugin_secret(self, plugin_id: str, name: str, value: str) -> None:
        secrets = self._require_plugin_secrets()
        secrets[_plugin_secret_key(plugin_id, name)] = value
        self._save_payload()

    def delete_plugin_secret(self, plugin_id: str, name: str) -> bool:
        secrets = self._require_plugin_secrets()
        if secrets.pop(_plugin_secret_key(plugin_id, name), None) is None:
            return False
        self._save_payload()
        return True

    def clear(self) -> None:
        """Removes every stored password but keeps the vault file."""
        profiles = self._require_unlocked()
        secrets = self._require_plugin_secrets()
        profiles.clear()
        secrets.clear()
        self._save_payload()

    def change_master_password(self, new_master_password: str) -> None:
        """Rewraps the existing data key with a key derived from the new password."""
        if not new_master_password:
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "The master password cannot be empty."
                )
            )
        self._require_unlocked()
        header = self._new_header(bytes(self._key), new_master_password)
        self._header = header
        self._write(header, self._payload)

    def destroy(self) -> None:
        """Locks the vault and deletes its file; no recovery is possible."""
        self.lock()
        try:
            os.remove(self._path)
        except FileNotFoundError:
            pass
        except OSError as error:
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "Could not delete the password vault: {error}"
                ).format(error=error)
            ) from error

    def _new_header(self, data_key: bytes, master_password: str) -> dict:
        salt = secrets.token_bytes(SALT_BYTES)
        wrap_nonce = secrets.token_bytes(NONCE_BYTES)
        header = {
            "version": VAULT_VERSION,
            "kdf": KDF_NAME,
            "n": DEFAULT_SCRYPT_N,
            "r": DEFAULT_SCRYPT_R,
            "p": DEFAULT_SCRYPT_P,
            "salt": _encode(salt),
        }
        wrapping_key = self._derive_key(master_password, salt, header)
        wrapped_key = AESGCM(wrapping_key).encrypt(
            wrap_nonce, data_key, self._aad(header)
        )
        header["wrap_nonce"] = _encode(wrap_nonce)
        header["wrapped_key"] = _encode(wrapped_key)
        return header

    @staticmethod
    def _derive_key(master_password: str, salt: bytes, header: dict) -> bytes:
        try:
            return Scrypt(
                salt=salt,
                length=KEY_BYTES,
                n=header["n"],
                r=header["r"],
                p=header["p"],
            ).derive(master_password.encode("utf-8"))
        except (ValueError, MemoryError) as error:
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "The password vault is damaged."
                )
            ) from error

    @staticmethod
    def _aad(header: dict) -> bytes:
        material = {
            key: header[key]
            for key in ("version", "kdf", "n", "r", "p", "salt")
        }
        return json.dumps(
            material, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")

    def _parse_header(self, envelope: dict) -> dict:
        damaged = RemoteVaultError(
            translation_manager.translate(
                "RemoteVault", "The password vault is damaged."
            )
        )
        if envelope.get("version") != VAULT_VERSION:
            raise damaged
        if envelope.get("kdf") != KDF_NAME:
            raise damaged
        n = envelope.get("n")
        r = envelope.get("r")
        p = envelope.get("p")
        if not all(isinstance(value, int) and not isinstance(value, bool)
                   for value in (n, r, p)):
            raise damaged
        if (
            n < MIN_SCRYPT_N
            or n > MAX_SCRYPT_N
            or n & (n - 1) != 0
            or not 1 <= r <= MAX_SCRYPT_R
            or not 1 <= p <= MAX_SCRYPT_P
        ):
            raise damaged
        salt = _decode(envelope.get("salt"))
        if len(salt) != SALT_BYTES:
            raise damaged
        header = {
            "version": VAULT_VERSION,
            "kdf": KDF_NAME,
            "n": n,
            "r": r,
            "p": p,
            "salt": envelope["salt"],
            "wrap_nonce": envelope.get("wrap_nonce"),
            "wrapped_key": envelope.get("wrapped_key"),
        }
        return header

    def _save_payload(self) -> None:
        nonce = secrets.token_bytes(NONCE_BYTES)
        plaintext = json.dumps(
            self._payload, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        ciphertext = AESGCM(self._key).encrypt(
            nonce, plaintext, self._aad(self._header)
        )
        self._write(self._header, self._payload, nonce, ciphertext)

    def _write(
        self,
        header: dict,
        payload: dict,
        nonce: bytes | None = None,
        ciphertext: bytes | None = None,
    ) -> None:
        if nonce is None or ciphertext is None:
            nonce = secrets.token_bytes(NONCE_BYTES)
            plaintext = json.dumps(
                payload, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
            ciphertext = AESGCM(self._key).encrypt(
                nonce, plaintext, self._aad(header)
            )
        envelope = dict(header)
        envelope["nonce"] = _encode(nonce)
        envelope["ciphertext"] = _encode(ciphertext)

        directory = os.path.dirname(self._path) or "."
        temp_path = None
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
            descriptor, temp_path = tempfile.mkstemp(
                prefix=".secrets-", suffix=".tmp", dir=directory
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(envelope, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, self._path)
            temp_path = None
            os.chmod(self._path, 0o600)
        except OSError as error:
            logging.error("Could not write the password vault: %s", error)
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "Could not write the password vault: {error}"
                ).format(error=error)
            ) from error
        finally:
            if temp_path is not None:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
