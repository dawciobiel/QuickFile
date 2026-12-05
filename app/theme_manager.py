# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import json
import logging
import os
import re

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

from app.theme_installer import default_themes_dir, read_theme_versions
from utils.resource_path import get_resource_path


class ThemeManager(QObject):
    theme_changed = pyqtSignal(str)

    def __init__(self, settings_manager, user_themes_dir=None):
        super().__init__()
        self.settings_manager = settings_manager
        self.bundled_themes_dir = get_resource_path("themes")
        self.user_themes_dir = (
            user_themes_dir
            if user_themes_dir is not None
            else default_themes_dir()
        )
        self.themes = self._discover_themes()
        self.current_theme_name = None
        self.current_theme_data = {}

    def _discover_themes(self):
        names = set(self._theme_names(self.bundled_themes_dir))
        names.update(self._theme_names(self.user_themes_dir))
        themes = sorted(names)
        logging.info(f"Discovered themes: {themes}")
        return themes

    @staticmethod
    def _theme_names(directory):
        if not os.path.isdir(directory):
            return []
        return [
            item
            for item in os.listdir(directory)
            if os.path.isdir(os.path.join(directory, item))
        ]

    def get_themes(self):
        return self.themes

    def refresh(self):
        """Rediscover themes after an install or an update."""
        self.themes = self._discover_themes()
        return self.themes

    def get_theme_versions(self):
        """Return the effective version of every theme.

        The user directory is read second so an installed copy wins over the
        bundled theme with the same id.
        """
        versions = read_theme_versions(self.bundled_themes_dir)
        versions.update(read_theme_versions(self.user_themes_dir))
        return versions

    def get_current_theme_data(self):
        return self.current_theme_data

    def _theme_path(self, theme_name):
        user_path = os.path.join(self.user_themes_dir, theme_name)
        if os.path.isdir(user_path):
            return user_path
        return os.path.join(self.bundled_themes_dir, theme_name)

    def get_theme_path(self):
        if self.current_theme_name:
            return self._theme_path(self.current_theme_name)
        return None

    def apply_theme(self, theme_name):
        if theme_name not in self.themes:
            logging.warning(f"Theme '{theme_name}' not found.")
            return

        theme_path = self._theme_path(theme_name)
        self.current_theme_name = theme_name
        
        # Load palette
        palette_data = {}
        palette_path = os.path.join(theme_path, "palette.json")
        if not os.path.exists(palette_path):
            logging.warning(f"palette.json not found for theme '{theme_name}'.")
        else:
            with open(palette_path, 'r') as f:
                palette_data = json.load(f)
        
        self.current_theme_data = palette_data.copy()

        # Load file styles, ensuring keys always exist
        file_styles_path = os.path.join(theme_path, "file_styles.json")
        if os.path.exists(file_styles_path):
            with open(file_styles_path, 'r') as f:
                file_styles = json.load(f)
                self.current_theme_data['file_styles'] = file_styles.get('file_styles', {})
                self.current_theme_data['special_types'] = file_styles.get('special_types', {})
        else:
            # Ensure keys exist even if file is missing
            self.current_theme_data['file_styles'] = {}
            self.current_theme_data['special_types'] = {}

        # Apply stylesheet
        stylesheet_path = os.path.join(theme_path, "style.qss")
        if not os.path.exists(stylesheet_path):
            logging.warning(f"style.qss not found for theme '{theme_name}'.")
        else:
            with open(stylesheet_path, 'r') as f:
                stylesheet = f.read()

            # Replace placeholders ONLY from the original palette data
            for key, value in palette_data.items():
                if isinstance(value, str):
                    stylesheet = stylesheet.replace(f"@@{key}@@", value)
            
            # Check for unreplaced placeholders
            unreplaced = set(re.findall(r'@@(\w+)@@', stylesheet))
            if unreplaced:
                logging.error(f"Theme '{theme_name}' has unreplaced placeholders: {unreplaced}")
            
            app = QApplication.instance()
            if app:
                app.setStyleSheet(stylesheet)

        logging.info(f"Applied theme: {theme_name}")
        self.theme_changed.emit(theme_name)
