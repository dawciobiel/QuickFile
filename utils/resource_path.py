# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os
import sys

#: Resource families that may be overlaid by an installed update package.
#: Everything else under ``resources`` is shipped with the application only.
RESOURCE_FAMILIES = ("icons", "images", "sounds")


def default_resources_dir():
    """Return the directory for resource packages installed by the user."""
    return os.path.join(
        os.path.expanduser("~/.config/QuickFile"), "resources"
    )


def _overlay_parts(relative_path):
    """Return the family-relative path parts, or ``None`` when not overlaid."""
    relative_path = os.fspath(relative_path)
    if os.path.isabs(relative_path):
        return None

    parts = [
        part
        for part in relative_path.replace("\\", "/").split("/")
        if part not in ("", ".")
    ]
    if not parts or ".." in parts:
        return None
    if parts[0] == "resources":
        parts = parts[1:]
    if len(parts) < 2 or parts[0] not in RESOURCE_FAMILIES:
        return None
    return parts


def user_resource_path(relative_path):
    """Return an installed override for a bundled file, or ``None``.

    The overlay is per file: a package can ship only the icons it changes and
    the remaining files still come from the application.
    """
    parts = _overlay_parts(relative_path)
    if parts is None:
        return None

    candidate = os.path.join(default_resources_dir(), *parts)
    return candidate if os.path.isfile(candidate) else None


def get_resource_path(relative_path):
    """
    Return the absolute path of a usable resource.

    Resources live inside the ``resources`` package so that they are shipped
    with the wheel and found by PyInstaller. Historically they sat at the
    project root (``translations/``, ``themes/``, ``config/``, ``docs/about/``),
    so both layouts are accepted during the transition.

    Icons and images installed by an update package are looked up first, file
    by file. Other resource families ignore the user directory.

    Works for a source checkout (dev), a pip-installed package and PyInstaller.
    """
    override = user_resource_path(relative_path)
    if override is not None:
        return override

    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        # PyInstaller creates a temp folder and stores path in _MEIPASS
        # This is the case for --onefile mode.
        base_path = sys._MEIPASS
    elif getattr(sys, 'frozen', False):
        # In --onedir mode, the executable is in the root of the distribution directory.
        # Resources are in subdirectories relative to the executable.
        base_path = os.path.dirname(sys.executable)
    else:
        # Not frozen: the project root is the parent of the utils package.
        base_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

    bundled = os.path.join(base_path, "resources", relative_path)
    if os.path.exists(bundled):
        return bundled

    return os.path.join(base_path, relative_path)
