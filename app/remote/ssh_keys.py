# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Loading private SSH keys for SFTP connections.

The key file path is saved in the connection profile, but a passphrase is
never stored there. It lives only in the provider object for the session or
in the encrypted password vault. Loading is split into explicit errors so the
host can ask for a passphrase only when the key actually needs one, while a
missing or damaged key is reported as a configuration error.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import os

import paramiko

from app.translation_manager import translation_manager


class PrivateKeyError(RuntimeError):
    """A private key file cannot be read or is not a usable SSH key."""


class PrivateKeyPassphraseRequired(PrivateKeyError):
    """The private key is encrypted and no passphrase was supplied."""


class PrivateKeyPassphraseError(PrivateKeyError):
    """The private key could not be decrypted with the supplied passphrase."""


def _key_path(path: str) -> str:
    return os.path.expanduser(str(path or "").strip())


def _passphrase_is_missing(error: TypeError) -> bool:
    message = str(error).lower()
    return "password" in message or "passphrase" in message


def load_private_key(path: str, passphrase: str = ""):
    """Loads an unencrypted or passphrase-protected SSH private key."""
    key_path = _key_path(path)
    if not key_path or not os.path.isfile(key_path):
        raise PrivateKeyError(
            translation_manager.translate(
                "RemoteSshKeys",
                "Private key file not found: '{path}'.",
            ).format(path=key_path or path)
        )

    try:
        return paramiko.PKey.from_path(key_path)
    except TypeError as error:
        if not _passphrase_is_missing(error):
            raise PrivateKeyError(
                translation_manager.translate(
                    "RemoteSshKeys",
                    "Could not load private key '{path}': {error}",
                ).format(path=key_path, error=error)
            ) from error
    except OSError as error:
        raise PrivateKeyError(
            translation_manager.translate(
                "RemoteSshKeys",
                "Could not read private key '{path}': {error}",
            ).format(path=key_path, error=error)
        ) from error
    except Exception as error:
        raise PrivateKeyError(
            translation_manager.translate(
                "RemoteSshKeys",
                "Could not load private key '{path}': {error}",
            ).format(path=key_path, error=error)
        ) from error

    if not passphrase:
        raise PrivateKeyPassphraseRequired(
            translation_manager.translate(
                "RemoteSshKeys",
                "The private key '{path}' requires a passphrase.",
            ).format(path=key_path)
        )

    try:
        return paramiko.PKey.from_path(
            key_path, passphrase=passphrase.encode("utf-8")
        )
    except (TypeError, ValueError) as error:
        raise PrivateKeyPassphraseError(
            translation_manager.translate(
                "RemoteSshKeys",
                "Could not decrypt private key '{path}': {error}",
            ).format(path=key_path, error=error)
        ) from error
    except OSError as error:
        raise PrivateKeyError(
            translation_manager.translate(
                "RemoteSshKeys",
                "Could not read private key '{path}': {error}",
            ).format(path=key_path, error=error)
        ) from error
    except Exception as error:
        raise PrivateKeyError(
            translation_manager.translate(
                "RemoteSshKeys",
                "Could not load private key '{path}': {error}",
            ).format(path=key_path, error=error)
        ) from error


def private_key_needs_passphrase(path: str) -> bool:
    """Returns whether ``path`` holds an encrypted private key.

    Missing or invalid key files return ``False`` here; the provider reports
    the actual problem with a clear error when the connection is opened.
    """
    try:
        load_private_key(path, "")
    except PrivateKeyPassphraseRequired:
        return True
    except PrivateKeyError:
        return False
    return False
