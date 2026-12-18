# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""QuickFile-owned FTPS certificate trust store.

FTPS connections first validate the server certificate with the system trust
store and host name. A certificate that cannot be validated is only accepted
after the user confirms its SHA-256 fingerprint in a dialog. Confirmed
certificates are kept in ``~/.config/QuickFile/known_certificates`` and are
written atomically with owner-only permissions.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import tempfile
from dataclasses import dataclass

from app.translation_manager import translation_manager


class KnownCertificatesError(RuntimeError):
    """The QuickFile trusted-certificates file cannot be read or written."""


@dataclass(frozen=True)
class KnownCertificate:
    """One trusted FTPS certificate entry."""

    host: str
    fingerprint: str


def quickfile_known_certificates_path() -> str:
    """Returns the QuickFile-owned trusted-certificates file path."""
    return os.path.join(
        os.path.expanduser("~"),
        ".config",
        "QuickFile",
        "known_certificates",
    )


def certificate_host_name(host: str, port: int) -> str:
    """Returns the trust-store name for an FTPS host and port."""
    try:
        numeric_port = int(port)
    except (TypeError, ValueError):
        numeric_port = 21
    name = str(host)
    if ":" in name and not name.startswith("["):
        name = f"[{name}]"
    if numeric_port == 21:
        return name
    return f"{name}:{numeric_port}"


def certificate_fingerprint(certificate: bytes) -> str:
    """Returns the OpenSSH-style SHA-256 fingerprint of a DER certificate."""
    if not certificate:
        return ""
    digest = base64.b64encode(hashlib.sha256(certificate).digest()).decode(
        "ascii"
    )
    return f"SHA256:{digest.rstrip('=')}"


def _parse_known_certificate_line(line: str) -> KnownCertificate | None:
    """Parses one trusted-certificate line, or returns ``None``."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    fields = stripped.split()
    if len(fields) != 2:
        return None
    host, fingerprint = fields
    if not host or not fingerprint.startswith("SHA256:"):
        return None
    return KnownCertificate(host=host, fingerprint=fingerprint)


def _read_trusted_certificates(path: str) -> list[KnownCertificate]:
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except (OSError, UnicodeError) as error:
        raise KnownCertificatesError(
            translation_manager.translate(
                "RemoteKnownCertificates",
                "Could not read the trusted certificates file: {error}",
            ).format(error=error)
        ) from error

    entries = []
    for line in lines:
        entry = _parse_known_certificate_line(line)
        if entry is not None:
            entries.append(entry)
        elif line.strip() and not line.lstrip().startswith("#"):
            logging.debug("Ignoring an invalid trusted-certificate line.")
    return entries


def list_trusted_certificates(
    path: str | None = None,
) -> list[KnownCertificate]:
    """Lists trusted FTPS certificates from the QuickFile file."""
    return _read_trusted_certificates(
        path or quickfile_known_certificates_path()
    )


def trusted_certificate(
    host: str, path: str | None = None
) -> str | None:
    """Returns the trusted fingerprint for ``host``, if any."""
    for entry in list_trusted_certificates(path):
        if entry.host == host:
            return entry.fingerprint
    return None


def _atomic_write(path: str, content: bytes) -> None:
    """Writes ``path`` atomically with ``0600`` permissions."""
    directory = os.path.dirname(path) or "."
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        handle, temporary = tempfile.mkstemp(
            prefix=".known_certificates.", dir=directory
        )
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    except Exception as error:
        raise KnownCertificatesError(
            translation_manager.translate(
                "RemoteKnownCertificates",
                "Could not write the trusted certificates file: {error}",
            ).format(error=error)
        ) from error


def save_trusted_certificate(
    host: str, fingerprint: str, path: str | None = None
) -> None:
    """Adds or replaces a trusted certificate and writes the file atomically."""
    target = path or quickfile_known_certificates_path()
    entries = _read_trusted_certificates(target)
    replaced = False
    updated = []
    for entry in entries:
        if entry.host == host:
            if not replaced:
                updated.append(KnownCertificate(host, fingerprint))
                replaced = True
            continue
        updated.append(entry)
    if not replaced:
        updated.append(KnownCertificate(host, fingerprint))

    content = "".join(
        f"{entry.host} {entry.fingerprint}\n" for entry in updated
    )
    _atomic_write(target, content.encode("utf-8"))


def remove_trusted_certificate(
    certificate: KnownCertificate, path: str | None = None
) -> bool:
    """Removes a trusted certificate; returns whether an entry was removed."""
    target = path or quickfile_known_certificates_path()
    entries = _read_trusted_certificates(target)
    remaining = [
        entry
        for entry in entries
        if not (
            entry.host == certificate.host
            and entry.fingerprint == certificate.fingerprint
        )
    ]
    if len(remaining) == len(entries):
        return False
    content = "".join(
        f"{entry.host} {entry.fingerprint}\n" for entry in remaining
    )
    _atomic_write(target, content.encode("utf-8"))
    return True
