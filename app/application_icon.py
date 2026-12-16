# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Resolve and apply the application icon selected in Settings.

The selection is stored in ``settings.json`` under ``app_icon``. Bundled
choices use their ``resources/icons/...`` path; a user-chosen image is stored
as an absolute path. A missing or unreadable selection falls back to
``resources/icons/app_icon.ico`` so a broken setting never prevents startup.

Specification: ``docs/architecture/resources.md``.
"""

import logging
import os

from utils.resource_path import get_resource_path

DEFAULT_APP_ICON = "resources/icons/app_icon.ico"

BUNDLED_APP_ICONS = (
    DEFAULT_APP_ICON,
    "resources/icons/app_icon_blue.ico",
    "resources/icons/app_icon_green.ico",
    "resources/icons/app_icon_red.ico",
    "resources/icons/app_icon_yellow.ico",
    "resources/icons/app_icon_3d_blue.jpg",
    "resources/icons/app_icon_3d_blue.png",
    "resources/icons/app_icon_3d_blue_transparent.jpg",
    "resources/icons/app_icon_3d_blue_transparent.png",
    "resources/icons/app_icon_3d_qf_blue.jpg",
    "resources/icons/app_icon_3d_qf_blue.png",
)


def bundled_app_icons():
    """Return the bundled application icon choices in display order."""
    return BUNDLED_APP_ICONS


def is_bundled_app_icon(value):
    """Whether ``value`` names one of the bundled application icons."""
    return value in BUNDLED_APP_ICONS


def resolve_app_icon_path(value):
    """Return a usable file path for the saved application icon setting.

    Bundled paths go through ``get_resource_path`` so an installed icon
    package can override a bundled file. Custom paths must be absolute and
    exist. Anything else falls back to the default icon.
    """
    if not isinstance(value, str) or not value.strip():
        return get_resource_path(DEFAULT_APP_ICON)

    value = value.strip()
    if value in BUNDLED_APP_ICONS:
        candidate = get_resource_path(value)
    else:
        candidate = os.path.expanduser(value)
        if not os.path.isabs(candidate):
            return get_resource_path(DEFAULT_APP_ICON)

    if os.path.isfile(candidate):
        return candidate
    return get_resource_path(DEFAULT_APP_ICON)


def is_valid_app_icon_file(path):
    """Whether Qt can load ``path`` as an icon image."""
    if not isinstance(path, str) or not os.path.isfile(path):
        return False
    from PyQt6.QtGui import QIcon

    return not QIcon(path).isNull()


def load_app_icon(value):
    """Build the QIcon for the saved setting, falling back to the default."""
    from PyQt6.QtGui import QIcon

    path = resolve_app_icon_path(value)
    icon = QIcon(path)
    if icon.isNull():
        default_path = get_resource_path(DEFAULT_APP_ICON)
        if os.path.abspath(path) != os.path.abspath(default_path):
            logging.warning(
                "Could not load application icon %s; using the default.",
                path,
            )
            icon = QIcon(default_path)
    return icon


def apply_app_icon(value, window=None):
    """Apply the saved icon to the application and, optionally, a window."""
    icon = load_app_icon(value)
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is not None:
        app.setWindowIcon(icon)
    if window is not None:
        window.setWindowIcon(icon)
    return icon
