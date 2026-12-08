# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Windows long paths and file-name rules.

Win32 limits ordinary paths to ``MAX_PATH`` (260 characters). An absolute
path can opt out of that limit with the extended-length prefix ``\\\\?\\``
(``\\\\?\\UNC\\`` for network shares). QuickFile adds that prefix only at the
filesystem boundary: the displayed path and the file name stay unchanged, so
long paths work without truncating or renaming anything.

The prefix disables Win32 path normalisation, so paths are normalised here
first and relative paths are returned unchanged (they cannot be extended).

Windows also forbids a few names and characters that Linux accepts. The
helpers below reject those before a file-system call, which gives the user a
clear message instead of an ``OSError`` from deep inside a copy task.

Specification: ``docs/architecture/windows-paths.md``.
"""

from __future__ import annotations

import ntpath
import os
import platform
from typing import Optional

EXTENDED_PREFIX = "\\\\?\\"
EXTENDED_UNC_PREFIX = "\\\\?\\UNC\\"
DEVICE_PREFIX = "\\\\.\\"

MAX_COMPONENT_LENGTH = 255
INVALID_CHARACTERS = '<>:"/\\|?*'
RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        "COM1",
        "COM2",
        "COM3",
        "COM4",
        "COM5",
        "COM6",
        "COM7",
        "COM8",
        "COM9",
        "COM¹",
        "COM²",
        "COM³",
        "LPT1",
        "LPT2",
        "LPT3",
        "LPT4",
        "LPT5",
        "LPT6",
        "LPT7",
        "LPT8",
        "LPT9",
        "LPT¹",
        "LPT²",
        "LPT³",
    }
)

# Reasons returned in ``InvalidWindowsName.reason``. The UI translates each
# one, so the strings are stable identifiers rather than messages.
EMPTY = "empty"
RESERVED = "reserved"
INVALID_CHARACTER = "invalid_character"
CONTROL_CHARACTER = "control_character"
TRAILING_DOT_OR_SPACE = "trailing_dot_or_space"
TOO_LONG = "too_long"


class InvalidWindowsName(ValueError):
    """A name that Windows cannot store, with a stable ``reason``."""

    def __init__(self, name: str, reason: str):
        self.name = name
        self.reason = reason
        super().__init__(f"{reason}: {name!r}")


def is_windows(system: Optional[str] = None) -> bool:
    """Return whether ``system`` (or the current platform) is Windows."""
    return (system or platform.system()).lower() in {"windows", "win32"}


def extended_path(path, *, system: Optional[str] = None):
    """Return ``path`` in a form that supports long paths on Windows.

    Non-Windows systems, empty values, relative paths and paths that already
    use an extended or device prefix are returned unchanged. ``pathlib.Path``
    values are converted with ``os.fspath``.
    """
    if not path or not is_windows(system):
        return path

    value = os.fspath(path)
    if not isinstance(value, str):
        return path
    if value.startswith(EXTENDED_PREFIX) or value.startswith(DEVICE_PREFIX):
        return value

    normalized = ntpath.normpath(value)
    if normalized.startswith("\\\\"):
        return EXTENDED_UNC_PREFIX + normalized[2:]

    drive, _tail = ntpath.splitdrive(normalized)
    if ntpath.isabs(normalized) and drive:
        return EXTENDED_PREFIX + normalized

    # Relative and drive-relative paths cannot use the extended prefix.
    return value


def display_path(path):
    """Return the user-facing form of a path, without an extended prefix."""
    if not isinstance(path, str):
        return path
    if path.startswith(EXTENDED_UNC_PREFIX):
        return "\\\\" + path[len(EXTENDED_UNC_PREFIX):]
    if path.startswith(EXTENDED_PREFIX):
        return path[len(EXTENDED_PREFIX):]
    return path


def validate_component(name: str, *, system: Optional[str] = None) -> None:
    """Raise :class:`InvalidWindowsName` when Windows rejects ``name``.

    The check runs only on Windows, so Linux and macOS keep allowing names
    such as ``report:2025`` or ``what?`` that their filesystems accept.
    """
    if not is_windows(system):
        return
    if not isinstance(name, str):
        raise InvalidWindowsName(str(name), INVALID_CHARACTER)
    if not name:
        raise InvalidWindowsName(name, EMPTY)
    if name in {".", ".."}:
        raise InvalidWindowsName(name, RESERVED)
    if any(ord(character) < 32 for character in name):
        raise InvalidWindowsName(name, CONTROL_CHARACTER)
    if any(character in INVALID_CHARACTERS for character in name):
        raise InvalidWindowsName(name, INVALID_CHARACTER)
    if name[-1] in " .":
        raise InvalidWindowsName(name, TRAILING_DOT_OR_SPACE)
    stem = name.split(".")[0].rstrip(" .").upper()
    if stem in RESERVED_NAMES:
        raise InvalidWindowsName(name, RESERVED)
    if utf16_length(name) > MAX_COMPONENT_LENGTH:
        raise InvalidWindowsName(name, TOO_LONG)


def utf16_length(value: str) -> int:
    """Return the length Windows sees, counted in UTF-16 code units."""
    return len(value.encode("utf-16-le")) // 2
