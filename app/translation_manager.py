# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import json
import os
import locale
import logging
import re
from utils.resource_path import get_resource_path

VERSION_PATTERN = re.compile(r"^\d+(\.\d+)*$")


def default_translations_dir():
    """Return the directory for translation packages installed by the user."""
    return os.path.join(
        os.path.expanduser("~/.config/QuickFile"), "translations"
    )


class TranslationManager:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(TranslationManager, cls).__new__(cls)
            cls._instance._initialize()
        return cls._instance

    def _initialize(self):
        self.translations = {}
        self.settings_manager = None
        self.user_translations_dir = default_translations_dir()
        self.current_locale = self._determine_effective_locale()
        self._load_translations(self.current_locale)

    def reload(self):
        """Reload the effective locale and its installed package."""
        self.current_locale = self._determine_effective_locale()
        self._load_translations(self.current_locale)
        return self.translations

    def get_translation_versions(self):
        """Return the effective version of every available translation.

        A package installed in the user directory wins over the bundled
        version with the same id.
        """
        versions = self._bundled_translation_versions()
        # Imported here: the installer imports this module for its messages.
        from app.translation_installer import read_translation_versions

        versions.update(
            read_translation_versions(self.user_translations_dir)
        )
        return versions

    def _bundled_translation_versions(self):
        path = get_resource_path(
            os.path.join("translations", "metadata.json")
        )
        try:
            with open(path, encoding="utf-8") as handle:
                metadata = json.load(handle)
        except (OSError, json.JSONDecodeError) as error:
            logging.error(
                f"Cannot read bundled translation metadata {path}: {error}"
            )
            return {}
        if not isinstance(metadata, dict):
            logging.error(
                f"Bundled translation metadata {path} must contain an object."
            )
            return {}

        versions = {}
        for translation_id, info in metadata.items():
            if not isinstance(info, dict):
                continue
            version = info.get("version")
            if (
                isinstance(translation_id, str)
                and isinstance(version, str)
                and VERSION_PATTERN.match(version)
            ):
                versions[translation_id] = version
        return versions

    def _settings(self):
        """Return the settings manager, importing Qt only when it is available.

        Command-line helpers such as ``scripts/build_plugin_package.py`` import
        this module without PyQt6; they fall back to the system locale.
        """
        if self.settings_manager is None:
            from app.settings_manager import SettingsManager

            self.settings_manager = SettingsManager()
        return self.settings_manager

    def _determine_effective_locale(self):
        try:
            settings = self._settings()
        except ImportError:
            settings = None

        language_mode = (
            settings.get_setting("language_mode", "auto") if settings else "auto"
        )
        if language_mode == "manual":
            return settings.get_setting("manual_language", "en_US")
        else: # auto
            lang_code = None
            try:
                # Try locale.getlocale() first
                sys_locale_tuple = locale.getlocale()
                if sys_locale_tuple and sys_locale_tuple[0]:
                    lang_code = sys_locale_tuple[0]
                else:
                    # Fallback to environment variables if getlocale() doesn't return a specific language
                    for env_var in ['LANGUAGE', 'LC_ALL', 'LANG']:
                        if env_var in os.environ:
                            env_lang = os.environ[env_var]
                            # Take the first part if it's like "en_US.UTF-8"
                            lang_code = env_lang.split('.')[0]
                            break
            except Exception as e:
                logging.warning(f"Could not detect system locale using locale.getlocale() or environment variables: {e}")

            if lang_code:
                # Ensure consistent format (e.g., en_US instead of en-US or en_US.UTF-8)
                return lang_code.replace('-', '_').split('.')[0]
            
            logging.warning("Could not determine system locale, defaulting to en_US.")
            return "en_US"

    def _load_translations(self, lang_code):
        self.translations = {}  # Clear existing translations

        base_lang = lang_code.split('_')[0]
        candidates = [lang_code]
        if base_lang != lang_code:
            candidates.append(base_lang)
        if "en_US" not in candidates:
            candidates.append("en_US")

        bundled_locale = None
        for candidate in candidates:
            file_path = get_resource_path(
                os.path.join("translations", f"{candidate}.json")
            )
            if not os.path.exists(file_path):
                continue
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    loaded = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                logging.error(
                    f"Error loading translation file {file_path}: {e}"
                )
                continue
            if not isinstance(loaded, dict):
                logging.error(
                    f"Translation file {file_path} must contain an object."
                )
                continue
            self.translations = loaded
            bundled_locale = candidate
            break

        if bundled_locale is None:
            logging.error(
                "Default English translation file 'en_US.json' not found!"
            )
            return

        self.current_locale = bundled_locale
        pack_locale = self._find_user_translation(lang_code, base_lang)
        if pack_locale is None:
            logging.info(f"Loaded translations for {bundled_locale}")
            return

        package = self._read_user_translation(pack_locale)
        if package:
            # Installed keys win; keys only present in the application stay
            # available after an update.
            self.translations.update(package)
        self.current_locale = pack_locale
        logging.info(
            f"Loaded translations for {pack_locale} with installed package"
        )

    def _find_user_translation(self, lang_code, base_lang):
        for candidate in (lang_code, base_lang):
            path = os.path.join(
                self.user_translations_dir,
                candidate,
                "translations.json",
            )
            if os.path.isfile(path):
                return candidate
        return None

    def _read_user_translation(self, locale):
        path = os.path.join(
            self.user_translations_dir, locale, "translations.json"
        )
        try:
            with open(path, encoding="utf-8") as handle:
                package = json.load(handle)
        except (OSError, json.JSONDecodeError) as error:
            logging.error(
                f"Cannot read installed translation {path}: {error}"
            )
            return {}
        if not isinstance(package, dict):
            logging.error(
                f"Installed translation {path} must contain an object."
            )
            return {}
        return {
            key: value
            for key, value in package.items()
            if isinstance(key, str)
            and key.strip()
            and isinstance(value, str)
            and value.strip()
        }

    def translate(self, context, text):
        key = f"{context}.{text}"
        return self.translations.get(key, text)


# Global instance for easy access
translation_manager = TranslationManager()


def task_queued_message(task_type) -> str:
    """Status-bar text for a task that was just added to the queue."""
    task_name = translation_manager.translate(
        "TaskType", task_type.name.replace("_", " ").title()
    )
    template = translation_manager.translate(
        "StatusBar", "Task added to queue: {task}"
    )
    return template.format(task=task_name)
