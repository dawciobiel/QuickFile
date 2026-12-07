# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Names the binary release archives published by QuickFile.

The release workflow and the application update dialog must agree on the
archive name. Both use these helpers, so a downloaded archive is always the
one the builder published.

Specification: ``BUILDING.md`` and ``docs/architecture/update-check.md``.
"""

import platform
from typing import Optional

ARCHIVE_PREFIX = "QuickFile"

_SYSTEM_NAMES = {
    "darwin": "macos",
    "linux": "linux",
    "win32": "windows",
    "windows": "windows",
}
_MACHINE_NAMES = {
    "amd64": "x86_64",
    "arm64": "aarch64",
    "i686": "i686",
    "x64": "x86_64",
    "x86_64": "x86_64",
    "aarch64": "aarch64",
}


def normalize_system(system: str) -> str:
    """Return a short, stable platform name for file names."""
    value = system.strip().lower()
    return _SYSTEM_NAMES.get(value, value)


def normalize_machine(machine: str) -> str:
    """Return a normalised CPU name for file names."""
    value = machine.strip().lower()
    return _MACHINE_NAMES.get(value, value)


def archive_extension(system: str) -> str:
    """Return the archive format used by ``system``."""
    return ".zip" if normalize_system(system) == "windows" else ".tar.gz"


def archive_name(
    version: str,
    system: Optional[str] = None,
    machine: Optional[str] = None,
) -> str:
    """Return the release asset name for a binary build."""
    system = normalize_system(system or platform.system())
    machine = normalize_machine(machine or platform.machine())
    return (
        f"{ARCHIVE_PREFIX}-{version}-{system}-{machine}"
        f"{archive_extension(system)}"
    )
