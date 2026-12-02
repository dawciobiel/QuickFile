# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Pick and tint a file-list icon from the type group of an entry."""

import fnmatch
import json
import os

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QFileIconProvider

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG_PATH = os.path.join(PLUGIN_DIR, "file_type_groups.json")
DEFAULT_ICONS_DIR = os.path.join(PLUGIN_DIR, "icons")
DEFAULT_ICON_COLOR = "#808080"
ICON_SIZES = (16, 24, 32)


class FileTypeIconProvider:
    """Map a file name to a group icon and paint it with the theme colour."""

    def __init__(
        self,
        config_path=None,
        icons_dir=None,
        icon_color=DEFAULT_ICON_COLOR,
    ):
        self.config_path = config_path or DEFAULT_CONFIG_PATH
        self.icons_dir = icons_dir or DEFAULT_ICONS_DIR
        self.icon_color = icon_color or DEFAULT_ICON_COLOR
        self._groups = []
        self._folder_group = "folder"
        self._default_group = "other"
        self._icon_names = {}
        self._cache = {}
        self._fallback = QFileIconProvider()
        self._load_config()

    @property
    def icon_names(self):
        return dict(self._icon_names)

    def _load_config(self):
        with open(self.config_path, encoding="utf-8") as handle:
            catalog = json.load(handle)

        self._groups = catalog.get("groups", [])

        folder = catalog.get("folder", {})
        self._folder_group = folder.get("name", "folder")
        self._icon_names[self._folder_group] = folder.get("icon", "folder")

        default = catalog.get("default", {})
        self._default_group = default.get("name", "other")
        self._icon_names[self._default_group] = default.get("icon", "other")

        for group in self._groups:
            self._icon_names[group["name"]] = group.get("icon", "file")

    def set_color(self, color):
        """Use ``color`` for the next rendered icons and drop the cache."""
        color = color or DEFAULT_ICON_COLOR
        if color == self.icon_color:
            return
        self.icon_color = color
        self._cache.clear()

    def group_for(self, file_name, is_dir=False):
        """Return the type group for ``file_name``."""
        if is_dir:
            return self._folder_group

        lower_name = (file_name or "").lower()
        extension = lower_name.rsplit(".", 1)[-1] if "." in lower_name else ""

        for group in self._groups:
            extensions = {
                value.lower() for value in group.get("extensions", [])
            }
            names = {value.lower() for value in group.get("names", [])}
            patterns = group.get("patterns", [])

            if lower_name in names:
                return group["name"]

            pattern_matches = any(
                fnmatch.fnmatchcase(lower_name, pattern.lower())
                for pattern in patterns
            )
            if patterns:
                if pattern_matches and (
                    not extensions or extension in extensions
                ):
                    return group["name"]
                continue

            if extension and extension in extensions:
                return group["name"]

        return self._default_group

    def icon_for(self, file_name, is_dir=False):
        """Return the tinted icon for ``file_name``."""
        return self.icon_for_group(self.group_for(file_name, is_dir))

    def icon_for_group(self, group):
        """Return the tinted icon for ``group``."""
        icon_name = self._icon_names.get(
            group, self._icon_names.get(self._default_group, "other")
        )
        is_folder = group == self._folder_group
        cache_key = (icon_name, self.icon_color, is_folder)
        if cache_key not in self._cache:
            self._cache[cache_key] = self._render_icon(icon_name, is_folder)
        return self._cache[cache_key]

    def _render_icon(self, icon_name, is_folder):
        path = os.path.join(self.icons_dir, f"{icon_name}.svg")
        if not os.path.isfile(path):
            return self._fallback_icon(is_folder)

        renderer = QSvgRenderer(path)
        if not renderer.isValid():
            return self._fallback_icon(is_folder)

        icon = QIcon()
        for size in ICON_SIZES:
            pixmap = QPixmap(size, size)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
            icon.addPixmap(self._tint(pixmap))
        return icon

    def _tint(self, pixmap):
        tinted = QPixmap(pixmap.size())
        tinted.fill(Qt.GlobalColor.transparent)
        painter = QPainter(tinted)
        painter.drawPixmap(0, 0, pixmap)
        painter.setCompositionMode(
            QPainter.CompositionMode.CompositionMode_SourceIn
        )
        painter.fillRect(tinted.rect(), QColor(self.icon_color))
        painter.end()
        return tinted

    def _fallback_icon(self, is_folder):
        icon_type = (
            QFileIconProvider.IconType.Folder
            if is_folder
            else QFileIconProvider.IconType.File
        )
        return self._fallback.icon(icon_type)
