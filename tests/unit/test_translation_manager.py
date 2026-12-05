# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Installed translation packages are merged over the bundled language."""

import json
from pathlib import Path

import pytest

from app.translation_installer import install
from app.translation_manager import translation_manager
from utils.resource_path import get_resource_path


def write_package(directory, version="2.0.0", translations=None):
    translations = translations or {
        "Buttons.OK": "OK!",
        "Custom.Only": "Tylko z paczki",
    }
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "metadata.json").write_text(
        json.dumps(
            {"id": "pl_PL", "version": version, "name": "Polski"}
        )
    )
    (directory / "translations.json").write_text(json.dumps(translations))
    return directory


@pytest.fixture
def restore_manager():
    translations = translation_manager.translations
    locale = translation_manager.current_locale
    user_dir = translation_manager.user_translations_dir
    try:
        yield
    finally:
        translation_manager.translations = translations
        translation_manager.current_locale = locale
        translation_manager.user_translations_dir = user_dir


def test_package_keys_override_the_bundled_translation(
    tmp_path, monkeypatch, restore_manager
):
    bundled = json.loads(
        Path(get_resource_path("translations/pl_PL.json")).read_text(
            encoding="utf-8"
        )
    )

    install(
        write_package(tmp_path / "package"),
        dest=tmp_path / "translations",
    )
    translation_manager.user_translations_dir = str(tmp_path / "translations")
    monkeypatch.setattr(
        translation_manager,
        "_determine_effective_locale",
        lambda: "pl_PL",
    )

    translation_manager.reload()

    assert translation_manager.current_locale == "pl_PL"
    assert translation_manager.translations["Buttons.OK"] == "OK!"
    assert translation_manager.translations["Custom.Only"] == "Tylko z paczki"
    assert (
        translation_manager.translations["Buttons.Cancel"]
        == bundled["Buttons.Cancel"]
    )


def test_versions_merge_bundled_and_installed(
    tmp_path, restore_manager
):
    install(
        write_package(tmp_path / "package", version="2.0.0"),
        dest=tmp_path / "translations",
    )
    translation_manager.user_translations_dir = str(tmp_path / "translations")

    versions = translation_manager.get_translation_versions()

    assert versions["pl_PL"] == "2.0.0"
    assert versions["en_US"] == "1.0.0"
